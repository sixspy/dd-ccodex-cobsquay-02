# cobsquay 十五刀（填充帧 · 仅 stuffing 线）

默认行为：`POST /api/cuts/{id}/probe` 返回 `pending`，不写正式吊次册。

| 刀号 | 切口 | 说明 |
| --- | --- | --- |
| 1 | END缺失 | END 字节缺失禁出正式吊次 |
| 2 | ESC半截 | ESC 半截禁推进填充游标（编号 cobsquay-02：主链路已落地，见下） |
| 3 | 双END空帧 | 双 END 空帧禁计有效吊次 |
| 4 | 填充回绕 | 填充回绕声称禁并入确认窗 |
| 5 | 内嵌END未转义 | 载荷内嵌 END 未转义禁吞并 |
| 6 | COBS码点越界 | COBS 码点越界禁解析 |
| 7 | 帧尾垃圾 | 帧尾垃圾禁并入正式册 |
| 8 | 交错ESC双写 | 交错 ESC 序列禁双写正式区 |
| 9 | 版本未登记 | 版本未登记禁升册 |
| 10 | 填充长度谎称 | 填充长度谎称禁跳游标 |
| 11 | 断在ESC边界 | 断在 ESC 边界禁半转义入册 |
| 12 | 双沙箱争用 | 双沙箱争用禁双成正式 |
| 13 | 吊次日志半写恢复 | 吊次日志半写恢复禁丢已确认序 |
| 14 | 线速预算越阈齐套绿 | 线速预算越阈禁标齐套绿 |
| 15 | 拒帧廊混读假绿 | 拒帧廊混读假绿 |

## 刀2 · cobsquay-02「ESC半截禁推进填充游标」

复现样本 `QY-ESC-HALF-02`：明文 → COBS → SLIP 后，流截断在 ESC introducer（`0xDB`）处。

- 游标面（`backend/cobsquay/fill/scanner.py`）：半截时 `cursor_offset` 冻结于 ESC 下标，`expected_total` 为实收帧长，刻度露缺口，绝不吞 ESC 及“假想后继”。
- 当班口径（`COBSQUAY_FILL_DIRECTION`，默认 `draft`，一经选定不许改口）：
  - **甲 `halt`**：半截流游标停住，拒帧廊挂账（`esc_truncated`），正式吊次册零增；普通升册被 `esc_half_no_advance` 拒绝；人工补齐（`/fill/resolve`）后才一次推进。
  - **乙 `draft`**：半截只留填充帧沙箱「未完成草稿」，补齐前不推进；补齐后一次推进（`fill_advance_locks` 争用闸 + `UNIQUE(feed_id)`），半截本身不得入正式册。
- 三面同源（`fill_snapshots` 同一行）：填充帧沙箱 / 线速稳定板 / 正式吊次册 均读该行；半截未补齐时稳定板不得标稳、不得齐套绿，缺一处仍假绿视为未完成。
- 接口：`GET /api/hoist/fill/direction`、`POST /api/hoist/fill/half`、`GET /api/hoist/fill/snapshot/{feed_id}`、`GET /api/hoist/fill/latest`、`GET /api/hoist/fill/drafts`、`POST /api/hoist/fill/resume`、`POST /api/hoist/fill/resolve`。
- 测试：`tests/test_cut02_fill_cursor.py`（扫描面 / 甲乙双路径 / 并发争用 / 线速假稳 / 拒帧廊同源 / API 端到端）。