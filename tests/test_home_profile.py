from __future__ import annotations

from app import home_profile


def test_build_home_profile_and_calibration():
    gw_devs = {
        "1001": {"name": "玄关吸顶灯", "roomName": "玄关", "model": "yeelink.light.ceiling1", "urn": "urn:miot-spec-v2:device:light:0000A001:yeelink-ceil:1", "online": True},
        "1002": {"name": "玄关人在传感器", "roomName": "玄关", "model": "lumi.sensor_occupy.agl01", "urn": "", "online": True},
        "1003": {"name": "次卧墙壁开关", "roomName": "次卧", "model": "lumi.switch.b1nacn02", "urn": "", "online": True},
        "1004": {"name": "小米中枢网关", "roomName": "客厅", "model": "xiaomi.hub.m1", "urn": "", "online": True},
        "1005": {"name": "多键米极桥", "roomName": "客厅", "model": "lemesh.switch.sw8a01", "urn": "", "online": True},
    }
    cloud_devs = [
        {"did": "1001", "name": "玄关吸顶灯", "model": "yeelink.light.ceiling1", "isOnline": True},
        {"did": "1006", "name": "客厅小爱音箱", "room_name": "客厅", "model": "xiaomi.wifispeaker.lx04", "isOnline": True},
    ]

    prof = home_profile.build_home_profile(
        home_id="h1",
        home_name="测试之家",
        gateway_devices=gw_devs,
        cloud_devices=cloud_devs,
    )
    assert prof["device_count"] == 6
    assert len(prof["hubs"]) == 1
    assert len(prof["bridge_switches"]) == 1
    roles = {d["did"]: d["role"] for d in prof["devices"]}
    assert roles["1001"] == "light"
    assert roles["1002"] == "presence"
    assert roles["1003"] == "wall_switch"
    assert roles["1006"] == "speaker"

    # 墙开与人在传感器应触发歧义校准问题
    q_dids = {q["did"] for q in prof["calibration_questions"]}
    assert "1002" in q_dids
    assert "1003" in q_dids

    # 校准后不再重复提问
    prof2 = home_profile.build_home_profile(
        home_id="h1",
        home_name="测试之家",
        gateway_devices=gw_devs,
        cloud_devices=cloud_devs,
        calibrations={"1003": {"switch_mode": "wired_light"}, "1002": {"mount_scene": "bath_corridor"}},
    )
    assert prof2["calibration_questions"] == []
