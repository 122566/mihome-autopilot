"""待确认动作的**真正执行层**。

为什么单开一个模块，而不是把逻辑留在 main.py 里：

这个项目有两条入口可以让 AI 发起写操作 —— 聊天页面的「待确认卡片」
（`POST /api/chat/pending/confirm`）和 MCP 的 `confirm_action` 工具。
如果两边各写一份执行体，迟早会分叉：一边记得记审计日志、另一边忘了；
一边部署完清了日志缓存、另一边没清，于是「刚建好的自动化查不到」。
所以执行体只此一份，谁确认都走这里。

安全语义保持不变：
* 只能执行 `chat_tools.issue_pending()` 登记过的动作（凭一次性 token 取回）；
* 部署默认 `enable=False` —— 先建后验，用户确认跑对了再启用。
"""
from __future__ import annotations

import logging
from typing import Any

from . import chat_tools, compiler, planner, store, xiaomi_cloud

log = logging.getLogger("autopilot.pending")


class PendingError(ValueError):
    """执行失败。消息是给用户/模型直接看的中文。"""


async def execute(
    action: dict[str, Any],
    *,
    enable: bool = False,
    actor: str = "chat",
) -> dict[str, Any]:
    """执行一个已经过 token 校验的待确认动作。

    Args:
        action: `chat_tools.take_pending()` 返回的那份服务端动作。
        enable: 仅对 `deploy_plan` 有意义 —— 建完是否立刻启用。
        actor: 记审计日志用的来源，`chat` 或 `mcp`。**必须如实传**，
            否则事后追查「这条自动化是谁建的」会指向错误的地方。
    """
    if not isinstance(action, dict):
        raise PendingError("缺少待确认动作")
    kind = str(action.get("kind") or "")

    if kind == "deploy_plan":
        plan = action.get("plan")
        if not isinstance(plan, dict):
            raise PendingError("方案数据不完整，请重新生成")
        profile = store.get_home_profile()
        if not profile:
            raise PendingError("缺少家庭画像，请先扫描全屋设备")
        try:
            res = await planner.deploy_plan(plan, profile, enable=bool(enable))
        except (ValueError, compiler.CompileError, xiaomi_cloud.CloudError) as exc:
            raise PendingError(str(exc)) from exc
        store.add_audit_log(
            actor,
            "deploy_plan",
            "managed",
            res.get("item", {}).get("id", ""),
            {"name": plan.get("name"), "enable": bool(enable)},
        )
        chat_tools.invalidate_log_cache()
        return {
            "ok": True,
            "result": res,
            "message": (
                "已按方案创建并启用"
                if enable
                else "已按方案创建（默认先停用，确认无误后再启用）"
            ),
        }

    if kind == "toggle":
        mid = str(action.get("managed_id") or "")
        if not mid:
            raise PendingError("缺少托管规则 id")
        try:
            res = await planner.toggle_managed(mid, bool(action.get("enable")))
        except (ValueError, xiaomi_cloud.CloudError) as exc:
            raise PendingError(str(exc)) from exc
        store.add_audit_log(
            actor,
            "toggle_managed",
            "managed",
            mid,
            {"reason": action.get("reason", ""), "enable": bool(action.get("enable"))},
        )
        chat_tools.invalidate_log_cache()
        return {
            "ok": True,
            "result": res,
            "message": "已" + ("启用" if action.get("enable") else "停用"),
        }

    raise PendingError(f"不认识的待确认动作：{kind}")
