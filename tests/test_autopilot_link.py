"""自动接管中枢的测试。

重点不在「能连上」（那要真网关），而在**不会把取码接口打爆**：
节流、退避、失败上限、以及「哪些信号才允许打破节流」。
这几条一旦写错，用户会看到「一直重连、一直失败」或者账号被风控。
"""
from __future__ import annotations

import pytest

from app import autopilot_link, config, xiaomi_cloud
from app.central_link.client import LinkError, PasscodeRejected
from app.gateway import GatewayBusinessError, _is_business_error


@pytest.fixture(autouse=True)
def _reset_state():
    """每个用例都从干净状态开始 —— 模块级状态不清会互相污染。"""
    autopilot_link._STATE.update({
        "hub_did": "", "last_fetch_at": 0.0, "failures": 0,
        "last_error": "", "running": False,
    })
    yield


# ---------------------------------------------------------------- 业务错误识别
@pytest.mark.parametrize("code", [-10002, -10003, -10004, -10005, -10006])
def test_business_error_recognized(code):
    exc = LinkError('{"code": %d, "message": "Invalid node parameter:x,Invalid operator"}' % code)
    assert _is_business_error(exc) is True


@pytest.mark.parametrize("text", [
    "中枢网关未连接",
    "getGraphList 调用超时（10.0s）",
    "连接断开：no close frame received",
    "",
])
def test_connection_error_not_mistaken_for_business(text):
    """连接层错误绝不能被当成业务错误 —— 那会跳过重连，让连接永远修不好。"""
    assert _is_business_error(LinkError(text)) is False


def test_business_error_with_unknown_code_is_not_business():
    """没见过的错误码按「连接问题」处理，宁可多一次重连也别误判。"""
    assert _is_business_error(LinkError('{"code": -99999, "message": "x"}')) is False


def test_business_error_bad_json():
    assert _is_business_error(LinkError('{not json')) is False


# ---------------------------------------------------------------- 前置条件
@pytest.mark.asyncio
async def test_skipped_when_auto_connect_disabled(monkeypatch):
    config.save({"gateway": {"auto_connect": False}})
    monkeypatch.setattr(xiaomi_cloud, "logged_in", lambda: True)
    res = await autopilot_link.auto_connect(reason="test")
    assert res["ok"] is False and res["skipped"] is True
    assert "自动连接已关闭" in res["message"]


@pytest.mark.asyncio
async def test_force_ignores_auto_connect_off(monkeypatch):
    """用户手动点按钮 = 明确意图，优先于「自动连接关闭」这个偏好。"""
    config.save({"gateway": {"auto_connect": False, "hub_did": "h1", "host": "1.2.3.4"}})
    monkeypatch.setattr(xiaomi_cloud, "logged_in", lambda: True)

    async def fake_connect(**kw):
        return {"connected": True, "host": kw.get("host"), "port": 80}

    from app.gateway import manager as gwm
    monkeypatch.setattr(gwm(), "connect", fake_connect)
    res = await autopilot_link.auto_connect(reason="manual", force=True)
    assert res["ok"] is True


@pytest.mark.asyncio
async def test_skipped_when_not_logged_in(monkeypatch):
    monkeypatch.setattr(xiaomi_cloud, "logged_in", lambda: False)
    res = await autopilot_link.auto_connect()
    assert res["ok"] is False and res["skipped"] is True
    assert "未登录" in res["message"]


@pytest.mark.asyncio
async def test_skipped_when_already_connected(monkeypatch):
    monkeypatch.setattr(xiaomi_cloud, "logged_in", lambda: True)
    from app.gateway import manager as gwm
    monkeypatch.setattr(gwm(), "status", lambda: {"connected": True, "host": "1.2.3.4"})
    res = await autopilot_link.auto_connect()
    assert res["ok"] is True and res["skipped"] is True


# ---------------------------------------------------------------- 没有中枢
@pytest.mark.asyncio
async def test_no_hub_found_is_explained(monkeypatch):
    """家里没中枢不是错误，要说清「哪些功能不受影响」。"""
    config.save({"gateway": {"hub_did": "", "host": ""}})
    monkeypatch.setattr(xiaomi_cloud, "logged_in", lambda: True)
    monkeypatch.setattr(xiaomi_cloud, "find_hubs", lambda: [])
    from app.gateway import manager as gwm
    monkeypatch.setattr(gwm(), "status", lambda: {"connected": False})

    res = await autopilot_link.auto_connect()
    assert res["ok"] is False
    assert "没有找到中枢网关" in res["message"]
    assert "不受影响" in res["message"]


@pytest.mark.asyncio
async def test_hub_found_but_no_lan_ip(monkeypatch):
    """识别到网关但没局域网 IP 时，要说清怎么办，别只说失败。"""
    config.save({"gateway": {"hub_did": "", "host": ""}})
    monkeypatch.setattr(xiaomi_cloud, "logged_in", lambda: True)
    monkeypatch.setattr(xiaomi_cloud, "find_hubs", lambda: [
        {"did": "h1", "name": "中枢", "localip": ""}
    ])
    from app.gateway import manager as gwm
    monkeypatch.setattr(gwm(), "status", lambda: {"connected": False})

    res = await autopilot_link.auto_connect()
    assert res["ok"] is False
    assert "局域网 IP" in res["message"]
    assert res["hub_did"] == "h1"


# ---------------------------------------------------------------- 节流
@pytest.mark.asyncio
async def test_throttle_reuses_within_window(monkeypatch):
    """窗口内不该重新取码 —— 这是「不打爆接口」的核心。"""
    config.save({"gateway": {"hub_did": "h1", "host": "1.2.3.4"}})
    monkeypatch.setattr(xiaomi_cloud, "logged_in", lambda: True)

    calls = {"n": 0}

    async def fake_connect(**kw):
        calls["n"] += 1
        return {"connected": True}

    from app.gateway import manager as gwm
    monkeypatch.setattr(gwm(), "status", lambda: {"connected": False})
    monkeypatch.setattr(gwm(), "connect", fake_connect)

    # 第一次：取码
    r1 = await autopilot_link.auto_connect(reason="first")
    assert r1["ok"] is True
    assert calls["n"] == 1
    assert r1["reused_passcode"] is False

    # 模拟连接又掉了，立刻再连：应复用旧码，不重新取
    r2 = await autopilot_link.auto_connect(reason="second")
    assert r2["ok"] is True
    assert r2["reused_passcode"] is True


@pytest.mark.asyncio
async def test_passcode_rejection_allows_immediate_refetch(monkeypatch):
    """码被网关拒绝是唯一允许「立刻打破节流」的信号。

    不打破的话会死循环：一直拿同一个死码重试，用户永远看到「登录码过期」。
    """
    config.save({"gateway": {"hub_did": "h1", "host": "1.2.3.4"}})
    monkeypatch.setattr(xiaomi_cloud, "logged_in", lambda: True)

    seq = [PasscodeRejected("拒绝"), {"connected": True}]

    async def fake_connect(**kw):
        item = seq.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    from app.gateway import manager as gwm
    monkeypatch.setattr(gwm(), "status", lambda: {"connected": False})
    monkeypatch.setattr(gwm(), "connect", fake_connect)

    r1 = await autopilot_link.auto_connect(reason="first")
    assert r1["ok"] is False and r1.get("retryable") is True

    # 被拒后 last_fetch_at 归零 → 下一次不会走「复用」分支
    r2 = await autopilot_link.auto_connect(reason="second")
    assert r2["ok"] is True
    assert r2["reused_passcode"] is False


@pytest.mark.asyncio
async def test_generic_failure_keeps_throttle(monkeypatch):
    """普通网络失败**不能**打破节流 —— 否则网络抖一下就打一次云端接口。"""
    config.save({"gateway": {"hub_did": "h1", "host": "1.2.3.4"}})
    monkeypatch.setattr(xiaomi_cloud, "logged_in", lambda: True)

    seq = [LinkError("连接超时"), {"connected": True}]

    async def fake_connect(**kw):
        item = seq.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    from app.gateway import manager as gwm
    monkeypatch.setattr(gwm(), "status", lambda: {"connected": False})
    monkeypatch.setattr(gwm(), "connect", fake_connect)

    await autopilot_link.auto_connect(reason="first")
    before = autopilot_link._STATE["last_fetch_at"]
    assert before > 0
    r2 = await autopilot_link.auto_connect(reason="second")
    assert r2["ok"] is True
    assert r2["reused_passcode"] is True   # 仍在窗口内，复用旧码
    assert autopilot_link._STATE["last_fetch_at"] == before   # 没有重新取码


# ---------------------------------------------------------------- 失败上限
@pytest.mark.asyncio
async def test_gives_up_after_max_attempts(monkeypatch):
    """连续失败到上限就停手，别无限重试。"""
    config.save({"gateway": {"hub_did": "h1", "host": "1.2.3.4"}})
    monkeypatch.setattr(xiaomi_cloud, "logged_in", lambda: True)

    async def fake_connect(**kw):
        raise LinkError("一直失败")

    from app.gateway import manager as gwm
    monkeypatch.setattr(gwm(), "status", lambda: {"connected": False})
    monkeypatch.setattr(gwm(), "connect", fake_connect)

    for _ in range(autopilot_link.MAX_ATTEMPTS):
        await autopilot_link.auto_connect(reason="t")

    res = await autopilot_link.auto_connect(reason="t")
    assert res["ok"] is False
    assert f"连续失败 {autopilot_link.MAX_ATTEMPTS} 次" in res["message"]
    assert "手动" in res["message"]


@pytest.mark.asyncio
async def test_backoff_grows(monkeypatch):
    """退避要递增，不能固定间隔死磕。"""
    config.save({"gateway": {"hub_did": "h1", "host": "1.2.3.4"}})
    monkeypatch.setattr(xiaomi_cloud, "logged_in", lambda: True)

    async def fake_connect(**kw):
        raise LinkError("失败")

    from app.gateway import manager as gwm
    monkeypatch.setattr(gwm(), "status", lambda: {"connected": False})
    monkeypatch.setattr(gwm(), "connect", fake_connect)

    delays = []
    for _ in range(3):
        r = await autopilot_link.auto_connect(reason="t")
        delays.append(r.get("retry_after") or 0)
    assert delays[0] < delays[1] < delays[2]
    assert all(d <= autopilot_link.BACKOFF_CAP for d in delays)


# ---------------------------------------------------------------- 状态
def test_status_never_leaks_passcode():
    """状态接口里绝不能出现登录码 —— 它只该在调用栈里流转。"""
    autopilot_link._STATE.update({"hub_did": "h1", "last_fetch_at": 0.0})
    st = autopilot_link.status()
    assert "code" not in st
    assert "passcode" not in st
    assert set(st) == {
        "hub_did", "running", "failures", "last_error",
        "seconds_since_fetch", "cooldown_left",
    }


def test_invalidate_passcode_clears_cache():
    """作废后必须能立刻重新取码（由 fetch_passcode 的窗口判断生效）。"""
    xiaomi_cloud._LAST_PASSCODE.update({"did": "h1", "code": "123456", "at": 1.0})
    xiaomi_cloud._PASSCODE_AT = 999999.0
    xiaomi_cloud.invalidate_passcode("h1")
    assert xiaomi_cloud._PASSCODE_AT == 0.0
    assert xiaomi_cloud._LAST_PASSCODE["code"] == ""


def test_invalidate_passcode_ignores_other_hub():
    """别把别的网关的码作废了。"""
    xiaomi_cloud._LAST_PASSCODE.update({"did": "hub-A", "code": "111111", "at": 1.0})
    xiaomi_cloud._PASSCODE_AT = 999999.0
    xiaomi_cloud.invalidate_passcode("hub-B")
    assert xiaomi_cloud._PASSCODE_AT == 999999.0
    assert xiaomi_cloud._LAST_PASSCODE["code"] == "111111"


# ---------------------------------------------------------------- 真实错误码
def test_real_gateway_error_codes():
    """这些码都是从真机日志里抄下来的，别再改错。"""
    real = [
        (-10002, '{"code": -10002, "message": "Invalid node parameter:deviceInput179592206036101,Invalid operator"}'),
        (-10004, '{"code": -10004, "message": "Load file /data/share/custom/autoLocal//graphs/9999999999999.jsonz error: 2"}'),
    ]
    for code, text in real:
        assert _is_business_error(LinkError(text)) is True, f"{code} 应该被认成业务错误"


def test_graph_not_found_is_business_error():
    """图不存在（-10004）是业务错误，不是连接问题 —— 别触发重连。"""
    exc = LinkError('{"code": -10004, "message": "Load file /x/graphs/1.jsonz error: 2"}')
    assert _is_business_error(exc) is True
