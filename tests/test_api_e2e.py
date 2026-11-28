from __future__ import annotations

from fastapi.testclient import TestClient

from app import gateway, xiaomi_cloud
from app.main import app


def test_e2e_api_flow(monkeypatch):
    client = TestClient(app)

    r = client.get("/healthz")
    assert r.status_code == 200 and r.json()["ok"] is True
    assert client.get("/").status_code == 200

    devs = [
        {"did": "201", "name": "主卧灯", "room_name": "主卧", "model": "yeelink.light.c1", "isOnline": True},
        {"did": "202", "name": "主卧人在", "room_name": "主卧", "model": "lumi.sensor_occupy.v1", "isOnline": True},
        {"did": "203", "name": "主卧开关", "room_name": "主卧", "model": "lumi.switch.b1", "isOnline": True},
        {"did": "204", "name": "小爱音箱", "room_name": "客厅", "model": "xiaomi.wifispeaker.lx04", "isOnline": True},
        {"did": "900", "name": "中枢网关", "room_name": "客厅", "model": "xiaomi.hub.m1", "isOnline": True},
    ]
    r_scan = client.post("/api/home/scan", json={"home_id": "h1", "home_name": "演示之家", "devices": devs})
    assert r_scan.status_code == 200 and r_scan.json()["device_count"] == 5

    r_cal = client.post("/api/home/calibrate", json={"did": "203", "switch_mode": "wireless_smart_light"})
    assert r_cal.status_code == 200 and r_cal.json()["ok"] is True

    # 使用通用可组合 IR 编译双边联动
    r_comp = client.post(
        "/api/plan/compile",
        json={
            "name": "离家双边同步",
            "preferred_placement": "dual_bridged",
            "triggers": [{"kind": "geofence", "mode": "away", "label": "手机离开家"}],
            "actions": [{"kind": "device_prop", "did": "201", "value": False}],
        },
    )
    assert r_comp.status_code == 200
    comp_data = r_comp.json()
    assert comp_data["validation"]["ok"] is True
    assert comp_data["plan"]["placement"] == "dual_bridged"

    async def fake_create_graph(name, nodes, **kw):
        return {"gid": "g_888", "ok": True, "node_count": len(nodes)}

    async def fake_set_enabled(gid, en, **kw):
        return {"gid": gid, "enable": en}

    async def fake_del_graph(gid, **kw):
        return {"gid": gid, "deleted": True, "backup_id": 1}

    monkeypatch.setattr(gateway.manager(), "create_graph", fake_create_graph)
    monkeypatch.setattr(gateway.manager(), "set_graph_enabled", fake_set_enabled)
    monkeypatch.setattr(gateway.manager(), "delete_graph", fake_del_graph)
    monkeypatch.setattr(xiaomi_cloud, "scene_edit", lambda home_id, sc, **kw: {"scene_id": "sc_999", "name": sc["name"]})
    monkeypatch.setattr(xiaomi_cloud, "scene_set_status", lambda sid, en, **kw: {"scene_id": sid, "enable": en})
    monkeypatch.setattr(xiaomi_cloud, "scene_delete", lambda sid, **kw: {"scene_id": sid, "deleted": True})

    r_dep = client.post("/api/plan/deploy", json={"plan": comp_data["plan"], "enable": False})
    assert r_dep.status_code == 200
    mid = r_dep.json()["item"]["id"]

    assert len(client.get("/api/automations").json()["items"]) == 1
    assert client.post(f"/api/automations/{mid}/toggle", json={"enable": True}).status_code == 200
    assert client.post(f"/api/automations/{mid}/rollback").status_code == 200
    assert len(client.get("/api/automations").json()["items"]) == 0
