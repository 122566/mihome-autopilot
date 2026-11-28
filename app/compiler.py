"""通用可组合规则确定性双边编译器：支持任意数量触发器、条件与动作。"""
from __future__ import annotations

import time
import uuid
from typing import Any

from . import bridge as bridge_mod, config, device_facts, home_profile as hp_mod, spec, store
from .blueprint import AutomationSpec, PlacementPlanner


class CompileError(Exception):
    pass


# ---------------------------------------------------------------- 网关节点格式
#
# 实测（真实中枢网关，setGraph 报 -10002 逐字段试出来的）：
#   * 每个节点都必须带 cfg.pos / cfg.name / cfg.version，少一个就
#     `Invalid node parameter:<id>,Invalid cfg.version`
#   * outputs 必须是 dict；设备类节点还要有 "output": []，否则
#     `Invalid node parameter:<id>,No output`（即使它是链路终点、没有下游）
#   * inputs 必须是 dict（{端口名: null}），不是 list
#   * 时长类节点的单位在 cfg.unit/cfg.value 里，执行靠 props 的毫秒值：
#       delay / statusLast / eventSequence -> props.timeout
#       loop                               -> props.interval
#     写错字段名时 setGraph 不会报错，但节点运行时永远不生效（静默失效）
#   * deviceInput 的 props 需要 preload/dtype，缺了可能不触发

# 各类型在真机上出现过的 cfg.version（按出现频次取众数）
_NODE_VERSION = {
    "deviceInput": 0,
    "deviceOutput": 1,
    "deviceGet": 1,
    "statusLast": 1,
    "delay": 1,
    "eventSequence": 1,
    "alarmClock": 1,
    "timeRange": 1,
    "loop": 1,
    "logicAnd": 0,
    "logicOr": 0,
    "signalOr": 0,
    "logicNot": 0,
    "condition": 0,
    "varChange": 1,
    "varGet": 1,
    "varSetNumber": 1,
    "varSetString": 1,
    "onLoad": 0,
    "nop": 0,
}

# 输入端口名（值恒为 None，网关自己回填连线）
_NODE_INPUT_PORTS = {
    "deviceInput": [],
    "alarmClock": [],
    "onLoad": [],
    "varChange": [],
    "deviceGet": ["input"],
    "deviceOutput": ["trigger"],
    "statusLast": ["input"],
    "delay": ["input"],
    "eventSequence": ["input1", "input2"],
    "condition": ["trigger", "condition"],
    "logicAnd": ["input0", "input1"],
    "logicOr": ["input0", "input1"],
    "signalOr": ["input0", "input1"],
    "logicNot": ["input"],
    "varGet": ["input"],
    "varSetNumber": ["input"],
    "varSetString": ["input"],
    "timeRange": [],
    "loop": ["start", "stop"],
    "nop": [],
    "register": ["setTrue", "setFalse"],
}

# 输出端口名
_NODE_OUTPUT_PORTS = {
    "condition": ["met", "unmet"],
    "deviceGet": ["output", "output2"],
    "varGet": ["output", "output2"],
}


# cfg.unit 的合法取值（真机统计 118 个时长节点）：
#   s / min / hour / ms —— **没有 "sec"**。
# 早期我写了 "sec"（以及把 hour 当合法但忘了 ms），会让极客版后台按 cfg 显示、
# 实际按 props.timeout 执行，两边不一致。
_VALID_UNITS = ("ms", "s", "min", "hour")


def _ms_to_unit(ms: int) -> tuple[str, int]:
    """把毫秒拆成 (cfg.unit, cfg.value)，让编辑器里显示成人能看懂的时长。

    必须和 props.timeout（毫秒）表达同一个时长，否则后台显示与实际执行不一致。
    """
    ms = int(ms or 0)
    if ms <= 0:
        return "s", 0
    if ms % 3600000 == 0:
        return "hour", ms // 3600000
    if ms % 60000 == 0:
        return "min", ms // 60000
    if ms % 1000 == 0:
        return "s", ms // 1000
    # 不是整秒：用毫秒表达，保证精确
    return "ms", ms


class _NodeBuilder:
    def __init__(self) -> None:
        self._seq = 1
        self.nodes: list[dict[str, Any]] = []
        self._layout: dict[tuple[int, int], int] = {}

    def next_id(self, ntype: str) -> str:
        nid = f"{ntype}{int(time.time() * 1000)}{self._seq:02d}"
        self._seq += 1
        return nid

    def _pos(self, depth: int = 0) -> dict[str, Any]:
        """给节点排一个不重叠的坐标；网关要求必须带 pos，重叠也不影响运行。"""
        row = self._layout.get((depth, 0), 0)
        self._layout[(depth, 0)] = row + 1
        return {"x": 120 + depth * 260, "y": 80 + row * 130, "width": 190, "height": 148}

    def add(
        self,
        ntype: str,
        props: dict[str, Any] | None = None,
        *,
        cfg: dict[str, Any] | None = None,
        inputs: list[str] | None = None,
        depth: int = 0,
    ) -> dict[str, Any]:
        cfg_out: dict[str, Any] = {
            "pos": self._pos(depth),
            "name": ntype,
            "version": _NODE_VERSION.get(ntype, 0),
            "simplified": True,
        }
        # 调用方给的 urn 等字段优先，但上面几个必备键不允许被覆盖成空
        for k, v in (cfg or {}).items():
            if k in ("pos", "name", "version") and v in (None, ""):
                continue
            cfg_out[k] = v

        ports = inputs if inputs is not None else _NODE_INPUT_PORTS.get(ntype, ["input"])
        out_ports = {p: [] for p in _NODE_OUTPUT_PORTS.get(ntype, [])}
        out_ports.setdefault("output", [])

        n = {
            "id": self.next_id(ntype),
            "type": ntype,
            "cfg": cfg_out,
            "inputs": {p: None for p in ports},
            "outputs": out_ports,
            "props": dict(props or {}),
        }
        self.nodes.append(n)
        return n

    def connect(self, src: dict[str, Any], dst: dict[str, Any], src_port: str = "output", dst_port: str = "input") -> None:
        out = src.setdefault("outputs", {})
        out.setdefault(src_port, []).append(f"{dst['id']}.{dst_port}")


def _dev_or_err(profile: dict[str, Any], did: str, label: str) -> dict[str, Any]:
    d = hp_mod.find_device(profile, did)
    if not d:
        raise CompileError(f"家庭画像中找不到{label}设备：{did}")
    return d


def _with_prefix(name: str, prefix: str) -> str:
    name = str(name or "").strip()
    if prefix and not name.startswith(prefix):
        return f"{prefix} {name}"
    return name


def _fmt_val(v: Any) -> str:
    if isinstance(v, bool):
        return "是" if v else "否"
    return str(v)


def _fmt_state(dev: dict[str, Any], siid: int, piid: int, v: Any) -> str:
    """把属性的取值翻成「人话」。

    设备名不同语义完全不同：同一台人在传感器的布尔值，说「关闭」很怪，
    应该说「无人」；灯的状态说「开启/关闭」才对。这里按角色 + 实测覆盖表翻译。
    """
    if not isinstance(v, bool):
        return str(v)
    role = str(dev.get("role") or "")
    model = str(dev.get("model") or "").lower()

    # 型号级：按键类（8 键米极桥、无线开关）说的是「按下/松开」
    if "sw8a01" in model or "remote." in model:
        return "按下" if v else "松开"
    if role == "presence":
        return "有人" if v else "无人"
    if role == "motion":
        return "检测到移动" if v else "没有移动"
    if role == "contact":
        return "打开" if v else "关闭"   # 门窗：True 常表示「开」
    if role in ("light", "plug", "wall_switch", "climate"):
        return "打开" if v else "关闭"
    if role == "curtain":
        return "打开" if v else "关闭"
    return "是" if v else "否"


def _fmt_val_dev(dev: dict[str, Any], siid: int, piid: int, v: Any) -> str:
    """优先用型号登记表里的人工标注（device_facts），再退回按角色翻译。"""
    try:
        info = device_facts.prop_info(str(dev.get("model") or ""), siid, piid)
        if info and isinstance(v, bool) and info.get("note"):
            pass
    except Exception:  # noqa: BLE001
        pass
    return _fmt_state(dev, siid, piid, v)


def _default_siid_piid(dev: dict[str, Any], role_hint: str = "action") -> tuple[int, int]:
    hints = dev.get("spec_hints") or {}
    if role_hint == "trigger":
        if "presence_siid" in hints:
            return int(hints["presence_siid"]), int(hints["presence_piid"])
        if "contact_siid" in hints:
            return int(hints["contact_siid"]), int(hints["contact_piid"])
    return int(hints.get("power_siid") or hints.get("control_siid") or 2), int(hints.get("power_piid") or hints.get("control_piid") or 1)


def _hhmm_obj(hhmm: str) -> dict[str, int]:
    parts = str(hhmm or "").strip().split(":")
    try:
        h = int(parts[0]) if parts else 0
        m = int(parts[1]) if len(parts) > 1 else 0
        s = int(parts[2]) if len(parts) > 2 else 0
    except ValueError:
        h, m, s = 0, 0, 0
    return {"hour": max(0, min(23, h)), "minute": max(0, min(59, m)), "second": max(0, min(59, s))}


def _miot_dtype(dev: dict[str, Any], siid: int, piid: int, fallback_value: Any) -> str:
    """从 MIoT Spec 推出网关要的 dtype。

    ⚠️ 取值枚举是实测出来的，只有三个：`boolean` / `int` / `float`。
    写 `number` 或 `string` 会被网关拒绝：
    `{"code":-10002,"message":"Invalid node parameter:...,Invalid dtype"}`。
    （真机 241 个 deviceInput 的分布：boolean 100 / int 86 / float 11 / 事件类无 dtype 44）
    """
    urn = str(dev.get("urn") or "")
    try:
        d = spec.get(urn, allow_network=False)
        meta = ((d.get("services") or {}).get(str(siid)) or {}).get("prop_meta") or {}
        fmt = str((meta.get(str(piid)) or {}).get("format") or "")
    except Exception:  # noqa: BLE001
        fmt = ""
    if fmt == "bool":
        return "boolean"
    if fmt in ("float",):
        return "float"
    if fmt in ("uint8", "uint16", "uint32", "int8", "int16", "int32", "int64", "uint64"):
        return "int"
    if fmt == "string":
        return "boolean"  # 布尔比较在字符串属性上无意义，退回 boolean 免得被网关拒
    # Spec 查不到就按取值类型猜
    if isinstance(fallback_value, bool):
        return "boolean"
    if isinstance(fallback_value, float):
        return "float"
    if isinstance(fallback_value, int):
        return "int"
    return "boolean"


def _merge_nodes(nb: _NodeBuilder, nodes_with_ports: list[tuple[dict[str, Any], str]], gate_type: str) -> tuple[dict[str, Any], str]:
    """将任意数量 (node, port) 汇聚成一个输出端点。"""
    if len(nodes_with_ports) == 1:
        return nodes_with_ports[0]
    inputs = [f"input{i}" for i in range(len(nodes_with_ports))]
    gate = nb.add(gate_type, {}, inputs=inputs)
    for i, (src, port) in enumerate(nodes_with_ports):
        nb.connect(src, gate, port, f"input{i}")
    return gate, "output"


def _build_gateway_trigger(nb: _NodeBuilder, t: dict[str, Any], profile: dict[str, Any], desc_list: list[str]) -> tuple[dict[str, Any], str]:
    kind = str(t.get("kind") or "device_prop")
    if kind == "schedule":
        hhmm = str(t.get("time_hhmm") or "08:00").strip()
        parts = hhmm.split(":")
        h = int(parts[0]) if len(parts) == 2 else 8
        m = int(parts[1]) if len(parts) == 2 else 0
        week = t.get("weekdays") or [1, 2, 3, 4, 5, 6, 7]
        n = nb.add("alarmClock", {"type": "periodicAlarm", "hour": h, "minute": m, "second": 0, "week": week, "filter": {}})
        desc_list.append(f"定时 {h:02d}:{m:02d}")
        return n, "output"

    if kind == "var_change":
        sc = str(t.get("scope") or "global")
        vid = str(t.get("id") or "")
        vname = str(t.get("name") or vid)
        if not vid:
            raise CompileError("var_change 触发器缺少变量 id")
        # preload 必须为 true：少了它变量「不变化」时节点不输出，后面的闸门等于不存在
        n = nb.add("varChange", {"preload": True, "id": vid, "scope": sc})
        desc_list.append(f"变量「{vname}」({sc}) 变化")
        return n, "output"

    if kind == "device_event":
        dev = _dev_or_err(profile, str(t.get("did") or ""), "事件触发")
        siid = int(t.get("siid") or 2)
        eiid = int(t.get("eiid") or 1)
        n = nb.add("deviceInput", {"did": str(dev["did"]), "siid": siid, "eiid": eiid}, cfg={"urn": dev.get("urn", "")})
        desc_list.append(f"「{dev['name']}」触发事件 {siid}.{eiid}")
        return n, "output"

    # 默认 device_prop
    dev = _dev_or_err(profile, str(t.get("did") or ""), "触发")
    d_siid, d_piid = _default_siid_piid(dev, "trigger")
    siid = int(t.get("siid") or d_siid)
    piid = int(t.get("piid") or d_piid)
    op = str(t.get("operator") or "=")
    val = t.get("value", True)
    props: dict[str, Any] = {
        "did": str(dev["did"]),
        "siid": siid,
        "piid": piid,
        "preload": True,
        "dtype": _miot_dtype(dev, siid, piid, val),
        "operator": op,
        "v1": val,
    }
    n = nb.add("deviceInput", props, cfg={"urn": dev.get("urn", "")})
    last_sec = int(t.get("last_sec") or 0)
    if last_sec > 0:
        ms = max(1, last_sec) * 1000
        unit, value = _ms_to_unit(ms)
        sl = nb.add("statusLast", {"timeout": ms}, cfg={"unit": unit, "value": value})
        nb.connect(n, sl, "output", "input")
        desc_list.append(f"「{dev['name']}」{_fmt_state(dev, siid, piid, val)} 且持续 {last_sec} 秒")
        return sl, "output"
    desc_list.append(f"「{dev['name']}」{_fmt_state(dev, siid, piid, val)}")
    return n, "output"


def _build_gateway_condition(
    nb: _NodeBuilder,
    c: dict[str, Any],
    profile: dict[str, Any],
    trig_src: tuple[dict[str, Any], str],
    desc_list: list[str],
    var_refs: list[str],
) -> tuple[dict[str, Any], str]:
    kind = str(c.get("kind") or "device_prop")
    if kind == "var":
        sc = str(c.get("scope") or "global")
        vid = str(c.get("id") or "")
        vname = str(c.get("name") or vid)
        op = str(c.get("operator") or "=")
        val = c.get("value")
        vg = nb.add("varGet", {"scope": sc, "id": vid, "operator": op, "v1": val})
        nb.connect(trig_src[0], vg, trig_src[1], "input")
        var_refs.append(f"读取「{vname}」({sc})")
        desc_list.append(f"变量「{vname}」{op} {_fmt_val(val)}")
        return vg, "output"

    if kind == "time_range":
        start = str(c.get("start_hhmm") or "00:00")
        end = str(c.get("end_hhmm") or "23:59")
        # 真机里 start/end 是 {hour,minute,second} 对象，且 timeRange 没有输入端口
        # （它是被 trigger 拉起的条件源，不是串在链上的闸门）
        tr = nb.add("timeRange", {
            "start": _hhmm_obj(start),
            "end": _hhmm_obj(end),
            "filter": {},
            "mingTextShow": False,
        })
        desc_list.append(f"时间段 {start}~{end}")
        # ⚠️ timeRange 不输出布尔电平，不能直接当 logicAnd/logicOr 的输入。
        # 网关侧它只在「当前时刻是否在窗口内」时向外发事件；把它当电平值门用
        # 会得到永远不成立的条件。
        # 正确接法：经过一个 condition 节点转成真值，再喂给逻辑门。
        cnode = nb.add("condition")
        nb.connect(tr, cnode, "output", "trigger")
        # condition 的 trigger 与 condition 都接同一个 timeRange 输出：
        # 这样「进入/离开时间窗」的那一刻就会重新求值。
        nb.connect(tr, cnode, "output", "condition")
        return cnode, "met"

    dev = _dev_or_err(profile, str(c.get("did") or ""), "条件")
    d_siid, d_piid = _default_siid_piid(dev, "trigger")
    siid = int(c.get("siid") or d_siid)
    piid = int(c.get("piid") or d_piid)
    op = str(c.get("operator") or "=")
    val = c.get("value", True)
    # deviceInput 无论出现在触发位还是条件位，props 都必须带 preload + dtype，
    # 缺 dtype 时网关报 `Invalid dtype`（-10002）。这里早先漏了，导致
    # 「带附加条件」的自动化全部部署失败。
    n = nb.add("deviceInput", {
        "did": str(dev["did"]),
        "siid": siid,
        "piid": piid,
        "preload": True,
        "dtype": _miot_dtype(dev, siid, piid, val),
        "operator": op,
        "v1": val,
    }, cfg={"urn": dev.get("urn", "")})
    desc_list.append(f"「{dev['name']}」{_fmt_state(dev, siid, piid, val)}")
    return n, "output"


def _build_gateway_action(
    nb: _NodeBuilder,
    a: dict[str, Any],
    profile: dict[str, Any],
    src_node: dict[str, Any],
    src_port: str,
    unstable_dids: set[str],
    desc_list: list[str],
    var_refs: list[str],
) -> None:
    kind = str(a.get("kind") or "device_prop")
    delay_sec = int(a.get("delay_sec") or 0)
    cur_node, cur_port = src_node, src_port
    if delay_sec > 0:
        ms = delay_sec * 1000
        unit, value = _ms_to_unit(ms)
        # 字段名必须是 props.timeout；写 props.delay 网关不报错但节点永不生效
        dly = nb.add("delay", {"timeout": ms}, cfg={"unit": unit, "value": value})
        nb.connect(cur_node, dly, cur_port, "input")
        cur_node, cur_port = dly, "output"

    if kind == "var_set":
        sc = str(a.get("scope") or "global")
        vid = str(a.get("id") or "")
        vname = str(a.get("name") or vid)
        val = a.get("value")
        vtype = "varSetString" if isinstance(val, str) else "varSetNumber"
        # 真机里 elements 是「表达式数组」，常量要包成 {"type":"const","value":...}，
        # 直接写裸值网关不报错但会写成空/0
        vs = nb.add(vtype, {"scope": sc, "id": vid, "elements": [{"type": "const", "value": str(val)}]})
        nb.connect(cur_node, vs, cur_port, "input")
        var_refs.append(f"写入「{vname}」({sc})={val}")
        desc_list.append(f"设置变量「{vname}」={_fmt_val(val)}")
        return

    dev = _dev_or_err(profile, str(a.get("did") or ""), "执行")
    d_siid, d_piid = _default_siid_piid(dev, "action")
    siid = int(a.get("siid") or d_siid)
    piid = int(a.get("piid") or d_piid)
    val = a.get("value", True)
    out_n = nb.add("deviceOutput", {"did": str(dev["did"]), "siid": siid, "piid": piid, "value": val}, cfg={"urn": dev.get("urn", "")})
    nb.connect(cur_node, out_n, cur_port, "trigger")
    desc_list.append((f"延时 {delay_sec} 秒后" if delay_sec > 0 else "") + f"{_fmt_state(dev, siid, piid, val)}「{dev['name']}」")

    if str(dev["did"]) in unstable_dids:
        # 对下发不稳定（日志出现 -205006）的设备补「下发 → 延时 → 回查」三段式。
        # 注意：这段复核链必须挂在**下发节点**之后，不能挂回 cur_node（那是延时前的位置）。
        unit2, value2 = _ms_to_unit(2000)
        dly2 = nb.add("delay", {"timeout": 2000}, cfg={"unit": unit2, "value": value2})
        nb.connect(out_n, dly2, "output", "input")
        get_n = nb.add("deviceGet", {"did": str(dev["did"]), "siid": siid, "piid": piid}, cfg={"urn": dev.get("urn", "")})
        nb.connect(dly2, get_n, "output", "input")


def _mihome_prop_trigger(dev: dict[str, Any], siid: int, piid: int, value: Any, label: str) -> dict[str, Any]:
    return {
        "name": f"{dev['name']} {label}",
        "key": f"prop.{dev.get('model', 'device')}.{siid}.{piid}",
        "value_json": value,
        "extra_json": {"did": str(dev["did"]), "device_name": dev["name"], "model": dev.get("model", ""), "siid": siid, "piid": piid},
    }


def _mihome_prop_action(dev: dict[str, Any], siid: int, piid: int, value: Any, label: str) -> dict[str, Any]:
    return {
        "name": f"{dev['name']} {label}",
        "type": 0,
        "payload_json": {"did": str(dev["did"]), "device_name": dev["name"], "model": dev.get("model", ""), "command": f"set_prop.{siid}.{piid}", "siid": siid, "piid": piid, "value": value},
    }


def _mihome_virtual_event_trigger(meta: dict[str, Any], label: str) -> dict[str, Any]:
    return {
        "name": f"中枢事件：{meta['event_name']} ({label})",
        "key": f"event.xiaomi.gateway.{meta['siid']}.{meta['eiid']}",
        "value_json": [{"piid": 1, "value": meta["event_name"]}],
        "extra_json": {"did": str(meta["hub_did"]), "device_name": "小米中枢网关", "siid": meta["siid"], "eiid": meta["eiid"]},
    }


def _mihome_virtual_event_action(meta: dict[str, Any], label: str) -> dict[str, Any]:
    return {
        "name": f"触发中枢事件：{meta['event_name']} ({label})",
        "type": 0,
        "payload_json": {"did": str(meta["hub_did"]), "device_name": "小米中枢网关", "command": f"action.{meta['siid']}.{meta['aiid']}", "siid": meta["siid"], "aiid": meta["aiid"], "value": [{"piid": 1, "value": meta["event_name"]}]},
    }


def _compile_mihome_actions(actions: list[dict[str, Any]], profile: dict[str, Any], desc_list: list[str]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for a in actions:
        kind = str(a.get("kind") or "device_prop")
        if kind == "speaker_tts":
            sp = _dev_or_err(profile, str(a.get("did") or ""), "小爱音箱")
            txt = str(a.get("text") or "提醒").strip()
            out.append({
                "name": f"{sp['name']} 播报：{txt}",
                "type": 0,
                "payload_json": {"did": str(sp["did"]), "device_name": sp["name"], "model": sp.get("model", ""), "command": "tts", "value": txt},
            })
            desc_list.append(f"小爱「{sp['name']}」播报：{txt}")
        elif kind == "cloud_push":
            txt = str(a.get("text") or "自动化通知").strip()
            out.append({"name": f"米家推送：{txt}", "type": 1, "payload_json": {"command": "push", "value": txt}})
            desc_list.append(f"米家推送：{txt}")
        elif kind == "device_prop":
            dev = _dev_or_err(profile, str(a.get("did") or ""), "执行")
            d_siid, d_piid = _default_siid_piid(dev, "action")
            siid = int(a.get("siid") or d_siid)
            piid = int(a.get("piid") or d_piid)
            val = a.get("value", True)
            out.append(_mihome_prop_action(dev, siid, piid, val, _fmt_val(val)))
            desc_list.append(f"{_fmt_val(val)}「{dev['name']}」")
    return out


def _sanitize_nodes(nodes: list[dict[str, Any]], dev_map: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """编译器出口的最后一道保险：把所有 deviceInput 的必备字段补齐。

    为什么需要这一层：`deviceInput` 会被三个地方生成（触发位、条件位、桥接触发位），
    任何一处漏写 `dtype` / `preload` 都会让整张图被网关拒收（-10002）。
    与其在三个地方各记一遍，不如在出口统一兜底 —— 少一个入口能写错。
    """
    for n in nodes:
        if str(n.get("type")) != "deviceInput":
            continue
        props = n.setdefault("props", {})
        did = str(props.get("did") or "")
        dev = dev_map.get(did) or {}
        if "preload" not in props:
            props["preload"] = True
        if str(props.get("dtype") or "") not in ("boolean", "int", "float"):
            siid = props.get("siid")
            piid = props.get("piid")
            if siid is not None and piid is not None:
                props["dtype"] = _miot_dtype(dev, int(siid), int(piid), props.get("v1"))
            else:
                # 事件类 deviceInput（有 eiid 无 piid）真机上也不带 dtype
                props.pop("dtype", None)
    return nodes


def _has_unsupported_dtype(nodes: list[dict[str, Any]]) -> list[str]:
    bad = []
    for n in nodes:
        dt = (n.get("props") or {}).get("dtype")
        if dt is not None and str(dt) not in ("boolean", "int", "float"):
            bad.append(f"{n.get('id')}={dt}")
    return bad


def compile_spec(
    spec_obj: AutomationSpec,
    profile: dict[str, Any],
    *,
    managed_prefix: str | None = None,
    managed_id: str = "",
) -> dict[str, Any]:
    if not spec_obj.triggers:
        raise CompileError("自动化至少需要 1 个触发条件")
    if not spec_obj.actions:
        raise CompileError("自动化至少需要 1 个执行动作")

    cfg = config.load()
    prefix = managed_prefix if managed_prefix is not None else str(cfg.get("managed_prefix") or "[AP]")
    mid = managed_id or f"ap_{uuid.uuid4().hex[:10]}"
    full_name = _with_prefix(spec_obj.name or "智能联动", prefix)
    home_id = str(spec_obj.home_id or profile.get("home_id") or "")

    unstable_dids = {f["did"] for f in store.list_device_facts() if f.get("needs_retry_verify")}
    placement = PlacementPlanner.decide(spec_obj, profile)

    trig_descs: list[str] = []
    cond_descs: list[str] = []
    act_descs: list[str] = []
    var_refs: list[str] = []

    gateway_graph: dict[str, Any] | None = None
    mihome_scene: dict[str, Any] | None = None
    bridge_binding: dict[str, Any] | None = None

    cloud_trig_kinds = {"geofence"}
    cloud_act_kinds = {"speaker_tts", "cloud_push"}
    has_cloud_trig = any(t.get("kind") in cloud_trig_kinds for t in spec_obj.triggers)
    has_cloud_act = any(a.get("kind") in cloud_act_kinds for a in spec_obj.actions)

    if placement == "mihome_only":
        mh_trigs: list[dict[str, Any]] = []
        for t in spec_obj.triggers:
            kind = str(t.get("kind") or "device_prop")
            if kind == "geofence":
                mode = str(t.get("mode") or "away")
                lbl = str(t.get("label") or ("手机离开家" if mode == "away" else "手机回到家"))
                mh_trigs.append({"name": lbl, "key": f"user.geofence.{mode}", "value_json": mode, "extra_json": {"mode": mode}})
                trig_descs.append(lbl)
            elif kind == "schedule":
                hhmm = str(t.get("time_hhmm") or "08:00")
                mh_trigs.append({"name": f"定时 {hhmm}", "key": "timer.clock", "value_json": hhmm, "extra_json": {}})
                trig_descs.append(f"定时 {hhmm}")
            else:
                dev = _dev_or_err(profile, str(t.get("did") or ""), "触发")
                d_siid, d_piid = _default_siid_piid(dev, "trigger")
                siid = int(t.get("siid") or d_siid)
                piid = int(t.get("piid") or d_piid)
                val = t.get("value", True)
                mh_trigs.append(_mihome_prop_trigger(dev, siid, piid, val, _fmt_val(val)))
                trig_descs.append(f"「{dev['name']}」= {_fmt_val(val)}")
        mh_acts = _compile_mihome_actions(spec_obj.actions, profile, act_descs)
        mihome_scene = {
            "name": full_name,
            "enable": True,
            "type": 0,
            "home_id": home_id,
            "scene_trigger": {"express": 0 if spec_obj.trigger_logic == "any" else 1, "triggers": mh_trigs},
            "scene_condition": {"express": 0, "conditions": []},
            "scene_action": {"mode": 0, "actions": mh_acts},
        }
    elif placement == "gateway_only":
        nb = _NodeBuilder()
        t_srcs = [_build_gateway_trigger(nb, t, profile, trig_descs) for t in spec_obj.triggers]
        t_gate = "logicAnd" if spec_obj.trigger_logic == "all" else "signalOr"
        exec_node, exec_port = _merge_nodes(nb, t_srcs, t_gate)

        if spec_obj.conditions:
            c_srcs = [_build_gateway_condition(nb, c, profile, (exec_node, exec_port), cond_descs, var_refs) for c in spec_obj.conditions]
            c_gate = "logicOr" if spec_obj.condition_logic == "any" else "logicAnd"
            c_node, c_port = _merge_nodes(nb, c_srcs, c_gate)
            cond = nb.add("condition")
            nb.connect(exec_node, cond, exec_port, "trigger")
            nb.connect(c_node, cond, c_port, "condition")
            exec_node, exec_port = cond, "met"

        for a in spec_obj.actions:
            _build_gateway_action(nb, a, profile, exec_node, exec_port, unstable_dids, act_descs, var_refs)

        gateway_graph = {"name": full_name, "nodes": nb.nodes}
    else:
        # dual_bridged：根据触发和动作所在端自动确定桥接方向（c2g 或 g2c）
        direction = "c2g" if has_cloud_trig else "g2c"
        bridge_binding = bridge_mod.allocate_bridge(
            name=spec_obj.name or "dual", direction=direction, home_profile=profile, managed_id=mid, persist=False
        )
        meta = bridge_binding["meta"]
        nb = _NodeBuilder()

        if direction == "c2g":
            # 米家云端触发 -> 桥接 -> 中枢本地条件与批量动作
            mh_trigs = []
            for t in spec_obj.triggers:
                if t.get("kind") == "geofence":
                    mode = str(t.get("mode") or "away")
                    lbl = str(t.get("label") or ("手机离开家" if mode == "away" else "手机回到家"))
                    mh_trigs.append({"name": lbl, "key": f"user.geofence.{mode}", "value_json": mode, "extra_json": {"mode": mode}})
                    trig_descs.append(f"云端：{lbl}")
                elif t.get("did"):
                    dev = _dev_or_err(profile, str(t["did"]), "触发")
                    mh_trigs.append(_mihome_prop_trigger(dev, int(t.get("siid") or 2), int(t.get("piid") or 1), t.get("value", True), "触发"))
                    trig_descs.append(f"云端：「{dev['name']}」")
            if bridge_binding["kind"] == "virtual_event":
                mh_act = _mihome_virtual_event_action(meta, spec_obj.name)
                gw_trig = nb.add("deviceInput", {"did": str(meta["hub_did"]), "siid": int(meta["siid"]), "eiid": int(meta["eiid"]), "args": [{"piid": 1, "operator": "=", "v1": meta["event_name"]}]})
            else:
                bdev = _dev_or_err(profile, meta["did"], "米极桥")
                mh_act = _mihome_prop_action(bdev, meta["siid"], meta["piid"], True, "桥接触发")
                gw_trig = nb.add("deviceInput", {"did": str(meta["did"]), "siid": int(meta["siid"]), "piid": int(meta["piid"]), "operator": "=", "v1": True})

            mihome_scene = {
                "name": _with_prefix(f"{spec_obj.name}(云端触发)", prefix),
                "enable": True,
                "type": 0,
                "home_id": home_id,
                "scene_trigger": {"express": 0, "triggers": mh_trigs or [{"name": "手动/云端触发", "key": "user.manual", "value_json": True, "extra_json": {}}]},
                "scene_condition": {"express": 0, "conditions": []},
                # 云端触发链路上，除了「发事件给中枢」，用户要的云端动作（小爱播报/推送）
                # 也必须落在同一个米家场景里。早期这里只放了 mh_act，
                # 于是「离家 → 关灯 + 推送」里的推送被无声吞掉。
                "scene_action": {
                    "mode": 0,
                    "actions": [mh_act] + _compile_mihome_actions(
                        [a for a in spec_obj.actions if a.get("kind") in cloud_act_kinds], profile, act_descs
                    ),
                },
            }

            exec_node, exec_port = gw_trig, "output"
            for a in spec_obj.actions:
                if a.get("kind") in cloud_act_kinds:
                    continue
                _build_gateway_action(nb, a, profile, exec_node, exec_port, unstable_dids, act_descs, var_refs)
            gateway_graph = {"name": _with_prefix(f"{spec_obj.name}(本地执行)", prefix), "nodes": nb.nodes}
        else:
            # g2c：中枢本地多触发+多条件 -> 桥接 -> 米家云端（小爱播报/推送/云端设备）
            t_srcs = [_build_gateway_trigger(nb, t, profile, trig_descs) for t in spec_obj.triggers]
            t_gate = "logicAnd" if spec_obj.trigger_logic == "all" else "signalOr"
            exec_node, exec_port = _merge_nodes(nb, t_srcs, t_gate)

            if spec_obj.conditions:
                c_srcs = [_build_gateway_condition(nb, c, profile, (exec_node, exec_port), cond_descs, var_refs) for c in spec_obj.conditions]
                c_gate = "logicOr" if spec_obj.condition_logic == "any" else "logicAnd"
                c_node, c_port = _merge_nodes(nb, c_srcs, c_gate)
                cond = nb.add("condition")
                nb.connect(exec_node, cond, exec_port, "trigger")
                nb.connect(c_node, cond, c_port, "condition")
                exec_node, exec_port = cond, "met"

            # 本地侧若有设备动作也照常执行
            local_acts = [a for a in spec_obj.actions if a.get("kind") not in cloud_act_kinds]
            cloud_acts = [a for a in spec_obj.actions if a.get("kind") in cloud_act_kinds]
            for a in local_acts:
                _build_gateway_action(nb, a, profile, exec_node, exec_port, unstable_dids, act_descs, var_refs)

            if bridge_binding["kind"] == "virtual_event":
                emit = nb.add("deviceOutput", {"did": str(meta["hub_did"]), "siid": int(meta["siid"]), "aiid": int(meta["aiid"]), "value": [{"piid": 1, "value": meta["event_name"]}]})
                sc_trig = _mihome_virtual_event_trigger(meta, spec_obj.name)
            else:
                bdev = _dev_or_err(profile, meta["did"], "米极桥")
                emit = nb.add("deviceOutput", {"did": str(meta["did"]), "siid": int(meta["siid"]), "piid": int(meta["piid"]), "value": True})
                sc_trig = _mihome_prop_trigger(bdev, meta["siid"], meta["piid"], True, "桥接触发")
            nb.connect(exec_node, emit, exec_port, "trigger")
            gateway_graph = {"name": _with_prefix(f"{spec_obj.name}(本地检测)", prefix), "nodes": nb.nodes}

            mh_acts = _compile_mihome_actions(
                cloud_acts or [{"kind": "cloud_push", "text": f"{spec_obj.name} 已触发"}], profile, act_descs
            )
            mihome_scene = {
                "name": _with_prefix(f"{spec_obj.name}(云端执行)", prefix),
                "enable": True,
                "type": 0,
                "home_id": home_id,
                "scene_trigger": {"express": 0, "triggers": [sc_trig]},
                "scene_condition": {"express": 0, "conditions": []},
                "scene_action": {"mode": 0, "actions": mh_acts},
            }

    human_summary: dict[str, Any] = {
        "trigger": (" 且 ".join(trig_descs) if spec_obj.trigger_logic == "all" else " 或 ".join(trig_descs)) or "-",
        "condition": (" 且 ".join(cond_descs) if spec_obj.condition_logic == "all" else " 或 ".join(cond_descs)) if cond_descs else "无附加条件",
        "action": "；".join(act_descs) or "-",
        "placement_label": {
            "gateway_only": "中枢网关本地运行（断网可用）",
            "mihome_only": "米家云端运行",
            "dual_bridged": "双边协同（中枢本地 + 米家云端自动桥接）",
        }.get(placement, placement),
        "rollback_tip": "支持一键撤回与改前快照回滚",
    }
    if var_refs:
        human_summary["variables"] = sorted(set(var_refs))

    # 出口统一校正节点必备字段（见 _sanitize_nodes 的说明）
    if gateway_graph is not None:
        dev_map = {str(d["did"]): d for d in (profile.get("devices") or [])}
        gateway_graph["nodes"] = _sanitize_nodes(gateway_graph.get("nodes") or [], dev_map)

    return {
        "managed_id": mid,
        "name": full_name,
        "template": "composable_spec",
        "placement": placement,
        "home_id": home_id,
        "gateway_graph": gateway_graph,
        "mihome_scene": mihome_scene,
        "bridge_binding": bridge_binding,
        "human_summary": human_summary,
        "blueprint": spec_obj.to_dict(),
    }
