"""刀2 · ESC 半截禁推进填充游标（主链路：fill/scanner + fill/service）。"""

from __future__ import annotations

from cobsquay.fill.service import DIRECTION_HALT, FillService, build_half_frame, current_direction
from cobsquay.fill.scanner import naive_cursor_offset, scan_fill
from cobsquay.stuffing.cut_base import pending_response

CUT_ID = 2
TITLE = "ESC半截"


def handle(payload: dict | None = None) -> dict:
    """探针：运行真实扫描，返回同源读数；不落库、不写正式吊次。

    需要落库复现时请走 /api/hoist/fill/half。
    """
    payload = payload or {}
    frame_hex = payload.get("frame_hex")
    if frame_hex:
        frame = bytes.fromhex(frame_hex.replace(" ", ""))
    else:
        frame, _tail = build_half_frame("B-B1", "HOIST-B1-02")
    scan = scan_fill(frame)
    body = pending_response(CUT_ID, TITLE, "流在 ESC 后截断时游标不推进")
    body.update(
        {
            "mainline": "ESC半截禁推进填充游标",
            "direction": current_direction(),
            "scan": scan,
            "frame_hex": frame.hex(),
            "naive_cursor_offset": naive_cursor_offset(frame),
            "formal_writes": 0,
            "writes_formal": False,
        }
    )
    return body