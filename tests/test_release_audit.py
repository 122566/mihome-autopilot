"""发布前审查挖出的 4 个 bug 的回归测试。

这四个都是「测试全绿但功能是坏的」——单看 42 个用例全过，
实际用户去点就是数据被搞坏。所以必须各留一条守门测试：

1. P0  回滚会误删自动化（备份窗口被启停记录挤掉 + 删除失败仍报 ok）
2. P1  备份保留策略从来没生效（VACUUM 在事务里必抛）
3. P1  设备校准把画像写坏（已归一化的画像当原始设备回灌）
4. P1  学习模块把「我们默认停用」当成用户不满（凭空捏造规矩）
"""
from __future__ import annotations

import json
import time

import pytest


# ---------------------------------------------------------------- 1. P0 回滚
def test_rollback_finds_before_update_even_after_many_toggles(tmp_path, monkeypatch):
    """反复启停 10 次后，回滚仍然找得到真正的 before_update，且**不会删掉规则**。

    复现路径：before_update 是最早的一份备份，之后 20 份 before_toggle 把它挤出
    `LIMIT 20` 窗口 → latest 为空 → 走进「新建后从未修改过」分支 → delete_managed。
    """
    monkeypatch.setenv("AUTOPILOT_DATA_DIR", str(tmp_path))
    from app import planner, store

    store.save_managed_automation({
        "id": "m1", "name": "测试规则", "template": "", "placement": "gateway_only",
        "home_id": "h", "gateway_gid": "g1", "mihome_scene_id": "", "bridge_id": "",
        "enabled": True, "blueprint_json": "{}", "compiled_json": "{}",
        "human_summary_json": "{}", "status": "active",
    })
    # 最早的一份真备份
    bid = store.create_backup("gateway_graph", "g1", {"version": 1}, managed_id="m1",
                              reason="before_update")
    conn = store._connect()
    conn.execute("UPDATE backups SET created_at = ? WHERE id = ?", (time.time() - 90000, bid))
    conn.commit()
    conn.close()
    # 20 份启停备份（更新的，会把上面那份挤出窗口）
    for _ in range(20):
        store.create_backup("gateway_graph", "g1", {"version": 2}, managed_id="m1",
                            reason="before_toggle")

    called = {"delete": 0}

    async def fake_delete(mid):
        called["delete"] += 1
        return {"ok": True, "id": mid}

    class FakeGW:
        async def update_graph(self, *a, **k):
            return {"ok": True}

        async def get_graph(self, gid):
            return {"id": gid, "nodes": [{"type": "nop"}]}

        async def create_graph(self, *a, **k):
            return {"id": "g1"}

    monkeypatch.setattr(planner, "delete_managed", fake_delete)
    monkeypatch.setattr(planner, "gw_manager", lambda: FakeGW())

    out = __import__("asyncio").run(planner.rollback_managed("m1"))

    assert called["delete"] == 0, "回滚不该走删除分支——那是「误删整条规则」的 P0"
    assert out["action"] == "restored_snapshot"
    assert (store.get_managed_automation("m1") or {})["status"] == "active"


def test_rollback_revert_creation_reports_delete_failure(tmp_path, monkeypatch):
    """安全撤回时删除失败，必须回报 ok=False，而不是照样弹「已回滚」。"""
    monkeypatch.setenv("AUTOPILOT_DATA_DIR", str(tmp_path))
    from app import planner, store

    store.save_managed_automation({
        "id": "m2", "name": "没改过的新规则", "template": "", "placement": "gateway_only",
        "home_id": "h", "gateway_gid": "g2", "mihome_scene_id": "", "bridge_id": "",
        "enabled": True, "blueprint_json": "{}", "compiled_json": "{}",
        "human_summary_json": "{}", "status": "active",
    })

    async def failing_delete(mid):
        return {"ok": False, "id": mid, "need_cleanup": True}

    monkeypatch.setattr(planner, "delete_managed", failing_delete)
    out = __import__("asyncio").run(planner.rollback_managed("m2"))

    assert out["ok"] is False
    assert out["action"] == "revert_creation_failed"


# ---------------------------------------------------------------- 2. P1 保留策略
def test_prune_backups_actually_deletes(tmp_path, monkeypatch):
    """保留策略必须真的删得掉东西。

    原来的实现把 `VACUUM` 放在 DELETE 之后的隐式事务里 → 必抛
    `cannot VACUUM from within a transaction` → 整个事务回滚 → 一份都没删。
    只在「确实有东西要删」时才触发，所以空库冒烟永远看不出问题。
    """
    monkeypatch.setenv("AUTOPILOT_DATA_DIR", str(tmp_path))
    from app import store

    old = time.time() - 200 * 86400
    for i in range(26):
        bid = store.create_backup("gateway_graph", "g1", {"n": i}, reason="before_update")
        conn = store._connect()
        conn.execute("UPDATE backups SET created_at = ? WHERE id = ?", (old + i, bid))
        conn.commit()
        conn.close()

    assert len(store.list_backups(limit=100)) == 26
    res = store.prune_backups(keep_per_target=20, keep_days=90)
    assert res["removed"] == 6, f"应该删掉 6 份，实际 {res}"
    assert len(store.list_backups(limit=100)) == 20, "每个目标必须保留最新 20 份"


# ---------------------------------------------------------------- 3. P1 校准
def test_calibration_does_not_corrupt_profile(tmp_path, monkeypatch):
    """点一次设备校准，不能把房间名 / 在线状态写坏。

    build_home_profile 吃的是原始网关/云端设备（roomName / isOnline），
    而画像里存的是归一化后的（room / online）。早期实现把画像设备当原始设备回灌，
    结果中枢设备房间全变「未分配房间」、仅云端设备全部变离线，且被持久化覆盖。
    """
    monkeypatch.setenv("AUTOPILOT_DATA_DIR", str(tmp_path))
    from app import store

    store.save_home_profile("h", "我的家", {
        "home_id": "h", "home_name": "我的家", "room_count": 2, "device_count": 2,
        "rooms": ["书房", "客厅"],
        "devices": [
            {"did": "d1", "name": "书房灯", "room": "书房", "online": True,
             "in_gateway": True, "in_cloud": True, "role": "light"},
            {"did": "d2", "name": "客厅灯", "room": "客厅", "online": True,
             "in_gateway": False, "in_cloud": True, "role": "light"},
        ],
    })

    from fastapi.testclient import TestClient
    from app.main import app

    client = TestClient(app)
    r = client.post("/api/home/calibrate", json={"did": "d1", "role": "curtain"})
    assert r.status_code == 200

    after = store.get_home_profile()
    by_did = {d["did"]: d for d in after["devices"]}
    assert by_did["d1"]["room"] == "书房", "校准不该把房间改成「未分配房间」"
    assert by_did["d2"]["online"] is True, "校准不该把仅云端设备改成离线"
    assert after["rooms"] == ["书房", "客厅"], "房间列表不该塌掉"
    assert by_did["d1"]["role"] == "curtain", "校准本身要生效"


# ---------------------------------------------------------------- 4. P1 学习口径
def test_learning_ignores_default_disabled(tmp_path, monkeypatch):
    """刚建好、默认停用的规则不算「用户不满意」。"""
    monkeypatch.setenv("AUTOPILOT_DATA_DIR", str(tmp_path))
    from app import learning, store

    store.save_managed_automation({
        "id": "m1", "name": "关灯规则（刚建好）", "template": "", "placement": "gateway_only",
        "home_id": "h", "gateway_gid": "g1", "mihome_scene_id": "", "bridge_id": "",
        "enabled": False,   # 我们自己的默认值
        "blueprint_json": json.dumps({"name": "关灯", "actions": [
            {"kind": "device_prop", "did": "d1", "value": False}]}),
        "compiled_json": "{}", "human_summary_json": "{}", "status": "active",
    })

    out = learning.scan_user_feedback()
    assert out["learned"] == [], f"默认停用不该学出规矩，却学到 {out['learned']}"


def test_learning_counts_disabled_after_being_enabled(tmp_path, monkeypatch):
    """曾经启用过、之后被用户关掉 —— 这才是真负反馈。"""
    monkeypatch.setenv("AUTOPILOT_DATA_DIR", str(tmp_path))
    from app import learning, store

    store.save_managed_automation({
        "id": "m2", "name": "关灯规则", "template": "", "placement": "gateway_only",
        "home_id": "h", "gateway_gid": "g2", "mihome_scene_id": "", "bridge_id": "",
        "enabled": True,
        "blueprint_json": json.dumps({"name": "关灯", "actions": [
            {"kind": "device_prop", "did": "d1", "value": False}]}),
        "compiled_json": "{}", "human_summary_json": "{}", "status": "active",
    })
    store.add_audit_log("chat", "toggle_managed", "managed", "m2", {"enable": True})
    store.update_managed_status("m2", enabled=False)
    store.add_audit_log("chat", "toggle_managed", "managed", "m2", {"enable": False})

    out = learning.scan_user_feedback()
    assert out["learned"], "曾启用后被关掉的应该学到东西"
    assert out["scanned_disabled"] == 1
