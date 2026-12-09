"""刀2 · ESC 半截禁推进填充游标：三面同源 + 甲/乙双路径 + 争用。"""

from __future__ import annotations

import threading

import pytest
from fastapi.testclient import TestClient

from cobsquay.app import create_app
from cobsquay.fill.scanner import HALF_ESCAPE, naive_cursor_offset, scan_fill
from cobsquay.fill.service import FillService, build_half_frame
from cobsquay.hoist.service import HoistService
from cobsquay.stuffing.cobs import cobs_encode
from cobsquay.stuffing.slip import END_BYTE, ESC_BYTE, ESC_END, slip_encode


def _half_stream() -> bytes:
    """流在 ESC introducer 后半截：明文含 0xC0，转义为 ESC END 后截断。"""
    partial, _tail = build_half_frame("B-B1", "HOIST-B1-02")
    return partial


# ---------- 扫描面：游标停住，齿位不得自蹭 ----------


def test_scanner_stops_cursor_at_half_esc():
    frame = _half_stream()
    scan = scan_fill(frame)
    assert scan["fill_state"] == HALF_ESCAPE
    assert scan["half_at"] == frame.index(ESC_BYTE)
    assert scan["cursor_offset"] == scan["half_at"]
    assert scan["expected_total"] == len(frame)
    assert scan["cursor_stopped"] is True
    assert scan["fill_complete"] is False
    # 刻度：游标未推满即露出缺口，不能前后都对上。
    assert scan["cursor_offset"] != scan["expected_total"]


def test_naive_cursor_advances_but_formal_does_not():
    frame = _half_stream()
    assert naive_cursor_offset(frame) > scan_fill(frame)["cursor_offset"]


def test_complete_frame_cursor_matches():
    payload = b"QY-HALF-02-complete|\xc0|"
    frame = slip_encode(cobs_encode(payload))
    scan = scan_fill(frame)
    assert scan["fill_state"] == "complete"
    assert scan["cursor_offset"] == scan["expected_total"] == len(frame)


def test_half_bad_follow_is_rejected():
    frame = bytes([END_BYTE]) + bytes([ESC_BYTE, 0x00, END_BYTE])
    scan = scan_fill(frame)
    assert scan["fill_state"] == "invalid"
    assert scan["error"] == "esc_bad_follow"


# ---------- 甲路径：零增 + 游标停住 ----------


@pytest.fixture
def svc(monkeypatch):
    monkeypatch.setenv("COBSQUAY_FILL_DIRECTION", "halt")
    return FillService()


def test_halt_path_zero_formal(svc):
    res = svc.register_half_feed(
        berth_id=3, hoist_label="HOIST-B1-02", frame_hex=None, actor="quay01"
    )
    assert res["ok"] is False
    assert res["scan"]["fill_state"] == HALF_ESCAPE
    assert res["scan"]["cursor_offset"] < res["scan"]["expected_total"]
    assert res["formal_entries"] == 0
    assert HoistService().list_formal() == []
    faces = svc.snapshot(res["feed_id"])["faces"]
    assert faces["sandbox"]["fill_display"] == "填充未完成·半截"
    assert faces["formal"]["formal_entries"] == 0
    assert faces["lineperf"]["stable"] is False


def test_halt_commit_is_refused(svc):
    res = svc.register_half_feed(
        berth_id=3, hoist_label="H1", frame_hex=None, actor="quay01"
    )
    out = HoistService().commit_formal(feed_id=res["feed_id"], frame_version_id=1, actor="quay01")
    assert out["ok"] is False and out["error"] == "esc_half_no_advance"
    assert HoistService().list_formal() == []


def test_halt_resume_after_fill_advances_once(svc):
    res = svc.register_half_feed(
        berth_id=3, hoist_label="H2", frame_hex=None, actor="quay01"
    )
    assert svc.resume(feed_id=res["feed_id"], actor="q")["error"] == "direction_locked_halt"
    out = svc.resolve_halt(feed_id=res["feed_id"], actor="q")
    assert out["ok"] is True
    assert len(HoistService().list_formal()) == 1
    again = svc.resolve_halt(feed_id=res["feed_id"], actor="q")
    assert again["error"] in ("no_open_half", "already_committed")
    assert len(HoistService().list_formal()) == 1
    faces = svc.snapshot(res["feed_id"])["faces"]
    assert faces["sandbox"]["fill_display"] == "已补齐"
    assert faces["formal"]["formal_entries"] == 1


def test_halt_direction_lock_rejects_resume(svc):
    res = svc.register_half_feed(berth_id=3, hoist_label="H3", frame_hex=None, actor="q")
    assert svc.resume(feed_id=res["feed_id"], actor="q")["error"] == "direction_locked_halt"


# ---------- 乙路径：沙箱草稿 → 补齐一次推进 ----------


@pytest.fixture
def draft_svc(monkeypatch):
    monkeypatch.setenv("COBSQUAY_FILL_DIRECTION", "draft")
    return FillService()


def test_draft_path_holds_half_in_sandbox(draft_svc):
    res = draft_svc.register_half_feed(
        berth_id=3, hoist_label="HOIST-B1-02", frame_hex=None, actor="quay01"
    )
    assert res["draft"]["status"] == "half_escape"
    assert res["draft"]["cursor_offset"] < res["draft"]["expected_total"]
    assert res["formal_entries"] == 0
    assert HoistService().list_formal() == []
    drafts = draft_svc.drafts()
    assert len(drafts) == 1 and drafts[0]["status"] == "half_escape"
    # 半截本身不得直接入正式册。
    out = HoistService().commit_formal(feed_id=res["feed_id"], frame_version_id=1, actor="q")
    assert out["ok"] is False and out["error"] == "esc_half_no_advance"


def test_draft_resume_advances_once(draft_svc):
    res = draft_svc.register_half_feed(
        berth_id=3, hoist_label="HOIST-B1-02", frame_hex=None, actor="quay01"
    )
    out = draft_svc.resume(feed_id=res["feed_id"], actor="q")
    assert out["ok"] is True
    assert out["cursor_offset"] == out["expected_total"]
    assert len(HoistService().list_formal()) == 1
    again = draft_svc.resume(feed_id=res["feed_id"], actor="q")
    assert again["ok"] is False and again["error"] == "already_resolved"
    assert len(HoistService().list_formal()) == 1


def test_draft_resume_rejects_bad_tail(draft_svc):
    res = draft_svc.register_half_feed(berth_id=3, hoist_label="H4", frame_hex=None, actor="q")
    out = draft_svc.resume(feed_id=res["feed_id"], actor="q", tail_hex="33")
    assert out["ok"] is False and out["error"] == "tail_not_completing"
    assert HoistService().list_formal() == []


def test_concurrent_resume_only_one_succeeds(draft_svc):
    res = draft_svc.register_half_feed(berth_id=3, hoist_label="H5", frame_hex=None, actor="q")
    feed_id = res["feed_id"]
    results: list[dict] = []
    barrier = threading.Barrier(2)

    def worker():
        barrier.wait()
        try:
            results.append(draft_svc.resume(feed_id=feed_id, actor="w"))
        except Exception as exc:  # pragma: no cover
            results.append({"ok": False, "error": str(exc)})

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sum(1 for r in results if r.get("ok")) == 1
    assert len(HoistService().list_formal()) == 1


# ---------- 线速假稳面 + 三面同源 ----------


def test_lineperf_half_cannot_show_stable(draft_svc):
    from cobsquay.lineperf.service import LinePerfService

    res = draft_svc.register_half_feed(
        berth_id=3, hoist_label="H6", frame_hex=None, actor="q"
    )
    board_svc = LinePerfService()
    # 即便实测线速远低于预算，只要关联半截投喂，也不得标稳/齐套绿。
    sample = board_svc.record_sample(berth_id=3, bps=1000.0, budget_bps=96000.0, feed_id=res["feed_id"])
    assert sample["stable"] is False
    assert sample["kit_green"] is False
    assert sample["fill_state"] == HALF_ESCAPE
    board = board_svc.board(3)
    row = next(r for r in board["samples"] if r["id"] == sample["id"])
    assert row["stable"] == 0
    assert "不可标稳" in row["stable_label"]


def test_three_faces_same_snapshot(draft_svc):
    res = draft_svc.register_half_feed(
        berth_id=3, hoist_label="H7", frame_hex=None, actor="q"
    )
    snap = draft_svc.snapshot(res["feed_id"])
    faces = snap["faces"]
    # 缺一处仍假绿即未完成：半截时三面都必须指向同一未完成态。
    assert faces["sandbox"]["fill_state"] == HALF_ESCAPE
    assert faces["sandbox"]["cursor_offset"] < faces["sandbox"]["expected_total"]
    assert faces["formal"]["formal_entries"] == 0
    assert faces["lineperf"]["stable"] is False


# ---------- 拒帧廊同源 ----------


def test_half_frame_registered_in_refuse_gallery(svc):
    from cobsquay.refuse.service import RefuseService

    res = svc.register_half_feed(berth_id=3, hoist_label="H8", frame_hex=None, actor="q")
    rows = RefuseService().list_entries()
    match = [r for r in rows if r["source"] == f"feed:{res['feed_id']}"]
    assert match and match[0]["reason_code"] == "esc_truncated"
    assert match[0]["display_status"] == "ESC半截"


def test_resume_resolves_refuse_entry(draft_svc):
    from cobsquay.refuse.service import RefuseService

    res = draft_svc.register_half_feed(berth_id=3, hoist_label="H9", frame_hex=None, actor="q")
    draft_svc.resume(feed_id=res["feed_id"], actor="q")
    rows = [r for r in RefuseService().list_entries() if r["source"] == f"feed:{res['feed_id']}"]
    # 乙路径补齐后，同源拒帧挂账应转已解决。
    assert all(r["display_status"] == "已补齐" for r in rows)


# ---------- API 端到端 ----------


def _token(client: TestClient) -> str:
    return client.post("/api/auth/login", json={"username": "quay01", "password": "quay01"}).json()["token"]


def test_api_half_and_resume_flow(monkeypatch):
    monkeypatch.setenv("COBSQUAY_FILL_DIRECTION", "draft")
    client = TestClient(create_app())
    headers = {"Authorization": f"Bearer {_token(client)}"}
    half = client.post(
        "/api/hoist/fill/half",
        headers=headers,
        json={"berth_id": 3, "hoist_label": "API-H1"},
    ).json()
    assert half["scan"]["fill_state"] == HALF_ESCAPE
    assert half["fill_snapshot"]["faces"]["formal"]["formal_entries"] == 0
    res = client.post(
        "/api/hoist/fill/resume", headers=headers, json={"feed_id": half["feed_id"]}
    ).json()
    assert res["ok"] is True
    formal = client.get("/api/hoist/formal", headers=headers).json()["items"]
    assert len(formal) == 1
    assert formal[0]["hoist_label"] == "API-H1"


def test_api_cut02_probe_runs_real_scan():
    client = TestClient(create_app())
    headers = {"Authorization": f"Bearer {_token(client)}"}
    probe = client.post("/api/cuts/2/probe", headers=headers, json={}).json()
    assert probe["status"] == "pending"
    assert probe["writes_formal"] is False
    assert probe["scan"]["cursor_stopped"] is True
    assert probe["scan"]["cursor_offset"] < probe["scan"]["expected_total"]
    assert probe["naive_cursor_offset"] > probe["scan"]["cursor_offset"]
