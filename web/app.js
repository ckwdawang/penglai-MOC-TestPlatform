/* MOC 测试平台前端（原生 JS，无构建工具） */

/* 基础工具（$ / esc / toast / api / badge / logout / fmtTime）来自 common.js，
 * 三个页面共用一份，避免各写一套后行为漂移。 */

const S = {
  duts: [],
  suites: [],
  plan: [],
  selected: new Set(),
  dutId: null,
  runId: null,
  stage: "fct",
  offset: 0,
  es: null,
  reports: [],
  truncated: false,
  lastStatus: {},                              // test_id -> 上次结论（供"只看上次失败"）
  filter: { q: "", onlyFail: false },          // 测试项筛选条件
};

/* ---------------- 初始化 ---------------- */

async function init() {
  // 顶栏账号 + 角色标签统一在 common.js 渲染（四页同一套，避免文案漂移）
  const me = await loadWho();

  // 操作员（viewer）：只看进度/日志，不给发起入口，也不给机位配置细节。
  // 这是"少看一屏"而不是"权限边界"——接口照样会 403。
  if (!can("run", me && me.role)) {
    document.body.classList.add("viewer-only");
    // 空态文案要跟着角色走：操作员没有"左侧选 DUT"这回事，照抄会让人找半天
    const le = $("live-empty");
    if (le) le.textContent = "点上面任意一条测试记录，即可查看该轮的执行阶段、进度与日志。";
  }

  try {
    const h = await api("/health");
    $("env-info").textContent =
      `并发轮次 ${h.max_concurrent_runs ?? "-"} · 阶段超时 ${h.task_timeout_default ?? "-"}s`;
  } catch (e) {
    $("env-info").textContent = "服务未就绪";
  }
  // 套件/测试项属于配置，viewer 无权限（接口会 403），直接跳过避免控制台报错
  if (can("run", me && me.role)) {
    await loadSuites();
  }
  await loadDuts();
  await loadHistory();
}

/* ---------------- DUT ---------------- */

async function loadDuts() {
  try {
    const d = await api("/api/duts");
    S.duts = d.duts || [];
  } catch (e) {
    $("dut-list").innerHTML = `<div class="empty">加载失败：${e.message}</div>`;
    return;
  }
  renderDuts();
}

function renderDuts() {
  const box = $("dut-list");
  if (!S.duts.length) {
    box.innerHTML = `<div class="empty">还没有启用的机位 —— <a class="link" href="/web/duts.html">去机位配置添加</a></div>`;
    return;
  }
  box.innerHTML = S.duts.map((d) => {
    const cls = ["dut"];
    if (d.dut_id === S.dutId) cls.push("selected");
    if (!d.enabled) cls.push("disabled");
    const busy = d.busy
      ? `<div class="busy">占用中：run ${d.active_run}（${d.active_status}）</div>` : "";
    return `
      <div class="${cls.join(" ")}" onclick="pickDut('${d.dut_id}')">
        <div class="row1">
          <span class="name">${d.name}</span>
          <span class="id">${d.dut_id}</span>
        </div>
        ${describeDut(d)}
        ${busy}
      </div>`;
  }).join("");
}

/**
 * 机位卡片第二行。
 *
 * 工程师（operator）拿不到 /api/duts 的完整字段（IP 属于机台配置，已屏蔽），
 * 所以这里按"有什么显示什么"：有 IP 就显示 IP，没有就显示槽位与默认套件。
 * 不要写成 `d.os_ip || "-"` —— 那会在页面上留下 "OS - · BMC -" 的痕迹，
 * 看起来像配置缺失，其实是权限裁剪。
 */
function describeDut(d) {
  const parts = [];
  if (d.os_ip) parts.push(`OS ${d.os_ip}`);
  if (d.bmc_ip) parts.push(`BMC ${d.bmc_ip}`);
  if (d.slot_code) parts.push(`槽位 ${d.slot_code}`);
  if (d.suite) parts.push(`默认 ${d.suite}`);
  return `<div class="ips">${parts.length ? parts.join(" · ") : "—"}</div>`;
}

function pickDut(id) {
  const d = S.duts.find((x) => x.dut_id === id);
  if (!d) return;
  if (!d.enabled) { toast(`${d.name} 已禁用，请在 profile 里 enabled: true`, "err"); return; }
  if (d.busy) {
    // 占用中的机位仍允许选中去"看"，但要说清楚提交会被拒绝
    toast(`${d.name} 正在执行测试，此时提交会被拒绝；可先停止或等它结束`, "err");
  }
  S.dutId = id;
  renderDuts();
  if (d.suite) {
    $("f-suite").value = d.suite;
    onSuiteChange();
  }
}

/* ---------------- Suite / 测试项 ---------------- */

async function loadSuites() {
  try {
    const d = await api("/api/suites");
    S.suites = d.suites || [];
  } catch (e) {
    S.suites = [];
  }
  $("f-suite").innerHTML = S.suites
    .map((s) => `<option value="${s.suite}">${s.name}（${s.suite}）</option>`)
    .join("");
  if (S.suites.length) await onSuiteChange();
}

async function onSuiteChange() {
  const suite = $("f-suite").value;
  if (!suite) return;
  $("test-list").innerHTML = `<div class="empty">加载中…</div>`;
  try {
    const d = await api(`/api/plan?suite=${encodeURIComponent(suite)}`);
    S.plan = d.tests || [];
    S.selected = new Set(S.plan.filter((t) => t.enabled).map((t) => t.test_id));
    $("plan-hint").textContent =
      `${d.total} 项，默认启用 ${d.enabled} 项；已选 ${S.selected.size} 项`;
    await loadLastStatus(suite);
    renderPlan();
  } catch (e) {
    S.plan = [];
    S.selected = new Set();
    $("test-list").innerHTML = `<div class="empty">加载失败：${e.message}</div>`;
    $("plan-hint").textContent = "加载失败";
  }
}

/** 取各测试项上次的结论，用于"只看上次失败"。
 *  按当前 suite 过滤，避免 v1.5 和 v2.0 的同名 id 互相干扰（17 / 17-2 这类）。 */
async function loadLastStatus(suite) {
  S.lastStatus = {};
  try {
    const d = await api("/api/stats/items?days=90");
    for (const it of d.items || []) {
      if (it.suite && suite && it.suite !== suite) continue;
      if (it.last_status) S.lastStatus[it.test_id] = it.last_status;
    }
  } catch (e) {
    S.lastStatus = {};      // 统计不可用不影响发起测试
  }
}

function onPlanFilter() {
  S.filter.q = $("plan-q").value || "";
  S.filter.onlyFail = $("plan-onlyfail").checked;
  renderPlan();
}

function visiblePlan() {
  const q = S.filter.q.trim().toLowerCase();
  return S.plan.filter((t) => {
    if (S.filter.onlyFail && S.lastStatus[t.test_id] !== "FAIL") return false;
    if (!q) return true;
    return String(t.test_id).toLowerCase().includes(q)
      || String(t.module || "").toLowerCase().includes(q);
  });
}

function updatePlanHint(shown) {
  const total = S.plan.length;
  const filtered = shown !== total;
  $("plan-filter-hint").textContent = filtered ? `显示 ${shown} / ${total} 项` : "";
  $("plan-hint").textContent =
    (filtered ? `显示 ${shown} / ${total} 项，` : "") + `已选 ${S.selected.size} 项`;
}

function renderPlan() {
  const box = $("test-list");
  if (!S.plan.length) {
    box.innerHTML = `<div class="empty">该套件没有测试项</div>`;
    updatePlanHint(0);
    return;
  }
  const list = visiblePlan();
  if (!list.length) {
    box.innerHTML = `<div class="empty">没有匹配的测试项${
      S.filter.onlyFail ? "（该套件暂无失败记录）" : ""}</div>`;
    updatePlanHint(0);
    return;
  }
  box.innerHTML = list.map((t) => `
    <label class="test ${t.enabled ? "" : "inactive"}">
      <input type="checkbox" ${S.selected.has(t.test_id) ? "checked" : ""}
             onchange="toggleTest('${t.test_id}', this.checked)">
      <span class="tid" title="${esc(t.test_id)}">${t.test_id}</span>
      <span class="mod" title="${esc(t.module)}">${esc(t.module)}</span>
      <span class="to">${t.timeout ?? "-"}s</span>
    </label>`).join("");
  updatePlanHint(list.length);
}

function toggleTest(id, on) {
  if (on) S.selected.add(id); else S.selected.delete(id);
  updatePlanHint(visiblePlan().length);
}

function selectAll(onlyEnabled) {
  if (onlyEnabled) {
    // 只对"当前可见的项"全选，否则筛完再全选会把筛掉的也勾上，很反直觉
    const ids = visiblePlan().filter((t) => t.enabled).map((t) => t.test_id);
    S.selected = new Set(ids);
  } else {
    S.selected = new Set();
  }
  renderPlan();
}

function onStageChange() {
  const kk = $("f-kk").checked;
  $("f-kkver").disabled = !kk;
}

function onSkipEnvChange() {
  $("skipenv-hint").style.display = $("f-skipenv").checked ? "block" : "none";
}

/* ---------------- 提交 ---------------- */

async function submitRun() {
  if (!S.dutId) { toast("请先在左侧选择一台 DUT", "err"); return; }
  const stages = [];
  if ($("f-fct").checked) stages.push("fct");
  if ($("f-kk").checked) stages.push("kk");
  if (!stages.length) { toast("至少选择一个执行阶段", "err"); return; }

  const testMode = $("f-mode").value;
  const sn = $("f-sn").value.trim();
  if (testMode === "formal" && !sn) {
    toast("formal 模式必须填 SN，否则子进程会卡在扫码等待", "err");
    return;
  }

  const enabledIds = S.plan.filter((t) => t.enabled).map((t) => t.test_id);
  const allSelected = S.selected.size === enabledIds.length &&
                      enabledIds.every((id) => S.selected.has(id));

  const payload = {
    dut_id: S.dutId,
    suite: $("f-suite").value,
    sn: sn,
    test_mode: testMode,
    stages: stages,
    kk_version: stages.includes("kk") ? $("f-kkver").value : null,
    test_ids: allSelected ? null : Array.from(S.selected),
    operator: $("f-operator").value.trim() || null,
    skip_env_check: $("f-skipenv").checked,
  };

  $("btn-submit").disabled = true;
  try {
    const r = await api("/api/runs", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    toast(`已提交 run ${r.run_id}（${payload.test_ids ? payload.test_ids.length + " 项" : "全部启用项"}）`, "ok");
    S.runId = r.run_id;
    await watchRun(r.run_id);
    await loadDuts();
    await loadHistory();
  } catch (e) {
    toast(e.status === 409 ? `该 DUT 被占用：${e.message}` : `提交失败：${e.message}`, "err");
  } finally {
    $("btn-submit").disabled = false;
  }
}

/* ---------------- 运行详情 / 日志流 ---------------- */

//: 首屏只渲染日志末尾这么多字节。KK 单阶段日志能到 5 MB+，
//: 全量塞进 <pre> 会把浏览器卡死；需要全文时点"加载全部日志"。
const TAIL_BYTES = 200 * 1024;

async function watchRun(runId) {
  S.runId = runId;
  S.offset = 0;
  closeStream();
  $("log").textContent = "";
  $("live-empty").style.display = "none";
  $("live-body").style.display = "";

  let run;
  try {
    run = await api(`/api/runs/${runId}`);
  } catch (e) {
    toast(`加载 run 失败：${e.message}`, "err");
    return;
  }
  renderRun(run);

  const pending = (run.stages_detail || []).find(
    (s) => s.status !== "pass" && s.status !== "fail" && s.status !== "skipped" && s.status !== "stopped"
  );
  S.stage = (pending && pending.stage) || (run.stages || ["fct"])[0] || "fct";
  await loadTailThenStream(runId, S.stage);
}

async function loadTailThenStream(runId, stage) {
  closeStream();
  S.stage = stage;
  let startOffset = 0;
  try {
    const d = await api(
      `/api/runs/${runId}/logs?stage=${encodeURIComponent(stage)}&offset=0&tail=${TAIL_BYTES}`
    );
    if (d.truncated) {
      appendLog(
        `---- 日志较大，仅显示最后 ${Math.round(TAIL_BYTES / 1024)} KB` +
        `（完整文件：logs/runs/${runId}/${stage}.log，可点"加载全部日志"）----\n`
      );
      $("btn-full").style.display = "";
      S.truncated = true;
    } else {
      $("btn-full").style.display = "none";
      S.truncated = false;
    }
    appendLog(d.content || "");
    startOffset = d.next_offset || 0;
  } catch (e) {
    appendLog(`[加载日志失败] ${e.message}\n`);
  }
  S.offset = startOffset;
  startStream(runId, stage, startOffset);
}

async function loadFullLog() {
  if (!S.runId) return;
  const run = await api(`/api/runs/${S.runId}`);
  const stage = S.stage;
  closeStream();
  $("log").textContent = "";
  try {
    const d = await api(`/api/runs/${S.runId}/logs?stage=${encodeURIComponent(stage)}&offset=0`);
    appendLog(`---- 已加载完整日志（${d.next_offset} 字节；再点一次可从开头重读）----\n`);
    appendLog(d.content || "");
    S.offset = d.next_offset;
    $("btn-full").style.display = "none";
    S.truncated = false;
  } catch (e) {
    toast(`加载完整日志失败：${e.message}`, "err");
    return;
  }
  if (run.status === "pending" || run.status === "running") {
    startStream(S.runId, stage, S.offset);
  }
}

function renderRun(run) {
  const ridEl = $("r-id");
  ridEl.textContent = run.id;
  ridEl.title = `${run.id}（点击复制）`;
  ridEl.onclick = (ev) => copyRunId(ev, run.id);
  $("r-status").innerHTML = badge(run.status);
  const skip = run.skip_env_check ? " · <span style=\"color:var(--warn)\">已跳过环境检查</span>" : "";
  // 槽位是下发时的快照：机位后来换位置或退役，这里仍显示当初那一格
  const slot = run.slot_code
    ? ` · 槽位 <span class="mono">${esc(run.slot_code)}</span>` : "";
  $("r-meta").innerHTML =
    `${esc(run.dut_id)}${slot} · ${esc(run.suite)} · ${esc(run.test_mode)}`
    + (run.exit_code != null ? ` · exit=${run.exit_code}` : "")
    + skip;

  $("r-stages").innerHTML = (run.stages_detail || []).map((s) => `
    <div class="stage">
      <div class="t">${s.stage} ${badge(s.status)}</div>
      <div class="m">${s.exit_code == null ? "—" : "exit " + s.exit_code}${
        s.started_at ? " · 开始 " + s.started_at.slice(11) : ""}</div>
    </div>`).join("");

  $("r-error").textContent = run.error_msg || "";

  S.reports = run.reports || [];
  $("btn-report").style.display = S.reports.length ? "" : "none";

  const active = run.status === "pending" || run.status === "running";
  $("btn-stop").disabled = !active;

  // 被中断的 KK 轮次可以续跑：DUT 上的 kk.py 可能还在跑，
  // 重新跑一轮等于白等 9 小时，所以这里给一个显式入口
  const stages = run.stages || [];
  const canResume = run.status === "interrupted" && stages.includes("kk");
  $("btn-resume").style.display = canResume ? "" : "none";
}

function startStream(runId, stage, offset) {
  closeStream();
  S.offset = offset;
  const url = `/api/runs/${runId}/stream?stage=${encodeURIComponent(stage)}&offset=${offset}`;
  const es = new EventSource(url);
  S.es = es;

  es.onmessage = (ev) => {
    try {
      const d = JSON.parse(ev.data);
      appendLog(d.content);
      S.offset = d.next_offset;
    } catch (e) { /* 忽略坏帧 */ }
  };

  es.addEventListener("finished", async (ev) => {
    try {
      const d = JSON.parse(ev.data);
      S.reports = d.reports || [];
      if (S.reports.length) $("btn-report").style.display = "";
    } catch (e) { /* ignore */ }
    closeStream();

    const run = await api(`/api/runs/${runId}`);
    renderRun(run);

    // 还有下一段（fct 完接 kk）就继续推
    const next = (run.stages_detail || []).find(
      (s) => s.status === "pending" || s.status === "running"
    );
    if (next) {
      appendLog(`\n---- 切换到 ${next.stage} 阶段 ----\n`);
      S.stage = next.stage;
      await loadTailThenStream(runId, next.stage);
    } else {
      appendLog(`\n---- 全部阶段结束：${run.status.toUpperCase()} ----\n`);
      loadDuts();
      loadHistory();
    }
  });

  es.onerror = () => {
    // EventSource 会自动重连；若任务已结束则不再重连
    if (S.es === es && es.readyState === EventSource.CLOSED) {
      appendLog("\n[日志流已关闭]\n");
    }
  };
}

function closeStream() {
  if (S.es) {
    try { S.es.close(); } catch (e) { /* ignore */ }
    S.es = null;
  }
}

function appendLog(text) {
  if (!text) return;
  const el = $("log");
  const nearBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 60;
  el.textContent += text;
  if (nearBottom) el.scrollTop = el.scrollHeight;
}

async function stopRun() {
  if (!S.runId) return;
  if (!confirm("确认停止这一轮测试？子进程会被强制终止。")) return;
  try {
    await api(`/api/runs/${S.runId}/stop`, { method: "POST" });
    toast("已请求停止", "ok");
  } catch (e) {
    toast(`停止失败：${e.message}`, "err");
  }
}

async function resumeRun() {
  if (!S.runId) return;
  if (!confirm(
    "续跑 KK：接管 DUT 上仍在运行的 KK 进程，不会重新开始一轮老化。\n\n"
    + "前提：这台 DUT 没有断电、没有换板、KK 包没有被删。\n"
    + "如果 DUT 已经换过板，请改为重新发起测试。\n\n继续？"
  )) return;
  try {
    await api(`/api/runs/${S.runId}/resume`, { method: "POST" });
    toast("已提交续跑，正在接管", "ok");
    await watchRun(S.runId);
  } catch (e) {
    toast(`续跑失败：${e.message}`, "err");
  }
}

function openReport() {
  if (!S.runId || !S.reports.length) return;
  window.open(`/api/runs/${S.runId}/report?name=${encodeURIComponent(S.reports[0])}`, "_blank");
}

/* ---------------- 历史 ---------------- */

/**
 * 把 `2026-12-01T15:48:15` 显示成人一眼能读的时间。
 *
 * 只做字符串切片，不用 Date 解析：created_at 存的就是本地时间字符串，
 * 丢给 Date 会按"浏览器所在时区"重新解释，换台机器看就对不上。
 */
function fmtTime(iso) {
  const m = /^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})/.exec(String(iso || ""));
  if (!m) return iso || "-";
  const [, y, mo, d, hh, mi] = m;
  const pad = (n) => String(n).padStart(2, "0");
  const now = new Date();
  const dayStr = `${y}-${mo}-${d}`;
  const todayStr = `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`;
  const y2 = new Date(now.getTime() - 86400000);
  const yestStr = `${y2.getFullYear()}-${pad(y2.getMonth() + 1)}-${pad(y2.getDate())}`;
  if (dayStr === todayStr) return `今天 ${hh}:${mi}`;
  if (dayStr === yestStr) return `昨天 ${hh}:${mi}`;
  if (String(y) === String(now.getFullYear())) return `${mo}-${d} ${hh}:${mi}`;
  return `${y}-${mo}-${d} ${hh}:${mi}`;
}

/**
 * 复制文本到剪贴板。
 *
 * 关键：内网是 **HTTP**（`http://192.168.x.x:8000`），不属于 secure context，
 * `navigator.clipboard` 在这种环境下是 undefined —— 只写一行 clipboard API，
 * 现场点下去会毫无反应。所以优先 clipboard，回落隐藏 textarea + execCommand。
 */
function copyText(text) {
  const fallback = () => {
    const ta = document.createElement("textarea");
    ta.value = text;
    ta.style.cssText = "position:fixed;top:-1000px;left:0;opacity:0";
    document.body.appendChild(ta);
    ta.select();
    let ok = false;
    try { ok = document.execCommand("copy"); } catch (e) { ok = false; }
    document.body.removeChild(ta);
    return ok;
  };
  try {
    if (navigator.clipboard && window.isSecureContext) {
      navigator.clipboard.writeText(text).then(
        () => toast(`已复制 ${text}`, "ok"),
        () => {
          const ok = fallback();
          toast(ok ? `已复制 ${text}` : "复制失败，请手动选中", ok ? "ok" : "err");
        });
      return;
    }
  } catch (e) { /* 落到同步回落 */ }
  const ok = fallback();
  toast(ok ? `已复制 ${text}` : "复制失败，请手动选中", ok ? "ok" : "err");
}

/** 点 run id 复制。必须阻止冒泡，否则会顺带打开这一轮的详情。 */
function copyRunId(ev, id) {
  if (ev) ev.stopPropagation();
  copyText(id);
}

async function loadHistory() {
  try {
    const d = await api("/api/runs?limit=8");
    if (!d.runs.length) {
      $("history").innerHTML = `<div class="empty">暂无记录</div>`;
      return;
    }
    $("history").innerHTML = d.runs.map((r) => `
      <div class="item" onclick="watchRun('${r.id}')">
        <span class="rid" title="${esc(r.id)}（点击复制）"
              onclick="copyRunId(event, '${esc(r.id)}')">${esc(r.id.slice(0, 8))}</span>
        <span class="rdut">${esc(r.dut_id)}</span>
        <span class="rtime">${fmtTime(r.created_at)}</span>
        ${badge(r.status)}
      </div>`).join("");
  } catch (e) {
    $("history").innerHTML = `<div class="empty">加载失败：${e.message}</div>`;
  }
}

/* ---------------- 启动 ---------------- */

init();
setInterval(() => { if (!S.es) loadDuts(); }, 10000);

// 支持从统计页跳转过来：/web/?run=<run_id> 直接打开该轮详情
(function openFromQuery() {
  const rid = new URLSearchParams(window.location.search).get("run");
  if (rid) {
    const t = setInterval(() => {
      if (S.suites && S.suites.length) {         // 等列表初始化完再打开
        clearInterval(t);
        watchRun(rid);
      }
    }, 200);
    setTimeout(() => clearInterval(t), 5000);
  }
})();
