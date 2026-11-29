"""严格布尔解析。

`bool("false")` 是 True —— 这个坑在真实设备上有后果：
「关闭自动化」的请求会被执行成「打开」。
"""
from __future__ import annotations

import pytest

from app.main import _strict_bool


@pytest.mark.parametrize("v", [True, 1, 1.0, "true", "TRUE", "1", "yes", "on", "y"])
def test_truthy(v):
    assert _strict_bool(v) is True


@pytest.mark.parametrize("v", [False, 0, 0.0, "false", "FALSE", "0", "no", "off", "n", ""])
def test_falsy(v):
    assert _strict_bool(v) is False


def test_string_false_is_false():
    """这条是核心：`bool("false")` 会返回 True，必须走白名单。"""
    assert bool("false") is True          # 证明坑存在
    assert _strict_bool("false") is False  # 我们的实现是对的


def test_none_uses_default():
    assert _strict_bool(None, default=False) is False
    assert _strict_bool(None, default=True) is True


def test_unknown_string_uses_default(caplog):
    assert _strict_bool("maybe", default=False) is False
    assert _strict_bool("maybe", default=True) is True


def test_unknown_type_uses_default():
    assert _strict_bool({"a": 1}, default=False) is False
