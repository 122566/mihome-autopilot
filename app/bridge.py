"""双边同步桥梁管理器（中枢虚拟事件总线为主，米极桥/虚拟开关为可选增强）。"""
from __future__ import annotations

import re
import uuid
from typing import Any

from . import config, store


def _slugify(text: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9\u4e00-\u9fff]+", "_", str(text or "").strip()).strip("_")
    return (s[:24] or "bridge").lower()


def allocate_bridge(
    *,
    name: str,
    direction: str,
    home_profile: dict[str, Any],
    managed_id: str = "",
    persist: bool = True,
) -> dict[str, Any]:
    """为双边联动分配同步桥梁通道。

    direction:
      - 'c2g': 米家云端 -> 中枢网关
      - 'g2c': 中枢网关 -> 米家云端
    """
    if direction not in ("c2g", "g2c"):
        raise ValueError(f"非法桥接方向：{direction}")

    cfg = config.load()
    bridge_cfg = cfg.get("bridge") or {}
    prefer_virtual = bool(bridge_cfg.get("prefer_virtual_event", True))
    allow_switch = bool(bridge_cfg.get("allow_bridge_switch", True))

    existing = store.list_bridge_allocations()
    used_keys = {a["channel_key"] for a in existing}

    # 1) 若配置不优先虚拟事件，且家里存在米极桥/虚拟开关，尝试分配空闲通道
    bridge_switches = home_profile.get("bridge_switches") or []
    if not prefer_virtual and allow_switch and bridge_switches:
        for sw in bridge_switches:
            did = str(sw["did"])
            channels = (sw.get("spec_hints") or {}).get("channels") or [
                {"siid": 2, "piid": 1},
                {"siid": 3, "piid": 1},
                {"siid": 4, "piid": 1},
                {"siid": 12, "piid": 1},
            ]
            for ch in channels:
                ck = f"switch:{did}:{ch['siid']}:{ch['piid']}"
                if ck not in used_keys:
                    alloc = {
                        "id": f"br_{uuid.uuid4().hex[:10]}",
                        "kind": "bridge_switch",
                        "direction": direction,
                        "channel_key": ck,
                        "managed_id": managed_id,
                        "meta": {
                            "did": did,
                            "device_name": sw.get("name", did),
                            "siid": int(ch["siid"]),
                            "piid": int(ch["piid"]),
                            "value": True,
                        },
                    }
                    if persist:
                        store.save_bridge_allocation(alloc)
                    return alloc

    # 2) 默认通用方案：中枢网关虚拟事件总线（零额外硬件成本）
    hubs = home_profile.get("hubs") or []
    hub0 = hubs[0] if hubs else {}
    hub_did = str(hub0.get("did") or (cfg.get("gateway") or {}).get("hub_did") or "")
    if not hub_did:
        raise ValueError("双边同步需要中枢网关 DID，请先完成网关扫描或绑定中枢")
    hub_model = str(hub0.get("model") or "xiaomi.gateway.hub1")
    hub_name = str(hub0.get("name") or "Xiaomi 中枢网关")
    hub_urn = str(hub0.get("urn") or "urn:miot-spec-v2:device:gateway:0000A019:xiaomi-hub1:3")

    base_slug = _slugify(name)
    event_name = f"ap:{base_slug}:{direction}"
    idx = 2
    while f"vevent:{hub_did}:{event_name}" in used_keys:
        event_name = f"ap:{base_slug}_{idx}:{direction}"
        idx += 1

    alloc = {
        "id": f"br_{uuid.uuid4().hex[:10]}",
        "kind": "virtual_event",
        "direction": direction,
        "channel_key": f"vevent:{hub_did}:{event_name}",
        "managed_id": managed_id,
        "meta": {
            "hub_did": hub_did,
            "hub_model": hub_model,
            "hub_name": hub_name,
            "hub_urn": hub_urn,
            "siid": 4,
            "aiid": 1,
            "eiid": 1,
            "event_name": event_name,
        },
    }
    if persist:
        store.save_bridge_allocation(alloc)
    return alloc


def release_bridge(bridge_id: str) -> None:
    if bridge_id:
        store.delete_bridge_allocation(bridge_id)


def detect_bridge_cycles(allocations: list[dict[str, Any]] | None = None) -> list[str]:
    """检测桥接通道是否构成「事件回声」闭环。

    真实的回声死循环长这样（跨两条规则，旧实现完全检不出来）：
        规则 A（c2g）写事件 X  →  规则 B（g2c）监听事件 X
        规则 B（g2c）写事件 X  →  规则 A（c2g）监听事件 X
    旧实现只检查「同一条规则同时持有 c2g+g2c」，永远命不中跨规则场景。

    现在的判据：以 channel_key 为节点，c2g 分配=有规则往这条通道**写**，
    g2c 分配=有规则从这条通道**读**。同一通道同时被写和读，就是回声闭环。
    """
    rows = allocations if allocations is not None else store.list_bridge_allocations()
    errors: list[str] = []
    seen_channels: dict[str, int] = {}
    # 按「实际事件名」归并：不同规则用不同 channel_key 但指向同一个 event_name 时，
    # 网关侧就是同一个事件，仍会互相触发。
    by_event: dict[str, list[dict[str, Any]]] = {}

    for a in rows:
        ck = str(a.get("channel_key") or "")
        if not ck:
            continue
        seen_channels[ck] = seen_channels.get(ck, 0) + 1
        meta = a.get("meta") or {}
        ev = str(meta.get("event_name") or "")
        key = f"ev:{ev}" if (a.get("kind") == "virtual_event" and ev) else ck
        by_event.setdefault(key, []).append(a)

    for ck, n in seen_channels.items():
        if n > 1:
            errors.append(f"桥接通道冲突：{ck} 被重复分发了 {n} 次")

    for key, group in by_event.items():
        dirs = {str(a.get("direction") or "") for a in group}
        if "c2g" in dirs and "g2c" in dirs:
            rules = sorted({str(a.get("managed_id") or "") for a in group if a.get("managed_id")})
            who = f"（涉及规则 {', '.join(rules)}）" if rules else ""
            label = key[3:] if key.startswith("ev:") else key
            errors.append(
                f"桥接事件「{label}」同时被 c2g 与 g2c 使用{who}：一侧写事件、另一侧又听同一事件，"
                "会形成自我触发的回声死循环"
            )
    return errors
