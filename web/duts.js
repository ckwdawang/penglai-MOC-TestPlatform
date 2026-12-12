/* 机位配置页：槽位与 DUT 档案的增删改
 *
 * 与另两个页面的分工：
 *   单台测试（/web/）        —— 选一台跑测试
 *   槽位看板（/web/grid.html）—— 一屏看全部状态、整批提交
 *   机位配置（本页）          —— 配"有几个槽位、每个槽位是哪台机器"
 *
 * 数据模型刻意把「位置」和「机器」分开：
 *   机架尺寸（rows × cols）决定画多少个格子，档案里的 slot_code 决定哪个格子有机器。
 *   这样空槽位也能显示出来（"这里本该有一台"），而不是像以前那样"没档案就没格子"。
 */

const C = {
  duts: [],
  rack: { rows: 4, cols: 10, name: "A" },
  suites: [],
  stations: [],    // config/stations 清单（机台配置）
  role: "",
  editing: null,   // 正在编辑的 dut_id（null = 新增）
  retired: false,  // editing 的那个是否已退役
};

function val(id) {
  const el = $(id);
  return el ? String(el.value || "").trim() : "";
}

/* ---------------- 加载 ---------------- */

async function loadSuites() {
  try {
    const d = await api("/api/suites");
    C.suites = (d.suites || []).map((s) => s.suite);
  } catch (e) {
    C.suites = [];
  }
  const opts = C.suites.map((s) => `<option value="${esc(s)}">${esc(s)}</option>`).join("");
  for (const id of ["f-suite", "b-suite"]) {
    const el = $(id);
    if (el) el.innerHTML = `<option value="">各机位默认</option>` + opts;
  }
}

/**
 * 机台配置（config/stations/*.yaml）清单，供"绑定"下拉使用。
 *
 * 绑定的意义：下发测试前按该配置**全量前置采集变量**（含从设备导出的），
 * 采不到就整轮不启动。不绑定则完全走旧的 config/env 路径，行为与之前一致。
 */
async function loadStations() {
  try {
    const d = await api("/api/stations");
    C.stations = d.stations || [];
  } catch (e) {
    C.stations = [];
  }
  const el = $("f-station");
  if (!el) return;
  const opts = C.stations.map((st) => {
    const caps = (st.targets || [])
      .filter((t) => t.enabled)
      .map((t) => `${t.role}/${t.transport}`)
      .join(" ");
    return `<option value="${esc(st.id)}">${esc(st.id)} · ${esc(st.name)}` +
           (caps ? `（${esc(caps)}）` : "") + `</option>`;
  }).join("");
  el.innerHTML = `<option value="">不绑定（走 config/env 旧路径）</option>` + opts;
}

async function reload() {
  await loadDuts();
  await loadRack();
  renderRack();
  renderTable();
}

async function loadDuts() {
  const withRetired = $("show-retired").checked ? "?include_retired=true" : "";
  const d = await api("/api/duts" + withRetired);
  C.duts = d.duts || [];
}

async function loadRack() {
  const r = await api("/api/rack");
  C.rack = { rows: r.rows || 4, cols: r.cols || 10, name: r.name || "A" };
  $("r-name").value = C.rack.name;
  $("r-rows").value = C.rack.rows;
  $("r-cols").value = C.rack.cols;
  $("b-rack").value = C.rack.name;
  $("b-perrow").value = C.rack.cols;
  $("rack-info").textContent =
    `机架 ${C.rack.name} · ${C.rack.rows} 排 × ${C.rack.cols} 列 = ${C.rack.rows * C.rack.cols} 槽`;
}

/* ---------------- 槽位网格 ---------------- */

function dotClass(d) {
  if (d.retired) return "muted";
  if (d.busy) return "err";
  if (!d.enabled) return "warn";
  return "ok";
}

function cellHtml(d) {
  const cls = ["cfg-cell"];
  if (d.retired) cls.push("retired");
  else if (d.busy) cls.push("busy");
  else if (!d.enabled) cls.push("off");
  const tags = [];
  if (d.busy) tags.push(`<span class="cell-tag err">测试中</span>`);
  else if (d.retired) tags.push(`<span class="cell-tag">已退役</span>`);
  else if (!d.enabled) tags.push(`<span class="cell-tag">已禁用</span>`);
  if (d.suite) tags.push(`<span class="cell-tag">${esc(d.suite)}</span>`);
  return `
    <div class="${cls.join(" ")}" data-dut="${esc(d.dut_id)}" title="${esc(d.dut_id)} · ${esc(d.name)}">
      <div class="cell-top">
        <span class="cell-code">${esc(d.slot_code)}</span>
        <i class="dot ${dotClass(d)}"></i>
      </div>
      <div class="cell-name">${esc(d.name)}</div>
      <div class="cell-ip mono">${esc(d.os_ip || "未配 IP")}</div>
      <div class="cell-tags">${tags.join("")}</div>
    </div>`;
}

function emptyCellHtml(code) {
  return `
    <div class="cfg-cell empty" data-slot="${esc(code)}" title="空槽位 ${esc(code)}，点击投入设备">
      <div class="cell-top"><span class="cell-code">${esc(code)}</span></div>
      <div class="cell-add">＋ 投入</div>
    </div>`;
}

function renderRack() {
  const { rows, cols } = C.rack;
  const bySlot = {};
  const loose = [];
  for (const d of C.duts) {
    if (d.slot_code) bySlot[d.slot_code] = d;
    else if (!d.retired) loose.push(d);
  }
  const out = [];
  for (let r = 1; r <= rows; r++) {
    const cells = [];
    for (let c = 1; c <= cols; c++) {
      const code = `R${r}-S${c}`;
      const d = bySlot[code];
      cells.push(d ? cellHtml(d) : emptyCellHtml(code));
    }
    out.push(`
      <div class="rack-row">
        <div class="row-tag">R${r}</div>
        <div class="rack-cells" style="grid-template-columns:repeat(${cols},minmax(0,1fr))">
          ${cells.join("")}
        </div>
      </div>`);
  }
  $("rack").innerHTML = out.join("");

  const used = C.duts.filter((d) => d.slot_code && !d.retired).length;
  const total = rows * cols;
  const running = C.duts.filter((d) => d.busy).length;
  $("rack-stat").textContent =
    `已占 ${used}/${total} 槽` + (running ? ` · 测试中 ${running}` : "");

  // 没分配槽位的机位单独列一条：它们仍在测试页可选，但在看板上没有位置，
  // 不显示出来就成了"配置里有、看板上找不到"的黑洞
  if (loose.length) {
    $("unslotted").innerHTML =
      `<span class="muted">未分配槽位（${loose.length}）：</span>` +
      loose.map((d) =>
        `<span class="chip" data-dut="${esc(d.dut_id)}">${esc(d.name)} · ${esc(d.os_ip || "无 IP")}</span>`
      ).join("");
  } else {
    $("unslotted").innerHTML = "";
  }
}

/* ---------------- 列表 ---------------- */

function match(d, q) {
  if (!q) return true;
  return [d.slot_code, d.dut_id, d.name, d.os_ip, d.bmc_ip, d.env, d.suite]
    .join(" ").toLowerCase().includes(q);
}

function stateBadge(d) {
  if (d.retired) return `<span class="badge skipped">已退役</span>`;
  if (d.busy) return `<span class="badge running">测试中</span>`;
  if (!d.enabled) return `<span class="badge pending">已禁用</span>`;
  return `<span class="badge pass">启用</span>`;
}

function renderTable() {
  const q = val("q").toLowerCase();
  const rows = C.duts.filter((d) => match(d, q));
  if (!rows.length) {
    $("tbody").innerHTML = `<tr><td colspan="10" class="empty">${
      C.duts.length ? "没有匹配的机位" : "还没有机位，点右上「＋ 新增机位」或「批量添加」"}</td></tr>`;
    $("list-stat").textContent = `0 / ${C.duts.length}`;
    return;
  }
  $("tbody").innerHTML = rows.map((d) => `
    <tr class="${d.retired ? "row-retired" : ""}" data-dut="${esc(d.dut_id)}">
      <td class="mono">${esc(d.slot_code || "—")}</td>
      <td class="mono">${esc(d.dut_id)}</td>
      <td>${esc(d.name)}</td>
      <td class="mono">${esc(d.os_ip || "—")}</td>
      <td class="mono">${esc(d.bmc_ip || "—")}</td>
      <td>${esc(d.env || "—")}</td>
      <td>${esc(d.suite || "—")}</td>
      <td class="mono">${d.station
        ? `<span title="config/stations/${esc(d.station)}.yaml">${esc(d.station)}</span>`
        : "—"}</td>
      <td>${stateBadge(d)}</td>
      <td>
        <button class="link-btn" data-act="edit">编辑</button>
        ${d.retired
          ? `<button class="link-btn" data-act="restore">恢复</button>`
          : `<button class="link-btn danger-text" data-act="retire">退役</button>`}
      </td>
    </tr>`).join("");
  $("list-stat").textContent = `显示 ${rows.length} / ${C.duts.length}`;
}

/* ---------------- 表单 ---------------- */

function findByDut(id) {
  return C.duts.find((d) => d.dut_id === id) || null;
}

function fillSuites(selected) {
  const el = $("f-suite");
  el.value = selected || "";
  if (selected && el.value !== selected) {
    // env 里手写的套件不在 /api/suites 列表里时，补一个选项，别把值悄悄改掉
    el.insertAdjacentHTML("beforeend",
      `<option value="${esc(selected)}">${esc(selected)}</option>`);
    el.value = selected;
  }
}

function openForm(dutId, slotCode) {
  C.editing = dutId || null;
  const d = dutId ? findByDut(dutId) : null;
  C.retired = !!(d && d.retired);

  $("m-title").textContent = d ? `编辑机位 · ${d.dut_id}` : "新增机位";
  $("f-dutid").value = d ? d.dut_id : "";
  $("f-dutid").disabled = !!d;          // 主键不可改（历史 run 引用它）
  $("f-name").value = d ? d.name : "";
  $("f-slot").value = d ? (d.slot_code || "") : (slotCode || "");
  $("f-env").value = d ? (d.env || "dev") : "dev";
  fillSuites(d ? d.suite : "");
  $("f-station").value = d ? (d.station || "") : "";
  $("f-osip").value = d ? d.os_ip : "";
  $("f-bmcip").value = d ? d.bmc_ip : "";
  $("f-enabled").checked = d ? !!d.enabled : true;
  $("f-note").value = d ? d.note : "";
  $("f-user").value = "";
  $("f-pwd").value = "";
  $("m-msg").textContent = "";
  $("m-msg").className = "modal-msg";

  const show = (id, on) => { $(id).style.display = on ? "" : "none"; };
  show("btn-retire", !!d && !C.retired);
  show("btn-hard", !!d);
  show("btn-restore", !!C.retired);
  show("btn-save", !C.retired);

  if (C.retired) {
    $("m-msg").textContent = "该机位已退役：可以查看或恢复，恢复后才能修改。";
    $("m-msg").className = "modal-msg info";
  }
  $("mask").classList.add("show");
  if (!d) setTimeout(() => $("f-dutid").focus(), 30);
}

function closeModal() {
  $("mask").classList.remove("show");
  C.editing = null;
}

function msg(text, kind) {
  const el = $("m-msg");
  el.textContent = text || "";
  el.className = "modal-msg " + (kind || "");
}

async function submitForm() {
  const payload = {
    name: val("f-name"),
    env: val("f-env"),
    suite: val("f-suite"),
    os_ip: val("f-osip"),
    bmc_ip: val("f-bmcip"),
    slot_code: val("f-slot"),
    station: val("f-station"),
    note: val("f-note"),
    enabled: $("f-enabled").checked,
  };
  // 账号密码只在填了才提交：留空 = 保持原值（不是清空）。
  // 否则"改个备注"就会把单独配的账号顺手抹掉，回落到 env 的公用账号。
  const user = val("f-user");
  const pwd = val("f-pwd");
  if (user) payload.os_user = user;
  if (pwd) payload.os_pass = pwd;

  const btn = $("btn-save");
  btn.disabled = true;
  try {
    if (C.editing) {
      await api(`/api/duts/${encodeURIComponent(C.editing)}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
    } else {
      const dutId = val("f-dutid");
      if (!dutId) throw new Error("机位编号必填");
      payload.dut_id = dutId;
      payload.rack = C.rack.name;
      await api("/api/duts", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
    }
    closeModal();
    toast(C.editing ? "已保存" : "已新增");
    await reload();
  } catch (e) {
    msg(e.message, "err");
  } finally {
    btn.disabled = false;
  }
}

async function retireCurrent() {
  if (!C.editing) return;
  if (!confirm(`退役「${C.editing}」？\n\n退役后不再出现在测试页和看板，历史报告仍保留。\n槽位与 IP 会立即释放，可分配给新设备。`)) return;
  try {
    await api(`/api/duts/${encodeURIComponent(C.editing)}`, { method: "DELETE" });
    closeModal();
    toast("已退役");
    await reload();
  } catch (e) {
    msg(e.message, "err");
  }
}

async function hardDeleteCurrent() {
  if (!C.editing) return;
  if (!confirm(`彻底删除「${C.editing}」？\n\n会从数据库移除整条记录，不可恢复。\n跑过测试的机位不允许删除（历史报告会指不到机位），只能退役。`)) return;
  try {
    await api(`/api/duts/${encodeURIComponent(C.editing)}?hard=true`, { method: "DELETE" });
    closeModal();
    toast("已删除");
    await reload();
  } catch (e) {
    msg(e.message, "err");
  }
}

async function restoreCurrent() {
  if (!C.editing) return;
  try {
    await api(`/api/duts/${encodeURIComponent(C.editing)}/restore`, { method: "POST" });
    closeModal();
    toast("已恢复");
    await reload();
  } catch (e) {
    msg(e.message, "err");
  }
}

/* ---------------- 机架尺寸 ---------------- */

async function saveRack() {
  const rows = parseInt(val("r-rows"), 10);
  const cols = parseInt(val("r-cols"), 10);
  if (!(rows >= 1) || !(cols >= 1)) {
    toast("排数和单排槽位都要 ≥ 1", "err");
    return;
  }
  try {
    await api("/api/rack", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ rows, cols, name: val("r-name") || "A" }),
    });
    toast("机架尺寸已保存");
    await reload();
  } catch (e) {
    toast(e.message, "err");
  }
}

/* ---------------- 批量添加 ---------------- */

function openBulk() {
  $("b-msg").textContent = "";
  $("b-msg").className = "modal-msg";
  $("b-start").value = "R1-S1";
  $("b-count").value = C.rack.cols;
  $("b-perrow").value = C.rack.cols;
  $("b-rack").value = C.rack.name;
  $("b-ip").value = "";
  $("bmask").classList.add("show");
  setTimeout(() => $("b-start").focus(), 30);
}

function closeBulk() {
  $("bmask").classList.remove("show");
}

async function submitBulk() {
  const body = {
    start_slot: val("b-start"),
    count: parseInt(val("b-count"), 10) || 0,
    rack: val("b-rack") || "A",
    env: val("b-env"),
    suite: val("b-suite"),
    os_ip: val("b-ip"),
    ip_step: parseInt(val("b-step"), 10) || 0,
    enabled: $("b-enabled").checked,
    id_prefix: val("b-prefix") || "工位-",
    start_seq: parseInt(val("b-seq"), 10) || null,
    per_row: parseInt(val("b-perrow"), 10) || null,
    name_pattern: val("b-pattern") || "{id}",
  };
  if (!body.count) { $("b-msg").textContent = "数量要 ≥ 1"; $("b-msg").className = "modal-msg err"; return; }
  const btn = $("btn-bulk");
  btn.disabled = true;
  try {
    const r = await api("/api/duts/bulk", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    const parts = [`已创建 ${r.created.length} 台`];
    if (r.skipped && r.skipped.length) parts.push(`跳过 ${r.skipped.length}（槽位已占用）`);
    if (r.errors && r.errors.length) parts.push(`失败 ${r.errors.length}`);
    const detail = [
      ...(r.skipped || []).map((x) => `跳过 ${x.slot_code}：${x.reason}`),
      ...(r.errors || []).map((x) => `失败 ${x.slot_code || ""}：${x.reason}`),
    ];
    $("b-msg").innerHTML = esc(parts.join(" · ")) +
      (detail.length ? `<div class="bulk-detail">${detail.map((t) => esc(t)).join("<br>")}</div>` : "");
    $("b-msg").className = "modal-msg " + (r.errors && r.errors.length ? "err" : "ok");
    await reload();
  } catch (e) {
    $("b-msg").textContent = e.message;
    $("b-msg").className = "modal-msg err";
  } finally {
    btn.disabled = false;
  }
}

/* ---------------- 导入 / 导出 ---------------- */

async function importYaml() {
  if (!confirm("从 config/dut_profiles/*.yaml 导入到数据库？\n\n已存在的编号会跳过（不覆盖现场改过的配置）。")) return;
  try {
    const r = await api("/api/duts/import", { method: "POST" });
    const n = (r.imported || []).length;
    const s = (r.skipped || []).length;
    const e = (r.errors || []).length;
    toast(`导入 ${n} 条` + (s ? `，跳过 ${s}` : "") + (e ? `，失败 ${e}` : ""),
          e ? "err" : undefined);
    if (e) console.warn("导入失败明细", r.errors);
    await reload();
  } catch (e) {
    toast(e.message, "err");
  }
}

function exportDuts() {
  location.href = "/api/duts/export";
}

/* ---------------- 事件绑定 ---------------- */

function bindDelegates() {
  $("rack").addEventListener("click", (ev) => {
    const cell = ev.target.closest(".cfg-cell");
    if (!cell) return;
    if (cell.dataset.dut) openForm(cell.dataset.dut);
    else if (cell.dataset.slot) openForm(null, cell.dataset.slot);
  });
  $("unslotted").addEventListener("click", (ev) => {
    const chip = ev.target.closest(".chip");
    if (chip && chip.dataset.dut) openForm(chip.dataset.dut);
  });
  $("tbody").addEventListener("click", async (ev) => {
    const btn = ev.target.closest("button[data-act]");
    const tr = ev.target.closest("tr[data-dut]");
    if (!tr) return;
    const id = tr.dataset.dut;
    if (!btn || btn.dataset.act === "edit") { openForm(id); return; }
    if (btn.dataset.act === "retire") {
      const d = findByDut(id);
      openForm(id);
      if (d && d.busy) { msg("该机位正在测试中，无法退役", "err"); return; }
      await retireCurrent();
    } else if (btn.dataset.act === "restore") {
      try {
        await api(`/api/duts/${encodeURIComponent(id)}/restore`, { method: "POST" });
        toast("已恢复");
        await reload();
      } catch (e) { toast(e.message, "err"); }
    }
  });
}

/** 没有改配置的权限就灰掉写入口：后端也会拦，这里只是别让人白点一遍。
 *
 * 注意用的是 can("config") 而不是 role === "admin"：
 * 之前写死 admin，导致 owner（开发者）在机位配置页所有按钮都被禁用 ——
 * 权限最高的角色反而不能操作，是典型的"角色判断散落各处"的坑。
 */
function applyRole() {
  if (can("config", C.role)) return;
  const sel = '[onclick*="saveRack"],[onclick*="openBulk"],[onclick*="importYaml"],' +
              '[onclick*="openForm"],#btn-save,#btn-retire,#btn-hard,#btn-restore';
  document.querySelectorAll(sel).forEach((b) => {
    b.disabled = true;
    b.title = "需要管理员（admin）或开发者（owner）权限；工程师可查看但不能修改";
  });
  // 工程师/操作员看得到配置，但不该看到"导出明文密码"这种动作
  document.querySelectorAll('[onclick*="exportYaml"]').forEach((b) => {
    b.disabled = true;
    b.title = "导出含凭据，仅管理员可用";
  });
  const hint = $("readonly-hint");
  if (hint) hint.style.display = "inline";
}

async function loadKeyInfo() {
  if (!can("config", C.role)) return;
  try {
    const k = await api("/api/security/key");
    const el = $("key-info");
    if (el && k.available) {
      // 指纹只用来核对"换机器后是不是同一把钥匙"，不是密钥本身
      el.textContent = ` 密钥来源 ${k.source}，指纹 ${k.fingerprint}`;
    }
  } catch (e) { /* 非 admin 或接口不可用，不打扰 */ }
}

async function init() {
  bindDelegates();
  const me = await loadWho();
  C.role = (me && me.role) || "";
  // 操作员（viewer）看不到配置：手动输 URL 也挡在这里
  // 工程师/操作员看不到机位配置：手动输 URL 也挡在这里
  if (!can("station", C.role)) {
    location.replace("/web/grid.html");
    return;
  }
  applyRole();
  loadKeyInfo();
  await loadSuites();
  await loadStations();
  await reload();
}

init();
