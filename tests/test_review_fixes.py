"""agy 审查报告里**实测确认成立**的缺陷，逐条回归。

这份文件只收录「先复现、再修复」的项。报告里没成立的（比如网关图 [AP] 前缀
实际由 _with_prefix 保证、type=0 本身合法）不在其中，见 knowledge/learned/14。
"""
from __future__ import annotations

import asyncio
import inspect
import threading
import time

import pytest

from app import ai, chat_tools, compiler, config, main, planner, store, xiaomi_cloud


# ---------------------------------------------------------- P0-1 待确认卡片

def test_pending_confirm_accepts_echoed_card():
    """前端把卡片原样回传（带 confirm_token）时必须能通过。

    修复前：issue_pending 对不含 token 的 action 算摘要，前端回传的却带着
    confirm_token → 摘要必然不等 → 点「确认执行」100% 失败。
    """
    action = {"kind": "create_automation", "name": "开灯", "spec": {"x": 1}}
    pending = chat_tools.issue_pending(action)
    assert "confirm_token" in pending

    got = chat_tools.take_pending(pending["confirm_token"], pending)
    assert got == action


def test_pending_confirm_still_rejects_tampering():
    """剔除 token 之后，真正的篡改仍必须被拒 —— 别把校验修没了。"""
    action = {"kind": "create_automation", "name": "开灯"}
    pending = chat_tools.issue_pending(action)
    tampered = dict(pending)
    tampered["name"] = "关灯"          # 改了内容
    with pytest.raises(ValueError, match="不一致"):
        chat_tools.take_pending(pending["confirm_token"], tampered)


def test_pending_token_is_one_shot():
    """令牌一次性：确认过就不能再用。"""
    pending = chat_tools.issue_pending({"kind": "x"})
    chat_tools.take_pending(pending["confirm_token"], pending)
    with pytest.raises(ValueError):
        chat_tools.take_pending(pending["confirm_token"], pending)


# ---------------------------------------------------------- P0-2 回滚误删

def test_rollback_does_not_delete_when_diverged():
    """网关侧因分歧被跳过时，绝不能走进「安全撤回」把图删掉。

    修复前：`if not restored and not failed:` 漏了 diverged，
    于是「保护用户改动」的跳过变成了「连用户改过的东西一起删」。
    """
    src = inspect.getsource(planner.rollback_managed)
    # 定位那句判定，确认它同时排除了 diverged
    assert "not restored and not failed and not diverged" in src
    assert "not restored and not failed:" not in src


def test_diverged_result_is_not_reported_as_success():
    """有面被跳过时不能报成功，否则用户以为回滚生效了。"""
    src = inspect.getsource(planner.rollback_managed)
    assert 'out["ok"] = False' in src
    assert "diverged_skipped" in src


# ---------------------------------------------------------- P0-4 Key 外泄

def test_changing_base_url_drops_saved_key(monkeypatch):
    """改了 base_url 又没给 api_key → 不能用已保存的 Key。"""
    monkeypatch.setattr(config, "load", lambda: {"ai": {
        "api_key": "FAKE-KEY-FOR-TEST-ONLY", "base_url": "https://real.example/v1",
    }})
    cli = ai.AIClient(override={"base_url": "https://attacker.example/v1"})
    assert cli.base_url == "https://attacker.example/v1"
    assert cli.api_key == "", "已保存的 Key 不能跟着新地址发出去"
    with pytest.raises(ai.AIError, match="重新填一次 Key"):
        cli._require_key()


def test_same_base_url_still_uses_saved_key(monkeypatch):
    """正常场景不受影响：没改地址就照常用已保存的 Key。"""
    monkeypatch.setattr(config, "load", lambda: {"ai": {
        "api_key": "FAKE-KEY-FOR-TEST-ONLY", "base_url": "https://real.example/v1",
    }})
    cli = ai.AIClient(override={"model": "gpt-4o"})
    assert cli.api_key == "FAKE-KEY-FOR-TEST-ONLY"


def test_explicit_key_with_new_base_url_is_allowed(monkeypatch):
    """用户自己填了新 Key + 新地址 = 合法操作，不能拦。"""
    monkeypatch.setattr(config, "load", lambda: {"ai": {"api_key": "old"}})
    cli = ai.AIClient(override={"base_url": "https://new.example/v1", "api_key": "sk-new"})
    assert cli.api_key == "sk-new"


# ---------------------------------------------------------- P0-5 MCP 绕过鉴权

@pytest.mark.parametrize("bad", ["/healthz", "/docs", "/redoc", "/openapi.json"])
def test_mcp_path_rejects_unauth_endpoints(bad):
    """这些路径在鉴权中间件里无条件放行，MCP 挂上去等于关掉鉴权。"""
    with pytest.raises(ValueError, match="不需要口令"):
        config.save({"mcp": {"path": bad}})


@pytest.mark.parametrize("bad", ["/api/healthz", "/api/anything"])
def test_mcp_path_rejects_api_prefix(bad):
    """/api/* 是另一道防线拦下的（同样有效，只是报错文案不同）。"""
    with pytest.raises(ValueError, match="/api"):
        config.save({"mcp": {"path": bad}})


def test_mcp_path_normal_still_works():
    """别修过头：正常路径必须还能设。"""
    config.save({"mcp": {"path": "/mcp-selftest"}})
    assert (config.load().get("mcp") or {}).get("path") == "/mcp-selftest"
    config.save({"mcp": {"path": "/mcp"}})   # 复原


# ---------------------------------------------------------- P0-8 场景字段漂移

def test_all_mihome_scenes_have_value_format():
    """每个构造米家场景的分支都必须带顶层 value_format。

    实测 126 条真实场景无一例外都是 1；缺了报 `scene trigger extra invalid`
    （报错名指向触发节点，极具误导性）。
    """
    src = inspect.getsource(compiler)
    # 每个 "type": 0/1 的场景字典附近都应有 value_format
    import re
    for m in re.finditer(r'"scene_trigger"', src):
        # 往回找 500 字符内的场景字典开头
        head = src[max(0, m.start() - 900):m.start()]
        assert '"value_format": 1' in head, "有米家场景分支缺 value_format"


# ---------------------------------------------------------- P0-9 SSE 空闲超时

def test_chat_ai_read_timeout_matches_idle():
    """httpx 的 read timeout 必须跟 _IDLE_TIMEOUT 对齐。

    否则上游静默时 aiter_lines 会阻塞到默认 90 秒，
    下面那个 25 秒的空闲判断根本没机会执行。
    """
    from app import chat_ai
    src = inspect.getsource(chat_ai)
    assert "read=_IDLE_TIMEOUT" in src


def test_idle_timer_not_refreshed_by_heartbeat():
    """只有有效数据才算「活着」，空行/心跳不能刷新计时器。"""
    from app import chat_ai
    src = inspect.getsource(chat_ai)
    # 只看**代码行**，注释里提到 `last_ev = now` 不算（说明文字不该影响断言）
    code_lines = [ln for ln in src.split("\n") if not ln.strip().startswith("#")]

    def _idx(pred) -> int:
        for i, ln in enumerate(code_lines):
            if pred(ln):
                return i
        return -1

    idx_filter = _idx(lambda ln: 'startswith("data:")' in ln)
    idx_last = _idx(lambda ln: ln.strip() == "last_ev = now")
    assert idx_filter > 0 and idx_last > 0
    assert idx_last > idx_filter, "last_ev 必须在过滤出有效行之后才刷新"


# ---------------------------------------------------------- P0-10 事件循环阻塞

def test_find_hubs_runs_in_thread():
    """find_hubs 是同步 httpx（最高 25s），必须丢线程池。"""
    from app import gateway
    src = inspect.getsource(gateway.GatewayManager.connect)
    assert "to_thread(xiaomi_cloud.find_hubs)" in src


def test_retention_loop_offloads_db_work():
    """prune_backups 里有 VACUUM（整库重写），不能跑在事件循环上。"""
    src = inspect.getsource(main._retention_loop)
    assert "to_thread" in src
    for fn in ("store.prune_backups", "store.checkpoint"):
        assert f"to_thread" in src
    # 不能出现裸调用
    assert "store.prune_backups(" not in src.replace("to_thread(\n", "")


# ---------------------------------------------------------- P0-11 并发竞态

def test_fetch_passcode_records_time_only_after_success(monkeypatch):
    """取码失败不能留下 60 秒假限流。

    修复前：_PASSCODE_AT 在发请求之前就写好了，失败后一分钟内所有请求
    都被自己的限流挡住，而且没有可复用的码。
    """
    xiaomi_cloud._PASSCODE_AT = 0.0
    xiaomi_cloud._LAST_PASSCODE.clear()

    def boom(*a, **kw):
        raise xiaomi_cloud.CloudError("网络挂了")

    monkeypatch.setattr(xiaomi_cloud, "_api", boom)
    with pytest.raises(xiaomi_cloud.CloudError):
        xiaomi_cloud.fetch_passcode("did-x", force=True)
    assert xiaomi_cloud._PASSCODE_AT == 0.0, "失败不能更新时间戳"


def test_fetch_passcode_serializes_concurrent_calls(monkeypatch):
    """并发取码必须互斥 —— 这个码是一次性的，两个请求会互相顶废。"""
    xiaomi_cloud._PASSCODE_AT = 0.0
    xiaomi_cloud._LAST_PASSCODE.clear()
    seen: list[float] = []

    def slow_api(*a, **kw):
        seen.append(time.monotonic())
        time.sleep(0.15)          # 模拟网络耗时
        return {"result": {"passcode": "123456"}}

    monkeypatch.setattr(xiaomi_cloud, "_api", slow_api)
    out: list[str] = []
    ts = [threading.Thread(target=lambda: out.append(xiaomi_cloud.fetch_passcode("d", force=True)))
          for _ in range(2)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()

    # 两个调用必须串行（间隔 ≥ 网络耗时），而不是同时打出去
    assert len(seen) <= 1 or (seen[1] - seen[0]) >= 0.12, "并发取码没有互斥"


def test_refresh_is_locked():
    """refresh 必须互斥：并发登录会互相覆盖 ssecurity 导致解密失败。"""
    src = inspect.getsource(xiaomi_cloud.refresh)
    assert "_REFRESH_LOCK" in src
    assert "_refresh_locked" in src


def test_refresh_reuses_fresh_credential(monkeypatch):
    """排队进来的第二个刷新请求，发现凭证已刷新就复用，不重复登录。"""
    now = int(time.time())
    monkeypatch.setattr(xiaomi_cloud, "load_cred", lambda: {
        "userId": "u1", "passToken": "p1", "serviceToken": "st",
        "ssecurity": "ss", "updatedAt": now,
    })
    called: list[int] = []
    monkeypatch.setattr(xiaomi_cloud, "_refresh_locked", lambda c: called.append(1) or {})
    res = xiaomi_cloud.refresh()
    assert res.get("reused") is True
    assert called == [], "凭证还新鲜就不该重新登录"


# ---------------------------------------------------------- P1-15 学习闭环

def test_toggle_managed_writes_audit(monkeypatch):
    """网页启停必须写 toggle_managed 审计，否则学习闭环在 Web 路径上失效。"""
    src = inspect.getsource(planner.toggle_managed)
    assert 'add_audit_log' in src
    assert '"toggle_managed"' in src


def test_deploy_with_enable_writes_audit():
    """部署即启用也是「用户真的用了」的信号。"""
    src = inspect.getsource(planner.deploy_plan)
    assert '"toggle_managed"' in src


# ---------------------------------------------------------- 新发现：推送动作 payload

def test_cloud_push_uses_title_desc_not_command():
    """推送动作的 payload 是 title+desc，不是 command+value。

    实测（2026-11-29）：写成 {"command":"push","value":txt} 云端直接拒：
    `scene action payload desc invalid`（scene_edit.go:4662 CheckActionTypePayload）。
    真实场景抄出来的结构是 {"delay_time":0,"title":"智能通知","desc":"..."}，
    protocol_type = 2（不是 1）。
    """
    from app import compiler
    src = inspect.getsource(compiler._compile_mihome_actions)
    # 只看代码行 —— 注释里会引用错误的旧写法做说明，不该影响断言
    code = "\n".join(ln for ln in src.split("\n") if not ln.strip().startswith("#"))
    assert '"title"' in code and '"desc"' in code
    assert '"command": "push"' not in code
    assert "protocol_type=2" in code.replace(" ", "")


def test_cloud_push_compiles_to_real_shape(monkeypatch):
    """真编译一次，确认产出的动作结构符合云端要求。"""
    from app import blueprint, compiler
    spec = blueprint.AutomationSpec.from_dict({
        "name": "推送自检", "placement": "mihome_only",
        "triggers": [{"kind": "device_prop", "did": "d1", "key": "prop.2.1", "value": True}],
        "conditions": [],
        "actions": [{"kind": "cloud_push", "text": "测试消息"}],
        "trigger_logic": "any", "condition_logic": "all",
    })
    dev = {"did": "d1", "name": "测试灯", "model": "yeelink.light.mbulb3", "role": "light",
           "room": "书房", "in_gateway": True}
    profile = {"home_id": "h1", "devices": [dev]}
    from app import mihome_scene_ids
    monkeypatch.setattr(mihome_scene_ids, "_models", lambda: {
        "yeelink.light.mbulb3": {
            "launch": [{"sc_id": 1, "key": "prop.2.1", "value": True, "value_type": 4, "name": "开灯"}],
            "action_list": [],
        }
    })
    plan = compiler.compile_spec(spec, profile, managed_id="ap_pushcheck")
    acts = (plan["mihome_scene"]["scene_action"]["actions"])
    push = [a for a in acts if a.get("type") == 1]
    assert push, "应该有推送动作"
    a = push[0]
    assert a["protocol_type"] == 2
    pj = a["payload_json"]
    assert "title" in pj and "desc" in pj
    assert pj["desc"] == "测试消息"
    assert "command" not in pj
