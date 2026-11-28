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
  runByDut: {},        // dut_id -> 最新一条 run
  fctByDut: {},        // dut_id -> 该机位最近一次 FCT run（KK 阶段仍要显示 FCT 结果）
  lotByRun: {},        // run_id -> lot_id（用于跳转）
  selected: new Set(),
  sns: {},             // dut_id -> SN
  suites: [],
  pollTimer: null,
};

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

function renderSlots() {
  const box = $("slots");
  if (!S.duts.length) {
    box.innerHTML = '<div class="slots-empty muted">没有启用的机位（检查 config/dut_profiles/）</div>';
    return;
  }
  box.innerHTML = S.duts.map((dut) => {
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
    return `<div class="slot ${st.key} ${on ? "on" : ""}" data-dut="${esc(dut.dut_id)}">
      <div class="slot-top">
        <input type="checkbox" ${on ? "checked" : ""} onclick="toggleSel('${esc(dut.dut_id)}', this.checked)">
        <span class="slot-id mono" title="${esc(dut.os_ip || "")}">${esc(dut.dut_id)}</span>
      </div>
      <div class="slot-state"><span class="dot"></span>${esc(st.label)}${fctTag}</div>
      ${sub}
      <div class="slot-sn">${sn ? esc(sn) : '<span class="muted">未填 SN</span>'}</div>
      <div class="slot-actions">
        ${st.run ? `<a class="link" href="/web/?run=${encodeURIComponent(st.run.id)}">日志</a>` : ""}
        ${st.run && st.run.report_dir ? `<a class="link" href="/api/runs/${encodeURIComponent(st.run.id)}/report" target="_blank">报告</a>` : ""}
      </div>
    </div>`;
  }).join("");
}

/* ---------------- 选择 ---------------- */

function toggleSel(dut, on) {
  if (on) S.selected.add(dut); else S.selected.delete(dut);
  renderSlots();
  updateSubmitBtn();
}

function selectAll() {
  S.selected = new Set(S.duts.map((d) => d.dut_id));
  renderSlots();
  updateSubmitBtn();
}

function clearAll() {
  S.selected.clear();
  renderSlots();
  updateSubmitBtn();
}

function updateSubmitBtn() {
  const n = S.selected.size;
  $("btn-submit").textContent = n ? `提交选中 ${n} 台` : "提交选中";
  $("btn-submit").disabled = n === 0;
}

/* ---------------- 扫码填入 ---------------- */

function bindScan() {
  const input = $("scan-input");
  input.addEventListener("keydown", (e) => {
    if (e.key !== "Enter") return;
    e.preventDefault();
    const sn = input.value.trim();
    if (!sn) return;
    // 填给"第一个还没有 SN 的选中槽位"，没有选中则填第一个空槽
    const pool = S.selected.size
      ? S.duts.filter((d) => S.selected.has(d.dut_id))
      : S.duts;
    const target = pool.find((d) => !S.sns[d.dut_id]);
    if (!target) {
      toast("没有空槽位可填入，先清空或增加槽位", "err");
      return;
    }
    S.sns[target.dut_id] = sn;
    input.value = "";
    renderSlots();
    const left = S.duts.filter((d) => !S.sns[d.dut_id]).length;
    $("scan-hint").textContent = `已填入 ${target.dut_id}，还剩 ${left} 个空槽`;
  });
}

/* ---------------- 提交 ---------------- */

async function submitLot() {
  if (!S.selected.size) return;
  const duts = Array.from(S.selected);
  const stages = [];
  if ($("f-fct").checked) stages.push("fct");
  if ($("f-kk").checked) stages.push("kk");
  if (!stages.length) {
    toast("至少要选一个阶段", "err");
    return;
  }
  const mode = $("f-mode").value;
  const sns = {};
  for (const d of duts) if (S.sns[d]) sns[d] = S.sns[d];

  if (mode === "formal") {
    const missing = duts.filter((d) => !sns[d]);
    if (missing.length) {
      toast(`formal 模式需要 SN：还有 ${missing.length} 台未填（${missing.slice(0, 3).join(", ")}…）`, "err");
      return;
    }
  }

  $("btn-submit").disabled = true;
  try {
    const r = await api("/api/lots", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        dut_ids: duts,
        sns: Object.keys(sns).length ? sns : null,
        name: $("lot-name").value.trim() || null,
        suite: $("f-suite").value || null,
        test_mode: mode,
        stages,
        kk_version: stages.includes("kk") ? $("f-kkver").value : null,
        skip_env_check: $("f-skipenv").checked,
      }),
    });
    const ok = (r.created || []).length;
    const bad = (r.errors || []).length;
    toast(bad
      ? `批次 ${r.lot_id} 已创建：${ok} 台提交成功，${bad} 台失败`
      : `批次 ${r.lot_id} 已创建：${ok} 台全部提交成功`,
      bad ? "" : "ok");
    S.sns = {};
    await refresh();
  } catch (e) {
    toast(`提交失败：${e.message}`, "err");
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

  $("dw-dut").textContent = dutId;
  $("dw-status").innerHTML = run ? badge(run.status) : badge("idle");
  $("dw-meta").textContent = run ? "" : "该槽位暂无运行记录";
  $("dw-stages").innerHTML = "";
  $("dw-error").textContent = "";
  $("dw-log").textContent = "";
  $("dw-log-hint").textContent = "";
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
  $("dw-stop").disabled = !active;
  const hasReport = !!(run.report_dir && (run.reports || []).length);
  $("dw-report").style.display = hasReport ? "" : "none";

  // 中断的 KK 轮次可续跑（DUT 上的 kk.py 可能还在跑）
  const stageNames = run.stages || [];
  const canResume = run.status === "interrupted" && stageNames.includes("kk");
  $("dw-resume").style.display = canResume ? "" : "none";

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
  $("dw-log-hint").textContent = "加载中…";
  try {
    const d = await api(
      `/api/runs/${DW.runId}/logs?stage=${encodeURIComponent(stage)}&offset=0&tail=51200`
    );
    $("dw-log").textContent = d.content || "(该阶段还没有输出)";
    DW.offset = d.next_offset || 0;
    $("dw-log-hint").textContent = d.truncated ? "仅显示末尾 50KB" : "";
    $("dw-log").scrollTop = $("dw-log").scrollHeight;
    if (!d.finished) startDwStream();
  } catch (e) {
    $("dw-log-hint").textContent = `加载失败：${e.message}`;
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
  try {
    const me = await api("/api/auth/me");
    $("user-info").textContent = `${me.user.username}（${me.user.role}）`;
  } catch (e) { /* 未登录会跳转 */ }

  await loadSuites();
  await refresh();
  bindScan();
  bindDrawer();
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
