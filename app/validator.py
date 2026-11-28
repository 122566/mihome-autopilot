"""强静态语义与 Spec 校验器：在预览与写入网关/云端前拦截拓扑、Spec、暗坑与安全错误。"""
from __future__ import annotations

import re
from typing import Any

from . import bridge as bridge_mod
from . import config, device_facts, spec, store

_TRIGGER_TYPES = {"onLoad", "alarmClock", "deviceInput", "timeRange", "varChange", "loop"}

# 网关 setGraph 的硬性格式要求（实测 -10002 逐字段试出来的）。
# 这几条不满足时网关会直接拒收整张图，属于「部署必失败」，必须在校验阶段拦下。
_MUST_HAVE_CFG = ("pos", "name", "version")

# 时长类节点：字段名写错网关不报错、但节点永远不生效（静默失效），最坑
_DURATION_FIELD = {
    "delay": "timeout",
    "statusLast": "timeout",
    "eventSequence": "timeout",
    "loop": "interval",
}


def _validate_node_shape(nid: str, n: dict[str, Any], errors: list[str]) -> None:
    ntype = str(n.get("type") or nid)

    cfg = n.get("cfg")
    if not isinstance(cfg, dict):
        errors.append(f"节点 {nid} 缺少 cfg（网关会报 Invalid cfg.version）")
    else:
        for k in _MUST_HAVE_CFG:
            if cfg.get(k) in (None, ""):
                errors.append(f"节点 {nid}({ntype}) 缺少 cfg.{k}（网关会报 Invalid cfg.version）")

    if not isinstance(n.get("inputs"), dict):
        errors.append(f"节点 {nid}({ntype}) 的 inputs 必须是字典，实际是 {type(n.get('inputs')).__name__}")

    outs = n.get("outputs")
    if not isinstance(outs, dict):
        errors.append(f"节点 {nid}({ntype}) 的 outputs 必须是字典，实际是 {type(outs).__name__}")
    elif "output" not in outs:
        # 设备类节点即使没有下游也必须显式给 "output": []
        errors.append(f"节点 {nid}({ntype}) 的 outputs 缺少「output」端口（网关会报 No output）")

    # dtype 只接受三个值（真机实测）。写 number/string 会被网关 -10002 拒收。
    props = n.get("props") or {}
    if "dtype" in props:
        dt = str(props.get("dtype"))
        if dt not in ("boolean", "int", "float"):
            errors.append(
                f"节点 {nid}({ntype}) 的 props.dtype={dt!r} 非法，"
                f"网关只认 boolean / int / float（写 number 或 string 会被 -10002 拒收）"
            )

    want = _DURATION_FIELD.get(ntype)
    if want:
        props = n.get("props") or {}
        if want not in props:
            errors.append(
                f"节点 {nid}({ntype}) 的时长必须写在 props.{want}，当前没有该字段（网关不报错但永不生效）"
            )
        else:
            try:
                if float(props[want]) <= 0:
                    errors.append(f"节点 {nid}({ntype}) 的 props.{want} 必须大于 0")
            except (TypeError, ValueError):
                errors.append(f"节点 {nid}({ntype}) 的 props.{want} 不是数字")


def _validate_gateway_graph(
    graph: dict[str, Any],
    dev_map: dict[str, dict[str, Any]],
    hub_dids: set[str],
    errors: list[str],
    warnings: list[str],
) -> None:
    nodes = graph.get("nodes") or []
    if not isinstance(nodes, list) or not nodes:
        errors.append("中枢自动化节点列表不能为空")
        return

    ids: set[str] = set()
    by_id: dict[str, dict[str, Any]] = {}
    for n in nodes:
        nid = str(n.get("id") or "")
        if not nid:
            errors.append("存在缺少 id 的节点")
            continue
        if nid in ids:
            errors.append(f"节点 id 重复：{nid}")
        ids.add(nid)
        by_id[nid] = n
        _validate_node_shape(nid, n, errors)

    if not any(str(n.get("type")) in _TRIGGER_TYPES for n in nodes):
        errors.append("自动化缺少触发源节点（deviceInput / alarmClock / onLoad / loop 等）")

    # 记录每个节点被连入的端口
    wired_in: dict[str, set[str]] = {nid: set() for nid in by_id}
    for n in nodes:
        outputs = n.get("outputs") or {}
        if not isinstance(outputs, dict):
            errors.append(f"节点 {n.get('id')} 的 outputs 必须是字典")
            continue
        for port, dsts in outputs.items():
            for dst in dsts or []:
                if "." not in str(dst):
                    errors.append(f"非法连线目标：{dst}（缺少端口）")
                    continue
                d_id, d_port = str(dst).rsplit(".", 1)
                if d_id not in by_id:
                    errors.append(f"悬空连线：目标节点 {d_id} 不存在")
                    continue
                wired_in[d_id].add(d_port)

    for n in nodes:
        nid = str(n.get("id") or "")
        ntype = str(n.get("type") or "")
        props = n.get("props") or {}
        cfg = n.get("cfg") or {}
        inputs = n.get("inputs") or []

        # 必选输入声明校验
        if ntype == "deviceOutput" and "trigger" not in inputs:
            errors.append(f"deviceOutput 节点 {nid} 缺少 inputs=['trigger'] 声明")
        if ntype == "deviceGet" and "input" not in inputs:
            errors.append(f"deviceGet 节点 {nid} 缺少 inputs=['input'] 声明")

        # 暗坑校验：statusLast 必须为毫秒
        if ntype == "statusLast":
            timeout = props.get("timeout")
            if timeout is None or float(timeout) < 1000:
                errors.append(f"statusLast 节点 {nid} timeout={timeout} 疑似使用秒而非毫秒（必须 >= 1000）")

        # 暗坑校验：loop 必须有 start 输入
        if ntype == "loop" and "start" not in wired_in.get(nid, set()):
            errors.append(f"loop 节点 {nid} 缺少 start 连线，将永远不会启动")

        # 中枢全局变量写入提醒（不阻塞，但提示影响面）
        if ntype in ("varSetNumber", "varSetString") and str(props.get("scope") or "") == "global":
            vid = str(props.get("id") or "")
            warnings.append(f"节点 {nid} 将写入中枢全局变量「{vid}」，可能影响其他引用该变量的自动化")

        # 设备与 Spec 校验
        if ntype in ("deviceInput", "deviceOutput", "deviceGet"):
            did = str(props.get("did") or "")
            if not did:
                errors.append(f"{ntype} 节点 {nid} 缺少 did")
                continue
            is_hub = did in hub_dids
            dev = dev_map.get(did)
            if not dev and not is_hub:
                errors.append(f"{ntype} 节点 {nid} 引用的设备 did={did} 不在当前家庭画像中")
                continue

            urn = str((cfg.get("urn") if isinstance(cfg, dict) else "") or (dev.get("urn") if dev else "") or "")
            siid = props.get("siid")
            piid = props.get("piid")
            eiid = props.get("eiid")
            aiid = props.get("aiid")

            # 网关虚拟事件总线 siid=4, aiid=1 / eiid=1 跳过外部 spec
            if is_hub and str(siid) == "4":
                continue

            if urn and siid is not None:
                if piid is not None:
                    ok, msg = spec.validate_property(urn, siid, piid, need_write=(ntype == "deviceOutput"))
                    if not ok:
                        errors.append(f"节点 {nid} Spec 校验失败：{msg}")
                    if ntype == "deviceGet" and spec.is_enum_property(urn, siid, piid):
                        errors.append(f"节点 {nid} 使用 deviceGet 读取枚举属性 {siid}.{piid}（实测会恒返回 0），请改用 deviceInput")
                if eiid is not None:
                    ok, msg = spec.validate_event(urn, siid, eiid)
                    if not ok:
                        errors.append(f"节点 {nid} 事件校验失败：{msg}")
                if aiid is not None:
                    ok, msg = spec.validate_action(urn, siid, aiid)
                    if not ok:
                        errors.append(f"节点 {nid} 动作校验失败：{msg}")

            # 离线提示（警告不阻塞）
            if dev and not dev.get("online"):
                warnings.append(f"设备「{dev.get('name', did)}」当前显示离线，自动化部署后可能暂不响应")


def _validate_mihome_scene(
    scene: dict[str, Any],
    prefix: str,
    errors: list[str],
    warnings: list[str],
) -> None:
    name = str(scene.get("name") or "")
    if prefix and not name.startswith(prefix):
        errors.append(f"米家场景「{name}」缺少托管前缀「{prefix}」，已拦截")
    if not scene.get("home_id"):
        errors.append("米家场景缺少 home_id")
    trigs = ((scene.get("scene_trigger") or {}).get("triggers")) or []
    acts = ((scene.get("scene_action") or {}).get("actions")) or []
    if not trigs:
        errors.append("米家场景缺少触发条件 triggers")
    if not acts:
        errors.append("米家场景缺少执行动作 actions")


def _rule_matches_scope(rule: dict[str, Any], plan: dict[str, Any], dev_map: dict[str, dict[str, Any]]) -> bool:
    st = str(rule.get("scope_type") or "global")
    sk = str(rule.get("scope_key") or "").strip()
    if st == "global" or not sk:
        return True
    bp = plan.get("blueprint") or {}
    if st == "room":
        if sk in str(plan.get("name") or ""):
            return True
        for item in (bp.get("triggers") or []) + (bp.get("conditions") or []) + (bp.get("actions") or []):
            d = dev_map.get(str(item.get("did") or ""))
            if d and d.get("room_name") == sk:
                return True
        return False
    if st in ("device", "model"):
        return sk in str(bp)
    return True


def _check_learned_guards(
    plan: dict[str, Any],
    rules: list[dict[str, Any]],
    dev_map: dict[str, dict[str, Any]],
    warnings: list[str],
    errors: list[str],
) -> None:
    bp = plan.get("blueprint") or {}
    for r in rules:
        if not r.get("enabled"):
            continue
        guard = r.get("guard") or {}
        if not guard or not _rule_matches_scope(r, plan, dev_map):
            continue
        min_no_person = guard.get("min_no_person_sec")
        if min_no_person is not None:
            for t in bp.get("triggers") or []:
                last_sec = t.get("last_sec")
                if last_sec is not None and int(last_sec) < int(min_no_person):
                    errors.append(
                        f"命中已学习规则「{r['title']}」：当前持续延时 {last_sec}s 低于保护下限 {min_no_person}s"
                    )
        forbid_did = str(guard.get("forbid_did") or "")
        if forbid_did and forbid_did in str(bp):
            warnings.append(f"注意已学习规则「{r['title']}」：{r['content']}")


def validate_plan(
    plan: dict[str, Any],
    home_profile: dict[str, Any],
    *,
    learned_rules: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    errors: list[str] = []
    warnings: list[str] = []
    cfg = config.load()
    prefix = str(cfg.get("managed_prefix") or "[AP]")

    dev_map = {str(d["did"]): d for d in (home_profile.get("devices") or [])}
    hub_dids = {str(h["did"]) for h in (home_profile.get("hubs") or [])}
    cfg_hub = str((cfg.get("gateway") or {}).get("hub_did") or "")
    if cfg_hub:
        hub_dids.add(cfg_hub)

    if plan.get("gateway_graph"):
        _validate_gateway_graph(plan["gateway_graph"], dev_map, hub_dids, errors, warnings)
    if plan.get("mihome_scene"):
        _validate_mihome_scene(plan["mihome_scene"], prefix, errors, warnings)
    if not plan.get("gateway_graph") and not plan.get("mihome_scene"):
        errors.append("编译结果既无中枢自动化也无米家场景")

    # 双边环路检测
    cycle_errs = bridge_mod.detect_bridge_cycles()
    errors.extend(cycle_errs)

    rules = learned_rules if learned_rules is not None else store.list_learned_rules(only_enabled=True)
    _check_learned_guards(plan, rules, dev_map, warnings, errors)

    # 设备实情检查：型号级的硬事实（不上报的设备、分钟档枚举、电池设备等）。
    # 这一层是「spec 校验查不到、但真机会踩」的部分，见 app/device_facts.py。
    try:
        fp = device_facts.check_plan(plan, home_profile)
        errors.extend(fp.get("errors") or [])
        warnings.extend(fp.get("warnings") or [])
    except Exception as exc:  # noqa: BLE001
        # 这层是增强，不能因为它崩了就把整个校验搞挂
        warnings.append(f"设备实情检查未能完成：{exc}")

    return {"ok": len(errors) == 0, "errors": errors, "warnings": warnings}
