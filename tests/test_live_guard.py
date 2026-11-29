"""安全闸门自身的测试。

闸门写错了比没有更危险 —— 它会给人一种「有保护」的错觉，
实际却放行。所以这里逐条验证「该拦的拦住、该放的放行」。

这些用例**不读本机白名单**，全部用内联的假数据 ——
这样它们可以安全地提交到公开仓库，也不会因为本机没建白名单而失败。
"""
from __future__ import annotations

import json

import pytest

from tests.live_guard import (
    AllowlistMissing,
    UnsafeTestTarget,
    find_leftovers,
    load_allowlist,
    marked_name,
    require_readonly,
    require_test_room,
    require_writable,
)

ALLOW = {
    "test_room": "测试房间",
    "writable": {"w_lamp": "测试灯", "w_fan": "测试风扇"},
    "readonly": {"r_sensor": "人在传感器", "r_ht": "温湿度计"},
    "forbidden": {"f_hub": "测试米极桥 —— 供电/桥接设备，断电可能让网关掉线"},
}


def _profile():
    return {
        "home_id": "h1",
        "devices": [
            {"did": "w_lamp", "name": "测试灯", "room_name": "测试房间"},
            {"did": "w_fan", "name": "测试风扇", "room_name": "测试房间"},
            {"did": "r_sensor", "name": "人在传感器", "room_name": "测试房间"},
            {"did": "r_ht", "name": "温湿度计", "room_name": "测试房间"},
            {"did": "f_hub", "name": "测试米极桥", "room_name": "测试房间"},
            # 别的房间：必须被拦
            {"did": "mb_lamp", "name": "测试灯", "room_name": "测试房间2"},
            {"did": "kitchen_plug", "name": "厨房插座", "room_name": "厨房"},
            {"did": "noroom", "name": "没房间的", "room_name": None},
        ],
    }


# ---------------------------------------------------------------- 房间边界
def test_rejects_other_rooms():
    """最核心的一条：不在可测房间一律拒绝。"""
    p = _profile()
    with pytest.raises(UnsafeTestTarget, match="测试房间2"):
        require_test_room("mb_lamp", p, ALLOW)
    with pytest.raises(UnsafeTestTarget, match="厨房"):
        require_test_room("kitchen_plug", p, ALLOW)


def test_rejects_unknown_room():
    """拿不到房间名要当作不安全，不能「大概是吧」放行。"""
    with pytest.raises(UnsafeTestTarget, match="不是「测试房间」"):
        require_test_room("noroom", _profile(), ALLOW)


def test_rejects_missing_device():
    with pytest.raises(UnsafeTestTarget, match="不在家庭画像"):
        require_test_room("no_such_did", _profile(), ALLOW)


# ---------------------------------------------------------------- 禁用清单
def test_forbidden_blocked_even_in_study():
    """可测房间里的供电/摄像头设备也要拦 —— 房间对不代表能碰。"""
    with pytest.raises(UnsafeTestTarget, match="禁止用于测试"):
        require_test_room("f_hub", _profile(), ALLOW)


def test_forbidden_reason_is_specific():
    """拒绝理由要说清「为什么」，不能只说「不允许」。"""
    with pytest.raises(UnsafeTestTarget, match="供电|桥接"):
        require_test_room("f_hub", _profile(), ALLOW)


# ---------------------------------------------------------------- 白名单
def test_writable_allows_whitelisted():
    p = _profile()
    for did in ALLOW["writable"]:
        assert require_writable(did, p, ALLOW)["room_name"] == "测试房间"


def test_writable_rejects_readonly_device():
    """只读设备不能被当成可写 —— 传感器被写会污染数据。"""
    with pytest.raises(UnsafeTestTarget, match="不在可写白名单"):
        require_writable("r_sensor", _profile(), ALLOW)


def test_readonly_allows_sensors():
    p = _profile()
    for did in ALLOW["readonly"]:
        assert require_readonly(did, p, ALLOW)["room_name"] == "测试房间"


def test_readonly_rejects_writable_device():
    """反方向也要管：想用只读测试却挑了盏灯，说明意图不明确，拦下。"""
    with pytest.raises(UnsafeTestTarget, match="不是只读设备"):
        require_readonly("w_lamp", _profile(), ALLOW)


# ---------------------------------------------------------------- 白名单加载
def test_missing_allowlist_raises_not_silent(tmp_path):
    """白名单不存在时必须报错，不能静默返回空表。

    静默返回空的后果：所有设备都判「不在白名单」，测试全部跳过 ——
    「跑绿了但什么都没测」，比直接失败更糟。
    """
    with pytest.raises(AllowlistMissing, match="找不到"):
        load_allowlist(tmp_path / "nope.json")


def test_allowlist_defaults_filled(tmp_path):
    """可选字段缺了要补空默认值，别让调用方 KeyError。"""
    p = tmp_path / "a.json"
    p.write_text(
        json.dumps({"test_room": "测试房间", "writable": {"x": "灯"}}), encoding="utf-8"
    )
    got = load_allowlist(p)
    assert got["test_room"] == "测试房间"
    assert got["readonly"] == {}
    assert got["forbidden"] == {}


def test_allowlist_requires_test_room(tmp_path):
    """`test_room` 必须由用户显式声明，不能有默认值。

    以前默认成「测试房间」—— 那是作者自己家的房间名。别的用户家里没有这个房间，
    默认值等于把一条别人家的规矩强加给他。现在缺了就直接拒。
    """
    p = tmp_path / "a.json"
    p.write_text(json.dumps({"writable": {"x": "灯"}}), encoding="utf-8")
    with pytest.raises(AllowlistMissing, match="test_room"):
        load_allowlist(p)


def test_allowlist_rejects_non_object(tmp_path):
    p = tmp_path / "a.json"
    p.write_text("[1,2,3]", encoding="utf-8")
    with pytest.raises(AllowlistMissing, match="JSON 对象"):
        load_allowlist(p)


# ---------------------------------------------------------------- 命名与回收
def test_marked_name_gets_mark():
    assert "TEST" in marked_name("测试灯开关验证")
    # 已有标记的不重复加
    assert marked_name("TEST 已有标记") == "TEST 已有标记"
    assert marked_name("") == "TEST 未命名"


def test_find_leftovers():
    autos = [
        {"name": "[AP] TEST 测试灯开关验证"},
        {"name": "[AP] 测试房间2关灯"},          # 用户手建的，绝不能算残留
        {"name": "[AP] TEST 风扇档位"},
    ]
    left = find_leftovers(autos)
    assert len(left) == 2
    assert all("TEST" in a["name"] for a in left)


def test_find_leftovers_empty():
    assert find_leftovers([{"name": "[AP] 测试房间2关灯"}]) == []
    assert find_leftovers([]) == []


# ---------------------------------------------------------------- 无私人数据
def test_guard_module_has_no_real_device_ids():
    """闸门模块本身不能含真实 did —— 它是要提交到公开仓库的。

    这条测试是给未来的自己看的：一旦有人图省事把设备表塞回 live_guard.py，
    这里会立刻红掉，提醒他数据该放 TESTING-RULES.local.json。
    """
    from pathlib import Path

    src = Path(__file__).resolve().parent / "live_guard.py"
    text = src.read_text(encoding="utf-8")
    # 真实 did 的形态：纯数字串（10 位）或 lumi./blt. 前缀
    import re

    hits = re.findall(r'"(\d{9,})"', text) + re.findall(r'"(?:lumi|blt)\.\w+"', text)
    assert not hits, f"live_guard.py 里出现了疑似真实设备 did：{hits}。请移到 .local.json。"
