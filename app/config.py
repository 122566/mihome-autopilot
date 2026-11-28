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
    # 数据保留策略。备份是回滚的唯一依据，所以**永远保留每个目标的最新 N 份**，
    # 只清「又老又超量」的那部分。
    "retention": {
        "backup_keep_per_target": 20,
        "backup_keep_days": 90,
        "chat_keep_days": 30,
        "audit_keep_days": 90,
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


# 允许通过 API 修改的键。安全类开关不在其中 ——
# `cloud.allow_unmanaged_write` 一旦被放开，云端「只动托管场景」的护栏就整体失效，
# 所以它只能改配置文件，不能经由 HTTP 打开。
_API_WRITABLE = {"managed_prefix", "ai", "gateway", "bridge", "evolution", "retention"}
_API_FORBIDDEN = {"cloud"}   # 整段禁止经 API 写


def save(patch: dict[str, Any], *, from_api: bool = False) -> dict[str, Any]:
    if from_api and isinstance(patch, dict):
        blocked = [k for k in patch if k in _API_FORBIDDEN]
        if blocked:
            raise ValueError(
                "这些设置不允许通过页面/接口修改（涉及安全护栏）：" + "、".join(blocked)
                + "。需要的话请直接编辑 data/config.json。"
            )
        patch = {k: v for k, v in patch.items() if k in _API_WRITABLE}
    ai_patch = patch.get("ai") if isinstance(patch, dict) else None
    if isinstance(ai_patch, dict):
        url = str(ai_patch.get("base_url") or "").strip()
        if url and not (url.startswith("http://") or url.startswith("https://")):
            raise ValueError(
                f"AI 接口地址必须以 http:// 或 https:// 开头，你填的是「{url}」。"
                "通常应该是 https://api.openai.com/v1 这种格式。"
            )
        model = str(ai_patch.get("model") or "").strip()
        if model and " " in model:
            raise ValueError(f"模型名称不能带空格：「{model}」")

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
