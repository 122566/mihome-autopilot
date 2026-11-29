"""算子（operator）白名单与编译期校验。

这张表是**真机实测**出来的，不是照抄文档 —— 网关的行为很反直觉：

    dtype=boolean → 只接受 "="        （">=" "include" "==" 全部 Invalid operator）
    dtype=int     → = != > >= < <= include between
    dtype=float   → = != > >= < <= include

网关**从不接受**：`==` `eq` `ne` `gt` `ge` `lt` `le` `not_in` `contains`

所以这里测三件事：
1. 字母算子被正确翻成符号（eq → =）
2. 与 dtype 不匹配的算子**在编译期就报错**，而不是等网关 500
3. 出口兜底层也拦得住（防止哪条生成路径漏了归一化）
"""
from __future__ import annotations

import pytest

from app.compiler import (
    OperatorError,
    _sanitize_nodes,
    normalize_operator,
    normalize_var_operator,
)


# ---------------------------------------------------------------- 字母 → 符号
@pytest.mark.parametrize("raw,expect", [
    ("eq", "="), ("==", "="),
    ("ne", "!="), ("neq", "!="), ("<>", "!="),
    ("gt", ">"), ("ge", ">="), ("gte", ">="),
    ("lt", "<"), ("le", "<="), ("lte", "<="),
])
def test_alias_normalization(raw, expect):
    """AI 爱写 eq/gt，必须翻成网关认的符号。"""
    # int 的合法集最大，用它测映射本身
    assert normalize_operator(raw, "int") == expect


def test_symbol_passthrough():
    assert normalize_operator("=", "int") == "="
    assert normalize_operator(">=", "float") == ">="


# ---------------------------------------------------------------- dtype 约束
@pytest.mark.parametrize("op", ["=", ])
def test_boolean_only_accepts_equals(op):
    assert normalize_operator(op, "boolean") == op


@pytest.mark.parametrize("op", [">=", ">", "<", "<=", "include", "!=", "between"])
def test_boolean_rejects_numeric_ops(op):
    """实测：boolean + >= 网关直接 Invalid operator。编译期就要拦住。"""
    with pytest.raises(OperatorError, match="boolean"):
        normalize_operator(op, "boolean")


@pytest.mark.parametrize("op", ["=", "!=", ">", ">=", "<", "<=", "include", "between"])
def test_int_accepts_all(op):
    assert normalize_operator(op, "int") == op


@pytest.mark.parametrize("op", ["=", "!=", ">", ">=", "<", "<=", "include"])
def test_float_accepts_all(op):
    assert normalize_operator(op, "float") == op


@pytest.mark.parametrize("alias,expect", [
    ("eq", "="), ("ne", "!="), ("gt", ">"), ("ge", ">="),
    ("lt", "<"), ("le", "<="),
])
def test_all_documented_aliases_resolve(alias, expect):
    """报告建议的映射表里每个别名都必须真的能解析成网关符号。"""
    assert normalize_operator(alias, "int") == expect


@pytest.mark.parametrize("bad", ["not_in", "contains", "not_include", "between_x"])
def test_unknown_operators_rejected(bad):
    """没有映射、也不在符号白名单里的写法，一律拒绝。"""
    with pytest.raises(OperatorError):
        normalize_operator(bad, "int")


def test_alias_mapped_but_still_illegal_for_dtype():
    """`ne` 能映射成 `!=`，但 `!=` 对 boolean 不合法 —— 映射不等于放行。

    这条是这张表最容易写错的地方：只做别名替换、不做 dtype 校验的实现
    会在这里放行一个网关必定拒绝的节点。
    """
    with pytest.raises(OperatorError, match="boolean"):
        normalize_operator("ne", "boolean")


def test_unknown_dtype_raises():
    with pytest.raises(OperatorError, match="未知的 dtype"):
        normalize_operator("=", "string")


# ---------------------------------------------------------------- 变量算子
@pytest.mark.parametrize("op", ["=", "!=", ">", ">=", "<", "<=", "between"])
def test_var_operator_accepts(op):
    assert normalize_var_operator(op) == op


def test_var_operator_alias():
    assert normalize_var_operator("eq") == "="
    assert normalize_var_operator("gt") == ">"


@pytest.mark.parametrize("bad", ["include", "contains", "not_in"])
def test_var_operator_rejects_device_only_ops(bad):
    """include 是设备属性专用，变量节点不认。"""
    with pytest.raises(OperatorError):
        normalize_var_operator(bad)


# ---------------------------------------------------------------- 出口兜底
def test_sanitize_catches_bad_operator():
    """即使某条生成路径漏了归一化，出口层也必须拦下。

    静默改值比报错危险：用户以为在比「>= 10」，实际部署成别的，
    规则行为和他想的不一样，还查不出来。
    """
    nodes = [{
        "id": "n1", "type": "deviceInput",
        "props": {"did": "d1", "siid": 2, "piid": 1,
                  "dtype": "boolean", "operator": ">=", "v1": True},
    }]
    with pytest.raises(OperatorError):
        _sanitize_nodes(nodes, {"d1": {}})


def test_sanitize_normalizes_alias():
    nodes = [{
        "id": "n1", "type": "deviceInput",
        "props": {"did": "d1", "siid": 2, "piid": 1,
                  "dtype": "int", "operator": "eq", "v1": 1},
    }]
    out = _sanitize_nodes(nodes, {"d1": {}})
    assert out[0]["props"]["operator"] == "="


def test_sanitize_fills_dtype_then_checks_operator():
    """dtype 缺失时先补 dtype，再按补出来的 dtype 校验算子。"""
    nodes = [{
        "id": "n1", "type": "deviceInput",
        "props": {"did": "d1", "siid": 2, "piid": 1,
                  "operator": "=", "v1": True},   # 没有 dtype
    }]
    out = _sanitize_nodes(nodes, {"d1": {}})
    assert out[0]["props"]["dtype"] == "boolean"
    assert out[0]["props"]["operator"] == "="


def test_sanitize_event_node_without_dtype_skips_operator_check():
    """事件类 deviceInput（有 eiid 无 piid）本来就不带 dtype，也不该被算子校验卡住。"""
    nodes = [{
        "id": "n1", "type": "deviceInput",
        "props": {"did": "d1", "siid": 2, "eiid": 1,
                  "args": [{"piid": 1, "operator": "=", "v1": "click"}]},
    }]
    out = _sanitize_nodes(nodes, {"d1": {}})
    assert "dtype" not in out[0]["props"]


# ---------------------------------------------------------------- 护栏信任锚
def test_guard_uses_ledger_not_name_prefix(monkeypatch):
    """`[AP]` 前缀不能当通行证 —— 名字是客户端可控的。

    以前有 `name.startswith("[AP]")` 的兜底，等于「谁起对了名字谁就能改」。
    现在只认台账。
    """
    from app.central_link import LinkError
    from app.gateway import manager as gwm

    monkeypatch.setattr("app.store.find_managed_by_gid", lambda gid: None)
    gw = gwm()
    # 名字带前缀，但台账里没有 → 必须拒绝
    with pytest.raises(LinkError, match="不在本项目的托管台账"):
        gw._check_managed_graph("999", "[AP] 伪造的图")


def test_guard_allows_ledger_hit(monkeypatch):
    from app.gateway import manager as gwm

    monkeypatch.setattr("app.store.find_managed_by_gid", lambda gid: {"id": "m1", "gateway_gid": gid})
    gw = gwm()
    gw._check_managed_graph("123", "随便什么名字")   # 不抛就是通过


def test_guard_allow_unmanaged_bypasses(monkeypatch):
    from app.gateway import manager as gwm

    monkeypatch.setattr("app.store.find_managed_by_gid", lambda gid: None)
    gwm()._check_managed_graph("999", "x", allow_unmanaged=True)   # 不抛
