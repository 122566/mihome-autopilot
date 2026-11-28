"""自动化与中枢变量全景解析器：将极客版节点图与米家云端场景解析为小白可读的步骤卡片。"""
from __future__ import annotations

import json
from typing import Any

from . import spec

_TYPE_LABELS = {
    "deviceInput": "设备状态/事件触发",
    "alarmClock": "定时触发",
    "onLoad": "自动化启用/重载",
    "timeRange": "时间段限制",
    "varChange": "变量变化触发",
    "loop": "轮询循环",
    "statusLast": "状态持续保持",
    "delay": "延时等待",
    "condition": "条件分支",
    "logicAnd": "逻辑与 (AND)",
    "logicOr": "逻辑或 (OR)",
    "signalOr": "信号合并 (OR)",
    "deviceGet": "读取设备当前状态",
    "deviceOutput": "执行设备控制/事件",
    "varGet": "读取中枢变量",
    "varSetNumber": "设置数值变量",
    "varSetString": "设置文本变量",
}

_TRIGGER_SET = {"deviceInput", "alarmClock", "onLoad", "varChange", "loop"}
_COND_SET = {"timeRange", "statusLast", "condition", "logicAnd", "logicOr", "varGet", "deviceGet"}
_ACT_SET = {"deviceOutput", "varSetNumber", "varSetString", "delay"}


def _fmt_val(v: Any) -> str:
    if isinstance(v, bool):
        return "开启" if v else "关闭"
    if isinstance(v, (list, dict)):
        return json.dumps(v, ensure_ascii=False)
    return str(v)


def parse_mihome_scene(scene: dict[str, Any], managed_prefix: str = "[AP]") -> dict[str, Any]:
    """解析单条米家 App 云端场景为中文结构。"""
    sid = str(scene.get("scene_id") or scene.get("id") or "")
    name = str(scene.get("name") or sid)
    enable = bool(scene.get("enable", True))
    is_managed = bool(managed_prefix and name.startswith(managed_prefix))

    triggers = []
    for t in ((scene.get("scene_trigger") or {}).get("triggers")) or []:
        extra = t.get("extra_json") or {}
        if isinstance(extra, str):
            try:
                extra = json.loads(extra)
            except Exception:
                extra = {}
        dev_name = str(extra.get("device_name") or "")
        val = t.get("value_json")
        triggers.append({
            "name": str(t.get("name") or t.get("key") or "触发条件"),
            "device": dev_name,
            "detail": _fmt_val(val) if val not in (None, "") else "",
        })

    conditions = []
    for c in ((scene.get("scene_condition") or {}).get("conditions")) or []:
        conditions.append({
            "name": str(c.get("name") or c.get("key") or "附加条件"),
            "detail": _fmt_val(c.get("value_json")) if c.get("value_json") not in (None, "") else "",
        })

    actions = []
    for a in ((scene.get("scene_action") or {}).get("actions")) or []:
        pj = a.get("payload_json") or {}
        if isinstance(pj, str):
            try:
                pj = json.loads(pj)
            except Exception:
                pj = {}
        dev_name = str(pj.get("device_name") or "")
        actions.append({
            "name": str(a.get("name") or pj.get("command") or "执行动作"),
            "device": dev_name,
            "detail": _fmt_val(pj.get("value")) if pj.get("value") not in (None, "") else "",
        })

    return {
        "id": sid,
        "source": "mihome",
        "name": name,
        "enable": enable,
        "is_managed": is_managed,
        "triggers": triggers,
        "conditions": conditions,
        "actions": actions,
        "timewindow": scene.get("timewindow") or {},
        "raw": scene,
    }


def _describe_node(n: dict[str, Any], dev_map: dict[str, dict[str, Any]], var_map: dict[str, dict[str, Any]]) -> dict[str, Any]:
    nid = str(n.get("id") or "")
    ntype = str(n.get("type") or "")
    props = n.get("props") or {}
    cfg = n.get("cfg") or {}
    did = str(props.get("did") or "")
    dev = dev_map.get(did) or {}
    dev_name = str(dev.get("name") or (f"设备({did})" if did else ""))
    urn = str((cfg.get("urn") if isinstance(cfg, dict) else "") or dev.get("urn") or "")

    summary = _TYPE_LABELS.get(ntype, ntype)
    ref_vars: list[str] = []

    if ntype in ("deviceInput", "deviceOutput", "deviceGet"):
        siid, piid, eiid, aiid = props.get("siid"), props.get("piid"), props.get("eiid"), props.get("aiid")
        if eiid is not None:
            ev = spec.event_name(urn, siid, eiid) or f"事件 {siid}.{eiid}"
            args = props.get("args") or []
            extra = f" ({args[0].get('v1')})" if args and isinstance(args[0], dict) and args[0].get("v1") else ""
            summary = f"{dev_name} · {ev}{extra}"
        elif aiid is not None:
            val = props.get("value")
            summary = f"{dev_name} · 触发动作 {siid}.{aiid} ({_fmt_val(val)})"
        elif piid is not None:
            pn = spec.prop_name(urn, siid, piid) or f"属性 {siid}.{piid}"
            if ntype == "deviceInput":
                summary = f"{dev_name} · {pn} {props.get('operator', '=')} {_fmt_val(props.get('v1'))}"
            elif ntype == "deviceOutput":
                summary = f"{dev_name} · {pn} → {_fmt_val(props.get('value'))}"
            else:
                summary = f"读取 {dev_name} · {pn}"
    elif ntype == "statusLast":
        sec = round(float(props.get("timeout") or 0) / 1000.0, 1)
        summary = f"状态持续保持满 {sec} 秒"
    elif ntype == "delay":
        sec = round(float(props.get("delay") or 0) / 1000.0, 1)
        summary = f"延时等待 {sec} 秒"
    elif ntype == "alarmClock":
        summary = f"定时 {int(props.get('hour', 0)):02d}:{int(props.get('minute', 0)):02d} (星期 {props.get('week', [])})"
    elif ntype in ("varGet", "varChange", "varSetNumber", "varSetString"):
        vid = str(props.get("id") or "")
        sc = str(props.get("scope") or "global")
        vinfo = var_map.get(f"{sc}::{vid}") or var_map.get(vid) or {}
        vname = str(vinfo.get("name") or vid)
        ref_vars.append(f"{sc}::{vname}")
        if ntype == "varGet":
            summary = f"读取变量「{vname}」({sc})"
        elif ntype == "varChange":
            summary = f"变量「{vname}」({sc}) 变化"
        else:
            summary = f"设置变量「{vname}」({sc}) = {_fmt_val(props.get('elements') or props.get('value'))}"

    return {
        "id": nid,
        "type": ntype,
        "type_label": _TYPE_LABELS.get(ntype, ntype),
        "summary": summary,
        "did": did,
        "ref_vars": ref_vars,
        "outputs": n.get("outputs") or {},
    }


def parse_gateway_graph(
    graph: dict[str, Any],
    cfg: dict[str, Any] | None,
    dev_map: dict[str, dict[str, Any]],
    var_list: list[dict[str, Any]] | None = None,
    managed_prefix: str = "[AP]",
) -> dict[str, Any]:
    """解析单条中枢极客版自动化为分步中文详情卡片。"""
    gid = str(graph.get("id") or (cfg or {}).get("id") or "")
    name = str(((cfg or {}).get("userData") or {}).get("name") or gid)
    enable = bool((cfg or {}).get("enable", False))
    is_managed = bool(managed_prefix and name.startswith(managed_prefix))

    var_map: dict[str, dict[str, Any]] = {}
    for v in var_list or []:
        var_map[str(v.get("key") or "")] = v
        var_map[str(v.get("id") or "")] = v

    nodes = graph.get("nodes") or []
    triggers, conditions, actions, others = [], [], [], []
    used_vars: set[str] = set()

    for n in nodes:
        card = _describe_node(n, dev_map, var_map)
        used_vars.update(card["ref_vars"])
        nt = card["type"]
        if nt in _TRIGGER_SET:
            triggers.append(card)
        elif nt in _COND_SET:
            conditions.append(card)
        elif nt in _ACT_SET:
            actions.append(card)
        else:
            others.append(card)

    return {
        "id": gid,
        "source": "gateway",
        "name": name,
        "enable": enable,
        "is_managed": is_managed,
        "node_count": len(nodes),
        "triggers": triggers,
        "conditions": conditions,
        "actions": actions,
        "others": others,
        "used_vars": sorted(used_vars),
        "raw": {"id": gid, "cfg": cfg, "nodes": nodes},
    }


def analyze_variable_usage(variables: list[dict[str, Any]], graphs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """统计每个中枢变量被哪些自动化读/写。"""
    readers: dict[str, list[str]] = {}
    writers: dict[str, list[str]] = {}

    for g in graphs:
        gname = str(g.get("name") or g.get("id") or "")
        for n in g.get("nodes") or []:
            nt = str(n.get("type") or "")
            props = n.get("props") or {}
            vid = str(props.get("id") or "")
            sc = str(props.get("scope") or "global")
            if not vid:
                continue
            key = f"{sc}::{vid}"
            if nt in ("varGet", "varChange"):
                readers.setdefault(key, [])
                if gname not in readers[key]:
                    readers[key].append(gname)
            elif nt in ("varSetNumber", "varSetString"):
                writers.setdefault(key, [])
                if gname not in writers[key]:
                    writers[key].append(gname)

    out = []
    for v in variables:
        k = str(v.get("key") or f"{v.get('scope')}::{v.get('id')}")
        out.append({
            **v,
            "readers": readers.get(k, []),
            "writers": writers.get(k, []),
        })
    return out
