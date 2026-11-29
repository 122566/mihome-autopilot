"""遥控器（按键类设备）当触发源。

用户反馈：「其实书房是有无线开关双开的」，但界面上设备列表里没有它。

两个独立 bug 叠在一起：

1. **能力推导空**：`xiaomi.remote.mcn002` 在 profile 里 role 是 `wall_switch`，
   于是 `_spec_driven_props` 走 `add("power")` —— 遥控器根本没有 `property:on`，
   `add` 里 `if not p: return` 直接返回，triggers/actions 全空。
   而按键其实是 **event**（spec 的 `events`），不是 prop。

2. **TCA 去重丢一半**：7 个按键全挂在 2.1012/2.1013/2.1014 三个坐标上，
   靠 `value.sub_props.attr[0].value` 区分左右键。第一版只按 (siid, piid) 去重，
   7 条被压成 3 条，**右键全丢**。

还有第三个（部署才暴露）：事件要写成 `event.2.1012` 不是 `prop.2.1012`，
`value_json` 要原样带 `sub_props` 结构而不是标量。
"""
from __future__ import annotations

import pytest

from app import capabilities, compiler, mihome_scene_ids

URN = "urn:miot-spec-v2:device:remote-control:0000A021:xiaomi-mcn002:1:0000D057"

DEV = {
    "did": "blt.3.0testdevice0000",
    "name": "小米书房无线开关（双开）",
    "model": "xiaomi.remote.mcn002",
    "urn": URN,
    "role": "wall_switch",   # ← 就是这个 role 让旧的按角色推导走了 power 分支
    "online": True,
}


def _sub(key_value: int) -> dict:
    return {"sub_props": {"attr": [
        {"key": "prop.xiaomi.remote.mcn002.2.2", "value": key_value, "value_type": 1}
    ], "express": 0}}


_FAKE_TCA = {
    "xiaomi.remote.mcn002": {
        "launch": [
            {"sc_id": 62119, "key": "event.xiaomi.remote.mcn002.2.1012",
             "value": _sub(0), "value_type": 6, "name": "单击左键"},
            {"sc_id": 62120, "key": "event.xiaomi.remote.mcn002.2.1012",
             "value": _sub(1), "value_type": 6, "name": "单击右键"},
            {"sc_id": 62121, "key": "event.xiaomi.remote.mcn002.2.1013",
             "value": _sub(0), "value_type": 6, "name": "双击左键"},
            {"sc_id": 62122, "key": "event.xiaomi.remote.mcn002.2.1013",
             "value": _sub(1), "value_type": 6, "name": "双击右键"},
            {"sc_id": 62123, "key": "event.xiaomi.remote.mcn002.2.1014",
             "value": _sub(0), "value_type": 6, "name": "长按左键"},
            {"sc_id": 62124, "key": "event.xiaomi.remote.mcn002.2.1014",
             "value": _sub(1), "value_type": 6, "name": "长按右键"},
            {"sc_id": 62125, "key": "event.xiaomi.remote.mcn002.2.1012",
             "value": _sub(2), "value_type": 6, "name": "同时单击左右两键"},
        ],
        "action_list": [],
    },
}


@pytest.fixture()
def fake_tca(monkeypatch):
    monkeypatch.setattr(mihome_scene_ids, "_models", lambda: _FAKE_TCA)
    return _FAKE_TCA


# ---------------------------------------------------------------- 能力推导

def test_remote_appears_even_with_wall_switch_role(fake_tca):
    """遥控器 role=wall_switch，但按键是 event，必须能推导出来。

    旧实现里 `_spec_driven_props` 在 `elif role in ("plug","wall_switch")`
    分支里 `add("power")` 找不到属性就 return 了，走不到兜底。
    """
    props = capabilities._spec_driven_props(DEV, "wall_switch")
    assert props, "遥控器必须有可选项，否则界面上「设备列表里没有这台设备」"
    assert any(p["kind"] == "event" for p in props)


def test_remote_is_trigger_only(fake_tca):
    """按键只能当触发源，不能当执行器。"""
    cap = capabilities.device_capabilities(DEV, placement="gateway_only")
    assert cap["triggerable"] is True
    assert cap["actionable"] is False
    assert cap["triggers"]
    assert cap["actions"] == []


# ---------------------------------------------------------------- 去重

def test_tca_keeps_left_and_right_keys(fake_tca):
    """7 条按键不能因为坐标相同被压成 3 条。"""
    props = capabilities._tca_props("xiaomi.remote.mcn002", "trigger")
    assert len(props) == 7, f"应该是 7 条，实际 {len(props)} 条（右键被去重丢掉了？）"

    labels = {p["label"] for p in props}
    for must in ("单击左键", "单击右键", "双击左键", "双击右键", "长按左键", "长按右键"):
        assert must in labels, f"缺了「{must}」"

    # 同一坐标上的左右键必须是两条不同记录，sc_id 也不同
    single = [p for p in props if p["label"].startswith("单击")]
    assert len(single) == 2
    assert single[0]["sc_id"] != single[1]["sc_id"]


def test_tca_props_carry_value_and_sc_id(fake_tca):
    """每个条目要带能原样写回去的 value 和 sc_id。"""
    props = capabilities._tca_props("xiaomi.remote.mcn002", "trigger")
    for p in props:
        assert p["sc_id"], f"{p['label']} 缺 sc_id"
        assert isinstance(p["value"], dict) and "sub_props" in p["value"]


# ---------------------------------------------------------------- 编译

def test_trigger_key_uses_event_prefix(fake_tca):
    """按键是 event 不是 prop，key 必须是 `event.2.1012`。"""
    node = compiler._mihome_prop_trigger(DEV, 2, 1012, _sub(0), "")
    assert node["key"] == "event.2.1012"


def test_trigger_value_json_is_sub_props_not_scalar(fake_tca):
    """value_json 要原样带 sub_props，不能退化成 0/true。

    退化了云端能建成功，但米家 App 解析不出「按的是哪个键」。
    """
    node = compiler._mihome_prop_trigger(DEV, 2, 1012, _sub(0), "")
    assert isinstance(node["value_json"], dict)
    assert node["value_json"]["sub_props"]["attr"][0]["value"] == 0


def test_left_and_right_compile_to_different_sc_id(fake_tca):
    """左右键是同一个坐标，必须编译成不同 sc_id。"""
    left = compiler._mihome_prop_trigger(DEV, 2, 1012, _sub(0), "")
    right = compiler._mihome_prop_trigger(DEV, 2, 1012, _sub(1), "")
    assert left["sc_id"] == 62119
    assert right["sc_id"] == 62120
    assert left["sc_id"] != right["sc_id"]


def test_trigger_name_is_readable(fake_tca):
    node = compiler._mihome_prop_trigger(DEV, 2, 1012, _sub(0), "")
    assert node["name"] == "小米书房无线开关（双开） 单击左键"


# ---------------------------------------------------------------- 标签噪音

def test_remote_not_marked_capability_limited(fake_tca):
    """遥控器不该挂「（能力受限）」标签。

    它的场景能力全在 spec 的 events 里，而 dropped 是拿 spec 的 **props** 去比，
    必然把「设备信息 1.x / 按键类型 2.2 / 电量 3.1003」全算成被剔除。
    这类设备的 prop 本来就不该出现在场景能力里，报出来是噪音。
    """
    cap = capabilities.device_capabilities(DEV, placement="mihome_only")
    assert cap["dropped_by_cloud"] == []
    assert cap["note"] == ""


def test_switch_still_reports_dropped(monkeypatch):
    """反过来：有 prop 能力被米家剔除的开关，仍然要报（别把噪音修过头）。"""
    sw = {
        "did": "2112711982", "name": "书房灯开关", "model": "xiaomi.switch.w1",
        "urn": "urn:miot-spec-v2:device:switch:0000A003:xiaomi-w1:2:0000C808",
        "role": "wall_switch", "online": True,
    }
    fake = {"xiaomi.switch.w1": {
        "launch": [{"sc_id": 56739, "key": "prop.xiaomi.switch.w1.2.1",
                    "value": True, "value_type": 4, "name": "开"}],
        "action_list": [],
    }}
    monkeypatch.setattr(mihome_scene_ids, "_models", lambda: fake)
    cap = capabilities.device_capabilities(sw, placement="mihome_only")
    assert cap["dropped_by_cloud"], "这个型号有 prop 被剔除，应该报出来"
