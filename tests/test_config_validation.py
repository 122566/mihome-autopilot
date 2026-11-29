"""配置项校验（MCP 相关）。

原本这个文件还测「版本比较 / 更新检查」，但更新检查功能已被移除
（用户明确表示不需要），所以那部分测试一并删掉了 ——
留着会 import 一个不存在的模块，测试直接崩。
"""
from __future__ import annotations

import pytest

from app import config


# ---------------------------------------------------------------- 配置校验
def test_config_defaults_include_mcp():
    cfg = config.load()
    assert cfg["mcp"]["enabled"] is False        # 默认关闭
    assert cfg["mcp"]["allow_write"] is False    # 默认不许写
    assert cfg["mcp"]["path"] == "/mcp"


def test_config_has_no_update_section():
    """更新检查功能已移除，配置里不该再留这一段。

    留着的坏处：用户在设置页看到不存在的开关、或 API 收下一个永远不生效的键。
    """
    assert "update" not in config.load()
    assert "update" not in config.DEFAULT_CONFIG


@pytest.mark.parametrize("bad", ["/mcp x", "/api/mcp", "/static/x", "/", ""])
def test_config_rejects_bad_mcp_path(bad):
    with pytest.raises(ValueError):
        config.save({"mcp": {"path": bad}}, from_api=True)


def test_config_normalizes_mcp_path():
    saved = config.save({"mcp": {"path": "mcp/"}}, from_api=True)
    assert saved["mcp"]["path"] == "/mcp"


def test_mcp_writable_via_api():
    """MCP 是功能性设置，用户必须能在页面上改。"""
    saved = config.save({"mcp": {"enabled": True}}, from_api=True)
    assert saved["mcp"]["enabled"] is True


def test_cloud_still_forbidden_via_api():
    """护栏没被顺手放开：cloud 整段仍然禁止经 API 写。"""
    with pytest.raises(ValueError, match="安全护栏"):
        config.save({"cloud": {"allow_unmanaged_write": True}}, from_api=True)
