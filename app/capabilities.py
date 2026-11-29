"""把「设备 + 角色 + MIoT 属性」翻译成普通人能选的动作清单。

# 为什么需要这一层

免 AI 的「可视化编排」如果直接暴露 `siid/piid`，对普通用户就是天书 ——
他能看懂「客厅主灯」，但看不懂 `2.1 = false`。之前那个表单就是这个毛病：
让用户自己填属性号，等于把最不该给人的东西给了人。

这里的做法：按**设备角色**推导出人类语言的动作与状态。

    设备：客厅主灯（light）
      ├─ 状态：开着 / 关着            ← 可用于「触发」和「附加条件」
      └─ 动作：打开 / 关闭 / 调亮度    ← 只用于「执行动作」

然后前端只需要渲染「选设备 → 选动作 → 选值」三步，不需要任何属性号。

推导规则不靠猜：每个角色都有明确的主属性（见 _ROLE_ACTIONS），
再加上 MIoT spec 里能查到名字的属性做补充（亮度、色温、位置等）。
"""
from __future__ import annotations

import json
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

    # 第零轮：按 MIoT 属性的**语义 type** 找，这是唯一不会歧义的办法。
    #
    # 实测 `xiaomi.switch.2wpro1` 有两个服务都叫「开关」：
    #   service 2  prop 1  type=property:on      ← 真正的开关（米家场景用的就是 2.1）
    #   service 5  prop 1  type=...:light        ← 指示灯
    # 按中文名匹配会先撞上 5.1，于是「开关」被当成 5.1 —— 用户选完部署被云端拒。
    _TYPE_HINT = {
        "power": "property:on",
        "brightness": "property:brightness",
        "color_temp": "property:color-temperature",
        "position": "property:current-position",
        "target_position": "property:target-position",
        "temperature": "property:temperature",
        "target_temperature": "property:target-temperature",
        "mode": "property:mode",
        "fan_level": "property:fan-level",
        "humidity": "property:relative-humidity",
        "pm2_5": "property:pm2.5-density",
        "illumination": "property:illumination",
    }
    want_type = _TYPE_HINT.get(kind)
    if want_type:
        for sid, svc in svcs.items():
            if str(sid) in skip_siid:
                continue
            props = svc.get("props") or {}
            meta = svc.get("prop_meta") or {}
            for pid, pname in props.items():
                m = meta.get(str(pid)) or {}
                ptype = str(m.get("type") or "")
                if want_type not in ptype:
                    continue
                acc = m.get("access") or []
                if only_write and acc and "write" not in acc:
                    continue
                return {"siid": int(sid), "piid": int(pid), "name": str(pname),
                        "format": str(m.get("format") or ""), "access": acc}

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

    # 兜底：上面按角色什么都没推导出来时，看看是不是「按键类」设备。
    #
    # ⚠️ 这段必须放在 if/elif 链**外面**、return 之前，不能写成 `else`。
    # 遥控器（`xiaomi.remote.mcn002`，书房无线开关双开）在 profile 里 role 是
    # `wall_switch`，会命中上面的 `elif role in ("plug","wall_switch")` 分支 ——
    # 那个分支走 `add("power")`，找不到 `property:on` 就 return 了，根本到不了 else。
    # 结果 triggers/actions 全空，界面上表现为「设备列表里没有这台设备」。
    #
    # 按键是 **event** 不是 prop，所以从 spec 的 events 里展开。
    # 一个 event 可能有多个语义（同一 2.1012 靠 value.sub_props 区分左右键），
    # 这部分只能由 TCA 补全，这里先给出「有这个按键」的粗粒度条目。
    if not out:
        out.extend(_event_props(dev))
    return out


def _event_props(dev: dict[str, Any]) -> list[dict[str, Any]]:
    """从 spec 的 events 里展开按键（遥控器、场景开关这类）。"""
    urn = str(dev.get("urn") or "")
    if not urn:
        return []
    try:
        d = spec.get(urn, allow_network=False)
    except Exception:  # noqa: BLE001
        return []

    out: list[dict[str, Any]] = []
    for sid, svc in (d.get("services") or {}).items():
        if not str(sid).isdigit():
            continue
        events = svc.get("events") or {}
        for eid, ename in events.items():
            if not str(eid).isdigit():
                continue
            nm = str(ename or f"事件{eid}")
            out.append({
                "siid": int(sid), "piid": int(eid), "kind": "event",
                # 按键只能当触发源，不能当执行器
                "action": None, "state": nm,
                "trigger_only": True, "action_only": False,
                "value_map": {}, "src_name": nm,
            })
    return out


def _model_override(model: str) -> list[dict[str, Any]] | None:
    m = str(model or "").lower()
    for prefix, props in _MODEL_PROP_OVERRIDES.items():
        if prefix in m:
            return props
    return None


def _all_spec_props(dev: dict[str, Any]) -> set[tuple[int, int]]:
    """这台设备 spec 里的**全部**属性坐标（不看角色、不过滤）。"""
    urn = str(dev.get("urn") or "")
    if not urn:
        return set()
    try:
        d = spec.get(urn, allow_network=False)
    except Exception:  # noqa: BLE001
        return set()
    out: set[tuple[int, int]] = set()
    for sid, svc in (d.get("services") or {}).items():
        if not str(sid).isdigit():
            continue
        for pid in (svc.get("props") or {}):
            if str(pid).isdigit():
                out.add((int(sid), int(pid)))
    return out


def _tca_props(model: str, kind: str) -> list[dict[str, Any]] | None:
    """直接从米家 TCA 表里读出这个型号能当 kind 的属性清单。

    返回 None 表示这个型号查不到 TCA（调用方回退到 spec 推导）。
    返回 [] 表示查到了但米家不支持这种用法。

    为什么以 TCA 为准而不是 spec：spec 只描述设备**有什么属性**，
    不描述**米家场景开放哪些**。`xiaomi.switch.2wpro1` 的 spec 里
    service 2 和 service 5 各有一个叫「开关」的 `property:on`（主开关 vs 指示灯），
    按 spec 猜会挑错，而 TCA 明确写着米家用的是 2.1。
    """
    try:
        from . import mihome_scene_ids

        models = mihome_scene_ids._models()
    except Exception:  # noqa: BLE001
        return None
    entry = models.get(str(model))
    if entry is None:
        return None

    out: list[dict[str, Any]] = []
    if kind == "trigger":
        # ⚠️ 去重必须带上 value，不能只看 (siid, piid)。
        #
        # 遥控器（`xiaomi.remote.mcn002`）的 7 个按键事件全挂在 `2.1012/2.1013/2.1014`
        # 这三个坐标上，靠 `value.sub_props.attr[0].value` 区分左右键：
        #   2.1012 + attr[2.2]=0 → 单击左键
        #   2.1012 + attr[2.2]=1 → 单击右键   ← 只看坐标会被当成重复删掉
        # 第一次实现只按坐标去重，7 条被压成 3 条，右键全丢。
        seen: set[str] = set()
        for it in entry.get("launch") or []:
            key = mihome_scene_ids._norm_key(str(it.get("key") or ""), str(model))
            head, _, tail = key.partition(".")
            parts = tail.split(".")
            if len(parts) < 2 or not parts[0].isdigit() or not parts[1].isdigit():
                continue
            siid, piid = int(parts[0]), int(parts[1])
            val = it.get("value")
            # 坐标 + 值 一起做键，同一个坐标上的不同按键才是不同条目
            sig = json.dumps([siid, piid, val], ensure_ascii=False, sort_keys=True)
            if sig in seen:
                continue
            seen.add(sig)

            # sub_props 型的值（遥控器按键）：同一个坐标靠它区分左右键，
            # 所以「触发时要原样带回去的值」必须留着，见下面的 value 字段。
            out.append({
                "siid": siid,
                "piid": piid,
                # 米家的文案就是用户看得懂的那句（「单击左键」「单击右键」）
                "label": str(it.get("name") or key),
                # 事件型（遥控器按键）没有「值」可填，前端要渲染成「按下即触发」
                "kind": "event" if head == "event" else (
                    "bool" if isinstance(val, bool) else (
                        "number" if isinstance(val, (int, float)) else "string"
                    )
                ),
                "value_map": {},
                "options": [],
                "is_event": head == "event",
                # 触发时要原样带回去的那个值（遥控器靠它区分左右键）
                "value": val,
                "value_type": int(it.get("value_type") or 0),
                "sc_id": int(it["sc_id"]) if it.get("sc_id") else None,
            })
        return out

    for it in entry.get("action_list") or []:
        pl = it.get("payload") or {}
        cmd = mihome_scene_ids._norm_command(pl.get("command"), str(model))
        val = pl.get("value")
        # 只收「设某个属性」和「开关」这两类；toggle/set_scene 这种没坐标的跳过
        if isinstance(val, list) and val and isinstance(val[0], dict):
            first = val[0]
            if first.get("siid") is None or first.get("piid") is None:
                continue
            out.append({
                "siid": int(first["siid"]),
                "piid": int(first["piid"]),
                "label": str(it.get("name") or cmd),
                "kind": "bool" if isinstance(first.get("value"), bool) else "number",
                "value_map": {},
                "options": [],
            })
        elif cmd == "set_power" and (isinstance(val, str) or isinstance(val, bool)
                                     or (isinstance(val, list) and val and isinstance(val[0], str))):
            out.append({
                "siid": 2,
                "piid": 1,
                "label": str(it.get("name") or "开关"),
                "kind": "bool",
                "value_map": {},
                "options": [],
            })
    # 同一坐标只留第一条
    dedup: list[dict[str, Any]] = []
    seen2: set[tuple[int, int]] = set()
    for it in out:
        k = (it["siid"], it["piid"])
        if k in seen2:
            continue
        seen2.add(k)
        dedup.append(it)
    return dedup


def _tca_allows(model: str, kind: str, siid: int, piid: int) -> bool | None:
    """米家云端 TCA 表里，这个型号的这个属性能不能当 kind（trigger/action）。

    返回 None 表示「查不到这个型号的 TCA」—— 调用方决定怎么处理。
    返回 True/False 表示米家明确支持/不支持。

    为什么要这个：MIoT spec 列的是**设备全部属性**，但米家场景只开放其中一部分。
    比如 `xiaomi.switch.2wpro1` 的 spec 里有 5.1，可 TCA 里只有 2.1 和 3.x 事件。
    界面照着 spec 列出来，用户选 5.1 就会在部署时被云端拒 —— 这正是用户截图报的错。
    """
    try:
        from . import mihome_scene_ids

        models = mihome_scene_ids._models()
    except Exception:  # noqa: BLE001
        return None
    entry = models.get(str(model))
    if entry is None:
        return None

    if kind == "trigger":
        for it in entry.get("launch") or []:
            key = mihome_scene_ids._norm_key(str(it.get("key") or ""), str(model))
            if key == f"prop.{siid}.{piid}" or key == f"event.{siid}.{piid}":
                return True
        return False

    for it in entry.get("action_list") or []:
        val = (it.get("payload") or {}).get("value")
        if isinstance(val, list) and val and isinstance(val[0], dict):
            first = val[0]
            if first.get("siid") is None or first.get("piid") is None:
                continue
            if int(first["siid"]) == int(siid) and int(first["piid"]) == int(piid):
                return True
    # set_power 系：value 里没有坐标，按约定算在 2.1
    if (int(siid), int(piid)) == (2, 1):
        for it in entry.get("action_list") or []:
            cmd = mihome_scene_ids._norm_command(
                (it.get("payload") or {}).get("command"), str(model)
            )
            if cmd == "set_power":
                return True
    return False


def device_capabilities(
    dev: dict[str, Any], *, placement: str = ""
) -> dict[str, Any]:
    """给一台设备推导出「能当触发器吗、能当执行器吗、有哪些可选动作」。

    `placement` 为 `mihome_only` 时，会按米家 TCA 表**过滤掉云端不支持的属性**，
    避免用户选到「spec 里有、米家场景不认」的属性后在部署阶段失败。
    """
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

    # 米家模式下按云端 TCA 过滤：spec 里有但米家场景不开放的属性要剔掉，
    # 否则用户选完会在部署时被云端拒（`scene trigger value invalid` 之类）。
    cloud_mode = str(placement or "").strip() in ("mihome_only", "both")
    dropped: list[str] = []

    # 米家模式下**以 TCA 为准**：它直接告诉我们「这个型号米家开放了哪些条件和动作」，
    # 比从 spec 猜准得多（spec 分不清主开关和指示灯，两者都叫「开关」）。
    if cloud_mode:
        tca_trig = _tca_props(model, "trigger")
        tca_acts = _tca_props(model, "action")
        if tca_trig is not None or tca_acts is not None:
            # dropped = spec 里有、但米家场景没开放的属性。
            # ⚠️ 必须拿 **spec 全集** 比，不能用 props —— props 是按角色推导的
            # 子集，拿它比会把「米家支持但角色推导没覆盖」的属性也算成被剔除
            # （第一次写就这么错了，界面显示「不支持 2.1」，而 2.1 恰恰是支持的）。
            spec_all = _all_spec_props(dev)
            tca_keys = {
                (it["siid"], it["piid"]) for it in (tca_trig or []) + (tca_acts or [])
            }
            # ⚠️ 纯事件设备（遥控器）不报 dropped。
            #
            # 遥控器的场景能力全在 spec 的 **events** 里（1012/1013/1014），
            # 而 `_all_spec_props` 只收 props。拿 props 去减 events 必然把
            # 「设备信息 1.x / 按键类型 2.2 / 电量 3.1003」全算成「被剔除」，
            # 界面上给这台设备挂一个「（能力受限）」的牌子 —— 纯属噪音。
            # 这类设备的 prop 本来就不该出现在场景能力里。
            only_events = bool(tca_trig) and all(
                str(it.get("kind") or "") == "event" for it in tca_trig
            ) and not tca_acts
            dropped = [] if only_events else [
                f"{siid}.{piid}"
                for (siid, piid) in sorted(spec_all - tca_keys)
            ]

            def _mk(items: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
                return [
                    {k: v for k, v in it.items() if k != "is_event"}
                    for it in (items or [])
                ]

            return {
                "did": dev.get("did"),
                "name": dev.get("name"),
                "room": dev.get("room_name"),
                "role": role,
                "has_spec": has_spec,
                "role_label": meta.get("label") or facts.get("label") or role,
                "online": bool(dev.get("online")),
                "in_gateway": bool(dev.get("in_gateway")),
                "in_cloud": bool(dev.get("in_cloud", True)),
                "triggerable": bool(tca_trig),
                "actionable": bool(tca_acts),
                "triggers": _mk(tca_trig),
                "actions": _mk(tca_acts),
                "unreported": unreported,
                "battery": bool(facts.get("battery")),
                "dropped_by_cloud": dropped,
                "source": "tca",
                "note": (
                    f"这台设备有 {len(dropped)} 个属性米家场景用不了，已从列表里隐藏"
                    if dropped else ""
                ),
            }

    trig = []
    for p in props:
        if p.get("action_only"):
            continue
        if unreported:
            continue
        if cloud_mode:
            ok = _tca_allows(model, "trigger", p["siid"], p["piid"])
            if ok is False:
                dropped.append(f"触发 {p['siid']}.{p['piid']}")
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
        if cloud_mode:
            ok = _tca_allows(model, "action", p["siid"], p["piid"])
            if ok is False:
                dropped.append(f"动作 {p['siid']}.{p['piid']}")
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
        # 米家云端可达。profile 里已经有这个字段（扫描时算好的），
        # 老数据可能没有，按「可达」处理 —— 米家 App 里能看到的设备基本都能控。
        "in_cloud": bool(dev.get("in_cloud", True)),
        "triggerable": bool(trig),
        "actionable": bool(acts),
        "triggers": trig,
        "actions": acts,
        "unreported": unreported,
        "battery": bool(facts.get("battery")),
        # 米家模式下被 TCA 剔掉的属性（给前端解释「为什么少了几个选项」）
        "dropped_by_cloud": dropped,
        "note": (
            "这台设备不向中枢上报状态，只能用它的动作、不能当触发条件"
            if unreported
            else (
                f"米家场景不支持这台设备的 {'、'.join(dropped)}，已从列表里隐藏"
                if dropped
                else ""
            )
        ),
    }


def build_catalog(
    profile: dict[str, Any],
    include_other: bool = False,
    placement: str = "gateway_only",
) -> dict[str, Any]:
    """把整个家庭的设备整理成「可触发」和「可执行」两个清单，给前端选。

    ⚠️ `placement` 决定能看见哪些设备，这是**用户明确要求**的行为：

    - `gateway_only`：只列**中枢网关能探测到**的设备（`in_gateway`）。
      本地极客版碰不到纯云端设备，列出来只会让用户选完发现部署不了。
    - `mihome_only`：只列**米家云端能控制**的设备。
      米家场景走云端，能用的动作是 `set_prop` / `tts` / `push`。
      中枢变量、本地瞬时触发这些米家没有，对应的「特殊触发源」也不列。
    - `auto`：两者并集（AI 自己决策时才需要看全量）。

    以前这里**硬编码**只保留 `in_gateway`，导致「只用米家自动化」模式下
    设备列表和中枢模式一模一样 —— 用户选不到纯云端设备。
    """
    want = str(placement or "gateway_only").strip()
    if want == "auto":
        want = "both"

    trig_devices: list[dict[str, Any]] = []
    act_devices: list[dict[str, Any]] = []

    for d in profile.get("devices") or []:
        caps = device_capabilities(d, placement=want)
        in_gw = bool(caps["in_gateway"])
        in_cloud = bool(caps.get("in_cloud", True))   # 米家云端基本都能控，默认 True

        if want == "gateway_only" and not in_gw:
            continue      # 本地极客版碰不到
        if want == "mihome_only" and not in_cloud:
            continue

        # 云端模式下没有「设备不上报状态所以不能当触发」这回事：
        # 米家场景的触发是云端订阅，能上报就能触发。只有本地模式才需要这个限制。
        can_trigger = bool(caps["triggerable"])
        if want == "mihome_only" and caps.get("unreported"):
            can_trigger = bool(caps["triggers"])

        if can_trigger:
            trig_devices.append(caps)
        if caps["actionable"]:
            act_devices.append(caps)

    # 特殊触发源：不是设备，各模式的可用性不同。
    virtual_triggers: list[dict[str, Any]] = []
    if want in ("gateway_only", "both"):
        virtual_triggers += [
            {"kind": "schedule", "label": "定时（每天几点）"},
            {"kind": "var_change", "label": "中枢变量发生变化"},
        ]
    if want in ("mihome_only", "both"):
        virtual_triggers += [
            {"kind": "schedule", "label": "定时（每天几点）"},
            {"kind": "geofence", "label": "手机离开/回到家（云端）"},
        ]
    # 去重（schedule 两种模式都支持）
    seen: set[str] = set()
    uniq_vt: list[dict[str, Any]] = []
    for v in virtual_triggers:
        if v["kind"] in seen:
            continue
        seen.add(v["kind"])
        uniq_vt.append(v)

    return {
        "placement": want,
        "trigger_devices": trig_devices,
        "action_devices": act_devices,
        "virtual_triggers": uniq_vt,
    }
