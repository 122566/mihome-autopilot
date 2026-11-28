from __future__ import annotations

from app import spec, store, validator


def _prof():
    return {
        "home_id": "h1",
        "hubs": [{"did": "9000"}],
        "devices": [
            {"did": "101", "name": "传感器", "urn": "urn:miot-spec-v2:device:sensor:0000A001:test:1", "online": True},
        ],
    }


def _node(nid, ntype, props, *, inputs=None, outputs=None, cfg_extra=None):
    """按**真实网关格式**造节点（cfg 必备 pos/name/version、inputs 是 dict、outputs 带 output）。"""
    return {
        "id": nid,
        "type": ntype,
        "cfg": {"pos": {"x": 0, "y": 0, "width": 190, "height": 148}, "name": ntype, "version": 0, **(cfg_extra or {})},
        "inputs": inputs if inputs is not None else {},
        "outputs": outputs if outputs is not None else {"output": []},
        "props": props,
    }


def test_validator_catches_readonly_spec_and_pitfalls():
    spec.put_memory(
        "urn:miot-spec-v2:device:sensor:0000A001:test:1",
        {
            "urn": "urn:miot-spec-v2:device:sensor:0000A001:test:1",
            "services": {
                "2": {
                    "name": "存在传感器",
                    "props": {"1": "有人状态", "2": "无移动档位"},
                    "prop_meta": {
                        "1": {"access": ["read", "notify"]},
                        "2": {"access": ["read", "notify"], "value_list": [{"value": 1, "description": "1分钟"}]},
                    },
                    "vlist": {"2:1": "1分钟"},
                }
            },
        },
    )

    bad_plan = {
        "name": "[AP] 错误测试",
        "gateway_graph": {
            "name": "[AP] 错误测试",
            "nodes": [
                _node("n1", "deviceInput", {"did": "101", "siid": 2, "piid": 1}, outputs={"output": ["n2.input"]}),
                # statusLast 用秒（30）而不是毫秒 -> 必须被抓
                _node("n2", "statusLast", {"timeout": 30}, inputs={"input": None}, outputs={"output": ["n3.trigger"]}),
                # deviceOutput 写只读属性 -> 必须被抓
                _node("n3", "deviceOutput", {"did": "101", "siid": 2, "piid": 1, "value": False},
                      inputs={"trigger": None}, outputs={"output": []}),
                # deviceGet 读枚举属性 -> 必须被抓
                _node("n4", "deviceGet", {"did": "101", "siid": 2, "piid": 2},
                      inputs={"input": None}, outputs={"output": [], "output2": []}),
                # loop 没有 start 连线 -> 必须被抓
                _node("n5", "loop", {"interval": 600000}, inputs={"start": None, "stop": None}),
            ],
        },
        "mihome_scene": {"name": "无前缀场景", "home_id": "h1", "scene_trigger": {"triggers": []}, "scene_action": {"actions": []}},
    }

    res = validator.validate_plan(bad_plan, _prof())
    assert res["ok"] is False
    joined = "\n".join(res["errors"])
    assert "毫秒" in joined
    assert "只读属性" in joined
    assert "枚举属性" in joined
    assert "缺少 start" in joined
    assert "托管前缀" in joined


def test_validator_rejects_node_missing_gateway_shape():
    """缺 cfg / inputs 用 list / outputs 缺 output —— 网关会直接 -10002 拒收整张图。"""
    plan = {
        "name": "[AP] 格式错误",
        "gateway_graph": {
            "name": "[AP] 格式错误",
            "nodes": [
                {"id": "n1", "type": "deviceInput", "inputs": [], "outputs": {"output": ["n2.trigger"]},
                 "props": {"did": "101", "siid": 2, "piid": 1}},
                {"id": "n2", "type": "deviceOutput", "inputs": ["trigger"], "outputs": {},
                 "props": {"did": "101", "siid": 2, "piid": 1, "value": False}},
            ],
        },
    }
    res = validator.validate_plan(plan, _prof())
    assert res["ok"] is False
    joined = "\n".join(res["errors"])
    assert "cfg.version" in joined
    assert "inputs 必须是字典" in joined
    assert "No output" in joined


def test_validator_rejects_delay_wrong_field():
    """delay 写成 props.delay（而不是 props.timeout）：网关不报错，但节点永不生效。"""
    plan = {
        "name": "[AP] 延时错误",
        "gateway_graph": {
            "name": "[AP] 延时错误",
            "nodes": [
                _node("n1", "deviceInput", {"did": "101", "siid": 2, "piid": 1}, outputs={"output": ["n2.input"]}),
                _node("n2", "delay", {"delay": 5000}, inputs={"input": None}, outputs={"output": ["n3.trigger"]}),
                _node("n3", "deviceOutput", {"did": "101", "siid": 2, "piid": 1, "value": False},
                      inputs={"trigger": None}),
            ],
        },
    }
    res = validator.validate_plan(plan, _prof())
    assert res["ok"] is False
    assert "props.timeout" in "\n".join(res["errors"])


def test_validator_catches_bridge_cycle_and_learned_guard():
    # 跨规则回声闭环：规则 m1 往事件总线写（c2g），规则 m2 又从**同一个事件**读（g2c）。
    # 这正是「事件自己触发自己」的死循环；旧实现按 managed_id 分组、
    # 只查「同一条规则同时持有双向」，跨规则场景永远检不出来。
    # 两条规则用不同的 channel_key，但 meta.event_name 指向同一个网关事件，
    # 在网关侧就是同一个事件 —— 这才是真实会发生的回声形态。
    store.save_bridge_allocation({
        "id": "b1", "kind": "virtual_event", "direction": "c2g",
        "channel_key": "vevent:9000:ap:x:c2g", "managed_id": "m1", "meta": {"event_name": "ap:x"},
    })
    store.save_bridge_allocation({
        "id": "b2", "kind": "virtual_event", "direction": "g2c",
        "channel_key": "vevent:9000:ap:x:g2c", "managed_id": "m2", "meta": {"event_name": "ap:x"},
    })
    store.add_learned_rule(
        "客厅防误关下限", "延时不能低于300秒", scope_type="global", rule_kind="guard", guard={"min_no_person_sec": 300}
    )

    plan = {
        "name": "[AP] 关灯",
        "blueprint": {"triggers": [{"kind": "device_prop", "did": "101", "last_sec": 120}]},
        "gateway_graph": {
            "name": "[AP] 关灯",
            "nodes": [
                _node("n1", "deviceInput", {"did": "101", "siid": 2, "piid": 1}, outputs={"output": ["n2.trigger"]}),
                _node("n2", "deviceOutput", {"did": "101", "siid": 2, "piid": 1, "value": False},
                      inputs={"trigger": None}),
            ],
        },
    }
    res = validator.validate_plan(plan, _prof())
    assert res["ok"] is False
    joined = "\n".join(res["errors"])
    assert "回声" in joined
    assert "保护下限 300s" in joined


def test_validator_rejects_bad_dtype():
    """dtype 写 number/string 会被网关 -10002 拒收（真机只认 boolean/int/float）。"""
    plan = {
        "name": "[AP] dtype 错误",
        "gateway_graph": {
            "name": "[AP] dtype 错误",
            "nodes": [
                _node("n1", "deviceInput", {"did": "101", "siid": 2, "piid": 1, "dtype": "number"},
                      outputs={"output": ["n2.trigger"]}),
                _node("n2", "deviceOutput", {"did": "101", "siid": 2, "piid": 1, "value": False},
                      inputs={"trigger": None}),
            ],
        },
    }
    res = validator.validate_plan(plan, _prof())
    assert res["ok"] is False
    assert "dtype" in "\n".join(res["errors"])


def test_validator_catches_port_clash_on_value_port():
    """多路上游写同一个「值语义」端口 → 网关静默覆盖，必须拦下。

    真实事故（xgg）：logicAnd 只有 input0/input1，却接了 4 路上游，
    两路写 input0、两路写 input1。图上看着逻辑完整，实际只生效一路。
    """
    nodes = [
        _node("t1", "deviceInput", {"did": "101", "siid": 2, "piid": 1},
              outputs={"output": ["and.input0"]}),
        _node("t2", "deviceInput", {"did": "101", "siid": 2, "piid": 1},
              outputs={"output": ["and.input0"]}),   # ← 和 t1 抢同一个端口
        _node("t3", "deviceInput", {"did": "101", "siid": 2, "piid": 1},
              outputs={"output": ["and.input1"]}),
        _node("and", "logicAnd", {}, inputs={"input0": None, "input1": None},
              outputs={"output": ["out.trigger"]}),
        _node("out", "deviceOutput", {"did": "101", "siid": 2, "piid": 1, "value": False},
              inputs={"trigger": None}),
    ]
    plan = {"name": "[AP] 端口冲突", "gateway_graph": {"name": "[AP] 端口冲突", "nodes": nodes}}
    res = validator.validate_plan(plan, _prof())
    assert res["ok"] is False
    assert "端口冲突" in "\n".join(res["errors"])


def test_validator_allows_multiple_writers_on_event_port():
    """事件语义端口多路是合法设计，绝不能误拦。

    condition.trigger 同时接「按键」和「判据翻真」是刻意为之（xgg 的两个真实修复）。
    """
    nodes = [
        _node("btn", "deviceInput", {"did": "101", "siid": 2, "piid": 1},
              outputs={"output": ["cond.trigger"]}),
        _node("gate", "deviceInput", {"did": "101", "siid": 2, "piid": 1},
              outputs={"output": ["cond.trigger"]}),   # ← 第二路写 trigger，合法
        _node("cond", "condition", {}, inputs={"trigger": None, "condition": None},
              outputs={"met": ["out.trigger"], "unmet": []}),
        _node("guard", "deviceInput", {"did": "101", "siid": 2, "piid": 1},
              outputs={"output": ["cond.condition"]}),
        _node("out", "deviceOutput", {"did": "101", "siid": 2, "piid": 1, "value": False},
              inputs={"trigger": None}),
    ]
    plan = {"name": "[AP] 事件端口多路", "gateway_graph": {"name": "[AP] 事件端口多路", "nodes": nodes}}
    res = validator.validate_plan(plan, _prof())
    assert "端口冲突" not in "\n".join(res["errors"])


def test_validator_catches_dangling_logicand_input():
    """logicAnd 声明了没有上游的端口 → 整个节点不求值（不是只影响那个端口）。"""
    nodes = [
        _node("t1", "deviceInput", {"did": "101", "siid": 2, "piid": 1},
              outputs={"output": ["and.input0"]}),
        # 只接了 input0，却声明了 input0/input1/input2
        _node("and", "logicAnd", {}, inputs={"input0": None, "input1": None, "input2": None},
              outputs={"output": ["out.trigger"]}),
        _node("out", "deviceOutput", {"did": "101", "siid": 2, "piid": 1, "value": False},
              inputs={"trigger": None}),
    ]
    plan = {"name": "[AP] 悬空输入", "gateway_graph": {"name": "[AP] 悬空输入", "nodes": nodes}}
    res = validator.validate_plan(plan, _prof())
    assert res["ok"] is False
    joined = "\n".join(res["errors"])
    assert "没有上游的端口" in joined


def test_validator_rejects_sec_unit():
    """cfg.unit 写 "sec" 必须被拦（真机只认 ms/s/min/hour）。"""
    plan = {
        "name": "[AP] unit 错误",
        "gateway_graph": {
            "name": "[AP] unit 错误",
            "nodes": [
                _node("n1", "deviceInput", {"did": "101", "siid": 2, "piid": 1},
                      outputs={"output": ["n2.input"]}),
                _node("n2", "delay", {"timeout": 5000}, inputs={"input": None},
                      outputs={"output": ["n3.trigger"]},
                      cfg_extra={"unit": "sec", "value": 5}),
                _node("n3", "deviceOutput", {"did": "101", "siid": 2, "piid": 1, "value": False},
                      inputs={"trigger": None}),
            ],
        },
    }
    res = validator.validate_plan(plan, _prof())
    assert res["ok"] is False
    assert "cfg.unit" in "\n".join(res["errors"])
