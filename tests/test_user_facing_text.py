"""两个「面向用户」的缺陷。

用户反馈（2026-11-29 13:57）：

1. 预览页的触发条件直接把内部 JSON 糊出来了：
   「小米书房无线开关（双开）」= {'sub_props': {'attr': [{'key': ...
   —— 数据是对的，但那是内部实现，用户看不懂。

2. 在米家 App 里手动删掉自动化后，网页列表仍显示「已启用」。
   —— 本地数据库只知道「我建过」，不知道「现在还活着」。
"""
from __future__ import annotations

import pytest

from app import compiler, main, planner, store


# ------------------------------------------------------------ 1. 人话渲染

_SUB_PROPS = {
    "sub_props": {
        "attr": [{"key": "prop.xiaomi.remote.mcn002.2.2", "value": 1, "value_type": 1}],
        "express": 0,
    }
}

_REMOTE = {"did": "d1", "name": "小米书房无线开关（双开）", "model": "xiaomi.remote.mcn002"}


def test_human_trigger_uses_node_name():
    """有节点名（来自米家 TCA 的中文文案）时直接用，不碰 value。"""
    node = {"name": "小米书房无线开关（双开） 单击右键"}
    got = compiler._human_trigger(node, _REMOTE, _SUB_PROPS)
    assert got == "「小米书房无线开关（双开） 单击右键」"
    assert "sub_props" not in got
    assert "attr" not in got


def test_human_trigger_never_leaks_dict():
    """没有节点名也不能把 dict str() 出来。"""
    got = compiler._human_trigger({}, _REMOTE, _SUB_PROPS)
    assert "sub_props" not in got
    assert "attr" not in got
    assert "小米书房无线开关" in got


def test_fmt_val_handles_dict():
    """`_fmt_val` 是所有描述文本的公共出口，字典必须在这里被拦住。"""
    out = compiler._fmt_val(_SUB_PROPS)
    assert "sub_props" not in out
    assert "attr" not in out
    assert "{" not in out and "'" not in out
    # 左右键能区分（值 1 = 右键）
    assert "1" in out


def test_fmt_val_keeps_normal_values():
    """别修过头：布尔和字符串仍按原样翻译。"""
    assert compiler._fmt_val(True) == "是"
    assert compiler._fmt_val(False) == "否"
    assert compiler._fmt_val("on") == "on"
    assert compiler._fmt_val(3) == "3"


def test_fmt_val_handles_list():
    """灯类动作的 value 可能是列表（["on","smooth",500]）。"""
    out = compiler._fmt_val(["on", "smooth", 500])
    assert "on" in out
    assert "[" not in out


def test_preview_summary_is_human_readable(monkeypatch):
    """整条链路：编译出来的 human_summary.trigger 不能含内部结构。"""
    from app import mihome_scene_ids

    fake = {"xiaomi.remote.mcn002": {"launch": [
        {"sc_id": 62120, "key": "event.xiaomi.remote.mcn002.2.1012",
         "value": _SUB_PROPS, "value_type": 6, "name": "单击右键"},
    ], "action_list": []}}
    monkeypatch.setattr(mihome_scene_ids, "_models", lambda: fake)

    trig = compiler._mihome_trigger_by_key(_REMOTE, "event.2.1012", _SUB_PROPS, "")
    desc = compiler._human_trigger(trig, _REMOTE, _SUB_PROPS)
    assert desc == "「小米书房无线开关（双开） 单击右键」"


# ------------------------------------------------------------ 2. 云端核对

class _FakeGw:
    def status(self):
        return {"state": "connected", "connected": True}


def _mk_managed(mid="ap_x", sid="9999999999000000001", status="active", enabled=True):
    return {
        "id": mid, "name": "[AP] 书房无线开关右键单击开书房灯",
        "placement": "mihome_only", "mihome_scene_id": sid, "gateway_gid": None,
        "enabled": enabled, "status": status, "blueprint": {}, "human_summary": {},
        "compiled": {},
    }


def test_list_marks_gone_when_cloud_scene_missing(monkeypatch):
    """云端查不到这个 scene_id → 标 gone，并落库。

    用户看到的现象：米家里删了，网页还显示「已启用」。
    """
    item = _mk_managed()
    monkeypatch.setattr(store, "get_home_profile", lambda: {"home_id": "h1"})
    monkeypatch.setattr(store, "list_managed_automations", lambda include_deleted=False: [dict(item)])
    monkeypatch.setattr(main.xiaomi_cloud, "scene_list", lambda hid: [])  # 云端已空
    marked: list[str] = []
    monkeypatch.setattr(store, "mark_managed_gone", lambda mid: marked.append(mid))

    res = __import__("asyncio").run(main.automations_list())

    assert res["cloud_verified"] is True
    assert res["items"][0]["verify_state"] == "gone"
    assert res["items"][0]["gone"] is True
    assert marked == ["ap_x"], "发现云端没了就必须落库，否则下次还是显示已启用"


def test_list_keeps_alive_when_cloud_scene_exists(monkeypatch):
    """反向：云端还在就不能误标 gone。"""
    item = _mk_managed()
    monkeypatch.setattr(store, "get_home_profile", lambda: {"home_id": "h1"})
    monkeypatch.setattr(store, "list_managed_automations", lambda include_deleted=False: [dict(item)])
    monkeypatch.setattr(main.xiaomi_cloud, "scene_list",
                        lambda hid: [{"scene_id": "9999999999000000001"}])
    marked: list[str] = []
    monkeypatch.setattr(store, "mark_managed_gone", lambda mid: marked.append(mid))

    res = __import__("asyncio").run(main.automations_list())

    assert res["items"][0]["verify_state"] == "alive"
    assert not res["items"][0].get("gone")
    assert marked == []


def test_list_does_not_lie_when_cloud_unreachable(monkeypatch):
    """云端查不了时不能谎报「已删除」——那是更糟的误判。"""
    item = _mk_managed()
    monkeypatch.setattr(store, "get_home_profile", lambda: {"home_id": "h1"})
    monkeypatch.setattr(store, "list_managed_automations", lambda include_deleted=False: [dict(item)])

    def boom(hid):
        raise RuntimeError("network down")

    monkeypatch.setattr(main.xiaomi_cloud, "scene_list", boom)
    marked: list[str] = []
    monkeypatch.setattr(store, "mark_managed_gone", lambda mid: marked.append(mid))

    res = __import__("asyncio").run(main.automations_list())

    assert res["cloud_verified"] is False
    assert res["items"][0]["verify_state"] == "unknown"
    assert not res["items"][0].get("gone")
    assert marked == []


def test_list_verify_false_skips_cloud(monkeypatch):
    """verify=false 时不碰云端（离线场景）。"""
    item = _mk_managed()
    monkeypatch.setattr(store, "list_managed_automations", lambda include_deleted=False: [dict(item)])

    def boom(hid):
        raise AssertionError("不该调用云端")

    monkeypatch.setattr(main.xiaomi_cloud, "scene_list", boom)
    res = __import__("asyncio").run(main.automations_list(verify=False))
    assert res["items"][0]["id"] == "ap_x"
    assert "verify_state" not in res["items"][0]


def test_toggle_refuses_gone_with_clear_message(monkeypatch):
    """gone 的记录不能启停，且报错要说人话（不是栈信息）。"""
    monkeypatch.setattr(store, "get_managed_automation",
                        lambda mid: _mk_managed(status="gone", enabled=False))
    with pytest.raises(ValueError) as ei:
        __import__("asyncio").run(planner.toggle_managed("ap_x", True))
    msg = str(ei.value)
    assert "米家" in msg
    assert "清理记录" in msg


def test_mark_gone_uses_gone_not_deleted():
    """`gone` 不能复用 `deleted`：deleted 会被偏好学习当成用户负反馈。

    用户在米家删的属于外部变更，不该反过来教系统「这家人不喜欢这类自动化」。
    """
    import inspect

    src = inspect.getsource(store.mark_managed_gone)
    assert '"gone"' in src
    assert '"deleted"' not in src
