/* 槽位看板：老化架整批上架场景的主视图
 *
 * 与单台页面的分工：
 *   单台页（/web/）       —— 深度调试一台，看实时日志、勾选测试项
 *   槽位看板（本页）      —— 一屏看全部槽位状态，整批提交、批次追踪
 *
 * 数据来源刻意只用现有端点（/api/duts、/api/runs、/api/lots），
 * 不额外增加后端接口，避免两套数据口径。
 */

/* 基础工具（$ / esc / toast / api / badge / fmtTime）来自 common.js */

const S = {
  duts: [],
  dutById: {},         // dut_id -> 机位信息（分组时查默认套件）
  runByDut: {},        // dut_id -> 最新一条 run
  fctByDut: {},        // dut_id -> 该机位最近一次 FCT run（KK 阶段仍要显示 FCT 结果）
  lotByRun: {},        // run_id -> lot_id（用于跳转）
  selected: new Set(),
  sns: {},             // dut_id -> SN
  suites: [],
  perRow: 10,          // 单排槽位个数（仅在机位没分配槽位时用于本地排版）
  rack: { rows: 4, cols: 10, name: "A" },  // 服务端机架尺寸（机位配置页维护）
  flash: "",           // 刚扫入的槽位，短暂高亮
  pollTimer: null,
};

/* ---------------- 槽位编号（老化架位置） ----------------
 * 两种来源，优先级从高到低：
 *   1. 机位档案里的 slot_code（机位配置页分配，服务端为准）—— 这才是"物理位置"
 *   2. 没有分配槽位的机位：按机位列表顺序 + 本地"单排个数"换算（兼容老配置）
 * 用位置而不是"扫码先后"：同一块板扫两次不会改名，报告也永远对得上物理位置。
 */
const PER_ROW_KEY = "moc_per_row";
const PER_ROW_DEFAULT = 10;
const PER_ROW_MAX = 40;

/** 是否已经用上服务端分配的槽位（有一个机位带 slot_code 就算） */
function useServerSlots() {
  return S.duts.some((d) => d.slot_code);
}

function normPerRow(v) {
  const n = parseInt(v, 10);
  if (!Number.isFinite(n) || n < 1) return PER_ROW_DEFAULT;
  return Math.min(PER_ROW_MAX, n);
}

/** 返回 dut_id -> "R1-S1" 的映射 */
function slotCodeMap() {
  const map = {};
  const taken = new Set();
  for (const d of S.duts) {
    if (d.slot_code) { map[d.dut_id] = d.slot_code; taken.add(d.slot_code); }
  }
  // 没分配槽位的接着往后排，跳过已被占用的位置，避免两个机位抢同一格
  const n = normPerRow(S.perRow);
  let idx = 0;
  for (const d of S.duts) {
    if (map[d.dut_id]) continue;
    let code;
    do {
      code = `R${Math.floor(idx / n) + 1}-S${(idx % n) + 1}`;
      idx += 1;
    } while (taken.has(code));
    map[d.dut_id] = code;
    taken.add(code);
  }
  return map;
}

function slotCodeOf(dutId) {
  return slotCodeMap()[dutId] || "";
}

/* ---------------- 加载 ---------------- */

async function loadSuites() {
  try {
    const d = await api("/api/suites");
    S.suites = d.suites || [];
    $("f-suite").innerHTML = '<option value="">各机位默认</option>' +
      S.suites.map((s) => `<option value="${esc(s.suite)}">${esc(s.suite)}</option>`).join("");
  } catch (e) { /* 静默 */ }
}

async function loadDuts() {
  const d = await api("/api/duts");
  S.duts = (d.duts || []).filter((x) => x.enabled);
  S.dutById = {};
  for (const x of S.duts) S.dutById[x.dut_id] = x;
  S.rack = d.rack || { rows: 4, cols: 10, name: "A" };
}

async function loadRuns() {
  // 两段式批次里每台有两条 run（FCT / KK），所以条数要比机位数翻倍，
  // 否则 KK 阶段只能拉到 KK run，FCT 的结论就丢了（fctByDut 会全空）。
  const need = Math.min(Math.max(40, S.duts.length * 2), 200);
  const d = await api(`/api/runs?limit=${need}`);
  const map = {};
  const fctMap = {};
  for (const r of d.runs || []) {
    // 列表按 created_at 倒序，第一次遇到的就是该机位最新的一条
    if (!map[r.dut_id]) map[r.dut_id] = r;
    // 两段式批次里同一机位有两条 run，单独记住 FCT 那条，
    // 便于在 KK 阶段仍能显示「FCT 已通过」
    if (r.stages !== "kk" && !fctMap[r.dut_id]) fctMap[r.dut_id] = r;
    if (r.lot_id) S.lotByRun[r.id] = r.lot_id;
  }
  S.runByDut = map;
  S.fctByDut = fctMap;
}

/* 批次进度文案：两段式批次要能看出「FCT 过多少 → KK 过多少」，
 * 这比单纯一个 "35/40 通过" 有用得多 —— 现场据此判断是设计问题还是老化问题。 */
function stageText(c) {
  const f = c.fct || {};
  const k = c.kk || {};
  const fTotal = ["pass", "fail", "stopped", "error", "interrupted", "running", "pending"]
    .reduce((a, x) => a + (f[x] || 0), 0);
  const kTotal = ["pass", "fail", "stopped", "error", "interrupted", "running", "pending"]
    .reduce((a, x) => a + (k[x] || 0), 0);
  if (c.need_kk) {
    const kkPart = kTotal ? `KK ${k.pass || 0}/${kTotal}` : "KK 待开始";
    return `FCT ${f.pass || 0}/${fTotal} · ${kkPart}`;
  }
  return `${c.pass || 0}/${c.total || 0} 通过`;
}

async function loadLots() {
  try {
    const d = await api("/api/lots?limit=8");
    const s = d.summary || {};
    $("lot-summary").textContent =
      `共 ${s.total || 0} 批 · 进行中 ${s.running || 0} · 通过 ${s.pass || 0} · 未通过 ${s.fail || 0}`;
    const items = d.lots || [];
    if (!items.length) {
      $("lot-list").innerHTML = '<div class="muted pad">还没有批次记录</div>';
      return;
    }
    $("lot-list").innerHTML = items.map((lot) => {
      const c = lot.counts || {};
      return `<div class="lot-row">
        <div class="lot-main">
          <span class="mono">${esc(lot.id)}</span>
          <span>${esc(lot.name)}</span>
        </div>
        <div class="lot-stats">
          <span class="badge ${esc(lot.status)}">${esc(lot.status)}</span>
          <span class="muted">${esc(stageText(c))}</span>
          <span class="muted">${esc((lot.created_at || "").replace("T", " "))}</span>
          <a class="link" href="/web/grid.html?lot=${encodeURIComponent(lot.id)}">定位槽位</a>
        </div>
      </div>`;
    }).join("");
  } catch (e) {
    $("lot-summary").textContent = "批次加载失败";
  }
}

/* ---------------- 渲染 ---------------- */

function slotState(dut) {
  const run = S.runByDut[dut.dut_id];
  if (!run) return { key: "idle", label: "空闲", run: null };
  const st = run.status || "";
  if (st === "running") return { key: "running", label: "运行中", run };
  if (st === "pending") return { key: "pending", label: "排队中", run };
  if (st === "pass") return { key: "pass", label: "通过", run };
  if (st === "fail") return { key: "fail", label: "未通过", run };
  if (st === "error") return { key: "fail", label: "异常", run };
  if (st === "stopped") return { key: "warn", label: "已停止", run };
  return { key: "idle", label: st || "空闲", run };
}

function emptySlot(code) {
  return `<div class="slot empty" title="空槽位 ${esc(code)}（点此去机位配置投入设备）"
       onclick="location.href='/web/duts.html'">
    <div class="slot-top"><span class="slot-code mono">${esc(code)}</span></div>
    <div class="slot-name muted">空槽位</div>
    <div class="slot-state muted">未投入设备</div>
    <div class="slot-actions"></div>
  </div>`;
}

function renderSlots() {
  const box = $("slots");
  if (!S.duts.length) {
    box.innerHTML = '<div class="slots-empty muted">还没有启用的机位 —— ' +
      '<a class="link" href="/web/duts.html">去机位配置添加</a></div>';
    return;
  }
  const codes = slotCodeMap();
  const byCode = {};
  for (const d of S.duts) byCode[codes[d.dut_id]] = d;

  // 尺寸口径：机位一旦分配了槽位，就按服务端机架尺寸画满格子（空槽位也显示，
  // 否则"这里本该有一台"看不出来）；全都没分配时才退回本地"单排个数"。
  let rows = S.rack.rows || 4;
  let cols = S.rack.cols || normPerRow(S.perRow);
  if (!useServerSlots()) {
    cols = normPerRow(S.perRow);
    rows = Math.max(1, Math.ceil(S.duts.length / cols));
  } else {
    // 机位分配的槽位超出机架尺寸时，自动扩到能容纳的最大排/列，
    // 不然刚配好的机位会蒸发在视野外
    let maxR = 0, maxC = 0;
    for (const c of Object.keys(byCode)) {
      const m = /^R(\d+)-S(\d+)$/.exec(c);
      if (m) { maxR = Math.max(maxR, +m[1]); maxC = Math.max(maxC, +m[2]); }
    }
    rows = Math.max(rows, maxR);
    cols = Math.max(cols, maxC);
  }

  const out = [];
  for (let r = 1; r <= rows; r++) {
    const cells = [];
    for (let c = 1; c <= cols; c++) {
      const code = `R${r}-S${c}`;
      const dut = byCode[code];
      cells.push(dut ? slotCard(dut, code) : emptySlot(code));
    }
    const filled = cells.filter((h) => !h.includes("slot empty")).length;
    out.push(`
      <div class="rack-row">
        <div class="row-tag mono" title="第 ${r} 排（${filled} 台）">R${r}</div>
        <div class="rack-cells" style="grid-template-columns:repeat(${cols}, minmax(96px, 1fr))">
          ${cells.join("")}
        </div>
      </div>`);
  }
  box.innerHTML = out.join("");

  // 机位已按服务端槽位排布时，"单排个数"由「机位配置」决定，这里禁掉输入框 ——
  // 两个地方都能改，迟早互相打脸
  const el = $("f-perrow");
  if (el) {
    if (useServerSlots()) {
      el.value = String(S.rack.cols || S.perRow);
      el.disabled = true;
      el.title = `机架尺寸已在「机位配置」中设定（${S.rack.rows} 排 × ${S.rack.cols} 列）`;
    } else {
      el.disabled = false;
      el.title = "一排能放几台 DUT（机位未分配槽位时用于本地排版）";
    }
  }
}

function slotCard(dut, code) {
  const st = slotState(dut);
  const on = S.selected.has(dut.dut_id);
  const sn = S.sns[dut.dut_id] || "";
  // KK 阶段：附一句 FCT 结论，否则看不出这台是"筛过才进来的"
  const fctRun = S.fctByDut[dut.dut_id];
  const fctTag = (st.run && st.run.stages === "kk" && fctRun)
    ? `<span class="slot-fct ${esc(fctRun.status)}">FCT ${esc(fctRun.status)}</span>`
    : "";
  // 运行中才显示"当前用例 + 已耗时"：这是产线上最常盯的两个数字
  const running = st.run && (st.run.status === "running" || st.run.status === "pending");
  const sub = running
    ? `<div class="slot-sub">
         <span class="slot-case" title="${esc(st.run.current_test || "")}">${
           esc(st.run.current_test || (st.run.status === "pending" ? "排队中" : "启动中…"))
         }</span>
         <span class="slot-elapsed">${esc(fmtElapsed(st.run.started_at))}</span>
       </div>`
    : "";
  const flash = S.flash === dut.dut_id ? " flash" : "";
  return `<div class="slot ${st.key} ${on ? "on" : ""} ${dut.busy ? "busy" : ""}${flash}"
       data-dut="${esc(dut.dut_id)}"
       title="${esc(dut.dut_id)}${dut.os_ip ? " · " + esc(dut.os_ip) : ""}">
    <div class="slot-top">
      <input type="checkbox" ${dut.busy ? "disabled" : ""} ${on ? "checked" : ""}
             title="${dut.busy ? "正在执行测试，无法提交新任务" : ""}"
             onclick="toggleSel('${esc(dut.dut_id)}', this.checked)">
      <span class="slot-code mono">${esc(code || "-")}</span>
    </div>
    <div class="slot-name mono" title="${esc(dut.dut_id)}">${esc(dut.dut_id)}</div>
    <div class="slot-state"><span class="dot"></span>${esc(st.label)}${fctTag}</div>
    ${sub}
    <div class="slot-sn">${sn ? esc(sn) : '<span class="muted">未填 SN</span>'}</div>
    <div class="slot-actions">
      ${st.run ? `<a class="link" href="/web/?run=${encodeURIComponent(st.run.id)}">日志</a>` : ""}
      ${st.run && st.run.report_dir ? `<a class="link" href="/api/runs/${encodeURIComponent(st.run.id)}/report" target="_blank">报告</a>` : ""}
    </div>
  </div>`;
}

/* ---------------- 选择 ---------------- */

function toggleSel(dut, on) {
  // checkbox 已 disabled，这里再挡一层：程序化调用或状态过期时也不能选中占用的机位
  const d = S.dutById[dut];
  if (on && d && d.busy) {
    toast(`${dut} 正在执行测试，无法加入本批次`, "err");
    renderSlots();
    return;
  }
  if (on) S.selected.add(dut); else S.selected.delete(dut);
  renderSlots();
  updateSubmitBtn();
}

function selectAll() {
  // 只选可下发的机位：占用中的勾上也提交不了，还会让"全选"名不副实
  S.selected = new Set(S.duts.filter((d) => !d.busy).map((d) => d.dut_id));
  renderSlots();
  updateSubmitBtn();
  const skipped = S.duts.filter((d) => d.busy).length;
  if (skipped) toast(`已排除 ${skipped} 台正在执行的机位`, "ok");
}

function clearAll() {
  S.selected.clear();
  renderSlots();
  updateSubmitBtn();
}

/* 清空"投入"：SN 和勾选一起清。现场扫错一块板时用得上 ——
 * 单独清 SN 没法做，因为扫错的往往就那一块，逐台点反而更麻烦。 */
function clearIntake() {
  if (!Object.keys(S.sns).length && !S.selected.size) return;
  S.sns = {};
  S.selected.clear();
  S.flash = "";
  renderSlots();
  updateSubmitBtn();
  $("scan-hint").textContent = "已清空投入记录";
}

/* ---------------- 按套件自动分组 ----------------
 * 一个批次只能有一个 suite 和一个 kk_version。而 kk_version 直接决定 KK 包和
 * 老化时长（MOC1.5 约 4 小时、MOC2.0 约 9~10 小时），混架硬塞进一个批次
 * 会让一半板子跑错版本。
 *
 * 规则：
 *   - 用户显式选了套件 → 视为"强制统一"，不拆分（他自己负责）
 *   - 套件留「各机位默认」→ 按各 profile 的 suite 自动拆成多个批次
 *   - 每个批次按套件推断 kk_version（v1.5→moc15，其余→moc20）
 */

function kkVersionFor(suite) {
  const s = String(suite || "").toLowerCase();
  if (s.includes("1.5") || s.includes("moc15") || s.includes("v1_5")) return "moc15";
  return "moc20";
}

function computeGroups() {
  // 占用中的机位一律不参与分组（勾选时已禁用，这里再兜一层，
  // 防止"勾选后该机位被另一个页面提交了"这种竞态）
  const ids = Array.from(S.selected).filter((id) => !(S.dutById[id] || {}).busy);
  const chosen = $("f-suite").value;
  if (chosen) {
    return { groups: ids.length ? [{ suite: chosen, duts: ids }] : [], noSuite: [] };
  }
  const map = new Map();
  const noSuite = [];
  for (const id of ids) {
    const s = (S.dutById[id] || {}).suite || "";
    if (!s) {
      noSuite.push(id);
      continue;
    }
    if (!map.has(s)) map.set(s, []);
    map.get(s).push(id);
  }
  return { groups: Array.from(map, ([suite, ds]) => ({ suite, duts: ds })), noSuite };
}

function updateSubmitBtn() {
  const n = S.selected.size;
  $("btn-submit").textContent = n ? `提交选中 ${n} 台` : "提交选中";
  $("btn-submit").disabled = n === 0;

  const { groups, noSuite } = computeGroups();
  const parts = [];
  if (groups.length > 1) {
    parts.push(`将拆为 ${groups.length} 批：`
      + groups.map((g) => `${g.suite} ${g.duts.length} 台`).join(" · "));
  }
  if (noSuite.length) parts.push(`${noSuite.length} 台未配置默认套件`);
  $("group-hint").textContent = parts.join("；");
  $("group-hint").className = "group-hint" + (noSuite.length ? " warn" : "");
}

/* ---------------- 单排槽位个数 ----------------
 * 老化架的排布因场地而异（常见 8/10/20 一放），所以让现场自己填。
 * 存 localStorage：同一台机器上的看板不用每次重设。
 */
function loadPerRow() {
  let v = 0;
  try {
    v = parseInt(localStorage.getItem(PER_ROW_KEY) || "0", 10) || 0;
  } catch (e) {
    v = 0;
  }
  S.perRow = v > 0 ? normPerRow(v) : PER_ROW_DEFAULT;
  const el = $("f-perrow");
  if (el) el.value = String(S.perRow);
}

function bindPerRow() {
  const el = $("f-perrow");
  if (!el) return;
  // 用 change 而不是 input：敲"20"时不会先按"2"重排一次
  el.addEventListener("change", () => {
    S.perRow = normPerRow(el.value);
    el.value = String(S.perRow);
    try {
      localStorage.setItem(PER_ROW_KEY, String(S.perRow));
    } catch (e) { /* 隐私模式写不了，忽略 */ }
    renderSlots();
    const rows = Math.max(1, Math.ceil(S.duts.length / S.perRow));
    $("scan-hint").textContent = S.duts.length
      ? `单排 ${S.perRow} 个，共 ${rows} 排`
      : "";
  });
}

/* ---------------- 扫码投入 ----------------
 * 现场流程：把板子插进老化架，扫一下 SN。扫码器就是键盘输入 + 回车。
 * 每扫一台，占掉"下一个空槽位"，槽位名由位置换算（R 行 - S 列）。
 * 空位顺序固定为 R1-S1 → R1-S2 … → R2-S1，所以同一个位置不会因为
 * 扫码先后而改名。
 */
function bindScan() {
  const input = $("scan-input");
  input.addEventListener("keydown", (e) => {
    if (e.key !== "Enter") return;
    e.preventDefault();
    const sn = input.value.trim();
    if (!sn) return;

    const target = S.duts.find((d) => !S.sns[d.dut_id]);
    if (!target) {
      toast(`槽位已满（${S.duts.length} 个），请先清空或增加机位配置`, "err");
      return;
    }
    // 重复扫同一块板：挡掉，避免两个槽位挂着同一个 SN 跑出两份报告
    const dup = S.duts.find((d) => S.sns[d.dut_id] === sn);
    if (dup) {
      toast(`SN ${sn} 已在 ${slotCodeOf(dup.dut_id)}（${dup.dut_id}），未重复投入`, "err");
      input.select();
      return;
    }

    S.sns[target.dut_id] = sn;
    if (!target.busy) S.selected.add(target.dut_id);   // 扫进来即纳入本批次
    input.value = "";
    S.flash = target.dut_id;
    renderSlots();
    updateSubmitBtn();

    const code = slotCodeOf(target.dut_id);
    const left = S.duts.filter((d) => !S.sns[d.dut_id]).length;
    $("scan-hint").textContent =
      `已投入 ${code}（${target.dut_id}），还剩 ${left} 个空槽`;
    // 扫完把焦点留在扫码框，产线上可以连续扫不用碰鼠标
    input.focus();
    setTimeout(() => {
      if (S.flash === target.dut_id) {
        S.flash = "";
        renderSlots();
      }
    }, 1500);
  });
}

/* ---------------- 提交 ---------------- */

async function submitLot() {
  if (!S.selected.size) return;
  const stages = [];
  if ($("f-fct").checked) stages.push("fct");
  if ($("f-kk").checked) stages.push("kk");
  if (!stages.length) {
    toast("至少要选一个阶段", "err");
    return;
  }

  const { groups, noSuite } = computeGroups();
  if (noSuite.length) {
    toast(`这些机位没有配置默认套件：${noSuite.slice(0, 3).join("、")}`
      + `${noSuite.length > 3 ? " 等" : ""}，请在 profile 里补 suite 或手动指定套件`, "err");
    return;
  }
  if (!groups.length) return;

  const mode = $("f-mode").value;
  const sns = {};
  for (const d of S.selected) if (S.sns[d]) sns[d] = S.sns[d];

  if (mode === "formal") {
    const missing = Array.from(S.selected).filter((d) => !sns[d]);
    if (missing.length) {
      toast(`formal 模式需要 SN：还有 ${missing.length} 台未填（${missing.slice(0, 3).join(", ")}…）`, "err");
      return;
    }
  }

  const chosenKk = $("f-kkver").value;
  const baseName = $("lot-name").value.trim();

  $("btn-submit").disabled = true;
  const created = [];
  const failures = [];
  try {
    for (const g of groups) {
      const kkver = stages.includes("kk") ? (chosenKk || kkVersionFor(g.suite)) : null;
      const name = baseName
        ? (groups.length > 1 ? `${baseName} · ${g.suite}` : baseName)
        : null;
      try {
        const r = await api("/api/lots", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            dut_ids: g.duts,
            sns: Object.keys(sns).length ? sns : null,
            name,
            suite: g.suite,
            test_mode: mode,
            stages,
            kk_version: kkver,
            skip_env_check: $("f-skipenv").checked,
          }),
        });
        created.push({
          suite: g.suite,
          lot: r.lot_id,
          ok: (r.created || []).length,
          bad: (r.errors || []).length,
          skipped: (r.skipped || []).length,
        });
      } catch (e) {
        failures.push(`${g.suite}: ${e.message}`);
      }
    }

    if (failures.length && !created.length) {
      toast(`提交失败：${failures.join("；")}`, "err");
    } else if (failures.length) {
      toast(`部分成功：${created.map((c) => `${c.suite} ${c.ok}台`).join(" · ")}；失败 ${failures.join("；")}`, "err");
    } else {
      const totalOk = created.reduce((a, c) => a + c.ok, 0);
      const totalSkip = created.reduce((a, c) => a + c.skipped, 0);
      const totalBad = created.reduce((a, c) => a + c.bad, 0);

      let msg = created.length === 1
        ? `批次 ${created[0].lot}：${totalOk} 台已提交（${created[0].suite}）`
        : `已创建 ${created.length} 个批次：` + created.map((c) => `${c.suite} ${c.ok}台`).join(" · ");
      const extra = [];
      if (totalSkip) extra.push(`跳过 ${totalSkip} 台（正在执行）`);
      if (totalBad) extra.push(`${totalBad} 台配置有误`);
      if (extra.length) msg += `，${extra.join("，")}`;

      toast(msg, totalBad ? "err" : "ok");
    }
    S.sns = {};
    await refresh();
  } finally {
    $("btn-submit").disabled = false;
    updateSubmitBtn();
  }
}

/* ---------------- 轮询 ---------------- */

/* ---------------- 轮询（自适应）----------------
 * 固定 10 秒拉一次在两种场景下都不合适：
 *   全空闲时 —— 40 台没有任何变化，白拉
 *   有机器在跑 —— 10 秒才看到一次状态变化，反应偏慢
 * 所以按"有没有 running/pending"决定节奏，并在页面隐藏时彻底停下。
 */
const POLL_BUSY_MS = 3000;
const POLL_IDLE_MS = 30000;

function hasActiveRun() {
  return Object.values(S.runByDut).some(
    (r) => r.status === "running" || r.status === "pending"
  );
}

function scheduleNextPoll() {
  clearTimeout(S.pollTimer);
  if (document.hidden) return;
  const wait = hasActiveRun() ? POLL_BUSY_MS : POLL_IDLE_MS;
  S.pollTimer = setTimeout(async () => {
    await refresh();
    scheduleNextPoll();
  }, wait);
}

async function refresh() {
  try {
    await loadDuts();
    await loadRuns();
    renderSlots();
    await loadLots();
    $("poll-info").textContent = hasActiveRun() ? "3s 刷新" : "30s 刷新";
    // 抽屉开着时同步一次（阶段推进、状态变化要能在抽屉里看到）
    if (DW.runId) refreshDrawer().catch(() => {});
  } catch (e) {
    $("env-info").textContent = "服务连接失败";
  }
}

/* 从批次列表点「定位槽位」过来时，把该批的机位自动勾选出来 */
async function applyLotFromUrl() {
  const lotId = new URLSearchParams(location.search).get("lot");
  if (!lotId) return;
  try {
    const d = await api(`/api/lots/${encodeURIComponent(lotId)}`);
    const ids = (d.runs || []).map((r) => r.dut_id);
    if (!ids.length) {
      toast(`批次 ${lotId} 没有成员机位`, "err");
      return;
    }
    S.selected = new Set(ids);
    renderSlots();
    updateSubmitBtn();
    $("lot-name").value = d.name || "";
    toast(`已定位批次 ${d.name || lotId}（${ids.length} 台）`, "ok");
    const first = document.querySelector(".slot.on");
    if (first) first.scrollIntoView({ block: "center", behavior: "smooth" });
  } catch (e) {
    toast(`定位批次失败：${e.message}`, "err");
  }
}

/* ---------------- 槽位详情抽屉 ----------------
 * 看板上发现某台异常时，就地看日志、开报告、停止，
 * 不用跳到单台页再跳回来（跳一次就丢勾选和滚动位置）。
 * 日志走与单台页相同的 /logs?tail= + /stream 组合，行为一致。
 */

const DW = { runId: null, stage: "", offset: 0, es: null };

/* 首屏日志取末尾 200KB（原 50KB）。加了拖拽调宽之后一屏能放更多行，
 * 50KB 大约 500 行，滚动两下就到底；200KB 约 2000 行，排查够用。
 * KK 单份日志可达 6MB，不能默认全量拉。 */
const DW_TAIL = 204800;
const DW_TAIL_HINT = "仅显示末尾 200KB";

/* ---------------- 抽屉宽度拖拽 ----------------
 * 默认宽度由 CSS clamp() 决定（62vw）；用户拖动后写 localStorage，
 * 下次打开沿用。双击手柄恢复默认。
 */
const DW_W_KEY = "moc_drawer_width";

function applyDrawerWidth() {
  const el = $("drawer");
  if (!el) return;
  // 小屏走 CSS 的 88vw / 100vw，内联宽度会把媒体查询压掉
  if (window.innerWidth <= 900) {
    el.style.width = "";
    return;
  }
  let w = 0;
  try {
    w = parseInt(localStorage.getItem(DW_W_KEY) || "0", 10) || 0;
  } catch (e) {
    w = 0;
  }
  if (w > 0) {
    el.style.width = Math.max(420, Math.min(w, window.innerWidth - 80)) + "px";
  } else {
    el.style.width = "";
  }
}

function bindDrawerResizer() {
  const bar = $("dw-resizer");
  const el = $("drawer");
  if (!bar || !el) return;

  let startX = 0;
  let startW = 0;

  const onMove = (e) => {
    const dx = startX - (e.touches ? e.touches[0].clientX : e.clientX);
    // 上限留 80px，避免把整个看板挤没；下限 420px，不然日志没法读
    const maxW = window.innerWidth - 80;
    const w = Math.max(420, Math.min(startW + dx, maxW));
    el.style.width = w + "px";
  };

  const onUp = () => {
    document.body.classList.remove("dw-resizing");
    el.classList.remove("resizing");
    document.removeEventListener("mousemove", onMove);
    document.removeEventListener("mouseup", onUp);
    try {
      localStorage.setItem(DW_W_KEY, String(parseInt(el.style.width, 10) || 0));
    } catch (e) { /* 隐私模式下写不了，忽略 */ }
  };

  bar.addEventListener("mousedown", (e) => {
    e.preventDefault();
    startX = e.clientX;
    startW = el.getBoundingClientRect().width;
    document.body.classList.add("dw-resizing");
    el.classList.add("resizing");     // 拖动期间关掉 0.2s 过渡，否则跟手性差
    document.addEventListener("mousemove", onMove);
    document.addEventListener("mouseup", onUp);
  });

  bar.addEventListener("dblclick", () => {
    try {
      localStorage.removeItem(DW_W_KEY);
    } catch (e) { /* 忽略 */ }
    el.style.width = "";
  });
}

function closeDwStream() {
  if (DW.es) {
    DW.es.close();
    DW.es = null;
  }
}

function appendDwLog(text) {
  if (!text) return;
  const el = $("dw-log");
  const nearBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 60;
  el.textContent += text;
  if (nearBottom) el.scrollTop = el.scrollHeight;
}

async function openDrawer(dutId) {
  const run = S.runByDut[dutId];
  closeDwStream();
  DW.runId = run ? run.id : null;
  DW.stage = "";
  DW.offset = 0;

  // 抽屉标题带槽位号：现场说的是"R2-S3 那台"，不是 dut_id
  const dwCode = slotCodeOf(dutId);
  $("dw-dut").textContent = dwCode ? `${dwCode} · ${dutId}` : dutId;
  $("dw-status").innerHTML = run ? badge(run.status) : badge("idle");
  $("dw-meta").textContent = run ? "" : "该槽位暂无运行记录";
  $("dw-stages").innerHTML = "";
  $("dw-error").textContent = "";
  $("dw-log").textContent = "";
  $("dw-log-hint").textContent = "";
  $("dw-log-all").style.display = "none";
  $("dw-stop").disabled = true;
  $("dw-report").style.display = "none";
  $("dw-full").style.display = run ? "" : "none";
  if (run) $("dw-full").href = `/web/?run=${encodeURIComponent(run.id)}`;

  $("drawer").classList.add("open");
  $("drawer").setAttribute("aria-hidden", "false");
  $("drawer-mask").classList.add("show");

  if (run) await refreshDrawer();
}

function closeDrawer() {
  closeDwStream();
  $("drawer").classList.remove("open");
  $("drawer").setAttribute("aria-hidden", "true");
  $("drawer-mask").classList.remove("show");
  DW.runId = null;
  DW.stage = "";
}

async function refreshDrawer() {
  if (!DW.runId) return;
  let run;
  try {
    run = await api(`/api/runs/${DW.runId}`);
  } catch (e) {
    $("dw-error").textContent = `加载失败：${e.message}`;
    return;
  }

  $("dw-status").innerHTML = badge(run.status);
  const meta = [
    // 槽位是下发时的快照，机位后来换位置也不会变
    run.slot_code ? `槽位 ${run.slot_code}` : "",
    run.suite,
    run.test_mode,
    run.sn ? `SN ${run.sn}` : "",
  ].filter(Boolean);
  $("dw-meta").textContent = meta.join(" · ");

  const stages = run.stages_detail || [];
  $("dw-stages").innerHTML = stages.map((s) => `
    <div class="stage">
      <div class="t">${esc(s.stage)} ${badge(s.status)}</div>
      <div class="m">${s.exit_code == null ? "—" : "exit " + s.exit_code}${
        s.started_at ? " · 开始 " + s.started_at.slice(11) : ""}</div>
    </div>`).join("");

  $("dw-error").textContent = run.error_msg || "";

  const active = run.status === "running" || run.status === "pending";
  // 操作员没有停止权限：按钮直接不给，避免"点了报 403"这种无意义交互
  const canStop = can("run", window.CUR_ROLE);
  $("dw-stop").style.display = canStop ? "" : "none";
  $("dw-stop").disabled = !active;
  const hasReport = !!(run.report_dir && (run.reports || []).length);
  $("dw-report").style.display = hasReport ? "" : "none";

  // 中断的 KK 轮次可续跑（DUT 上的 kk.py 可能还在跑）
  const stageNames = run.stages || [];
  const canResume = run.status === "interrupted" && stageNames.includes("kk");
  $("dw-resume").style.display = (canResume && can("run", window.CUR_ROLE)) ? "" : "none";

  // 阶段选择：优先正在跑的；否则取最后一个
  const running = stages.find((s) => s.status === "running");
  const target = (running && running.stage)
    || (stages.length ? stages[stages.length - 1].stage : "fct");
  if (DW.stage !== target) await loadDrawerLog(target);
}

async function loadDrawerLog(stage) {
  closeDwStream();
  DW.stage = stage;
  DW.offset = 0;
  $("dw-log").textContent = "";
  $("dw-log-all").style.display = "none";
  $("dw-log-hint").textContent = "加载中…";
  try {
    const d = await api(
      `/api/runs/${DW.runId}/logs?stage=${encodeURIComponent(stage)}&offset=0&tail=${DW_TAIL}`
    );
    $("dw-log").textContent = d.content || "(该阶段还没有输出)";
    DW.offset = d.next_offset || 0;
    $("dw-log-hint").textContent = d.truncated ? DW_TAIL_HINT : "";
    // 被截断时给「加载全部」，6MB 的 KK 日志只在用户主动点时才拉
    $("dw-log-all").style.display = d.truncated ? "" : "none";
    $("dw-log").scrollTop = $("dw-log").scrollHeight;
    if (!d.finished) startDwStream();
  } catch (e) {
    $("dw-log-hint").textContent = `加载失败：${e.message}`;
  }
}

/* 只在用户点「加载全部」时才拉完整日志，并保持实时流不中断 */
async function drawerLoadFullLog() {
  if (!DW.runId || !DW.stage) return;
  const btn = $("dw-log-all");
  btn.disabled = true;
  btn.textContent = "加载中…";
  const keepStream = !!(DW.es);
  try {
    const d = await api(
      `/api/runs/${DW.runId}/logs?stage=${encodeURIComponent(DW.stage)}&offset=0`
    );
    $("dw-log").textContent = d.content || "(该阶段还没有输出)";
    if (!keepStream) DW.offset = d.next_offset || DW.offset;
    $("dw-log-hint").textContent = `${(d.content || "").length.toLocaleString()} 字符（完整）`;
  } catch (e) {
    $("dw-log-hint").textContent = `加载失败：${e.message}`;
  } finally {
    btn.disabled = false;
    btn.textContent = "加载全部";
    btn.style.display = "none";     // 已经全量，按钮没必要留着
  }
}

function startDwStream() {
  const url = `/api/runs/${DW.runId}/stream?stage=${encodeURIComponent(DW.stage)}&offset=${DW.offset}`;
  const es = new EventSource(url);
  DW.es = es;
  es.onmessage = (ev) => {
    try {
      const p = JSON.parse(ev.data);
      if (p.content) {
        appendDwLog(p.content);
        DW.offset = p.next_offset;
      }
    } catch (e) { /* 坏帧忽略 */ }
  };
  // 阶段结束：关流并同步一次抽屉与看板
  es.addEventListener("finished", () => {
    closeDwStream();
    setTimeout(() => {
      refreshDrawer().catch(() => {});
      refresh().catch(() => {});
    }, 400);
  });
}

async function drawerResume() {
  if (!DW.runId) return;
  if (!confirm(
    "续跑 KK：接管 DUT 上仍在运行的 KK 进程，不会重新开始一轮老化。\n\n"
    + "前提：这台 DUT 没有断电、没有换板、KK 包没有被删。\n继续？"
  )) return;
  try {
    await api(`/api/runs/${DW.runId}/resume`, { method: "POST" });
    toast("已提交续跑，正在接管", "ok");
    setTimeout(() => {
      refreshDrawer().catch(() => {});
      refresh().catch(() => {});
    }, 1500);
  } catch (e) {
    toast(`续跑失败：${e.message}`, "err");
  }
}

async function drawerStop() {
  if (!DW.runId) return;
  try {
    await api(`/api/runs/${DW.runId}/stop`, { method: "POST" });
    toast("已请求停止", "ok");
    setTimeout(() => {
      refreshDrawer().catch(() => {});
      refresh().catch(() => {});
    }, 1200);
  } catch (e) {
    toast(`停止失败：${e.message}`, "err");
  }
}

function drawerReport() {
  if (DW.runId) window.open(`/api/runs/${DW.runId}/report`, "_blank");
}

function bindDrawer() {
  // 事件委托：卡片内容会被 renderSlots 反复重写，委托到容器上才稳
  $("slots").addEventListener("click", (e) => {
    const slot = e.target.closest(".slot");
    if (!slot) return;
    // 勾选框、链接、按钮各自有行为，不触发抽屉
    if (e.target.closest("input, a, button")) return;
    openDrawer(slot.dataset.dut);
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && $("drawer").classList.contains("open")) closeDrawer();
  });
}

async function init() {
  try {
    const h = await api("/health");
    $("env-info").textContent =
      `并发上限 ${h.max_concurrent_runs ?? "-"}`;
  } catch (e) {
    $("env-info").textContent = "服务未就绪";
  }
  const me = await loadWho();
  const role = (me && me.role) || "";

  // 看板只对 owner/admin 开放写操作：整批提交误点一次就是 40 台一起开跑。
  // 工程师仍可在「单台测试」页发起单台测试，但看板只是"看板"。
  // 前端收起来 + 后端 403 双保险。
  if (!can("board", role)) {
    document.body.classList.add("viewer-only-board");
    const submitBtn = $("btn-submit");
    if (submitBtn) submitBtn.closest(".toolbar").style.display = "none";
    const scan = document.querySelector(".scanbar");
    if (scan) scan.style.display = "none";
  } else {
    await loadSuites();
  }
  loadPerRow();          // 先读出单排个数，首屏就按 R/S 排布
  bindPerRow();
  await refresh();
  bindScan();
  bindDrawer();
  bindDrawerResizer();
  applyDrawerWidth();
  window.addEventListener("resize", applyDrawerWidth);
  updateSubmitBtn();
  await applyLotFromUrl();
  scheduleNextPoll();

  // 页面切到后台就停轮询，切回来立刻补一次 —— 产线常把看板开着放一整天
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) {
      clearTimeout(S.pollTimer);
    } else {
      refresh().then(scheduleNextPoll);
    }
  });
}

init();
