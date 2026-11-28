"""中枢网关管理器：通用自动发现、连接保活、备份与读回复核写闭环。"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import time
from typing import Any

from .central_link import CentralLink, LinkError
from . import config, store, xiaomi_cloud

log = logging.getLogger("autopilot.gateway")


def _sha(obj: Any) -> str:
    raw = json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:16]


class GatewayManager:
    def __init__(self) -> None:
        self._link: CentralLink | None = None
        self._lock = asyncio.Lock()
        self._state = "disconnected"
        self._detail = "尚未连接中枢网关"
        self._hub_did = ""
        self._host = ""
        self._port = 80

    def status(self) -> dict[str, Any]:
        is_conn = self._state == "connected" and self._link is not None and self._link.connected
        state = "connected" if is_conn else ("disconnected" if self._state == "connected" else self._state)
        return {
            "state": state,
            "connected": is_conn,
            "detail": self._detail,
            "hub_did": self._hub_did,
            "host": self._host,
            "port": self._port,
        }

    async def connect(self, *, hub_did: str = "", host: str = "", port: int = 80, passcode: str = "") -> dict[str, Any]:
        async with self._lock:
            cfg = config.load()
            gw_cfg = cfg.get("gateway") or {}
            hub_did = str(hub_did or gw_cfg.get("hub_did") or "").strip()
            host = str(host or gw_cfg.get("host") or "").strip()
            port = int(port or gw_cfg.get("port") or 80)

            if not host and hub_did and xiaomi_cloud.logged_in():
                for h in xiaomi_cloud.find_hubs():
                    if str(h.get("did")) == hub_did:
                        host = str(h.get("localip") or "").strip()
                        break

            if not host:
                raise LinkError("缺少中枢网关局域网 IP（host）")
            if not passcode:
                if not hub_did:
                    raise LinkError("自动获取登录码需要指定中枢网关 hub_did")
                passcode = xiaomi_cloud.fetch_passcode(hub_did)

            await self.disconnect_locked()
            self._state = "connecting"
            self._detail = f"正在握手 {host}:{port}"
            link: CentralLink | None = None
            last_exc: Exception | None = None
            for attempt in range(3):
                cand = CentralLink(host=host, port=port)

                def _on_disc(_reason: str = "", _cand: CentralLink = cand) -> None:
                    if self._link is _cand:
                        self._state = "disconnected"
                        self._detail = f"中枢连接已断开：{_reason}" if _reason else "中枢连接已断开"

                cand.on_disconnect = _on_disc
                try:
                    await cand.connect(passcode)
                    link = cand
                    break
                except ValueError as exc:
                    await cand.close()
                    last_exc = exc
                    # 网关偶发返回短 1 字节的 round one 包（329 != 330），自动重试即可恢复
                    if "round one" in str(exc) or "长度" in str(exc):
                        log.warning("Gateway handshake short packet (attempt %d/3), retrying: %s", attempt + 1, exc)
                        continue
                    self._state = "error"
                    self._detail = str(exc)
                    raise
                except Exception as exc:
                    await cand.close()
                    self._state = "error"
                    self._detail = str(exc)
                    raise
            if link is None:
                self._state = "error"
                self._detail = str(last_exc or "中枢握手失败")
                raise last_exc or LinkError("中枢握手失败")

            self._link = link
            self._hub_did = hub_did
            self._host = host
            self._port = port
            self._state = "connected"
            self._detail = f"已连接中枢网关 {host}:{port}"
            config.save({"gateway": {"hub_did": hub_did, "host": host, "port": port}})
            return self.status()

    async def disconnect_locked(self) -> None:
        if self._link is not None:
            try:
                await self._link.close()
            except Exception:
                pass
            self._link = None
        self._state = "disconnected"
        self._detail = "已断开"

    async def disconnect(self) -> None:
        async with self._lock:
            await self.disconnect_locked()

    async def call(self, method: str, params: Any = None, timeout: float = 10.0) -> Any:
        if self._link is None or not self._link.connected:
            raise LinkError("中枢网关未连接")
        return await self._link.call(method, params or {}, timeout=timeout)

    # ------------------------------------------------------------ 读接口
    async def get_devices(self) -> dict[str, dict[str, Any]]:
        res = await self.call("getDevList", {})
        return (res or {}).get("devList") or {}

    async def get_graph_list(self) -> list[dict[str, Any]]:
        res = await self.call("getGraphList", {})
        if isinstance(res, list):
            return res
        return (res or {}).get("list") or (res or {}).get("graphs") or []

    async def get_graph(self, gid: str) -> dict[str, Any]:
        return await self.call("getGraph", {"id": str(gid)})

    async def get_logs(self, pages: int = 1) -> list[str]:
        """抓取网关运行日志。

        实测（真机网关）：
          * 参数是 {"num": <页码>}，不是 offset/count。传 offset/count 直接
            `{"code":-32602,"message":"Invalid num"}` —— 旧实现在这里静默失败，
            整个 L1/L2 进化引擎因此从未真正读到日志。
          * 返回是**一个巨大的字符串**（单页约 1.7MB / 2.5 万行），按 "\\n" 切行，
            不是 {"logs": [...]} 也不是 list。
          * num=0 是最新一页，越大越旧。一页体量很大，默认只抓 1 页。
        行格式：`level|ts_ms|l|gid|src|dst|value`，其中 src/dst 形如 `<节点id>.<端口名>`。
        """
        rows: list[str] = []
        for page in range(max(1, pages)):
            try:
                res = await self.call("getLog", {"num": page}, timeout=25.0)
            except Exception as exc:
                log.warning("getLog num=%d failed: %s", page, exc)
                break
            if isinstance(res, str):
                chunk = res
            elif isinstance(res, dict):
                chunk = res.get("data") or res.get("logs") or ""
                if not isinstance(chunk, str):
                    # 极端情况：网关换成结构化返回，兜一层
                    items = res.get("logs") or res.get("list") or []
                    rows.extend(str(x) for x in items)
                    continue
            else:
                chunk = str(res or "")
            if not chunk:
                break
            rows.extend(line for line in chunk.split("\n") if line.strip())
        return rows

    @staticmethod
    def _normalize_scopes(raw: Any) -> list[str]:
        if isinstance(raw, list):
            return [str(x) for x in raw if x]
        if isinstance(raw, dict):
            arr = raw.get("scopes") or raw.get("list") or raw.get("scopeList") or []
            return [str(x) for x in arr if x]
        return ["global"]

    async def get_vars(self) -> list[dict[str, Any]]:
        scopes_raw = await self.call("getVarScopeList", {})
        scopes = self._normalize_scopes(scopes_raw)
        out: list[dict[str, Any]] = []
        for sc in scopes:
            try:
                lst = await self.call("getVarList", {"scope": sc})
            except Exception as exc:
                log.warning("Read vars for scope %s failed: %s", sc, exc)
                continue
            if not isinstance(lst, dict):
                continue
            for vid, meta in lst.items():
                meta = meta or {}
                vname = str((meta.get("userData") or {}).get("name") or "")
                out.append({
                    "key": f"{sc}::{vid}",
                    "scope": str(sc),
                    "id": str(vid),
                    "name": vname or str(vid),
                    "type": str(meta.get("type") or ""),
                    "value": meta.get("value"),
                    "is_global": str(sc) == "global",
                })
        out.sort(key=lambda x: (not x["is_global"], x["scope"], x["name"]))
        return out

    # ------------------------------------------------------------ 写接口（带备份与复核）
    async def create_graph(
        self,
        name: str,
        nodes: list[dict[str, Any]],
        *,
        enable: bool = False,
        managed_id: str = "",
        reason: str = "create",
    ) -> dict[str, Any]:
        gid = str(int(time.time() * 1000))
        cfg = {
            "id": gid,
            "enable": bool(enable),
            "uiType": "test",
            "userData": {"name": name},
        }
        body = {"id": gid, "nodes": nodes, "cfg": cfg}
        await self.call("setGraph", body, timeout=20.0)
        # 读回复核
        live = await self.get_graph(gid)
        ok = len(live.get("nodes") or []) == len(nodes)
        store.create_backup("gateway_graph", gid, {"id": gid, "nodes": nodes, "cfg": cfg}, managed_id=managed_id, reason=reason)
        store.add_audit_log("system", "gateway_create_graph", "gateway_graph", gid, {"name": name, "ok": ok})
        return {"gid": gid, "ok": ok, "node_count": len(nodes)}

    def _check_managed_graph(self, gid: str, name: str = "", *, allow_unmanaged: bool = False) -> None:
        if allow_unmanaged:
            return
        if store.find_managed_by_gid(str(gid)) is not None:
            return
        prefix = str(config.load().get("managed_prefix") or "[AP]")
        if prefix and name.startswith(prefix):
            return
        raise LinkError(f"安全护栏拦截：中枢自动化 {gid}（{name or '未命名'}）不是本项目托管规则")

    async def update_graph(
        self,
        gid: str,
        name: str,
        nodes: list[dict[str, Any]],
        *,
        enable: bool = True,
        managed_id: str = "",
        reason: str = "update",
        allow_unmanaged: bool = False,
    ) -> dict[str, Any]:
        old_graph = await self.get_graph(gid)
        old_cfg = next((x for x in await self.get_graph_list() if str(x.get("id")) == str(gid)), None)
        old_name = str(((old_cfg or {}).get("userData") or {}).get("name") or name)
        self._check_managed_graph(gid, old_name, allow_unmanaged=allow_unmanaged)
        backup_id = store.create_backup(
            "gateway_graph",
            gid,
            {"id": gid, "nodes": old_graph.get("nodes") or [], "cfg": old_cfg or {"id": gid, "enable": bool(enable), "uiType": "test", "userData": {"name": name}}},
            managed_id=managed_id,
            reason=reason,
        )
        cfg = dict(old_cfg or {"id": gid, "uiType": "test"})
        cfg["id"] = str(gid)
        cfg["enable"] = bool(enable)
        cfg["userData"] = {**(cfg.get("userData") or {}), "name": name}
        body = {"id": str(gid), "nodes": nodes, "cfg": cfg}
        await self.call("setGraph", body, timeout=20.0)
        live = await self.get_graph(gid)
        ok = _sha(live.get("nodes") or []) == _sha(nodes)
        store.add_audit_log("system", "gateway_update_graph", "gateway_graph", str(gid), {"name": name, "ok": ok, "backup_id": backup_id})
        return {"gid": str(gid), "ok": ok, "backup_id": backup_id}

    async def set_graph_enabled(self, gid: str, enable: bool, *, managed_id: str = "", allow_unmanaged: bool = False) -> dict[str, Any]:
        graphs = await self.get_graph_list()
        cfg = next((x for x in graphs if str(x.get("id")) == str(gid)), None)
        if not cfg:
            raise LinkError(f"中枢网关找不到自动化 {gid}")
        old_name = str((cfg.get("userData") or {}).get("name") or "")
        self._check_managed_graph(gid, old_name, allow_unmanaged=allow_unmanaged)
        store.create_backup("gateway_cfg", gid, cfg, managed_id=managed_id, reason="before_toggle")
        new_cfg = dict(cfg)
        new_cfg["enable"] = bool(enable)
        await self.call("changeGraphConfig", new_cfg, timeout=15.0)
        return {"gid": str(gid), "enable": bool(enable)}

    async def delete_graph(self, gid: str, *, managed_id: str = "", allow_unmanaged: bool = False) -> dict[str, Any]:
        old_graph = await self.get_graph(gid)
        old_cfg = next((x for x in await self.get_graph_list() if str(x.get("id")) == str(gid)), None)
        old_name = str(((old_cfg or {}).get("userData") or {}).get("name") or "")
        self._check_managed_graph(gid, old_name, allow_unmanaged=allow_unmanaged)
        backup_id = store.create_backup(
            "gateway_graph",
            gid,
            {"id": gid, "nodes": old_graph.get("nodes") or [], "cfg": old_cfg or {}},
            managed_id=managed_id,
            reason="before_delete",
        )
        await self.call("deleteGraph", {"id": str(gid)}, timeout=15.0)
        store.add_audit_log("system", "gateway_delete_graph", "gateway_graph", str(gid), {"backup_id": backup_id})
        return {"gid": str(gid), "deleted": True, "backup_id": backup_id}


_MANAGER = GatewayManager()


def manager() -> GatewayManager:
    return _MANAGER
