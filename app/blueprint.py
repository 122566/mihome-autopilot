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
