"""MCP 服务的端到端测试。

这里刻意用**真的 MCP 客户端**（`mcp.client.streamable_http`）去打真起的 uvicorn，
而不是拿 TestClient 假装一下 —— 因为最容易出错的地方恰恰是传输层：
挂载路径被 Mount 剥掉前缀、stateless 会话握手、`Accept` 头要求、
JSON-RPC 的 initialize 往返。这些用 TestClient 调内部函数是测不出来的。

跑法：pytest tests/test_mcp_server.py -v
"""
from __future__ import annotations

import json
import logging
import socket
import threading
import time
from contextlib import asynccontextmanager
from typing import Any

import pytest
import uvicorn

from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client


# ---------------------------------------------------------------- 起一个真的服务
def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@asynccontextmanager
async def _live_server(token: str = ""):
    """在后台线程里跑 uvicorn，yield base_url，退出时干净关掉。"""
    from app.main import app

    port = _free_port()
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(config)
    th = threading.Thread(target=server.run, daemon=True)
    th.start()
    # 等端口真的能连上再往下走，别用 sleep 猜
    deadline = time.time() + 20
    while time.time() < deadline:
        if server.started:
            break
        time.sleep(0.05)
    else:
        raise RuntimeError("uvicorn 没能在 20 秒内起来")
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        th.join(timeout=10)


@asynccontextmanager
async def _mcp_session(base_url: str, token: str = "", path: str = "/mcp"):
    headers = {"Authorization": f"Bearer {token}"} if token else None
    async with streamablehttp_client(f"{base_url}{path}", headers=headers) as (r, w, _):
        async with ClientSession(r, w) as sess:
            await sess.initialize()
            yield sess


def _payload(res: Any) -> dict[str, Any]:
    """工具返回的是 CallToolResult，结构化数据可能在 structuredContent 或 text 里。"""
    if getattr(res, "structuredContent", None):
        sc = res.structuredContent
        # FastMCP 会把返回值包一层 {"result": ...}
        return sc.get("result", sc) if isinstance(sc, dict) else sc
    for c in getattr(res, "content", []) or []:
        if getattr(c, "type", "") == "text":
            try:
                return json.loads(c.text)
            except (TypeError, ValueError):
                return {"raw": c.text}
    return {}


# ---------------------------------------------------------------- 测试
@pytest.fixture(autouse=True)
def _mcp_on():
    """除了专门测「关掉开关」的那条，其余用例默认把 MCP 打开。

    开关默认是 false（这是安全默认值），但绝大多数用例要测的是工具行为，
    不是开关本身，所以统一在这里打开，避免每个用例都写一遍。
    """
    from app import config

    config.save({"mcp": {"enabled": True}})
    yield


@pytest.mark.asyncio
async def test_mcp_handshake_and_tools(isolated_data_dir):
    """握手 + 列工具：工具清单要齐全，且每个都有描述。"""
    async with _live_server() as base:
        async with _mcp_session(base) as sess:
            tools = (await sess.list_tools()).tools
            names = {t.name for t in tools}
            assert "get_home_overview" in names
            assert "propose_automation" in names
            assert "confirm_action" in names
            assert "list_managed_automations" in names
            assert len(tools) >= 12
            for t in tools:
                assert t.description, f"工具 {t.name} 没有描述，模型选不中它"


@pytest.mark.asyncio
async def test_mcp_read_tool_without_gateway_fails_gracefully(isolated_data_dir):
    """网关没连上时，依赖网关的工具要返回 ok=false + 中文提示，而不是抛异常断连。

    注意 `get_home_overview` 是个例外：它本来就是「没连网关也能看个大概」的入口，
    无网关时返回 ok=true + `gateway_connected=false`，这是设计而非缺陷。
    所以这里挑 `list_automations`（必须读网关）来验证优雅失败。
    """
    async with _live_server() as base:
        async with _mcp_session(base) as sess:
            data = _payload(await sess.call_tool("list_automations", {}))
            assert data.get("ok") is False
            assert "网关" in str(data.get("error") or "")

            # 概览工具反过来：必须能拿到结果，并如实说明没连网关
            ov = _payload(await sess.call_tool("get_home_overview", {}))
            assert ov.get("ok") is True
            assert ov.get("gateway_connected") is False


@pytest.mark.asyncio
async def test_mcp_confirm_action_blocked_when_write_disabled(isolated_data_dir):
    """默认不允许写：confirm_action 必须拒绝，且提示去哪开。"""
    async with _live_server() as base:
        async with _mcp_session(base) as sess:
            data = _payload(await sess.call_tool("confirm_action", {"confirm_token": "nope"}))
            assert data.get("ok") is False
            assert "允许" in str(data.get("error") or "")


@pytest.mark.asyncio
async def test_mcp_unknown_token_rejected(isolated_data_dir, monkeypatch):
    """开了写权限但 token 是假的 → 仍然拒绝（token 才是真正的凭据）。"""
    from app import config

    config.save({"mcp": {"allow_write": True}})
    async with _live_server() as base:
        async with _mcp_session(base) as sess:
            data = _payload(await sess.call_tool("confirm_action", {"confirm_token": "bogus"}))
            assert data.get("ok") is False
            assert "失效" in str(data.get("error") or "") or "缺少" in str(data.get("error") or "")


@pytest.mark.asyncio
async def test_mcp_propose_automation_needs_profile(isolated_data_dir):
    """没扫描过家庭时 propose 要给出可执行的下一步，而不是崩。"""
    async with _live_server() as base:
        async with _mcp_session(base) as sess:
            data = _payload(
                await sess.call_tool(
                    "propose_automation",
                    {
                        "name": "测试",
                        "triggers": [{"kind": "schedule", "time_hhmm": "08:00"}],
                        "actions": [{"kind": "device_prop", "did": "1", "value": True}],
                    },
                )
            )
            assert data.get("ok") is False
            assert "扫描" in str(data.get("error") or "")


@pytest.mark.asyncio
async def test_mcp_propose_returns_pending_card(isolated_data_dir, monkeypatch):
    """有家庭画像时，propose 应返回待确认卡片，且**绝不落库**。"""
    from app import compiler, planner, store, validator

    prof = {
        "home_id": "h1",
        "home_name": "测试之家",
        "devices": [
            {"did": "201", "name": "测试灯", "room_name": "测试房间2", "model": "yeelink.light.c1",
             "isOnline": True, "urn": "urn:miot-spec-v2:device:light:0000A001:yeelink-c1:1"},
        ],
        "hubs": [],
    }
    store.save_home_profile("h1", "测试之家", prof)

    called = {"deploy": 0}

    async def _no_deploy(*a, **kw):
        called["deploy"] += 1
        raise AssertionError("propose 绝不能真的部署")

    monkeypatch.setattr(planner, "deploy_plan", _no_deploy)

    # sc_id / sa_id / command 都由米家 TCA 接口给出，单测不能连云端，塞假表。
    from app import mihome_scene_ids

    fake_tca = {
        "yeelink.light.c1": {
            "launch": [],
            "action_list": [
                {"sa_id": "1", "name": "开",
                 "payload": {"command": "yeelink.light.c1.set_power",
                             "value": ["on", "smooth", 500]}},
                {"sa_id": "2", "name": "关",
                 "payload": {"command": "yeelink.light.c1.set_power",
                             "value": ["off", "smooth", 500]}},
            ],
        },
    }
    monkeypatch.setattr(mihome_scene_ids, "fetch_tca", lambda **kw: fake_tca)
    monkeypatch.setattr(mihome_scene_ids, "_models", lambda: fake_tca)

    async with _live_server() as base:
        async with _mcp_session(base) as sess:
            data = _payload(
                await sess.call_tool(
                    "propose_automation",
                    {
                        "name": "晚上开灯",
                        "triggers": [{"kind": "schedule", "time_hhmm": "20:00"}],
                        "actions": [{"kind": "device_prop", "did": "201", "value": True}],
                    },
                )
            )
            assert data.get("ok") is True, data
            pa = data.get("pending_action") or {}
            assert pa.get("kind") == "deploy_plan"
            assert pa.get("confirm_token"), "缺少 confirm_token，用户就没法确认了"
            assert called["deploy"] == 0


def test_quiet_filter_only_silences_stream_close():
    """日志过滤器必须精确：只压「连接正常关闭」这一种，真故障要照打。

    为什么专门测它：日志过滤器写宽了会把真故障一起吞掉，那比有噪音更糟 ——
    出了事翻日志什么都看不到。所以逐类断言「压什么、留什么」。
    """
    import anyio

    from app.mcp_server import _QuietStreamCloseFilter

    f = _QuietStreamCloseFilter()

    def _rec(exc):
        return logging.LogRecord(
            "x", logging.ERROR, "f", 1, "msg", None,
            (type(exc), exc, None) if exc else None,
        )

    # 正常断开：压掉
    assert f.filter(_rec(anyio.ClosedResourceError())) is False
    assert f.filter(_rec(anyio.BrokenResourceError())) is False
    # 真故障：必须保留
    assert f.filter(_rec(RuntimeError("boom"))) is True
    assert f.filter(_rec(ValueError("boom"))) is True
    assert f.filter(_rec(None)) is True

    # 确认真的挂到了 SDK 的 logger 上（只定义不挂等于没写）
    lg = logging.getLogger("mcp.server.streamable_http")
    assert any(isinstance(x, _QuietStreamCloseFilter) for x in lg.filters)


@pytest.mark.asyncio
async def test_mcp_disabled_blocks_requests(isolated_data_dir):
    """`enabled=false` 必须真的挡住请求。

    路由是启动期注册的，关开关摘不掉它，所以必须在请求路径上判一次。
    漏了这层的后果：界面上写着「未启用」，外部客户端照样能连进来调工具 ——
    那就是一个实打实的后门。这条测试专门盯这个。
    """
    from app import config

    # 显式关掉（autouse fixture 已经打开了）
    config.save({"mcp": {"enabled": False}})

    async with _live_server() as base:
        with pytest.raises(Exception):
            async with _mcp_session(base) as sess:
                await sess.list_tools()

    # 打开后同一地址就能用了 —— 证明拦住的是开关而不是别的东西
    config.save({"mcp": {"enabled": True}})
    async with _live_server() as base:
        async with _mcp_session(base) as sess:
            assert (await sess.list_tools()).tools


@pytest.mark.asyncio
async def test_mcp_requires_access_token(isolated_data_dir):
    """设了口令时，不带口令必须 401 —— 否则 MCP 就成了绕过鉴权的后门。"""
    from app import main as main_mod

    monkey_ok = main_mod._ACCESS_TOKEN
    main_mod._ACCESS_TOKEN = "secret-token-for-test"
    try:
        async with _live_server() as base:
            # 不带口令
            with pytest.raises(Exception):
                async with _mcp_session(base) as sess:
                    await sess.list_tools()
            # 带对口令
            async with _mcp_session(base, token="secret-token-for-test") as sess:
                tools = (await sess.list_tools()).tools
                assert tools
    finally:
        main_mod._ACCESS_TOKEN = monkey_ok
