/* 前端公共基础层：$ / esc / toast / api / badge / logout
 *
 * 为什么单独抽出来：
 * index.html、grid.html、stats.html 原先各写一套，已经出现行为漂移 ——
 *   - 401 跳转：app.js 用 location.replace，grid.js 用 location.href
 *   - 错误对象：app.js 带 err.code / err.status，另两处不带
 *   - toast 时长：5000ms / 3600ms 不一致
 *   - api()：stats.js 只支持 GET，传 opts 会被忽略
 * 这类"改一处忘另一处"的漂移，和后端曾经出现两套日志解码是同一类问题。
 * 统一到这里后，各页只保留自己的业务逻辑。
 *
 * 加载顺序：必须在 app.js / grid.js / stats.js 之前引入（普通 script，非 module）。
 */

const $ = (id) => document.getElementById(id);

function esc(s) {
  return String(s == null ? "" : s)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

let toastTimer = null;

/** 轻提示。kind: "ok" | "err" | ""（中性）。未传则按成功处理。 */
function toast(msg, kind) {
  const el = $("toast");
  if (!el) return;                       // 某些页面可能没有 toast 容器
  el.textContent = msg;
  el.className = "show " + (kind === undefined ? "ok" : kind);
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { el.className = ""; }, 4500);
}

/**
 * 统一的 fetch 封装。
 * - 401 一律跳登录页并带回跳地址（会话过期时不会只报一句"未登录"）
 * - 错误统一取 detail.message，并挂上 code / status 供调用方分支
 */
async function api(path, opts) {
  const res = await fetch(path, opts);
  let body = null;
  try { body = await res.json(); } catch (e) { /* 非 JSON 响应 */ }

  if (res.status === 401) {
    const next = encodeURIComponent(location.pathname + location.search);
    location.replace(`/web/login.html?next=${next}`);
    throw new Error("未登录");
  }
  if (!res.ok) {
    const d = (body && body.detail) || {};
    const msg = d.message || (typeof d === "string" ? d : `HTTP ${res.status}`);
    const err = new Error(msg);
    err.code = d.code || `HTTP_${res.status}`;
    err.status = res.status;
    throw err;
  }
  return body;
}

function badge(status) {
  const s = status || "pending";
  return `<span class="badge ${esc(s)}">${esc(s.toUpperCase())}</span>`;
}

/* ---------------- 顶栏账号与角色 ----------------
 * 角色配色走工业 HMI 的约定：红=最高权限，靛=开发，绿=常规操作，灰=只读。
 * 文字用中文，因为现场看的是"我能不能动"，不是英文单词。
 *
 * 角色值（库里存的）与显示名是两回事，别混：
 *   owner    → 开发者  平台全部权限，只能服务器 CLI 创建
 *   admin    → 管理员  现场运维，管下级账号、改配置、跑测试
 *   operator → 工程师  跑测试 + 看配置（配置只读，后端拒绝写）
 *   viewer   → 操作员  只看阶段/进度/机台状态/日志报告
 *
 * viewer 这个值刻意不改名：库里已有账号、历史 runs.operator 和审计都按它写的，
 * 改名等于要迁移三处并且和外部脚本对不上。
 */
const ROLE_META = {
  owner:    { label: "开发者", cls: "role-owner" },
  admin:    { label: "管理员", cls: "role-admin" },
  operator: { label: "工程师", cls: "role-operator" },
  viewer:   { label: "操作员", cls: "role-viewer" },
};

/* 与后端 auth.py 的能力元组一一对应。前端只用来"灰按钮/藏面板"，
 * 真正的判定在后端 —— 改 DOM 绕不过去。
 *
 * 关键分层（2026-12-12 定）：
 *   station —— 机位/机台配置详情（IP、凭据、station 绑定）。工程师看不到
 *   plan    —— 测试方案（套件/测试项）。工程师要发起测试，必须能选
 *   board   —— 槽位看板的整批操作。误点一次 40 台一起开跑，所以只给 owner/admin
 */
const CAN = {
  run:     ["owner", "admin", "operator"],   // 单台发起/停止测试
  config:  ["owner", "admin"],               // 改配置
  station: ["owner", "admin"],               // 看机位/机台配置
  plan:    ["owner", "admin", "operator"],   // 看套件与测试项
  board:   ["owner", "admin"],               // 看板整批提交 / 扫码投入
  users:   ["owner", "admin"],               // 账号管理
};

function can(what, role) {
  const list = CAN[what] || [];
  return list.indexOf(role || (window.CUR_ROLE || "")) >= 0;
}

function roleChip(role) {
  const m = ROLE_META[role] || { label: role || "未知", cls: "role-viewer" };
  return `<span class="role-chip ${m.cls}" title="角色：${esc(role || "-")}">${esc(m.label)}</span>`;
}

/**
 * 按角色显隐导航入口：元素上标 `data-need="users|viewConfig|config|run"`。
 *
 * 只是"别让人点进去再吃 403"，不是权限边界 —— 真正的判定在接口层。
 * 手动输 URL 的兜底：配置类页面在自己 init() 里再判一次并跳走。
 */
function applyNavByRole(role) {
  document.querySelectorAll("[data-need]").forEach((el) => {
    el.style.display = can(el.dataset.need, role) ? "" : "none";
  });
}

/**
 * 渲染顶栏账号：`用户名 + 角色标签`。
 * 四个页面共用，避免再出现"某页显示英文 role、某页显示中文"的漂移。
 * 返回当前用户对象（duts.js 需要 role 做写按钮灰化），失败返回 null。
 */
async function loadWho() {
  const el = document.getElementById("who") || document.getElementById("user-info");
  if (!el) return null;
  try {
    const me = await api("/api/auth/me");
    const u = (me && me.user) || {};
    el.innerHTML =
      `<span class="who-name">${esc(u.username || "-")}</span>${roleChip(u.role)}`;
    el.dataset.role = u.role || "";
    window.CUR_ROLE = u.role || "";       // can() 的默认取值来源
    applyNavByRole(u.role || "");
    return u;
  } catch (e) {
    return null;   // 未登录会由 api() 跳转登录页
  }
}

/* ---------------- 顶栏批次进度胶囊 ----------------
 * 老化架整批上架时，现场最关心的是"这批过到第几台"，而不是打开看板再数格子。
 * 这里直接读 /api/lots 的实时计数（服务端用 derive_status 实时推导，不依赖落库状态）。
 *
 * 显示规则：
 *   - 有 running 的批次 → 青色脉冲点 + `批次 通过/总数` + 底部进度条
 *   - 没有 running，但最近一批在 30 分钟内结束 → 绿/红点 + `上批 通过/总数`
 *     （刚跑完能立刻看到结论，不用去翻看板）
 *   - 其余情况隐藏，不在顶栏留装饰性噪音
 * 点击直接跳到该批次的看板视图（grid.html?lot=xxx）。
 */
const LOT_CHIP_MS = 15000;
const LOT_CHIP_RECENT_MIN = 30;
let _lotTimer = null;

function _lotBucketSum(b) {
  return ["pending", "running", "pass", "fail", "stopped", "error", "interrupted"]
    .reduce((a, k) => a + (b && b[k] ? b[k] : 0), 0);
}

function _lotStageText(c) {
  const f = c.fct || {};
  const k = c.kk || {};
  const fT = _lotBucketSum(f);
  const kT = _lotBucketSum(k);
  const fct = `FCT ${f.pass || 0}/${fT}`;
  if (!c.need_kk) {
    return `${fct}${f.fail ? ` · 未过 ${f.fail}` : ""}`;
  }
  return `${fct} · ${kT ? `KK ${k.pass || 0}/${kT}` : "KK 待开始"}`;
}

function _lotChipEl() {
  let el = document.getElementById("lot-chip");
  if (el) return el;
  const nav = document.querySelector(".hdr-actions");
  if (!nav) return null;
  el = document.createElement("a");
  el.id = "lot-chip";
  el.className = "lot-chip";
  el.hidden = true;
  // 放在状态文字之前：数字类信息聚在一起，读的顺序是"批次 → 服务 → 页面"
  nav.insertBefore(el, nav.firstChild);
  return el;
}

function _renderLotChip(el, lot, running) {
  const c = lot.counts || {};
  const total = c.total || lot.expected || 0;
  const pass = c.pass || 0;
  const active = (c.pending || 0) + (c.running || 0);
  const done = Math.max(0, total - active);
  const pct = total ? Math.max(3, Math.round((done / total) * 100)) : 0;
  const state = running ? "running" : (pass === total && total ? "pass" : "fail");

  el.hidden = false;
  el.className = `lot-chip ${state}`;
  el.href = `/web/grid.html?lot=${encodeURIComponent(lot.id)}`;
  el.title = `${lot.name || lot.id}\n${_lotStageText(c)}\n` +
    `进行中 ${active} 台 · 已结束 ${done}/${total} 台\n点击查看该批次槽位看板`;
  // 跑完的那批补一句"几台没过"：光看 39/40 分不清是"过 39"还是"跑了 39"
  const tail = (!running && total - pass > 0) ? ` · ${total - pass} 挂` : "";
  el.innerHTML =
    `<i class="lot-dot"></i>` +
    `<span class="lot-chip-txt">${running ? "批次" : "上批"} ` +
    `<b>${pass}</b>/${total}${tail}</span>` +
    `<span class="lot-chip-bar"><i style="width:${running ? pct : 100}%"></i></span>`;
}

async function loadLotChip() {
  const el = _lotChipEl();
  if (!el) return;
  try {
    const d = await api("/api/lots?limit=8");
    const items = d.lots || [];
    const running = items.find((x) => x.status === "running");
    if (running) {
      _renderLotChip(el, running, true);
      return;
    }
    // 刚结束的那批：30 分钟内给个结论，过期就收起来
    const last = items[0];
    if (last && last.finished_at) {
      const t = new Date(String(last.finished_at).replace(" ", "T")).getTime();
      if (t && Date.now() - t < LOT_CHIP_RECENT_MIN * 60 * 1000) {
        _renderLotChip(el, last, false);
        return;
      }
    }
    el.hidden = true;
  } catch (e) {
    // 接口不可用（未登录/服务重启）时安静隐藏，不要在顶栏留个错误标记
    el.hidden = true;
  }
}

function startLotChip() {
  if (!document.querySelector(".hdr-actions")) return;
  loadLotChip();
  clearInterval(_lotTimer);
  // 页面切到后台就停，切回来立刻补一次 —— 产线常把看板开一整天
  _lotTimer = setInterval(() => {
    if (!document.hidden) loadLotChip();
  }, LOT_CHIP_MS);
}

document.addEventListener("visibilitychange", () => {
  if (!document.hidden && _lotTimer !== null) loadLotChip();
});

if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", startLotChip);
} else {
  startLotChip();
}

async function logout() {
  try {
    await fetch("/api/auth/logout", { method: "POST" });
  } catch (e) { /* 网络异常也照样跳走，别把用户困住 */ }
  location.replace("/web/login.html");
}

/** "2026-11-27T15:33:46" -> "11-27 15:33"，列表里省地方 */
function fmtTime(iso) {
  if (!iso) return "-";
  const s = String(iso).replace("T", " ");
  return s.length >= 16 ? s.slice(5, 16) : s;
}

/**
 * 已运行时长，如 "3m12s" / "1h05m"。
 * 服务端只给 started_at，前端自己算即可 —— 不必每秒请求一次。
 */
function fmtElapsed(iso) {
  if (!iso) return "";
  const t = new Date(String(iso).replace(" ", "T")).getTime();
  if (!t) return "";
  const sec = Math.max(0, Math.floor((Date.now() - t) / 1000));
  const h = Math.floor(sec / 3600);
  const m = Math.floor((sec % 3600) / 60);
  if (h) return `${h}h${String(m).padStart(2, "0")}m`;
  if (m) return `${m}m${String(sec % 60).padStart(2, "0")}s`;
  return `${sec}s`;
}
