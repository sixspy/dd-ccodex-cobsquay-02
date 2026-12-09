"""填充游标扫描：流在 ESC 后半截时，游标必须停在 ESC introducer 处。

本模块只做纯字节判定，不碰数据库；供刀2、沙箱、正式册三道共用，
保证「游标面 / 沙箱完成面 / 线速稳面」读到的是同一份扫描结果。
"""

from __future__ import annotations

from cobsquay.stuffing.slip import END_BYTE, ESC_BYTE, ESC_END, ESC_ESC

COMPLETE = "complete"
HALF_ESCAPE = "half_escape"
MISSING_END = "missing_trailing_end"
INVALID = "invalid"


def scan_fill(frame: bytes) -> dict:
    """扫描 SLIP 帧，返回游标读数。

    关键约定：
    - 半截 ESC（流在 ESC introducer 后截断，后继字节未到）时
      cursor_offset 冻结在 ESC 所在下标，绝不吞掉 ESC 及其“假想后继”。
    - expected_total 固定为本次收到的帧字节数，不随游标推算，
      因此半截时 cursor_offset != expected_total，刻度露出缺口。
    - 只有完整闭合且转义完整的帧才算 fill_complete。
    """
    out: dict = {
        "frame_len": len(frame),
        "fill_state": INVALID,
        "cursor_offset": 0,
        "expected_total": len(frame),
        "half_at": None,
        "error": None,
        "fill_complete": False,
        "cursor_stopped": False,
        "scale_matches": False,
    }
    if not frame:
        out["error"] = "empty_frame"
        return out
    if frame[0] != END_BYTE:
        out["error"] = "missing_leading_end"
        return out

    i = 1
    while i < len(frame):
        b = frame[i]
        if b == ESC_BYTE:
            if i == len(frame) - 1:
                # ESC 后半截：后继缺失，游标停在 ESC 处。
                out.update(
                    fill_state=HALF_ESCAPE,
                    half_at=i,
                    cursor_offset=i,
                    cursor_stopped=True,
                    error="esc_truncated",
                )
                return out
            nxt = frame[i + 1]
            if nxt not in (ESC_END, ESC_ESC):
                out.update(error="esc_bad_follow", cursor_offset=i)
                return out
            i += 2
            continue
        if b == END_BYTE:
            if i != len(frame) - 1:
                out.update(error="embedded_end", cursor_offset=i)
                return out
            out.update(
                fill_state=COMPLETE,
                cursor_offset=len(frame),
                fill_complete=True,
                scale_matches=True,
            )
            return out
        i += 1

    out.update(
        fill_state=MISSING_END,
        error="missing_trailing_end",
        cursor_offset=len(frame),
        scale_matches=True,
    )
    return out


def naive_cursor_offset(frame: bytes) -> int:
    """复现用：旧逻辑把半截 ESC 当完整转义吞掉后的齿位（会越过真实帧长）。

    仅用于复现脚本对照，正式路径不得使用。
    """
    scan = scan_fill(frame)
    if scan["fill_state"] == HALF_ESCAPE:
        return min(scan["half_at"] + 2, len(frame))
    return scan["cursor_offset"]
