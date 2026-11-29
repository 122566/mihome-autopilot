"""米家 TCA 接口相关的回归测试。

这里守的是三条来之不易的结论：

1. **sc_id / sa_id 只能从 `GetSceneTCAConfigV3` 拿**，不能从已有场景里「学」，
   更不能猜。猜出来的 id 云端照收，但米家 App 里单选框全空。
2. **command 由 TCA 决定**，不是我们按语义硬编码。同一个「开灯」，
   ceiling12 是 `set_power`，2wpro1 是 `set_properties`。
3. **界面上能选哪些属性也由 TCA 决定**。spec 里有不代表米家开放
   （2wpro1 的 spec 里 5.1 和 2.1 都叫「开关」，米家只用 2.1）。
"""
from __future__ import annotations

import pytest

from app import capabilities, mihome_scene_ids


# 一张贴近真实返回的 TCA 表（形状照抄 GetSceneTCAConfigV3）
_TCA = {
    # 开关：动作走 set_properties，坐标 2.1
    "xiaomi.switch.2wpro1": {
        "launch": [
            {"sc_id": "53681", "key": "prop.xiaomi.switch.2wpro1.2.1",
             "value": True, "value_type": 4, "name": "开", "protocol_type": 2},
            {"sc_id": "53682", "key": "prop.xiaomi.switch.2wpro1.2.1",
             "value": False, "value_type": 4, "name": "关", "protocol_type": 2},
            {"sc_id": "53683", "key": "event.xiaomi.switch.2wpro1.3.1",
             "value": "", "value_type": 5, "name": "单击", "protocol_type": 2},
        ],
        "action_list": [
            {"sa_id": "66008", "name": "打开",
             "payload": {"command": "xiaomi.switch.2wpro1.set_properties",
                         "value": [{"siid": 2, "piid": 1, "value": True, "value_type": 4}]}},
            {"sa_id": "66009", "name": "关闭",
             "payload": {"command": "xiaomi.switch.2wpro1.set_properties",
                         "value": [{"siid": 2, "piid": 1, "value": False, "value_type": 4}]}},
        ],
    },
    # 灯：动作走 set_power，值是三元素数组
    "yeelink.light.ceiling12": {
        "launch": [],
        "action_list": [
            {"sa_id": "2416", "name": "开",
             "payload": {"command": "yeelink.light.ceiling12.set_power",
                         "value": ["on", "smooth", 500]}},
            {"sa_id": "2417", "name": "关",
             "payload": {"command": "yeelink.light.ceiling12.set_power",
                         "value": ["off", "smooth", 500]}},
        ],
    },
    # 台灯：set_power 但值是**裸字符串**（真实数据里确实有这种）
    "yeelink.light.lamp2": {
        "launch": [],
        "action_list": [
            {"sa_id": "1357", "name": "开",
             "payload": {"command": "yeelink.light.lamp2.set_power", "value": "on"}},
            {"sa_id": "1358", "name": "关",
             "payload": {"command": "yeelink.light.lamp2.set_power", "value": "off"}},
        ],
    },
}


@pytest.fixture(autouse=True)
def _fake_tca(monkeypatch):
    monkeypatch.setattr(mihome_scene_ids, "_models", lambda: _TCA)
    monkeypatch.setattr(mihome_scene_ids, "fetch_tca", lambda **kw: _TCA)


# ---------------------------------------------------------------- 触发 id
def test_trigger_id_open_close_are_adjacent():
    """开/关是相邻的两个 id —— 真实数据里所有型号都这样。"""
    on = mihome_scene_ids.trigger_id("xiaomi.switch.2wpro1", "prop.2.1", True)
    off = mihome_scene_ids.trigger_id("xiaomi.switch.2wpro1", "prop.2.1", False)
    assert (on, off) == (53681, 53682)
    assert off - on == 1


def test_trigger_key_normalizes_model_prefix():
    """TCA 的 key 带 model，写场景时要用不带 model 的。"""
    assert mihome_scene_ids._norm_key(
        "prop.xiaomi.switch.2wpro1.2.1", "xiaomi.switch.2wpro1"
    ) == "prop.2.1"


def test_trigger_unknown_raises():
    """查不到必须报错，不能给 1 蒙混过关。"""
    with pytest.raises(mihome_scene_ids.SceneIdUnknown):
        mihome_scene_ids.trigger_id("xiaomi.switch.2wpro1", "prop.5.1", True)


def test_bool_and_int_are_not_interchangeable():
    """`True` 和 `1` 语义不同，不能互相顶替。"""
    assert mihome_scene_ids._same_value(True, True)
    assert not mihome_scene_ids._same_value(True, 1)
    assert not mihome_scene_ids._same_value(False, 0)


# ---------------------------------------------------------------- 动作 id
def test_action_set_properties_shape():
    hit = mihome_scene_ids.find_action_by_prop("xiaomi.switch.2wpro1", 2, 1, True)
    assert hit is not None
    assert hit["sa_id"] == "66008"
    assert hit["payload"]["command"].endswith("set_properties")


def test_action_set_power_list_shape():
    hit = mihome_scene_ids.find_action_by_prop("yeelink.light.ceiling12", 2, 1, True)
    assert hit is not None
    assert hit["sa_id"] == "2416"


def test_action_set_power_bare_string_shape():
    """lamp2 的 set_power 值是裸字符串 "on"，不是数组。"""
    hit = mihome_scene_ids.find_action_by_prop("yeelink.light.lamp2", 2, 1, True)
    assert hit is not None
    assert hit["sa_id"] == "1357"
    assert hit["payload"]["value"] == "on"


def test_command_prefix_stripped():
    """写场景时 command 不能带 model 前缀。"""
    assert mihome_scene_ids.norm_command(
        "xiaomi.switch.2wpro1.set_properties", "xiaomi.switch.2wpro1"
    ) == "set_properties"


# ---------------------------------------------------------------- 界面能力
def test_mihome_capabilities_come_from_tca():
    """米家模式下，能力列表以 TCA 为准（不是 spec）。"""
    dev = {"did": "1", "name": "测试开关", "model": "xiaomi.switch.2wpro1",
           "role": "wall_switch", "urn": ""}
    caps = capabilities.device_capabilities(dev, placement="mihome_only")
    assert caps.get("source") == "tca"
    # 米家只开放 2.1，不能把 5.1 列出来（那正是用户截图里报错的属性）
    trig_keys = {(t["siid"], t["piid"]) for t in caps["triggers"]}
    assert (2, 1) in trig_keys
    assert (5, 1) not in trig_keys
    act_keys = {(a["siid"], a["piid"]) for a in caps["actions"]}
    assert act_keys == {(2, 1)}


def test_light_without_launch_cannot_be_trigger():
    """TCA 里没有 launch 的型号，米家模式下不能当触发源。

    实测交叉验证：真实场景里当触发源的 29 个型号，TCA 全都有 launch；
    ceiling12 / lamp2 这类灯从来没被当过触发源，米家就不开放。
    """
    dev = {"did": "2", "name": "测试灯", "model": "yeelink.light.ceiling12",
           "role": "light", "urn": ""}
    caps = capabilities.device_capabilities(dev, placement="mihome_only")
    assert caps["triggers"] == []
    assert caps["triggerable"] is False
    assert caps["actionable"] is True


def test_unknown_model_falls_back_to_spec():
    """TCA 里查不到的型号要回退到 spec 推导，而不是直接判定「什么都不支持」。"""
    dev = {"did": "3", "name": "未知设备", "model": "no.such.model",
           "role": "wall_switch", "urn": ""}
    caps = capabilities.device_capabilities(dev, placement="mihome_only")
    assert caps.get("source") != "tca"


def test_dropped_does_not_include_supported_props():
    """`dropped_by_cloud` 只能是「spec 有、米家不认」的，绝不能把支持的算进去。

    这里踩过一次：拿「按角色推导出来的 props」当 spec 全集去比，
    结果界面显示「不支持 2.1」，而 2.1 恰恰是米家唯一支持的属性。
    """
    dev = {"did": "4", "name": "测试开关", "model": "xiaomi.switch.2wpro1",
           "role": "wall_switch", "urn": ""}
    caps = capabilities.device_capabilities(dev, placement="mihome_only")
    dropped = caps.get("dropped_by_cloud") or []
    assert "2.1" not in dropped, f"2.1 是米家支持的，不该在 dropped 里：{dropped}"
    # 没有 spec 时 dropped 为空（没法知道全集），但支持项必须照常列出
    assert {(t["siid"], t["piid"]) for t in caps["triggers"]} >= {(2, 1)}
