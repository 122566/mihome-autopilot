from __future__ import annotations

from app import bridge, compiler, config, store
from app.blueprint import AutomationSpec


def _sample_profile():
    return {
        "home_id": "h1",
        "home_name": "测试之家",
        "hubs": [{"did": "9000", "name": "中枢网关", "role": "hub", "in_gateway": True}],
        "bridge_switches": [{"did": "9001", "name": "8键米极桥", "role": "bridge_switch", "spec_hints": {"channels": [{"siid": 2, "piid": 1}, {"siid": 3, "piid": 1}]}}],
        "devices": [
            {"did": "101", "name": "客厅吸顶灯", "room_name": "客厅", "role": "light", "online": True, "in_gateway": True, "in_cloud": True, "urn": "", "spec_hints": {"power_siid": 2, "power_piid": 1}},
            {"did": "102", "name": "客厅灯带", "room_name": "客厅", "role": "light", "online": True, "in_gateway": True, "in_cloud": True, "urn": "", "spec_hints": {"power_siid": 2, "power_piid": 1}},
            {"did": "103", "name": "存在传感器A", "room_name": "客厅", "role": "presence", "online": True, "in_gateway": True, "in_cloud": True, "urn": "", "spec_hints": {"presence_siid": 2, "presence_piid": 1}},
            {"did": "104", "name": "存在传感器B", "room_name": "客厅", "role": "presence", "online": True, "in_gateway": True, "in_cloud": True, "urn": "", "spec_hints": {"presence_siid": 2, "presence_piid": 1}},
            {"did": "107", "name": "小爱音箱", "room_name": "客厅", "role": "speaker", "online": True, "in_gateway": False, "in_cloud": True, "urn": "", "spec_hints": {}},
            {"did": "9000", "name": "中枢网关", "room_name": "客厅", "role": "hub", "online": True, "in_gateway": True, "in_cloud": True, "urn": "", "spec_hints": {}},
        ],
    }


def test_compile_multi_sensor_and_multi_light_with_condition():
    prof = _sample_profile()
    spec_obj = AutomationSpec(
        name="双传感器交叉防误关双灯",
        home_id="h1",
        trigger_logic="all",
        triggers=[
            {"kind": "device_prop", "did": "103", "operator": "=", "value": False, "last_sec": 300},
            {"kind": "device_prop", "did": "104", "operator": "=", "value": False, "last_sec": 300},
        ],
        conditions=[
            {"kind": "time_range", "start_hhmm": "18:00", "end_hhmm": "23:59"},
        ],
        actions=[
            {"kind": "device_prop", "did": "101", "value": False},
            {"kind": "device_prop", "did": "102", "value": False, "delay_sec": 5},
        ],
    )
    plan = compiler.compile_spec(spec_obj, prof)
    assert plan["name"].startswith("[AP]")
    assert plan["placement"] == "gateway_only"
    nodes = plan["gateway_graph"]["nodes"]
    assert any(n["type"] == "logicAnd" for n in nodes)
    assert any(n["type"] == "condition" for n in nodes)
    assert len([n for n in nodes if n["type"] == "deviceOutput"]) == 2
    assert len([n for n in nodes if n["type"] == "statusLast" and n["props"]["timeout"] == 300000]) == 2


def test_compile_dual_bridged_c2g_and_g2c():
    prof = _sample_profile()
    # c2g: 手机围栏离家 -> 中枢本地关双灯
    c2g = AutomationSpec(
        name="离家全关",
        home_id="h1",
        triggers=[{"kind": "geofence", "mode": "away", "label": "手机离开家"}],
        actions=[
            {"kind": "device_prop", "did": "101", "value": False},
            {"kind": "device_prop", "did": "102", "value": False},
        ],
    )
    p1 = compiler.compile_spec(c2g, prof)
    assert p1["placement"] == "dual_bridged"
    assert p1["bridge_binding"]["direction"] == "c2g"
    assert p1["mihome_scene"] is not None
    assert p1["gateway_graph"] is not None

    # g2c: 中枢本地触发 -> 小爱播报
    g2c = AutomationSpec(
        name="无人播报",
        home_id="h1",
        triggers=[{"kind": "device_prop", "did": "103", "operator": "=", "value": False, "last_sec": 60}],
        actions=[{"kind": "speaker_tts", "did": "107", "text": "已无人"}],
    )
    p2 = compiler.compile_spec(g2c, prof)
    assert p2["placement"] == "dual_bridged"
    assert p2["bridge_binding"]["direction"] == "g2c"


def test_unstable_device_auto_retry_verify_and_bridge_fallback():
    prof = _sample_profile()
    store.upsert_device_fact({"did": "101", "name": "客厅吸顶灯", "timeout_count": 5, "needs_retry_verify": True})
    spec_obj = AutomationSpec(
        name="开灯",
        home_id="h1",
        triggers=[{"kind": "device_prop", "did": "103", "operator": "=", "value": True}],
        actions=[{"kind": "device_prop", "did": "101", "value": True}],
    )
    plan = compiler.compile_spec(spec_obj, prof)
    nodes = plan["gateway_graph"]["nodes"]
    assert any(n["type"] == "deviceGet" and n["props"]["did"] == "101" for n in nodes)

    config.save({"bridge": {"prefer_virtual_event": False, "allow_bridge_switch": True}})
    b1 = bridge.allocate_bridge(name="桥1", direction="c2g", home_profile=prof, managed_id="m1")
    b2 = bridge.allocate_bridge(name="桥2", direction="g2c", home_profile=prof, managed_id="m2")
    b3 = bridge.allocate_bridge(name="桥3", direction="c2g", home_profile=prof, managed_id="m3")
    assert b1["kind"] == "bridge_switch"
    assert b2["kind"] == "bridge_switch"
    assert b3["kind"] == "virtual_event"


def test_compiled_nodes_pass_gateway_shape():
    """编译器产出的每个节点都必须满足网关硬格式，否则 -10002 拒收整张图。

    这是最容易被忽略的回归点：结构对了才能写进去，
    而「结构对不对」只有真网关会告诉你，所以在这里用断言把规则固定下来。
    """
    from app import compiler
    from app.blueprint import AutomationSpec

    prof = {
        "home_id": "h1", "hubs": [{"did": "9000"}],
        "devices": [
            {"did": "101", "name": "灯", "role": "light", "urn": "",
             "in_gateway": True, "online": True, "spec_hints": {"power_siid": 2, "power_piid": 1}},
            {"did": "102", "name": "人在", "role": "presence", "urn": "",
             "in_gateway": True, "online": True, "spec_hints": {"presence_siid": 2, "presence_piid": 1078}},
        ],
    }
    plan = compiler.compile_spec(
        AutomationSpec.from_dict({
            "name": "带延时与变量",
            "triggers": [{"kind": "device_prop", "did": "102", "siid": 2, "piid": 1078,
                          "operator": "=", "value": False, "last_sec": 600}],
            "conditions": [{"kind": "time_range", "start_hhmm": "18:00", "end_hhmm": "23:30"}],
            "actions": [
                {"kind": "device_prop", "did": "101", "siid": 2, "piid": 1, "value": False, "delay_sec": 5},
                {"kind": "var_set", "scope": "global", "id": "Vx", "value": 1},
            ],
        }),
        prof,
    )
    nodes = plan["gateway_graph"]["nodes"]
    assert nodes
    for n in nodes:
        cfg = n["cfg"]
        for k in ("pos", "name", "version"):
            assert cfg.get(k) not in (None, ""), f"{n['id']} 缺 cfg.{k}"
        assert isinstance(n["inputs"], dict), f"{n['id']} inputs 必须是 dict"
        assert isinstance(n["outputs"], dict), f"{n['id']} outputs 必须是 dict"
        assert "output" in n["outputs"], f"{n['id']} 缺 output 端口"

    # 时长类节点必须用正确字段名，否则网关不报错但永不生效
    by_type = {n["type"]: n for n in nodes}
    assert by_type["delay"]["props"]["timeout"] == 5000
    assert by_type["statusLast"]["props"]["timeout"] == 600000
    # dtype 只能是这三个值
    for n in nodes:
        dt = (n.get("props") or {}).get("dtype")
        if dt is not None:
            assert dt in ("boolean", "int", "float")


def test_duration_unit_uses_gateway_vocabulary():
    """cfg.unit 只能用 ms/s/min/hour —— 不能是 "sec"。

    真机统计 118 个时长节点，只有 ms/s/min/hour；写 "sec" 会让极客版后台
    按 cfg 显示、实际按 props.timeout 执行，两边对不上。
    """
    from app import compiler
    from app.blueprint import AutomationSpec

    prof = {
        "home_id": "h1", "hubs": [{"did": "9000"}],
        "devices": [
            {"did": "101", "name": "灯", "role": "light", "urn": "", "in_gateway": True,
             "online": True, "spec_hints": {"power_siid": 2, "power_piid": 1}},
        ],
    }
    plan = compiler.compile_spec(
        AutomationSpec.from_dict({
            "name": "延时测试",
            "triggers": [{"kind": "schedule", "time_hhmm": "08:00"}],
            "actions": [{"kind": "device_prop", "did": "101", "siid": 2, "piid": 1,
                         "value": False, "delay_sec": 90}],
        }),
        prof,
    )
    for n in plan["gateway_graph"]["nodes"]:
        if n["type"] in ("delay", "statusLast", "loop", "eventSequence"):
            unit = (n.get("cfg") or {}).get("unit")
            assert unit in ("ms", "s", "min", "hour"), f"{n['id']} unit={unit!r} 非法"
            assert unit != "sec"
