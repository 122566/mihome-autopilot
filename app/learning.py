"""真正的「从用户行为学习」—— 只学**系统真能观测到、且确实反映偏好**的信号。

# 为什么之前那套是假的

原来的「三层自进化」里，L2 想靠网关日志检测「自动关灯后用户又手动开灯 = 误关」。
2026-11-28 用真机日志证实：**一页 27981 行日志全部带 gid** ——
每一行都是某条规则执行产生的，**用户手动在手机/开关上操作根本不会产生日志行**。
所以那个信号在网关日志里永远抓不到，指标恒为 0（或者误判成规则自己关了又开）。
结论：那套「学习」从未真正工作过，已停用。

# 那学什么才是真的？

系统手上真正可靠的、能反映「用户不满意」的信号只有这些：

| 信号 | 从哪来 | 说明 |
|---|---|---|
| **用户删掉了 AI 建的规则** | `backups` + `audit_logs` | 最强的负反馈：建了不想要 |
| **用户把 AI 建的规则停用了** | `audit_logs` 的 toggle | 弱一些：可能只是暂时不用 |
| **AI 建的规则部署失败** | `audit_logs` | 说明 AI 对这家设备的理解有偏差 |
| **用户反复建同类规则** | `managed_automations` | 可能是想覆盖多个房间/设备 |

# 学习产出什么

**不是**换成更聪明的模型，而是**改 AI 的提示词上下文**：
把「这家用户删过什么、为什么可能不想要」写进 system prompt，
让下次规划时就避开。这是真正能生效的闭环，而且可解释、可撤销。

产出的规则存进 `learned_rules`（表已有），字段 `source='auto_learn'`。
用户能在「健康检查 → 我家的规矩」里看到并删除。
"""
from __future__ import annotations

import logging
import re
import time
from typing import Any

from . import store

log = logging.getLogger("autopilot.learning")

# 从规则名里提取「意图关键词」——用来判断「用户是不想要这类」，而不是「不想要这一条」
_STOPWORDS = {
    "自动", "的", "了", "和", "与", "并", "就", "在", "时", "后",
    "开", "关", "灯", "开关",  # 这些太泛，单靠它们会误判
}
_NOISE = re.compile(r"[\[\]（）()\s,，、:：\-—_]+")


def _keywords(name: str) -> set[str]:
    """把规则名切成有辨识度的词组。中文没有空格，用 2-gram 近似。"""
    raw = _NOISE.sub(" ", str(name or ""))
    # 去掉托管前缀
    raw = raw.replace("[AP]", " ").replace("AP", " ")
    words: set[str] = set()
    for chunk in raw.split():
        chunk = chunk.strip()
        if len(chunk) < 2:
            continue
        if chunk in _STOPWORDS:
            continue
        # 整块保留
        words.add(chunk)
        # 2-gram（"书房无人关灯" -> 书房/房无/无人/人关/关灯）
        for i in range(len(chunk) - 1):
            g = chunk[i:i + 2]
            if g not in _STOPWORDS:
                words.add(g)
    return words


def scan_user_feedback(*, min_evidence: int = 1) -> dict[str, Any]:
    """扫描「用户对 AI 产出的反应」，提炼成规则。

    只看**我们自己托管（有台账记录）**的规则，不动用户手建的。
    """
    learned: list[dict[str, Any]] = []

    # ---- 信号 1：用户删掉的托管规则 ----
    #
    # ⚠️ 不能把所有 deleted 都当成「用户不满意」。踩过的坑：
    # 开发时建的测试场景（`[AP] TEST ...`）部署完要回收，删掉后这里就把
    # 「自动开设备 / 自动关设备」各记一次负反馈，于是系统「学会」两条规矩：
    #   「这家人删掉过『自动开设备』类规则」
    #   「这家人删掉过『自动关设备』类规则」
    # 之后每次 AI 规划都会看到这两句，开始反问「你确定希望它自动执行吗」——
    # 用户从来没表达过这个偏好，是我们自己造的。
    #
    # 而且这两条规则一旦写进去就赖着不走：底层记录被清理掉之后，
    # 规则还在（证据没了，结论还在），更没法自动纠正。
    #
    # 判据（任一条成立就不算用户反馈）：
    #   1. 名字带测试标记 —— 我们自己建的
    #   2. 从来没启用过 —— 用户没真正用过，谈不上「不喜欢」
    #      （和下面「停用」那条同一个道理：部署默认是停用状态）
    def _is_test_artifact(m: dict[str, Any]) -> bool:
        name = str(m.get("name") or "")
        # TEST/测试/验证 是我们自己测试时的命名习惯
        return any(mark in name for mark in ("TEST", "test", "测试", "验证"))

    # 「曾经启用过」是两条信号共用的口径：部署默认是停用状态，
    # 没启用过就谈不上「用户不喜欢」。
    _ever_enabled: set[str] = set()
    for lg in store.list_audit_logs(limit=5000, action="toggle_managed"):
        if (lg.get("detail") or {}).get("enable"):
            _ever_enabled.add(str(lg.get("target_id") or ""))

    deleted = [
        m for m in store.list_managed_automations(include_deleted=True)
        if m.get("status") == "deleted"
        and not _is_test_artifact(m)
        and str(m.get("id")) in _ever_enabled
    ]

    # ---- 信号 2：用户**主动停用**的托管规则 ----
    # ⚠️ 不能只看 `enabled == False`：聊天路径部署时默认就是停用状态
    # （「先停用，确认无误后再启用」），那是**我们自己的默认值**，不是用户不满。
    # 早期实现把它当成负反馈，于是规则刚建好、后台清理任务一跑，
    # 系统立刻「学会」一条「这家人停用过 XX 类规则」并注入每次 AI 提示词 —— 凭空捏造的规矩。
    # 正确口径：必须**曾经启用过**，之后才被关掉。
    disabled = [
        m for m in store.list_managed_automations()
        if not m.get("enabled") and m.get("status") == "active"
        and str(m.get("id")) in _ever_enabled
        and not _is_test_artifact(m)   # 测试产物不是用户偏好
    ]

    # ---- 信号 3：部署失败过的（audit_logs） ----


    # 按关键词聚类：如果「关灯」类被删/停了 ≥N 次，就学一条「这家人不喜欢自动关灯」
    bucket: dict[str, dict[str, list[str]]] = {}
    for group, items in (("删除", deleted), ("停用", disabled)):
        for m in items:
            bp = m.get("blueprint") or {}
            # 判断这条规则是「关设备」还是「开设备」
            acts = bp.get("actions") or []
            turning_off = any(a.get("value") is False for a in acts)
            turning_on = any(a.get("value") is True for a in acts)
            intent = "自动关设备" if turning_off else ("自动开设备" if turning_on else "其他动作")
            # 从触发条件里取房间/设备特征
            trig_devs = [str(t.get("did") or "") for t in (bp.get("triggers") or []) if t.get("did")]
            key = intent
            b = bucket.setdefault(key, {"删除": [], "停用": [], "dids": []})
            b[group].append(m.get("name") or m.get("id") or "")
            b["dids"].extend(trig_devs)

    for intent, b in bucket.items():
        total = len(b["删除"]) + len(b["停用"])
        if total < min_evidence:
            continue
        names = (b["删除"] + b["停用"])[:3]
        detail = "、".join(f"「{n}」" for n in names)
        if b["删除"]:
            title = f"这家人删掉过「{intent}」类规则"
            content = (
                f"用户删除了 {len(b['删除'])} 条你建的「{intent}」规则（{detail}）。"
                f"说明这类自动化对这家不合适 —— 下次规划同类需求时，"
                f"先问清楚「你确定希望它自动执行吗」，或者建议改成只提醒不执行。"
            )
        else:
            title = f"这家人停用过「{intent}」类规则"
            content = (
                f"用户停用了 {len(b['停用'])} 条你建的「{intent}」规则（{detail}）。"
                f"可能只是暂时不用，但规划时值得多确认一次触发条件是否符合他们的实际作息。"
            )
        rid = _upsert_learned(title, content, kind="preference", intent=intent)
        if rid:
            learned.append({"id": rid, "title": title, "evidence": total})

    return {"learned": learned, "scanned_deleted": len(deleted), "scanned_disabled": len(disabled)}


def _upsert_learned(title: str, content: str, *, kind: str, intent: str) -> int | None:
    """同一条规则不重复写（按标题判重）。"""
    for r in store.list_learned_rules(only_enabled=False):
        if r.get("title") == title:
            return None
    rid = store.add_learned_rule(
        title, content,
        scope_type="global", scope_key="",
        rule_kind=kind,
        guard={"intent": intent},
        source="auto_learn",
    )
    log.info("学到一条新规则：%s", title)
    return rid


def learned_context_for_ai(limit: int = 10) -> str:
    """把学到的规则压成一段给 AI 看的文本（注入 system prompt）。"""
    rules = [r for r in store.list_learned_rules(only_enabled=True) if r.get("content")]
    if not rules:
        return ""
    lines = ["## 这家用户的习惯（从他们的实际操作里学到的，请遵守）"]
    for r in rules[:limit]:
        src = "（自动学到）" if r.get("source") == "auto_learn" else "（用户自己写的）"
        lines.append(f"- {r['title']}{src}：{r['content']}")
    return "\n".join(lines)
