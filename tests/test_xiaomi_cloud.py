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
    """米家侧前缀是**纯中文**的「自动托管」，不是 [AP]。

    实测（2026-11-29）：云端建场景时 sceneName 不接受字母和空格，
    传 `[AP] xxx` 会被拒（code=-8 "scene name include space letter"）。
    所以米家侧单独用 cloud_scene_prefix，不能复用 managed_prefix。
    """
    config.save({"managed_prefix": "[AP]", "cloud_scene_prefix": "自动托管",
                 "cloud": {"write_min_interval_sec": 0.0}})
    monkeypatch.setattr(xiaomi_cloud, "scene_info", lambda sid: {"scene_id": sid, "name": "自动托管·旧场景", "enable": True})
    monkeypatch.setattr(xiaomi_cloud, "_api", lambda path, payload, *a, **kw: {"code": 0, "result": {"scene_id": payload.get("scene_id") or "12345"}})

    res = xiaomi_cloud.scene_edit("home_1", {"name": "客厅离家", "scene_trigger": {}, "scene_action": {}})
    # 前缀是中文，且名字里不能有字母/空格
    assert res["name"] == "自动托管·客厅离家"
    assert "AP" not in res["name"] and " " not in res["name"]
    assert res["scene_id"] == "12345"

    # 更新已有托管场景前应创建快照备份
    xiaomi_cloud.scene_edit("home_1", {"scene_id": "12345", "name": "自动托管·客厅离家2"})
    bks = store.list_backups()
    assert len(bks) == 1
    assert bks[0]["target_type"] == "mihome_scene"
    assert bks[0]["target_id"] == "12345"


# ---------------------------------------------------------------- 删除幂等性
# 踩过的坑（2026-11-29）：云端场景已经删掉了，但 DB 记录卡在 need_cleanup。
# 原因：scene_delete 先调 scene_info 拿旧值做备份，场景不存在时它抛 -8，
# 于是 planner 判「部分面没删成功」→ 标 need_cleanup → 用户再点 → 还是抛
# → 永远删不掉。云端明明已经干净了。
def test_is_scene_missing_recognizes_nil_scenedesc():
    """实测的真实报错文本。"""
    from app.xiaomi_cloud import _is_scene_missing

    exc = Exception(
        '云端返回错误 code=-8: get scene info fail, usId=2126895617073881089, '
        'resp=code:-600001  message:"[GetSceneAll] sceneDesc is nil"  result:{}'
    )
    assert _is_scene_missing(exc)


def test_is_scene_missing_case_insensitive():
    from app.xiaomi_cloud import _is_scene_missing

    assert _is_scene_missing(Exception("[GetSceneAll] sceneDesc is nil"))
    assert _is_scene_missing(Exception("[GetSceneAll] SCENEDESC IS NIL"))


def test_is_scene_missing_rejects_other_errors():
    """别的错误不能被当成「本来就不存在」，否则真失败会被静默吞掉。"""
    from app.xiaomi_cloud import _is_scene_missing

    assert not _is_scene_missing(Exception("云端返回错误 code=-8: scene name include space letter"))
    assert not _is_scene_missing(Exception("network timeout"))
    assert not _is_scene_missing(Exception("CheckTriggerConditionAction"))


def test_scene_delete_treats_missing_as_success(monkeypatch):
    """场景不存在时 scene_delete 要返回成功，而不是抛异常。"""
    from app import xiaomi_cloud

    def boom(scene_id):
        raise xiaomi_cloud.CloudError(
            '云端返回错误 code=-8: get scene info fail, resp=code:-600001 '
            'message:"[GetSceneAll] sceneDesc is nil"  result:{}'
        )

    monkeypatch.setattr(xiaomi_cloud, "scene_info", boom)
    r = xiaomi_cloud.scene_delete("2126895617073881089", managed_id="ap_x", allow_unmanaged=True)
    assert r["deleted"] is True
    assert r["already_gone"] is True
