from __future__ import annotations

import pytest

from app import config, store, xiaomi_cloud


def test_rc4_roundtrip():
    import base64
    key = base64.b64encode(b"0123456789abcdef").decode()
    enc = xiaomi_cloud._encrypt(key, '{"hello":"世界"}')
    assert xiaomi_cloud._decrypt(key, enc) == '{"hello":"世界"}'


def test_cloud_guard_blocks_unmanaged_scene(monkeypatch):
    config.save({"managed_prefix": "[AP]", "cloud": {"write_min_interval_sec": 0.0, "allow_unmanaged_write": False}})

    monkeypatch.setattr(xiaomi_cloud, "scene_info", lambda sid: {"scene_id": sid, "name": "用户手动建的早安场景", "enable": True})
    called = []
    monkeypatch.setattr(xiaomi_cloud, "_api", lambda path, payload, *a, **kw: called.append(path) or {"code": 0, "result": {}})

    with pytest.raises(xiaomi_cloud.CloudGuardError):
        xiaomi_cloud.scene_set_status("999001", False)
    with pytest.raises(xiaomi_cloud.CloudGuardError):
        xiaomi_cloud.scene_delete("999001")
    assert called == []


def test_cloud_edit_adds_prefix_and_creates_backup(monkeypatch):
    config.save({"managed_prefix": "[AP]", "cloud": {"write_min_interval_sec": 0.0}})
    monkeypatch.setattr(xiaomi_cloud, "scene_info", lambda sid: {"scene_id": sid, "name": "[AP] 旧场景", "enable": True})
    monkeypatch.setattr(xiaomi_cloud, "_api", lambda path, payload, *a, **kw: {"code": 0, "result": {"scene_id": payload.get("scene_id") or "12345"}})

    res = xiaomi_cloud.scene_edit("home_1", {"name": "客厅离家", "scene_trigger": {}, "scene_action": {}})
    assert res["name"] == "[AP] 客厅离家"
    assert res["scene_id"] == "12345"

    # 更新已有托管场景前应创建快照备份
    xiaomi_cloud.scene_edit("home_1", {"scene_id": "12345", "name": "[AP] 客厅离家2"})
    bks = store.list_backups()
    assert len(bks) == 1
    assert bks[0]["target_type"] == "mihome_scene"
    assert bks[0]["target_id"] == "12345"
