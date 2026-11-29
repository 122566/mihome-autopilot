"""运行方式（placement）决定「能看到哪些设备」。

用户明确要求：
- 只用中枢极客版 → 只能看到中枢网关探测到的设备
- 只用米家自动化 → 只能看到米家云端能控的设备
- 可视化编排没有「让它自己选」，只有上面两个选项

以前 build_catalog 硬编码 `if not caps["in_gateway"]: continue`，
导致米家模式列出和中枢模式一模一样的设备 —— 纯云端设备根本选不到。
"""
from __future__ import annotations

import pytest

from app.capabilities import build_catalog


def _dev(name, *, in_gateway=True, in_cloud=True, role="light", online=True):
    return {
        "did": f"did-{name}",
        "name": name,
        "room_name": "测试房间",
        "role": role,
        "model": "test.model",
        "in_gateway": in_gateway,
        "in_cloud": in_cloud,
        "online": online,
    }


def _profile(*devs):
    return {"home_name": "测试家", "devices": list(devs)}


def _names(cat, key):
    return {d["name"] for d in cat[key]}


# ---------------------------------------------------------------- 中枢模式
def test_gateway_only_excludes_cloud_only_devices():
    """纯云端设备（空调、电视）在中枢模式下必须看不见 —— 极客版碰不到它。"""
    p = _profile(
        _dev("测试灯", in_gateway=True, in_cloud=True),
        _dev("客厅空调", in_gateway=False, in_cloud=True, role="climate"),
    )
    cat = build_catalog(p, placement="gateway_only")
    assert "测试灯" in _names(cat, "action_devices")
    assert "客厅空调" not in _names(cat, "action_devices")


# ---------------------------------------------------------------- 米家模式
def test_mihome_only_includes_cloud_devices():
    """米家模式下纯云端设备必须可见 —— 这正是原来缺失的能力。"""
    p = _profile(
        _dev("测试灯", in_gateway=True, in_cloud=True),
        _dev("客厅空调", in_gateway=False, in_cloud=True, role="climate"),
    )
    cat = build_catalog(p, placement="mihome_only")
    assert "客厅空调" in _names(cat, "action_devices")


def test_mihome_only_excludes_cloud_unreachable():
    """连米家云端都够不着的设备，两个模式都不该出现。"""
    p = _profile(_dev("幽灵设备", in_gateway=False, in_cloud=False))
    assert "幽灵设备" not in _names(build_catalog(p, placement="mihome_only"), "action_devices")
    assert "幽灵设备" not in _names(build_catalog(p, placement="gateway_only"), "action_devices")


def test_placement_is_echoed_back():
    """返回体里带上实际生效的 placement，前端才能核对。"""
    p = _profile(_dev("灯"))
    assert build_catalog(p, placement="mihome_only")["placement"] == "mihome_only"
    assert build_catalog(p, placement="gateway_only")["placement"] == "gateway_only"


# ---------------------------------------------------------------- 特殊触发源
def test_var_change_only_in_gateway_mode():
    """中枢变量是极客版独有的，米家场景没有这个概念。"""
    p = _profile(_dev("灯"))
    gw = {v["kind"] for v in build_catalog(p, placement="gateway_only")["virtual_triggers"]}
    mh = {v["kind"] for v in build_catalog(p, placement="mihome_only")["virtual_triggers"]}
    assert "var_change" in gw
    assert "var_change" not in mh


def test_geofence_only_in_mihome_mode():
    """手机定位是米家云端能力，极客版本地做不到。"""
    p = _profile(_dev("灯"))
    gw = {v["kind"] for v in build_catalog(p, placement="gateway_only")["virtual_triggers"]}
    mh = {v["kind"] for v in build_catalog(p, placement="mihome_only")["virtual_triggers"]}
    assert "geofence" in mh
    assert "geofence" not in gw


def test_schedule_in_both_modes():
    """定时两边都支持，且不能重复出现两次。"""
    p = _profile(_dev("灯"))
    for mode in ("gateway_only", "mihome_only", "auto"):
        kinds = [v["kind"] for v in build_catalog(p, placement=mode)["virtual_triggers"]]
        assert kinds.count("schedule") == 1, f"{mode} 里 schedule 重复了"


# ---------------------------------------------------------------- auto
def test_auto_is_union():
    """auto 是并集：两边的设备都能看见。"""
    p = _profile(
        _dev("中枢灯", in_gateway=True, in_cloud=True),
        _dev("云端空调", in_gateway=False, in_cloud=True, role="climate"),
    )
    cat = build_catalog(p, placement="auto")
    names = _names(cat, "action_devices")
    assert "中枢灯" in names and "云端空调" in names


def test_auto_has_all_virtual_triggers():
    p = _profile(_dev("灯"))
    kinds = {v["kind"] for v in build_catalog(p, placement="auto")["virtual_triggers"]}
    assert kinds == {"schedule", "var_change", "geofence"}


# ---------------------------------------------------------------- 默认值
def test_default_placement_is_gateway_only():
    """默认必须是最严格的那个：列出部署不了的设备比不列更糟。"""
    p = _profile(_dev("云端空调", in_gateway=False, in_cloud=True, role="climate"))
    cat = build_catalog(p)   # 不传 placement
    assert cat["placement"] == "gateway_only"
    assert "云端空调" not in _names(cat, "action_devices")


# ---------------------------------------------------------------- 缺字段兼容
def test_missing_in_cloud_defaults_to_reachable():
    """老 profile 没有 in_cloud 字段时按「可达」处理，不能把设备全藏了。"""
    dev = _dev("老数据灯")
    dev.pop("in_cloud")
    cat = build_catalog(_profile(dev), placement="mihome_only")
    assert "老数据灯" in _names(cat, "action_devices")


# ---------------------------------------------------------------- 定时不该被当成硬错误
def test_schedule_is_allowed_in_mihome_mode():
    """「米家 + 定时」是最常见的组合，不能因为精度差一点就判死。

    以前 unsatisfiable_reasons 把 schedule 当硬错误，
    导致「只用米家自动化 + 每天定时」永远编译不过，用户被迫改回自动决策。
    """
    from app.blueprint import AutomationSpec, unsatisfiable_reasons

    spec = AutomationSpec.from_dict({
        "name": "测试",
        "preferred_placement": "mihome_only",
        "triggers": [{"kind": "schedule", "hour": 8, "minute": 0}],
        "conditions": [],
        "actions": [],
    })
    reasons = unsatisfiable_reasons(spec, {"devices": []})
    assert not any("定时" in r for r in reasons), f"定时不该被拦：{reasons}"


def test_schedule_precision_is_a_caveat_not_error():
    """精度问题要作为提醒出现，而不是拦下来。"""
    from app.blueprint import AutomationSpec, placement_caveats

    spec = AutomationSpec.from_dict({
        "name": "测试",
        "preferred_placement": "mihome_only",
        "triggers": [{"kind": "schedule", "hour": 8, "minute": 0}],
        "conditions": [],
        "actions": [],
    })
    cavs = placement_caveats(spec, {"devices": []})
    assert any("晚" in c or "不准点" in c or "分钟" in c for c in cavs), cavs


def test_var_change_still_blocked_in_mihome_mode():
    """中枢变量确实米家做不到，这条必须继续拦。"""
    from app.blueprint import AutomationSpec, unsatisfiable_reasons

    spec = AutomationSpec.from_dict({
        "name": "测试",
        "preferred_placement": "mihome_only",
        "triggers": [{"kind": "var_change"}],
        "conditions": [],
        "actions": [],
    })
    reasons = unsatisfiable_reasons(spec, {"devices": []})
    assert any("变量" in r for r in reasons), reasons


def test_cloud_only_device_blocked_in_gateway_mode():
    """中枢模式选纯云端设备要明确拒绝。"""
    from app.blueprint import AutomationSpec, unsatisfiable_reasons

    spec = AutomationSpec.from_dict({
        "name": "测试",
        "preferred_placement": "gateway_only",
        "triggers": [],
        "conditions": [],
        "actions": [{"kind": "device_prop", "did": "ac1", "siid": 2, "piid": 1, "value": True}],
    })
    profile = {"devices": [{"did": "ac1", "name": "客厅空调", "in_gateway": False, "in_cloud": True}]}
    reasons = unsatisfiable_reasons(spec, profile)
    assert any("客厅空调" in r for r in reasons), reasons
