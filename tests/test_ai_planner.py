from __future__ import annotations

import pytest

from app import ai as ai_mod, planner


class _FakeAI:
    def __init__(self, responses: list[dict]):
        self._resps = list(responses)

    async def complete_json(self, messages, *, temperature=0.1):
        self.last_messages = messages
        return self._resps.pop(0)


def _prof():
    return {
        "home_id": "h1",
        "home_name": "测试之家",
        "hubs": [{"did": "9000", "name": "中枢"}],
        "devices": [
            {"did": "101", "name": "客厅灯", "room_name": "客厅", "role": "light", "online": True, "in_gateway": True, "in_cloud": True, "urn": "", "spec_hints": {"power_siid": 2, "power_piid": 1}},
            {"did": "102", "name": "客厅人在", "room_name": "客厅", "role": "presence", "online": True, "in_gateway": True, "in_cloud": True, "urn": "", "spec_hints": {"presence_siid": 2, "presence_piid": 1}},
        ],
    }


@pytest.mark.asyncio
async def test_ai_planner_clarify_ready_and_mandatory_rules():
    ai_clarify = _FakeAI([{"status": "clarify", "question": "请问无人多久后关灯？", "options": ["3分钟", "5分钟"]}])
    r1 = await planner.plan_from_text("客厅人走关灯", _prof(), ai_client=ai_clarify)
    assert r1["status"] == "clarify"
    assert "宁可不关，不可误关" in ai_clarify.last_messages[0]["content"]

    ai_ready = _FakeAI([{
        "status": "ready",
        "spec": {
            "name": "客厅人来灯亮",
            "triggers": [{"kind": "device_prop", "did": "102", "operator": "=", "value": True}],
            "actions": [{"kind": "device_prop", "did": "101", "value": True}],
        },
    }])
    r2 = await planner.plan_from_text("客厅人来灯亮", _prof(), ai_client=ai_ready)
    assert r2["status"] == "ready"
    assert r2["validation"]["ok"] is True
    assert r2["plan"]["placement"] == "gateway_only"


@pytest.mark.asyncio
async def test_multi_protocol_ai_list_models(monkeypatch):
    class _FakeResp:
        def __init__(self, payload):
            self.status_code = 200
            self._payload = payload
            self.text = ""

        def json(self):
            return self._payload

    class _FakeHttpClient:
        def __init__(self, *a, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def get(self, url, **kw):
            if "generativelanguage" in url:
                return _FakeResp({"models": [{"name": "models/gemini-2.0-flash"}]})
            return _FakeResp({"data": [{"id": "claude-3-5-sonnet-latest"}]})

    monkeypatch.setattr(ai_mod.httpx, "AsyncClient", _FakeHttpClient)

    c_gem = ai_mod.AIClient({"protocol": "gemini", "api_key": "test-k"})
    assert await c_gem.list_models() == ["gemini-2.0-flash"]

    c_ant = ai_mod.AIClient({"protocol": "anthropic", "api_key": "test-k"})
    assert await c_ant.list_models() == ["claude-3-5-sonnet-latest"]
