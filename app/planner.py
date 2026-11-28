"""AI 意图规划、双边原子部署与安全回滚引擎。"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Any

from . import ai as ai_mod, bridge as bridge_mod, compiler, config, device_facts, home_profile as hp_mod, store, validator, xiaomi_cloud
from .blueprint import SPEC_SCHEMA_DOC, AutomationSpec
from .gateway import manager as gw_manager

log = logging.getLogger("autopilot.planner")

_SYSTEM_PROMPT = """你是 MiHome AutoPilot 的智能家居自动化架构师。
请根据用户的自然语言需求与家庭真实设备画像，直接输出一个**通用可组合规则 JSON**（支持任意数量的传感器触发、任意数量条件、任意数量执行动作，绝不限制设备个数）。

规则结构（AutomationSpec）：
{spec_schema}

输出格式必须是一个纯 JSON 对象，且仅限以下两种之一：
1) 当需求存在设备歧义（例如同一房间有多个传感器或灯具，不知道用户指哪些）或缺少关键意图时：
{{
  "status": "clarify",
  "question": "简明扼要的问题",
  "options": ["选项A", "选项B"]
}}

2) 当信息足够时：
{{
  "status": "ready",
  "spec": {{
    "name": "简短中文名称",
    "home_id": "家庭ID",
    "preferred_placement": "auto",
    "reason": "一句话说明规划与变量决策理由",
    "trigger_logic": "any",
    "triggers": [
      {{"kind": "device_prop", "did": "...", "siid": 2, "piid": 1, "operator": "=", "value": true, "last_sec": 0}}
    ],
    "condition_logic": "all",
    "conditions": [],
    "actions": [
      {{"kind": "device_prop", "did": "...", "siid": 2, "piid": 1, "value": true, "delay_sec": 0}}
    ]
  }}
}}

关键约束：
- 只能使用下方家庭画像中真实存在的 `did`，绝不允许编造 `did`。
- 房间有多个传感器需要交叉验证（如防误关）时，请全部放入 `triggers` 并设 `trigger_logic="all"`；有多个灯具需要同时控制时，请全部放入 `actions`。
- `last_sec` 与 `delay_sec` 单位均为**秒**。
- 当下方提供了「中枢全局变量」且需求确实涉及全局模式/跨规则共享状态时，请自主决定是否加入 `conditions` (`kind="var"`) 或 `actions` (`kind="var_set"`)，并在 `reason` 中说明理由。
"""


def load_mandatory_rules() -> str:
    p = config.knowledge_dir() / "core" / "09-ai-mandatory-rules.md"
    if not p.exists():
        return ""
    return p.read_text(encoding="utf-8")


def _build_messages(
    user_text: str,
    profile: dict[str, Any],
    extra_feedback: str = "",
    *,
    preferred_placement: str = "auto",
    use_variables: bool = True,
    gateway_vars: list[dict[str, Any]] | None = None,
) -> list[dict[str, str]]:
    sys_msg = _SYSTEM_PROMPT.replace("{spec_schema}", json.dumps(SPEC_SCHEMA_DOC, ensure_ascii=False, indent=2))
    mandatory = load_mandatory_rules()
    if mandatory:
        sys_msg += f"\n\n## AI 必学通用规范（强制遵守）\n{mandatory}"
    rules = store.list_learned_rules(only_enabled=True)
    rules_txt = "\n".join(f"- [{r['scope_type']}] {r['title']}: {r['content']}" for r in rules[:20]) or "无"
    facts = [f for f in store.list_device_facts() if f.get("needs_retry_verify")]
    facts_txt = "\n".join(f"- {f['name']}({f['did']}): 超时 {f['timeout_count']} 次" for f in facts[:10]) or "无"

    vars_txt = "未启用或暂无"
    if use_variables and gateway_vars:
        gvars = [v for v in gateway_vars if v.get("is_global")][:25]
        if gvars:
            vars_txt = "\n".join(f"- id={v['id']} | 名称={v['name']} | 类型={v['type']} | 当前值={v['value']}" for v in gvars)

    placement_hint = f"用户指定执行落点：{preferred_placement}（请保留在 blueprint.preferred_placement 中）" if preferred_placement != "auto" else "执行落点：由你根据设备侧智能决策（auto）"

    # 型号级实情：让 AI 一开始就知道「这台设备的属性是 1078 不是 1」
    # 「那台空调不上报」。没有这段，AI 只能凭 spec 猜，猜错就白跑一轮。
    dev_notes = device_facts.glossary_for_ai(profile)
    pitfalls = device_facts.pitfalls_for_ai(limit=5)

    user_content = (
        f"{hp_mod.compact_prompt_context(profile)}\n\n"
        f"{dev_notes}\n\n"
        f"{pitfalls}\n\n"
        f"{placement_hint}\n\n"
        f"中枢全局变量（供自主决策是否复用）：\n{vars_txt}\n\n"
        f"已学习家庭规则：\n{rules_txt}\n\n"
        f"不稳定设备提醒：\n{facts_txt}\n\n"
        f"用户需求：{user_text}"
    )
    if extra_feedback:
        user_content += f"\n\n上一轮编译/校验报错，请修正参数后重新输出 JSON：\n{extra_feedback}"
    return [
        {"role": "system", "content": sys_msg},
        {"role": "user", "content": user_content},
    ]


async def plan_from_text(
    user_text: str,
    profile: dict[str, Any],
    *,
    ai_client: ai_mod.AIClient | None = None,
    preferred_placement: str = "auto",
    use_variables: bool = True,
    gateway_vars: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    client = ai_client or ai_mod.AIClient()
    feedback = ""
    for attempt in range(2):
        resp = await client.complete_json(
            _build_messages(
                user_text,
                profile,
                feedback,
                preferred_placement=preferred_placement,
                use_variables=use_variables,
                gateway_vars=gateway_vars,
            )
        )
        if resp.get("status") == "clarify":
            return {
                "status": "clarify",
                "question": str(resp.get("question") or "请确认以下细节："),
                "options": [str(x) for x in (resp.get("options") or [])][:4],
            }
        raw_spec = resp.get("spec") or resp.get("blueprint")
        if not isinstance(raw_spec, dict):
            feedback = "缺少 spec 对象"
            continue
        if not raw_spec.get("home_id"):
            raw_spec["home_id"] = str(profile.get("home_id") or "")
        if preferred_placement in ("gateway_only", "mihome_only", "dual_bridged"):
            raw_spec["preferred_placement"] = preferred_placement
        spec_obj = AutomationSpec.from_dict(raw_spec)
        try:
            plan = compiler.compile_spec(spec_obj, profile)
        except compiler.CompileError as exc:
            feedback = str(exc)
            if attempt == 1:
                return {"status": "error", "error": f"编译失败：{exc}"}
            continue
        val = validator.validate_plan(plan, profile)
        if val["ok"]:
            return {"status": "ready", "plan": plan, "validation": val}
        if plan.get("bridge_binding"):
            bridge_mod.release_bridge(plan["bridge_binding"]["id"])
        feedback = "；".join(val["errors"])
        if attempt == 1:
            return {"status": "error", "error": feedback, "validation": val, "plan": plan}
    return {"status": "error", "error": "未能生成有效自动化方案"}


def compile_and_validate(spec_dict: dict[str, Any], profile: dict[str, Any]) -> dict[str, Any]:
    """免 LLM 路径：直接将通用规则 IR 编译并校验。"""
    if not spec_dict.get("home_id"):
        spec_dict = {**spec_dict, "home_id": str(profile.get("home_id") or "")}
    spec_obj = AutomationSpec.from_dict(spec_dict)
    plan = compiler.compile_spec(spec_obj, profile)
    val = validator.validate_plan(plan, profile)
    return {"plan": plan, "validation": val}


async def deploy_plan(
    plan: dict[str, Any],
    profile: dict[str, Any],
    *,
    enable: bool = False,
) -> dict[str, Any]:
    """双边原子化部署：校验通过后写入中枢网关和/或米家云端；第二步失败时回滚第一步。"""
    val = validator.validate_plan(plan, profile)
    if not val["ok"]:
        raise ValueError("校验未通过，拒绝部署：" + "；".join(val["errors"]))

    mid = str(plan["managed_id"])
    home_id = str(plan.get("home_id") or profile.get("home_id") or "")
    gw_gid = ""
    mihome_sid = ""
    bridge_id = str((plan.get("bridge_binding") or {}).get("id") or "")

    gw = gw_manager()
    bridge_binding = plan.get("bridge_binding")
    if bridge_binding:
        store.save_bridge_allocation({**bridge_binding, "managed_id": mid})
    try:
        if plan.get("gateway_graph"):
            g = plan["gateway_graph"]
            res_gw = await gw.create_graph(
                g["name"],
                g["nodes"],
                enable=enable,
                managed_id=mid,
                reason="deploy_plan",
            )
            gw_gid = str(res_gw["gid"])

        if plan.get("mihome_scene"):
            sc = dict(plan["mihome_scene"])
            sc["enable"] = bool(enable)
            # xiaomi_cloud 是同步 httpx + 线程锁内 sleep，必须丢线程池跑。
            # 直接在事件循环里调会把整个服务（含网关保活心跳）冻结 25s 以上。
            res_mh = await asyncio.to_thread(xiaomi_cloud.scene_edit, home_id, sc, managed_id=mid)
            mihome_sid = str(res_mh["scene_id"])
    except Exception:
        # 原子性补偿：第二步失败时撤销第一步与桥接分配
        if gw_gid:
            try:
                await gw.delete_graph(gw_gid, managed_id=mid)
            except Exception as rb_exc:
                log.error("Rollback gateway graph %s failed: %s", gw_gid, rb_exc)
        if bridge_id:
            bridge_mod.release_bridge(bridge_id)
        raise

    item = {
        "id": mid,
        "name": plan["name"],
        "template": plan["template"],
        "placement": plan["placement"],
        "home_id": home_id,
        "gateway_gid": gw_gid,
        "mihome_scene_id": mihome_sid,
        "bridge_id": bridge_id,
        "enabled": enable,
        "blueprint": plan["blueprint"],
        "compiled": {
            "gateway_graph": plan.get("gateway_graph"),
            "mihome_scene": plan.get("mihome_scene"),
            "bridge_binding": plan.get("bridge_binding"),
        },
        "human_summary": plan.get("human_summary") or {},
        "status": "active",
    }
    store.save_managed_automation(item)
    store.upsert_verification(mid, status="watching", trigger_count=0, error_count=0, reopen_count=0, summary="已部署，等待首轮日志验效")
    return {"ok": True, "item": item, "validation": val}


async def toggle_managed(managed_id: str, enable: bool) -> dict[str, Any]:
    item = store.get_managed_automation(managed_id)
    if not item or item["status"] == "deleted":
        raise ValueError(f"找不到托管自动化 {managed_id}")
    # 双边启停要一起成功或一起失败：先做网关侧，云端失败就把网关侧退回原状态。
    # 早期没有补偿，云端一抛错就留下「网关已停用、云端还在跑」的分裂状态。
    did_gateway = False
    if item["gateway_gid"]:
        await gw_manager().set_graph_enabled(item["gateway_gid"], enable, managed_id=managed_id)
        did_gateway = True
    try:
        if item["mihome_scene_id"]:
            await asyncio.to_thread(
                xiaomi_cloud.scene_set_status, item["mihome_scene_id"], enable, managed_id=managed_id
            )
    except Exception as exc:
        if did_gateway:
            try:
                await gw_manager().set_graph_enabled(item["gateway_gid"], not enable, managed_id=managed_id)
            except Exception as rb_exc:  # noqa: BLE001
                log.error("云端启停失败后网关侧回退也失败（%s），当前双边状态不一致", rb_exc)
        raise ValueError(f"云端启停失败，已回退网关侧：{exc}") from exc
    store.update_managed_status(managed_id, enabled=enable)
    return {"ok": True, "id": managed_id, "enabled": enable}


async def delete_managed(managed_id: str) -> dict[str, Any]:
    item = store.get_managed_automation(managed_id)
    if not item:
        raise ValueError(f"找不到托管自动化 {managed_id}")
    if item["gateway_gid"]:
        await gw_manager().delete_graph(item["gateway_gid"], managed_id=managed_id)
    if item["mihome_scene_id"]:
        await asyncio.to_thread(xiaomi_cloud.scene_delete, item["mihome_scene_id"], managed_id=managed_id)
    if item["bridge_id"]:
        bridge_mod.release_bridge(item["bridge_id"])
    store.update_managed_status(managed_id, enabled=False, status="deleted")
    return {"ok": True, "id": managed_id, "deleted": True}


_ROLLBACK_REASONS = ("before_update", "before_proposal", "before_scene_edit")


async def rollback_managed(managed_id: str) -> dict[str, Any]:
    """一键回滚至最近一次改前备份（若仅创建无旧版本则执行安全撤回删除）。

    双边规则必须**两面一起回滚**。早期实现是「找到第一份匹配备份就 break」，
    结果一次 before_update 同时产生 gateway + mihome 两份备份时只还原了排在前面的
    网关侧，云端仍留在新版本 —— 双边规则永久分裂，而且用户看不出来。
    现在按 target_type 分组，各取最近一份分别还原；单面失败只记录该面失败，
    不阻断另一面（网关图被人手动删了，云端照样该回滚）。
    """
    item = store.get_managed_automation(managed_id)
    if not item:
        raise ValueError(f"找不到托管自动化 {managed_id}")

    bks = store.list_backups(limit=20, managed_id=managed_id)
    latest: dict[str, dict[str, Any]] = {}
    for bk in bks:
        if bk["reason"] not in _ROLLBACK_REASONS:
            continue
        tt = bk["target_type"]
        if tt in ("gateway_graph", "mihome_scene") and tt not in latest:
            latest[tt] = bk  # list_backups 按 id DESC，第一条即最近

    restored: list[str] = []
    failed: list[dict[str, str]] = []

    bk_gw = latest.get("gateway_graph")
    if bk_gw and item["gateway_gid"]:
        snap = bk_gw["snapshot"] or {}
        cfg_name = ((snap.get("cfg") or {}).get("userData") or {}).get("name") or item["name"]
        en = bool((snap.get("cfg") or {}).get("enable", True))
        try:
            await gw_manager().update_graph(
                item["gateway_gid"], cfg_name, snap.get("nodes") or [],
                enable=en, managed_id=managed_id, reason="rollback",
            )
            restored.append("gateway_graph")
        except Exception as exc:  # noqa: BLE001
            log.warning("回滚网关侧失败：%s", exc)
            failed.append({"target": "gateway_graph", "error": str(exc)})

    bk_mh = latest.get("mihome_scene")
    if bk_mh and item["mihome_scene_id"]:
        try:
            await asyncio.to_thread(
                xiaomi_cloud.scene_edit, item["home_id"], bk_mh["snapshot"] or {}, managed_id=managed_id
            )
            restored.append("mihome_scene")
        except Exception as exc:  # noqa: BLE001
            log.warning("回滚云端侧失败：%s", exc)
            failed.append({"target": "mihome_scene", "error": str(exc)})

    if not restored and not failed:
        # 新建后从未修改过：回滚等价于安全撤回
        await delete_managed(managed_id)
        return {"ok": True, "action": "reverted_creation", "id": managed_id}
    if failed and not restored:
        raise ValueError("回滚失败：" + "；".join(f"{f['target']} {f['error']}" for f in failed))
    out: dict[str, Any] = {"ok": True, "action": "restored_snapshot", "restored": restored, "id": managed_id}
    if failed:
        out["partial"] = True
        out["failed"] = failed
    return out
