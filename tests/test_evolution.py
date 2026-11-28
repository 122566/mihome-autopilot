from __future__ import annotations

import pytest

from app import compiler, evolution, store
from app.blueprint import AutomationSpec


def _prof():
    return {
        "home_id": "h1",
        "home_name": "测试之家",
        "hubs": [{"did": "9000"}],
        "devices": [
            {"did": "101", "name": "卧室灯", "room_name": "卧室", "role": "light", "online": True, "in_gateway": True, "in_cloud": True, "urn": "", "spec_hints": {"power_siid": 2, "power_piid": 1}},
            {"did": "102", "name": "卧室人在", "room_name": "卧室", "role": "presence", "online": True, "in_gateway": True, "in_cloud": True, "urn": "", "spec_hints": {"presence_siid": 2, "presence_piid": 1}},
        ],
    }


@pytest.mark.asyncio
async def test_l1_l2_l3_evolution_loop(monkeypatch):
    prof = _prof()
    spec_obj = AutomationSpec(
        name="卧室无人关灯",
        home_id="h1",
        triggers=[{"kind": "device_prop", "did": "102", "operator": "=", "value": False, "last_sec": 180}],
        actions=[{"kind": "device_prop", "did": "101", "value": False}],
    )
    plan = compiler.compile_spec(spec_obj, prof)
    off_nid = [n["id"] for n in plan["gateway_graph"]["nodes"] if n["type"] == "deviceOutput"][0]

    store.save_managed_automation({
        "id": plan["managed_id"],
        "name": plan["name"],
        "template": "composable_spec",
        "placement": "gateway_only",
        "home_id": "h1",
        "gateway_gid": "777",
        "mihome_scene_id": "",
        "bridge_id": "",
        "enabled": True,
        "blueprint": plan["blueprint"],
        "compiled": {"gateway_graph": plan["gateway_graph"]},
        "human_summary": plan["human_summary"],
        "status": "active",
    })

    # 构造日志：3 次 -205006 下发超时
    # ⚠️ 必须用**真实网关格式** `level|ts_ms|l|gid|src|dst|value`。
    # 早期这里用的是自造的 "ts|gid|nid|tag|detail" 格式，于是测试一直绿着，
    # 而线上解析率其实是 0% —— 测试喂假数据就是在给自己发假绿灯。
    logs = [
        f"3|1700000001000|l|777|{off_nid}.output|out1.trigger|-205006",
        f"3|1700000002000|l|777|{off_nid}.output|out1.trigger|-205006",
        f"3|1700000003000|l|777|{off_nid}.output|out1.trigger|-205006",
    ]
    facts = evolution.analyze_device_facts(logs, prof)
    assert any(f["did"] == "101" and f["needs_retry_verify"] is True for f in facts)

    # 验证 L2 提案生成与 L3 一键采纳
    pid = store.create_proposal(
        plan["managed_id"],
        "increase_no_person_delay",
        "延长保持延时",
        "检测到误关",
        {"set_last_sec": 300, "learn_min_no_person_sec": 300},
        {"reopen_count": 2},
    )

    updated_calls = []

    async def fake_update(gid, name, new_nodes, **kw):
        updated_calls.append((gid, name, len(new_nodes)))
        return {"gid": gid, "ok": True, "backup_id": 1}

    from app import gateway
    monkeypatch.setattr(gateway.manager(), "update_graph", fake_update)

    res = await evolution.apply_proposal(pid, prof)
    assert res["ok"] is True
    assert len(updated_calls) == 1

    rules = store.list_learned_rules()
    assert len(rules) == 1
    assert rules[0]["guard"]["min_no_person_sec"] == 300
