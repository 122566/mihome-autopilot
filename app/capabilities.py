"""把「设备 + 角色 + MIoT 属性」翻译成普通人能选的动作清单。

# 为什么需要这一层

免 AI 的「可视化编排」如果直接暴露 `siid/piid`，对普通用户就是天书 ——
他能看懂「书房灯」，但看不懂 `2.1 = false`。之前那个表单就是这个毛病：
让用户自己填属性号，等于把最不该给人的东西给了人。

这里的做法：按**设备角色**推导出人类语言的动作与状态。

    设备：书房灯（light）
      ├─ 状态：开着 / 关着            ← 可用于「触发」和「附加条件」
      └─ 动作：打开 / 关闭 / 调亮度    ← 只用于「执行动作」

然后前端只需要渲染「选设备 → 选动作 → 选值」三步，不需要任何属性号。

推导规则不靠猜：每个角色都有明确的主属性（见 _ROLE_ACTIONS），
再加上 MIoT spec 里能查到名字的属性做补充（亮度、色温、位置等）。
"""
from __future__ import annotations

from typing import Any

from . import device_facts, spec

# 每个角色：能做什么（动作）+ 能看什么（状态）
# kind: bool     -> 只有开/关
#       number   -> 可设数值（带范围）
#       enum     -> 枚举选择
_ROLE_ACTIONS: dict[str, dict[str, Any]] = {
    "light": {
        "label": "灯",
        "props": [{"siid": 2, "piid": 1, "kind": "bool", "action": "开关", "state": "是否亮着"}],
        "extra": [{"siid": 2, "piid": 2, "kind": "number", "action": "调亮度", "state": "亮度"}],
    },
    "plug": {
        "label": "插座",
        "props": [{"siid": 2, "piid": 1, "kind": "bool", "action": "开关", "state": "是否通电"}],
        "extra": [],
    },
    "wall_switch": {
        "label": "开关",
        "props": [{"siid": 2, "piid": 1, "kind": "bool", "action": "开关", "state": "是否打开"}],
        "extra": [],
    },
    "curtain": {
        "label": "窗帘",
        "props": [
            {"siid": 2, "piid": 1, "kind": "bool", "action": "开合", "state": "是否打开",
             "value_map": {True: "打开窗帘", False: "关闭窗帘"}},
        ],
        "extra": [{"siid": 2, "piid": 2, "kind": "number", "action": "调到指定开合度", "state": "开合度"}],
    },
    "climate": {
        "label": "空调/温控",
        "props": [{"siid": 2, "piid": 1, "kind": "bool", "action": "开关", "state": "是否开着"}],
        "extra": [{"siid": 2, "piid": 4, "kind": "number", "action": "设置温度", "state": "当前设定温度"}],
    },
    "presence": {
        "label": "人在传感器",
        "props": [
            {"siid": 2, "piid": 1078, "kind": "bool", "action": None, "state": "有没有人",
             "trigger_only": True, "value_map": {True: "有人", False: "无人"}},
        ],
        "extra": [],
    },
    "motion": {
        "label": "人体传感器",
        "props": [
            {"siid": 2, "piid": 1, "kind": "bool", "action": None, "state": "有没有人移动",
             "trigger_only": True, "value_map": {True: "检测到移动", False: "没有移动"}},
        ],
        "extra": [],
    },
    "contact": {
        "label": "门窗传感器",
        "props": [
            {"siid": 2, "piid": 1, "kind": "bool", "action": None, "state": "开还是关",
             "trigger_only": True, "value_map": {True: "关上", False: "打开"}},
        ],
        "extra": [],
    },
    "illuminance": {
        "label": "光照传感器",
        "props": [{"siid": 2, "piid": 1, "kind": "number", "action": None, "state": "光照强度（lux）",
                   "trigger_only": True}],
        "extra": [],
    },
    "sensor": {
        "label": "温湿度计",
        "props": [
            {"siid": 2, "piid": 1, "kind": "number", "action": None, "state": "温度", "trigger_only": True},
            {"siid": 2, "piid": 2, "kind": "number", "action": None, "state": "湿度", "trigger_only": True},
        ],
        "extra": [],
    },
    "speaker": {
        "label": "小爱音箱",
        # ⚠️ 小爱播报走的是**米家云端的 TTS 命令**，不是 MIoT 属性写操作。
        # 所以这里故意不给 siid/piid（给 0/0 表示「没有属性」），
        # 前端识别到 siid==0 时走 speaker_tts 动作类型，而不是 device_prop。
        # 早先硬写 5.1 是错的 —— spec 里根本没有这个属性。
        "props": [
            {"siid": 0, "piid": 0, "kind": "text", "action": "让它说话（云端执行）",
             "action_only": True, "state": None, "cloud_tts": True},
        ],
        "extra": [],
    },
}

# 型号覆盖：同一角色在不同型号上属性号不同（见 device_facts 的实测结论）
_MODEL_PROP_OVERRIDES: dict[str, list[dict[str, Any]]] = {
    "linp.sensor_occupy": [
        {"siid": 2, "piid": 1078, "kind": "bool", "action": None, "state": "有没有人",
         "trigger_only": True, "value_map": {True: "有人", False: "无人"}},
        {"siid": 2, "piid": 1005, "kind": "number", "action": None, "state": "光照强度（lux）",
         "trigger_only": True},
    ],
    "lumi.motion.bmgl01": [
        {"siid": 2, "piid": 2, "kind": "enum", "action": None, "state": "多久没人动",
         "trigger_only": True,
         "options": [{"value": 2, "label": "2~5 分钟无人移动"}, {"value": 5, "label": "5 分钟以上无人移动"}]},
        {"siid": 2, "piid": 1, "kind": "enum", "action": None, "state": "环境光",
         "trigger_only": True, "options": [{"value": 1, "label": "偏暗"}, {"value": 2, "label": "偏亮"}]},
    ],
    "xiaomi.motion.pir1": [
        {"siid": 2, "piid": 1024, "kind": "number", "action": None, "state": "多久没人动（秒，须为 120 的倍数）",
         "trigger_only": True},
        {"siid": 2, "piid": 1005, "kind": "number", "action": None, "state": "光照强度（lux）",
         "trigger_only": True},
    ],
    "lemesh.switch.sw8a01": [
        {"siid": 2, "piid": 1, "kind": "bool", "action": "按键1", "state": "按键1 是否按下",
         "value_map": {True: "按下", False: "松开"}},
        {"siid": 3, "piid": 1, "kind": "bool", "action": "按键2", "state": "按键2 是否按下"},
        {"siid": 4, "piid": 1, "kind": "bool", "action": "按键3", "state": "按键3 是否按下"},
        {"siid": 12, "piid": 1, "kind": "bool", "action": "按键4", "state": "按键4 是否按下"},
    ],
}


# ---------------------------------------------------------------- 从 spec 反查属性号
# 硬编码「灯就是 2.1、温湿度就是 2.1/2.2」是错的 —— 实测：
#   vchon.sensor_ht.mbs17  温度是 2.1001、湿度是 2.1002（不是 2.1/2.2）
#   xiaomi.remote.mcn002   按键是 2.2「按键类型」、根本没有 2.1
#   lumi.switch.acn032     spec 里没有 2.1
# 所以必须**按属性名去 spec 里找**，找不到就不给这个能力（宁可少给，不能给错的）。

# 属性名匹配的坑：
#   "温度" 会命中 "温度显示单位"（vchon 温湿度计的 5.1026）—— 必须排除
#   "开关" 会命中 "开关次数" 之类统计属性 —— 用精确度打分兜住
_NAME_EXCLUDE = ("单位", "display", "unit", "次数", "历史", "记录", "倒计时", "闹钟", "模式")

# 精确优先表：属性名**完全等于**这些值时直接用（比模糊匹配可靠得多）
_NAME_EXACT: dict[str, tuple[str, ...]] = {
    "presence": ("有人无人",),
    "power": ("开关", "on", "power"),
    "brightness": ("亮度",),
    "temp": ("温度", "溫度"),
    "humidity": ("相对湿度", "湿度"),
    "lux": ("光照度", "光照"),
    "motion": ("移动", "motion"),
    "contact": ("接触状态", "接触"),
    "position": ("当前位置", "开合度"),
    "color_temp": ("色温",),
}

_NAME_HINTS: dict[str, tuple[str, ...]] = {
    "power": ("开关", "on", "power", "switch status"),
    "brightness": ("亮度", "brightness"),
    "temp": ("温度", "溫度", "temperature", "室内温度", "target temperature"),
    "humidity": ("相对湿度", "湿度", "humidity"),
    "lux": ("光照度", "光照", "illuminance", "lux"),
    "presence": ("有人无人", "有人", "存在", "presence", "occupancy"),
    "motion": ("移动", "motion", "按键类型", "按键"),
    "contact": ("接触", "门窗", "contact"),
    "position": ("当前位置", "开合度", "position", "target position"),
    "color_temp": ("色温", "color temperature"),
}


def _find_prop(urn: str, kind: str, *, only_write: bool = False) -> dict[str, Any] | None:
    """在设备 spec 里按中文/英文属性名找目标属性，返回 {siid,piid,format}。"""
    if not urn:
        return None
    try:
        d = spec.get(urn, allow_network=False)
    except Exception:  # noqa: BLE001
        return None
    svcs = d.get("services") or {}
    if not svcs:
        return None
    hints = _NAME_HINTS.get(kind) or ()
    exact = _NAME_EXACT.get(kind) or ()
    # 跳过设备信息(1)/电池(3)/时间(4)/历史(8) 这类服务，它们不是用户想控的东西
    skip_siid = {"1", "3", "4", "6", "7", "8"}

    # 第一轮：属性名**以精确表里的值开头** —— 直接返回，不参与打分。
    # 用前缀而不是完全相等：实测领普 ES2 的属性名是
    #   「有人无人(极客版用无人状态取反判断有人，不用勾选全部有人)」
    # 完全相等匹配不到，模糊匹配又会命中「有人持续时长」（错的）。
    if exact:
        for sid, svc in svcs.items():
            if str(sid) in skip_siid:
                continue
            props = svc.get("props") or {}
            meta = svc.get("prop_meta") or {}
            for pid, pname in props.items():
                nm = str(pname).strip()
                if not any(nm.startswith(e) for e in exact):
                    continue
                m = meta.get(str(pid)) or {}
                acc = m.get("access") or []
                if only_write and acc and "write" not in acc:
                    continue
                return {"siid": int(sid), "piid": int(pid), "name": str(pname),
                        "format": str(m.get("format") or ""), "access": acc}
    best: tuple[int, dict[str, Any]] | None = None
    for sid, svc in svcs.items():
        if str(sid) in skip_siid:
            continue
        props = svc.get("props") or {}
        meta = svc.get("prop_meta") or {}
        for pid, pname in props.items():
            low = str(pname).lower()
            if any(x in low for x in _NAME_EXCLUDE):
                continue
            score = 0
            for i, h in enumerate(hints):
                hl = h.lower()
                if low == hl:
                    score = max(score, 100)          # 完全相等，最可信
                elif hl in low:
                    # 名字越接近 hint 越可信（"温度" 优于 "目标温度范围"）
                    score = max(score, len(hints) - i + max(0, 20 - (len(low) - len(hl))))
            if not score:
                continue
            m = meta.get(str(pid)) or {}
            acc = m.get("access") or []
            if only_write and acc and "write" not in acc:
                continue
            item = {"siid": int(sid), "piid": int(pid), "name": str(pname),
                    "format": str(m.get("format") or ""), "access": acc}
            if best is None or score > best[0]:
                best = (score, item)
    return best[1] if best else None


def _spec_driven_props(dev: dict[str, Any], role: str) -> list[dict[str, Any]]:
    """完全按 spec 推导这台设备能看/能做什么。"""
    urn = str(dev.get("urn") or "")
    out: list[dict[str, Any]] = []

    def add(kind: str, *, action: str | None, state: str | None,
            ptype: str = "number", trigger_only: bool = False, action_only: bool = False,
            value_map: dict[bool, str] | None = None) -> None:
        p = _find_prop(urn, kind)
        if not p:
            return
        fmt = p["format"]
        k = ptype
        if fmt == "bool":
            k = "bool"
        elif fmt in ("uint8", "uint16", "uint32", "int32", "float"):
            k = "number"
        out.append({
            "siid": p["siid"], "piid": p["piid"],
            "kind": k,
            "action": action, "state": state,
            "trigger_only": trigger_only, "action_only": action_only,
            "value_map": value_map or {},
            "src_name": p["name"],
        })

    if role in ("light",):
        add("power", action="开关", state="是否亮着", ptype="bool")
        add("brightness", action="调亮度", state=None, action_only=True)
        add("color_temp", action="调色温", state=None, action_only=True)
    elif role in ("plug", "wall_switch"):
        add("power", action="开关", state="是否通电", ptype="bool")
    elif role == "curtain":
        # 实测 lumi.curtain.aq2 的 spec 里**只有 2.3「当前位置」**，没有布尔开合属性。
        # 所以「打开/关闭」只能靠设位置（0=全关，100=全开），不能硬编一个不存在的布尔位。
        add("position", action="调到指定开合度", state="当前开合度")
        p_pos = _find_prop(urn, "position")
        if p_pos:
            out.append({
                "siid": p_pos["siid"], "piid": p_pos["piid"], "kind": "number",
                "action": "完全打开", "state": None, "trigger_only": False,
                "action_only": False, "value_map": {}, "src_name": p_pos["name"],
                "fixed_value": 100,
            })
            out.append({
                "siid": p_pos["siid"], "piid": p_pos["piid"], "kind": "number",
                "action": "完全关闭", "state": None, "trigger_only": False,
                "action_only": False, "value_map": {}, "src_name": p_pos["name"],
                "fixed_value": 0,
            })
    elif role == "climate":
        add("power", action="开关", state="是否开着", ptype="bool")
        add("temp", action="设置温度", state="当前设定温度", action_only=True)
    elif role == "presence":
        add("presence", action=None, state="有没有人", ptype="bool", trigger_only=True,
            value_map={True: "有人", False: "无人"})
        add("lux", action=None, state="光照强度（lux）", trigger_only=True)
    elif role == "motion":
        add("motion", action=None, state="有没有人移动", ptype="bool", trigger_only=True,
            value_map={True: "检测到移动", False: "没有移动"})
    elif role == "contact":
        add("contact", action=None, state="开还是关", ptype="bool", trigger_only=True,
            value_map={True: "关上", False: "打开"})
    elif role == "illuminance":
        add("lux", action=None, state="光照强度（lux）", trigger_only=True)
    elif role == "sensor":
        add("temp", action=None, state="温度", trigger_only=True)
        add("humidity", action=None, state="湿度", trigger_only=True)
    elif role == "bridge_switch":
        # 8 键桥这类：spec 里每个按键是一个独立 service，直接按 service 展开
        try:
            d = spec.get(urn, allow_network=False)
            for sid, svc in (d.get("services") or {}).items():
                if str(sid) in ("1", "3", "4", "6", "7", "8"):
                    continue
                props = svc.get("props") or {}
                if "1" not in props:
                    continue
                nm = str(svc.get("name") or props.get("1") or f"按键{sid}")
                if "按键" not in nm and "开关" not in nm:
                    continue
                out.append({
                    "siid": int(sid), "piid": 1, "kind": "bool",
                    "action": nm, "state": f"{nm} 是否按下",
                    "trigger_only": False, "action_only": False,
                    "value_map": {True: "按下", False: "松开"}, "src_name": nm,
                })
        except Exception:  # noqa: BLE001
            pass
    return out


def _model_override(model: str) -> list[dict[str, Any]] | None:
    m = str(model or "").lower()
    for prefix, props in _MODEL_PROP_OVERRIDES.items():
        if prefix in m:
            return props
    return None


def device_capabilities(dev: dict[str, Any]) -> dict[str, Any]:
    """给一台设备推导出「能当触发器吗、能当执行器吗、有哪些可选动作」。"""
    role = str(dev.get("role") or "other")
    model = str(dev.get("model") or "")
    facts = device_facts.facts_for(model)
    meta = _ROLE_ACTIONS.get(role) or {"label": role, "props": [], "extra": []}

    props: list[dict[str, Any]] = []
    urn = str(dev.get("urn") or "")
    # 关键：先确认这台设备**有没有 spec**。
    # 没有 spec 就无从知道真实属性号 —— 此时**绝不能按角色猜**（实测会猜出
    # 2.1 这种根本不存在的属性，用户选了以后部署时被网关拒收，或者被校验器拦下，
    # 表现成「这个设备怎么都加不进去」）。
    has_spec = False
    if urn:
        try:
            _d = spec.get(urn, allow_network=False)
            has_spec = bool(_d.get("services"))
        except Exception:  # noqa: BLE001
            has_spec = False

    spec_props = _spec_driven_props(dev, role) if has_spec else []
    override = _model_override(model)
    if spec_props:
        props = spec_props
    elif has_spec:
        # 有 spec 但按角色没找出属性（比如遥控器类），就到此为止，不猜
        props = []
    elif override:
        # 只有在「没有 spec」时才用型号级硬编码（那些是从真机实测来的，可信）
        props = [dict(x) for x in override]
    else:
        props = [dict(x, **{}) for x in meta.get("props") or []]
        # extra 里的只作为「动作」，不能当触发源（比如调亮度不会反向触发）
        for x in meta.get("extra") or []:
            props.append({**x, "action_only": True})

    # 不上报属性的设备：结构上有属性，但永远不会有事件流过来
    unreported = bool(facts.get("unreported"))

    trig = []
    for p in props:
        if p.get("action_only"):
            continue
        if unreported:
            continue
        trig.append({
            "siid": p["siid"], "piid": p["piid"],
            "label": p.get("state") or p.get("action") or f"{p['siid']}.{p['piid']}",
            "kind": p.get("kind", "bool"),
            "value_map": p.get("value_map") or {},
            "options": p.get("options") or [],
        })

    acts = []
    for p in props:
        if p.get("trigger_only"):
            continue
        if p.get("action") is None:
            continue
        item = {
            "siid": p["siid"], "piid": p["piid"],
            "label": p.get("action"),
            "kind": p.get("kind", "bool"),
            "value_map": p.get("value_map") or {},
            "options": p.get("options") or [],
        }
        # ⚠️ fixed_value 必须透传。窗帘「完全打开/完全关闭」没有可填的值，
        # 全靠 fixed_value（100 / 0）。早期这里漏了它，前端就渲染成默认值 0 的输入框，
        # 用户选「完全打开」实际下发 0 —— 窗帘全关。反向操作，最坏的那种 bug。
        if p.get("fixed_value") is not None:
            item["fixed_value"] = p["fixed_value"]
        acts.append(item)

    return {
        "did": dev.get("did"),
        "name": dev.get("name"),
        "room": dev.get("room_name"),
        "role": role,
        "has_spec": has_spec,
        "role_label": meta.get("label") or facts.get("label") or role,
        "online": bool(dev.get("online")),
        "in_gateway": bool(dev.get("in_gateway")),
        "triggerable": bool(trig),
        "actionable": bool(acts),
        "triggers": trig,
        "actions": acts,
        "unreported": unreported,
        "battery": bool(facts.get("battery")),
        "note": ("这台设备不向中枢上报状态，只能用它的动作、不能当触发条件"
                 if unreported else ""),
    }


def build_catalog(profile: dict[str, Any], include_other: bool = False) -> dict[str, Any]:
    """把整个家庭的设备整理成「可触发」和「可执行」两个清单，给前端选。"""
    trig_devices: list[dict[str, Any]] = []
    act_devices: list[dict[str, Any]] = []
    for d in profile.get("devices") or []:
        caps = device_capabilities(d)
        if not caps["in_gateway"]:
            continue  # 只在云端的设备，本地极客版碰不到
        if caps["triggerable"]:
            trig_devices.append(caps)
        if caps["actionable"]:
            act_devices.append(caps)

    # 特殊触发源：定时 / 变量 / 地理位置（不是设备）
    virtual_triggers = [
        {"kind": "schedule", "label": "定时（每天几点）"},
        {"kind": "var_change", "label": "中枢变量发生变化"},
        {"kind": "geofence", "label": "手机离开/回到家（云端）"},
    ]
    return {
        "trigger_devices": trig_devices,
        "action_devices": act_devices,
        "virtual_triggers": virtual_triggers,
    }
