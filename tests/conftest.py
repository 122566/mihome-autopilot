from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import ai, mihome_scene_ids, spec, store, xiaomi_cloud


@pytest.fixture(autouse=True)
def isolated_data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("AUTOPILOT_DATA_DIR", str(tmp_path / "data"))
    store.reset_init_cache()
    spec._MEM.clear()
    spec._DEAD.clear()
    # 模块级缓存也必须清，否则上一个用例拉到的数据会串到下一个
    # （比如 TCA 表、米家场景列表、AI 共享连接池）
    mihome_scene_ids.invalidate_cache()
    xiaomi_cloud.invalidate_scene_cache()
    ai._SHARED_CLIENT = None
    yield tmp_path
