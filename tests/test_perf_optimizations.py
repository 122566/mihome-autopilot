"""性能优化回归。

每条都先量化「优化前多慢」，再确认优化生效。
不做没有实测收益的优化 —— 比如给 backups 加索引（实测 prune 只要 0.6ms），
加了只会让代码更复杂，用户感受不到。
"""
from __future__ import annotations

import inspect
import time

import pytest

from app import ai, chat_tools, main, mihome_scene_ids, store, xiaomi_cloud


# ---------------------------------------------------------- TCA 进程内缓存

def test_tca_cached_in_memory(monkeypatch):
    """第二次调用不能再碰 SQLite。

    实测优化前：单次 10.4ms（每次都要 kv_get + 反序列化 99 型号大 JSON）。
    编译一次会查上百次 → 秒级开销。
    """
    calls: list[int] = []
    real = store.kv_get

    def counting(key):
        calls.append(1)
        return real(key)

    monkeypatch.setattr(store, "kv_get", counting)
    mihome_scene_ids.invalidate_cache()

    mihome_scene_ids._models()      # 第一次：可能走 SQLite 或网络
    n_after_first = len(calls)
    for _ in range(50):
        mihome_scene_ids._models()  # 后续应该全走内存
    assert len(calls) == n_after_first, "命中内存缓存后不该再碰 SQLite"


def test_tca_cache_is_fast():
    """热路径必须快到微秒级。"""
    mihome_scene_ids.invalidate_cache()
    mihome_scene_ids._models()   # 预热
    t0 = time.perf_counter()
    for _ in range(2000):
        mihome_scene_ids._models()
    per_us = (time.perf_counter() - t0) / 2000 * 1_000_000
    assert per_us < 100, f"热路径 {per_us:.0f}µs 太慢，缓存没生效"


def test_tca_invalidate_clears(monkeypatch):
    """refresh() 必须能清掉内存缓存，否则用户点「刷新能力」看不到新设备。"""
    mihome_scene_ids.invalidate_cache()
    mihome_scene_ids._models()
    mihome_scene_ids.invalidate_cache()
    assert mihome_scene_ids._KNOWN_HOME_ID == "", "invalidate 要清掉 home_id 缓存"


# ---------------------------------------------------------- 轻量 home_id

def test_get_current_home_id_is_cheap():
    """只取 home_id 的函数不能反序列化整份画像。

    实测：get_home_profile 1.07ms（185 台设备的大 JSON），
    而这里只需要一个字符串。
    """
    src = inspect.getsource(store.get_current_home_id)
    assert "profile_json" not in src, "不该读 profile_json 那一列"
    assert "SELECT home_id" in src


def test_tca_uses_light_home_id_lookup():
    """TCA 拿 home_id 不能走 get_home_profile。"""
    src = inspect.getsource(mihome_scene_ids.fetch_tca)
    # 只看代码行：注释里会提到 get_home_profile 做对比说明，不算调用
    code = "\n".join(ln for ln in src.split("\n") if not ln.strip().startswith("#"))
    assert "get_current_home_id" in code
    assert "get_home_profile" not in code


# ---------------------------------------------------------- AI 连接池

def test_ai_reuses_shared_client(monkeypatch):
    """多次调用应该复用同一个 httpx 客户端，避免重复 TCP+TLS 握手。"""
    created: list[object] = []

    class FakeClient:
        is_closed = False

        def __init__(self, **kw):
            created.append(self)

        async def aclose(self):
            type(self).is_closed = True

    monkeypatch.setattr(ai.httpx, "AsyncClient", FakeClient)
    ai._SHARED_CLIENT = None

    c1 = ai._client(20.0)
    c2 = ai._client(90.0)
    assert c1 is c2, "应该复用同一个客户端"
    assert len(created) == 1

    ai._SHARED_CLIENT = None   # 清理


def test_ai_client_handles_fake_without_is_closed(monkeypatch):
    """测试里换的假客户端未必有 is_closed，不能因此崩。"""
    class Minimal:
        def __init__(self, **kw):
            pass

    monkeypatch.setattr(ai.httpx, "AsyncClient", Minimal)
    ai._SHARED_CLIENT = None
    assert ai._client(20.0) is not None
    ai._SHARED_CLIENT = None


def test_ai_has_close_hook():
    """关服时要能释放连接，否则会有资源泄漏告警。"""
    assert hasattr(ai, "close_shared_client")
    assert inspect.iscoroutinefunction(ai.close_shared_client)


# ---------------------------------------------------------- 诊断 N+1

def test_diagnose_profile_hoisted_out_of_loop():
    """画像不能在循环里每条读一次。"""
    src = inspect.getsource(chat_tools.t_diagnose_automation)
    loop_at = src.index("for gid, meta in graphs.items()")
    before_loop = src[:loop_at]
    assert "_profile()" in before_loop, "画像应该提到循环之前"
    # 循环体内不该再出现裸的 _profile()
    after_loop = src[loop_at:]
    assert "_profile()" not in after_loop, "循环里不该再调 _profile()"


def test_diagnose_limits_graph_rpc():
    """只对日志最活跃的前若干条拉图结构，不能每条都 RPC。"""
    src = inspect.getsource(chat_tools.t_diagnose_automation)
    assert "detail_budget" in src
    assert "by_activity" in src


def test_diagnose_groups_rows_once():
    """日志行按 gid 预分组，避免 O(自动化 × 日志行) 重复扫描。"""
    src = inspect.getsource(chat_tools.t_diagnose_automation)
    assert "rows_by_gid" in src


# ---------------------------------------------------------- 首屏并行

def test_frontend_init_uses_parallel_load():
    """首屏 8 个请求不能串行 await。"""
    import pathlib
    js = pathlib.Path(__file__).resolve().parent.parent / "app" / "static" / "app.js"
    # 显式指定 UTF-8：Windows 上默认按 GBK 读会直接炸（app.js 含中文注释）
    src = js.read_text(encoding="utf-8")
    idx = src.index("(async function init()")
    block = src[idx:idx + 1400]
    assert "Promise.allSettled" in block, "首屏应该并行加载"
    # allSettled 而不是 all：单个失败不该卡死整个首屏
    assert "Promise.allSettled" in block and "Promise.all(" not in block


# ---------------------------------------------------------- 场景缓存仍有效

def test_scene_cache_still_works():
    """上一轮加的 TTL 缓存不能被这轮改动弄坏。"""
    assert hasattr(xiaomi_cloud, "invalidate_scene_cache")
    assert hasattr(xiaomi_cloud, "_SCENE_CACHE")


# ---------------------------------------------------------- 低危细节（顺手修）

def test_security_headers_present():
    """基础安全头必须有 —— 防 MIME 嗅探、防点击劫持、防 Referer 泄口令。"""
    from fastapi.testclient import TestClient
    with TestClient(main.app) as c:
        r = c.get("/")
    assert r.headers.get("X-Content-Type-Options") == "nosniff"
    assert r.headers.get("X-Frame-Options") == "DENY"
    assert r.headers.get("Referrer-Policy") == "no-referrer"


def test_sse_queue_has_maxsize():
    """SSE 队列必须有上限，否则慢连接能把内存撑大。

    publish 里已经 catch 了 QueueFull，但无上限时那个保护永远不触发。
    """
    import inspect as _inspect
    from app import chat
    src = _inspect.getsource(chat.ChatJob.subscribe)
    assert "maxsize" in src


def test_checkpoint_rejects_bad_mode():
    """checkpoint 的 mode 是拼进 SQL 的，必须白名单校验。"""
    bad = store.checkpoint(mode="TRUNCATE); DROP TABLE kv; --")
    assert "error" in bad
    ok = store.checkpoint(mode="PASSIVE")
    assert "error" not in ok


def test_store_retry_closes_connection():
    """重试前必须关掉上次开的连接，否则每重试一次泄漏一个。"""
    src = inspect.getsource(store._connect)
    assert "conn.close()" in src
