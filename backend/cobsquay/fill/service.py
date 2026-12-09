"""刀2 · ESC 半截禁推进填充游标：三面同源服务。

主线口径（当班一经选定不许改口）：ESC 只到一半，游标不许自己往前蹭。

甲路径（halt）：
    - 把半截流写入 telemetry_feeds；
    - 扫描得 half_escape，游标冻结在 ESC introducer 处；
    - 正式吊次册零增（formal_entries 恒为 0）；
    - 半截流在拒帧廊以 pending 挂账（resolved=0），不可静默标绿。

乙路径（draft）：
    - 半截只落在填充帧沙箱，生成未完成草稿（status=half_escape）；
    - 补齐前游标停住；补齐后一次推进（UNIQUE 锁 + CAS），写一条正式吊次；
    - 半截本身绝不直接入正式吊次册。

三面同源：填充帧沙箱 / 线速稳定板 / 正式吊次册 均读
fill_snapshots 的同一行使读数一致，缺一处仍假绿视为未完成。
"""

from __future__ import annotations

import secrets
from typing import Any

from cobsquay import db
from cobsquay.berth.service import BerthService
from cobsquay.fill.scanner import HALF_ESCAPE, scan_fill
from cobsquay.stuffing.cobs import unwrap_telemetry_cobs_slip
from cobsquay.stuffing.slip import END_BYTE, ESC_BYTE, ESC_END

DIRECTION_HALT = "halt"  # 甲：禁推进，正式册零增
DIRECTION_DRAFT = "draft"  # 乙：沙箱未完成草稿 → 补齐一次推进
DRAFT_HALF = "half_escape"
DRAFT_HALT = "half_escape_halt"
DRAFT_RESOLVED = "resolved"

# 缺省补齐后缀：ESC_END（把 ESC introducer 收成 0xC0）+ COBS 记录零 + 帧界 END。
DEFAULT_TAIL_HEX = (bytes([ESC_END, 0x00, END_BYTE]).hex())


def current_direction() -> str:
    """当班口径：可由环境变量锁定，默认乙路径（补齐后一次推进）。"""
    import os

    value = os.environ.get("COBSQUAY_FILL_DIRECTION", DIRECTION_DRAFT).strip().lower()
    return value if value in (DIRECTION_HALT, DIRECTION_DRAFT) else DIRECTION_DRAFT


def _fill_stable(conn, berth_id: int) -> int:
    """线速稳面：以该泊位最近一次线速采样为准，与稳定板同一判定。"""
    from cobsquay.lineperf.budget_rules import stability_ok

    row = conn.execute(
        "SELECT bps, budget_bps FROM lineperf_samples WHERE berth_id = ? ORDER BY id DESC LIMIT 1",
        (berth_id,),
    ).fetchone()
    if not row:
        return 1
    return 1 if stability_ok(float(row["bps"]), float(row["budget_bps"])) else 0


def _normalize(hex_str: str) -> str:
    return hex_str.replace(" ", "").strip().lower()


class FillService:
    # ---------- 落帧 → 扫描 → 快照 ----------

    def ingest(
        self,
        *,
        feed_id: int,
        frame_hex: str,
        direction: str,
        actor: str = "quay01",
        tail_hex: str | None = None,
    ) -> dict[str, Any]:
        """写半截/完整帧读数与快照；甲路径零增正式册。"""
        frame = bytes.fromhex(frame_hex)
        scan = scan_fill(frame)
        half = scan["fill_state"] == HALF_ESCAPE
        with db.transaction() as conn:
            draft = None
            if half and direction == DIRECTION_DRAFT:
                draft = self._create_draft(conn, feed_id, frame, scan, tail_hex)
            refuse_id = None
            if half:
                # 半截帧属解码失败，必须在拒帧廊挂账（resolved=0），不可静默标绿；
                # 甲路径留给人工补齐，乙路径由补齐推进转已解决。
                refuse_id = self._refuse(
                    conn,
                    source=f"feed:{feed_id}",
                    frame_hex=frame.hex(),
                    code="esc_truncated",
                    text="ESC 半截：游标冻结于 ESC introducer，正式吊次册零增",
                    resolved=0,
                )
            formal_entries = 0  # 甲/乙 半截落帧时一律零增
            # 线速假稳面：半截未补齐时，这段填充不得被标「稳」。
            line_stable = 0 if half else 1
            snap_id = self._snapshot(
                conn,
                feed_id=feed_id,
                frame=frame,
                scan=scan,
                draft_status=(
                    draft["status"]
                    if draft
                    else ("none" if not half else (DRAFT_HALF if direction == DIRECTION_DRAFT else DRAFT_HALT))
                ),
                filled_ok=0,
                formal_entries=formal_entries,
                line_stable=line_stable,
                direction=direction,
            )
            BerthService(conn).audit(
                "fill_ingest",
                f"feed={feed_id} direction={direction} state={scan['fill_state']} "
                f"cursor={scan['cursor_offset']}/{scan['expected_total']} snapshot={snap_id}",
                actor,
            )
        return {
            "ok": not half,
            "feed_id": feed_id,
            "direction": direction,
            "scan": scan,
            "draft": draft,
            "refuse_id": refuse_id,
            "snapshot_id": snap_id,
            "formal_entries": formal_entries,
        }

    # ---------- 乙：补齐并一次推进 ----------

    def resume(self, *, feed_id: int, actor: str, tail_hex: str | None = None) -> dict[str, Any]:
        """补齐半截转义并原子推进一次；并发两路只有一路成功。"""
        if current_direction() != DIRECTION_DRAFT:
            return {"ok": False, "error": "direction_locked_halt", "direction": current_direction()}
        token = secrets.token_hex(8)
        with db.transaction(immediate=True) as conn:
            feed = conn.execute("SELECT * FROM telemetry_feeds WHERE id = ?", (feed_id,)).fetchone()
            if not feed:
                return {"ok": False, "error": "unknown_feed"}
            draft = conn.execute(
                "SELECT * FROM sandbox_drafts WHERE feed_id = ?", (feed_id,)
            ).fetchone()
            if not draft:
                return {"ok": False, "error": "no_draft"}
            if draft["status"] == DRAFT_RESOLVED:
                return {"ok": False, "error": "already_resolved", "entry_id": draft["resolved_entry_id"]}
            # 争用闸：同一半截只允许一次推进（fill_advance_locks 主键 + 写锁双保险）。
            exists = conn.execute(
                "SELECT token FROM fill_advance_locks WHERE feed_id = ?", (feed_id,)
            ).fetchone()
            if exists:
                return {"ok": False, "error": "advance_locked", "token": exists["token"]}
            conn.execute(
                "INSERT INTO fill_advance_locks (feed_id, token, actor) VALUES (?, ?, ?)",
                (feed_id, token, actor),
            )

            partial_hex = draft["partial_hex"]
            tail = tail_hex if tail_hex is not None else draft["frame_tail_hex"]
            if tail is None:
                return {"ok": False, "error": "no_tail"}
            # 补齐 = 半截前缀 + 后继字节；半截后继必须是 ESC_END 或 ESC_ESC。
            completed = bytes.fromhex(_normalize(partial_hex) + _normalize(tail))
            scan = scan_fill(completed)
            if scan["fill_state"] != "complete":
                return {"ok": False, "error": "tail_not_completing", "scan": scan}
            plain, cerr = unwrap_telemetry_cobs_slip(completed)
            if cerr:
                return {"ok": False, "error": f"payload:{cerr}"}
            seq = BerthService(conn).next_sequence(feed["berth_id"])
            cur = conn.execute(
                """
                INSERT INTO formal_hoist_entries
                (feed_id, berth_id, hoist_label, sequence_no, payload_hex, frame_version_id)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (feed_id, feed["berth_id"], feed["hoist_label"], seq, plain.hex(), 1),
            )
            entry_id = cur.lastrowid
            # CAS：只有仍处于未完成草稿的同一行才能转已解决。
            updated = conn.execute(
                "UPDATE sandbox_drafts SET status = ?, resumed_at = datetime('now'), resolved_entry_id = ? "
                "WHERE feed_id = ? AND status = ?",
                (DRAFT_RESOLVED, entry_id, feed_id, DRAFT_HALF),
            )
            if updated.rowcount != 1:
                raise RuntimeError("draft_cas_failed")
            conn.execute(
                "UPDATE telemetry_feeds SET stuffed_hex = ?, fill_state = 'complete' WHERE id = ?",
                (completed.hex(), feed_id),
            )
            conn.execute(
                "UPDATE refuse_frames SET resolved = 1 WHERE source = ? AND resolved = 0",
                (f"feed:{feed_id}",),
            )
            snap_id = self._snapshot(
                conn,
                feed_id=feed_id,
                frame=completed,
                scan=scan,
                draft_status=DRAFT_RESOLVED,
                filled_ok=1,
                formal_entries=1,
                line_stable=_fill_stable(conn, feed["berth_id"]),
                direction=DIRECTION_DRAFT,
            )
            BerthService(conn).audit(
                "fill_resume",
                f"feed={feed_id} seq={seq} cursor={scan['cursor_offset']}/{scan['expected_total']} "
                f"entry={entry_id} snapshot={snap_id}",
                actor,
            )
        return {
            "ok": True,
            "feed_id": feed_id,
            "sequence_no": seq,
            "entry_id": entry_id,
            "cursor_offset": scan["cursor_offset"],
            "expected_total": scan["expected_total"],
            "snapshot_id": snap_id,
            "token": token,
        }

    # ---------- 甲：人工补齐后才允许一次推进 ----------

    def resolve_halt(self, *, feed_id: int, actor: str, tail_hex: str | None = None) -> dict[str, Any]:
        """甲路径补齐：半截挂账补齐后一次推进正式册，原先零增被打破一次。"""
        if current_direction() != DIRECTION_HALT:
            return {"ok": False, "error": "direction_locked_draft", "direction": current_direction()}
        with db.transaction(immediate=True) as conn:
            feed = conn.execute("SELECT * FROM telemetry_feeds WHERE id = ?", (feed_id,)).fetchone()
            if not feed:
                return {"ok": False, "error": "unknown_feed"}
            open_refuse = conn.execute(
                "SELECT id FROM refuse_frames WHERE source = ? AND resolved = 0 ORDER BY id DESC LIMIT 1",
                (f"feed:{feed_id}",),
            ).fetchone()
            if not open_refuse:
                return {"ok": False, "error": "no_open_half"}
            already = conn.execute(
                "SELECT sequence_no FROM formal_hoist_entries WHERE feed_id = ? ORDER BY id LIMIT 1",
                (feed_id,),
            ).fetchone()
            if already:
                return {"ok": False, "error": "already_committed", "sequence_no": already["sequence_no"]}
            partial = bytes.fromhex(feed["stuffed_hex"])
            tail = tail_hex if tail_hex is not None else (feed["fill_tail_hex"] or DEFAULT_TAIL_HEX)
            completed = partial + bytes.fromhex(_normalize(tail))
            scan = scan_fill(completed)
            if scan["fill_state"] != "complete":
                return {"ok": False, "error": "tail_not_completing", "scan": scan}
            plain, cerr = unwrap_telemetry_cobs_slip(completed)
            if cerr:
                return {"ok": False, "error": f"payload:{cerr}"}
            seq = BerthService(conn).next_sequence(feed["berth_id"])
            cur = conn.execute(
                """
                INSERT INTO formal_hoist_entries
                (feed_id, berth_id, hoist_label, sequence_no, payload_hex, frame_version_id)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (feed_id, feed["berth_id"], feed["hoist_label"], seq, plain.hex(), 1),
            )
            entry_id = cur.lastrowid
            conn.execute(
                "UPDATE refuse_frames SET resolved = 1 WHERE id = ? AND resolved = 0",
                (open_refuse["id"],),
            )
            conn.execute(
                "UPDATE telemetry_feeds SET stuffed_hex = ?, fill_state = 'complete' WHERE id = ?",
                (completed.hex(), feed_id),
            )
            snap_id = self._snapshot(
                conn,
                feed_id=feed_id,
                frame=completed,
                scan=scan,
                draft_status="resolved",
                filled_ok=1,
                formal_entries=1,
                line_stable=_fill_stable(conn, feed["berth_id"]),
                direction=DIRECTION_HALT,
            )
            BerthService(conn).audit(
                "fill_resolve_halt",
                f"feed={feed_id} seq={seq} entry={entry_id} snapshot={snap_id}",
                actor,
            )
        return {
            "ok": True,
            "feed_id": feed_id,
            "sequence_no": seq,
            "entry_id": entry_id,
            "snapshot_id": snap_id,
            "cursor_offset": scan["cursor_offset"],
            "expected_total": scan["expected_total"],
        }

    # ---------- 三面同源读数 ----------

    def drafts(self, limit: int = 20) -> list[dict[str, Any]]:
        with db.transaction() as conn:
            rows = conn.execute(
                """
                SELECT d.id, d.feed_id, d.partial_hex, d.cursor_offset, d.expected_total,
                       d.status, d.half_at, d.resumed_at, d.resolved_entry_id, d.created_at,
                       t.hoist_label, b.code AS berth_code
                FROM sandbox_drafts d
                JOIN telemetry_feeds t ON t.id = d.feed_id
                JOIN berths b ON b.id = t.berth_id
                ORDER BY d.id DESC LIMIT ?
                """,
                (limit,),
            ).fetchall()
        out = []
        for r in rows:
            item = dict(r)
            item["caption"] = (
                "未完成草稿 · 游标停住"
                if item["status"] == DRAFT_HALF
                else "已补齐 · 一次推进"
            )
            out.append(item)
        return out

    def snapshot(self, feed_id: int) -> dict[str, Any] | None:
        with db.transaction() as conn:
            row = conn.execute(
                "SELECT * FROM fill_snapshots WHERE feed_id = ? ORDER BY id DESC LIMIT 1",
                (feed_id,),
            ).fetchone()
        if not row:
            return None
        data = dict(row)
        data["faces"] = self._faces(data)
        return data

    def latest(self, limit: int = 20) -> list[dict[str, Any]]:
        with db.transaction() as conn:
            rows = conn.execute(
                """
                SELECT s.id AS snapshot_id, s.feed_id, s.fill_state, s.cursor_offset,
                       s.expected_total, s.draft_status, s.filled_ok, s.formal_entries,
                       s.line_stable, s.source, s.captured_at, b.code AS berth_code
                FROM fill_snapshots s
                JOIN telemetry_feeds t ON t.id = s.feed_id
                JOIN berths b ON b.id = t.berth_id
                ORDER BY s.id DESC LIMIT ?
                """,
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]

    @staticmethod
    def _faces(snap: dict) -> dict[str, Any]:
        """由同一快照行派生的三个页面读数，任何一处不一致即假绿。"""
        half = snap["fill_state"] == HALF_ESCAPE
        return {
            "sandbox": {
                "fill_state": snap["fill_state"],
                "cursor_offset": snap["cursor_offset"],
                "expected_total": snap["expected_total"],
                "draft_status": snap["draft_status"],
                "fill_display": (
                    "未完成草稿"
                    if half and snap["draft_status"] == DRAFT_HALF
                    else ("填充未完成·半截" if half else ("已补齐" if snap["filled_ok"] else "填充完成"))
                ),
            },
            "formal": {
                "formal_entries": snap["formal_entries"],
                "display": "零增" if snap["formal_entries"] == 0 else f"已入册 {snap['formal_entries']}",
            },
            "lineperf": {
                "stable": bool(snap["line_stable"]),
                "display": (
                    "填充半截 · 不可标稳" if half else ("稳定" if snap["line_stable"] else "不稳定")
                ),
            },
        }

    # ---------- 内部 ----------

    def _create_draft(
        self, conn, feed_id: int, frame: bytes, scan: dict, tail_hex: str | None = None
    ) -> dict[str, Any]:
        half_at = scan["half_at"]
        partial = frame[: half_at + 1]  # 含 ESC introducer
        # 向后补齐：缺失的后继/记录零/收尾 END 由补齐时提供。
        tail = tail_hex or DEFAULT_TAIL_HEX  # 已是 str
        row = conn.execute(
            "SELECT * FROM sandbox_drafts WHERE feed_id = ?", (feed_id,)
        ).fetchone()
        if row:
            conn.execute(
                "UPDATE sandbox_drafts SET partial_hex = ?, frame_tail_hex = ?, cursor_hex = ?, "
                "cursor_offset = ?, expected_total = ?, status = ?, half_at = ?, resumed_at = NULL, "
                "resolved_entry_id = NULL WHERE feed_id = ?",
                (
                    partial.hex(),
                    tail,
                    partial.hex(),
                    scan["cursor_offset"],
                    scan["expected_total"],
                    DRAFT_HALF,
                    half_at,
                    feed_id,
                ),
            )
            did = row["id"]
        else:
            cur = conn.execute(
                """
                INSERT INTO sandbox_drafts
                (feed_id, partial_hex, frame_tail_hex, cursor_hex, cursor_offset,
                 expected_total, status, half_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    feed_id,
                    partial.hex(),
                    tail,
                    partial.hex(),
                    scan["cursor_offset"],
                    scan["expected_total"],
                    DRAFT_HALF,
                    half_at,
                ),
            )
            did = cur.lastrowid
        return {
            "id": did,
            "status": DRAFT_HALF,
            "partial_hex": partial.hex(),
            "frame_tail_hex": tail,
            "cursor_offset": scan["cursor_offset"],
            "expected_total": scan["expected_total"],
            "caption": "ESC 半截 · 沙箱未完成草稿，游标停在 ESC 处，补齐前不推进",
        }

    def _refuse(self, conn, *, source: str, frame_hex: str, code: str, text: str, resolved: int) -> int:
        cur = conn.execute(
            """
            INSERT INTO refuse_frames (source, frame_hex, reason_code, reason_text, resolved)
            VALUES (?, ?, ?, ?, ?)
            """,
            (source, frame_hex, code, text, resolved),
        )
        return cur.lastrowid

    def _snapshot(
        self,
        conn,
        *,
        feed_id: int,
        frame: bytes,
        scan: dict,
        draft_status: str,
        filled_ok: int,
        formal_entries: int,
        line_stable: int,
        direction: str,
    ) -> int:
        cur = conn.execute(
            """
            INSERT INTO fill_snapshots
            (feed_id, frame_hex, cursor_hex, cursor_offset, expected_total, fill_state,
             half_at, draft_status, filled_ok, formal_entries, line_stable, source)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                feed_id,
                frame.hex(),
                frame[: scan["cursor_offset"]].hex(),
                scan["cursor_offset"],
                scan["expected_total"],
                scan["fill_state"],
                scan["half_at"],
                draft_status,
                filled_ok,
                formal_entries,
                line_stable,
                direction,
            ),
        )
        return cur.lastrowid

    # ---------- 供路由复用的构造入口 ----------

    def register_half_feed(
        self,
        *,
        berth_id: int,
        hoist_label: str,
        frame_hex: str | None,
        actor: str,
        sample: str = "QY-ESC-HALF-02",
    ) -> dict[str, Any]:
        """把半截流登记到 telemetry_feeds 并按当班口径落读数。

        frame_hex 省略时，用复现样本 QY-ESC-HALF-02 现场生成半截流：
        明文 -> COBS -> SLIP，再截断在 ESC introducer 处。
        """
        berth = BerthService().get(berth_id)
        if not berth:
            return {"ok": False, "error": "unknown_berth"}
        if frame_hex:
            frame = bytes.fromhex(_normalize(frame_hex))
            tail_hex = None
        else:
            frame, tail_hex = build_half_frame(berth["code"], hoist_label)
        direction = current_direction()
        with db.transaction() as conn:
            cur = conn.execute(
                """
                INSERT INTO telemetry_feeds
                (berth_id, hoist_label, raw_hex, payload_preview, stuffed_hex, fill_tail_hex,
                 fill_state, created_by)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    berth_id,
                    hoist_label,
                    frame.hex(),
                    f"{sample} · {len(frame)}B 半截流",
                    frame.hex(),
                    tail_hex,
                    "half_escape",
                    actor,
                ),
            )
            feed_id = cur.lastrowid
        result = self.ingest(
            feed_id=feed_id, frame_hex=frame.hex(), direction=direction, actor=actor, tail_hex=tail_hex
        )
        result["sample"] = sample
        result["berth"] = berth
        result["frame_hex"] = frame.hex()
        return result


def build_half_frame(
    berth_code: str, hoist_label: str, sample: str = "QY-ESC-HALF-02"
) -> tuple[bytes, str]:
    """生成复现样本：明文含 0xC0，SLIP 转义为 ESC END，再把流截断在 ESC 处。

    返回 (半截帧, 补齐后缀)：后缀 = 缺失的 ESC_END + COBS 记录零 + 收尾 END。
    """
    from cobsquay.stuffing.cobs import cobs_encode
    from cobsquay.stuffing.slip import slip_encode

    payload = f"{sample}|{berth_code}|{hoist_label}|SEQ=7|\xc0|".encode("latin-1")
    frame = slip_encode(cobs_encode(payload))
    idx = frame.index(bytes([ESC_BYTE, ESC_END]))
    partial = frame[: idx + 1]
    tail = frame[idx + 1 :].hex()  # dc 00 c0
    return partial, tail

