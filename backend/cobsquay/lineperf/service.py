"""线速稳定板：采样、预算与齐套绿标记（刀2 线速假稳面同源校验）。"""

from __future__ import annotations

from typing import Any

from cobsquay import db
from cobsquay.lineperf.budget_rules import (
    budget_for_lane,
    kit_green_allowed,
    stability_label,
    stability_ok,
)
from cobsquay.berth.service import BerthService


def db_snapshot_state(feed_id: int) -> str | None:
    """该投喂最新填充快照的 fill_state；无快照时返回 None。"""
    with db.transaction() as conn:
        row = conn.execute(
            "SELECT fill_state FROM fill_snapshots WHERE feed_id = ? ORDER BY id DESC LIMIT 1",
            (feed_id,),
        ).fetchone()
    return row["fill_state"] if row else None


class LinePerfService:
    DEFAULT_BUDGET = 128_000.0

    def record_sample(
        self,
        *,
        berth_id: int,
        bps: float,
        budget_bps: float | None = None,
        feed_id: int | None = None,
        fill_state: str | None = None,
    ) -> dict[str, Any]:
        berth = BerthService().get(berth_id)
        lane_budget = budget_for_lane(berth["lane"]) if berth else self.DEFAULT_BUDGET
        budget = budget_bps if budget_bps is not None else lane_budget
        with db.transaction() as conn:
            # 若关联到投喂，则以该投喂最新快照的半截状态为准，禁止绕开快照自行标稳。
            if feed_id is not None and fill_state is None:
                row = conn.execute(
                    "SELECT fill_state FROM fill_snapshots WHERE feed_id = ? ORDER BY id DESC LIMIT 1",
                    (feed_id,),
                ).fetchone()
                fill_state = row["fill_state"] if row else "complete"
            fill_state = fill_state or "complete"
            stable = 1 if stability_ok(bps, budget, fill_state) else 0
            kit_green = 1 if kit_green_allowed(bps, budget, bool(stable), fill_state) else 0
            cur = conn.execute(
                """
                INSERT INTO lineperf_samples (berth_id, feed_id, bps, budget_bps, stable, kit_green, fill_state)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (berth_id, feed_id, bps, budget, stable, kit_green, fill_state),
            )
            sid = cur.lastrowid
        return {
            "id": sid,
            "bps": bps,
            "budget_bps": budget,
            "stable": bool(stable),
            "kit_green": bool(kit_green),
            "fill_state": fill_state,
        }

    def board(self, berth_id: int | None = None) -> dict[str, Any]:
        q = """
        SELECT s.id, s.feed_id, s.bps, s.budget_bps, s.stable, s.kit_green, s.fill_state, s.sampled_at,
               b.code AS berth_code, b.name AS berth_name
        FROM lineperf_samples s
        JOIN berths b ON b.id = s.berth_id
        """
        args: tuple = ()
        if berth_id is not None:
            q += " WHERE s.berth_id = ?"
            args = (berth_id,)
        q += " ORDER BY s.id DESC LIMIT 120"
        with db.transaction() as conn:
            rows = conn.execute(q, args).fetchall()
            agg = conn.execute(
                """
                SELECT AVG(bps) AS avg_bps, MAX(bps) AS peak_bps,
                       SUM(CASE WHEN stable = 0 THEN 1 ELSE 0 END) AS over_count
                FROM lineperf_samples
                """
            ).fetchone()
            snaps = {
                r["feed_id"]: r["fill_state"]
                for r in conn.execute(
                    """
                    SELECT feed_id, fill_state FROM fill_snapshots
                    WHERE feed_id IS NOT NULL
                    ORDER BY id
                    """
                ).fetchall()
            }
        samples = [dict(r) for r in rows]
        for s in samples:
            fill_state = s.get("fill_state") or "complete"
            # 同源校验：若该采样关联投喂，则以该投喂最新快照为准，禁止板面自行改口。
            if s.get("feed_id") is not None:
                snap = snaps.get(s["feed_id"])
                if snap:
                    fill_state = snap
                    s["fill_state"] = snap
            s["stable"] = 1 if stability_ok(float(s["bps"]), float(s["budget_bps"]), fill_state) else 0
            s["kit_green"] = 1 if kit_green_allowed(
                float(s["bps"]), float(s["budget_bps"]), bool(s["stable"]), fill_state
            ) else 0
            s["stable_label"] = stability_label(float(s["bps"]), float(s["budget_bps"]), fill_state)
            s["kit_label"] = "齐套绿" if s["kit_green"] and s["stable"] else "未齐套"
        return {
            "samples": samples,
            "aggregate": dict(agg) if agg else {},
        }
