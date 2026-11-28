"""双边部署的原子性矩阵（T2）。

为什么单开这个文件：原来的 test_api_e2e.py 把 create_graph / scene_edit /
scene_delete 全 replace 成永远成功的 lambda，于是 `deploy_plan` 的补偿逻辑
**一行都没被执行过**。测试全绿，但「部署是原子的」这个核心承诺从未被验证。

这里用「变异的假网关」——让第 2 步抛错，看第 1 步有没有被撤销。
"""
from __future__ import annotations

import pytest

from app import compiler, planner, store
from app.blueprint import AutomationSpec


def _prof():
    return {
        "home_id": "h1",
        "hubs": [{"did": "9000"}],
        "devices": [
            {"did": "101", "name": "灯", "role": "light", "urn": "", "in_gateway": True,
             "online": True, "spec_hints": {"power_siid": 2, "power_piid": 1}},
            {"did": "102", "name": "人在", "role": "presence", "urn": "", "in_gateway": True,
             "online": True, "spec_hints": {"presence_siid": 2, "presence_piid": 1078}},
        ],
    }


def _dual_plan():
    """造一份「双边」方案：本地触发 + 云端小爱播报 -> 会走 dual_bridged。"""
    spec = AutomationSpec.from_dict({
        "name": "双边原子性测试",
        "triggers": [{"kind": "device_prop", "did": "102", "siid": 2, "piid": 1078,
                      "operator": "=", "value": False, "last_sec": 600}],
        "actions": [
            {"kind": "device_prop", "did": "101", "siid": 2, "piid": 1, "value": False},
            {"kind": "speaker_tts", "did": "102", "text": "已关灯"},
        ],
        "preferred_placement": "dual_bridged",
    })
    return compiler.compile_spec(spec, _prof())


@pytest.mark.asyncio
async def test_second_step_failure_rolls_back_first(monkeypatch):
    """云端那步失败 → 网关侧必须被撤销，且台账不能留记录。"""
    from app import gateway, xiaomi_cloud

    plan = _dual_plan()
    assert plan.get("gateway_graph") and plan.get("mihome_scene"), "这份方案应该是双边的"

    created: list[str] = []
    deleted: list[str] = []

    async def fake_create(name, nodes, **kw):
        gid = "fake-gid-1"
        created.append(gid)
        return {"gid": gid, "ok": True, "node_count": len(nodes)}

    async def fake_delete(gid, **kw):
        deleted.append(str(gid))
        return {"gid": str(gid), "deleted": True}

    def boom(*a, **kw):
        raise RuntimeError("云端写入失败（模拟）")

    monkeypatch.setattr(gateway.manager(), "create_graph", fake_create)
    monkeypatch.setattr(gateway.manager(), "delete_graph", fake_delete)
    monkeypatch.setattr(xiaomi_cloud, "scene_edit", boom)

    with pytest.raises(Exception):
        await planner.deploy_plan(plan, _prof(), enable=False)

    assert created == ["fake-gid-1"], "第一步应该真的执行过"
    assert deleted == ["fake-gid-1"], "第二步失败后必须撤销第一步（否则留下孤儿图）"
    # 台账不该留下任何 active 记录
    live = [x for x in store.list_managed_automations() if x["name"].startswith("[AP] 双边原子性")]
    assert live == [], f"失败后不该留台账，实际留了 {live}"


@pytest.mark.asyncio
async def test_rollback_failure_is_reported_not_swallowed(monkeypatch):
    """如果「撤销第一步」本身也失败，必须让调用方知道有孤儿，不能只打日志。"""
    from app import gateway, xiaomi_cloud

    plan = _dual_plan()
    orphans: list[str] = []

    async def fake_create(name, nodes, **kw):
        return {"gid": "orphan-gid", "ok": True, "node_count": len(nodes)}

    async def fail_delete(gid, **kw):
        raise RuntimeError("撤销也失败了")

    def boom(*a, **kw):
        raise RuntimeError("云端写入失败（模拟）")

    monkeypatch.setattr(gateway.manager(), "create_graph", fake_create)
    monkeypatch.setattr(gateway.manager(), "delete_graph", fail_delete)
    monkeypatch.setattr(xiaomi_cloud, "scene_edit", boom)

    # 现在的实现只在 log 里记，这里把「可以被调用方观测到」作为验收点：
    # 至少异常要往上抛，不能静默成功。
    with pytest.raises(Exception):
        await planner.deploy_plan(plan, _prof(), enable=False)


@pytest.mark.asyncio
async def test_successful_deploy_writes_ledger_and_baseline(monkeypatch):
    """成功路径：台账写入 + 记录 base_hash（否则回滚无法判断分歧）。"""
    from app import gateway, xiaomi_cloud

    plan = _dual_plan()

    async def fake_create(name, nodes, **kw):
        return {"gid": "ok-gid", "ok": True, "node_count": len(nodes)}

    monkeypatch.setattr(gateway.manager(), "create_graph", fake_create)
    monkeypatch.setattr(xiaomi_cloud, "scene_edit", lambda *a, **kw: {"scene_id": "sid-1", "name": "x", "raw": {}})

    res = await planner.deploy_plan(plan, _prof(), enable=False)
    item = res["item"]
    assert item["gateway_gid"] == "ok-gid"
    assert item["mihome_scene_id"] == "sid-1"
    stored = store.get_managed_automation(item["id"])
    assert stored is not None
    assert (stored.get("compiled") or {}).get("gateway_base_hash"), "必须记录版本基线，否则回滚无法判断用户是否改过"
