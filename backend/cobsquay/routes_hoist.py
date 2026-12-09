from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from cobsquay.berth.service import list_berths
from cobsquay.fill.service import FillService, current_direction
from cobsquay.hoist.service import HoistService
from cobsquay.routes_auth import require_user

router = APIRouter(prefix="/api/hoist", tags=["hoist"])
_svc = HoistService()
_fill = FillService()


class FeedBody(BaseModel):
    berth_id: int
    hoist_label: str = Field(min_length=1, max_length=64)
    payload: str


class SandboxBody(BaseModel):
    frame_hex: str
    feed_id: int | None = None


class FormalBody(BaseModel):
    feed_id: int
    frame_version_id: int = 1


class HalfBody(BaseModel):
    """刀2：投喂一条 ESC 半截流；frame_hex 省略时用 QY-ESC-HALF-02 复现样本。"""

    berth_id: int = 3  # 南岸支线乙一泊位
    hoist_label: str = "HOIST-B1-02"
    frame_hex: str | None = None
    sample: str = "QY-ESC-HALF-02"


class ResumeBody(BaseModel):
    feed_id: int
    tail_hex: str | None = None


@router.get("/berths")
def berths(_user=Depends(require_user)):
    return {"items": list_berths()}


@router.get("/feeds")
def feeds(_user=Depends(require_user)):
    return {"items": _svc.list_feeds()}


@router.post("/feed")
def feed(body: FeedBody, user=Depends(require_user)):
    result = _svc.feed_telemetry(
        berth_id=body.berth_id,
        hoist_label=body.hoist_label,
        payload_raw=body.payload,
        actor=user["username"],
    )
    return result


@router.post("/sandbox")
def sandbox(body: SandboxBody, _user=Depends(require_user)):
    result = _svc.sandbox_decode(frame_hex=body.frame_hex, feed_id=body.feed_id)
    if body.feed_id is not None:
        result["fill_snapshot"] = _fill.snapshot(body.feed_id)
    return result


@router.post("/formal")
def formal(body: FormalBody, user=Depends(require_user)):
    return _svc.commit_formal(
        feed_id=body.feed_id,
        frame_version_id=body.frame_version_id,
        actor=user["username"],
    )


@router.get("/formal")
def formal_list(berth_id: int | None = None, _user=Depends(require_user)):
    return {"items": _svc.list_formal(berth_id)}


# ---------- 刀2 · ESC 半截 ----------------------


@router.get("/fill/direction")
def fill_direction(_user=Depends(require_user)):
    return {"direction": current_direction()}


@router.post("/fill/half")
def fill_half(body: HalfBody, user=Depends(require_user)):
    """投喂 ESC 半截流；按当班口径落甲/乙读数，并返回三面同源快照。"""
    result = _fill.register_half_feed(
        berth_id=body.berth_id,
        hoist_label=body.hoist_label,
        frame_hex=body.frame_hex,
        actor=user["username"],
        sample=body.sample,
    )
    if result.get("ok") is not None and result.get("feed_id"):
        result["fill_snapshot"] = _fill.snapshot(result["feed_id"])
    return result


@router.get("/fill/snapshot/{feed_id}")
def fill_snapshot(feed_id: int, _user=Depends(require_user)):
    snap = _fill.snapshot(feed_id)
    if not snap:
        return {"ok": False, "error": "no_snapshot"}
    return {"ok": True, "snapshot": snap}


@router.get("/fill/latest")
def fill_latest(_user=Depends(require_user)):
    return {"items": _fill.latest(), "direction": current_direction()}


@router.get("/fill/drafts")
def fill_drafts(_user=Depends(require_user)):
    return {"items": _fill.drafts()}


@router.post("/fill/resume")
def fill_resume(body: ResumeBody, user=Depends(require_user)):
    """乙路径补齐并一次推进；同一半截并发只有一路成功。"""
    result = _fill.resume(feed_id=body.feed_id, actor=user["username"], tail_hex=body.tail_hex)
    if result.get("ok"):
        result["fill_snapshot"] = _fill.snapshot(body.feed_id)
    return result


@router.post("/fill/resolve")
def fill_resolve(body: ResumeBody, user=Depends(require_user)):
    """甲路径补齐：正式册零增被人工补齐打破一次。"""
    result = _fill.resolve_halt(feed_id=body.feed_id, actor=user["username"], tail_hex=body.tail_hex)
    if result.get("ok"):
        result["fill_snapshot"] = _fill.snapshot(body.feed_id)
    return result
