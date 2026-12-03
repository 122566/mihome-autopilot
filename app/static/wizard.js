/* ================================================================
 * MiHome AutoPilot · 流程向导（快速建自动化）
 *
 * 面向智能家居集成商/装维人员的填表式创建页：
 * 选模板 → 填设备与数值 → 编译校验 → 预览 → 部署。
 *
 * 与「新建自动化」共用同一套后端引擎（/api/builder/catalog →
 * /api/plan/compile → /api/plan/deploy），因此向导生成的自动化
 * 和自由编排/AI 生成的效果完全一致，也享受相同的 MIoT 校验、
 * 托管前缀隔离、快照回滚与原子部署。
 *
 * 依赖 app.js 先加载，直接复用其全局函数：
 *   api / toast / esc / icon / parseVal / devOptions / findDev /
 *   valueControl / renderFailBanner / loadOverview / navTo / roleZh /
 *   PLACEMENT_HINTS
 * ================================================================ */
"use strict";

/* ---------------- 状态 ---------------- */
let wzTemplateId = "";
let wzStep = 0;
let wzCtx = {};
let wzPlacement = "auto";   // 独立于 studio 的 selectedPlacement，互不干扰
let wzCatalog = null;
let wzPlan = null;

/* ---------------- 设备目录（向导自己拉取，不碰 studio 的缓存） ---------------- */
async function wzLoadCatalog(force) {
  const hint = $("#wz-catalog-hint");
  const hintText = $("#wz-catalog-hint-text");
  if (wzCatalog && !force && wzCatalog._placement === wzPlacement) return wzCatalog;
  try {
    const cat = await api(`/api/builder/catalog?placement=${encodeURIComponent(wzPlacement)}`);
    if (!cat.ready) {
      wzCatalog = null;
      if (hint) { hint.classList.remove("hidden"); hintText.textContent = cat.message || "设备目录未就绪"; }
      return null;
    }
    cat._placement = wzPlacement;
    wzCatalog = cat;
    if (hint) hint.classList.add("hidden");
    return cat;
  } catch (e) {
    wzCatalog = null;
    if (hint) { hint.classList.remove("hidden"); hintText.textContent = "加载设备目录失败：" + e.message; }
    return null;
  }
}

/* ---------------- 通用小工具 ---------------- */
function wzDevOptions(list, placeholder, selectedDid) {
  if (!list || !list.length) return `<option value="">（没有可用设备）</option>`;
  const byRoom = {};
  for (const d of list) {
    const r = d.room || "未分配房间";
    (byRoom[r] = byRoom[r] || []).push(d);
  }
  let html = `<option value="">${placeholder || "选择设备…"}</option>`;
  for (const room of Object.keys(byRoom).sort()) {
    html += `<optgroup label="${esc(room)}">`;
    for (const d of byRoom[room]) {
      let flag = d.unreported ? "（不上报）" : (d.online ? "" : "（离线）");
      if (!flag && (d.dropped_by_cloud || []).length) flag = "（能力受限）";
      html += `<option value="${esc(d.did)}" ${String(d.did) === String(selectedDid) ? "selected" : ""}>${esc(d.name)}${flag}</option>`;
    }
    html += `</optgroup>`;
  }
  return html;
}

function wzFieldRow(label, control, hint) {
  return `<div class="form-row"><label>${label}</label>${control}${hint ? `<div class="hint" style="margin-top:6px">${hint}</div>` : ""}</div>`;
}

function wzTextInput(placeholder, val) {
  return `<input class="wz-text" type="text" placeholder="${esc(placeholder)}" value="${esc(val || "")}" />`;
}

/* 把上一次填的值恢复进 valueControl 渲染出的控件里（bool/enum 是 select，数字是 input） */
function wzRestoreValue(host, stored) {
  if (stored === undefined || stored === null || stored === "") return;
  const v = host.querySelector(".f-value");
  if (!v) return;
  if (v.tagName === "SELECT") {
    if ([...v.options].some((o) => String(o.value) === String(stored))) v.value = String(stored);
  } else {
    v.value = stored;
  }
}

function wzRestoreOp(host, stored) {
  const o = host.querySelector(".f-op");
  if (o && stored && [...o.options].some((x) => x.value === stored)) o.value = stored;
}

/* 触发能力过滤：按键/传感器只用属性型（bool/number/enum）。
 * 事件型（遥控器左右键 event.2.1012 之类）参数结构特殊，容易编译失败，
 * 留给「新建自动化」的自由编排处理，向导宁可少列也不列会踩坑的选项。 */
function wzSafeCaps(caps) {
  return (caps || []).filter((c) => ["bool", "number", "enum"].includes(c.kind));
}

function wzKeyDevices() {
  const out = [];
  for (const d of wzCatalog?.trigger_devices || []) {
    if (!["wall_switch", "bridge_switch", "other"].includes(d.role)) continue;
    const caps = wzSafeCaps(d.triggers);
    if (!caps.length) continue;
    out.push({ ...d, triggers: caps });
  }
  return out;
}

function wzSensorDevices(roles) {
  const out = [];
  for (const d of wzCatalog?.trigger_devices || []) {
    if (!(roles || []).includes(d.role)) continue;
    const caps = wzSafeCaps(d.triggers);
    if (!caps.length) continue;
    out.push({ ...d, triggers: caps });
  }
  return out;
}

/* ---------------- 触发方式子块（key / schedule / sensor / geofence） ---------------- */
const TRIGGER_TYPE_LABEL = {
  key: "开关/遥控按键",
  schedule: "每天定时",
  sensor: "传感器感应",
  geofence: "手机离家/回家",
};

function wzRenderKeyBlock(host, ctx, opts) {
  const list = wzKeyDevices();
  const saved = ctx.trig || {};
  if (!list.length) {
    host.innerHTML = `<div class="hint">没有找到可用的开关/遥控设备（遥控器左右键这类事件型按键请到「新建自动化」里自由编排）。</div>`;
    return;
  }
  host.innerHTML = `<div class="form-row"><label>按键设备</label>
      <select class="wz-trig-did">${wzDevOptions(list, "选择开关…", saved.did)}</select>
      <select class="wz-trig-cap"></select>
      <span class="wz-trig-val"></span></div>`;
  const didSel = host.querySelector(".wz-trig-did");
  const capSel = host.querySelector(".wz-trig-cap");
  const valWrap = host.querySelector(".wz-trig-val");
  const paint = () => {
    const d = findDev(didSel.value, list);
    capSel.innerHTML = d
      ? d.triggers.map((x, i) => `<option value="${i}" ${String(i) === String(saved.capIdx ?? 0) ? "selected" : ""}>${esc(x.label)}</option>`).join("")
      : `<option value="">选择按键…</option>`;
    const cap = d && d.triggers[Number(capSel.value || 0)];
    if (!cap) { valWrap.innerHTML = ""; return; }
    valWrap.innerHTML = valueControl(cap.kind, cap.options, cap.value_map, {});
    wzRestoreValue(valWrap, saved.valueRaw);
  };
  didSel.addEventListener("change", paint);
  capSel.addEventListener("change", paint);
  paint();
}

function wzRenderSensorBlock(host, ctx, opts) {
  const roles = opts.sensorRoles || ["motion", "presence", "contact", "illuminance", "sensor"];
  const list = wzSensorDevices(roles);
  const saved = ctx.trig || {};
  if (!list.length) {
    host.innerHTML = `<div class="hint">没有找到可用的传感器（${roles.map(roleZh).join("、")}）。请先在「设备与网关」页扫描全屋设备。</div>`;
    return;
  }
  host.innerHTML = `<div class="form-row"><label>传感器</label>
      <select class="wz-trig-did">${wzDevOptions(list, "选择传感器…", saved.did)}</select>
      <select class="wz-trig-cap"></select>
      <span class="wz-trig-val"></span>
      <span class="hint">并持续</span>
      <input class="wz-trig-last" type="number" min="0" value="${esc(saved.lastSec ?? 0)}" />
      <span class="hint">秒</span></div>
    ${opts.sensorHint ? `<div class="hint" style="margin-top:6px">${esc(opts.sensorHint)}</div>` : ""}`;
  const didSel = host.querySelector(".wz-trig-did");
  const capSel = host.querySelector(".wz-trig-cap");
  const valWrap = host.querySelector(".wz-trig-val");
  const paint = () => {
    const d = findDev(didSel.value, list);
    capSel.innerHTML = d
      ? d.triggers.map((x, i) => `<option value="${i}" ${String(i) === String(saved.capIdx ?? 0) ? "selected" : ""}>${esc(x.label)}</option>`).join("")
      : `<option value="">选择看什么…</option>`;
    const cap = d && d.triggers[Number(capSel.value || 0)];
    if (!cap) { valWrap.innerHTML = ""; return; }
    valWrap.innerHTML = valueControl(cap.kind, cap.options, cap.value_map, { operator: cap.kind === "number" });
    wzRestoreValue(valWrap, saved.valueRaw);
    wzRestoreOp(valWrap, saved.opRaw);
  };
  didSel.addEventListener("change", paint);
  capSel.addEventListener("change", paint);
  paint();
}

function wzRenderScheduleBlock(host, ctx, opts) {
  const saved = ctx.trig || {};
  const t = saved.time_hhmm || "08:00";
  const wk = JSON.stringify(saved.weekdays || []);
  const wkSel = wk === JSON.stringify([1, 2, 3, 4, 5]) ? "work" : (wk === JSON.stringify([6, 7]) ? "weekend" : "every");
  host.innerHTML = `<div class="form-row"><label>每天几点触发</label>
      <input class="wz-trig-time" type="time" value="${esc(t)}" />
      <select class="wz-trig-week">
        <option value="every" ${wkSel === "every" ? "selected" : ""}>每天</option>
        <option value="work" ${wkSel === "work" ? "selected" : ""}>仅工作日（周一 ~ 周五）</option>
        <option value="weekend" ${wkSel === "weekend" ? "selected" : ""}>仅周末（周六、周日）</option>
      </select></div>`;
}

function wzRenderGeofenceBlock(host, ctx, opts) {
  const saved = ctx.trig || {};
  const mode = saved.mode || (opts.geofenceDefault || "away");
  host.innerHTML = `<div class="form-row"><label>手机定位</label>
      <select class="wz-trig-mode">
        <option value="away" ${mode !== "home" ? "selected" : ""}>离开家时</option>
        <option value="home" ${mode === "home" ? "selected" : ""}>回到家时</option>
      </select></div>
    <div class="hint" style="margin-top:6px">基于米家 App 手机定位，全家成员任一手机触发即生效。</div>`;
}

function wzRenderTriggerStep(el, ctx, opts) {
  if (!wzCatalog) {
    el.innerHTML = `<div class="hint">设备目录未加载，请先在「设备与网关」页扫描全屋设备。</div>`;
    return;
  }
  const cur = ctx.triggerType || opts.default || "key";
  const blocks = [];
  for (const t of ["key", "schedule", "sensor", "geofence"]) {
    if ((opts.allow || []).includes(t)) {
      blocks.push(`<div class="wz-trig-block ${cur === t ? "" : "hidden"}" data-t="${t}"></div>`);
    }
  }
  el.innerHTML = wzFieldRow("触发方式",
    `<select class="wz-trig-type">${(opts.allow || []).map((t) => `<option value="${t}" ${t === cur ? "selected" : ""}>${TRIGGER_TYPE_LABEL[t]}</option>`).join("")}</select>`
  ) + blocks.join("");
  const typeSel = el.querySelector(".wz-trig-type");
  typeSel.addEventListener("change", () => {
    el.querySelectorAll(".wz-trig-block").forEach((b) => b.classList.toggle("hidden", b.dataset.t !== typeSel.value));
  });
  if ((opts.allow || []).includes("key")) wzRenderKeyBlock(el.querySelector('[data-t="key"]'), ctx, opts);
  if ((opts.allow || []).includes("schedule")) wzRenderScheduleBlock(el.querySelector('[data-t="schedule"]'), ctx, opts);
  if ((opts.allow || []).includes("sensor")) wzRenderSensorBlock(el.querySelector('[data-t="sensor"]'), ctx, opts);
  if ((opts.allow || []).includes("geofence")) wzRenderGeofenceBlock(el.querySelector('[data-t="geofence"]'), ctx, opts);
}

function wzCollectKeyBlock(host, ctx) {
  const list = wzKeyDevices();
  const d = findDev(host.querySelector(".wz-trig-did")?.value, list);
  const capIdx = Number(host.querySelector(".wz-trig-cap")?.value || 0);
  const cap = d && d.triggers[capIdx];
  if (!d || !cap) return ["请选择按键设备"];
  const raw = host.querySelector(".f-value")?.value ?? "true";
  const v = cap.kind === "bool" ? raw === "true" : parseVal(raw);
  if (cap.kind !== "bool" && (v === "" || v === null || Number.isNaN(v))) return ["请填写按键触发的数值"];
  ctx.trig = { type: "key", did: d.did, siid: cap.siid, piid: cap.piid, operator: "=", value: v, last_sec: 0, capIdx, valueRaw: raw };
  return [];
}

function wzCollectSensorBlock(host, ctx) {
  const roles = ["motion", "presence", "contact", "illuminance", "sensor"];
  const list = wzSensorDevices(roles);
  const d = findDev(host.querySelector(".wz-trig-did")?.value, list);
  const capIdx = Number(host.querySelector(".wz-trig-cap")?.value || 0);
  const cap = d && d.triggers[capIdx];
  if (!d || !cap) return ["请选择传感器"];
  const raw = host.querySelector(".f-value")?.value ?? "";
  const v = cap.kind === "bool" ? raw === "true" : parseVal(raw);
  if (cap.kind !== "bool" && (v === "" || v === null || Number.isNaN(v))) return ["请填写传感器触发值"];
  ctx.trig = {
    type: "sensor", did: d.did, siid: cap.siid, piid: cap.piid,
    operator: host.querySelector(".f-op")?.value || "=", value: v,
    last_sec: Number(host.querySelector(".wz-trig-last")?.value || 0),
    capIdx, valueRaw: raw, opRaw: host.querySelector(".f-op")?.value || "=",
  };
  return [];
}

function wzCollectScheduleBlock(host, ctx) {
  const t = host.querySelector(".wz-trig-time")?.value || "08:00";
  const wk = host.querySelector(".wz-trig-week")?.value || "every";
  ctx.trig = { type: "schedule", time_hhmm: t, weekdays: wk === "work" ? [1, 2, 3, 4, 5] : (wk === "weekend" ? [6, 7] : []) };
  return [];
}

function wzCollectGeofenceBlock(host, ctx) {
  ctx.trig = { type: "geofence", mode: host.querySelector(".wz-trig-mode")?.value || "away" };
  return [];
}

function wzCollectTriggerStep(el, ctx, allow) {
  const t = el.querySelector(".wz-trig-type")?.value;
  if (t === "key") return wzCollectKeyBlock(el.querySelector('[data-t="key"]'), ctx);
  if (t === "schedule") return wzCollectScheduleBlock(el.querySelector('[data-t="schedule"]'), ctx);
  if (t === "sensor") return wzCollectSensorBlock(el.querySelector('[data-t="sensor"]'), ctx);
  if (t === "geofence") return wzCollectGeofenceBlock(el.querySelector('[data-t="geofence"]'), ctx);
  return ["请选择触发方式"];
}

function wzTriggerSpec(ctx) {
  const t = ctx.trig || {};
  if (t.type === "schedule") {
    const o = { kind: "schedule", time_hhmm: t.time_hhmm };
    if (t.weekdays && t.weekdays.length) o.weekdays = t.weekdays;
    return o;
  }
  if (t.type === "geofence") return { kind: "geofence", mode: t.mode };
  return {
    kind: "device_prop", did: t.did, siid: t.siid, piid: t.piid,
    operator: t.operator || "=", value: t.value, last_sec: t.last_sec || 0,
  };
}

/* ---------------- 执行动作列表（一行 = 设备 + 动作 + 值 + 可选延时） ---------------- */
function wzActionRowHtml(list, r, i, opts) {
  const d = findDev(r.did, list);
  const capIdx = r.capIdx ?? 0;
  const cap = d && (d.actions || [])[capIdx];
  const capHtml = d
    ? (d.actions || []).map((c, ci) => `<option value="${ci}" ${String(ci) === String(capIdx) ? "selected" : ""}>${esc(c.label)}</option>`).join("")
    : "";
  const valHtml = cap ? valueControl(cap.kind, cap.options, cap.value_map, { fixedValue: cap.fixed_value }) : "";
  return `<div class="wz-row" data-i="${i}">
    <select class="wz-did">${wzDevOptions(list, "选择设备…", r.did)}</select>
    <select class="wz-cap">${capHtml || `<option value="">选择动作…</option>`}</select>
    <span class="wz-val">${valHtml}</span>
    ${opts.delay ? `<span class="hint">延时</span><input class="wz-delay" type="number" min="0" value="${esc(r.delay ?? 0)}" /><span class="hint">秒</span>` : ""}
    <button class="btn ghost wz-del-row" type="button" title="删除这行">✕</button>
  </div>`;
}

function bindWzActionRow(row, list, opts) {
  const didSel = row.querySelector(".wz-did");
  const capSel = row.querySelector(".wz-cap");
  const valWrap = row.querySelector(".wz-val");
  const paint = (restore) => {
    const d = findDev(didSel.value, list);
    capSel.innerHTML = d
      ? (d.actions || []).map((c, ci) => `<option value="${ci}">${esc(c.label)}</option>`).join("")
      : `<option value="">选择动作…</option>`;
    const cap = d && (d.actions || [])[Number(capSel.value || 0)];
    valWrap.innerHTML = cap ? valueControl(cap.kind, cap.options, cap.value_map, { fixedValue: cap.fixed_value }) : "";
    if (restore && cap) wzRestoreValue(valWrap, restore);
  };
  didSel.addEventListener("change", () => paint(null));
  capSel.addEventListener("change", () => paint(null));
  row.querySelector(".wz-del-row").addEventListener("click", () => row.remove());
  // 把上一次填的值恢复回去（行是整块重绘的，值存在行数据里）
  const d = findDev(didSel.value, list);
  const cap = d && (d.actions || [])[Number(capSel.value || 0)];
  if (cap && r.valueRaw !== undefined) wzRestoreValue(valWrap, r.valueRaw);
  if (r.delay !== undefined) {
    const dl = row.querySelector(".wz-delay");
    if (dl) dl.value = r.delay;
  }
}

function wzRenderActionList(host, rows, opts) {
  const all = (wzCatalog?.action_devices || []).filter((d) => d.role !== "speaker");
  const list = opts.roles && opts.roles.length ? all.filter((d) => opts.roles.includes(d.role)) : all;
  if (!list.length) {
    host.innerHTML = `<div class="alert-banner" style="margin:0"><span>没找到可执行设备。请确认已在「设备与网关」页扫描全屋设备${opts.roles && opts.roles.length ? `（这个模板需要：${opts.roles.map(roleZh).join("、")}）` : ""}。</span></div>`;
    return;
  }
  const addable = !(opts.maxRows && rows.length >= opts.maxRows);
  host.innerHTML = rows.map((r, i) => wzActionRowHtml(list, r, i, opts)).join("")
    + (addable ? `<button class="btn wz-add-row" type="button">+ 添加${opts.addLabel || "动作"}</button>` : "");
  host.querySelectorAll(".wz-row").forEach((row) => bindWzActionRow(row, list, opts));
  const addBtn = host.querySelector(".wz-add-row");
  if (addBtn) addBtn.addEventListener("click", () => {
    // 先把当前 DOM 里已填的内容存回内存，再追加空行重绘 ——
    // 否则点「+」会把之前填好的行全部重置。
    const cur = wzCollectActionList(host, opts);
    rows.splice(0, rows.length, ...cur.rows);
    rows.push({});
    wzRenderActionList(host, rows, opts);
  });
}

function wzCollectActionList(host, opts) {
  const all = (wzCatalog?.action_devices || []).filter((d) => d.role !== "speaker");
  const list = opts.roles && opts.roles.length ? all.filter((d) => opts.roles.includes(d.role)) : all;
  const rows = [];
  const errors = [];
  for (const row of host.querySelectorAll(".wz-row")) {
    const d = findDev(row.querySelector(".wz-did")?.value, list);
    const cap = d && (d.actions || [])[Number(row.querySelector(".wz-cap")?.value || 0)];
    if (!d || !cap) continue;   // 空行直接忽略
    const fixedEl = row.querySelector(".f-fixed");
    const raw = fixedEl ? fixedEl.dataset.fixed : (row.querySelector(".f-value")?.value ?? "");
    let v;
    if (fixedEl) v = parseVal(raw);
    else if (cap.kind === "bool") v = raw === "true";
    else if (cap.kind === "enum") v = parseVal(raw);
    else v = parseVal(raw);
    if (!fixedEl && cap.kind !== "bool" && (v === "" || v === null || Number.isNaN(v))) {
      errors.push(`「${d.name}」的动作值没填全，请检查`);
      continue;
    }
    rows.push({
      did: d.did, siid: cap.siid, piid: cap.piid, value: v,
      delay_sec: Number(row.querySelector(".wz-delay")?.value || 0),
      // 只给向导自己用：返回上一步时恢复选择（build 时不会带进蓝图）
      capIdx: Number(row.querySelector(".wz-cap")?.value || 0),
      valueRaw: raw,
    });
  }
  return { rows, errors };
}

/* ---------------- 附加项（时间段 / 小爱播报 / 手机通知） ---------------- */
function wzRenderExtrasStep(el, ctx, opts) {
  const parts = [];
  if (opts.timeRange) {
    const tr = ctx.timeRange || { enabled: false, start: "18:00", end: "23:59" };
    parts.push(`<label class="checkbox"><input type="checkbox" class="wz-x-timerange" ${tr.enabled ? "checked" : ""} /> 只在某个时间段内生效</label>
      <div class="wz-x-sub ${tr.enabled ? "" : "hidden"}" data-x="timerange">
        <span class="hint">从</span><input class="wz-x-tr-start" type="time" value="${esc(tr.start)}" />
        <span class="hint">到</span><input class="wz-x-tr-end" type="time" value="${esc(tr.end)}" />
      </div>`);
  }
  if (opts.tts) {
    const tts = ctx.tts || { enabled: false, did: "", text: "" };
    const speakers = (wzCatalog?.action_devices || []).filter((d) => d.role === "speaker");
    parts.push(`<label class="checkbox"><input type="checkbox" class="wz-x-tts" ${tts.enabled ? "checked" : ""} /> 让小爱音箱播报</label>
      <div class="wz-x-sub ${tts.enabled ? "" : "hidden"}" data-x="tts">
        <select class="wz-x-tts-did">${wzDevOptions(speakers, "选择音箱…", tts.did)}</select>
        <input class="wz-x-tts-text" type="text" placeholder="播报内容，例如：已进入离家模式" value="${esc(tts.text)}" />
      </div>`);
  }
  if (opts.push) {
    const pu = ctx.push || { enabled: false, text: "" };
    parts.push(`<label class="checkbox"><input type="checkbox" class="wz-x-push" ${pu.enabled ? "checked" : ""} /> 给手机发米家通知</label>
      <div class="wz-x-sub ${pu.enabled ? "" : "hidden"}" data-x="push">
        <input class="wz-x-push-text" type="text" placeholder="通知内容，例如：离家模式已启动" value="${esc(pu.text)}" />
      </div>`);
  }
  el.innerHTML = parts.map((p) => `<div class="wz-x-item">${p}</div>`).join("")
    || `<p class="hint">这个模板没有可选的附加项。</p>`;
  el.querySelectorAll(".wz-x-item input[type=checkbox]").forEach((cb) => {
    cb.addEventListener("change", () => {
      const sub = cb.closest(".wz-x-item").querySelector(".wz-x-sub");
      if (sub) sub.classList.toggle("hidden", !cb.checked);
    });
  });
}

function wzCollectExtrasStep(el, ctx) {
  const errors = [];
  const trCb = el.querySelector(".wz-x-timerange");
  if (trCb) {
    ctx.timeRange = {
      enabled: trCb.checked,
      start: el.querySelector(".wz-x-tr-start")?.value || "18:00",
      end: el.querySelector(".wz-x-tr-end")?.value || "23:59",
    };
  }
  const ttsCb = el.querySelector(".wz-x-tts");
  if (ttsCb) {
    const did = el.querySelector(".wz-x-tts-did")?.value || "";
    const text = el.querySelector(".wz-x-tts-text")?.value.trim() || "";
    ctx.tts = { enabled: ttsCb.checked, did, text };
    if (ttsCb.checked) {
      if (!did) errors.push("请选择用来播报的小爱音箱");
      if (!text) errors.push("请填写播报内容");
    }
  }
  const puCb = el.querySelector(".wz-x-push");
  if (puCb) {
    const text = el.querySelector(".wz-x-push-text")?.value.trim() || "";
    ctx.push = { enabled: puCb.checked, text };
    if (puCb.checked && !text) errors.push("请填写通知内容");
  }
  return errors;
}

/* 把附加项转成动作/条件（供各模板 build 使用） */
function wzExtrasInto(spec, ctx, opts) {
  if (opts.timeRange && ctx.timeRange?.enabled) {
    spec.conditions.push({ kind: "time_range", start_hhmm: ctx.timeRange.start, end_hhmm: ctx.timeRange.end });
  }
  if (opts.tts && ctx.tts?.enabled) spec.actions.push({ kind: "speaker_tts", did: ctx.tts.did, text: ctx.tts.text || "提示" });
  if (opts.push && ctx.push?.enabled) spec.actions.push({ kind: "cloud_push", text: ctx.push.text || "自动化通知" });
  return spec;
}

/* ---------------- 场景模板定义 ---------------- */
const WZ_TEMPLATES = [
  {
    id: "light_scene",
    name: "灯光场景模式",
    icon: "sparkle",
    tag: "灯光",
    desc: "一键切换一组灯的开/关与亮度（会客、观影、夜灯、全关…），由按键、定时、传感器或离家回家触发。",
    steps: [
      {
        title: "给场景起名",
        render(el, ctx) {
          el.innerHTML = wzFieldRow("场景名称", wzTextInput("例如：观影模式 / 会客模式", ctx.name),
            "之后在「自动化」页看到的也是这个名字。");
        },
        collect(el, ctx) {
          ctx.name = el.querySelector(".wz-text")?.value.trim() || "灯光场景模式";
          return [];
        },
      },
      {
        title: "谁来触发",
        render(el, ctx) {
          wzRenderTriggerStep(el, ctx, {
            allow: ["key", "schedule", "sensor", "geofence"], default: "key",
            sensorRoles: ["motion", "presence", "contact", "illuminance", "sensor"],
          });
        },
        collect(el, ctx) { return wzCollectTriggerStep(el, ctx, ["key", "schedule", "sensor", "geofence"]); },
      },
      {
        title: "灯光效果",
        render(el, ctx) {
          el.innerHTML = `<p class="hint" style="margin:0 0 10px">把要一起控制的灯都加进来，每盏灯可以设「开 / 关」或亮度。</p>`;
          wzRenderActionList(el, ctx.actions || [], { roles: ["light"], addLabel: "灯", delay: true });
        },
        collect(el, ctx) {
          const { rows, errors } = wzCollectActionList(el, { roles: ["light"] });
          ctx.actions = rows;
          if (errors.length) return errors;
          if (!rows.length) return ["至少要加一盏灯"];
          return [];
        },
      },
      {
        title: "附加（可选）",
        render(el, ctx) { wzRenderExtrasStep(el, ctx, { timeRange: true, tts: true, push: true }); },
        collect(el, ctx) { return wzCollectExtrasStep(el, ctx); },
      },
    ],
    build(ctx) {
      const spec = {
        name: ctx.name || "灯光场景模式",
        trigger_logic: "any", condition_logic: "all",
        triggers: [wzTriggerSpec(ctx)], conditions: [],
        actions: (ctx.actions || []).map((a) => ({ kind: "device_prop", did: a.did, siid: a.siid, piid: a.piid, value: a.value, delay_sec: a.delay_sec })),
      };
      return wzExtrasInto(spec, ctx, { timeRange: true, tts: true, push: true });
    },
  },
  {
    id: "away",
    name: "离家模式",
    icon: "offline",
    tag: "全屋",
    desc: "出门时一键关灯、关空调、拉窗帘，可选小爱播报与手机通知。适合出门上班/全家外出。",
    steps: [
      {
        title: "给模式起名",
        render(el, ctx) {
          el.innerHTML = wzFieldRow("模式名称", wzTextInput("例如：离家模式", ctx.name),
            "之后在「自动化」页看到的也是这个名字。");
        },
        collect(el, ctx) {
          ctx.name = el.querySelector(".wz-text")?.value.trim() || "离家模式";
          return [];
        },
      },
      {
        title: "怎么判断离家",
        render(el, ctx) {
          wzRenderTriggerStep(el, ctx, {
            allow: ["geofence", "key", "sensor"], default: "geofence", geofenceDefault: "away",
            sensorRoles: ["contact"],
            sensorHint: "用门窗传感器（门磁）「关上」代表出门关门。",
          });
        },
        collect(el, ctx) { return wzCollectTriggerStep(el, ctx, ["geofence", "key", "sensor"]); },
      },
      {
        title: "离家要关的设备",
        render(el, ctx) {
          el.innerHTML = `<p class="hint" style="margin:0 0 10px">把离家后要关闭的设备都加进来：灯、插座、窗帘（选「完全关闭」）、空调…</p>`;
          wzRenderActionList(el, ctx.actions || [], { roles: ["light", "plug", "curtain", "climate", "other"], addLabel: "设备" });
        },
        collect(el, ctx) {
          const { rows, errors } = wzCollectActionList(el, { roles: ["light", "plug", "curtain", "climate", "other"] });
          ctx.actions = rows;
          if (errors.length) return errors;
          if (!rows.length) return ["至少要加一台要关闭的设备"];
          return [];
        },
      },
      {
        title: "附加（可选）",
        render(el, ctx) { wzRenderExtrasStep(el, ctx, { tts: true, push: true }); },
        collect(el, ctx) { return wzCollectExtrasStep(el, ctx); },
      },
    ],
    build(ctx) {
      const spec = {
        name: ctx.name || "离家模式",
        trigger_logic: "any", condition_logic: "all",
        triggers: [wzTriggerSpec(ctx)], conditions: [],
        actions: (ctx.actions || []).map((a) => ({ kind: "device_prop", did: a.did, siid: a.siid, piid: a.piid, value: a.value, delay_sec: a.delay_sec })),
      };
      return wzExtrasInto(spec, ctx, { tts: true, push: true });
    },
  },
  {
    id: "home",
    name: "回家模式",
    icon: "dashboard",
    tag: "全屋",
    desc: "回到家自动开灯（可设亮度）、开窗帘、开空调，可选小爱问候与手机通知。",
    steps: [
      {
        title: "给模式起名",
        render(el, ctx) {
          el.innerHTML = wzFieldRow("模式名称", wzTextInput("例如：回家模式", ctx.name),
            "之后在「自动化」页看到的也是这个名字。");
        },
        collect(el, ctx) {
          ctx.name = el.querySelector(".wz-text")?.value.trim() || "回家模式";
          return [];
        },
      },
      {
        title: "怎么判断回家",
        render(el, ctx) {
          wzRenderTriggerStep(el, ctx, {
            allow: ["geofence", "key", "sensor"], default: "geofence", geofenceDefault: "home",
            sensorRoles: ["contact"],
            sensorHint: "用门窗传感器（门磁）「打开」代表开门回家。",
          });
        },
        collect(el, ctx) { return wzCollectTriggerStep(el, ctx, ["geofence", "key", "sensor"]); },
      },
      {
        title: "回家要开的设备",
        render(el, ctx) {
          el.innerHTML = `<p class="hint" style="margin:0 0 10px">把回家后要打开的设备都加进来：灯（可选亮度）、窗帘（「完全打开」）、空调（打开 + 设置温度）…</p>`;
          wzRenderActionList(el, ctx.actions || [], { roles: ["light", "plug", "curtain", "climate", "other"], addLabel: "设备" });
        },
        collect(el, ctx) {
          const { rows, errors } = wzCollectActionList(el, { roles: ["light", "plug", "curtain", "climate", "other"] });
          ctx.actions = rows;
          if (errors.length) return errors;
          if (!rows.length) return ["至少要加一台要打开的设备"];
          return [];
        },
      },
      {
        title: "附加（可选）",
        render(el, ctx) { wzRenderExtrasStep(el, ctx, { tts: true, push: true }); },
        collect(el, ctx) { return wzCollectExtrasStep(el, ctx); },
      },
    ],
    build(ctx) {
      const spec = {
        name: ctx.name || "回家模式",
        trigger_logic: "any", condition_logic: "all",
        triggers: [wzTriggerSpec(ctx)], conditions: [],
        actions: (ctx.actions || []).map((a) => ({ kind: "device_prop", did: a.did, siid: a.siid, piid: a.piid, value: a.value, delay_sec: a.delay_sec })),
      };
      return wzExtrasInto(spec, ctx, { tts: true, push: true });
    },
  },
  {
    id: "switch_curtain",
    name: "按键控制窗帘",
    icon: "sliders",
    tag: "窗帘",
    desc: "用墙壁开关或无线开关的某个按键控制窗帘开/关/开合度。开关面板秒变窗帘遥控。",
    steps: [
      {
        title: "给自动化起名",
        render(el, ctx) {
          el.innerHTML = wzFieldRow("自动化名称", wzTextInput("例如：客厅开关控窗帘", ctx.name),
            "之后在「自动化」页看到的也是这个名字。");
        },
        collect(el, ctx) {
          ctx.name = el.querySelector(".wz-text")?.value.trim() || "按键控制窗帘";
          return [];
        },
      },
      {
        title: "用哪个按键",
        render(el, ctx) { wzRenderTriggerStep(el, ctx, { allow: ["key"], default: "key" }); },
        collect(el, ctx) { return wzCollectTriggerStep(el, ctx, ["key"]); },
      },
      {
        title: "窗帘做什么",
        render(el, ctx) {
          el.innerHTML = `<p class="hint" style="margin:0 0 10px">选一扇窗帘，动作选「完全打开 / 完全关闭」或指定开合度。</p>`;
          wzRenderActionList(el, ctx.actions || [], { roles: ["curtain"], maxRows: 1, addLabel: "窗帘" });
        },
        collect(el, ctx) {
          const { rows, errors } = wzCollectActionList(el, { roles: ["curtain"] });
          ctx.actions = rows;
          if (errors.length) return errors;
          if (!rows.length) return ["请选择一扇窗帘和它的动作"];
          return [];
        },
      },
      {
        title: "附加（可选）",
        render(el, ctx) { wzRenderExtrasStep(el, ctx, { timeRange: true }); },
        collect(el, ctx) { return wzCollectExtrasStep(el, ctx); },
      },
    ],
    build(ctx) {
      const spec = {
        name: ctx.name || "按键控制窗帘",
        trigger_logic: "any", condition_logic: "all",
        triggers: [wzTriggerSpec(ctx)], conditions: [],
        actions: (ctx.actions || []).map((a) => ({ kind: "device_prop", did: a.did, siid: a.siid, piid: a.piid, value: a.value, delay_sec: a.delay_sec })),
      };
      return wzExtrasInto(spec, ctx, { timeRange: true });
    },
  },
  {
    id: "sensor_link",
    name: "传感器联动",
    icon: "devices",
    tag: "传感器",
    desc: "人体/存在/门窗/光照/温湿度传感器触发设备动作：有人开灯、无人关灯、开窗关空调…",
    steps: [
      {
        title: "给自动化起名",
        render(el, ctx) {
          el.innerHTML = wzFieldRow("自动化名称", wzTextInput("例如：卫生间有人开灯", ctx.name),
            "之后在「自动化」页看到的也是这个名字。");
        },
        collect(el, ctx) {
          ctx.name = el.querySelector(".wz-text")?.value.trim() || "传感器联动";
          return [];
        },
      },
      {
        title: "哪个传感器",
        render(el, ctx) {
          wzRenderTriggerStep(el, ctx, {
            allow: ["sensor"], default: "sensor",
            sensorRoles: ["motion", "presence", "contact", "illuminance", "sensor"],
            sensorHint: "「并持续 X 秒」可以防止误触发：状态保持 X 秒才算数（无人 5 分钟再关灯就填 300）。",
          });
        },
        collect(el, ctx) { return wzCollectTriggerStep(el, ctx, ["sensor"]); },
      },
      {
        title: "执行什么动作",
        render(el, ctx) {
          el.innerHTML = `<p class="hint" style="margin:0 0 10px">加一个或多个动作，每个动作可以单独设置延时（先开 A，5 秒后再开 B）。</p>`;
          wzRenderActionList(el, ctx.actions || [], { addLabel: "动作", delay: true });
        },
        collect(el, ctx) {
          const { rows, errors } = wzCollectActionList(el, {});
          ctx.actions = rows;
          if (errors.length) return errors;
          if (!rows.length) return ["至少要加一个执行动作"];
          return [];
        },
      },
      {
        title: "附加（可选）",
        render(el, ctx) { wzRenderExtrasStep(el, ctx, { timeRange: true, tts: true, push: true }); },
        collect(el, ctx) { return wzCollectExtrasStep(el, ctx); },
      },
    ],
    build(ctx) {
      const spec = {
        name: ctx.name || "传感器联动",
        trigger_logic: "any", condition_logic: "all",
        triggers: [wzTriggerSpec(ctx)], conditions: [],
        actions: (ctx.actions || []).map((a) => ({ kind: "device_prop", did: a.did, siid: a.siid, piid: a.piid, value: a.value, delay_sec: a.delay_sec })),
      };
      return wzExtrasInto(spec, ctx, { timeRange: true, tts: true, push: true });
    },
  },
  {
    id: "schedule",
    name: "定时自动化",
    icon: "settings",
    tag: "定时",
    desc: "每天几点自动执行：早晨开窗帘、晚上关灯、定时开关空调/插座。可选工作日/周末。",
    steps: [
      {
        title: "给自动化起名",
        render(el, ctx) {
          el.innerHTML = wzFieldRow("自动化名称", wzTextInput("例如：工作日 7:30 开窗帘", ctx.name),
            "之后在「自动化」页看到的也是这个名字。");
        },
        collect(el, ctx) {
          ctx.name = el.querySelector(".wz-text")?.value.trim() || "定时自动化";
          return [];
        },
      },
      {
        title: "几点触发",
        render(el, ctx) { wzRenderTriggerStep(el, ctx, { allow: ["schedule"], default: "schedule" }); },
        collect(el, ctx) { return wzCollectTriggerStep(el, ctx, ["schedule"]); },
      },
      {
        title: "执行什么动作",
        render(el, ctx) {
          el.innerHTML = `<p class="hint" style="margin:0 0 10px">加一个或多个动作，每个动作可以单独设置延时。</p>`;
          wzRenderActionList(el, ctx.actions || [], { addLabel: "动作", delay: true });
        },
        collect(el, ctx) {
          const { rows, errors } = wzCollectActionList(el, {});
          ctx.actions = rows;
          if (errors.length) return errors;
          if (!rows.length) return ["至少要加一个执行动作"];
          return [];
        },
      },
      {
        title: "附加（可选）",
        render(el, ctx) { wzRenderExtrasStep(el, ctx, { tts: true, push: true }); },
        collect(el, ctx) { return wzCollectExtrasStep(el, ctx); },
      },
    ],
    build(ctx) {
      const spec = {
        name: ctx.name || "定时自动化",
        trigger_logic: "any", condition_logic: "all",
        triggers: [wzTriggerSpec(ctx)], conditions: [],
        actions: (ctx.actions || []).map((a) => ({ kind: "device_prop", did: a.did, siid: a.siid, piid: a.piid, value: a.value, delay_sec: a.delay_sec })),
      };
      return wzExtrasInto(spec, ctx, { tts: true, push: true });
    },
  },
  {
    id: "climate",
    name: "空调联动",
    icon: "sliders",
    tag: "空调",
    desc: "温度/定时/按键触发空调（含 VRF 控制器）开关与设定温度：夏天自动开冷气、定时关机…",
    steps: [
      {
        title: "给自动化起名",
        render(el, ctx) {
          el.innerHTML = wzFieldRow("自动化名称", wzTextInput("例如：室温超 28 度开空调", ctx.name),
            "之后在「自动化」页看到的也是这个名字。");
        },
        collect(el, ctx) {
          ctx.name = el.querySelector(".wz-text")?.value.trim() || "空调联动";
          return [];
        },
      },
      {
        title: "什么条件触发",
        render(el, ctx) {
          wzRenderTriggerStep(el, ctx, {
            allow: ["sensor", "schedule", "key"], default: "sensor",
            sensorRoles: ["sensor", "motion", "presence", "illuminance", "contact"],
            sensorHint: "常用：温湿度计「温度 ≥ 28」触发；也支持每天定时或按键。",
          });
        },
        collect(el, ctx) { return wzCollectTriggerStep(el, ctx, ["sensor", "schedule", "key"]); },
      },
      {
        title: "空调做什么",
        render(el, ctx) {
          el.innerHTML = `<p class="hint" style="margin:0 0 10px">选空调/VRF 控制器，动作选「打开」并设置温度，也可以加「关闭」。</p>`;
          wzRenderActionList(el, ctx.actions || [], { roles: ["climate"], addLabel: "动作", delay: true });
        },
        collect(el, ctx) {
          const { rows, errors } = wzCollectActionList(el, { roles: ["climate"] });
          ctx.actions = rows;
          if (errors.length) return errors;
          if (!rows.length) return ["请选择空调设备并设置动作"];
          return [];
        },
      },
      {
        title: "附加（可选）",
        render(el, ctx) { wzRenderExtrasStep(el, ctx, { timeRange: true }); },
        collect(el, ctx) { return wzCollectExtrasStep(el, ctx); },
      },
    ],
    build(ctx) {
      const spec = {
        name: ctx.name || "空调联动",
        trigger_logic: "any", condition_logic: "all",
        triggers: [wzTriggerSpec(ctx)], conditions: [],
        actions: (ctx.actions || []).map((a) => ({ kind: "device_prop", did: a.did, siid: a.siid, piid: a.piid, value: a.value, delay_sec: a.delay_sec })),
      };
      return wzExtrasInto(spec, ctx, { timeRange: true });
    },
  },
  {
    id: "door",
    name: "门窗/门锁联动",
    icon: "devices",
    tag: "安防",
    desc: "门被打开/关上时联动：开门亮灯、关门提醒、夜间异常开门小爱播报并推送手机。",
    steps: [
      {
        title: "给自动化起名",
        render(el, ctx) {
          el.innerHTML = wzFieldRow("自动化名称", wzTextInput("例如：开门自动亮灯", ctx.name),
            "之后在「自动化」页看到的也是这个名字。");
        },
        collect(el, ctx) {
          ctx.name = el.querySelector(".wz-text")?.value.trim() || "门窗联动";
          return [];
        },
      },
      {
        title: "哪个门窗传感器",
        render(el, ctx) {
          wzRenderTriggerStep(el, ctx, {
            allow: ["sensor"], default: "sensor",
            sensorRoles: ["contact"],
            sensorHint: "门锁的原生事件（指纹/密码开锁）请到「新建自动化」的自由编排里选；日常联动用门窗传感器最稳。",
          });
        },
        collect(el, ctx) { return wzCollectTriggerStep(el, ctx, ["sensor"]); },
      },
      {
        title: "执行什么动作",
        render(el, ctx) {
          el.innerHTML = `<p class="hint" style="margin:0 0 10px">开门亮灯、关门关灯，或让小爱提醒（在下一步选播报）。</p>`;
          wzRenderActionList(el, ctx.actions || [], { addLabel: "动作", delay: true });
        },
        collect(el, ctx) {
          const { rows, errors } = wzCollectActionList(el, {});
          ctx.actions = rows;
          if (errors.length) return errors;
          if (!rows.length) return ["至少要加一个执行动作"];
          return [];
        },
      },
      {
        title: "附加（可选）",
        render(el, ctx) { wzRenderExtrasStep(el, ctx, { timeRange: true, tts: true, push: true }); },
        collect(el, ctx) { return wzCollectExtrasStep(el, ctx); },
      },
    ],
    build(ctx) {
      const spec = {
        name: ctx.name || "门窗联动",
        trigger_logic: "any", condition_logic: "all",
        triggers: [wzTriggerSpec(ctx)], conditions: [],
        actions: (ctx.actions || []).map((a) => ({ kind: "device_prop", did: a.did, siid: a.siid, piid: a.piid, value: a.value, delay_sec: a.delay_sec })),
      };
      return wzExtrasInto(spec, ctx, { timeRange: true, tts: true, push: true });
    },
  },
];

/* ---------------- 向导引擎 ---------------- */
function wzCurrentTemplate() {
  return WZ_TEMPLATES.find((t) => t.id === wzTemplateId) || null;
}

/* 由 navTo 调用：进入向导页时刷新设备目录并重绘当前视图 */
window.wzEnter = () => {
  wzLoadCatalog(true).then(() => {
    if (!wzTemplateId) wzRenderTemplateGrid();
    else wzRenderStep();
  });
};

function wzRenderTemplateGrid() {
  const grid = $("#wz-tpl-grid");
  if (!grid) return;
  grid.innerHTML = WZ_TEMPLATES.map((t) => `
    <button class="wz-tpl-card" data-id="${t.id}" type="button">
      <div class="wz-tpl-ic">${icon(t.icon)}</div>
      <div class="wz-tpl-name">${esc(t.name)}</div>
      <div class="wz-tpl-tag">${esc(t.tag)}</div>
      <div class="wz-tpl-desc">${esc(t.desc)}</div>
    </button>`).join("");
  grid.querySelectorAll(".wz-tpl-card").forEach((b) => {
    b.addEventListener("click", () => wzStart(b.dataset.id));
  });
  $("#wz-tpl").classList.remove("hidden");
  $("#wz-body").classList.add("hidden");
}

function wzStart(id) {
  const t = WZ_TEMPLATES.find((x) => x.id === id);
  if (!t) return;
  wzTemplateId = id;
  wzStep = 0;
  wzCtx = {};
  wzPlan = null;
  $("#wz-tpl").classList.add("hidden");
  $("#wz-body").classList.remove("hidden");
  wzResetPreview();
  wzRenderStep();
}

function wzResetPreview() {
  const empty = $("#wz-preview-empty");
  const ready = $("#wz-preview-ready");
  const fail = $("#wz-fail");
  const badge = $("#wz-badge");
  if (empty) empty.classList.remove("hidden");
  if (ready) ready.classList.add("hidden");
  if (fail) fail.classList.add("hidden");
  if (badge) { badge.textContent = "待生成"; badge.className = "pill muted"; }
}

function wzRenderStep() {
  const t = wzCurrentTemplate();
  if (!t) { wzRenderTemplateGrid(); return; }
  const s = t.steps[wzStep];
  const stepsEl = $("#wz-steps");
  stepsEl.innerHTML = `<button class="btn ghost wz-tpl-back" type="button">← 换一个模板</button>`
    + t.steps.map((st, i) => `<span class="wz-step-chip ${i === wzStep ? "active" : (i < wzStep ? "done" : "")}">${i + 1} · ${esc(st.title)}</span>`).join("");
  stepsEl.querySelector(".wz-tpl-back").addEventListener("click", () => {
    wzTemplateId = "";
    wzCtx = {};
    wzPlan = null;
    wzResetPreview();
    wzRenderTemplateGrid();
  });
  const form = $("#wz-form");
  form.innerHTML = "";
  s.render(form, wzCtx);
  const isLast = wzStep === t.steps.length - 1;
  $("#btn-wz-prev").classList.toggle("hidden", wzStep === 0);
  $("#btn-wz-next").textContent = isLast ? "生成方案预览 →" : "下一步 →";
}

$("#btn-wz-prev").addEventListener("click", () => {
  if (wzStep > 0) { wzStep--; wzRenderStep(); }
});

$("#btn-wz-next").addEventListener("click", async () => {
  const t = wzCurrentTemplate();
  if (!t) return;
  const s = t.steps[wzStep];
  const errors = s.collect($("#wz-form"), wzCtx) || [];
  if (errors.length) { toast(errors[0], "error"); return; }
  if (wzStep < t.steps.length - 1) { wzStep++; wzRenderStep(); return; }
  await wzCompile();
});

async function wzCompile() {
  const t = wzCurrentTemplate();
  if (!t) return;
  const spec = t.build(wzCtx);
  spec.preferred_placement = wzPlacement;
  const btn = $("#btn-wz-next");
  btn.disabled = true;
  const old = btn.textContent;
  btn.textContent = "编译校验中…";
  try {
    const res = await api("/api/plan/compile", { method: "POST", body: JSON.stringify(spec) });
    wzPlan = res.plan;
    wzShowPreview(res.plan, res.validation);
    toast("方案已生成，请在右侧核对后保存", "ok");
  } catch (e) {
    wzShowFailure(e.message, "向导编译失败", "compile");
  } finally {
    btn.disabled = false;
    btn.textContent = old;
  }
}

function wzShowPreview(plan, val) {
  const s = plan.human_summary || {};
  $("#wz-preview-empty").classList.add("hidden");
  $("#wz-preview-ready").classList.remove("hidden");
  $("#wz-fail").classList.add("hidden");
  const badge = $("#wz-badge");
  badge.textContent = val.ok ? "校验通过" : "校验未通过";
  badge.className = `pill ${val.ok ? "ok" : "warn"}`;
  const varsHtml = (s.variables || []).length
    ? `<div class="detail-sec"><h4>引用中枢变量</h4><div>${esc((s.variables || []).join("、"))}</div></div>`
    : "";
  $("#wz-preview-body").innerHTML = `
    <div style="margin-bottom:10px">
      <strong style="font-size:15px">${esc(plan.name)}</strong>
      <span class="pill ok" style="margin-left:6px">${esc(s.placement_label || plan.placement)}</span>
    </div>
    <div class="detail-sec"><h4>触发条件</h4><div>${esc(s.trigger || "-")}</div></div>
    <div class="detail-sec"><h4>附加条件</h4><div>${esc(s.condition || "-")}</div></div>
    <div class="detail-sec"><h4>执行动作</h4><div>${esc(s.action || "-")}</div></div>
    ${varsHtml}
    ${val.ok ? "" : `<div class="state-banner" style="border-color:var(--danger);color:var(--danger)">${icon("x")} ${esc((val.errors || []).join("；"))}</div>`}
    ${(val.warnings || []).length ? `<div class="state-banner" style="border-color:var(--warn);color:var(--warn)">${icon("sparkle")} ${esc((val.warnings || []).join("；"))}</div>` : ""}
    <details style="margin-top:8px">
      <summary class="hint" style="cursor:pointer">查看底层生成结构（中枢节点 / 米家场景 / 桥梁）</summary>
      <pre class="json-box">${esc(JSON.stringify({ gateway_graph: plan.gateway_graph, mihome_scene: plan.mihome_scene, bridge_binding: plan.bridge_binding }, null, 2))}</pre>
    </details>`;
  const card = $("#wz-preview");
  if (card && card.scrollIntoView) card.scrollIntoView({ behavior: "smooth", block: "nearest" });
}

/* 编译/部署失败横幅：常驻预览区，说明失败原因与是否回滚 */
function wzShowFailure(msg, title, stage) {
  const box = $("#wz-fail");
  const text = String(msg || "未知错误");
  const extra = stage === "deploy"
    ? (/回滚.*(失败|有问题)|rollback/i.test(text)
        ? "⚠️ 回滚可能没完成，请到「自动化」页确认有没有残留，必要时手动删除。"
        : "已回滚：网关和米家两边都不会留下这条自动化，你的设备状态没有变化。")
    : "没有写入任何地方：网关和米家都还是原样，不需要回滚。改完需求再试一次即可。";
  renderFailBanner(box, title, text, extra);
  $("#wz-preview-empty").classList.add("hidden");
  $("#wz-preview-ready").classList.remove("hidden");
  box.scrollIntoView({ behavior: "smooth", block: "nearest" });
}

$("#btn-wz-deploy").addEventListener("click", async () => {
  if (!wzPlan) { toast("请先生成方案预览", "info"); return; }
  const btn = $("#btn-wz-deploy");
  btn.disabled = true;
  const old = btn.textContent;
  btn.textContent = "部署中…";
  try {
    await api("/api/plan/deploy", {
      method: "POST",
      body: JSON.stringify({ plan: wzPlan, enable: $("#wz-deploy-enable").checked }),
    });
    toast("部署成功！", "ok");
    wzResetPreview();
    await loadOverview();
    navTo("automations");
  } catch (e) {
    wzShowFailure(e.message, "部署失败", "deploy");
  } finally {
    btn.disabled = false;
    btn.textContent = old;
  }
});

/* ---------------- 运行方式选择（独立于 studio） ---------------- */
$$("#wz-placement-group .seg").forEach((b) => {
  b.addEventListener("click", () => {
    $$("#wz-placement-group .seg").forEach((x) => x.classList.remove("active"));
    b.classList.add("active");
    wzPlacement = b.dataset.val;
    $("#wz-placement-hint").textContent = PLACEMENT_HINTS[wzPlacement] || "";
    wzCatalog = null;
    wzLoadCatalog(true).then(() => {
      if (wzTemplateId) wzRenderStep();
      else wzRenderTemplateGrid();
    });
  });
});

/* 深链接 #wizard / 刷新后仍停在向导页：
 * app.js 的 init 在本文件加载**之前**执行，它触发 navTo 时 wzEnter 还不存在，
 * 钩子会被跳过、页面空白。这里补一次自检渲染。 */
if ((location.hash || "").replace("#", "").split("?")[0] === "wizard") {
  wzEnter();
}
