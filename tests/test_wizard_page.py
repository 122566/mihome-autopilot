"""流程向导页（wizard）：静态结构完整性检查。

向导是纯前端功能，但「页面挂载、脚本版本化、模板注册」这几件事
必须由测试钉住 —— 少加载一个 script 就是整页空白，
而浏览器缓存旧 JS 又是「改了看不到效果」的第一来源。
"""
import inspect
import pathlib

ROOT = pathlib.Path(__file__).resolve().parent.parent
STATIC = ROOT / "app" / "static"


def test_wizard_page_mounted_in_index():
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    # 导航项 + 页面区 + 脚本引入三件套缺一不可
    assert 'data-page="wizard"' in html
    assert 'id="page-wizard"' in html
    assert 'src="/static/wizard.js"' in html


def test_wizard_script_is_versioned():
    """wizard.js 必须参与 ?v= 版本号，否则浏览器用旧缓存，改了看不到效果。"""
    import app.main as main

    code = inspect.getsource(main._asset_version)
    assert '"wizard.js"' in code
    html_replace = inspect.getsource(main.index)
    assert "wizard.js?v=" in html_replace


def test_wizard_nav_meta_and_hook():
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    assert 'wizard: ["流程向导"' in js
    # 进入向导页时必须刷新设备目录并重绘当前步骤
    assert 'typeof window.wzEnter === "function"' in js


def test_wizard_templates_registered():
    """8 个场景模板都要注册，向导引擎才能按 id 找到。"""
    js = (STATIC / "wizard.js").read_text(encoding="utf-8")
    for tid in ("light_scene", "away", "home", "switch_curtain",
                "sensor_link", "schedule", "climate", "door"):
        assert f'id: "{tid}"' in js, f"模板 {tid} 未注册"
    # 模板卡片渲染与编译/部署闭环必须存在
    assert "wzRenderTemplateGrid" in js
    assert 'api("/api/plan/compile"' in js
    assert 'api("/api/plan/deploy"' in js


# ---------------------------------------------------------------- 蓝图形状编译级验证
# 向导是纯前端，它交给后端的只有蓝图 spec。这里把向导会发出的几种
# 典型结构原样走一遍 /api/plan/compile，保证形状与编译器兼容。

def _seed_wizard_home(with_hub: bool):
    from app import store

    profile = {
        "home_id": "h", "home_name": "测试之家", "rooms": ["客厅"],
        "devices": [
            {"did": "light1", "name": "客厅主灯", "room": "客厅", "online": True,
             "in_gateway": True, "in_cloud": True, "role": "light",
             "urn": "", "model": "", "spec_hints": {"power_siid": 2, "power_piid": 1}},
            {"did": "sw1", "name": "客厅开关", "room": "客厅", "online": True,
             "in_gateway": True, "in_cloud": True, "role": "wall_switch",
             "urn": "", "model": "", "spec_hints": {"power_siid": 2, "power_piid": 1}},
            {"did": "curtain1", "name": "客厅窗帘", "room": "客厅", "online": True,
             "in_gateway": True, "in_cloud": True, "role": "curtain",
             "urn": "", "model": "", "spec_hints": {}},
            {"did": "speaker1", "name": "小爱音箱", "room": "客厅", "online": True,
             "in_gateway": False, "in_cloud": True, "role": "speaker",
             "urn": "", "model": "", "spec_hints": {}},
        ],
    }
    if with_hub:
        profile["hubs"] = [{"did": "hub1", "name": "中枢网关"}]
    store.save_home_profile("h", "测试之家", profile)
    return profile


def _compile(spec):
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as c:
        r = c.post("/api/plan/compile", json=spec)
    return r


def test_wizard_away_shape_compiles_to_cloud_scene():
    """离家模式：手机围栏 + 手机通知 → 编译出米家云端场景。

    注意动作只放 cloud_push：云侧设备动作需要米家登录态取 sa_id，
    离线测不了（那条链路已被 test_mihome_scene_payload 覆盖）。
    """
    _seed_wizard_home(with_hub=False)
    r = _compile({
        "name": "离家模式",
        "trigger_logic": "any", "condition_logic": "all",
        "preferred_placement": "auto",
        "triggers": [{"kind": "geofence", "mode": "away"}],
        "actions": [
            {"kind": "cloud_push", "text": "离家模式已启动"},
        ],
    })
    assert r.status_code == 200, r.text
    assert r.json()["plan"].get("mihome_scene"), "离家模式应编译出米家云端场景"


def test_wizard_schedule_shape_compiles_to_gateway():
    """定时自动化：工作日 07:30 + 设备动作 → 中枢本地图。"""
    _seed_wizard_home(with_hub=True)
    r = _compile({
        "name": "工作日开灯",
        "trigger_logic": "any", "condition_logic": "all",
        "preferred_placement": "gateway_only",
        "triggers": [{"kind": "schedule", "time_hhmm": "07:30", "weekdays": [1, 2, 3, 4, 5]}],
        "conditions": [{"kind": "time_range", "start_hhmm": "18:00", "end_hhmm": "23:59"}],
        "actions": [
            {"kind": "device_prop", "did": "light1", "siid": 2, "piid": 1, "value": True, "delay_sec": 0},
        ],
    })
    assert r.status_code == 200, r.text
    plan = r.json()["plan"]
    assert plan.get("gateway_graph"), "定时自动化应编译出中枢本地图"
    assert "07:30" in (plan.get("human_summary") or {}).get("trigger", "")


def test_wizard_key_to_curtain_shape_compiles():
    """按键控制窗帘：开关按键触发 + 窗帘开合动作 → 中枢本地图。"""
    _seed_wizard_home(with_hub=True)
    r = _compile({
        "name": "按键控制窗帘",
        "trigger_logic": "any", "condition_logic": "all",
        "preferred_placement": "gateway_only",
        "triggers": [{"kind": "device_prop", "did": "sw1", "siid": 2, "piid": 1,
                      "operator": "=", "value": True, "last_sec": 0}],
        "actions": [
            {"kind": "device_prop", "did": "curtain1", "siid": 2, "piid": 3, "value": 0, "delay_sec": 0},
        ],
    })
    assert r.status_code == 200, r.text
    assert r.json()["plan"].get("gateway_graph")


def test_wizard_tts_in_gateway_only_flagged_by_validation():
    """向导附加项「小爱播报」在「只用中枢」下落点不可满足时，校验要拦下来。"""
    _seed_wizard_home(with_hub=True)
    r = _compile({
        "name": "传感器联动",
        "trigger_logic": "any", "condition_logic": "all",
        "preferred_placement": "gateway_only",
        "triggers": [{"kind": "schedule", "time_hhmm": "08:00"}],
        "actions": [
            {"kind": "speaker_tts", "did": "speaker1", "text": "该关灯啦"},
        ],
    })
    assert r.status_code == 200, r.text
    val = r.json()["validation"]
    assert not val["ok"], "中枢本地做不到小爱播报，校验必须给出错误而不是静默换落点"
    assert any("小爱" in e or "云端" in e for e in val["errors"]), val["errors"]
