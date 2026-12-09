import pytest
from fastapi.testclient import TestClient

from cobsquay.app import create_app
from cobsquay.cut_registry import CUT_HANDLERS, run_cut


@pytest.mark.parametrize("cut_id", list(range(1, 16)))
def test_cut_handler_pending(cut_id):
    assert cut_id in CUT_HANDLERS
    res = run_cut(cut_id, {"probe": True})
    assert res["status"] == "pending"
    assert res["writes_formal"] is False


def test_cut02_is_live_not_stub():
    """刀2 已落主链路：探针仍 pending/零写，但返回真实游标扫描读数。"""
    res = run_cut(2, {})
    assert res["status"] == "pending"
    assert res["mainline"] == "ESC半截禁推进填充游标"
    scan = res["scan"]
    assert scan["fill_state"] == "half_escape"
    assert scan["cursor_stopped"] is True
    assert scan["cursor_offset"] < scan["expected_total"]


def test_cut_api():
    client = TestClient(create_app())
    login = client.post("/api/auth/login", json={"username": "quay01", "password": "quay01"})
    headers = {"Authorization": "Bearer " + login.json()["token"]}
    res = client.post("/api/cuts/7/probe", headers=headers, json={})
    assert res.json()["status"] == "pending"