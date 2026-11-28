"""设备实情登记表（device_facts）的回归测试。

这些用例锁的是「从 xgg 项目 9 天 / 23 万行日志里实测出来的型号级结论」。
任何人以后改 device_facts.py，如果把这些坑改没了，这里会红。
"""
from __future__ import annotations

from app import compiler, device_facts, validator
from app.blueprint import AutomationSpec


def _prof():
    return {
        "home_id": "h1",
        "home_name": "测试之家",
        "hubs": [{"did": "9000"}],
        "devices": [
            # 不上报属性的空调（mt1）—— 拿它当触发源必错
            {"did": "101", "name": "书房空调", "model": "xiaomi.aircondition.mt1",
             "role": "climate", "room_name": "书房", "online": True, "in_gateway": True, "urn": ""},
            # 领普 ES5：无人持续时长是分钟档枚举
            {"did": "102", "name": "客厅人在", "model": "linp.sensor_occupy.es5b",
             "role": "presence", "room_name": "客厅", "online": True, "in_gateway": True, "urn": ""},
            # 灯
            {"did": "103", "name": "客厅灯", "model": "yeelink.light.ceiling1",
             "role": "light", "room_name": "客厅", "online": True, "in_gateway": True, "urn": "",
             "spec_hints": {"power_siid": 2, "power_piid": 1}},
        ],
    }


def test_lookup_by_model_prefix():
    f = device_facts.facts_for("linp.sensor_occupy.es5b")
    assert f, "ES5 应该有登记"
    assert f["role"] == "presence"

    # 8 键米极桥：按键4 是 siid12 而不是 siid5（照 siid 顺序猜必错）
    info = device_facts.prop_info("lemesh.switch.sw8a01", 12, 1)
    assert info and "按键4" in info["name"]
    assert device_facts.prop_info("lemesh.switch.sw8a01", 5, 1) is None  # siid5 是背光灯，不是按键


def test_unreported_device_rejected_as_trigger():
    """xiaomi.aircondition.mt1 不向中枢上报，拿它当触发源必须是硬错误。"""
    assert device_facts.is_unreported("xiaomi.aircondition.mt1") is True

    plan = compiler.compile_spec(
        AutomationSpec.from_dict({
            "name": "空调状态触发",
            "triggers": [{"kind": "device_prop", "did": "101", "siid": 2, "piid": 1, "operator": "=", "value": True}],
            "actions": [{"kind": "device_prop", "did": "103", "siid": 2, "piid": 1, "value": False}],
        }),
        _prof(),
    )
    res = validator.validate_plan(plan, _prof())
    assert res["ok"] is False
    joined = "\n".join(res["errors"])
    assert "不向中枢上报" in joined


def test_duration_enum_warns_on_second_based_value():
    """ES5 的 2.1082 是分钟档枚举，用「秒」去判必须给出警告。"""
    assert device_facts.is_duration_enum("linp.sensor_occupy.es5b", 2, 1082) is True

    plan = compiler.compile_spec(
        AutomationSpec.from_dict({
            "name": "客厅无人关灯",
            "triggers": [{"kind": "device_prop", "did": "102", "siid": 2, "piid": 1082,
                          "operator": ">=", "value": 10, "last_sec": 600}],
            "actions": [{"kind": "device_prop", "did": "103", "siid": 2, "piid": 1, "value": False}],
        }),
        _prof(),
    )
    res = validator.validate_plan(plan, _prof())
    joined = "\n".join(res["warnings"])
    assert "分钟档枚举" in joined


def test_short_no_person_redline_warns():
    """无人 60 秒就关灯 —— 触碰「宁可不关，不可误关」红线，必须有警告。"""
    plan = compiler.compile_spec(
        AutomationSpec.from_dict({
            "name": "快速关灯",
            "triggers": [{"kind": "device_prop", "did": "102", "siid": 2, "piid": 1078,
                          "operator": "=", "value": False, "last_sec": 60}],
            "actions": [{"kind": "device_prop", "did": "103", "siid": 2, "piid": 1, "value": False}],
        }),
        _prof(),
    )
    res = validator.validate_plan(plan, _prof())
    joined = "\n".join(res["warnings"])
    assert "不可误关" in joined


def test_battery_device_not_treated_as_fault():
    """电池类设备（无线开关）长期离线是常态，不能当故障。"""
    assert device_facts.is_battery("lemesh.switch.sw8a01") is True
    assert device_facts.is_battery("yeelink.light.ceiling1") is False


def test_glossary_only_lists_present_models():
    """给 AI 的注意事项只列这个家真实拥有的型号，别塞无关噪音。"""
    g = device_facts.glossary_for_ai(_prof())
    assert "领普人在传感器 ES5" in g
    assert "小米空调 mt1" in g
    # 家里没有的型号不该出现
    assert "VRF 中央空调控制器" not in g
