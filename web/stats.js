/* MOC 测试平台 · 统计页（原生 JS，无构建工具） */

const $ = (id) => document.getElementById(id);
let CMP = null;

function esc(s) {
  return String(s == null ? "" : s)
    .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

let toastTimer = null;
function toast(msg, kind) {
  const el = $("toast");
  el.textContent = msg;
  el.className = "show " + (kind || "ok");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { el.className = ""; }, 5000);
}

async function api(path) {
  const res = await fetch(path);
  let body = null;
  try { body = await res.json(); } catch (e) { /* ignore */ }
  if (res.status === 401) {
    const next = encodeURIComponent(location.pathname + location.search);
    location.replace(`/web/login.html?next=${next}`);
    throw new Error("未登录");
  }
  if (!res.ok) {
    const d = (body && body.detail) || {};
    throw new Error(d.message || `HTTP ${res.status}`);
  }
  return body;
}

async function logout() {
  try {
    await fetch("/api/auth/logout", { method: "POST" });
  } catch (e) { /* ignore */ }
  location.replace("/web/login.html");
}

function rateClass(rate) {
  if (rate >= 50) return "rate-bad";
  if (rate > 0) return "rate-warn";
  return "rate-ok";
}

/* ---------------- 测试项失败率 ---------------- */

async function loadDuts() {
  try {
    const d = await api("/api/duts");
    const opts = ['<option value="">全部</option>'];
    for (const x of d.duts || []) {
      opts.push(`<option value="${esc(x.dut_id)}">${esc(x.name)}（${esc(x.dut_id)}）</option>`);
    }
    $("f-dut").innerHTML = opts.join("");
  } catch (e) {
    $("f-dut").innerHTML = '<option value="">全部</option>';
  }
}

async function loadStats() {
  const dut = $("f-dut").value;
  const days = $("f-days").value;
  $("item-body").innerHTML = '<tr><td colspan="9" class="muted">加载中…</td></tr>';
  $("item-hint").textContent = "加载中…";
  try {
    const q = new URLSearchParams({ days });
    if (dut) q.set("dut_id", dut);
    const d = await api(`/api/stats/items?${q.toString()}`);
    renderStats(d.items || []);
    $("item-hint").textContent = `共 ${d.total} 项（按测试项+套件分组）`;
  } catch (e) {
    $("item-body").innerHTML = `<tr><td colspan="9" class="muted">加载失败：${esc(e.message)}</td></tr>`;
    $("item-hint").textContent = "加载失败";
  }
}

function renderStats(items) {
  if (!items.length) {
    $("item-body").innerHTML = '<tr><td colspan="9" class="muted">暂无数据（还没有跑过测试，或所选范围内没有记录）</td></tr>';
    return;
  }
  $("item-body").innerHTML = items.map((it) => {
    const last = it.last_status
      ? `<a class="link" href="/web/?run=${encodeURIComponent(it.last_run)}" title="打开该轮">${esc(it.last_status)}</a>`
      : '<span class="muted">-</span>';
    return `<tr>
      <td class="mono">${esc(it.test_id)}</td>
      <td class="muted">${esc(it.suite || "-")}</td>
      <td class="mono">${esc(it.module)}</td>
      <td class="num">${it.runs}</td>
      <td class="num">${it.pass_n || 0}</td>
      <td class="num">${it.fail_n || 0}</td>
      <td class="num">${it.skip_n || 0}</td>
      <td class="num ${rateClass(it.fail_rate)}">${it.fail_rate}%</td>
      <td>${last}</td>
    </tr>`;
  }).join("");
}

/* ---------------- 两轮对比 ---------------- */

async function loadRuns() {
  try {
    const d = await api("/api/runs?limit=100");
    const list = d.runs || [];
    const opts = list.map((r) => {
      const n = r.items_count || 0;
      const tail = n > 0 ? `${n} 项` : "无可解析结果";
      return `<option value="${esc(r.id)}">${esc(r.created_at)} · ${esc(r.dut_id)} · ${esc(r.status)} · ${esc(r.id)} · ${tail}</option>`;
    });
    const html = opts.join("") || '<option value="">暂无记录</option>';
    $("f-a").innerHTML = html;
    $("f-b").innerHTML = html;

    // 默认选"最近两轮有测试项结果"的，避免默认落到只有 KK 日志的轮次（会显示成全部新增）
    const withItems = list.filter((r) => (r.items_count || 0) > 0);
    if (withItems.length >= 2) {
      $("f-b").value = withItems[0].id;
      $("f-a").value = withItems[1].id;
    } else if (list.length >= 2) {
      $("f-b").value = list[0].id;
      $("f-a").value = list[1].id;
    }
    if (list.length) loadCompare();
  } catch (e) {
    $("cmp-hint").textContent = `加载失败：${e.message}`;
  }
}

async function loadCompare() {
  const a = $("f-a").value;
  const b = $("f-b").value;
  if (!a || !b) return;
  if (a === b) {
    $("cmp-summary").textContent = "基准轮与对比轮相同，请选择不同的两轮。";
    $("cmp-body").innerHTML = "";
    return;
  }
  $("cmp-hint").textContent = "对比中…";
  try {
    CMP = await api(`/api/stats/compare?a=${encodeURIComponent(a)}&b=${encodeURIComponent(b)}`);
    $("cmp-hint").textContent = `共 ${CMP.summary.total} 项`;
    renderCompare();
  } catch (e) {
    $("cmp-hint").textContent = `对比失败：${e.message}`;
    $("cmp-body").innerHTML = `<tr><td colspan="6" class="muted">${esc(e.message)}</td></tr>`;
  }
}

function changeLabel(c) {
  const map = {
    fixed: ['修复', 'rate-ok'],
    broke: ['恶化', 'rate-bad'],
    added: ['新增', ''],
    removed: ['消失', 'muted'],
    changed: ['变化', 'rate-warn'],
    same: ['未变', 'muted'],
  };
  const [txt, cls] = map[c] || [c, ''];
  return `<span class="${cls}">${txt}</span>`;
}

function statusCell(s) {
  if (!s) return '<span class="muted">-</span>';
  const cls = s === "PASS" ? "rate-ok" : (s === "FAIL" ? "rate-bad" : "rate-warn");
  return `<span class="${cls}">${esc(s)}</span>`;
}

function renderCompare() {
  if (!CMP) return;
  const s = CMP.summary;
  $("cmp-summary").innerHTML =
    `<span class="rate-ok">修复 ${s.fixed}</span> · ` +
    `<span class="rate-bad">恶化 ${s.broke}</span> · ` +
    `<span class="rate-warn">变化 ${s.changed || 0}</span> · ` +
    `<span class="muted">新增 ${s.added || 0} / 消失 ${s.removed || 0} / 未变 ${s.same}</span> · ` +
    `合计 ${s.total} 项`;

  // 两侧都为 0 可比项时，说明有一轮没解析出结果（例如只跑了 KK）
  const comparable = (s.fixed || 0) + (s.broke || 0) + (s.same || 0) + (s.changed || 0);
  if (!comparable) {
    $("cmp-hint").textContent =
      "提示：其中一轮没有可解析的测试项结果（只跑了 KK，或该轮没有 fct 日志），下面显示的是单边差异";
  }

  const showAll = $("f-all").checked;
  const rows = (CMP.items || []).filter((r) => showAll || r.change !== "same");
  if (!rows.length) {
    $("cmp-body").innerHTML = '<tr><td colspan="6" class="muted">两轮结果完全一致（勾选「显示未变化项」可查看全部）</td></tr>';
    return;
  }
  $("cmp-body").innerHTML = rows.map((r) => `<tr>
    <td class="mono">${esc(r.test_id)}</td>
    <td class="mono">${esc(r.module)}</td>
    <td>${statusCell(r.status_a)}</td>
    <td>${statusCell(r.status_b)}</td>
    <td>${changeLabel(r.change)}</td>
    <td class="muted" title="${esc(r.message_b)}">${esc((r.message_b || "").slice(0, 70))}</td>
  </tr>`).join("");
}

/* ---------------- 启动 ---------------- */

(async function init() {
  try {
    const me = await api("/api/auth/me");
    if (me && me.user) $("who").textContent = `${me.user.username}（${me.user.role}）`;
  } catch (e) { /* 401 已跳转 */ }
  await loadDuts();
  await loadStats();
  await loadRuns();
})();
