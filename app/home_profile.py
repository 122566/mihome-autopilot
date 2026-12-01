"""家庭设备画像与千人千面校准引擎。"""
from __future__ import annotations

import re
import time
from typing import Any

from . import store

# 常见型号与关键词归类规则（通用型，不含任何特定家庭硬编码）
#
# ⚠️ hub 必须排在 climate 之后判定，且名称关键词要收紧。
# 实测：名为「VRF中央空调控制器」（model `qdhkl.gateway.b19`）的设备，
# 因为 model 里含 `.gateway.` 且名称含「网关/控制器」被误判成 hub，
# 于是 PlacementPlanner 认为家里有中枢（其实真正的 hub 可能是另一个），
# dual_bridged 还会把虚拟事件下发到空调控制器上 —— 桥接永久失联。
# 现在：只有 model 明确是中枢/多模网关、或名称含「中枢」「多模网关」才算 hub。
_HUB_MODELS = ("xiaomi.gateway.hub", "lumi.gateway.mgl", "lumi.gateway.mcn", "lumi.gateway.acn",
               "xiaomi.gateway.mcn", ".gateway.hub")
_HUB_NAMES = ("中枢网关", "多模网关", "中枢")

_ROLE_RULES: list[tuple[str, tuple[str, ...], tuple[str, ...]]] = [
    ("bridge_switch", (".sw8a", "mijia.bridge", "virtual.switch"), ("米极桥", "虚拟开关", "8键")),
    ("presence", ("sensor_occupy", "occupy", "presence", "radar"), ("人在", "存在传感器", "毫米波")),
    ("motion", ("sensor_motion", "motion"), ("人体", "移动传感器")),
    ("illuminance", ("illumination", "lux"), ("光照", "亮度传感器")),
    ("contact", ("magnet", "sensor_magnet"), ("门窗",)),
    # climate 放在 hub 之前：空调网关/温控器优先当 climate
    ("climate", ("aircondition", "air-conditioner", "heater", "humidifier", "airpurifier",
                 "dmaker.fan", "zhimi.fan", "ven_fan", "cfan"), ("空调", "取暖器", "风扇", "加湿器", "净化器", "凉霸", "浴霸")),
    ("curtain", ("curtain",), ("窗帘",)),
    ("speaker", ("wifispeaker", "speaker", "lx04", "oh2p", "lx06", "x08c", "l05c"), ("小爱", "音箱")),
    ("wall_switch", (".switch.", "remote."), ("开关", "面板")),
    ("light", (".light.", "yeelink.light", "philips.light", "nvc.light", "lemesh.light",
               "dreame.light", "zhuow.light", "leishi.light"), ("灯", "吸顶灯", "筒灯", "灯带", "台灯", "挂灯")),
    ("plug", (".plug.",), ("插座", "插排", "一转二", "一转六")),
    ("sensor", ("sensor_ht", "thermometer"), ("温湿度",)),
]


def classify_device(dev: dict[str, Any]) -> str:
    model = str(dev.get("model") or "").lower()
    urn = str(dev.get("urn") or "").lower()
    name = str(dev.get("name") or "")

    # hub 单独判、且只认真正的网关型号/名称（放在最前，避免被 climate 抢走中枢）
    if any(k in model for k in _HUB_MODELS) or any(k in name for k in _HUB_NAMES):
        return "hub"

    for role, model_keys, name_keys in _ROLE_RULES:
        if any(k in model or k in urn for k in model_keys):
            return role
        if any(k in name for k in name_keys):
            return role
    if ":light:" in urn:
        return "light"
    if ":switch:" in urn:
        return "wall_switch"
    if ":air-conditioner:" in urn:
        return "climate"
    if ":curtain:" in urn:
        return "curtain"
    if ":speaker:" in urn:
        return "speaker"
    return "other"


# 各角色在不同型号上的真实属性号差异极大，光靠「默认 2.1」必错。
# 下面这张表是从真机 Spec 里对出来的（领普/子擎这类人在传感器尤其不同：
# 有的是 2.1，有的根本没有 piid=1，而是 1078「有人无人」+1079「无人持续时长」）。
# 命中不到的型号会在编译时被 validator 的 Spec 校验拦下并提示，不会静默写错。
_ROLE_HINT_OVERRIDES: dict[str, dict[str, Any]] = {
    # 领普人在传感器 ES2/ES3/ES5（linp.sensor_occupy.*）
    "linp.sensor_occupy": {
        "presence_siid": 2, "presence_piid": 1078,
        "no_person_duration_siid": 2, "no_person_duration_piid": 1079,
        "lux_siid": 2, "lux_piid": 1005,
    },
    # 子擎存在传感器 Loong（izq.sensor_occupy.*）
    "izq.sensor_occupy": {"presence_siid": 2, "presence_piid": 1},
    # AInice 电子围栏存在传感器
    "ainice.sensor_occupy": {"presence_siid": 2, "presence_piid": 1},
}


def _default_spec_hints(role: str, model: str, urn: str) -> dict[str, Any]:
    """为常见角色提供默认 siid/piid 提示，编译时会结合实际 Spec 与校准覆盖。"""
    m = str(model or "").lower()
    for prefix, hints in _ROLE_HINT_OVERRIDES.items():
        if prefix in m:
            base = {
                "light": {"power_siid": 2, "power_piid": 1},
                "plug": {"power_siid": 2, "power_piid": 1},
            }.get(role, {})
            return {**base, **hints}

    if role in ("light", "plug"):
        return {"power_siid": 2, "power_piid": 1}
    if role == "wall_switch":
        return {"power_siid": 2, "power_piid": 1}
    if role == "climate":
        return {"power_siid": 2, "power_piid": 1, "temp_siid": 2, "temp_piid": 4}
    if role == "curtain":
        return {"control_siid": 2, "control_piid": 1, "pos_siid": 2, "pos_piid": 2}
    if role == "presence":
        return {"presence_siid": 2, "presence_piid": 1, "lux_siid": 2, "lux_piid": 2}
    if role == "motion":
        return {"motion_siid": 2, "motion_eiid": 1, "lux_siid": 2, "lux_piid": 2}
    if role == "contact":
        return {"contact_siid": 2, "contact_piid": 1}
    if role == "bridge_switch":
        return {"channels": [{"siid": 2, "piid": 1}, {"siid": 3, "piid": 1}, {"siid": 4, "piid": 1}]}
    return {}


def build_home_profile(
    *,
    home_id: str,
    home_name: str,
    gateway_devices: dict[str, dict[str, Any]] | None = None,
    cloud_devices: list[dict[str, Any]] | None = None,
    calibrations: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """融合中枢本地设备与米家云端设备，生成家庭画像与歧义校准清单。"""
    gw_map = gateway_devices or {}
    cloud_map = {str(d.get("did")): d for d in (cloud_devices or []) if d.get("did")}
    cals = calibrations if calibrations is not None else store.get_calibrations()

    all_dids = sorted(set(gw_map.keys()) | set(cloud_map.keys()))
    devices: list[dict[str, Any]] = []
    rooms: dict[str, list[str]] = {}
    hubs: list[dict[str, Any]] = []
    bridge_switches: list[dict[str, Any]] = []
    calibration_questions: list[dict[str, Any]] = []

    for did in all_dids:
        g = gw_map.get(did) or {}
        c = cloud_map.get(did) or {}
        name = str(g.get("name") or c.get("name") or did)
        model = str(g.get("model") or c.get("model") or "")
        urn = str(g.get("urn") or c.get("spec_type") or "")
        room_name = str(g.get("roomName") or c.get("room_name") or "未分配房间")
        room_id = str(g.get("roomId") or c.get("room_id") or "")
        online = bool(g.get("online")) if did in gw_map else bool(c.get("isOnline"))
        in_gateway = did in gw_map
        in_cloud = did in cloud_map

        role = classify_device({"name": name, "model": model, "urn": urn})
        cal = cals.get(did) or {}
        if cal.get("role"):
            role = str(cal["role"])

        item = {
            "did": did,
            "name": name,
            "model": model,
            "urn": urn,
            "room_name": room_name,
            "room_id": room_id,
            "role": role,
            "online": online,
            "in_gateway": in_gateway,
            "in_cloud": in_cloud,
            "localip": str(c.get("localip") or ""),
            "spec_hints": {**_default_spec_hints(role, model, urn), **(cal.get("spec_hints") or {})},
            "calibration": cal,
        }
        devices.append(item)
        rooms.setdefault(room_name, []).append(did)
        if role == "hub":
            hubs.append(item)
        if role == "bridge_switch":
            bridge_switches.append(item)

        # 识别需要小白简单确认的设备歧义（未校准过的才提示）
        if role == "wall_switch" and not cal.get("switch_mode"):
            calibration_questions.append({
                "did": did,
                "device_name": name,
                "room_name": room_name,
                "question": f"「{name}」是直接控制普通灯具通断，还是已转成无线开关配合智能灯使用？",
                "field": "switch_mode",
                "options": [
                    {"value": "wired_light", "label": "控制普通灯具（开关本身即灯）"},
                    {"value": "wireless_smart_light", "label": "已转无线模式（仅作按键触发）"},
                ],
            })
        elif role == "presence" and not cal.get("mount_scene"):
            calibration_questions.append({
                "did": did,
                "device_name": name,
                "room_name": room_name,
                "question": f"「{name}」所在区域的典型停留特征是？",
                "field": "mount_scene",
                "options": [
                    {"value": "living_work", "label": "客厅/书房等久坐区（建议较长防误关延时）"},
                    {"value": "bath_corridor", "label": "卫生间/走廊等短暂停留区"},
                    {"value": "bedroom", "label": "卧室睡眠区（夜间需防误触发）"},
                ],
            })

    profile = {
        "home_id": str(home_id),
        "home_name": str(home_name or "我的家"),
        "scanned_at": int(time.time()),
        "device_count": len(devices),
        "room_count": len(rooms),
        "hubs": hubs,
        "bridge_switches": bridge_switches,
        "rooms": rooms,
        "devices": devices,
        "calibration_questions": calibration_questions,
    }
    store.save_home_profile(str(home_id), str(home_name or "我的家"), profile)
    return profile


def find_device(profile: dict[str, Any], did_or_name: str) -> dict[str, Any] | None:
    """按 did 或名字找设备（分层解析，精确优先）。

    分层顺序：did 全等 → 名称全等 → 「房间·名称」全等 → 前缀 → 子串。
    子串层若命中多台，**宁可返回 None 也不猜** —— 真实踩过的坑：
    「客厅灯」同时命中「客厅灯」和「客厅灯开关」，返回第一台就答反了。
    调用方拿到 None 时会提示用户说清楚，比默默读错设备安全得多。
    """
    ref = str(did_or_name or "").strip()
    if not ref:
        return None
    devs = profile.get("devices") or []

    for d in devs:
        if str(d.get("did")) == ref:
            return d
    for d in devs:
        if str(d.get("name") or "") == ref:
            return d
    for d in devs:
        room = str(d.get("room_name") or "")
        if room and f"{room}·{d.get('name')}" == ref:
            return d
    for d in devs:
        if str(d.get("name") or "").startswith(ref):
            return d

    hits = [d for d in devs if ref in str(d.get("name") or "")]
    if len(hits) == 1:
        return hits[0]
    if len(hits) > 1:
        # 歧义：不猜。调用方应把候选反问给用户。
        return None
    return None


def find_device_candidates(profile: dict[str, Any], did_or_name: str) -> list[dict[str, Any]]:
    """列出所有可能的匹配，用于「你说的是哪一个？」的澄清。"""
    ref = str(did_or_name or "").strip()
    if not ref:
        return []
    devs = profile.get("devices") or []
    return [d for d in devs if ref in str(d.get("name") or "") or str(d.get("did")) == ref]


def compact_prompt_context(
    profile: dict[str, Any],
    *,
    max_devices: int = 80,
    focus_text: str = "",
) -> str:
    """将家庭画像压缩为低 token、高信噪比的结构化提示词上下文。

    ⚠️ 截断必须「按重要性」而不是「按数组顺序」，并且要**如实告诉 AI 截掉了多少**。

    踩过的坑：家里 185 台设备，旧实现直接 `devices[:80]`。
    「小米书房无线开关（双开）」排在第 156 位，AI 根本看不到它，
    于是回答「没有名为双开版无线开关的设备」—— 不是没这台设备，是 AI 没看见。
    而且它不知道自己没看见，所以不会说「我看不全」，只会笃定地说「没有」。

    更糟的是：被截掉的 105 台里有 15 个开关/遥控器，全是**能做触发源**的，
    恰恰是用户最常拿来编自动化的那类设备。
    """
    devs = profile.get("devices") or []
    total = len(devs)

    # 排序：能被用作触发/执行的设备优先，纯传感器/摄像头这类靠后。
    # 这里不查 TCA（那是网络调用），只按 role 给一个粗排 —— 目的是别让
    # 「开关、遥控器、灯」这类主角被一堆传感器挤出去。
    _PRIORITY = {
        "wall_switch": 0, "remote": 0, "bridge_switch": 0,
        "light": 1, "plug": 1, "curtain": 1,
        "climate": 2, "speaker": 2,
        "presence": 3, "motion": 3, "contact": 3, "illuminance": 3,
        "sensor": 4, "other": 5,
    }
    # 若给了用户意图文本，把文本中明确提到的房间/设备排到最前面，防止被截断丢掉
    focus = (focus_text or "").strip().lower()
    matched_rooms: set[str] = set()
    if focus:
        for r in profile.get("rooms") or []:
            rname = str(r.get("name") if isinstance(r, dict) else r or "").strip()
            if rname and rname.lower() in focus:
                matched_rooms.add(rname)
        for d in devs:
            rname = str(d.get("room_name") or "").strip()
            if rname and rname.lower() in focus:
                matched_rooms.add(rname)

    def _focus_rank(d: dict[str, Any]) -> int:
        if not focus:
            return 2
        dname = str(d.get("name") or "").strip().lower()
        rname = str(d.get("room_name") or "").strip()
        if dname and (dname in focus or any(tok in dname for tok in focus.split() if len(tok) >= 2)):
            return 0
        if rname and rname in matched_rooms:
            return 1
        return 2

    # 在线优先、双端可达优先，但**不能**因此把离线设备整批挤掉
    # （离线设备也可能是用户要配的触发源，只是暂时没通电）。
    ordered = sorted(
        enumerate(devs),
        key=lambda pair: (
            _focus_rank(pair[1]),
            _PRIORITY.get(str(pair[1].get("role") or "other"), 5),
            0 if pair[1].get("online") else 1,
            pair[0],   # 同优先级保持原顺序，结果稳定可复现
        ),
    )
    shown = [d for _, d in ordered[:max_devices]]
    hidden = total - len(shown)

    lines = [
        f"家庭：{profile.get('home_name', '未命名')} (home_id={profile.get('home_id', '')})",
        f"设备总数：{profile.get('device_count', total)}，房间数：{profile.get('room_count', 0)}",
    ]
    if hidden > 0:
        # 必须显式说清楚。否则 AI 会把「我没看到」说成「不存在」。
        lines.append(
            f"⚠️ 下面只列出 {len(shown)} 台（按「开关/遥控器 > 灯/插座/窗帘 > 空调/音箱 > "
            f"传感器」的优先级挑的），**另有 {hidden} 台没列出来**。"
            f"如果用户提到的设备不在列表里，不要断言「没有这台设备」，"
            f"应当先用设备查询工具（按名字模糊搜）确认，或请用户说得更具体。"
        )
    lines.append("可用设备列表（格式：did | 名称 | 房间 | 角色 | 接入侧 | 在线）：")
    for d in shown:
        side = "双端" if (d.get("in_gateway") and d.get("in_cloud")) else ("中枢" if d.get("in_gateway") else "仅云端")
        cal = d.get("calibration") or {}
        cal_note = f" [校准:{','.join(f'{k}={v}' for k, v in cal.items() if k != 'spec_hints')}]" if cal else ""
        lines.append(
            f"- {d['did']} | {d['name']} | {d.get('room_name', '')} | {d['role']} | {side} | "
            f"{'在线' if d.get('online') else '离线'}{cal_note}"
        )
    return "\n".join(lines)
