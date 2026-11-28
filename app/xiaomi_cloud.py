"""小米米家云端客户端（扫码登录 + RC4-1024 签名 + 读写场景 + 安全护栏）。"""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import secrets
import struct
import threading
import time
from typing import Any
from urllib.parse import urlparse

import httpx

from . import config, store

log = logging.getLogger("autopilot.cloud")

UA = "Android-7.1.1-1.0.0-ONEPLUS A3010-136-APP/xiaomi.smarthome APPV/62830"
API_BASE = "https://api.io.mi.com"
ACCOUNT_BASE = "https://account.xiaomi.com"
SCENE_PATH = "/app/appgateway/miot/appsceneservice/AppSceneService"
MIOTSPEC_GET = "/app/miotspec/prop/get"
KV_KEY = "xiaomi_cloud"

_WRITE_LOCK = threading.Lock()
_LAST_WRITE_AT = 0.0


class CloudError(Exception):
    pass


class CloudGuardError(CloudError):
    """触发安全护栏（例如试图修改非本项目托管的米家既有场景）。"""


# ---------------------------------------------------------------- 域名校验
_DEFAULT_ALLOW = (".xiaomi.com", ".mi.com")


def validate_qr_url(url: str) -> str:
    p = urlparse(str(url or "").strip())
    host = (p.hostname or "").lower()
    if p.scheme != "https" or not host:
        raise CloudError(f"非法 URL：{url}")
    if not any(host == d.lstrip(".") or host.endswith(d) for d in _DEFAULT_ALLOW):
        raise CloudError(f"拒绝访问非小米域名：{host}")
    return str(url)


# ---------------------------------------------------------------- RC4-1024 + 签名
def _rc4_stream(key: bytes, data: bytes) -> bytes:
    s = list(range(256))
    j = 0
    klen = len(key)
    for i in range(256):
        j = (j + s[i] + key[i % klen]) & 0xFF
        s[i], s[j] = s[j], s[i]
    i = j = 0
    for _ in range(1024):
        i = (i + 1) & 0xFF
        j = (j + s[i]) & 0xFF
        s[i], s[j] = s[j], s[i]
    out = bytearray(len(data))
    for k, b in enumerate(data):
        i = (i + 1) & 0xFF
        j = (j + s[i]) & 0xFF
        s[i], s[j] = s[j], s[i]
        out[k] = b ^ s[(s[i] + s[j]) & 0xFF]
    return bytes(out)


def _encrypt(key_b64: str, text: str) -> str:
    return base64.b64encode(_rc4_stream(base64.b64decode(key_b64), text.encode("utf-8"))).decode()


def _decrypt(key_b64: str, b64_text: str) -> str:
    return _rc4_stream(base64.b64decode(key_b64), base64.b64decode(b64_text)).decode("utf-8", errors="replace")


def _gen_nonce() -> str:
    r = secrets.token_bytes(8)
    mins = int(time.time() // 60)
    buf = bytearray()
    while True:
        b = mins & 0x7F
        mins >>= 7
        if mins:
            buf.append(b | 0x80)
        else:
            buf.append(b)
            break
    return base64.b64encode(r + bytes(buf)).decode()


def _signed_nonce(ssecurity: str, nonce: str) -> str:
    m = hashlib.sha256()
    m.update(base64.b64decode(ssecurity))
    m.update(base64.b64decode(nonce))
    return base64.b64encode(m.digest()).decode()


def _enc_signature(path: str, method: str, signed_nonce: str, params: dict[str, str]) -> str:
    parts = [method.upper(), path.replace("/app/", "/")]
    parts.extend(f"{k}={v}" for k, v in params.items())
    parts.append(signed_nonce)
    return base64.b64encode(hashlib.sha1("&".join(parts).encode()).digest()).decode()


# ---------------------------------------------------------------- 凭证存储
def load_cred() -> dict[str, Any]:
    raw = store.kv_get(KV_KEY) or ""
    if not raw:
        return {}
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return {}


def save_cred(data: dict[str, Any]) -> None:
    store.kv_set(KV_KEY, json.dumps(data, ensure_ascii=False))


def clear_cred() -> None:
    store.kv_set(KV_KEY, "")


def logged_in() -> bool:
    c = load_cred()
    return bool(c.get("passToken") and c.get("userId"))


# ---------------------------------------------------------------- 扫码登录与续期
def qr_start() -> dict[str, Any]:
    try:
        r = httpx.get(
            f"{ACCOUNT_BASE}/longPolling/loginUrl",
            params={"_json": "true", "sid": "xiaomiio", "_locale": "zh_CN"},
            headers={"User-Agent": UA},
            timeout=20,
            follow_redirects=False,
        )
    except httpx.HTTPError as exc:
        raise CloudError(f"扫码入口请求失败：{exc}") from exc
    body = r.text.replace("&&&START&&&", "").strip()
    try:
        d = json.loads(body)
    except json.JSONDecodeError as exc:
        raise CloudError(f"扫码入口返回异常：{body[:200]}") from exc
    if d.get("code") != 0:
        raise CloudError(f"扫码入口失败：{d.get('description') or d}")
    return {"lp": d["lp"], "qr": d["qr"], "timeout": int(d.get("timeout") or 300)}


def qr_wait(lp: str, timeout: float = 300.0) -> dict[str, Any]:
    lp = validate_qr_url(lp)
    try:
        r = httpx.get(lp, headers={"User-Agent": UA}, timeout=timeout + 15, follow_redirects=False)
    except httpx.HTTPError as exc:
        raise CloudError(f"等待扫码超时或失败：{exc}") from exc
    body = r.text.replace("&&&START&&&", "").strip()
    try:
        d = json.loads(body)
    except json.JSONDecodeError as exc:
        raise CloudError(f"扫码回调异常：{body[:200]}") from exc
    if d.get("code") != 0:
        raise CloudError(f"扫码未完成：{d.get('description') or d}")
    cred: dict[str, Any] = {
        "userId": str(d.get("userId") or ""),
        "passToken": str(d.get("passToken") or ""),
        "ssecurity": str(d.get("ssecurity") or ""),
        "updatedAt": int(time.time()),
    }
    loc = str(d.get("location") or "")
    if loc:
        loc = validate_qr_url(loc)
        try:
            r2 = httpx.get(loc, headers={"User-Agent": UA}, timeout=20, follow_redirects=False)
        except httpx.HTTPError as exc:
            raise CloudError(f"换取 serviceToken 失败：{exc}") from exc
        st = r2.cookies.get("serviceToken") or ""
        if st:
            cred["serviceToken"] = st
    save_cred(cred)
    return {"userId": cred["userId"], "hasServiceToken": bool(cred.get("serviceToken"))}


def refresh() -> dict[str, Any]:
    cred = load_cred()
    if not cred.get("passToken") or not cred.get("userId"):
        raise CloudError("尚未登录米家账号，请先扫码登录")
    cookies = {"userId": str(cred["userId"]), "passToken": str(cred["passToken"])}
    try:
        r = httpx.get(
            f"{ACCOUNT_BASE}/pass/serviceLogin",
            params={"_json": "true", "sid": "xiaomiio"},
            cookies=cookies,
            headers={"User-Agent": UA},
            timeout=20,
            follow_redirects=False,
        )
    except httpx.HTTPError as exc:
        raise CloudError(f"刷新凭证请求失败：{exc}") from exc
    body = r.text.replace("&&&START&&&", "").strip()
    try:
        d = json.loads(body)
    except json.JSONDecodeError as exc:
        raise CloudError(f"刷新凭证失败：{body[:200]}") from exc
    if d.get("code") != 0 or not d.get("location") or not d.get("ssecurity"):
        raise CloudError("米家登录凭证已失效，请重新扫码登录")
    loc = validate_qr_url(str(d["location"]))
    try:
        r2 = httpx.get(loc, headers={"User-Agent": UA}, timeout=20, follow_redirects=False)
    except httpx.HTTPError as exc:
        raise CloudError(f"换取 serviceToken 失败：{exc}") from exc
    st = r2.cookies.get("serviceToken") or ""
    if not st:
        raise CloudError("未能换取 serviceToken，请重新扫码")
    cred["ssecurity"] = str(d["ssecurity"])
    cred["serviceToken"] = st
    cred["updatedAt"] = int(time.time())
    save_cred(cred)
    return {"userId": cred["userId"], "refreshed": True}


# ---------------------------------------------------------------- 底层加密请求
def _ensure_cred() -> dict[str, Any]:
    cred = load_cred()
    if not cred.get("passToken") or not cred.get("userId"):
        raise CloudError("尚未登录米家账号，请先扫码登录")
    if not cred.get("serviceToken") or not cred.get("ssecurity"):
        refresh()
        cred = load_cred()
    return cred


def _api(path: str, payload: dict[str, Any], cred: dict[str, Any] | None = None, *, retry_auth: bool = True) -> dict[str, Any]:
    cred = cred or _ensure_cred()
    nonce = _gen_nonce()
    sn = _signed_nonce(cred["ssecurity"], nonce)
    raw_params = {"data": json.dumps(payload, separators=(",", ":"), ensure_ascii=False)}
    raw_params["rc4_hash__"] = _enc_signature(path, "POST", sn, raw_params)
    enc_params = {k: _encrypt(sn, v) for k, v in raw_params.items()}
    enc_params["signature"] = _enc_signature(path, "POST", sn, enc_params)
    enc_params["_nonce"] = nonce
    enc_params["ssecurity"] = cred["ssecurity"]

    headers = {
        "User-Agent": UA,
        "x-xiaomi-protocal-flag-cli": "PROTOCAL-HTTP2",
        "MIOT-ENCRYPT-ALGORITHM": "ENCRYPT-RC4",
        "Content-Type": "application/x-www-form-urlencoded",
    }
    cookies = {
        "userId": str(cred["userId"]),
        "serviceToken": str(cred["serviceToken"]),
        "locale": "zh_CN",
        "timezone": "Asia/Shanghai",
    }
    try:
        r = httpx.post(f"{API_BASE}{path}", data=enc_params, headers=headers, cookies=cookies, timeout=25)
    except httpx.HTTPError as exc:
        raise CloudError(f"云端请求失败 {path}：{exc}") from exc

    if r.status_code == 401 and retry_auth:
        refresh()
        return _api(path, payload, load_cred(), retry_auth=False)

    plain = _decrypt(sn, r.text) if r.text and not r.text.strip().startswith("{") else r.text
    try:
        d = json.loads(plain)
    except json.JSONDecodeError as exc:
        raise CloudError(f"云端响应非 JSON（HTTP {r.status_code}）：{plain[:200]}") from exc
    if d.get("code") != 0:
        if d.get("code") in (4, -401) and retry_auth:
            refresh()
            return _api(path, payload, load_cred(), retry_auth=False)
        raise CloudError(f"云端返回错误 code={d.get('code')}: {d.get('message') or d}")
    return d


# ---------------------------------------------------------------- 读接口
def homes() -> list[dict[str, Any]]:
    d = _api(f"{SCENE_PATH}/GetAllHomeManualSceneList", {})
    out: list[dict[str, Any]] = []
    for h in d.get("result") or []:
        out.append({
            "id": str(h.get("home_id") or ""),
            "name": str(h.get("home_name") or ""),
            "manual_count": len(h.get("manual_scene_info_list") or h.get("scene_list") or []),
        })
    out.sort(key=lambda h: (h["manual_count"] > 0, "家" in h["name"], h["manual_count"]), reverse=True)
    return out


def device_list() -> list[dict[str, Any]]:
    d = _api("/app/home/device_list", {"getVirtualModel": False, "getHuamiDevices": 0})
    return ((d.get("result") or {}).get("list")) or []


def find_hubs() -> list[dict[str, Any]]:
    devs = device_list()
    hubs = [
        x for x in devs
        if "hub" in str(x.get("model", "")).lower() or "gateway" in str(x.get("model", "")).lower()
    ]
    # 真正的中枢网关（含 hub 或名称含中枢）优先排在多模网关之前
    hubs.sort(
        key=lambda x: (
            "hub" in str(x.get("model", "")).lower() or "中枢" in str(x.get("name", "")),
            bool(x.get("isOnline")),
        ),
        reverse=True,
    )
    return hubs


_PASSCODE_LOCK = threading.Lock()
_PASSCODE_AT = 0.0
_PASSCODE_MIN_INTERVAL = 60.0


# 上一次成功取到的码（给「用户连点」时复用，避免把码顶掉）
_LAST_PASSCODE: dict[str, Any] = {"did": "", "code": "", "at": 0.0}


def fetch_passcode(did: str, *, force: bool = False) -> str:
    """取中枢网关的 6 位动态登录码。

    ⚠️ 限流是必要的：这个码是**一次性**的，频繁获取会让先前那个立刻失效
    （表现为刚拿到码就连不上），而且每次都要打一次云端接口。

    但**自动重连必须能强制取新码** —— 断线后旧码必然已失效，
    如果还被限流挡住，就会出现「退避越来越长、但永远连不上」的死循环
    （实测踩过：重连 5 次全被自己的限流拒掉）。
    所以 force=True 时跳过限流窗口，但仍然记录时间、仍然互斥。
    """
    global _PASSCODE_AT
    if not did:
        raise CloudError("必须指定中枢网关 hub_did")
    with _PASSCODE_LOCK:
        now = time.monotonic()
        if not force and _PASSCODE_AT and now - _PASSCODE_AT < _PASSCODE_MIN_INTERVAL:
            # 限流窗口内：**直接复用一个刚取的码**，而不是报错。
            # 报错会变成「用户点了重新连接，被自己 58 秒前的一次请求挡住」——
            # 完全不该发生在用户主动操作上。只有频繁自动请求才需要退让。
            if _LAST_PASSCODE.get("did") == did and _LAST_PASSCODE.get("code"):
                log.info("复用 6 位登录码（%.0f 秒前取的）", now - _PASSCODE_AT)
                return str(_LAST_PASSCODE["code"])
            raise CloudError(
                f"登录码刚取过（{int(now - _PASSCODE_AT)} 秒前），请等 "
                f"{int(_PASSCODE_MIN_INTERVAL - (now - _PASSCODE_AT))} 秒后再试。"
                "频繁获取会让上一个码失效。"
            )
        _PASSCODE_AT = now
    d = _api(f"/app/home/rpc/{did}", {"method": "miIO.get_central_link_passcode", "params": {}})
    code = str(((d.get("result") or {}).get("passcode")) or "")
    if not (code.isdigit() and len(code) == 6):
        raise CloudError(f"未获取到 6 位中枢登录码：{str(d)[:160]}")
    with _PASSCODE_LOCK:
        _LAST_PASSCODE.update({"did": did, "code": code, "at": time.monotonic()})
    return code


def prop_get(did: str, items: list[dict[str, int]]) -> list[dict[str, Any]]:
    params = [{"did": str(did), "siid": int(it["siid"]), "piid": int(it["piid"])} for it in items]
    d = _api(MIOTSPEC_GET, {"params": params})
    return (d.get("result") or []) or []


# 米家场景的触发源类型（实测 GetSceneList 的 scene_trigger.triggers[].src）：
#   device -> 设备状态变化（真正的「自动化」）
#   timer  -> 定时
#   nfc    -> 碰碰贴（NFC 贴纸），在米家 App 的「碰碰贴」入口建，不在「自动化」里
#   user   -> 手动点击执行
# 界面上必须区分，否则用户会以为系统凭空多出来一堆自动化。
_SCENE_SRC_LABEL = {
    "device": "设备触发",
    "timer": "定时",
    "nfc": "碰碰贴",
    "user": "手动",
}


def scene_trigger_kinds(scene: dict[str, Any]) -> list[str]:
    """返回这条场景的触发源种类（已翻译成中文）。"""
    kinds: list[str] = []
    for t in ((scene.get("scene_trigger") or {}).get("triggers")) or []:
        if not isinstance(t, dict):
            continue
        src = str(t.get("src") or "").strip()
        label = _SCENE_SRC_LABEL.get(src, src or "未知")
        if label not in kinds:
            kinds.append(label)
    if not kinds:
        kinds.append("手动")
    return kinds


def scene_category(scene: dict[str, Any]) -> str:
    """把场景归类成「automation / nfc / manual / timer」。

    用于界面分组与筛选：碰碰贴和手动场景不该混进「自动化」列表里冒充自动化。
    """
    kinds = scene_trigger_kinds(scene)
    if "碰碰贴" in kinds:
        return "nfc"
    if all(k == "手动" for k in kinds):
        return "manual"
    if "设备触发" in kinds or "定时" in kinds:
        return "automation"
    return "manual"


def scene_list(home_id: str) -> list[dict[str, Any]]:
    """拉取家庭里的全部「场景」。

    ⚠️ 注意：这个接口返回的**不只是自动化**，还包含碰碰贴、手动场景、定时。
    调用方必须用 scene_category() 区分，否则会把 NFC 贴纸当成自动化展示给用户。
    """
    if not home_id:
        raise CloudError("查询米家场景必须提供 home_id")
    d = _api(f"{SCENE_PATH}/GetSceneList", {"home_id": str(home_id)})
    return ((d.get("result") or {}).get("scene_info_list")) or []


def scene_info(scene_id: str) -> dict[str, Any]:
    d = _api(f"{SCENE_PATH}/GetSceneInfo", {"scene_id": str(scene_id)})
    return d.get("result") or {}


# ---------------------------------------------------------------- 写接口与安全护栏
def _throttle_write() -> None:
    cfg = config.load()
    min_interval = float((cfg.get("cloud") or {}).get("write_min_interval_sec", 1.0))
    if min_interval <= 0:
        return
    with _WRITE_LOCK:
        global _LAST_WRITE_AT
        now = time.monotonic()
        wait = min_interval - (now - _LAST_WRITE_AT)
        if wait > 0:
            time.sleep(wait)
        _LAST_WRITE_AT = time.monotonic()


def _check_managed_scene(scene_id: str, existing: dict[str, Any], *, managed_prefix: str, allow_unmanaged: bool) -> None:
    if allow_unmanaged:
        return
    name = str(existing.get("name") or "")
    tracked = store.find_managed_by_scene_id(str(scene_id))
    if tracked is not None:
        return
    if managed_prefix and name.startswith(managed_prefix):
        return
    raise CloudGuardError(
        f"安全护栏拦截：米家场景「{name or scene_id}」不是本项目托管场景（前缀非 {managed_prefix}），"
        "禁止自动修改或删除用户原有自动化。"
    )


def scene_edit(
    home_id: str,
    scene_payload: dict[str, Any],
    *,
    managed_prefix: str | None = None,
    allow_unmanaged: bool | None = None,
    managed_id: str = "",
) -> dict[str, Any]:
    """创建或更新米家云端自动化场景（带托管前缀校验与改前备份）。"""
    cfg = config.load()
    prefix = managed_prefix if managed_prefix is not None else str(cfg.get("managed_prefix") or "[AP]")
    allow_unmanaged = bool((cfg.get("cloud") or {}).get("allow_unmanaged_write")) if allow_unmanaged is None else allow_unmanaged

    payload = dict(scene_payload)
    payload["home_id"] = str(home_id or payload.get("home_id") or "")
    if not payload["home_id"]:
        raise CloudError("scene_edit 缺少 home_id")

    name = str(payload.get("name") or "").strip()
    if not name:
        raise CloudError("scene_edit 缺少场景名称 name")
    if prefix and not name.startswith(prefix) and not allow_unmanaged:
        payload["name"] = f"{prefix} {name}"

    sid = str(payload.get("scene_id") or "").strip()
    if sid:
        old = scene_info(sid)
        _check_managed_scene(sid, old, managed_prefix=prefix, allow_unmanaged=allow_unmanaged)
        store.create_backup("mihome_scene", sid, old, managed_id=managed_id, reason="before_scene_edit")

    _throttle_write()
    res = _api(f"{SCENE_PATH}/Edit", payload)
    result = res.get("result") or {}
    new_sid = str(result.get("scene_id") or sid or "")
    store.add_audit_log("system", "mihome_scene_edit", "mihome_scene", new_sid, {"name": payload["name"]})
    return {"scene_id": new_sid, "name": payload["name"], "raw": result}


def scene_set_status(
    scene_id: str,
    enable: bool,
    *,
    managed_prefix: str | None = None,
    allow_unmanaged: bool | None = None,
    managed_id: str = "",
) -> dict[str, Any]:
    cfg = config.load()
    prefix = managed_prefix if managed_prefix is not None else str(cfg.get("managed_prefix") or "[AP]")
    allow_unmanaged = bool((cfg.get("cloud") or {}).get("allow_unmanaged_write")) if allow_unmanaged is None else allow_unmanaged

    old = scene_info(scene_id)
    _check_managed_scene(scene_id, old, managed_prefix=prefix, allow_unmanaged=allow_unmanaged)
    store.create_backup("mihome_scene", scene_id, old, managed_id=managed_id, reason="before_scene_toggle")

    _throttle_write()
    res = _api(f"{SCENE_PATH}/SetSceneStatus", {"scene_id": str(scene_id), "enable": bool(enable)})
    store.add_audit_log("system", "mihome_scene_toggle", "mihome_scene", str(scene_id), {"enable": bool(enable)})
    return {"scene_id": str(scene_id), "enable": bool(enable), "raw": res.get("result")}


def scene_delete(
    scene_id: str,
    *,
    managed_prefix: str | None = None,
    allow_unmanaged: bool | None = None,
    managed_id: str = "",
) -> dict[str, Any]:
    cfg = config.load()
    prefix = managed_prefix if managed_prefix is not None else str(cfg.get("managed_prefix") or "[AP]")
    allow_unmanaged = bool((cfg.get("cloud") or {}).get("allow_unmanaged_write")) if allow_unmanaged is None else allow_unmanaged

    old = scene_info(scene_id)
    _check_managed_scene(scene_id, old, managed_prefix=prefix, allow_unmanaged=allow_unmanaged)
    store.create_backup("mihome_scene", scene_id, old, managed_id=managed_id, reason="before_scene_delete")

    _throttle_write()
    res = _api(f"{SCENE_PATH}/Delete", {"scene_id": str(scene_id)})
    store.add_audit_log("system", "mihome_scene_delete", "mihome_scene", str(scene_id), {"name": old.get("name", "")})
    return {"scene_id": str(scene_id), "deleted": True, "raw": res.get("result")}


def scene_run(
    scene_id: str,
    *,
    managed_prefix: str | None = None,
    allow_unmanaged: bool | None = None,
) -> dict[str, Any]:
    cfg = config.load()
    prefix = managed_prefix if managed_prefix is not None else str(cfg.get("managed_prefix") or "[AP]")
    allow_unmanaged = bool((cfg.get("cloud") or {}).get("allow_unmanaged_write")) if allow_unmanaged is None else allow_unmanaged
    old = scene_info(scene_id)
    _check_managed_scene(scene_id, old, managed_prefix=prefix, allow_unmanaged=allow_unmanaged)
    _throttle_write()
    res = _api(f"{SCENE_PATH}/RunScene", {"scene_id": str(scene_id)})
    return {"scene_id": str(scene_id), "raw": res.get("result")}
