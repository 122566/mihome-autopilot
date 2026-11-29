"""米家云端场景的 payload 结构。

这些字段全是从**真机**踩出来的（2026-11-29）。云端校验很刁钻，
报错名字还经常指向错误的地方，所以每个字段都值得锁住。

踩坑顺序（每一步都是真机 400）：
  1. `scene name include space letter`   → 场景名不能有字母/空格
  2. `scene trigger extra invalid`       → 缺**顶层** value_format（不是触发字段！）
  3. `CheckActionTypePayload`            → command 不能用 set_prop，要用 set_properties
  4. `scene action sa_id or from invalid`→ sa_id 不能是 0
"""
from __future__ import annotations

import pytest

from app.compiler import _MIHOME_ACTION_DEFAULTS, _mihome_action, _mihome_prop_action


# ---------------------------------------------------------------- 假 TCA 表
#
# sc_id / sa_id / command 都由米家云端 TCA 接口给出（见 app/mihome_scene_ids.py）。
# 单元测试不能连云端，所以塞一张假表，让编译逻辑本身可测。
#
# 这张表的形状和真实 TCA 返回一致：launch 里是触发条件（带 value_type），
# action_list 里是动作（payload.command 带 model 前缀、payload.value 是米家自己的形态）。
_FAKE_TCA = {
    "yeelink.light.ceil40": {
        "launch": [
            {"sc_id": "90001", "key": "prop.yeelink.light.ceil40.2.1",
             "value": True, "value_type": 4, "name": "开", "protocol_type": 2},
            {"sc_id": "90002", "key": "prop.yeelink.light.ceil40.2.1",
             "value": False, "value_type": 4, "name": "关", "protocol_type": 2},
            # 数字写法：真实数据里同一个语义既可能是布尔也可能是数字
            {"sc_id": "90001", "key": "prop.yeelink.light.ceil40.2.1",
             "value": 1, "value_type": 1, "name": "开", "protocol_type": 2},
            {"sc_id": "90002", "key": "prop.yeelink.light.ceil40.2.1",
             "value": 0, "value_type": 1, "name": "关", "protocol_type": 2},
        ],
        "action_list": [
            {"sa_id": "91001", "name": "开灯",
             "payload": {"command": "yeelink.light.ceil40.set_properties",
                         "value": [{"siid": 2, "piid": 1, "value": True, "value_type": 4}]}},
            {"sa_id": "91002", "name": "关灯",
             "payload": {"command": "yeelink.light.ceil40.set_properties",
                         "value": [{"siid": 2, "piid": 1, "value": False, "value_type": 4}]}},
            {"sa_id": "91003", "name": "亮度 50",
             "payload": {"command": "yeelink.light.ceil40.set_properties",
                         "value": [{"siid": 2, "piid": 2, "value": 50, "value_type": 1}]}},
        ],
    },
    "qdhkl.aircondition.ac": {
        "launch": [
            {"sc_id": "90003", "key": "prop.qdhkl.aircondition.ac.2.1",
             "value": True, "value_type": 4, "name": "空调开启", "protocol_type": 2},
            {"sc_id": "90004", "key": "prop.qdhkl.aircondition.ac.2.1",
             "value": False, "value_type": 4, "name": "空调关闭", "protocol_type": 2},
        ],
        "action_list": [],
    },
}


@pytest.fixture(autouse=True)
def _inject_fake_tca(monkeypatch):
    """给每个测试注入假 TCA 表，别去连云端。"""
    from app import mihome_scene_ids

    monkeypatch.setattr(mihome_scene_ids, "fetch_tca", lambda **kw: _FAKE_TCA)
    monkeypatch.setattr(mihome_scene_ids, "_models", lambda: _FAKE_TCA)


DEV = {
    "did": "1234567890",
    "name": "测试灯",
    "model": "yeelink.light.ceil40",
}


# ---------------------------------------------------------------- 场景名
def test_scene_name_strips_letters_and_spaces():
    """云端拒绝带字母和空格的场景名。"""
    from app.xiaomi_cloud import _safe_scene_name

    assert "AP" not in _safe_scene_name("[AP] TEST 米家模式验证")
    assert " " not in _safe_scene_name("[AP] TEST 米家模式验证")
    assert "米家模式验证" in _safe_scene_name("[AP] TEST 米家模式验证")


def test_scene_name_keeps_chinese_and_digits():
    from app.xiaomi_cloud import _safe_scene_name

    assert _safe_scene_name("测试场景123") == "测试场景123"


def test_scene_name_never_empty():
    """全被清掉时要有兜底名，不能传空字符串（云端也会拒）。"""
    from app.xiaomi_cloud import _safe_scene_name

    assert _safe_scene_name("") == "自动化"
    assert _safe_scene_name("ABC") == "自动化"


# ---------------------------------------------------------------- 动作字段
def test_action_has_sa_id_nonzero():
    """sa_id 不能是 0 —— 否则 `scene action sa_id or from invalid`。"""
    act = _mihome_prop_action(DEV, 2, 1, True, "开启")
    assert act["sa_id"] != 0


def test_action_has_all_required_fields():
    """少任何一个字段云端都报 CheckActionTypePayload。"""
    act = _mihome_prop_action(DEV, 2, 1, True, "开启")
    for k in ("group_id", "order", "type", "name", "payload", "payload_json",
              "sa_id", "protocol_type", "from", "device_group_id",
              "nested_scene_info", "std_sa_id", "option_ids", "data_ver", "need_fill"):
        assert k in act, f"动作缺字段 {k}"


def test_action_command_comes_from_tca():
    """动作的 command 由米家 TCA 决定，不是我们猜的。

    同一句「开灯」，不同型号 command 完全不同：

        yeelink.light.ceiling12 → set_power      value=["on","smooth",500]
        xiaomi.switch.2wpro1    → set_properties value=[{siid:2,piid:1,value:true}]

    所以编译器必须照抄 TCA 里那条动作，不能硬编码 set_power。
    这里用 ceil40 的假 TCA（它被定义成 set_properties）。
    """
    act = _mihome_prop_action(DEV, 2, 1, True, "开启")
    pj = act["payload_json"]
    assert pj["command"] == "set_properties"
    # 中枢的写法绝不能漏出来
    assert "set_prop." not in str(pj["command"])


def test_action_value_follows_tca_shape():
    """value 形态也照抄 TCA，只把 did 换成要控制的那台。"""
    on = _mihome_prop_action(DEV, 2, 1, True, "开启")["payload_json"]["value"]
    assert isinstance(on, list) and len(on) == 1
    item = on[0]
    assert item["did"] == DEV["did"]
    assert item["siid"] == 2 and item["piid"] == 1
    assert item["value"] is True

    off = _mihome_prop_action(DEV, 2, 1, False, "关闭")["payload_json"]["value"]
    assert off[0]["value"] is False


def test_action_name_is_human_readable():
    """name 直接显示在米家 App 里，要用米家自己的文案。"""
    assert _mihome_prop_action(DEV, 2, 1, True, "开启")["name"] == "开灯"
    assert _mihome_prop_action(DEV, 2, 1, False, "关闭")["name"] == "关灯"


def test_non_power_property_uses_set_properties():
    """非开关属性（亮度、色温）走 set_properties。"""
    act = _mihome_prop_action(DEV, 2, 2, 50, "亮度 50")
    pj = act["payload_json"]
    assert pj["command"] == "set_properties"
    val = pj["value"]
    assert isinstance(val, list) and len(val) == 1
    item = val[0]
    assert item["did"] == DEV["did"]
    assert item["siid"] == 2 and item["piid"] == 2
    assert item["value"] == 50


def test_protocol_type_comes_from_tca():
    """protocol_type 也照抄 TCA（set_properties 系是 2，set_power 系是 1）。"""
    assert _mihome_prop_action(DEV, 2, 2, 50, "亮度")["protocol_type"] == 2


def test_unknown_model_action_raises():
    """TCA 里没有的设备必须报错，不能瞎编一个 command。

    瞎编出来的场景在米家 App 里打不开（单选框全空），比报错糟得多。
    """
    from app.mihome_scene_ids import SceneIdUnknown

    unknown = {"did": "999", "name": "不存在的灯", "model": "no.such.model"}
    with pytest.raises(SceneIdUnknown):
        _mihome_prop_action(unknown, 2, 1, True, "开")


def test_action_payload_has_delay_time():
    """delay_time 是 payload 里的必需字段。"""
    act = _mihome_prop_action(DEV, 2, 1, True, "开启")
    assert "delay_time" in act["payload_json"]


def test_defaults_not_shared_between_actions():
    """模板是浅拷贝，改一个动作不能污染下一个。"""
    a1 = _mihome_prop_action(DEV, 2, 2, 50, "亮度")
    a2 = _mihome_prop_action(DEV, 2, 1, True, "开")
    a1["payload_json"]["value"][0]["siid"] = 99
    assert a2["payload_json"]["value"][0]["siid"] == 2
    assert a1 is not a2


# ---------------------------------------------------------------- 触发字段
# 假 profile：让这些结构测试不依赖真机数据，能在 CI / 隔离环境跑
FAKE_PROFILE = {
    "home_id": "h1",
    "home_name": "测试家",
    "hubs": [{"did": "hub1", "name": "中枢网关"}],
    "devices": [
        {"did": "1234567890", "name": "测试灯", "model": "yeelink.light.ceil40",
         "role": "light", "room_name": "测试房间", "in_gateway": True, "in_cloud": True,
         "online": True, "urn": ""},
    ],
}


def test_schedule_trigger_uses_crontab():
    """米家定时是 timer.crontab + cron 表达式，不是 timer.clock + "HH:MM"。"""
    from app import blueprint, compiler

    profile = FAKE_PROFILE
    spec = blueprint.AutomationSpec.from_dict({
        "name": "T", "preferred_placement": "mihome_only",
        "triggers": [{"kind": "schedule", "time_hhmm": "04:30"}],
        "conditions": [],
        "actions": [{"kind": "device_prop", "did": DEV["did"], "siid": 2, "piid": 1, "value": True}],
    })
    plan = compiler.compile_spec(spec, profile)
    trig = plan["mihome_scene"]["scene_trigger"]["triggers"][0]
    assert trig["key"] == "timer.crontab"
    assert trig["value_json"] == "0 30 4 * * * *"
    assert trig["value_type"] == 5
    assert trig["extra_json"]["time_zone"] == "Asia/Shanghai"


def test_scene_has_value_format():
    """顶层 value_format 缺失 → 报 `scene trigger extra invalid`（名字误导人）。"""
    from app import blueprint, compiler

    profile = FAKE_PROFILE
    spec = blueprint.AutomationSpec.from_dict({
        "name": "T", "preferred_placement": "mihome_only",
        "triggers": [{"kind": "schedule", "time_hhmm": "08:00"}],
        "conditions": [],
        "actions": [{"kind": "device_prop", "did": DEV["did"], "siid": 2, "piid": 1, "value": True}],
    })
    sc = compiler.compile_spec(spec, profile)["mihome_scene"]
    assert sc.get("value_format") == 1
    assert sc.get("type") == 1


def test_scene_has_condition_block():
    """`scene condition is nil` —— 没有条件也必须给空块。"""
    from app import blueprint, compiler

    profile = FAKE_PROFILE
    spec = blueprint.AutomationSpec.from_dict({
        "name": "T", "preferred_placement": "mihome_only",
        "triggers": [{"kind": "schedule", "time_hhmm": "08:00"}],
        "conditions": [],
        "actions": [{"kind": "device_prop", "did": DEV["did"], "siid": 2, "piid": 1, "value": True}],
    })
    sc = compiler.compile_spec(spec, profile)["mihome_scene"]
    assert sc["scene_condition"] == {"express": 0, "conditions": []}


# ---------------------------------------------------------------- 设备触发
def test_device_trigger_key_has_no_model():
    """key 是 `prop.<siid>.<piid>`，**不带 model**。

    以前写的是 `prop.lumi.curtain.acn002.2.1`（把 model 拼进去了），
    云端报 scene trigger extra invalid。
    """
    from app.compiler import _mihome_prop_trigger

    t = _mihome_prop_trigger(DEV, 2, 1, 0, "完全关闭")
    assert t["key"] == "prop.2.1"
    assert DEV["model"] not in t["key"]


def test_device_trigger_has_src_device():
    """src 必填，"device"。缺了云端报 scene trigger extra invalid。"""
    from app.compiler import _mihome_prop_trigger

    assert _mihome_prop_trigger(DEV, 2, 1, 0, "关闭")["src"] == "device"


def test_device_trigger_sc_id_nonzero():
    """sc_id 不能是 0（报 id or from invalid）。"""
    from app.compiler import _mihome_prop_trigger

    assert _mihome_prop_trigger(DEV, 2, 1, 0, "关闭")["sc_id"] != 0


def test_device_trigger_extra_json_has_four_fields():
    """extra_json 四个字段云端都要，extra 固定 "[(null)]"。"""
    from app.compiler import _mihome_prop_trigger

    ej = _mihome_prop_trigger(DEV, 2, 1, 0, "关闭")["extra_json"]
    assert set(ej.keys()) == {"device_name", "did", "model", "extra"}
    assert ej["extra"] == "[(null)]"
    assert ej["did"] == DEV["did"]


def test_device_trigger_value_type_is_1():
    """属性触发的 value_type 是 1（事件是 3）。"""
    from app.compiler import _mihome_prop_trigger

    assert _mihome_prop_trigger(DEV, 2, 1, 0, "关闭")["value_type"] == 1


def test_device_trigger_has_all_required_fields():
    from app.compiler import _mihome_prop_trigger

    t = _mihome_prop_trigger(DEV, 2, 1, 0, "关闭")
    for k in ("id", "order", "src", "key", "extra", "name", "value", "value_type",
              "extra_json", "value_json", "protocol_type", "sc_id", "from",
              "value_operation", "std_sc_id", "duration", "option_ids",
              "data_ver", "need_fill"):
        assert k in t, f"设备触发缺字段 {k}"


def test_device_trigger_compiles_into_scene():
    """整条链路：spec → 米家场景，触发节点必须是合法形态。"""
    from app import blueprint, compiler

    spec = blueprint.AutomationSpec.from_dict({
        "name": "T", "preferred_placement": "mihome_only",
        "triggers": [{"kind": "device_prop", "did": "1234567890", "siid": 2, "piid": 1, "value": False}],
        "conditions": [],
        "actions": [{"kind": "device_prop", "did": "1234567890", "siid": 2, "piid": 1, "value": True}],
    })
    sc = compiler.compile_spec(spec, FAKE_PROFILE)["mihome_scene"]
    t = sc["scene_trigger"]["triggers"][0]
    assert t["src"] == "device"
    assert t["key"] == "prop.2.1"
    assert t["sc_id"] != 0
    assert t["value_json"] is False


# ---------------------------------------------------------------- value_type 与值类型必须匹配
def test_value_type_matches_bool():
    """value_type=1 + true 会被拒；布尔必须用 4。"""
    from app.compiler import _trigger_value_type

    assert _trigger_value_type(True) == 4
    assert _trigger_value_type(False) == 4


def test_value_type_matches_number():
    """数字用 1。"""
    from app.compiler import _trigger_value_type

    assert _trigger_value_type(0) == 1
    assert _trigger_value_type(1) == 1
    assert _trigger_value_type(50) == 1


def test_value_type_matches_string():
    """字符串用 5（真实场景里 nfc/user 触发都是 5）。"""
    from app.compiler import _trigger_value_type

    assert _trigger_value_type("away") == 5


def test_bool_is_not_treated_as_int():
    """Python 里 bool 是 int 的子类 —— 判定顺序错了会把 True 当成数字 1。"""
    from app.compiler import _trigger_value_type

    # 如果实现先判 int，True 会得到 1，云端会拒
    assert _trigger_value_type(True) == 4
    assert _trigger_value_type(1) == 1


# ---------------------------------------------------------------- 代理设备
def test_proxy_device_extra_json_has_no_extra_field():
    """纯云端代理设备（did=proxy.*）的 extra_json 只有三个字段。"""
    from app.compiler import _device_extra

    proxy_dev = {"did": "proxy.123456789.0100", "name": "测试空调", "model": "qdhkl.aircondition.ac"}
    ej = _device_extra(proxy_dev)
    assert set(ej.keys()) == {"device_name", "did", "model"}
    assert "extra" not in ej


def test_local_device_extra_json_has_extra_field():
    """中枢本地设备的 extra_json 有四个字段，extra 固定 "[(null)]"。"""
    from app.compiler import _device_extra

    ej = _device_extra(DEV)
    assert set(ej.keys()) == {"device_name", "did", "model", "extra"}
    assert ej["extra"] == "[(null)]"


def test_is_proxy_device_detection():
    from app.compiler import _is_proxy_device

    assert _is_proxy_device({"did": "proxy.123456789.0100"})
    assert not _is_proxy_device({"did": "1234567890"})
    assert not _is_proxy_device({"did": "blt.3.1aaaaaaaaaa00"})
    assert not _is_proxy_device({})


def test_proxy_bool_trigger_compiles_correctly():
    """代理设备 + 布尔值：value_type=4，extra_json 三字段。"""
    from app.compiler import _mihome_prop_trigger

    proxy_dev = {"did": "proxy.123456789.0100", "name": "测试空调", "model": "qdhkl.aircondition.ac"}
    t = _mihome_prop_trigger(proxy_dev, 2, 1, True, "开启")
    assert t["value_type"] == 4
    assert "extra" not in t["extra_json"]
    assert t["key"] == "prop.2.1"
