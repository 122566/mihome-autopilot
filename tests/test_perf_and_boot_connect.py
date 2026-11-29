"""连接与性能的两个缺陷。

用户反馈（2026-11-29 14:02）：「连接报错，而且现在连接很慢」。

实测拆出两个独立问题：

1. **服务重启后不会自动连网关**
   `gateway._schedule_reconnect()` 只在「连过、然后断了」时触发。
   服务重启后状态是「从未连过」→ 重连循环根本没启动 → 页面永远卡在「还没连上」。
   而手动连一下只要 0.8s —— 说明网关没坏，是没人去连。

2. **每次刷新都在打米家云**
   `/api/overview/automations` 和 `/api/automations` 各自实时拉一次 GetSceneList。
   实测冷启动 1.13s + 0.42s，一次刷新 1.5s+。
"""
from __future__ import annotations

import asyncio

import pytest

from app import main, xiaomi_cloud


# ------------------------------------------------------------ 1. 场景列表缓存

def test_scene_list_caches_within_ttl(monkeypatch):
    """TTL 内只打一次云端。"""
    calls: list[str] = []

    def fake_api(path, params=None, **kw):
        calls.append(path)
        return {"result": {"scene_info_list": [{"scene_id": "s1"}]}}

    monkeypatch.setattr(xiaomi_cloud, "_api", fake_api)
    xiaomi_cloud.invalidate_scene_cache()

    a = xiaomi_cloud.scene_list("h1")
    b = xiaomi_cloud.scene_list("h1")

    assert a == b == [{"scene_id": "s1"}]
    assert len(calls) == 1, f"TTL 内应该只请求一次，实际 {len(calls)} 次"


def test_scene_list_cache_per_home(monkeypatch):
    """不同家庭不能串缓存。"""
    calls: list[str] = []

    def fake_api(path, params=None, **kw):
        calls.append((params or {}).get("home_id"))
        return {"result": {"scene_info_list": []}}

    monkeypatch.setattr(xiaomi_cloud, "_api", fake_api)
    xiaomi_cloud.invalidate_scene_cache()

    xiaomi_cloud.scene_list("h1")
    xiaomi_cloud.scene_list("h2")
    assert calls == ["h1", "h2"]


def test_scene_list_expires_after_ttl(monkeypatch):
    """超过 TTL 要重新拉，不能永远吃旧数据。"""
    calls: list[str] = []
    monkeypatch.setattr(
        xiaomi_cloud, "_api",
        lambda path, params=None, **kw: (calls.append(1), {"result": {"scene_info_list": []}})[1],
    )
    xiaomi_cloud.invalidate_scene_cache()
    monkeypatch.setattr(xiaomi_cloud, "_SCENE_CACHE_TTL", 0.0)

    xiaomi_cloud.scene_list("h1")
    xiaomi_cloud.scene_list("h1")
    assert len(calls) == 2, "TTL 已过，应该重拉"


def test_invalidate_forces_refetch(monkeypatch):
    """写操作后必须能强制失效，否则用户改完看不到变化。"""
    calls: list[str] = []
    monkeypatch.setattr(
        xiaomi_cloud, "_api",
        lambda path, params=None, **kw: (calls.append(1), {"result": {"scene_info_list": []}})[1],
    )
    xiaomi_cloud.invalidate_scene_cache()

    xiaomi_cloud.scene_list("h1")
    xiaomi_cloud.invalidate_scene_cache()
    xiaomi_cloud.scene_list("h1")
    assert len(calls) == 2


def test_use_cache_false_bypasses(monkeypatch):
    """需要绝对新鲜数据时可以绕过缓存。"""
    calls: list[str] = []
    monkeypatch.setattr(
        xiaomi_cloud, "_api",
        lambda path, params=None, **kw: (calls.append(1), {"result": {"scene_info_list": []}})[1],
    )
    xiaomi_cloud.invalidate_scene_cache()

    xiaomi_cloud.scene_list("h1")
    xiaomi_cloud.scene_list("h1", use_cache=False)
    assert len(calls) == 2


def test_writes_invalidate_cache():
    """三个写操作（编辑/启停/删除）都必须调 invalidate_scene_cache。"""
    import inspect

    for fn in (xiaomi_cloud.scene_edit, xiaomi_cloud.scene_set_status, xiaomi_cloud.scene_delete):
        src = inspect.getsource(fn)
        assert "invalidate_scene_cache()" in src, f"{fn.__name__} 改完场景没失效缓存"


# ------------------------------------------------------------ 2. 启动自动连

class _FakeGw:
    def __init__(self, connected=False):
        self._connected = connected

    def status(self):
        return {"state": "connected" if self._connected else "disconnected",
                "connected": self._connected}


def test_boot_connects_when_logged_in(monkeypatch):
    """启动时若米家已登录且未连网关，应主动连一次。

    这是用户看到「还没连上」的直接原因：服务重启后没人去连。
    """
    fake_gw = _FakeGw(connected=False)
    monkeypatch.setattr(main, "gw_manager", lambda: fake_gw)
    monkeypatch.setattr(main.xiaomi_cloud, "logged_in", lambda: True)

    called: list[str] = []

    async def fake_auto_connect(**kw):
        called.append(kw.get("reason", ""))
        return {"ok": True, "connected": True, "message": "ok"}

    monkeypatch.setattr(main.autopilot_link, "auto_connect", fake_auto_connect)
    monkeypatch.setattr(main, "_BOOT_CONNECT_DELAY", 0.0, raising=False)

    asyncio.run(main._boot_connect_gateway())
    assert called == ["boot"]


def test_boot_skips_when_already_connected(monkeypatch):
    """已经连着就别重复折腾（每次连接都要向云端要新登录码）。"""
    monkeypatch.setattr(main, "gw_manager", lambda: _FakeGw(connected=True))
    called: list[str] = []

    async def fake_auto_connect(**kw):
        called.append("x")
        return {"ok": True, "connected": True}

    monkeypatch.setattr(main.autopilot_link, "auto_connect", fake_auto_connect)
    monkeypatch.setattr(main, "_BOOT_CONNECT_DELAY", 0.0, raising=False)

    asyncio.run(main._boot_connect_gateway())
    assert called == [], "已连接时不该再连"


def test_boot_skips_when_not_logged_in(monkeypatch):
    """米家没登录时连不上，别白试（还会把云端接口打爆）。"""
    monkeypatch.setattr(main, "gw_manager", lambda: _FakeGw(connected=False))
    monkeypatch.setattr(main.xiaomi_cloud, "logged_in", lambda: False)
    called: list[str] = []

    async def fake_auto_connect(**kw):
        called.append("x")
        return {"ok": True, "connected": True}

    monkeypatch.setattr(main.autopilot_link, "auto_connect", fake_auto_connect)
    monkeypatch.setattr(main, "_BOOT_CONNECT_DELAY", 0.0, raising=False)

    asyncio.run(main._boot_connect_gateway())
    assert called == []


def test_boot_never_raises(monkeypatch):
    """连接失败不能拖垮启动 —— 应用要能起来，用户才能手动连。"""
    monkeypatch.setattr(main, "gw_manager", lambda: _FakeGw(connected=False))
    monkeypatch.setattr(main.xiaomi_cloud, "logged_in", lambda: True)

    async def boom(**kw):
        raise RuntimeError("网关不可达")

    monkeypatch.setattr(main.autopilot_link, "auto_connect", boom)
    monkeypatch.setattr(main, "_BOOT_CONNECT_DELAY", 0.0, raising=False)

    # 不抛异常即为通过
    asyncio.run(main._boot_connect_gateway())
