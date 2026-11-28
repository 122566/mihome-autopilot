"""L1/L2 的**指标口径**测试（T3）。

为什么单开：原来的 test_evolution.py 只断言 `needs_retry_verify is True`，
从不断言任何**数字**。于是「触发次数」算错 100 倍也不会红。

实测过的错误：把所有 `src_port == "output"` 的行都算成触发，
而一页真机日志 27381 行里有 23902 行都是 output（每个中间节点都从 output 出去），
导致一条从未执行过的自动化也显示「已触发 2 万次」。

这个文件锁三件事：
1. 只有**触发源节点**的产出才算「触发」
2. 变量写入 / 错误码行 不算触发
3. -205006 必须计入错误
"""
from __future__ import annotations

from app import compiler, evolution, store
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


def _setup_managed():
    prof = _prof()
    plan = compiler.compile_spec(
        AutomationSpec.from_dict({
            "name": "指标口径测试",
            "triggers": [{"kind": "device_prop", "did": "102", "siid": 2, "piid": 1078,
                          "operator": "=", "value": False, "last_sec": 600}],
            "actions": [{"kind": "device_prop", "did": "101", "siid": 2, "piid": 1, "value": False}],
        }),
        prof,
    )
    nodes = plan["gateway_graph"]["nodes"]
    trig_node = next(n for n in nodes if n["type"] == "deviceInput")
    # statusLast 也是中间节点
    act_node = next(n for n in nodes if n["type"] == "deviceOutput")
    store.save_managed_automation({
        "id": plan["managed_id"],
        "name": plan["name"],
        "template": "composable_spec",
        "placement": "gateway_only",
        "home_id": "h1",
        "gateway_gid": "G1",
        "mihome_scene_id": "",
        "bridge_id": "",
        "enabled": True,
        "blueprint": plan["blueprint"],
        "compiled": {"gateway_graph": plan["gateway_graph"]},
        "human_summary": plan["human_summary"],
        "status": "active",
    })
    return prof, trig_node["id"], act_node["id"], nodes, plan["managed_id"]


def test_trigger_count_only_counts_trigger_nodes():
    """只有触发源节点的产出算触发；中间节点的 output 不算。"""
    prof, trig_id, act_id, nodes, mid = _setup_managed()
    intermediate = next(
        n["id"] for n in nodes if n["type"] not in ("deviceInput", "deviceOutput", "varSetNumber", "varSetString")
    )

    logs = [
        # 1 次真实触发：触发源 -> 下一步
        f"3|1795773499000|l|G1|{trig_id}.output|{intermediate}.input|null",
        # 中间节点也走了一步（旧实现会把它也算成触发）
        f"3|1795773499100|l|G1|{intermediate}.output|{act_id}.trigger|null",
        # 动作下发
        f"3|1795773499200|l|G1|{act_id}.output|{act_id}.next|null",
    ]
    evolution.run_verifications(logs, prof)
    v = next(x for x in store.list_verifications() if x["managed_id"] == mid)
    summary = v["summary"]
    assert "触发 1 次" in summary, f"触发次数应为 1，实际 summary={summary}"


def test_variable_writes_do_not_count_as_triggers():
    """6 段无端口行（变量写入/定时文本）不该被算成触发。"""
    prof, trig_id, act_id, nodes, mid = _setup_managed()
    logs = [
        f"1|1795773499000|l|G1|{trig_id}.output|x.input|null",
        # 6 段：变量写入
        '3|1795773499100|i|G1|varNode|"某个值"',
        '3|1795773499200|i|G1|varNode2|"另一个值"',
    ]
    evolution.run_verifications(logs, prof)
    v = next(x for x in store.list_verifications() if x["managed_id"] == mid)
    assert "触发 1 次" in v["summary"], f"变量写入不该计入触发，实际={v['summary']}"


def test_205006_counts_as_error():
    """-205006 下发超时必须计入错误数。"""
    prof, trig_id, act_id, nodes, mid = _setup_managed()
    logs = [
        f"3|1795773499000|l|G1|{trig_id}.output|x.input|null",
        f"3|1795773499100|l|G1|{act_id}.output|y.trigger|-205006",
    ]
    evolution.run_verifications(logs, prof)
    v = next(x for x in store.list_verifications() if x["managed_id"] == mid)
    assert v["error_count"] >= 1, f"-205006 应计入错误，实际 error_count={v['error_count']}"


def test_zero_activity_reports_watching():
    """完全没日志 -> watching，不能报 healthy。"""
    prof, trig_id, act_id, nodes, mid = _setup_managed()
    evolution.run_verifications([], prof)
    v = next(x for x in store.list_verifications() if x["managed_id"] == mid)
    assert v["status"] == "watching", f"无日志应为 watching，实际={v['status']}"
    assert v["trigger_count"] == 0
