const $ = (s) => document.querySelector(s);
const $$ = (s) => [...document.querySelectorAll(s)];

let currentProfile = null;
let currentPlan = null;
let selectedPlacement = "auto";
let autoFilter = "all";
let overviewCache = { managed: [], gateway: [], mihome: [] };
let varsCache = [];
let hubsLoaded = false;
let homesLoaded = false;
let toastTimer = null;

const DEFAULT_AI_URLS = {
  openai: "https://api.openai.com/v1",
  anthropic: "https://api.anthropic.com/v1",
  gemini: "https://generativelanguage.googleapis.com/v1beta",
};

const PAGE_META = {
  dashboard: ["概览", "全屋设备、自动化运行与双边同步状态"],
  automations: ["自动化", "管理本工具托管、中枢极客版与米家云端全部自动化"],
  chat: ["问 AI", "用大白话排错、答疑、创建自动化 —— AI 能查你的真实设备和运行日志"],
  studio: ["新建自动化", "通过 AI 自然语言或可视化自由编排创建任意规模联动"],
  devices: ["设备与网关", "米家登录、中枢连接、家庭扫描与设备歧义校准"],
  variables: ["中枢变量", "查看中枢网关全局/局部变量值及自动化读写引用"],
  evolution: ["进化中心", "L1 设备健康度 · L2 误关优化提案 · L3 规则与必学规范"],
  settings: ["系统设置", "AI 协议与模型拉取、托管前缀隔离、桥接策略与备份"],
};

function toast(msg, type = "info") {
  const el = $("#toast");
  el.textContent = msg;
  el.className = `toast ${type}`;
  if (toastTimer) clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.add("hidden"), type === "error" ? 5500 : 3500);
}

async function api(url, opts = {}) {
  const res = await fetch(url, { headers: { "Content-Type": "application/json" }, ...opts });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail || data.error || `HTTP ${res.status}`);
  return data;
}

// 主题
const themeSel = $("#theme-select");
themeSel.value = localStorage.getItem("ap_theme") || "auto";
document.documentElement.setAttribute("data-theme", themeSel.value);
themeSel.addEventListener("change", () => {
  localStorage.setItem("ap_theme", themeSel.value);
  document.documentElement.setAttribute("data-theme", themeSel.value);
});

// 导航
window.navTo = (page) => {
  $$("#sb-nav .nav-item").forEach((b) => b.classList.toggle("active", b.dataset.page === page));
  $$(".page").forEach((p) => p.classList.toggle("active", p.id === `page-${page}`));
  const [title, desc] = PAGE_META[page] || [page, ""];
  $("#page-title").textContent = title;
  $("#page-desc").textContent = desc;
  if (page === "automations") loadOverview();
  if (page === "variables") loadVariables();
  if (page === "evolution") loadEvolution();
  if (page === "settings") loadBackups();
  if (page === "chat") { chatLoadHistory().then(() => chatResumeIfAny()); }
  if (page === "dashboard") renderDashboard();
};

$$("#sb-nav .nav-item").forEach((btn) => {
  btn.addEventListener("click", () => navTo(btn.dataset.page));
});

// ---------------------------------------------------------------- 状态与连接
async function loadHomes(silent = false) {
  try {
    const res = await api("/api/xiaomi/homes");
    const items = res.items || [];
    $("#home-select").innerHTML = items.map((h) => `<option value="${h.id}" data-name="${h.name}">${h.name || h.id} (${h.id})</option>`).join("") || `<option value="">未发现家庭</option>`;
    homesLoaded = true;
  } catch (e) { if (!silent) toast(e.message, "error"); }
}

async function loadHubs(silent = false) {
  try {
    const res = await api("/api/xiaomi/hubs");
    const items = res.items || [];
    $("#hub-select").innerHTML = items.map((h) => `<option value="${h.did}" data-ip="${h.localip || ""}">${h.name} (${h.did})${h.localip ? " · " + h.localip : ""}</option>`).join("") || `<option value="">未发现中枢网关</option>`;
    if (items.length && !$("#gw-host").value.trim() && items[0].localip) {
      $("#gw-host").placeholder = `已自动识别：${items[0].localip}`;
    }
    hubsLoaded = true;
  } catch (e) { if (!silent) toast(e.message, "error"); }
}

async function refreshStatus() {
  try {
    const st = await api("/api/xiaomi/status");
    $("#sb-cloud-dot").className = `dot ${st.logged_in ? "ok" : ""}`;
    $("#sb-cloud-txt").textContent = st.logged_in ? `米家：${st.user_id}` : "米家：未登录";
    $("#sb-gw-dot").className = `dot ${st.gateway.connected ? "ok" : ""}`;
    $("#sb-gw-txt").textContent = st.gateway.connected ? `中枢：${st.gateway.host}` : "中枢：未连接";

    const cBanner = $("#cloud-login-state");
    if (st.logged_in) {
      cBanner.textContent = `✅ 已登录米家账号（ID: ${st.user_id}）`;
      cBanner.className = "state-banner ok";
      $("#btn-qr").textContent = "重新扫码";
      $("#btn-qr").className = "btn";
      $("#btn-logout").classList.remove("hidden");
      if (!homesLoaded) loadHomes(true);
      if (!hubsLoaded) loadHubs(true);
    } else {
      cBanner.textContent = "尚未登录米家账号";
      cBanner.className = "state-banner muted";
      $("#btn-qr").textContent = "获取登录二维码";
      $("#btn-qr").className = "btn primary";
      $("#btn-logout").classList.add("hidden");
    }

    const gBanner = $("#gw-conn-state");
    if (st.gateway.connected) {
      gBanner.textContent = `✅ 已连接中枢网关 ${st.gateway.host}:${st.gateway.port}（DID: ${st.gateway.hub_did || "-"}）`;
      gBanner.className = "state-banner ok";
      $("#btn-connect-gw").textContent = "重新连接";
      $("#btn-connect-gw").className = "btn";
    } else {
      gBanner.textContent = st.gateway.detail || "中枢网关尚未连接";
      gBanner.className = "state-banner muted";
      $("#btn-connect-gw").textContent = "连接中枢网关";
      $("#btn-connect-gw").className = "btn primary";
    }

    $("#dash-setup-banner").classList.toggle("hidden", !!(st.logged_in && st.gateway.connected));
  } catch (e) { console.warn(e); }
}

// ---------------------------------------------------------------- 设备与校准
async function loadProfile() {
  const p = await api("/api/home/profile");
  currentProfile = p.scanned ? p : null;
  renderDevicesTable();
  refreshBuilderDeviceSelects();
  renderDashboard();
}

function renderDevicesTable() {
  const wrap = $("#devices-table-wrap");
  if (!currentProfile) {
    wrap.innerHTML = `<p class="hint">尚未扫描设备，请先连接中枢网关或点击上方「扫描全屋设备」。</p>`;
    return;
  }
  const qs = currentProfile.calibration_questions || [];
  const calBanner = $("#cal-banner");
  if (qs.length) {
    calBanner.classList.remove("hidden");
    calBanner.innerHTML = `<div class="alert-banner" style="margin-bottom:0"><span>发现 <strong>${qs.length}</strong> 台设备可做用途校准（不校准也能创建自动化）</span><button class="btn" onclick="$('#cal-detail-list').classList.toggle('hidden')">展开/收起</button></div>
      <div id="cal-detail-list" class="list-stack hidden" style="margin-top:8px">${qs.map((q) => `
        <div class="item-row">
          <div><strong>${q.room_name} · ${q.device_name}</strong><div class="hint">${q.question}</div></div>
          <div class="actions">${q.options.map((o) => `<button class="btn" onclick="submitCal('${q.did}','${q.field}','${o.value}')">${o.label}</button>`).join("")}</div>
        </div>`).join("")}</div>`;
  } else {
    calBanner.classList.add("hidden");
  }

  const rooms = Object.keys(currentProfile.rooms || {});
  const rSel = $("#dev-room-filter");
  const curRoom = rSel.value || "all";
  rSel.innerHTML = `<option value="all">全部房间 (${rooms.length})</option>` + rooms.map((r) => `<option value="${r}">${r}</option>`).join("");
  rSel.value = curRoom;

  const kw = ($("#dev-search").value || "").trim().toLowerCase();
  const devs = (currentProfile.devices || []).filter((d) => {
    if (curRoom !== "all" && d.room_name !== curRoom) return false;
    if (kw && !`${d.name} ${d.model} ${d.did}`.toLowerCase().includes(kw)) return false;
    return true;
  });

  wrap.innerHTML = `
    <table class="data-table">
      <thead><tr><th>设备名称</th><th>房间</th><th>角色</th><th>接入侧</th><th>状态</th></tr></thead>
      <tbody>
        ${devs.map((d) => `
          <tr>
            <td><strong>${d.name}</strong><div class="muted" style="font-size:11px">${d.model || d.did}</div></td>
            <td>${d.room_name}</td>
            <td><span class="pill">${d.role}</span></td>
            <td>${d.in_gateway && d.in_cloud ? "中枢 + 云端" : (d.in_gateway ? "中枢本地" : "仅云端")}</td>
            <td><span class="pill ${d.online ? "ok" : "muted"}">${d.online ? "在线" : "离线"}</span></td>
          </tr>`).join("")}
      </tbody>
    </table>`;
}

$("#dev-room-filter").addEventListener("change", renderDevicesTable);
$("#dev-search").addEventListener("input", renderDevicesTable);

window.submitCal = async (did, field, val) => {
  try {
    await api("/api/home/calibrate", { method: "POST", body: JSON.stringify({ did, [field]: val }) });
    toast("校准已保存", "ok");
    await loadProfile();
  } catch (e) { toast(e.message, "error"); }
};

$("#btn-qr").addEventListener("click", async () => {
  try {
    const res = await api("/api/xiaomi/qr", { method: "POST" });
    $("#qr-img").src = res.qr;
    $("#qr-box").classList.remove("hidden");
    toast("请用米家 App 扫码", "info");
    const waitRes = await api("/api/xiaomi/qr/wait", { method: "POST", body: JSON.stringify({ lp: res.lp, timeout: 120 }) });
    $("#qr-box").classList.add("hidden");
    toast(`登录成功：${waitRes.userId}`, "ok");
    await refreshStatus();
  } catch (e) { toast(e.message, "error"); }
});

$("#btn-logout").addEventListener("click", async () => {
  await api("/api/xiaomi/logout", { method: "POST" });
  hubsLoaded = false; homesLoaded = false;
  toast("已退出登录", "info");
  await refreshStatus();
});

$("#btn-load-hubs").addEventListener("click", () => { loadHomes(true); loadHubs(false); });

async function doScanHome() {
  const hSel = $("#home-select");
  const hOpt = hSel.options[hSel.selectedIndex];
  await api("/api/home/scan", { method: "POST", body: JSON.stringify({ home_id: hSel.value || "", home_name: hOpt ? (hOpt.dataset.name || "") : "" }) });
  await loadProfile();
}

$("#home-select").addEventListener("change", async () => {
  try { await doScanHome(); toast("已切换家庭并扫描", "ok"); } catch (e) { toast(e.message, "error"); }
});

$("#btn-connect-gw").addEventListener("click", async () => {
  const btn = $("#btn-connect-gw");
  btn.disabled = true; btn.textContent = "正在连接…";
  try {
    const sel = $("#hub-select");
    const opt = sel.options[sel.selectedIndex];
    const host = $("#gw-host").value.trim() || (opt ? opt.dataset.ip || "" : "");
    await api("/api/gateway/connect", { method: "POST", body: JSON.stringify({ hub_did: sel.value, host }) });
    await refreshStatus();
    await doScanHome();
    await loadOverview();
    toast("中枢连接与设备扫描完成", "ok");
  } catch (e) {
    toast(e.message, "error");
    await refreshStatus();
  } finally { btn.disabled = false; }
});

$("#btn-scan-home").addEventListener("click", async () => {
  try { await doScanHome(); toast("全屋设备扫描完成", "ok"); } catch (e) { toast(e.message, "error"); }
});

// ---------------------------------------------------------------- 新建自动化 Studio（AI 主导 + 无限扩展编排）
$$("#studio-mode-group .seg").forEach((btn) => {
  btn.addEventListener("click", () => {
    $$("#studio-mode-group .seg").forEach((b) => b.classList.remove("active"));
    btn.classList.add("active");
    const isAi = btn.dataset.mode === "ai";
    $("#studio-ai-pane").classList.toggle("hidden", !isAi);
    $("#studio-builder-pane").classList.toggle("hidden", isAi);
  });
});

$$("#placement-group .seg").forEach((btn) => {
  btn.addEventListener("click", () => {
    $$("#placement-group .seg").forEach((b) => b.classList.remove("active"));
    btn.classList.add("active");
    selectedPlacement = btn.dataset.val;
  });
});

window.fillPrompt = (txt) => { $("#ai-prompt").value = txt; };

function deviceOptionsHtml(filterFn) {
  if (!currentProfile) return `<option value="">-- 请先扫描设备 --</option>`;
  const devs = (currentProfile.devices || []).filter(filterFn || (() => true));
  const list = devs.length ? devs : (currentProfile.devices || []);
  return list.map((d) => `<option value="${d.did}">${d.room_name} · ${d.name} (${d.role})</option>`).join("");
}

function globalVarOptionsHtml() {
  const gvars = varsCache.filter((v) => v.is_global);
  if (!gvars.length) return `<option value="">-- 暂无全局变量 --</option>`;
  return gvars.map((v) => `<option value="${v.id}" data-name="${v.name}">${v.name} (${v.id})</option>`).join("");
}

function parseVal(raw) {
  const s = String(raw ?? "").trim();
  if (s === "true") return true;
  if (s === "false") return false;
  if (s !== "" && !Number.isNaN(Number(s))) return Number(s);
  return s;
}

window.addTriggerRow = () => {
  const row = document.createElement("div");
  row.className = "builder-row";
  row.innerHTML = `
    <div class="builder-fields">
      <select class="b-kind" onchange="renderRowFields(this)">
        <option value="device_prop">设备属性变化</option>
        <option value="schedule">定时</option>
        <option value="var_change">中枢变量变化</option>
        <option value="geofence">手机围栏(云端)</option>
      </select>
      <div class="builder-fields b-sub" style="flex:4"></div>
    </div>
    <button class="btn danger" onclick="this.closest('.builder-row').remove()">✕</button>`;
  $("#b-triggers").appendChild(row);
  renderRowFields(row.querySelector(".b-kind"), "trigger");
};

window.addConditionRow = () => {
  const row = document.createElement("div");
  row.className = "builder-row";
  row.innerHTML = `
    <div class="builder-fields">
      <select class="b-kind" onchange="renderRowFields(this)">
        <option value="device_prop">设备当前属性</option>
        <option value="var">中枢变量判断</option>
        <option value="time_range">时间段限制</option>
      </select>
      <div class="builder-fields b-sub" style="flex:4"></div>
    </div>
    <button class="btn danger" onclick="this.closest('.builder-row').remove()">✕</button>`;
  $("#b-conditions").appendChild(row);
  renderRowFields(row.querySelector(".b-kind"), "condition");
};

window.addActionRow = () => {
  const row = document.createElement("div");
  row.className = "builder-row";
  row.innerHTML = `
    <div class="builder-fields">
      <select class="b-kind" onchange="renderRowFields(this)">
        <option value="device_prop">控制设备</option>
        <option value="var_set">设置中枢变量</option>
        <option value="speaker_tts">小爱音箱播报(云端)</option>
        <option value="cloud_push">米家 App 推送(云端)</option>
      </select>
      <div class="builder-fields b-sub" style="flex:4"></div>
    </div>
    <button class="btn danger" onclick="this.closest('.builder-row').remove()">✕</button>`;
  $("#b-actions").appendChild(row);
  renderRowFields(row.querySelector(".b-kind"), "action");
};

window.renderRowFields = (selEl, groupHint) => {
  const row = selEl.closest(".builder-row");
  const sub = row.querySelector(".b-sub");
  const kind = selEl.value;
  const isTrig = row.parentElement.id === "b-triggers" || groupHint === "trigger";
  const isCond = row.parentElement.id === "b-conditions" || groupHint === "condition";

  if (kind === "device_prop" && isTrig) {
    sub.innerHTML = `
      <select class="f-did dev-sel">${deviceOptionsHtml()}</select>
      <select class="f-op" style="max-width:70px"><option value="=">=</option><option value=">">&gt;</option><option value="<">&lt;</option><option value=">=">&gt;=</option><option value="<=">&lt;=</option></select>
      <input class="f-val" type="text" value="true" placeholder="值 (true/false/数字)" />
      <input class="f-last" type="number" value="0" placeholder="持续秒数" title="持续保持秒数（0表示立即）" />`;
  } else if (kind === "schedule") {
    sub.innerHTML = `<input class="f-time" type="text" value="08:00" placeholder="HH:MM" />`;
  } else if (kind === "var_change") {
    sub.innerHTML = `<select class="f-vid var-sel">${globalVarOptionsHtml()}</select>`;
  } else if (kind === "geofence") {
    sub.innerHTML = `<select class="f-mode"><option value="away">手机离开家</option><option value="home">手机回到家</option></select>`;
  } else if (kind === "device_prop" && isCond) {
    sub.innerHTML = `
      <select class="f-did dev-sel">${deviceOptionsHtml()}</select>
      <select class="f-op" style="max-width:70px"><option value="=">=</option><option value="<=">&lt;=</option><option value=">=">&gt;=</option></select>
      <input class="f-val" type="text" value="50" placeholder="值" />`;
  } else if (kind === "var") {
    sub.innerHTML = `
      <select class="f-vid var-sel">${globalVarOptionsHtml()}</select>
      <select class="f-op" style="max-width:70px"><option value="=">=</option><option value="!=">!=</option><option value=">">&gt;</option></select>
      <input class="f-val" type="text" value="1" placeholder="值" />`;
  } else if (kind === "time_range") {
    sub.innerHTML = `<input class="f-start" type="text" value="18:00" placeholder="开始 HH:MM" /><input class="f-end" type="text" value="23:30" placeholder="结束 HH:MM" />`;
  } else if (kind === "device_prop") {
    sub.innerHTML = `
      <select class="f-did dev-sel">${deviceOptionsHtml()}</select>
      <input class="f-val" type="text" value="true" placeholder="目标值 (true/false/数字)" />
      <input class="f-delay" type="number" value="0" placeholder="延时秒" />`;
  } else if (kind === "var_set") {
    sub.innerHTML = `
      <select class="f-vid var-sel">${globalVarOptionsHtml()}</select>
      <input class="f-val" type="text" value="1" placeholder="写入值" />`;
  } else if (kind === "speaker_tts") {
    sub.innerHTML = `
      <select class="f-did dev-sel">${deviceOptionsHtml((d) => d.role === "speaker")}</select>
      <input class="f-text" type="text" value="请注意，状态已触发" placeholder="播报文本" />`;
  } else if (kind === "cloud_push") {
    sub.innerHTML = `<input class="f-text" type="text" value="自动化提醒" placeholder="通知文本" />`;
  }
};

function refreshBuilderDeviceSelects() {
  $$("#page-studio .dev-sel").forEach((sel) => {
    const prev = sel.value;
    sel.innerHTML = deviceOptionsHtml();
    if (prev) sel.value = prev;
  });
}

function collectBuilderSpec() {
  const name = $("#b-name").value.trim() || "自定义智能联动";
  const triggers = $$("#b-triggers .builder-row").map((r) => {
    const kind = r.querySelector(".b-kind").value;
    if (kind === "schedule") return { kind, time_hhmm: r.querySelector(".f-time").value.trim() || "08:00" };
    if (kind === "var_change") {
      const s = r.querySelector(".f-vid");
      return { kind, scope: "global", id: s.value, name: s.options[s.selectedIndex]?.dataset.name || s.value };
    }
    if (kind === "geofence") return { kind, mode: r.querySelector(".f-mode").value };
    return {
      kind: "device_prop",
      did: r.querySelector(".f-did").value,
      operator: r.querySelector(".f-op").value,
      value: parseVal(r.querySelector(".f-val").value),
      last_sec: Number(r.querySelector(".f-last").value || 0),
    };
  });

  const conditions = $$("#b-conditions .builder-row").map((r) => {
    const kind = r.querySelector(".b-kind").value;
    if (kind === "time_range") return { kind, start_hhmm: r.querySelector(".f-start").value.trim(), end_hhmm: r.querySelector(".f-end").value.trim() };
    if (kind === "var") {
      const s = r.querySelector(".f-vid");
      return { kind, scope: "global", id: s.value, name: s.options[s.selectedIndex]?.dataset.name || s.value, operator: r.querySelector(".f-op").value, value: parseVal(r.querySelector(".f-val").value) };
    }
    return { kind: "device_prop", did: r.querySelector(".f-did").value, operator: r.querySelector(".f-op").value, value: parseVal(r.querySelector(".f-val").value) };
  });

  const actions = $$("#b-actions .builder-row").map((r) => {
    const kind = r.querySelector(".b-kind").value;
    if (kind === "speaker_tts") return { kind, did: r.querySelector(".f-did").value, text: r.querySelector(".f-text").value.trim() };
    if (kind === "cloud_push") return { kind, text: r.querySelector(".f-text").value.trim() };
    if (kind === "var_set") {
      const s = r.querySelector(".f-vid");
      return { kind, scope: "global", id: s.value, name: s.options[s.selectedIndex]?.dataset.name || s.value, value: parseVal(r.querySelector(".f-val").value) };
    }
    return { kind: "device_prop", did: r.querySelector(".f-did").value, value: parseVal(r.querySelector(".f-val").value), delay_sec: Number(r.querySelector(".f-delay").value || 0) };
  });

  return {
    name,
    preferred_placement: selectedPlacement,
    trigger_logic: $("#b-trig-logic").value,
    condition_logic: $("#b-cond-logic").value,
    triggers,
    conditions,
    actions,
  };
}

$("#btn-builder-compile").addEventListener("click", async () => {
  try {
    const spec = collectBuilderSpec();
    const res = await api("/api/plan/compile", { method: "POST", body: JSON.stringify(spec) });
    showPreview(res.plan, res.validation);
    toast("编排编译完成，请在右侧核对后部署", "ok");
  } catch (e) { toast(e.message, "error"); }
});

$("#btn-ai-plan").addEventListener("click", async () => {
  const prompt = $("#ai-prompt").value.trim();
  if (!prompt) return toast("请输入自动化需求", "error");
  const btn = $("#btn-ai-plan");
  btn.disabled = true; btn.textContent = "AI 规划中…";
  try {
    const res = await api("/api/plan/generate", {
      method: "POST",
      body: JSON.stringify({ prompt, preferred_placement: selectedPlacement, use_variables: $("#use-vars-toggle").checked }),
    });
    const cBox = $("#clarify-box");
    if (res.status === "clarify") {
      // question / options 都是 AI 生成的**不可信文本**，绝不能拼进 innerHTML。
      // 早先用 `o.replace(/'/g,"")` 只挡了单引号，双引号能直接冲出 onclick 属性边界
      // 注入任意脚本。这里改成 DOM 构建 + addEventListener，从根上避免。
      cBox.classList.remove("hidden");
      cBox.innerHTML = "";
      const q = document.createElement("strong");
      q.textContent = res.question || "请确认以下细节：";
      cBox.appendChild(q);
      const acts = document.createElement("div");
      acts.className = "actions";
      for (const o of res.options || []) {
        const b = document.createElement("button");
        b.className = "btn";
        b.textContent = String(o);
        b.addEventListener("click", () => pickClarify(String(o)));
        acts.appendChild(b);
      }
      cBox.appendChild(acts);
      return;
    }
    cBox.classList.add("hidden");
    if (res.status === "ready") {
      showPreview(res.plan, res.validation);
      toast("AI 方案已生成", "ok");
    } else {
      toast(res.error || "生成失败", "error");
    }
  } catch (e) { toast(e.message, "error"); }
  finally { btn.disabled = false; btn.textContent = "生成方案预览 →"; }
});

window.pickClarify = (opt) => {
  $("#ai-prompt").value = `${$("#ai-prompt").value.trim()}（补充：${opt}）`;
  $("#btn-ai-plan").click();
};

function showPreview(plan, val) {
  currentPlan = plan;
  const s = plan.human_summary || {};
  $("#preview-empty").classList.add("hidden");
  $("#preview-ready").classList.remove("hidden");
  const badge = $("#preview-badge");
  badge.textContent = val.ok ? "校验通过" : "校验未通过";
  badge.className = `pill ${val.ok ? "ok" : "warn"}`;

  const varsHtml = (s.variables || []).length ? `<div class="detail-sec"><h4>引用中枢变量</h4><div>${s.variables.join("、")}</div></div>` : "";
  const reasonHtml = (plan.blueprint || {}).reason ? `<div class="hint">决策说明：${plan.blueprint.reason}</div>` : "";

  $("#preview-body").innerHTML = `
    <div style="margin-bottom:10px">
      <strong style="font-size:15px">${plan.name}</strong>
      <span class="pill ok" style="margin-left:6px">${s.placement_label || plan.placement}</span>
    </div>
    <div class="detail-sec"><h4>触发条件</h4><div>${s.trigger || "-"}</div></div>
    <div class="detail-sec"><h4>附加条件</h4><div>${s.condition || "-"}</div></div>
    <div class="detail-sec"><h4>执行动作</h4><div>${s.action || "-"}</div></div>
    ${varsHtml}
    ${reasonHtml}
    ${val.ok ? "" : `<div class="state-banner" style="border-color:var(--danger);color:var(--danger)">❌ ${(val.errors || []).join("；")}</div>`}
    ${(val.warnings || []).length ? `<div class="state-banner" style="border-color:var(--warn);color:var(--warn)">⚠️ ${(val.warnings || []).join("；")}</div>` : ""}
    <details style="margin-top:8px">
      <summary class="hint" style="cursor:pointer">查看底层生成结构（中枢节点 / 米家场景 / 桥梁）</summary>
      <pre class="json-box">${JSON.stringify({ gateway_graph: plan.gateway_graph, mihome_scene: plan.mihome_scene, bridge_binding: plan.bridge_binding }, null, 2)}</pre>
    </details>`;
}

$("#btn-deploy").addEventListener("click", async () => {
  if (!currentPlan) return;
  try {
    await api("/api/plan/deploy", { method: "POST", body: JSON.stringify({ plan: currentPlan, enable: $("#deploy-enable").checked }) });
    toast("部署成功！", "ok");
    $("#preview-ready").classList.add("hidden");
    $("#preview-empty").classList.remove("hidden");
    $("#preview-badge").textContent = "待生成";
    $("#preview-badge").className = "pill muted";
    await loadOverview();
    navTo("automations");
  } catch (e) { toast(e.message, "error"); }
});

// ---------------------------------------------------------------- 自动化全景
$$("#auto-filter-group .seg").forEach((btn) => {
  btn.addEventListener("click", () => {
    $$("#auto-filter-group .seg").forEach((b) => b.classList.remove("active"));
    btn.classList.add("active");
    autoFilter = btn.dataset.filter;
    renderOverviewTable();
  });
});
$("#auto-search").addEventListener("input", renderOverviewTable);
$("#btn-refresh-autos").addEventListener("click", loadOverview);

async function loadOverview() {
  try {
    overviewCache = await api("/api/overview/automations");
    renderOverviewTable();
    renderDashboard();
  } catch (e) { toast(e.message, "error"); }
}

function renderOverviewTable() {
  const kw = ($("#auto-search").value || "").trim().toLowerCase();
  const rows = [];

  if (autoFilter === "all" || autoFilter === "managed") {
    for (const it of overviewCache.managed || []) {
      if (kw && !it.name.toLowerCase().includes(kw)) continue;
      rows.push(`<tr>
        <td><strong>${it.name}</strong><div class="muted" style="font-size:11px">${(it.human_summary || {}).action || ""}</div></td>
        <td><span class="pill ok">本工具托管</span> <span class="pill">${it.placement}</span></td>
        <td><span class="pill ${it.enabled ? "ok" : "muted"}">${it.enabled ? "已启用" : "已停用"}</span></td>
        <td>
          <div class="actions" style="margin-top:0">
            ${it.gateway_gid ? `<button class="btn" onclick="openDetail('gateway','${it.gateway_gid}')">中枢详情</button>` : ""}
            ${it.mihome_scene_id ? `<button class="btn" onclick="openDetail('mihome','${it.mihome_scene_id}')">米家详情</button>` : ""}
            <button class="btn" onclick="toggleAuto('${it.id}', ${!it.enabled})">${it.enabled ? "停用" : "启用"}</button>
            <button class="btn" onclick="rollbackAuto('${it.id}')">回滚</button>
            <button class="btn danger" onclick="deleteAuto('${it.id}')">删除</button>
          </div>
        </td>
      </tr>`);
    }
  }
  if (autoFilter === "all" || autoFilter === "gateway") {
    for (const g of overviewCache.gateway || []) {
      if (kw && !g.name.toLowerCase().includes(kw)) continue;
      rows.push(`<tr>
        <td><strong>${g.name}</strong></td>
        <td><span class="pill">中枢极客版</span> ${g.is_managed ? '<span class="pill ok">托管</span>' : ""}</td>
        <td><span class="pill ${g.enable ? "ok" : "muted"}">${g.enable ? "已启用" : "已停用"}</span></td>
        <td><button class="btn" onclick="openDetail('gateway','${g.id}')">查看详情</button></td>
      </tr>`);
    }
  }
  if (autoFilter === "all" || autoFilter === "mihome") {
    for (const m of overviewCache.mihome || []) {
      if (kw && !m.name.toLowerCase().includes(kw)) continue;
      rows.push(`<tr>
        <td><strong>${m.name}</strong></td>
        <td><span class="pill">米家云端</span> ${m.is_managed ? '<span class="pill ok">托管</span>' : ""}</td>
        <td><span class="pill ${m.enable ? "ok" : "muted"}">${m.enable ? "已启用" : "已停用"}</span></td>
        <td><button class="btn" onclick="openDetail('mihome','${m.id}')">查看详情</button></td>
      </tr>`);
    }
  }

  $("#autos-table-wrap").innerHTML = rows.length
    ? `<table class="data-table"><thead><tr><th>名称</th><th>来源</th><th>状态</th><th>操作</th></tr></thead><tbody>${rows.join("")}</tbody></table>`
    : `<p class="hint">当前筛选条件下暂无自动化。</p>`;
}

window.openDetail = async (source, id) => {
  try {
    const d = await api(`/api/overview/automations/${source}/${id}`);
    $("#detail-title").textContent = `${d.name} (${source === "gateway" ? "中枢极客版" : "米家云端"})`;
    const sec = (arr, label) => arr && arr.length ? `<div class="detail-sec"><h4>${label}</h4>${arr.map((x) => `<div>• ${x.summary || x.name}${x.detail ? "：" + x.detail : ""}</div>`).join("")}</div>` : "";
    const vars = (d.used_vars || []).length ? `<div class="detail-sec"><h4>引用的中枢变量</h4><div>${d.used_vars.join("、")}</div></div>` : "";
    $("#detail-body").innerHTML = `
      <div class="actions" style="margin-top:0">
        <span class="pill ${d.enable ? "ok" : "muted"}">${d.enable ? "已启用" : "已停用"}</span>
        ${d.node_count ? `<span class="pill">节点数：${d.node_count}</span>` : ""}
      </div>
      ${sec(d.triggers, "触发条件")}${sec(d.conditions, "附加条件 / 状态保持")}${sec(d.actions, "执行动作")}${sec(d.others, "其他逻辑节点")}${vars}
      <details style="margin-top:10px"><summary class="hint" style="cursor:pointer">查看原始 JSON 定义</summary><pre class="json-box">${JSON.stringify(d.raw, null, 2)}</pre></details>`;
    $("#detail-modal").classList.remove("hidden");
  } catch (e) { toast(e.message, "error"); }
};
window.closeDetail = () => $("#detail-modal").classList.add("hidden");

window.toggleAuto = async (id, en) => { try { await api(`/api/automations/${id}/toggle`, { method: "POST", body: JSON.stringify({ enable: en }) }); toast("状态已更新", "ok"); await loadOverview(); } catch (e) { toast(e.message, "error"); } };
window.rollbackAuto = async (id) => { try { await api(`/api/automations/${id}/rollback`, { method: "POST" }); toast("已回滚", "ok"); await loadOverview(); } catch (e) { toast(e.message, "error"); } };
window.deleteAuto = async (id) => { try { await api(`/api/automations/${id}`, { method: "DELETE" }); toast("已删除", "ok"); await loadOverview(); } catch (e) { toast(e.message, "error"); } };

// ---------------------------------------------------------------- 中枢变量
async function loadVariables() {
  try {
    const res = await api("/api/variables");
    varsCache = res.items || [];
    renderVariablesTable();
    renderDashboard();
  } catch (e) { toast(e.message, "error"); }
}

function renderVariablesTable() {
  const f = $("#var-scope-filter").value;
  const kw = ($("#var-search").value || "").trim().toLowerCase();
  const items = varsCache.filter((v) => {
    if (f === "global" && !v.is_global) return false;
    if (f === "local" && v.is_global) return false;
    if (kw && !`${v.name} ${v.id}`.toLowerCase().includes(kw)) return false;
    return true;
  });
  $("#vars-table-wrap").innerHTML = items.length
    ? `<table class="data-table"><thead><tr><th>变量名称</th><th>作用域</th><th>类型</th><th>当前值</th><th>写者</th><th>读者</th></tr></thead><tbody>
        ${items.map((v) => `<tr>
          <td><strong>${v.name}</strong><div class="muted" style="font-size:11px">${v.id}</div></td>
          <td><span class="pill ${v.is_global ? "warn" : "muted"}">${v.is_global ? "全局" : v.scope}</span></td>
          <td>${v.type || "-"}</td>
          <td><code>${JSON.stringify(v.value)}</code></td>
          <td>${(v.writers || []).join("、") || "-"}</td>
          <td>${(v.readers || []).join("、") || "-"}</td>
        </tr>`).join("")}
      </tbody></table>`
    : `<p class="hint">暂无变量数据（请先在「设备与网关」连接中枢网关）。</p>`;
}
$("#var-scope-filter").addEventListener("change", renderVariablesTable);
$("#var-search").addEventListener("input", renderVariablesTable);
$("#btn-refresh-vars").addEventListener("click", loadVariables);

// ---------------------------------------------------------------- 概览 Dashboard
function renderDashboard() {
  $("#kpi-devices").textContent = currentProfile ? currentProfile.device_count : 0;
  $("#kpi-rooms").textContent = currentProfile ? `${currentProfile.room_count} 个房间` : "未扫描";
  $("#kpi-gw-autos").textContent = (overviewCache.gateway || []).length;
  $("#kpi-mh-autos").textContent = (overviewCache.mihome || []).length;
  $("#kpi-managed").textContent = (overviewCache.managed || []).length;
  $("#kpi-vars").textContent = `${varsCache.length} 个中枢变量`;

  const rec = (overviewCache.managed || []).slice(0, 5);
  $("#dash-recent-autos").innerHTML = rec.length
    ? rec.map((it) => `<div class="item-row"><div><strong>${it.name}</strong><div class="muted" style="font-size:12px">${(it.human_summary || {}).action || ""}</div></div><span class="pill ${it.enabled ? "ok" : "muted"}">${it.enabled ? "启用" : "停用"}</span></div>`).join("")
    : `<p class="hint">暂无托管自动化，点击右上角「+ 新建自动化」开始。</p>`;
}

// ---------------------------------------------------------------- 进化中心 & 必学规范
async function loadEvolution() {
  const ins = await api("/api/evolution/insights");
  const openProps = (ins.proposals || []).filter((p) => p.status === "open");
  $("#proposals-list").innerHTML = openProps.length ? openProps.map((p) => `
    <div class="item-row">
      <div><strong>${p.title}</strong><div class="hint">${p.description}</div></div>
      <div class="actions"><button class="btn primary" onclick="applyProp(${p.id})">一键采纳</button><button class="btn" onclick="dismissProp(${p.id})">忽略</button></div>
    </div>`).join("") : `<p class="hint">暂无待处理优化提案。</p>`;
  $("#dash-proposals").innerHTML = openProps.length ? openProps.slice(0, 3).map((p) => `<div class="item-row"><div><strong>${p.title}</strong></div><button class="btn" onclick="navTo('evolution')">处理</button></div>`).join("") : `<p class="hint">系统运行稳定，暂无优化提案。</p>`;
  $("#facts-list").innerHTML = (ins.device_facts || []).length ? ins.device_facts.map((f) => `<div class="item-row"><div><strong>${f.name}</strong><div class="hint">超时 ${f.timeout_count} 次 · ${f.needs_retry_verify ? "已开启下发复核" : "稳定"}</div></div></div>`).join("") : `<p class="hint">暂无设备异常事实记录。</p>`;
  $("#rules-list").innerHTML = (ins.rules || []).length ? ins.rules.map((r) => `<div class="item-row"><div><strong>[${r.scope_type}] ${r.title}</strong><div class="hint">${r.content}</div></div><button class="btn danger" onclick="delRule(${r.id})">删除</button></div>`).join("") : `<p class="hint">暂无规则。</p>`;

  try {
    const m = await api("/api/knowledge/mandatory");
    $("#mandatory-rules-box").textContent = m.content || "";
  } catch (_) {}
}
window.applyProp = async (id) => { try { await api(`/api/evolution/proposals/${id}/apply`, { method: "POST" }); toast("提案已采纳", "ok"); await loadEvolution(); await loadOverview(); } catch (e) { toast(e.message, "error"); } };
window.dismissProp = async (id) => { await api(`/api/evolution/proposals/${id}/dismiss`, { method: "POST" }); await loadEvolution(); };
window.delRule = async (id) => { await api(`/api/evolution/rules/${id}`, { method: "DELETE" }); await loadEvolution(); };
$("#btn-evo-scan").addEventListener("click", async () => { try { await api("/api/evolution/scan", { method: "POST", body: JSON.stringify({}) }); toast("扫描完成", "ok"); await loadEvolution(); } catch (e) { toast(e.message, "error"); } });
$("#btn-add-rule").addEventListener("click", async () => {
  const title = $("#rule-title").value.trim(), content = $("#rule-content").value.trim();
  if (!title || !content) return toast("请填写规则标题和内容", "error");
  await api("/api/evolution/rules", { method: "POST", body: JSON.stringify({ title, content }) });
  $("#rule-title").value = ""; $("#rule-content").value = "";
  await loadEvolution();
});

// ---------------------------------------------------------------- 系统设置（多协议 + 拉取模型 + 表单直测）
function aiFormOverride() {
  return {
    protocol: $("#cfg-ai-protocol").value,
    base_url: $("#cfg-ai-url").value.trim(),
    api_key: $("#cfg-ai-key").value.trim(),
    model: $("#cfg-ai-model").value.trim(),
  };
}

$("#cfg-ai-protocol").addEventListener("change", () => {
  const proto = $("#cfg-ai-protocol").value;
  const curUrl = $("#cfg-ai-url").value.trim();
  if (!curUrl || Object.values(DEFAULT_AI_URLS).includes(curUrl)) {
    $("#cfg-ai-url").value = DEFAULT_AI_URLS[proto] || "";
  }
});

$("#cfg-model-select").addEventListener("change", () => {
  const v = $("#cfg-model-select").value;
  if (v) $("#cfg-ai-model").value = v;
});

$("#btn-fetch-models").addEventListener("click", async () => {
  const btn = $("#btn-fetch-models");
  btn.disabled = true; btn.textContent = "拉取中…";
  try {
    const res = await api("/api/ai/models", { method: "POST", body: JSON.stringify(aiFormOverride()) });
    const models = res.models || [];
    const sel = $("#cfg-model-select");
    sel.innerHTML = models.map((m) => `<option value="${m}">${m}</option>`).join("") || `<option value="">未返回模型</option>`;
    if (models.length) {
      const cur = $("#cfg-ai-model").value.trim();
      if (cur && models.includes(cur)) sel.value = cur;
      else $("#cfg-ai-model").value = models[0];
      toast(`成功拉取 ${models.length} 个模型`, "ok");
    } else {
      toast("接口返回模型列表为空", "info");
    }
  } catch (e) { toast(e.message, "error"); }
  finally { btn.disabled = false; btn.textContent = "拉取模型列表"; }
});

async function loadConfig() {
  const c = await api("/api/config");
  const aiCfg = c.ai || {};
  $("#cfg-ai-protocol").value = aiCfg.protocol || "openai";
  $("#cfg-ai-url").value = aiCfg.base_url || DEFAULT_AI_URLS[aiCfg.protocol || "openai"];
  $("#cfg-ai-model").value = aiCfg.model || "";
  $("#cfg-prefix").value = c.managed_prefix || "[AP]";
  $("#cfg-prefer-virtual").checked = !!(c.bridge || {}).prefer_virtual_event;
  $("#cfg-allow-switch").checked = !!(c.bridge || {}).allow_bridge_switch;
  $("#ai-key-warn").classList.toggle("hidden", !!aiCfg.has_api_key);
}

$("#btn-save-cfg").addEventListener("click", async () => {
  const patch = {
    managed_prefix: $("#cfg-prefix").value.trim() || "[AP]",
    ai: {
      protocol: $("#cfg-ai-protocol").value,
      base_url: $("#cfg-ai-url").value.trim(),
      model: $("#cfg-ai-model").value.trim(),
    },
    bridge: {
      prefer_virtual_event: $("#cfg-prefer-virtual").checked,
      allow_bridge_switch: $("#cfg-allow-switch").checked,
    },
  };
  const key = $("#cfg-ai-key").value.trim();
  if (key) patch.ai.api_key = key;
  await api("/api/config", { method: "POST", body: JSON.stringify(patch) });
  $("#cfg-ai-key").value = "";
  await loadConfig();
  toast("设置已保存", "ok");
});

$("#btn-test-ai").addEventListener("click", async () => {
  try {
    const r = await api("/api/ai/test", { method: "POST", body: JSON.stringify(aiFormOverride()) });
    $("#cfg-msg").textContent = `✅ 连接成功 [${r.protocol}] ${r.model} (${r.reply})`;
    toast("AI 连通性测试通过", "ok");
  } catch (e) {
    $("#cfg-msg").textContent = `❌ 连接失败：${e.message}`;
    toast(e.message, "error");
  }
});

async function loadBackups() {
  const res = await api("/api/backups?limit=30");
  const items = res.items || [];
  $("#backups-table-wrap").innerHTML = items.length
    ? `<table class="data-table"><thead><tr><th>ID</th><th>类型</th><th>目标ID</th><th>原因</th><th>时间</th></tr></thead><tbody>${items.map((b) => `<tr><td>#${b.id}</td><td>${b.target_type}</td><td>${b.target_id}</td><td>${b.reason}</td><td>${new Date(b.created_at * 1000).toLocaleString()}</td></tr>`).join("")}</tbody></table>`
    : `<p class="hint">暂无备份快照。</p>`;
}
$("#btn-refresh-backups").addEventListener("click", loadBackups);

(async function init() {
  addTriggerRow();
  addActionRow();
  await refreshStatus();
  await loadProfile();
  await loadOverview();
  await loadEvolution();
  await loadConfig();
})();

// ================================================================ 问 AI（聊天）
// 关键：SSE 只是「看的人」。生成在服务端独立任务里跑，
// 这里断了就连回去接着看，不会让用户看到一个空泡泡。
const CHAT_RESUME_KEY = "ap_chat_job";
let chatStreaming = false;
let chatJobId = null;

function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, (c) => (
    { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]
  ));
}

/* 极简 markdown：只处理 **粗体**、`代码`、换行、列表。够用且不会引入 XSS。 */
function renderChatText(el, text) {
  let h = esc(text || "");
  h = h.replace(/`([^`\n]+)`/g, '<code>$1</code>');
  h = h.replace(/\*\*([^*\n]+)\*\*/g, '<strong>$1</strong>');
  h = h.replace(/^(\s*)[-*]\s+/gm, '$1• ');
  el.innerHTML = h.replace(/\n/g, "<br>");
}

function chatScroll() {
  const log = $("#chat-log");
  if (log) log.scrollTop = log.scrollHeight;
}

function chatSetState(txt, cls) {
  const el = $("#chat-state");
  if (!el) return;
  el.textContent = txt;
  el.className = `pill ${cls || ""}`;
}

function chatRow(role) {
  const log = $("#chat-log");
  const empty = log.querySelector(".chat-empty");
  if (empty) empty.remove();
  const row = document.createElement("div");
  row.className = `chat-row ${role}`;
  const avatar = document.createElement("div");
  avatar.className = "chat-avatar";
  avatar.textContent = role === "user" ? "我" : "AI";
  const bubble = document.createElement("div");
  bubble.className = "chat-bubble";
  row.appendChild(avatar);
  row.appendChild(bubble);
  log.appendChild(row);
  chatScroll();
  return { row, bubble };
}

function chatAddPending(pending, bubble) {
  const box = document.createElement("div");
  box.className = "chat-pending";
  const isDeploy = pending.kind === "deploy_plan";
  const dl = [];
  if (isDeploy) {
    if (pending.placement_label) dl.push(["位置", pending.placement_label]);
    if (pending.trigger) dl.push(["触发", pending.trigger]);
    if (pending.condition) dl.push(["条件", pending.condition]);
    if (pending.action) dl.push(["动作", pending.action]);
  } else {
    dl.push(["规则", pending.title || ""]);
    dl.push(["原因", pending.reason || ""]);
  }
  box.innerHTML = `<h4>${isDeploy ? "🛠 待你确认：创建自动化" : "🛠 待你确认：启停改动"}</h4>
    <dl>${dl.map(([k, v]) => `<dt>${esc(k)}</dt><dd>${esc(v)}</dd>`).join("")}</dl>
    <div class="actions">
      <button class="btn primary" data-act="confirm">确认执行</button>
      <button class="btn ghost" data-act="cancel">先算了</button>
    </div>`;

  const btnOk = box.querySelector('[data-act="confirm"]');
  const btnNo = box.querySelector('[data-act="cancel"]');
  btnNo.addEventListener("click", () => {
    box.classList.add("done");
    box.querySelector(".actions").innerHTML = '<span class="hint">已取消，没有做任何改动。</span>';
  });
  btnOk.addEventListener("click", async () => {
    btnOk.disabled = true;
    btnOk.textContent = "执行中…";
    try {
      const r = await api("/api/chat/pending/confirm", {
        method: "POST",
        body: JSON.stringify({ action: pending }),
      });
      box.classList.add("done");
      box.querySelector(".actions").innerHTML =
        `<span class="hint">✅ ${esc(r.message || "已完成")}</span>`;
      toast(r.message || "已完成", "ok");
      loadOverview();
    } catch (e) {
      btnOk.disabled = false;
      btnOk.textContent = "确认执行";
      toast(e.message, "error");
    }
  });
  bubble.appendChild(box);
  chatScroll();
}

function chatAddTool(data, container) {
  const chip = document.createElement("div");
  chip.className = `chat-tool-chip ${data.ok ? "" : "fail"}`;
  const args = data.params && Object.keys(data.params).length ? JSON.stringify(data.params) : "";
  chip.textContent = `${data.ok ? "✓" : "✗"} ${data.method}${args ? ` (${args})` : ""}`.slice(0, 160);
  const det = document.createElement("div");
  det.className = "chat-tool-detail hidden";
  det.textContent = data.ok
    ? JSON.stringify(data.result, null, 1).slice(0, 1500)
    : String(data.error || "");
  chip.addEventListener("click", () => det.classList.toggle("hidden"));
  container.appendChild(chip);
  container.appendChild(det);
  chatScroll();
}

/* 统一处理一个 SSE 事件。返回 true 表示到了终态（done/error）。 */
function chatHandleSSE(ev, ctx) {
  if (!ev || typeof ev !== "object") return false;
  if (ev.type === "job") { ctx.jobId = ev.id; chatJobId = ev.id; return false; }
  if (ev.type === "replay") {
    // 重连补发：整段覆盖，不是追加（否则已生成内容会重复一遍）
    ctx.acc = ev.text || "";
    renderChatText(ctx.bubble, ctx.acc);
    chatScroll();
    return false;
  }
  if (ev.type === "token") {
    ctx.bubble.classList.add("typing");
    ctx.acc += ev.text || "";
    renderChatText(ctx.bubble, ctx.acc);
    chatScroll();
    return false;
  }
  if (ev.type === "tool") { chatAddTool(ev.data, ctx.toolBox); return false; }
  if (ev.type === "pending") { chatAddPending(ev.data, ctx.bubble); return false; }
  if (ev.type === "round") { chatSetState(`第 ${ev.n} 轮`, "muted"); return false; }
  if (ev.type === "error") {
    ctx.errored = true;
    ctx.bubble.classList.remove("typing");
    if (!ctx.acc) ctx.bubble.textContent = `出错了：${ev.error}`;
    else {
      const e = document.createElement("div");
      e.className = "hint";
      e.style.color = "#b91c1c";
      e.style.marginTop = "8px";
      e.textContent = `出错：${ev.error}`;
      ctx.bubble.appendChild(e);
    }
    return true;
  }
  if (ev.type === "done") {
    ctx.done = true;
    ctx.bubble.classList.remove("typing");
    // 服务端可能重排过正文（强制收尾会把结论提到最前面）。
    // done 带 final 时以它为准整段覆盖，否则页面会和库里不一致。
    if (typeof ev.final === "string" && ev.final && ev.final !== ctx.acc) {
      ctx.acc = ev.final;
      renderChatText(ctx.bubble, ctx.acc);
    }
    if (!ctx.acc.trim()) renderChatText(ctx.bubble, "（这一轮没有产出内容，请再发一次）");
    if (ev.tools) {
      const n = document.createElement("div");
      n.className = "hint";
      n.style.fontSize = "11.5px";
      n.style.marginTop = "6px";
      n.textContent = `本轮查询了 ${ev.tools} 次`;
      ctx.toolBox.appendChild(n);
    }
    return true;
  }
  return false;
}

/* 读一个 SSE 流。返回 'done' | 'error' | 'broken'（连接断了要重连） */
async function chatPumpSSE(resp, ctx) {
  if (!resp.ok) {
    let msg = `HTTP ${resp.status}`;
    try { const d = await resp.json(); msg = d.detail || d.error || msg; } catch (_) {}
    ctx.errored = true;
    ctx.bubble.textContent = `出错了：${msg}`;
    return "error";
  }
  if (!resp.body) {
    ctx.errored = true;
    ctx.bubble.textContent = "出错了：浏览器不支持流式响应，请换 Chrome/Edge 再试。";
    return "error";
  }
  const reader = resp.body.getReader();
  const dec = new TextDecoder();
  let buf = "";
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    buf += dec.decode(value, { stream: true });
    const parts = buf.split("\n\n");
    buf = parts.pop() || "";
    for (const part of parts) {
      const line = part.trim();
      if (!line.startsWith("data:")) continue;   // 跳过 ": ping" 心跳
      let ev;
      try { ev = JSON.parse(line.slice(5).trim()); } catch (_) { continue; }
      if (chatHandleSSE(ev, ctx)) return ev.type === "error" ? "error" : "done";
    }
  }
  // 流正常结束但没收到 done/error ⇒ 服务端/代理把连接掐了
  return "broken";
}

async function chatResumeJob(jobId, ctx) {
  const resp = await fetch(`/api/chat/jobs/${jobId}/stream`);
  return chatPumpSSE(resp, ctx);
}

async function chatSend(text) {
  if (chatStreaming) { toast("还在回答上一个问题，稍等一下", "info"); return; }
  text = (text || "").trim();
  if (!text) return;

  const input = $("#chat-text");
  if (input) { input.value = ""; input.style.height = "auto"; }
  chatRow("user").bubble.textContent = text;

  const { row, bubble } = chatRow("assistant");
  bubble.classList.add("typing");
  bubble.textContent = "…";
  const toolBox = document.createElement("div");
  toolBox.className = "chat-tools";
  row.appendChild(toolBox);

  const ctx = { acc: "", errored: false, done: false, jobId: null, bubble, toolBox };
  chatStreaming = true;
  chatSetState("思考中…", "muted");
  const btn = $("#btn-chat-send");
  if (btn) btn.disabled = true;

  try {
    const resp = await fetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ message: text }),
    });
    let st = await chatPumpSSE(resp, ctx);
    if (st === "broken" && ctx.jobId) {
      // 生成还在服务端跑，这里只是「看的人」断了 → 续接
      chatSetState("连接中断，正在重连…", "muted");
      localStorage.setItem(CHAT_RESUME_KEY, String(ctx.jobId));
      try { st = await chatResumeJob(ctx.jobId, ctx); } catch (_) {}
    }
    localStorage.removeItem(CHAT_RESUME_KEY);
    if (st === "broken" && !ctx.acc) {
      bubble.textContent = "连接断开了，没能接上这次的回复。可以再发一次，或刷新页面后我会自动接上。";
    }
  } catch (e) {
    if (ctx.jobId) {
      localStorage.setItem(CHAT_RESUME_KEY, String(ctx.jobId));
      try {
        const r = await chatResumeJob(ctx.jobId, ctx);
        if (r === "done" || ctx.acc) { return; }
      } catch (_) {}
    }
    bubble.textContent = `出错了：${e.message}`;
  } finally {
    bubble.classList.remove("typing");
    chatStreaming = false;
    chatJobId = null;
    if (btn) btn.disabled = false;
    chatSetState("空闲", "muted");
    chatScroll();
  }
}

/* 页面重开时：如果上一轮还在跑（或跑完了但没看到），自动接上。
   这是 xgg 里最容易漏的一环 —— 不接的话用户回来就看到空白。 */
async function chatResumeIfAny() {
  if (chatStreaming) return;
  let job = null;
  try { const r = await api("/api/chat/jobs/latest?running=1"); job = r && r.job; } catch (_) {}
  if (!job) return;
  const { row, bubble } = chatRow("assistant");
  bubble.classList.add("typing");
  bubble.textContent = "…";
  const toolBox = document.createElement("div");
  toolBox.className = "chat-tools";
  row.appendChild(toolBox);
  const ctx = { acc: "", errored: false, done: false, jobId: job.id, bubble, toolBox };
  chatStreaming = true;
  chatSetState("接续上一轮…", "muted");
  try {
    await chatResumeJob(job.id, ctx);
  } catch (_) {
    bubble.textContent = "（上一轮的回复没能接上，可以刷新页面重试）";
  } finally {
    bubble.classList.remove("typing");
    chatStreaming = false;
    chatSetState("空闲", "muted");
  }
}

async function chatLoadHistory() {
  try {
    const { items } = await api("/api/chat/history?limit=40");
    if (!items || !items.length) return;
    const log = $("#chat-log");
    log.innerHTML = "";
    for (const it of items) {
      const { row, bubble } = chatRow(it.role === "user" ? "user" : "assistant");
      renderChatText(bubble, it.content || "");
      if (it.meta && it.meta.tools && it.meta.tools.length) {
        const tb = document.createElement("div");
        tb.className = "chat-tools";
        row.appendChild(tb);
        for (const t of it.meta.tools) chatAddTool(t, tb);
      }
    }
    chatScroll();
  } catch (e) { console.warn(e); }
}

window.chatQuick = (t) => { navTo("chat"); chatSend(t); };

(function bindChat() {
  const send = $("#btn-chat-send");
  const input = $("#chat-text");
  if (send) send.addEventListener("click", () => chatSend(input.value));
  if (input) {
    input.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
        e.preventDefault();
        chatSend(input.value);
      }
    });
    input.addEventListener("input", () => {
      input.style.height = "auto";
      input.style.height = Math.min(160, input.scrollHeight) + "px";
    });
  }
  const clr = $("#btn-chat-clear");
  if (clr) clr.addEventListener("click", async () => {
    if (!confirm("清空全部对话记录？")) return;
    await api("/api/chat/clear", { method: "POST", body: "{}" });
    $("#chat-log").innerHTML = '<div class="chat-empty"><div class="chat-empty-icon">💬</div><p><strong>对话已清空。</strong></p></div>';
    toast("已清空", "ok");
  });
})();
