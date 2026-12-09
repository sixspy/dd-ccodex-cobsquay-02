/* global Vue */
(function () {
  const { defineComponent } = Vue;

  const LoginView = defineComponent({
    name: "LoginView",
    props: ["api"],
    emits: ["login", "toast"],
    data() {
      return {
        username: "quay01",
        password: "quay01",
        loading: false,
        health: null,
      };
    },
    mounted() {
      this.api.health().then((h) => (this.health = h)).catch(() => {});
    },
    methods: {
      async submit() {
        this.loading = true;
        try {
          const user = await this.api.login(this.username, this.password);
          this.$emit("login", user);
        } catch (e) {
          this.$emit("toast", e.message || "登录失败");
        } finally {
          this.loading = false;
        }
      },
    },
    template: `
    <section class="panel login-panel">
      <h1>码头值班登录</h1>
      <p class="muted">账号 quay01 / quay01 · COBS/SLIP 填充帧遥测</p>
      <form class="form-grid" @submit.prevent="submit">
        <label>值班账号<input v-model="username" autocomplete="username" /></label>
        <label>口令<input v-model="password" type="password" autocomplete="current-password" /></label>
        <button class="primary" :disabled="loading">{{ loading ? '校验中…' : '进入控制台' }}</button>
      </form>
      <p class="footnote" v-if="health">服务状态 {{ health.status }} · 库 {{ health.db }}</p>
    </section>`,
  });

  const FeedView = defineComponent({
    name: "FeedView",
    props: ["api"],
    emits: ["toast"],
    data() {
      return {
        berths: [],
        feeds: [],
        form: { berth_id: 1, hoist_label: "HOIST-01", payload: "QCARGO-吊具姿态|北岸|序列001" },
        lastResult: null,
      };
    },
    async mounted() {
      await this.refresh();
    },
    methods: {
      async refresh() {
        try {
          const b = await this.api.berths();
          this.berths = b.items || [];
          if (this.berths.length && !this.form.berth_id) {
            this.form.berth_id = this.berths[0].id;
          }
          const f = await this.api.feeds();
          this.feeds = f.items || [];
        } catch (e) {
          this.$emit("toast", e.message);
        }
      },
      async submitFeed() {
        try {
          const res = await this.api.feed({
            berth_id: Number(this.form.berth_id),
            hoist_label: this.form.hoist_label,
            payload: this.form.payload,
          });
          this.lastResult = res;
          this.$emit("toast", res.ok ? "投喂成功，已生成 SLIP 帧" : "投喂失败");
          await this.refresh();
        } catch (e) {
          this.$emit("toast", e.message);
        }
      },
    },
    computed: {
      helpHtml() {
        return window.CobsquayHelp ? window.CobsquayHelp.renderHelp("feed") : "";
      },
    },
    template: `
    <section class="split">
      <div class="panel">
        <h2>吊次遥测投喂</h2>
        <p class="muted">明文载荷经 COBS 再 SLIP 封帧，供沙箱试解与正式升册。</p>
        <form class="form-grid" @submit.prevent="submitFeed">
          <label>泊位
            <select v-model="form.berth_id">
              <option v-for="b in berths" :key="b.id" :value="b.id">{{ b.code }} · {{ b.name }}</option>
            </select>
          </label>
          <label>吊具标号<input v-model="form.hoist_label" /></label>
          <label>载荷文本<textarea v-model="form.payload" rows="4"></textarea></label>
          <button class="primary">生成填充帧并入库</button>
        </form>
        <div v-if="lastResult && lastResult.ok" class="result-card">
          <h3>最近帧摘要</h3>
          <p>feed #{{ lastResult.feed_id }} · 长 {{ lastResult.stuffed_len }} 字节</p>
          <pre class="hex">{{ lastResult.stuffed_hex }}</pre>
        </div>
        <div v-html="helpHtml"></div>
      </div>
      <div class="panel table-panel">
        <h3>近期投喂</h3>
        <table>
          <thead><tr><th>ID</th><th>泊位</th><th>吊具</th><th>预览</th><th>时间</th></tr></thead>
          <tbody>
            <tr v-for="row in feeds" :key="row.id">
              <td>{{ row.id }}</td><td>{{ row.berth_code }}</td><td>{{ row.hoist_label }}</td>
              <td class="mono">{{ row.payload_preview }}</td><td>{{ row.created_at }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>`,
  });

  const SandboxView = defineComponent({
    name: "SandboxView",
    props: ["api"],
    emits: ["toast"],
    data() {
      return {
        feeds: [],
        frameHex: "",
        feedId: null,
        result: null,
        cuts: [],
        direction: "draft",
        halfBerth: 3,
        halfLabel: "HOIST-B1-02",
        halfResult: null,
        drafts: [],
      };
    },
    async mounted() {
      try {
        const f = await this.api.feeds();
        this.feeds = f.items || [];
        if (this.feeds[0]) {
          this.feedId = this.feeds[0].id;
          this.frameHex = this.feeds[0].stuffed_hex;
        }
        const c = await this.api.cuts();
        this.cuts = c.items || [];
        const d = await this.api.fillDirection();
        this.direction = d.direction;
        await this.loadDrafts();
      } catch (e) {
        this.$emit("toast", e.message);
      }
    },
    methods: {
      pickFeed(id) {
        const row = this.feeds.find((x) => x.id === id);
        if (row) this.frameHex = row.stuffed_hex;
      },
      async loadDrafts() {
        try {
          const d = await this.api.fillDrafts();
          this.drafts = d.items || [];
        } catch (e) {
          /* 无草稿时静默 */
        }
      },
      async runDecode() {
        try {
          this.result = await this.api.sandbox({ frame_hex: this.frameHex, feed_id: this.feedId });
          this.$emit("toast", this.result.decode_ok ? "沙箱试解通过" : "试解失败，见详情");
        } catch (e) {
          this.$emit("toast", e.message);
        }
      },
      async probeCut(id) {
        try {
          const r = await this.api.cutProbe(id, { frame_hex: this.frameHex });
          this.$emit("toast", "刀" + id + " → " + r.status);
        } catch (e) {
          this.$emit("toast", e.message);
        }
      },
      async feedHalf() {
        try {
          const r = await this.api.fillHalf({
            berth_id: Number(this.halfBerth),
            hoist_label: this.halfLabel,
          });
          this.halfResult = r;
          await this.loadDrafts();
          const state = r.scan ? r.scan.fill_state : "?";
          this.$emit(
            "toast",
            "半截流：" + state + " · 游标 " + (r.scan ? r.scan.cursor_offset : "?") +
              "/" + (r.scan ? r.scan.expected_total : "?")
          );
        } catch (e) {
          this.$emit("toast", e.message);
        }
      },
      async resumeDraft(row) {
        try {
          const r = await this.api.fillResume({ feed_id: row.feed_id });
          this.$emit("toast", r.ok ? "补齐后一次推进 序" + r.sequence_no : "补齐失败: " + r.error);
          await this.loadDrafts();
        } catch (e) {
          this.$emit("toast", e.message);
        }
      },
    },
    template: `
    <section class="panel">
      <h2>填充帧沙箱</h2>
      <p class="muted">在此试解 SLIP+COBS，不写正式吊次册；十五刀探测返回 pending。</p>
      <div class="sandbox-grid">
        <label>关联投喂
          <select v-model="feedId" @change="pickFeed(Number(feedId))">
            <option v-for="f in feeds" :key="f.id" :value="f.id">#{{ f.id }} {{ f.hoist_label }}</option>
          </select>
        </label>
        <label>帧十六进制<textarea v-model="frameHex" rows="6" class="mono"></textarea></label>
        <button class="primary" @click="runDecode">试解帧</button>
      </div>
      <div v-if="result" class="result-card" :class="{ ok: result.decode_ok, bad: !result.decode_ok }">
        <h3>试解结果</h3>
        <p>通过：{{ result.decode_ok ? '是' : '否' }}</p>
        <p v-if="result.slip_error">SLIP：{{ result.slip_error }}</p>
        <p v-if="result.cobs_error">COBS：{{ result.cobs_error }}</p>
        <p v-if="result.roundtrip">往返载荷 {{ result.roundtrip.payload_hex }}</p>
      </div>
      <div class="result-card bad" v-if="halfResult">
        <h3>ESC 半截 · 游标刻度</h3>
        <p>
          填充状态：<span class="pill bad">{{ halfResult.scan.fill_state }}</span>
          · 当班口径 <span class="pill warn">{{ direction === "halt" ? "甲 · 禁推进" : "乙 · 草稿补齐后一次推进" }}</span>
        </p>
        <p>游标 <b>{{ halfResult.scan.cursor_offset }}</b> / 帧长 <b>{{ halfResult.scan.expected_total }}</b>
          · 停在 ESC introducer 处
          <span class="pill bad" v-if="halfResult.scan.cursor_offset !== halfResult.scan.expected_total">游标未推满</span>
        </p>
        <p class="mono small">半截帧 {{ halfResult.frame_hex }}</p>
        <p v-if="halfResult.draft">未完成草稿：{{ halfResult.draft.caption }}</p>
        <div v-if="halfResult.fill_snapshot">
          <p>正式册：<span class="pill bad">{{ halfResult.fill_snapshot.faces.formal.display }}</span>
            · 线速稳面：<span class="pill bad">{{ halfResult.fill_snapshot.faces.lineperf.display }}</span></p>
        </div>
      </div>
      <div class="inline-form">
        <select v-model="halfBerth">
          <option :value="1">B-A1 北岸</option>
          <option :value="2">B-A2 北岸</option>
          <option :value="3">B-B1 南岸支线乙一</option>
          <option :value="4">B-C3 深槽</option>
        </select>
        <input v-model="halfLabel" placeholder="吊具标号" />
        <button class="primary" @click="feedHalf">投喂 QY-ESC-HALF-02 半截流</button>
      </div>
      <h3>填充草稿（未完成 / 已补齐）</h3>
      <table>
        <thead><tr><th>投喂</th><th>泊位</th><th>状态</th><th>游标</th><th>帧长</th><th>补齐</th></tr></thead>
        <tbody>
          <tr v-for="d in drafts" :key="d.id">
            <td>#{{ d.feed_id }}</td>
            <td>{{ d.berth_code }}</td>
            <td><span :class="['pill', d.status === 'resolved' ? 'ok' : 'bad']">{{ d.caption }}</span></td>
            <td>{{ d.cursor_offset }} / {{ d.expected_total }}</td>
            <td>{{ d.expected_total }}</td>
            <td>
              <button class="ghost" v-if="d.status !== 'resolved'" @click="resumeDraft(d)">补齐并一次推进</button>
              <span v-else class="pill ok">序 {{ d.resolved_entry_id }}</span>
            </td>
          </tr>
        </tbody>
      </table>
      <div class="cuts-grid">
        <button v-for="c in cuts" :key="c.cut_id" class="ghost" @click="probeCut(c.cut_id)">
          刀{{ c.cut_id }} {{ c.title }}
        </button>
      </div>
    </section>`,
  });

  const FormalView = defineComponent({
    name: "FormalView",
    props: ["api"],
    emits: ["toast"],
    data() {
      return {
        items: [],
        feedId: "",
        versionId: 1,
        notice: "",
        halfCount: 0,
      };
    },
    async mounted() {
      await this.load();
    },
    methods: {
      async load() {
        try {
          const res = await this.api.formalList();
          this.items = res.items || [];
          this.halfCount = 0;
        } catch (e) {
          this.$emit("toast", e.message);
        }
      },
      async commit() {
        this.notice = "";
        try {
          const res = await this.api.formalCommit({
            feed_id: Number(this.feedId),
            frame_version_id: Number(this.versionId),
          });
          if (!res.ok && res.error === "esc_half_no_advance") {
            this.notice = "ESC 半截：游标冻结，正式吊次册零增；请到填充帧沙箱补齐草稿后再推进。";
          }
          this.$emit("toast", res.ok ? "已写入正式册 序" + res.sequence_no : res.error || "失败");
          await this.load();
        } catch (e) {
          this.$emit("toast", e.message);
        }
      },
      async inspect(feedId) {
        try {
          const r = await this.api.fillSnapshot(feedId);
          if (!r.ok) {
            this.notice = "投喂 #" + feedId + " 暂无填充快照";
            return;
          }
          const f = r.snapshot.faces;
          this.notice =
            "投喂 #" + feedId + " · 沙箱 " + f.sandbox.fill_display +
            " · 正式册 " + f.formal.display + " · 线速 " + f.lineperf.display;
        } catch (e) {
          this.$emit("toast", e.message);
        }
      },
    },
    template: `
    <section class="panel">
      <h2>正式吊次册</h2>
      <p class="muted">仅 decode 通过且版本已登记之投喂可升册。</p>
      <div class="inline-form">
        <label>投喂 ID<input v-model="feedId" /></label>
        <label>帧版本<input v-model="versionId" type="number" min="1" /></label>
        <button class="primary" @click="commit">确认升册</button>
        <button class="ghost" @click="load">刷新</button>
        <button class="ghost" @click="inspect(Number(feedId))">查填充快照</button>
      </div>
      <p class="muted" v-if="notice">{{ notice }}</p>
      <table>
        <thead><tr><th>序</th><th>泊位</th><th>吊具</th><th>版本</th><th>载荷</th><th>时间</th></tr></thead>
        <tbody>
          <tr v-for="row in items" :key="row.id">
            <td>{{ row.sequence_no }}</td>
            <td>{{ row.berth_code }}</td>
            <td>{{ row.hoist_label }}</td>
            <td>{{ row.version_label }}</td>
            <td class="mono">{{ row.payload_hex }}</td>
            <td>{{ row.committed_at }}</td>
          </tr>
        </tbody>
      </table>
    </section>`,
  });

  const RefuseView = defineComponent({
    name: "RefuseView",
    props: ["api"],
    emits: ["toast"],
    data() {
      return { items: [], summary: {}, probeHex: "c0c0" };
    },
    async mounted() {
      await this.reload();
    },
    methods: {
      async reload() {
        try {
          const res = await this.api.refuseList();
          this.items = res.items || [];
          this.summary = res.summary || {};
        } catch (e) {
          this.$emit("toast", e.message);
        }
      },
      async probe() {
        try {
          await this.api.refuseProbe({ frame_hex: this.probeHex, source: "ui" });
          this.$emit("toast", "已探测帧");
          await this.reload();
        } catch (e) {
          this.$emit("toast", e.message);
        }
      },
    },
    template: `
    <section class="panel">
      <h2>拒帧廊</h2>
      <p class="muted">展示被拒帧与原因，禁止与正式册混读假绿。</p>
      <p>累计 {{ summary.total || 0 }} 条</p>
      <div class="inline-form">
        <input v-model="probeHex" class="mono wide" />
        <button @click="probe">探测并登记</button>
      </div>
      <table>
        <thead><tr><th>来源</th><th>原因</th><th>说明</th><th>帧</th></tr></thead>
        <tbody>
          <tr v-for="row in items" :key="row.id">
            <td>{{ row.source }}</td>
            <td><span class="pill bad">{{ row.display_status }}</span></td>
            <td>{{ row.reason_text }}</td>
            <td class="mono small">{{ row.frame_hex }}</td>
          </tr>
        </tbody>
      </table>
    </section>`,
  });

  const LinePerfView = defineComponent({
    name: "LinePerfView",
    props: ["api"],
    emits: ["toast"],
    data() {
      return {
        board: { samples: [], aggregate: {} },
        form: { berth_id: 3, bps: 96000, budget_bps: 96000, feed_id: "" },
        berths: [],
      };
    },
    async mounted() {
      try {
        const b = await this.api.berths();
        this.berths = b.items || [];
      } catch (e) {
        /* ignore */
      }
      await this.refresh();
    },
    methods: {
      async refresh() {
        try {
          this.board = await this.api.lineBoard();
        } catch (e) {
          this.$emit("toast", e.message);
        }
      },
      async sample() {
        try {
          const body = {
            berth_id: Number(this.form.berth_id),
            bps: Number(this.form.bps),
            budget_bps: Number(this.form.budget_bps),
          };
          if (this.form.feed_id !== "" && this.form.feed_id !== null) {
            body.feed_id = Number(this.form.feed_id);
          }
          const res = await this.api.lineSample(body);
          this.$emit(
            "toast",
            res.stable ? "已记录线速采样 · 稳定" : "已记录线速采样 · " + (res.fill_state === "half_escape" ? "填充半截不可标稳" : "越阈")
          );
          await this.refresh();
        } catch (e) {
          this.$emit("toast", e.message);
        }
      },
    },
    template: `
    <section class="panel">
      <h2>线速稳定板</h2>
      <p class="muted">对比预算线速与实测，越阈不得标齐套绿。</p>
      <div class="stats">
        <div class="stat">均值 {{ Number(board.aggregate.avg_bps || 0).toFixed(0) }} bps</div>
        <div class="stat">峰值 {{ Number(board.aggregate.peak_bps || 0).toFixed(0) }} bps</div>
        <div class="stat">越阈次数 {{ board.aggregate.over_count || 0 }}</div>
      </div>
      <div class="inline-form">
        <select v-model="form.berth_id">
          <option v-for="b in berths" :key="b.id" :value="b.id">{{ b.code }}</option>
        </select>
        <input v-model="form.bps" type="number" placeholder="实测 bps" />
        <input v-model="form.budget_bps" type="number" placeholder="预算 bps" />
        <input v-model="form.feed_id" placeholder="关联投喂ID（半截必填）" />
        <button class="primary" @click="sample">录入采样</button>
      </div>
      <table>
        <thead><tr><th>泊位</th><th>实测</th><th>预算</th><th>填充面</th><th>稳定</th><th>齐套</th><th>时间</th></tr></thead>
        <tbody>
          <tr v-for="s in board.samples" :key="s.id">
            <td>{{ s.berth_code }}</td>
            <td>{{ s.bps }}</td>
            <td>{{ s.budget_bps }}</td>
            <td>
              <span :class="['pill', s.fill_state === 'half_escape' ? 'bad' : 'ok']">
                {{ s.fill_state === 'half_escape' ? '半截未补齐' : '填充完整' }}
              </span>
            </td>
            <td>{{ s.stable_label }}</td>
            <td><span :class="['pill', s.kit_green && s.stable ? 'ok' : 'warn']">{{ s.kit_label }}</span></td>
            <td>{{ s.sampled_at }}</td>
          </tr>
        </tbody>
      </table>
    </section>`,
  });

  window.CobsquayViews = {
    LoginView,
    FeedView,
    SandboxView,
    FormalView,
    RefuseView,
    LinePerfView,
  };
})();