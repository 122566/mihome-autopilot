"""智能日志与本轮实测修复的单元测试。"""
from __future__ import annotations

import time
import pytest
from fastapi.testclient import TestClient

from app import (
    chat_ai,
    chat_tools,
    compiler,
    home_profile,
    main,
    mihome_scene_ids,
    scenelog,
    spec,
    validator,
)
from app.blueprint import AutomationSpec


def test_scenelog_save_dedup_query_and_stats():
    now = int(time.time())
    items = [
        {
            "userSceneId": 1001,
            "name": "书房开灯",
            "time": now - 10,
            "from": "device",
            "status": "completed",
            "msg": [{"target": "d1", "targetDesc": "书房灯", "methodDesc": "开", "error": 0, "local_error": 0}],
        },
        {
            "userSceneId": 1002,
            "name": "客厅关净化器",
            "time": now - 5,
            "from": "device",
            "status": "completed",
            "msg": [
                {"target": "d2", "targetDesc": "空气净化器", "methodDesc": "关", "error": 0, "local_error": -205006, "local_reason": "offline"},
            ],
        },
        {
            "userSceneId": 1003,
            "name": "部分失败场景",
            "time": now - 3,
            "from": "device",
            "status": "completed",
            "msg": [
                {"target": "d1", "targetDesc": "灯A", "methodDesc": "开", "error": 0, "local_error": 0},
                {"target": "d2", "targetDesc": "灯B", "methodDesc": "开", "error": -205006, "local_error": 0},
            ],
        },
    ]
    new_fail = scenelog.save(items)
    assert len(new_fail) == 2
    # 重复落库不产生重复记录，也不再报新失败
    assert scenelog.save(items) == []

    all_rows = scenelog.query(limit=50)
    assert len(all_rows) == 3

    only_fail = scenelog.query(limit=50, only_fail=True)
    assert len(only_fail) == 2

    full_fail = scenelog.query(limit=50, min_level=2)
    assert len(full_fail) == 1
    assert full_fail[0]["name"] == "客厅关净化器"
    assert full_fail[0]["reason"] == "offline"

    searched = scenelog.query(limit=50, q="净化器")
    assert len(searched) == 1

    st = scenelog.stats(hours=24)
    assert st["total"] == 3
    assert st["failed"] == 2
    assert st["partial_failed"] == 1
    assert st["full_failed"] == 1


def test_parse_gateway_logs():
    now_ms = int(time.time() * 1000)
    raw = [
        f"1|{now_ms - 1000}|e|g1|deviceOutput1|-205006|offline",
        f"2|{now_ms - 500}|i|g1|deviceOutput1|success",
        f"3|{now_ms - 300}|i|g1|varSet1|ignored_val",
    ]
    parsed = scenelog.parse_gateway_logs(raw, {"g1": "书房开灯"}, hours=2)
    assert len(parsed) == 2
    assert parsed[0]["kind"] == "ok"
    assert parsed[1]["kind"] == "error"
    assert parsed[1]["code"] == "-205006"
    assert parsed[1]["name"] == "书房开灯"

    only_err = scenelog.parse_gateway_logs(raw, {"g1": "书房开灯"}, hours=2, only_error=True)
    assert len(only_err) == 1
    assert only_err[0]["kind"] == "error"


def test_mihome_range_trigger_matching(monkeypatch):
    fake_models = {
        "fake.sensor_ht.v1": {
            "launch": [
                {
                    "sc_id": "63701",
                    "key": "prop.fake.sensor_ht.v1.2.1001",
                    "name": "当温度小于",
                    "value_type": 99,
                    "value": {"min": -30, "max": 100},
                    "attr_new": {"params": {"json_val_tag": "min", "min_val": -30, "max_val": 100}},
                },
                {
                    "sc_id": "63702",
                    "key": "prop.fake.sensor_ht.v1.2.1001",
                    "name": "当温度高于",
                    "value_type": 99,
                    "value": {"min": -30, "max": 100},
                    "attr_new": {"params": {"json_val_tag": "max", "min_val": -30, "max_val": 100}},
                },
            ],
            "action": [],
        }
    }
    monkeypatch.setattr(mihome_scene_ids, "_models", lambda: fake_models)

    hit_gt = mihome_scene_ids.find_launch("fake.sensor_ht.v1", "prop.2.1001", 45, operator=">")
    assert hit_gt is not None
    assert hit_gt["sc_id"] == "63702"
    assert mihome_scene_ids.build_range_value(hit_gt, 45, ">") == {"min": 45, "max": 100}

    hit_lt = mihome_scene_ids.find_launch("fake.sensor_ht.v1", "prop.2.1001", 10, operator="<")
    assert hit_lt is not None
    assert hit_lt["sc_id"] == "63701"
    assert mihome_scene_ids.build_range_value(hit_lt, 10, "<") == {"min": -30, "max": 10}


def test_validator_no_writable_warning_for_device_input(monkeypatch):
    monkeypatch.setattr(spec, "validate_property", lambda urn, s, p, need_write=False: (True, "unknown_access"))
    profile = {
        "home_id": "1",
        "hubs": [],
        "devices": [
            {"did": "s1", "name": "测试温湿度计", "room_name": "书房", "role": "sensor", "model": "v.ht.1", "urn": "urn:test:ht:1", "online": True, "in_gateway": True, "in_cloud": True},
            {"did": "l1", "name": "测试灯", "room_name": "书房", "role": "light", "model": "y.light.1", "urn": "urn:test:light:1", "online": True, "in_gateway": True, "in_cloud": True},
        ],
    }
    plan = compiler.compile_spec(
        AutomationSpec.from_dict({
            "name": "测试温度开灯",
            "preferred_placement": "gateway_only",
            "triggers": [{"kind": "device_prop", "did": "s1", "siid": 2, "piid": 1001, "operator": ">", "value": 45}],
            "actions": [{"kind": "device_prop", "did": "l1", "siid": 2, "piid": 1, "value": True}],
        }),
        profile,
    )
    res = validator.validate_plan(plan, profile)
    assert res["ok"] is True
    # 触发器 s1 不应报「是否可写」警告；执行器 l1 仍应提醒
    assert not any("测试温湿度计" in w and "是否可写" in w for w in res["warnings"])
    assert any("测试灯" in w and "是否可写" in w for w in res["warnings"])
    assert ">" in plan["human_summary"]["trigger"]
    assert "45" in plan["human_summary"]["trigger"]


def test_compact_prompt_context_prioritizes_focus_room_and_device():
    devs = [
        {"did": f"d{i}", "name": f"客厅开关{i}", "room_name": "客厅", "role": "wall_switch", "online": True, "in_gateway": True, "in_cloud": True}
        for i in range(90)
    ]
    devs.append({"did": "study_ht", "name": "书房目博士温湿度计", "room_name": "书房", "role": "sensor", "online": True, "in_gateway": True, "in_cloud": True})
    prof = {"home_name": "测试家", "home_id": "1", "device_count": len(devs), "room_count": 2, "rooms": [{"name": "客厅"}, {"name": "书房"}], "devices": devs}

    txt = home_profile.compact_prompt_context(prof, max_devices=20, focus_text="当书房目博士温湿度计温度大于45度时")
    assert "study_ht" in txt
    assert "书房目博士温湿度计" in txt


def test_chat_ai_allows_local_proxy_without_key():
    ai_local = chat_ai.ChatAI({"base_url": "http://127.0.0.1:3425/v1", "api_key": "", "model": "test"})
    ai_local.require_key()  # 不抛异常

    ai_remote = chat_ai.ChatAI({"base_url": "https://api.openai.com/v1", "api_key": "", "model": "gpt-4o-mini"})
    with pytest.raises(chat_ai.ChatAIError):
        ai_remote.require_key()


def test_scene_logs_and_toggle_api():
    client = TestClient(main.app)
    r = client.get("/api/scene-logs")
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert "items" in body and "stats" in body

    r2 = client.get("/api/gateway/logs/view")
    assert r2.status_code == 200
    assert r2.json()["ok"] is True

    # toggle 缺少 enable/enabled 参数应报 400
    r3 = client.post("/api/automations/nonexistent/toggle", json={})
    assert r3.status_code == 400
