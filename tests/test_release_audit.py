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
        "rooms": ["测试房间", "客厅"],
        "devices": [
            {"did": "d1", "name": "测试灯", "room": "测试房间", "online": True,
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
    assert by_did["d1"]["room"] == "测试房间", "校准不该把房间改成「未分配房间」"
    assert by_did["d2"]["online"] is True, "校准不该把仅云端设备改成离线"
    assert after["rooms"] == ["测试房间", "客厅"], "房间列表不该塌掉"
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


# ---------------------------------------------------------------- 清理强制检查
def test_cleanup_script_exists_and_runs():
    """必须有可执行的残留清理器 —— 「测完要清理」不能只靠自觉。"""
    import subprocess
    import sys
    from pathlib import Path

    script = Path(__file__).resolve().parent.parent / "scripts" / "cleanup_test_artifacts.py"
    assert script.exists(), "缺少 scripts/cleanup_test_artifacts.py"

    # 只检查模式：不传 --apply 绝不动数据
    # encoding 显式指定：Windows 上 text=True 默认按 GBK 解码，
    # 子进程输出 UTF-8 中文时 r.stdout 会变成 None（见下面 None 兜底）。
    r = subprocess.run(
        [sys.executable, str(script)],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120,
    )
    out = (r.stdout or "") + (r.stderr or "")
    # 要么干净（exit 0），要么报告有残留（exit 1）。不能崩。
    assert r.returncode in (0, 1), f"清理器异常退出 {r.returncode}: {out[:500]}"
    assert "Traceback" not in out, f"清理器抛异常: {out[:500]}"


def test_cleanup_script_is_readonly_without_apply():
    """不加 --apply 时绝不能有删除动作。"""
    from pathlib import Path

    src = (Path(__file__).resolve().parent.parent
           / "scripts" / "cleanup_test_artifacts.py").read_text(encoding="utf-8")
    # 删除调用必须都在 do_clean 里，且 do_clean 只在 args.apply 时被调用
    assert "async def do_clean" in src
    assert "if args.apply and found:" in src


def test_cleanup_handles_db_dirty_when_cloud_clean():
    """云端干净但数据库有脏行时，--apply 必须仍然去清数据库。

    踩过的坑：清理脚本原来写的是 `if args.apply and found:`，
    `found` 只是云端残留。云端干净、数据库躺着记录时，--apply 什么也不做，
    最后还无条件打印「✅ 全部干净」—— 脚本说干净，DB 里全是脏行。
    """
    from pathlib import Path

    src = (Path(__file__).resolve().parent.parent
           / "scripts" / "cleanup_test_artifacts.py").read_text(encoding="utf-8")

    # 必须把数据库脏不脏单独算出来
    assert "db_dirty" in src, "清理脚本没有单独判断数据库是否脏"
    # 触发清理的条件必须同时考虑云端和数据库
    assert "if args.apply and (found or db_dirty):" in src
    # 不能无条件报「全部干净」
    assert "print(\"\\n✅ 全部干净\")\n    return 0" in src
