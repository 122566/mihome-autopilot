"""两个「AI 说没有这台设备」的根因。

用户反馈：书房明明有无线开关双开，AI 却回答
「设备列表里书房只有『书房 8键米极桥』，没有名为『双开版无线开关』的设备」，
还顺带说「这家人曾删除过自动开关灯类规则」。

两个 bug：

1. **设备清单截断**：`compact_prompt_context` 直接 `devices[:80]`。
   家里 185 台，书房无线开关排第 156 位 —— AI 根本没看见它。
   而且 AI 不知道有截断，所以不说「我看不全」，只说「没有」。

2. **凭空学出偏好**：开发时建的测试场景部署完要回收，删掉后
   `scan_user_feedback` 把每次删除都当成「用户不满意」，学到
   「这家人删掉过『自动开设备』类规则」。用户从没表达过这个偏好。
   更糟的是底层记录清理掉之后，规则还在 —— 证据没了，结论还在。
"""
from __future__ import annotations

import pytest

from app import home_profile, learning, store


# ---------------------------------------------------------------- 设备清单

def _mk_dev(i: int, role: str, name: str | None = None) -> dict:
    return {
        "did": f"did{i}",
        "name": name or f"设备{i}",
        "room_name": "书房",
        "role": role,
        "in_gateway": True,
        "in_cloud": True,
        "online": True,
    }


def test_switch_not_dropped_by_truncation():
    """开关类设备必须优先出现，不能因为排在数组后面就被截掉。

    真实数据里 185 台设备中「小米书房无线开关（双开）」排第 156 位。
    """
    # 前面堆 100 个传感器，开关放最后 —— 模拟真实的排序
    devs = [_mk_dev(i, "sensor") for i in range(100)]
    devs.append(_mk_dev(999, "wall_switch", "小米书房无线开关（双开）"))

    profile = {"home_name": "测试", "device_count": len(devs), "devices": devs}
    ctx = home_profile.compact_prompt_context(profile, max_devices=20)

    assert "小米书房无线开关（双开）" in ctx, "开关被传感器挤出视野了"


def test_truncation_is_disclosed():
    """截断时必须告诉 AI「还有多少台没列出来」。

    不说的话，AI 会把「我没看到」说成「不存在」—— 这正是用户遇到的那句回答。
    """
    devs = [_mk_dev(i, "sensor") for i in range(100)]
    profile = {"home_name": "测试", "device_count": len(devs), "devices": devs}

    ctx = home_profile.compact_prompt_context(profile, max_devices=10)
    assert "另有" in ctx and "没列出来" in ctx, "没告知截断，AI 会断言「没有这台设备」"
    assert "90" in ctx, "要给出具体数量"
    # 还要明确禁止「断言不存在」
    assert "不要断言" in ctx or "不要" in ctx


def test_no_truncation_no_noise():
    """设备没超上限时不该出现截断提示（别给 AI 添噪音）。"""
    devs = [_mk_dev(i, "sensor") for i in range(5)]
    profile = {"home_name": "测试", "device_count": 5, "devices": devs}
    ctx = home_profile.compact_prompt_context(profile, max_devices=20)
    assert "没列出来" not in ctx


# ---------------------------------------------------------------- 凭空学偏好

class _FakeStore:
    def __init__(self, managed, audits=()):
        self._managed = managed
        self._audits = list(audits)

    def list_managed_automations(self, include_deleted=False):
        if include_deleted:
            return list(self._managed)
        return [m for m in self._managed if m.get("status") == "active"]

    def list_audit_logs(self, limit=5000, action=None):
        return [a for a in self._audits if action is None or a.get("action") == action]

    def list_learned_rules(self, only_enabled=False):
        return []

    def add_learned_rule(self, *a, **kw):
        self.saved = getattr(self, "saved", [])
        self.saved.append((a, kw))
        return 1


def _mk_managed(mid: str, name: str, *, value: bool, status="deleted") -> dict:
    return {
        "id": mid, "name": name, "status": status, "enabled": False,
        "blueprint": {
            "triggers": [{"did": "did1"}],
            "actions": [{"did": "did2", "value": value}],
        },
    }


def _enable_audit(mid: str) -> dict:
    return {"action": "toggle_managed", "target_id": mid, "detail": {"enable": True}}


def test_test_artifact_deletion_teaches_nothing(monkeypatch):
    """测试场景被回收，不能变成「这家人不喜欢自动开设备」。

    用户看到的原文就是：
      「用户删除了 1 条你建的『自动开设备』规则（『[AP] TEST 米家模式验证』）」
    """
    fake = _FakeStore(
        managed=[_mk_managed("a1", "[AP] TEST 米家模式验证", value=True)],
        audits=[_enable_audit("a1")],
    )
    monkeypatch.setattr(learning, "store", fake)

    r = learning.scan_user_feedback(min_evidence=1)
    assert r["learned"] == [], f"不该学出规则，实际学到：{r['learned']}"
    assert not getattr(fake, "saved", [])


def test_never_enabled_deletion_teaches_nothing(monkeypatch):
    """从没启用过就被删的，不算用户不满（部署默认就是停用）。"""
    fake = _FakeStore(managed=[_mk_managed("b1", "书房开灯", value=True)], audits=[])
    monkeypatch.setattr(learning, "store", fake)

    r = learning.scan_user_feedback(min_evidence=1)
    assert r["learned"] == []


def test_real_deletion_still_teaches(monkeypatch):
    """反过来：用户真启用过、真删了，这条负反馈要保留（别修过头）。"""
    fake = _FakeStore(
        managed=[_mk_managed("c1", "书房无人关灯", value=False)],
        audits=[_enable_audit("c1")],
    )
    monkeypatch.setattr(learning, "store", fake)

    r = learning.scan_user_feedback(min_evidence=1)
    assert r["learned"], "真实删除应该仍然学出一条规则"
    assert "自动关设备" in r["learned"][0]["title"]


def test_disabled_test_artifact_teaches_nothing(monkeypatch):
    """停用这条路径同样要排除测试产物。"""
    m = _mk_managed("d1", "[AP] TEST 部署验证", value=True, status="active")
    m["enabled"] = False
    fake = _FakeStore(managed=[m], audits=[_enable_audit("d1")])
    monkeypatch.setattr(learning, "store", fake)

    r = learning.scan_user_feedback(min_evidence=1)
    assert r["learned"] == []


# ---------------------------------------------------------------- 注入 & key 编译

def test_mihome_caps_picks_device_by_user_words():
    """按用户原话挑设备时，要挑中「书房无线开关」而不是随便一台无线开关。

    踩过的坑：用「无线开关」这个核心词比，家里 6 台全命中，
    结果书房那台被 max_devices 挤出去，注入的全是次卧/餐厅的。
    """
    from app import device_facts, mihome_scene_ids

    fake_tca = {
        "xiaomi.remote.mcn002": {"launch": [
            {"sc_id": 62119, "key": "event.xiaomi.remote.mcn002.2.1012",
             "value": {"sub_props": {"attr": [
                 {"key": "prop.xiaomi.remote.mcn002.2.2", "value": 0, "value_type": 1}]}},
             "value_type": 6, "name": "单击左键"},
            {"sc_id": 62120, "key": "event.xiaomi.remote.mcn002.2.1012",
             "value": {"sub_props": {"attr": [
                 {"key": "prop.xiaomi.remote.mcn002.2.2", "value": 1, "value_type": 1}]}},
             "value_type": 6, "name": "单击右键"},
        ], "action_list": []},
        "lumi.remote.mcn001": {"launch": [
            {"sc_id": 16937, "key": "event.lumi.remote.mcn001.3.1012",
             "value": True, "value_type": 5, "name": "单击"},
        ], "action_list": []},
    }
    import pytest
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(mihome_scene_ids, "_models", lambda: fake_tca)
        profile = {"devices": [
            {"did": "d1", "name": "小米无线开关-次卧", "model": "lumi.remote.mcn001",
             "role": "wall_switch", "room_name": "次卧"},
            {"did": "d2", "name": "小米无线开关-餐厅", "model": "lumi.remote.mcn001",
             "role": "wall_switch", "room_name": "餐厅"},
            {"did": "d3", "name": "小米书房无线开关（双开）", "model": "xiaomi.remote.mcn002",
             "role": "wall_switch", "room_name": "书房"},
        ]}
        txt = device_facts.mihome_caps_for_ai(
            profile, user_text="书房无线开关双开版右键单击打开书房灯")
        heads = [l for l in txt.split("\n") if l.startswith("### ")]
        assert heads and "书房无线开关" in heads[0], f"书房那台没排第一：{heads}"
        # 左右键都要在，且标出区分值
        assert "单击左键" in txt and "单击右键" in txt
        assert "attr[].value=0" in txt and "attr[].value=1" in txt


def test_trigger_by_key_prefers_event(monkeypatch):
    """AI 给 key 时按 key 编译，不靠 siid/piid 猜。

    用户报的错：AI 输出 prop.2.1=1（遥控器的「按键类型」属性），
    编译直接抛 SceneIdUnknown。真实坐标是 event.2.1012 + attr=1。
    """
    from app import compiler, mihome_scene_ids

    fake = {"xiaomi.remote.mcn002": {"launch": [
        {"sc_id": 62120, "key": "event.xiaomi.remote.mcn002.2.1012",
         "value": {"sub_props": {"attr": [
             {"key": "prop.xiaomi.remote.mcn002.2.2", "value": 1, "value_type": 1}]}},
         "value_type": 6, "name": "单击右键"},
    ], "action_list": []}}
    monkeypatch.setattr(mihome_scene_ids, "_models", lambda: fake)

    dev = {"did": "blt.3.0testdevice0000", "name": "小米书房无线开关（双开）",
           "model": "xiaomi.remote.mcn002"}
    val = {"sub_props": {"attr": [
        {"key": "prop.xiaomi.remote.mcn002.2.2", "value": 1, "value_type": 1}]}}
    node = compiler._mihome_trigger_by_key(dev, "event.2.1012", val, "")
    assert node["key"] == "event.2.1012"
    assert node["sc_id"] == 62120
    assert node["value_type"] == 6
    assert node["value_json"]["sub_props"]["attr"][0]["value"] == 1


def test_trigger_by_key_rejects_prop_for_remote(monkeypatch):
    """反证：遥控器用 prop.2.1 应该明确报错，而不是静默产出坏场景。"""
    from app import compiler, mihome_scene_ids

    fake = {"xiaomi.remote.mcn002": {"launch": [
        {"sc_id": 62120, "key": "event.xiaomi.remote.mcn002.2.1012",
         "value": True, "value_type": 6, "name": "单击右键"},
    ], "action_list": []}}
    monkeypatch.setattr(mihome_scene_ids, "_models", lambda: fake)

    dev = {"did": "d", "name": "遥控器", "model": "xiaomi.remote.mcn002"}
    import pytest
    with pytest.raises(mihome_scene_ids.SceneIdUnknown):
        compiler._mihome_trigger_by_key(dev, "prop.2.1", 1, "")


def test_prompt_tells_ai_to_use_key():
    """提示词必须告诉 AI「优先用 key，别用 siid/piid 猜」。"""
    from app import planner

    # ① 结构化 schema 里要能表达「event + key + sub_props」
    doc = str(planner.SPEC_SCHEMA_DOC)
    assert "key" in doc, "schema 缺 key 字段，AI 只能填 siid/piid"
    assert "event" in doc
    assert "sub_props" in doc, "没说明左右键怎么区分"

    # ② 系统提示词里要有「优先用 key、别猜 siid/piid」的明文约束
    msgs = planner._build_messages("测试", {"devices": []})
    sys_txt = msgs[0]["content"]
    assert "key" in sys_txt
    assert "event" in sys_txt
    assert any(w in sys_txt for w in ("不要用", "别用", "不要", "猜")), \
        "提示词没告诉 AI 别自己猜坐标"
