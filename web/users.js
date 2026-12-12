/* 账号管理页
 *
 * 这里只做"看起来对不对"，判定全在后端：
 *   后端 /api/users 会按管理半径再判一次 —— 前端把按钮藏起来只是为了少一次 403。
 */

const C = {
  role: "",          // 当前用户角色
  me: "",            // 当前用户名
  users: [],
  manageable: [],    // 后端给出的"我能创建的角色"
  mode: "create",    // create | role | pwd
  target: "",        // 正在编辑的账号
};

const ROLE_LABEL = {
  owner: "开发者",
  admin: "管理员",
  operator: "工程师",
  viewer: "操作员",
};

function roleText(r) {
  return ROLE_LABEL[r] || r || "-";
}

function canManage(u) {
  // 后端已经在每行给了 manageable 标记（含"不能操作自己"的判断），直接用
  return !!u.manageable;
}

function renderUsers() {
  const body = $("u-body");
  if (!C.users.length) {
    body.innerHTML = '<tr><td colspan="6" class="empty">还没有账号</td></tr>';
    return;
  }
  body.innerHTML = C.users.map((u) => {
    // 角色值用等宽小标签、中文定位用正常字：`operator` 这种单词太长，
    // 直接和中文并排会被挤成"工程/师"两行
    const role = `<span class="cell-tag mono">${esc(u.role)}</span> ${esc(roleText(u.role))}`;
    const state = u.enabled
      ? '<span class="badge pass">启用</span>'
      : '<span class="badge pending">禁用</span>';
    const self = u.is_self ? ' <span class="cell-tag">自己</span>' : "";
    let ops = "";
    if (canManage(u)) {
      ops =
        `<button class="link-btn" onclick="openRole('${esc(u.username)}')">改角色</button>` +
        `<button class="link-btn" onclick="openPwd('${esc(u.username)}')">重置密码</button>` +
        (u.enabled
          ? `<button class="link-btn" onclick="toggleUser('${esc(u.username)}',false)">停用</button>`
          : `<button class="link-btn" onclick="toggleUser('${esc(u.username)}',true)">启用</button>`) +
        `<button class="link-btn danger-text" onclick="deleteUser('${esc(u.username)}', '${esc(u.role)}')">删除</button>`;
    } else if (u.is_self) {
      // 自己不能改自己的角色（防自锁），但**必须能改自己的密码**。
      // 之前这里写"请用右上角"，而右上角根本没有改密入口 —— 文案指向空气。
      ops = `<button class="link-btn" onclick="openMyPwd()">修改我的密码</button>`;
    } else if (u.role === "owner") {
      // 只有非 owner 会走到这里（owner 看别的 owner 时 manageable 为 true）
      ops = '<span class="muted">仅开发者（owner）可管理</span>';
    } else {
      ops = '<span class="muted">无管理权限</span>';
    }
    return `<tr class="${u.enabled ? "" : "row-retired"}">
      <td class="mono">${esc(u.username)}${self}</td>
      <td>${role}</td>
      <td>${state}</td>
      <td class="mono muted">${esc(u.last_login_at || "-")}</td>
      <td class="mono muted">${esc(u.created_at || "-")}</td>
      <td>${ops}</td>
    </tr>`;
  }).join("");
}

async function reload() {
  const d = await api("/api/users");
  C.users = d.users || [];
  C.manageable = d.manageable_roles || [];
  $("u-stat").textContent = `共 ${d.total} 个账号`;
  renderUsers();
}

async function loadAudit() {
  try {
    const d = await api("/api/audit?limit=100");
    const items = d.items || [];
    $("a-stat").textContent = items.length ? `最近 ${items.length} 条` : "暂无记录";
    const body = $("a-body");
    if (!items.length) {
      body.innerHTML = '<tr><td colspan="6" class="empty">暂无审计记录</td></tr>';
      return;
    }
    body.innerHTML = items.map((r) => `<tr>
      <td class="mono muted">${esc(r.ts)}</td>
      <td class="mono">${esc(r.actor)}${r.actor_role ? ` <span class="cell-tag">${esc(roleText(r.actor_role))}</span>` : ""}</td>
      <td class="mono">${esc(r.action)}</td>
      <td class="mono">${esc(r.target || "-")}</td>
      <td class="muted">${esc(r.detail || "")}</td>
      <td class="mono muted">${esc(r.ip || "-")}</td>
    </tr>`).join("");
  } catch (e) {
    $("a-body").innerHTML = `<tr><td colspan="6" class="empty">${esc(e.message)}</td></tr>`;
  }
}

/* ---------------- 弹窗 ---------------- */

function roleOptions(selected) {
  const list = C.manageable.length ? C.manageable : ["operator", "viewer"];
  return list.map((r) =>
    `<option value="${esc(r)}"${r === selected ? " selected" : ""}>` +
    `${esc(r)} · ${esc(roleText(r))}</option>`).join("");
}

function showMsg(text, kind) {
  const el = $("m-msg");
  el.textContent = text || "";
  el.className = "modal-msg " + (kind || "");
}

function openMyPwd() {
  C.mode = "mypwd";
  C.target = C.me;
  $("m-title").textContent = `修改我的密码 · ${C.me}`;
  // 改自己密码不需要看用户名/角色，直接收起这两行，避免出现
  // "角色下拉默认选中 operator" 这种一眼看去像改错人的误导
  $("username-field").style.display = "none";
  $("role-field").style.display = "none";
  $("f-password").placeholder = "至少 6 位，建议含大小写与符号";
  $("oldpwd-field").style.display = "";
  $("pwd2-field").style.display = "";
  $("pwd-field").style.display = "";
  $("pwd-label").innerHTML = '新密码 <span class="req">*</span>';
  $("f-oldpwd").value = "";
  $("f-password").value = "";
  $("f-pwd2").value = "";
  showMsg("改完密码后所有设备（含当前页）需要重新登录。", "info");
  $("mask").classList.add("show");
  $("f-oldpwd").focus();
}

function openForm(username) {
  C.mode = "create";
  C.target = "";
  $("m-title").textContent = "新增账号";
  $("username-field").style.display = "";
  $("role-field").style.display = "";
  $("f-password").placeholder = "至少 6 位；建完请让对方首次登录后修改";
  $("f-username").value = "";
  $("f-username").disabled = false;
  $("f-role").innerHTML = roleOptions("operator");
  $("pwd-field").style.display = "";
  $("pwd-label").innerHTML = '初始密码 <span class="req">*</span>';
  $("f-password").value = "";
  $("oldpwd-field").style.display = "none";
  $("pwd2-field").style.display = "none";
  $("f-oldpwd").value = "";
  $("f-pwd2").value = "";
  showMsg("");
  $("mask").classList.add("show");
  $("f-username").focus();
}

function openRole(username) {
  const u = C.users.find((x) => x.username === username);
  if (!u) return;
  C.mode = "role";
  C.target = username;
  $("m-title").textContent = `修改角色 · ${username}`;
  $("username-field").style.display = "";
  $("role-field").style.display = "";
  $("f-username").value = username;
  $("f-username").disabled = true;
  $("f-role").innerHTML = roleOptions(u.role);
  $("pwd-field").style.display = "none";
  $("oldpwd-field").style.display = "none";
  $("pwd2-field").style.display = "none";
  showMsg("改角色会立即踢掉该账号所有会话，对方需重新登录。", "info");
  $("mask").classList.add("show");
}

function openPwd(username) {
  C.mode = "pwd";
  C.target = username;
  $("m-title").textContent = `重置密码 · ${username}`;
  $("username-field").style.display = "";
  $("role-field").style.display = "";
  $("f-password").placeholder = "至少 6 位，建议含大小写与符号";
  $("f-username").value = username;
  $("f-username").disabled = true;
  $("f-role").innerHTML = roleOptions("");
  $("f-role").disabled = true;
  $("pwd-field").style.display = "";
  $("pwd-label").innerHTML = '新密码 <span class="req">*</span>';
  $("f-password").value = "";
  $("oldpwd-field").style.display = "none";
  $("pwd2-field").style.display = "none";
  showMsg("重置后该账号所有会话失效，需用新密码重新登录。", "info");
  $("mask").classList.add("show");
  $("f-password").focus();
}

function closeModal() {
  $("mask").classList.remove("show");
  $("f-role").disabled = false;
  $("f-username").disabled = false;
}

async function submitForm() {
  const pwd = $("f-password").value;
  try {
    if (C.mode === "mypwd") {
      const oldpwd = $("f-oldpwd").value;
      if (!oldpwd) return showMsg("请先输入原密码", "err");
      if (!pwd || pwd.length < 6) return showMsg("新密码至少 6 位", "err");
      if (pwd !== $("f-pwd2").value) return showMsg("两次输入的新密码不一致", "err");
      if (pwd === oldpwd) return showMsg("新密码不能与原密码相同", "err");
      await api("/api/auth/password", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ old_password: oldpwd, new_password: pwd }),
      });
      closeModal();
      // 服务端已删掉本账号全部会话，当前页面再请求就是 401，直接回登录页更清楚
      alert("密码已修改，请用新密码重新登录。");
      location.replace("/web/login.html");
      return;
    }
    if (C.mode === "create") {
      const username = $("f-username").value.trim();
      const role = $("f-role").value;
      if (!username) return showMsg("用户名不能为空", "err");
      if (!pwd || pwd.length < 6) return showMsg("密码至少 6 位", "err");
      await api("/api/users", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ username, password: pwd, role }),
      });
      toast(`已创建 ${username}（${roleText(role)}）`);
    } else if (C.mode === "role") {
      await api(`/api/users/${encodeURIComponent(C.target)}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ role: $("f-role").value }),
      });
      toast(`已更新 ${C.target} 的角色`);
    } else {
      if (!pwd || pwd.length < 6) return showMsg("密码至少 6 位", "err");
      await api(`/api/users/${encodeURIComponent(C.target)}/password`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ password: pwd }),
      });
      toast(`已重置 ${C.target} 的密码`);
    }
    closeModal();
    await reload();
    await loadAudit();
  } catch (e) {
    showMsg(e.message, "err");
  }
}

/**
 * 物理删除账号（用户要求：页面不再显示、数据库清除）。
 *
 * 这里用两次确认：第一次说清后果，第二次是浏览器原生 confirm —— 不是为了麻烦，
 * 而是这个动作**不可撤销**，且历史 runs.operator 里的名字会变成"查不到身份的记录"。
 * 单纯停用请用「停用」，它保留账号与追溯关系。
 */
async function deleteUser(username, role) {
  const tip = `即将删除账号「${username}」（${roleText(role)}）。\n\n`
    + "这个动作不可撤销：\n"
    + "· 账号与登录会话立即从数据库清除\n"
    + "· 该用户名下的历史测试记录仍然保留，但再按操作人筛选就找不到这个账号了\n"
    + "· 若之后重建同名账号，新旧历史会混在同一串名字下\n\n"
    + "如果只是人员离职但仍需追溯，请改用「停用」。\n\n确定删除？";
  if (!confirm(tip)) return;
  if (!confirm(`再次确认：永久删除「${username}」？`)) return;
  try {
    await api(`/api/users/${encodeURIComponent(username)}`, { method: "DELETE" });
    toast(`已删除账号 ${username}`);
    await reload();
    await loadAudit();
  } catch (e) {
    toast(e.message, "err");
  }
}

async function toggleUser(username, enable) {
  const u = C.users.find((x) => x.username === username);
  if (!u) return;
  if (!enable && !confirm(`停用「${username}」？该账号会立即掉线，历史记录保留。`)) return;
  try {
    await api(`/api/users/${encodeURIComponent(username)}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ enabled: enable }),
    });
    toast(enable ? `已启用 ${username}` : `已停用 ${username}`);
    await reload();
    await loadAudit();
  } catch (e) {
    toast(e.message, "err");
  }
}

async function init() {
  const me = await loadWho();
  C.role = (me && me.role) || "";
  C.me = (me && me.username) || "";
  // 手动输 URL 的兜底：没有账号管理权限就别停在这页
  if (!can("users", C.role)) {
    location.replace("/web/grid.html");
    return;
  }
  await reload();
  await loadAudit();
}

init();
