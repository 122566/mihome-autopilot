"""通用可组合自动化规则 IR（替代固定模板，支持任意数量传感器/条件/动作组合）。"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


SPEC_SCHEMA_DOC = {
    "trigger_kinds": {
        "device_prop": {"label": "设备属性变化", "fields": ["did", "siid", "piid", "operator", "value", "last_sec"]},
        "device_event": {"label": "设备事件（如按键/移动）", "fields": ["did", "siid", "eiid"]},
        "schedule": {"label": "定时", "fields": ["time_hhmm", "weekdays"]},
        "var_change": {"label": "中枢变量变化", "fields": ["scope", "id", "name"]},
        "geofence": {"label": "手机围栏/场景触发（云端）", "fields": ["mode", "label"]},
    },
    "condition_kinds": {
        "device_prop": {"label": "设备当前属性", "fields": ["did", "siid", "piid", "operator", "value"]},
        "var": {"label": "中枢变量判断", "fields": ["scope", "id", "name", "operator", "value"]},
        "time_range": {"label": "时间段限制", "fields": ["start_hhmm", "end_hhmm"]},
    },
    "action_kinds": {
        "device_prop": {"label": "控制设备属性", "fields": ["did", "siid", "piid", "value", "delay_sec"]},
        "var_set": {"label": "设置中枢变量", "fields": ["scope", "id", "name", "value"]},
        "speaker_tts": {"label": "小爱音箱播报（云端）", "fields": ["did", "text"]},
        "cloud_push": {"label": "米家 App 推送（云端）", "fields": ["text"]},
    },
}


@dataclass
class AutomationSpec:
    name: str
    triggers: list[dict[str, Any]] = field(default_factory=list)
    conditions: list[dict[str, Any]] = field(default_factory=list)
    actions: list[dict[str, Any]] = field(default_factory=list)
    trigger_logic: str = "any"      # any (signalOr) | all (logicAnd)
    condition_logic: str = "all"    # all (logicAnd) | any (logicOr)
    home_id: str = ""
    preferred_placement: str = "auto"  # auto | gateway_only | mihome_only | dual_bridged
    reason: str = ""

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "AutomationSpec":
        return cls(
            name=str(data.get("name") or "").strip(),
            triggers=[dict(x) for x in (data.get("triggers") or []) if isinstance(x, dict)],
            conditions=[dict(x) for x in (data.get("conditions") or []) if isinstance(x, dict)],
            actions=[dict(x) for x in (data.get("actions") or []) if isinstance(x, dict)],
            trigger_logic=str(data.get("trigger_logic") or "any").strip(),
            condition_logic=str(data.get("condition_logic") or "all").strip(),
            home_id=str(data.get("home_id") or "").strip(),
            preferred_placement=str(data.get("preferred_placement") or "auto").strip(),
            reason=str(data.get("reason") or "").strip(),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "triggers": self.triggers,
            "conditions": self.conditions,
            "actions": self.actions,
            "trigger_logic": self.trigger_logic,
            "condition_logic": self.condition_logic,
            "home_id": self.home_id,
            "preferred_placement": self.preferred_placement,
            "reason": self.reason,
        }


# 用户能选的两个「硬约束」，以及它们各自能不能满足的判据：
#   gateway_only  -> 全部动作必须能在本地执行（小爱播报/推送做不到）
#   mihome_only   -> 全部触发必须来自云端（本地传感器做不到）
# 「智能推荐」= 不指定，由系统按能力自动决定（dual_bridged 也只在这个模式下才可能出现）。
_USER_PLACEMENTS = ("gateway_only", "mihome_only")


def unsatisfiable_reasons(spec_obj: "AutomationSpec", home_profile: dict[str, Any]) -> list[str]:
    """检查「用户指定的落点」是否真的能实现，返回做不到的原因（人话）。

    这是「用户选了但做不到就必须说清楚」的实现 —— 以前是静默改成别的落点，
    用户以为按自己想的方式建好了，实际不是。
    """
    want = str(spec_obj.preferred_placement or "auto")
    if want not in _USER_PLACEMENTS:
        return []
    reasons: list[str] = []
    dev_map = {str(d["did"]): d for d in (home_profile.get("devices") or [])}

    if want == "gateway_only":
        # 云端才能做的事
        for a in spec_obj.actions:
            k = str(a.get("kind") or "")
            if k == "speaker_tts":
                reasons.append("「让小爱说话」必须先经过米家云端，中枢网关本地做不到")
            elif k == "cloud_push":
                reasons.append("「给手机发通知」必须经过米家云端，中枢网关本地做不到")
            elif k == "device_prop":
                did = str(a.get("did") or "")
                d = dev_map.get(did)
                if d and not d.get("in_gateway"):
                    reasons.append(f"「{d.get('name')}」不在中枢本地（只在米家云端），本地控制不到它")
        for t in spec_obj.triggers:
            if str(t.get("kind") or "") == "geofence":
                reasons.append("「手机离开/回到家」是米家云端的地理围栏，中枢网关本地拿不到")

    if want == "mihome_only":
        # 云端拿不到的东西
        for t in spec_obj.triggers:
            k = str(t.get("kind") or "")
            did = str(t.get("did") or "")
            d = dev_map.get(did)
            if k == "schedule":
                reasons.append("「每天定时」在米家云端也可以做，但精度不如中枢本地（可能晚几分钟）")
            elif k == "var_change":
                reasons.append("「中枢变量变化」只有中枢网关本地才有，米家云端读不到")
            elif d and d.get("in_gateway") and not d.get("in_cloud"):
                reasons.append(f"「{d.get('name')}」只接在中枢本地、没接入米家云端，云端触发不到它")
        for c in spec_obj.conditions:
            if str(c.get("kind") or "") == "var":
                reasons.append("「中枢变量」只有中枢网关本地才有，米家云端判断不了")
    # 去重保序
    seen = set()
    out = []
    for r in reasons:
        if r not in seen:
            seen.add(r)
            out.append(r)
    return out


def placement_caveats(spec_obj: "AutomationSpec", home_profile: dict[str, Any]) -> list[str]:
    """能做到、但值得提醒的副作用（不是错误，是「你可能没想到」）。"""
    want = str(spec_obj.preferred_placement or "auto")
    dev_map = {str(d["did"]): d for d in (home_profile.get("devices") or [])}
    out: list[str] = []
    if want == "mihome_only":
        local_sensors = []
        for t in spec_obj.triggers:
            d = dev_map.get(str(t.get("did") or ""))
            if d and d.get("in_gateway"):
                local_sensors.append(str(d.get("name")))
        if local_sensors:
            out.append(
                "这些触发设备是接在中枢本地的（" + "、".join(local_sensors[:3]) + "），"
                "走米家云端判断会比本地慢几秒到几十秒，而且米家云端对触发频率有限制。"
                "想要更快更稳，建议用「智能推荐」让系统判断。"
            )
    if want == "gateway_only":
        out.append("选「断网也能用」时，小爱播报/手机通知这类动作做不到（它们必须联网）。")
    return out


class PlacementPlanner:
    """根据触发/条件/动作涉及的能力与设备接入侧自动决定落点。"""

    @staticmethod
    def decide(spec_obj: AutomationSpec, home_profile: dict[str, Any]) -> str:
        if spec_obj.preferred_placement in ("gateway_only", "mihome_only", "dual_bridged"):
            return spec_obj.preferred_placement

        hubs = home_profile.get("hubs") or []
        if not hubs:
            return "mihome_only"

        dev_map = {str(d["did"]): d for d in (home_profile.get("devices") or [])}
        need_cloud = False
        need_local = False

        for t in spec_obj.triggers:
            k = t.get("kind")
            if k == "geofence":
                need_cloud = True
            elif k in ("var_change",):
                need_local = True
            elif t.get("last_sec"):
                need_local = True
            did = str(t.get("did") or "")
            if did in dev_map:
                if dev_map[did].get("in_gateway"):
                    need_local = True
                else:
                    need_cloud = True

        for c in spec_obj.conditions:
            if c.get("kind") == "var":
                need_local = True
            did = str(c.get("did") or "")
            if did in dev_map and not dev_map[did].get("in_gateway"):
                need_cloud = True

        for a in spec_obj.actions:
            k = a.get("kind")
            if k in ("speaker_tts", "cloud_push"):
                need_cloud = True
            elif k == "var_set":
                need_local = True
            elif a.get("delay_sec"):
                need_local = True
            did = str(a.get("did") or "")
            if did in dev_map:
                if dev_map[did].get("in_gateway"):
                    need_local = True
                else:
                    need_cloud = True

        if len(spec_obj.triggers) > 1 or len(spec_obj.conditions) > 0:
            need_local = True

        if need_cloud and need_local:
            return "dual_bridged"
        if need_cloud:
            return "mihome_only"
        return "gateway_only"
