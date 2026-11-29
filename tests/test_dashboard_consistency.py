"""首页那句结论的自洽性。

踩过的坑：概览页顶上写着「还没连上」，紧接着下面一张绿卡片写
「一切正常，所有自动化都在正常运转」。两句话互相打脸。

根因是健康检查只统计「有没有自动化在报错」，没连网关时一条数据都读不到，
于是 problems 为空 → 判成 ok。**没连上不是健康，是查不了。**
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app import main, store


@pytest.fixture()
def client(monkeypatch):
    # 有设备画像，但网关没连
    monkeypatch.setattr(
        store, "get_home_profile",
        lambda: {"home_id": "h1", "devices": [
            {"did": "101", "name": "卧室灯", "online": True},
        ]},
    )
    monkeypatch.setattr(store, "list_managed_automations", lambda: [])
    monkeypatch.setattr(store, "list_verifications", lambda: [])
    monkeypatch.setattr(store, "list_device_facts", lambda: [])
    monkeypatch.setattr(store, "list_proposals", lambda *a, **k: [])
    return TestClient(main.app)


def _gw(monkeypatch, state: str):
    # ⚠️ 要 patch `main.gw_manager`，不是 `gateway.manager`。
    # main.py 里是 `from .gateway import manager as gw_manager`，名字已经绑死了。
    fake = type("M", (), {"status": lambda self: {"state": state}})()
    monkeypatch.setattr(main, "gw_manager", lambda: fake)


def test_not_connected_never_says_all_good(client, monkeypatch):
    """没连网关时，不能说「一切正常」。"""
    _gw(monkeypatch, "disconnected")
    h = client.get("/api/health/overview").json()
    assert h["level"] != "ok"
    assert "一切正常" not in h["verdict"]
    assert h["gateway_state"] == "disconnected"
    # 必须明确告诉用户「查不了」，而不是留个空结论
    assert "连" in h["detail"] or "查不了" in h["verdict"]


def test_no_profile_says_not_started(client, monkeypatch):
    """连画像都没有时，说「还没开始」，不是「一切正常」。"""
    monkeypatch.setattr(store, "get_home_profile", lambda: {})
    _gw(monkeypatch, "disconnected")
    h = client.get("/api/health/overview").json()
    assert h["verdict"] == "还没开始"
    assert h["level"] != "ok"


def test_connected_can_report_ok(client, monkeypatch):
    """连上了、也真没问题，才允许说「一切正常」。"""
    _gw(monkeypatch, "connected")
    h = client.get("/api/health/overview").json()
    assert h["level"] == "ok"
    assert h["gateway_state"] == "connected"
