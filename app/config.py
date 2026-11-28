"""配置管理与路径解析（零私有硬编码）。"""
from __future__ import annotations

import copy
import json
import os
import tempfile
import threading
from pathlib import Path
from typing import Any

APP_DIR = Path(__file__).resolve().parent
PROJECT_DIR = APP_DIR.parent

_LOCK = threading.RLock()


def data_dir() -> Path:
    env = os.environ.get("AUTOPILOT_DATA_DIR", "").strip()
    return Path(env) if env else (PROJECT_DIR / "data")


def knowledge_dir() -> Path:
    env = os.environ.get("AUTOPILOT_KNOWLEDGE_DIR", "").strip()
    return Path(env) if env else (PROJECT_DIR / "knowledge")


def config_path() -> Path:
    return data_dir() / "config.json"


DEFAULT_CONFIG: dict[str, Any] = {
    "managed_prefix": "[AP]",
    "gateway": {
        "hub_did": "",
        "host": "",
        "port": 80,
        "home_id": "",
        "home_name": "",
        "auto_connect": True,
    },
    "ai": {
        "protocol": "openai",
        "base_url": "https://api.openai.com/v1",
        "api_key": "",
        "model": "gpt-4o-mini",
        "timeout": 90.0,
    },
    "bridge": {
        "prefer_virtual_event": True,
        "allow_bridge_switch": True,
    },
    "evolution": {
        "scan_interval_sec": 300,
        "reopen_window_sec": 120,
        "reopen_threshold": 2,
        "timeout_retry_threshold": 3,
    },
    "cloud": {
        "write_min_interval_sec": 1.0,
        "allow_unmanaged_write": False,
    },
}


def _merge(base: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(base)
    for k, v in (patch or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def ensure_dirs() -> None:
    d = data_dir()
    (d / "backups").mkdir(parents=True, exist_ok=True)
    (d / "miot_spec").mkdir(parents=True, exist_ok=True)
    (knowledge_dir() / "learned").mkdir(parents=True, exist_ok=True)


def load() -> dict[str, Any]:
    with _LOCK:
        ensure_dirs()
        p = config_path()
        if not p.exists():
            return copy.deepcopy(DEFAULT_CONFIG)
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return copy.deepcopy(DEFAULT_CONFIG)
        if not isinstance(raw, dict):
            return copy.deepcopy(DEFAULT_CONFIG)
        return _merge(DEFAULT_CONFIG, raw)


def save(patch: dict[str, Any]) -> dict[str, Any]:
    with _LOCK:
        ensure_dirs()
        cur = load()
        nxt = _merge(cur, patch)
        p = config_path()
        fd, tmp = tempfile.mkstemp(dir=str(p.parent), prefix=".cfg-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(nxt, f, ensure_ascii=False, indent=2)
            os.replace(tmp, p)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
        return nxt


def mask_secret(s: str) -> str:
    s = str(s or "").strip()
    if not s:
        return ""
    if len(s) <= 8:
        return "*" * len(s)
    return s[:4] + "*" * (len(s) - 8) + s[-4:]


def public_view(cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    c = copy.deepcopy(cfg if cfg is not None else load())
    ai = c.get("ai") or {}
    if ai.get("api_key"):
        ai["api_key_masked"] = mask_secret(ai["api_key"])
        ai["has_api_key"] = True
        ai["api_key"] = ""
    else:
        ai["api_key_masked"] = ""
        ai["has_api_key"] = False
    return c
