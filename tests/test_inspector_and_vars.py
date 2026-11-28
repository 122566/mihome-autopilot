from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app import compiler, gateway, inspector, planner, validator, xiaomi_cloud
from app.blueprint import AutomationSpec
from app.main import app


def _prof():
    return {
        "home_id": "h1",
        "home_name": "测试之家",
        "hubs": [{"did": "9000", "name": "中枢网关"}],
        "devices": [
            {"did": "101", "name": "客厅灯", "room_name": "客厅", "role": "light", "online": True, "in_gateway": True, "in_cloud": True, "urn": "", "spec_hints": {"power_siid": 2, "power_piid": 1}},
            {"did": "102", "name": "客厅人在", "room_name": "客厅", "role": "presence", "online": True, "in_gateway": True, "in_cloud": True, "urn": "", "spec_hints": {"presence_siid": 2, "presence_piid": 1}},
        ],
    }


def test_inspector_parse_and_variable_usage():
    vars_list = [
        {"key": "global::V_HOME", "scope": "global", "id": "V_HOME", "name": "在家模式", "type": "number", "value": 1, "is_global": True},
        {"key": "R100::V_CNT", "scope": "R100", "id": "V_CNT", "name": "计数", "type": "number", "value": 0, "is_global": False},
    ]
    graph = {
        "id": "100",
        "nodes": [
            {"id": "n1", "type": "deviceInput", "props": {"did": "102", "siid": 2, "piid": 1, "operator": "=", "v1": True}, "outputs": {"output": ["n2.input"]}},
            {"id": "n2", "type": "varGet", "props": {"scope": "global", "id": "V_HOME"}, "outputs": {"output": ["n3.trigger"]}},
            {"id": "n3", "type": "varSetNumber", "props": {"scope": "global", "id": "V_HOME", "elements": 2}, "outputs": {}},
        ],
    }
    cfg = {"id": "100", "enable": True, "userData": {"name": "[AP] 模式联动"}}
    parsed_gw = inspector.parse_gateway_graph(graph, cfg, {"102": {"name": "客厅人在", "urn": ""}}, vars_list)
    assert parsed_gw["is_managed"] is True
    assert len(parsed_gw["triggers"]) == 1
    assert "global::在家模式" in parsed_gw["used_vars"]

    usage = inspector.analyze_variable_usage(vars_list, [{"id": "100", "name": "[AP] 模式联动", "nodes": graph["nodes"]}])
    gvar = next(x for x in usage if x["id"] == "V_HOME")
    assert "[AP] 模式联动" in gvar["readers"]
    assert "[AP] 模式联动" in gvar["writers"]


def test_explicit_dual_bridged_and_global_var_warning():
    prof = _prof()
    spec_obj = AutomationSpec(
        name="显式双边人来灯亮",
        home_id="h1",
        preferred_placement="dual_bridged",
        triggers=[{"kind": "device_prop", "did": "102", "operator": "=", "value": True}],
        conditions=[{"kind": "var", "scope": "global", "id": "V_HOME", "name": "在家模式", "operator": "=", "value": 1}],
        actions=[
            {"kind": "device_prop", "did": "101", "value": True},
            {"kind": "var_set", "scope": "global", "id": "V_HOME", "name": "在家模式", "value": 2},
        ],
    )
    plan = compiler.compile_spec(spec_obj, prof)
    assert plan["placement"] == "dual_bridged"
    assert plan["gateway_graph"] is not None
    assert plan["mihome_scene"] is not None
    assert plan["bridge_binding"] is not None
    assert "variables" in plan["human_summary"]

    val = validator.validate_plan(plan, prof)
    assert val["ok"] is True
    assert any("全局变量" in w for w in val["warnings"])


@pytest.mark.asyncio
async def test_ai_planner_receives_vars_and_placement():
    captured = {}

    class _MockAI:
        async def complete_json(self, messages, *, temperature=0.1):
            captured["user"] = messages[1]["content"]
            return {
                "status": "ready",
                "spec": {
                    "name": "离家模式联动",
                    "preferred_placement": "gateway_only",
                    "reason": "使用全局变量 V_MODE 判断在家状态",
                    "triggers": [{"kind": "device_prop", "did": "102", "operator": "=", "value": True}],
                    "conditions": [{"kind": "var", "scope": "global", "id": "V_MODE", "name": "离家状态", "operator": "=", "value": 0}],
                    "actions": [{"kind": "device_prop", "did": "101", "value": True}],
                },
            }

    res = await planner.plan_from_text(
        "在家时人来开灯",
        _prof(),
        ai_client=_MockAI(),
        preferred_placement="dual_bridged",
        use_variables=True,
        gateway_vars=[{"id": "V_MODE", "name": "离家状态", "type": "number", "value": 0, "is_global": True}],
    )
    assert "V_MODE" in captured["user"]
    assert res["status"] == "ready"
    assert res["plan"]["placement"] == "dual_bridged"


def test_overview_variables_and_mandatory_api(monkeypatch):
    client = TestClient(app)
    monkeypatch.setattr(gateway.manager(), "status", lambda: {"state": "connected", "connected": True, "detail": "ok", "hub_did": "9000", "host": "127.0.0.1", "port": 80})

    async def fake_vars():
        return [{"key": "global::V1", "scope": "global", "id": "V1", "name": "测试变量", "type": "number", "value": 1, "is_global": True}]

    async def fake_glist():
        return [{"id": "g1", "enable": True, "userData": {"name": "[AP] 测试图"}}]

    async def fake_graph(gid):
        return {"id": gid, "nodes": [{"id": "n1", "type": "varGet", "props": {"scope": "global", "id": "V1"}}]}

    monkeypatch.setattr(gateway.manager(), "get_vars", fake_vars)
    monkeypatch.setattr(gateway.manager(), "get_graph_list", fake_glist)
    monkeypatch.setattr(gateway.manager(), "get_graph", fake_graph)
    monkeypatch.setattr(xiaomi_cloud, "logged_in", lambda: False)

    rv = client.get("/api/variables")
    assert rv.status_code == 200 and rv.json()["items"][0]["readers"] == ["[AP] 测试图"]

    ro = client.get("/api/overview/automations")
    assert ro.status_code == 200 and len(ro.json()["gateway"]) == 1

    rk = client.get("/api/knowledge/mandatory")
    assert rk.status_code == 200 and "宁可不关，不可误关" in rk.json()["content"]
