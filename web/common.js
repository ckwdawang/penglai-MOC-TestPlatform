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
