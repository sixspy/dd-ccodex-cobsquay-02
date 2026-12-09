/* global window */
(function () {
  const HELP = {
    feed: {
      title: "吊次遥测投喂说明",
      lines: [
        "值班员输入明文吊具遥测或 hex: 前缀十六进制。",
        "服务端先对载荷做 COBS，再按 SLIP 规则用 END/ESC 封帧。",
        "生成结果写入 telemetry_feeds，供沙箱试解与正式升册选择。",
        "若载荷内含 0xC0，必须在 SLIP 层转义为 DB DC，否则试解失败。",
        "COBS 层消除零字节，解码端以距离码还原原始字节序列。",
      ],
    },
    sandbox: {
      title: "填充帧沙箱说明",
      lines: [
        "沙箱只写入 sandbox_runs，不会直接改动正式吊次册。",
        "试解顺序：校验 SLIP 边界与转义，再对内层做 COBS 解码。",
        "ESC 半截（刀2）：游标停在 ESC introducer 处，不推进、不自蹭。",
        "乙路径把半截留在本页「未完成草稿」，补齐后由草稿表一次推进。",
        "decode_ok 为 false 时，请到拒帧廊查看登记原因。",
      ],
    },
    formal: {
      title: "正式吊次册说明",
      lines: [
        "升册前要求帧版本已在 frame_versions 登记且 registered=1。",
        "升册会再次做往返 decode，失败则写入拒帧廊并中止。",
        "ESC 半截流不得直接升册（刀2）；补齐前正式册零增。",
        "同一投喂只许升册一次，补齐后的“一次推进”同样受约束。",
        "升册成功后 payload_hex 为原始载荷十六进制留档。",
      ],
    },
    refuse: {
      title: "拒帧廊说明",
      lines: [
        "展示所有被拒帧与 reason_code，禁止与正式册混读假绿。",
        "手动探测可把可疑帧登记入库，便于当班复盘。",
        "常见原因：缺 END、ESC 半截、COBS 码点越界、帧尾垃圾。",
        "种子数据含双 END 空帧样例，不计有效吊次。",
        "UI 上以红色 pill 标识拒收状态，正式册不在此页展示。",
      ],
    },
    lineperf: {
      title: "线速稳定板说明",
      lines: [
        "按泊位录入实测 bps，与车道缺省预算比较。",
        "北岸干线默认预算 128kbps，南岸支线 96kbps，深槽 160kbps。",
        "stable 为 false 时 kit_green 必须为 false（刀14）。",
        "关联投喂时以填充快照为准：ESC 半截未补齐不得标稳（刀2 线速假稳面）。",
        "齐套绿仅表示线速未越阈，不代表正式吊次已全部升册。",
      ],
    },
  };

  function renderHelp(key) {
    const block = HELP[key];
    if (!block) {
      return "";
    }
    const items = block.lines.map((l) => "<li>" + l + "</li>").join("");
    return (
      '<aside class="help-panel"><h4>' +
      block.title +
      "</h4><ul>" +
      items +
      "</ul></aside>"
    );
  }

  window.CobsquayHelp = { HELP, renderHelp };
})();