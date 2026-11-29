"""真实设备测试的安全闸门（通用机制，不含任何私人数据）。

配套文档：`TESTING-RULES.local.md`（本地文件，不进 GitHub）。
设备白名单放在 `TESTING-RULES.local.json`（同样不进 GitHub）——
因为里面是真实设备 did，属于私人信息，不该出现在公开仓库里。

**这个文件可以安全地提交到公开仓库**：它只有机制，没有数据。

用法：

    from tests.live_guard import load_allowlist, require_writable

    allow = load_allowlist()                   # 读本地白名单
    dev = require_writable(did, profile, allow)  # 不在可测房间就抛异常，测试直接红

设计原则：**默认拒绝。** 拿不到房间信息时当作「不在可测房间」，
而不是「大概是吧就放行」—— 猜错的代价是半夜把测试灯点亮。

本地白名单格式（`TESTING-RULES.local.json`）：

    {
      "test_room": "你允许测试的房间名",
      "writable": {"<did>": "设备名"},
      "readonly": {"<did>": "设备名"},
      "forbidden": {"<did>": "为什么不能碰"}
    }
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

LOCAL_CONFIG = Path(__file__).resolve().parent.parent / "TESTING-RULES.local.json"

TEST_NAME_MARK = "TEST"


class UnsafeTestTarget(Exception):
    """测试目标不安全。消息要写清「为什么不行」，方便立刻换设备。"""


class AllowlistMissing(Exception):
    """本地白名单不存在。真实设备测试必须先建好它。"""


def load_allowlist(path: Path | None = None) -> dict[str, Any]:
    """读本地白名单。不存在就抛错，**不要静默返回空表**。

    静默返回空的后果：所有设备都被判「不在白名单」，
    测试会全部跳过而不是报错 —— 于是「跑绿了但什么都没测」。
    """
    p = Path(path or os.environ.get("AUTOPILOT_TEST_ALLOWLIST") or LOCAL_CONFIG)
    if not p.exists():
        raise AllowlistMissing(
            f"找不到真实设备测试白名单：{p}\n"
            "真实设备测试需要先建这个文件（格式见 tests/live_guard.py 顶部说明）。\n"
            "它在 .gitignore 里，不会进公开仓库。"
        )
    data = json.loads(p.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise AllowlistMissing(f"{p} 格式不对，应该是一个 JSON 对象。")
    for key in ("writable", "readonly", "forbidden"):
        data.setdefault(key, {})
    # ⚠️ `test_room` 是**必填**的，不给默认值。
    #
    # 早期版本默认成「测试房间」—— 那是我自己家的房间名，别的用户家里没有这个房间，
    # 默认值等于把「只能测测试房间」这条我家的规矩强加给别人。必须由用户自己声明
    # 他愿意让测试碰哪个房间。
    if not data.get("test_room"):
        raise AllowlistMissing(
            f"{p} 里缺少 `test_room`。请写明「允许真实设备测试的房间名」，"
            f'例如：{{"test_room": "你的房间名", "writable": {{...}}}}。'
            "不填就不会放行任何写操作（默认拒绝）。"
        )
    return data


def find_device(profile: dict[str, Any], did: str) -> dict[str, Any] | None:
    for d in profile.get("devices") or []:
        if str(d.get("did")) == str(did):
            return d
    return None


def require_test_room(
    did: str, profile: dict[str, Any], allow: dict[str, Any]
) -> dict[str, Any]:
    """断言这台设备在**用户声明的可测房间**里、且不在禁用清单里。

    任何一条不满足就抛 `UnsafeTestTarget` —— 让测试**红掉**，
    而不是打个 warning 继续跑。真实设备的测试里，warning 等于放行。
    """
    room_wanted = str(allow.get("test_room") or "").strip()
    if not room_wanted:
        raise UnsafeTestTarget(
            "白名单里没写 `test_room`（允许测试的房间名），拒绝执行。"
        )
    dev = find_device(profile, did)
    if not dev:
        raise UnsafeTestTarget(
            f"设备 {did} 不在家庭画像里，无法确认它属于哪个房间。"
            "拿不到房间就当作不安全，请先扫描设备或换一台。"
        )
    room = dev.get("room_name")
    if room != room_wanted:
        raise UnsafeTestTarget(
            f"「{dev.get('name')}」属于「{room or '未分配'}」，不是「{room_wanted}」。"
            f"真实设备测试只允许在你指定的「{room_wanted}」内进行。"
        )
    forbidden = allow.get("forbidden") or {}
    if str(did) in forbidden:
        raise UnsafeTestTarget(
            f"「{dev.get('name')}」虽然在「{room_wanted}」，但禁止用于测试：{forbidden[str(did)]}"
        )
    return dev


def require_writable(
    did: str, profile: dict[str, Any], allow: dict[str, Any]
) -> dict[str, Any]:
    """在 `require_test_room` 之上再要求「在可写白名单里」。写操作用这个。"""
    dev = require_test_room(did, profile, allow)
    if str(did) not in (allow.get("writable") or {}):
        raise UnsafeTestTarget(
            f"「{dev.get('name')}」不在可写白名单里。"
            "如果确实需要写它，请先加进 TESTING-RULES.local.json 的 writable 并想清恢复方案。"
        )
    return dev


def require_readonly(
    did: str, profile: dict[str, Any], allow: dict[str, Any]
) -> dict[str, Any]:
    """只读测试用：确认在可测房间，且属于「只上报状态」的那批。"""
    dev = require_test_room(did, profile, allow)
    if str(did) not in (allow.get("readonly") or {}):
        raise UnsafeTestTarget(
            f"「{dev.get('name')}」不是只读设备。只读测试请用温湿度计/人在传感器/无线开关这类。"
        )
    return dev


def marked_name(label: str) -> str:
    """测试创建的自动化名字必须含 TEST 标记，方便事后批量找残留。

    注意函数名不能以 `test_` 开头 —— pytest 会把它当成测试用例去收集，
    然后抱怨「fixture 'label' not found」。（这个坑踩过一次。）
    """
    label = str(label or "").strip() or "未命名"
    if TEST_NAME_MARK not in label:
        return f"{TEST_NAME_MARK} {label}"
    return label


def find_leftovers(automations: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """从自动化列表里挑出名字含 TEST 的 —— 回收检查用。

    单独抽成函数是因为「回收」这一步最容易被跳过：
    测试跑绿了人就想收工，残留就这么留下了。有了它就能写进 teardown 断言。
    """
    out = []
    for a in automations or []:
        name = str(a.get("name") or "")
        if TEST_NAME_MARK in name:
            out.append(a)
    return out
