"""详情页文案必须是人话。

用户的原话：「展示对人不友好的说明」。具体表现是
`Status include [2]`、`触发动作 4.1 (None)` 这种原始字段直出。

这些用例锁住「不许把节点坐标、原始算子、None 直接怼给用户」。
"""
from __future__ import annotations

import pytest

from app.inspector import _describe_node, _fmt_val, _ms_text


def _node(ntype: str, props: dict, cfg: dict | None = None) -> dict:
    return {"id": "n1", "type": ntype, "props": props, "cfg": cfg or {}}


def _summ(n, dev_map=None, var_map=None) -> str:
    return _describe_node(n, dev_map or {}, var_map or {})["summary"]


# ---------------------------------------------------------------- 基础渲染
def test_fmt_val_never_json_dumps_list():
    """以前 `[2]` 会 json.dumps 成 `[2]` 直接显示，用户看不懂。"""
    assert "[" not in _fmt_val([2])
    assert "、" in _fmt_val([1, 2])


def test_fmt_val_bool_is_chinese():
    assert _fmt_val(True) == "开启"
    assert _fmt_val(False) == "关闭"


def test_fmt_val_none_not_shown_as_none():
    assert _fmt_val(None) == "空"


# ---------------------------------------------------------------- 算子
def test_operator_is_chinese():
    """`include` / `=` 要翻成「属于」「是」。"""
    n = _node("deviceInput", {"did": "d1", "siid": 2, "piid": 1,
                              "operator": "include", "v1": [2]})
    s = _summ(n, {"d1": {"name": "窗帘", "urn": "u"}})
    assert "include" not in s
    assert "属于" in s


def test_no_raw_coordinates_for_property():
    """spec 查不到时允许退回坐标，但必须有中文前缀「属性」。

    真正要禁的是裸的 `2.1`（用户完全不知道那是什么），
    「属性 2.1」至少说明这是个属性，且这种情况只在 spec 缺数据时出现。
    """
    n = _node("deviceInput", {"did": "d1", "siid": 2, "piid": 1,
                              "operator": "=", "v1": True})
    s = _summ(n, {"d1": {"name": "灯", "urn": "u"}})
    # 不能出现裸坐标（前面没有中文说明词）
    assert "· 2.1 " not in s
    assert "属性 2.1" in s   # 兜底形式允许，但要带中文前缀


# ---------------------------------------------------------------- 动作
def test_action_never_shows_none():
    """`触发动作 4.1 (None)` 是最莫名其妙的一行 —— deviceOutput 没有 value 字段。"""
    n = _node("deviceOutput", {"did": "gw", "siid": 4, "aiid": 1})
    s = _summ(n, {"gw": {"name": "网关", "urn": "u"}})
    assert "None" not in s
    assert "触发动作" not in s


def test_virtual_event_shows_event_name():
    """网关「上报虚拟事件」的 ins[].value 才是用户关心的事件名。"""
    n = _node("deviceOutput", {
        "did": "gw", "siid": 4, "aiid": 1,
        "ins": [{"piid": 1, "value": "关闭客厅摄像机"}],
    })
    s = _summ(n, {"gw": {"name": "网关", "urn": "u"}})
    assert "关闭客厅摄像机" in s


def test_virtual_event_variable_ref():
    """ins 是变量引用（没有 value 键）时，也要说明「变量内容」而不是丢掉。"""
    n = _node("deviceOutput", {
        "did": "gw", "siid": 4, "aiid": 1,
        "ins": [{"piid": 1, "id": "V123", "scope": "global"}],
    })
    s = _summ(n, {"gw": {"name": "网关", "urn": "u"}})
    assert "变量内容" in s


# ---------------------------------------------------------------- 时长
@pytest.mark.parametrize("ms,expect", [
    (0, "0 秒"),
    (500, "500 毫秒"),
    (1500, "1.5 秒"),
    (60000, "1 分钟"),
    (600000, "10 分钟"),
    (3600000, "1 小时"),
])
def test_ms_text(ms, expect):
    assert _ms_text(ms) == expect


def test_delay_reads_props_timeout_not_props_delay():
    """⚠️ delay 的时长在 props.timeout。写成 props.delay 会显示「延时等待 None」。"""
    n = _node("delay", {"timeout": 600000}, {"unit": "min", "value": 10})
    s = _summ(n)
    assert "None" not in s
    assert "10 分钟" in s


def test_delay_zero_says_no_delay():
    """0 秒延时是编译器塞的占位，说「延时 0 秒」会让人以为配错了。"""
    s = _summ(_node("delay", {"timeout": 0}))
    assert "0 秒" not in s


# ---------------------------------------------------------------- 定时
def test_alarm_empty_week_is_daily():
    """week=[] 是「每天」，不能显示成「星期 []」。"""
    n = _node("alarmClock", {"hour": 10, "minute": 0, "week": []})
    s = _summ(n)
    assert "[]" not in s
    assert "每天" in s
    assert "10:00" in s


def test_alarm_week_mapped_to_chinese():
    """网关星期 0=周日…6=周六，要转成中文而不是数字数组。"""
    n = _node("alarmClock", {"hour": 8, "minute": 30, "week": [1, 3, 5]})
    s = _summ(n)
    # 格式是「周一、三、五」，不重复写「周」
    assert s.startswith("周一、三、五")
    assert "[" not in s


# ---------------------------------------------------------------- 事件
def test_event_name_from_args():
    """虚拟事件的 args[].v1 就是事件名，优先于 spec 查询。"""
    n = _node("deviceInput", {
        "did": "d1", "siid": 2, "eiid": 1008,
        "args": [{"piid": 1, "operator": "=", "v1": "关测试灯"}],
    })
    s = _summ(n, {"d1": {"name": "开关", "urn": "u"}})
    assert "关测试灯" in s


def test_event_without_name_says_so():
    """查不到事件名时说「该型号无官方名称」，而不是编一个或显示坐标。"""
    n = _node("deviceInput", {"did": "d1", "siid": 2, "eiid": 1008})
    s = _summ(n, {"d1": {"name": "开关", "urn": "u"}})
    assert "无官方名称" in s


# ---------------------------------------------------------------- deviceGet
def test_device_get_shows_comparison():
    """deviceGet 光写「读取 XX」看不出在卡什么，要带比较条件。"""
    n = _node("deviceGet", {"did": "d1", "siid": 2, "piid": 1,
                            "operator": "=", "v1": True})
    s = _summ(n, {"d1": {"name": "灯", "urn": "u"}})
    assert "确认" in s
    assert "是" in s
