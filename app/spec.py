"""MIoT Spec 查询、缓存与静态能力校验器。"""
from __future__ import annotations

import json
import logging
import os
import re
import tempfile
import threading
import time
from typing import Any

import httpx

from . import config

log = logging.getLogger("autopilot.spec")

_LOCK = threading.Lock()
_MEM: dict[str, dict[str, Any]] = {}
_DEAD: dict[str, float] = {}
_DEAD_TTL = 3600.0

_VL_RE = re.compile(r'"service:(\d{3}):property:(\d{1,4}):valuelist:(\d{1,4})":"([^"]{0,40})"')
_CN_RE = re.compile(r'"(service:(\d{3})(?::(property|event):(\d{1,4}))?)":"([^"]{0,60})"')
_PAREN_RE = re.compile(r"[（(][^）)]*[）)]")
_T2S = str.maketrans("開關燈風溫濕度計門窗體測動時間區調網狀態設線紅外線報警感應器電量壓亮度", "开关灯风温湿度计门窗体测动时间区调网状态设线红外线报警感应器电量压亮度")

_SNAPSHOT_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "miot_spec_snapshot.json")
_SNAPSHOT: dict[str, Any] | None = None


# 官方 MIoT spec 只给英文时的人工译名。
#
# 为什么需要：MIoT 官方数据**中英混排** —— 同一个 spec 里
# 有的服务叫「虚拟服务」，有的属性叫「Status」「Current Position」。
# 用户打开详情页看到 `窗帘电机 · Status 属于 Closing` 是读不懂的，
# 但 spec 里确实就只有这两个英文词。
#
# 只收「高频且含义无歧义」的，遇到不认识的保持原文 —— 乱猜比不翻更糟。
_EN_CN = {
    "Switch Status": "开关状态",
    "Status": "状态",
    "Current Position": "当前位置",
    "Target Position": "目标位置",
    "Motor Control": "电机控制",
    "No Motion Duration": "无人持续时长",
    "Has Someone Duration": "有人持续时长",
    "Illumination": "光照度",
    "PM2.5": "PM2.5",
    "PM2.5 Density": "PM2.5 浓度",
    "Voltage": "电压",
    "Battery Level": "电池电量",
    "Battery": "电池电量",
    "Temperature": "温度",
    "Relative Humidity": "相对湿度",
    "Device Manufacturer": "设备厂商",
    "Device Model": "设备型号",
    "Device Serial Number": "设备序列号",
    "Current Firmware Version": "当前固件版本",
    # 窗帘/电机状态取值
    "Opening": "正在打开",
    "Closing": "正在关闭",
    "Obstacle Stop": "遇阻停止",
    "Stop": "停止",
    "Pause": "暂停",
    "Open": "打开",
    "Close": "关闭",
    # 动作
    "Emit Virtual Event": "上报虚拟事件",
    "Toggle": "翻转开关",
    "Set Position": "设置位置",
    # 通用状态
    "Low": "偏低",
    "Medium": "中等",
    "High": "偏高",
    "Normal": "正常",
    "Weak": "弱",
    "Strong": "强",
    "On": "开启",
    "Off": "关闭",
    "Online": "在线",
    "Offline": "离线",
    "Idle": "空闲",
    "Charging": "充电中",
    "Charging Complete": "充电完成",
}


def clean(name: str) -> str:
    s = _PAREN_RE.sub("", str(name or "")).translate(_T2S).strip()
    s = re.sub(r"\s+", " ", s)
    return _EN_CN.get(s, s)


def _safe(urn: str) -> str:
    return re.sub(r"[^a-zA-Z0-9._-]", "_", urn)


def _cache_dir() -> str:
    d = str(config.data_dir() / "miot_spec")
    os.makedirs(d, exist_ok=True)
    return d


def _load_disk(urn: str) -> dict[str, Any] | None:
    p = os.path.join(_cache_dir(), f"{_safe(urn)}.json")
    if not os.path.exists(p):
        return None
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return None


def _save_disk(urn: str, data: dict[str, Any]) -> None:
    d = _cache_dir()
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".spec-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        os.replace(tmp, os.path.join(d, f"{_safe(urn)}.json"))
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass


def _snapshot() -> dict[str, Any]:
    global _SNAPSHOT
    if _SNAPSHOT is None:
        try:
            with open(_SNAPSHOT_PATH, encoding="utf-8") as f:
                _SNAPSHOT = json.load(f)
        except (OSError, json.JSONDecodeError) as e:
            log.warning("Failed to load miot_spec_snapshot.json: %s", e)
            _SNAPSHOT = {}
    return _SNAPSHOT


def _merge(snap: dict[str, Any], data: dict[str, Any]) -> dict[str, Any]:
    out = {"urn": data.get("urn") or snap.get("urn"), "services": {}}
    s_srv = snap.get("services") or {}
    d_srv = data.get("services") or {}
    for sid in set(s_srv) | set(d_srv):
        a, b = s_srv.get(sid) or {}, d_srv.get(sid) or {}
        m = dict(a)
        m.update({k: v for k, v in b.items() if v not in (None, "", {}, [])})
        for key in ("props", "vlist", "events", "actions", "prop_meta"):
            if key in a or key in b:
                mm = dict(a.get(key) or {})
                mm.update({k: v for k, v in (b.get(key) or {}).items() if v not in (None, "", [], {})})
                m[key] = mm
        out["services"][sid] = m
    return out


def _fetch(urn: str, timeout: float = 8.0) -> dict[str, Any]:
    out: dict[str, Any] = {"urn": urn, "services": {}}
    try:
        r = httpx.get(f"https://home.miot-spec.com/spec/{urn}", timeout=timeout, follow_redirects=True)
        if r.status_code == 200:
            html = r.text
            for m in _CN_RE.finditer(html):
                _, sid, kind, iid, label = m.groups()
                sid_s = str(int(sid))
                svc = out["services"].setdefault(sid_s, {"name": "", "props": {}, "events": {}, "actions": {}, "vlist": {}, "prop_meta": {}})
                if kind is None:
                    svc["name"] = clean(label) or svc["name"]
                elif kind == "property" and iid:
                    svc["props"][str(int(iid))] = clean(label)
                elif kind == "event" and iid:
                    svc["events"][str(int(iid))] = clean(label)
            for m in _VL_RE.finditer(html):
                sid, pid, idx, label = m.groups()
                svc = out["services"].setdefault(str(int(sid)), {"name": "", "props": {}, "events": {}, "actions": {}, "vlist": {}, "prop_meta": {}})
                svc["vlist"][f"{int(pid)}:#{int(idx)}"] = clean(label)
    except (httpx.HTTPError, ValueError) as e:
        log.debug("CN spec fetch skipped %s: %s", urn, e)

    try:
        r2 = httpx.get(f"https://miot-spec.org/miot-spec-v2/instance?type={urn}", timeout=timeout)
        if r2.status_code == 200:
            spec_json = r2.json()
            for svc_obj in spec_json.get("services") or []:
                sid = str(svc_obj.get("iid"))
                svc = out["services"].setdefault(sid, {"name": "", "props": {}, "events": {}, "actions": {}, "vlist": {}, "prop_meta": {}})
                if not svc.get("name"):
                    svc["name"] = clean(svc_obj.get("description") or "")
                svc["type"] = svc_obj.get("type") or ""
                for prop in svc_obj.get("properties") or []:
                    pid = str(prop.get("iid"))
                    if not svc["props"].get(pid):
                        svc["props"][pid] = clean(prop.get("description") or "")
                    svc["prop_meta"][pid] = {
                        "format": prop.get("format") or "",
                        "access": prop.get("access") or [],
                        "unit": prop.get("unit") or "",
                        "value_range": prop.get("value-range"),
                        "value_list": prop.get("value-list"),
                        "type": prop.get("type") or "",
                    }
                    vorder = [it.get("value") for it in (prop.get("value-list") or []) if "value" in it]
                    for i, it in enumerate(prop.get("value-list") or []):
                        if "value" in it:
                            txt = svc["vlist"].pop(f"{pid}:#{i}", None) or clean(it.get("description") or "")
                            if txt:
                                svc["vlist"][f"{pid}:{it['value']}"] = txt
                    if vorder:
                        svc.setdefault("vorder", {})[pid] = vorder
                for ev in svc_obj.get("events") or []:
                    eid = str(ev.get("iid"))
                    if not svc["events"].get(eid):
                        svc["events"][eid] = clean(ev.get("description") or "")
                for act in svc_obj.get("actions") or []:
                    aid = str(act.get("iid"))
                    svc["actions"][aid] = clean(act.get("description") or "")
    except (httpx.HTTPError, ValueError) as e:
        log.debug("EN spec fetch skipped %s: %s", urn, e)
    return out


def has_access_info(urn: str) -> bool:
    """这份 spec 里有没有「可读/可写」信息。

    踩过的坑：`_fetch` 会同时抓中文站（只有名字）和 miot-spec.org（有 access/format）。
    英文站请求失败时只剩名字 → **缓存里没有 access**。
    而 `validate_property` 的只读判断是 `if need_write and access and "write" not in access`，
    access 为空列表时整条跳过 → **只读属性写成动作时静默放行**。
    所以调用方必须能区分「确认可写」和「不知道能不能写」。
    """
    d = get(urn, allow_network=False)
    for svc in (d.get("services") or {}).values():
        if svc.get("prop_meta"):
            return True
    return False


def refresh(urn: str) -> dict[str, Any]:
    """强制重新抓一次 spec（并覆盖磁盘缓存）。给「缓存缺 access」这种情况兜底。"""
    urn = str(urn or "").strip()
    if not urn.startswith("urn:miot-spec"):
        return {"urn": urn, "services": {}}
    with _LOCK:
        _MEM.pop(urn, None)
        _DEAD.pop(urn, None)
    snap = _snapshot().get(urn)
    data = _fetch(urn)
    if snap and snap.get("services"):
        data = _merge(snap, data)
    if data.get("services"):
        _save_disk(urn, data)
        with _LOCK:
            _MEM[urn] = data
    return data


def get(urn: str, *, allow_network: bool = True) -> dict[str, Any]:
    urn = str(urn or "").strip()
    if not urn.startswith("urn:miot-spec"):
        return {"urn": urn, "services": {}}
    with _LOCK:
        if urn in _MEM:
            return _MEM[urn]
        if _DEAD.get(urn, 0) > time.time():
            return {"urn": urn, "services": {}}

    data = _load_disk(urn)
    if data is None:
        snap = _snapshot().get(urn)
        if allow_network:
            data = _fetch(urn)
        else:
            data = {"urn": urn, "services": {}}
        if snap and snap.get("services"):
            data = _merge(snap, data)
        if data.get("services"):
            _save_disk(urn, data)
        elif allow_network:
            with _LOCK:
                _DEAD[urn] = time.time() + _DEAD_TTL
    if data.get("services"):
        with _LOCK:
            _MEM[urn] = data
    return data


def put_memory(urn: str, data: dict[str, Any]) -> None:
    """测试或离线注入用：写入内存缓存。"""
    with _LOCK:
        _MEM[urn] = data


def prop_name(urn: str, siid: int | str | None, piid: int | str | None, *, allow_network: bool = False) -> str:
    if siid is None or piid is None:
        return ""
    d = get(urn, allow_network=allow_network)
    svc = (d.get("services") or {}).get(str(siid)) or {}
    return clean((svc.get("props") or {}).get(str(piid)) or "")


def service_name(urn: str, siid: int | str | None, *, allow_network: bool = False) -> str:
    if siid is None:
        return ""
    d = get(urn, allow_network=allow_network)
    svc = (d.get("services") or {}).get(str(siid)) or {}
    return clean(svc.get("name") or "")


def event_name(urn: str, siid: int | str | None, eiid: int | str | None, *, allow_network: bool = False) -> str:
    if siid is None or eiid is None:
        return ""
    d = get(urn, allow_network=allow_network)
    svc = (d.get("services") or {}).get(str(siid)) or {}
    return clean((svc.get("events") or {}).get(str(eiid)) or "")


def value_name(urn: str, siid: int | str | None, piid: int | str | None, value: Any, *, allow_network: bool = False) -> str:
    if siid is None or piid is None or value is None:
        return ""
    d = get(urn, allow_network=allow_network)
    svc = (d.get("services") or {}).get(str(siid)) or {}
    try:
        key = f"{int(piid)}:{int(value)}"
    except (TypeError, ValueError):
        key = f"{piid}:{value}"
    return clean((svc.get("vlist") or {}).get(key) or "")


def is_enum_property(urn: str, siid: int | str, piid: int | str, *, allow_network: bool = False) -> bool:
    d = get(urn, allow_network=allow_network)
    svc = (d.get("services") or {}).get(str(siid)) or {}
    meta = (svc.get("prop_meta") or {}).get(str(piid)) or {}
    if meta.get("value_list"):
        return True
    vlist = svc.get("vlist") or {}
    prefix = f"{int(piid)}:"
    return any(k.startswith(prefix) for k in vlist)


def validate_property(
    urn: str,
    siid: int | str,
    piid: int | str,
    *,
    need_write: bool = False,
    allow_network: bool = False,
) -> tuple[bool, str]:
    """根据 MIoT Spec 校验属性是否存在、权限是否匹配。无 Spec 时返回 (True, 'no_spec')。"""
    if not urn:
        return True, "no_urn"
    d = get(urn, allow_network=allow_network)
    services = d.get("services") or {}
    if not services:
        return True, "no_spec"
    svc = services.get(str(siid))
    if not svc:
        return False, f"设备 {urn} 不存在 siid={siid}"
    props = svc.get("props") or {}
    if str(piid) not in props and str(piid) not in (svc.get("prop_meta") or {}):
        return False, f"设备 {urn} 的 siid={siid} 不存在 piid={piid}"
    meta = (svc.get("prop_meta") or {}).get(str(piid)) or {}
    access = meta.get("access") or []
    if not access:
        # 没有 access 信息 ≠ 可写。返回单独的状态让调用方**提醒**用户，
        # 而不是当成可写静默放行（实测就是这样漏过了「写只读属性」）。
        return True, "unknown_access"
    if need_write and "write" not in access:
        return False, f"属性 {siid}.{piid}（{props.get(str(piid), '')}）为只读属性，access={access}，禁止用于下发控制"
    return True, "ok"


def validate_event(urn: str, siid: int | str, eiid: int | str, *, allow_network: bool = False) -> tuple[bool, str]:
    if not urn:
        return True, "no_urn"
    d = get(urn, allow_network=allow_network)
    services = d.get("services") or {}
    if not services:
        return True, "no_spec"
    svc = services.get(str(siid))
    if not svc:
        return False, f"设备 {urn} 不存在 siid={siid}"
    events = svc.get("events") or {}
    if events and str(eiid) not in events:
        return False, f"设备 {urn} 的 siid={siid} 不存在 eiid={eiid}"
    return True, "ok"


def validate_action(urn: str, siid: int | str, aiid: int | str, *, allow_network: bool = False) -> tuple[bool, str]:
    if not urn:
        return True, "no_urn"
    d = get(urn, allow_network=allow_network)
    services = d.get("services") or {}
    if not services:
        return True, "no_spec"
    svc = services.get(str(siid))
    if not svc:
        return False, f"设备 {urn} 不存在 siid={siid}"
    actions = svc.get("actions") or {}
    if actions and str(aiid) not in actions:
        return False, f"设备 {urn} 的 siid={siid} 不存在 aiid={aiid}"
    return True, "ok"
