"""MiHome AutoPilot FastAPI 主入口。"""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import Body, FastAPI, HTTPException
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from . import (
    __version__,
    ai as ai_mod,
    chat,
    chat_tools,
    compiler,
    config,
    evolution,
    home_profile as hp_mod,
    inspector,
    planner,
    store,
    xiaomi_cloud,
)
from .blueprint import SPEC_SCHEMA_DOC
from .gateway import manager as gw_manager

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s | %(message)s",
)
log = logging.getLogger("autopilot.main")

STATIC_DIR = Path(__file__).resolve().parent / "static"


async def _evolution_loop() -> None:
    while True:
        try:
            cfg = config.load()
            interval = max(60, int((cfg.get("evolution") or {}).get("scan_interval_sec", 300)))
            await asyncio.sleep(interval)
            gw = gw_manager()
            if not gw.status()["connected"]:
                continue
            profile = store.get_home_profile()
            if not profile:
                continue
            logs = await gw.get_logs(pages=4)
            evolution.analyze_device_facts(logs, profile)
            evolution.run_verifications(logs, profile)
        except asyncio.CancelledError:
            break
        except Exception as exc:
            log.warning("Evolution loop tick error: %s", exc)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    config.ensure_dirs()
    task = asyncio.create_task(_evolution_loop())
    try:
        yield
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
        await chat.shutdown()
        await gw_manager().disconnect()


app = FastAPI(title="MiHome AutoPilot", version=__version__, lifespan=lifespan)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/")
def index():
    return FileResponse(str(STATIC_DIR / "index.html"))


@app.get("/healthz")
@app.get("/api/healthz")
def healthz():
    return {"ok": True, "version": __version__, "gateway": gw_manager().status()["state"]}


# ---------------------------------------------------------------- 米家登录与网关连接
@app.get("/api/xiaomi/status")
def xiaomi_status():
    cred = xiaomi_cloud.load_cred()
    return {
        "logged_in": xiaomi_cloud.logged_in(),
        "user_id": cred.get("userId", ""),
        "gateway": gw_manager().status(),
    }


@app.post("/api/xiaomi/qr")
def xiaomi_qr():
    try:
        return xiaomi_cloud.qr_start()
    except xiaomi_cloud.CloudError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/xiaomi/qr/wait")
def xiaomi_qr_wait(payload: dict = Body(...)):
    lp = str(payload.get("lp") or "").strip()
    if not lp:
        raise HTTPException(400, "缺少 lp 参数")
    try:
        return xiaomi_cloud.qr_wait(lp, timeout=float(payload.get("timeout") or 120))
    except xiaomi_cloud.CloudError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/xiaomi/logout")
def xiaomi_logout():
    xiaomi_cloud.clear_cred()
    return {"ok": True}


@app.get("/api/xiaomi/homes")
def xiaomi_homes():
    try:
        return {"items": xiaomi_cloud.homes()}
    except xiaomi_cloud.CloudError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.get("/api/xiaomi/hubs")
def xiaomi_hubs():
    try:
        return {"items": xiaomi_cloud.find_hubs()}
    except xiaomi_cloud.CloudError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/gateway/connect")
async def gateway_connect(payload: dict = Body(default={})):
    try:
        res = await gw_manager().connect(
            hub_did=str(payload.get("hub_did") or ""),
            host=str(payload.get("host") or ""),
            port=int(payload.get("port") or 80),
            passcode=str(payload.get("passcode") or ""),
        )
        return res
    except Exception as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/gateway/disconnect")
async def gateway_disconnect():
    await gw_manager().disconnect()
    return gw_manager().status()


# ---------------------------------------------------------------- 家庭画像与校准
@app.post("/api/home/scan")
async def home_scan(payload: dict = Body(default={})):
    cfg = config.load()
    home_id = str(payload.get("home_id") or (cfg.get("gateway") or {}).get("home_id") or "")
    home_name = str(payload.get("home_name") or (cfg.get("gateway") or {}).get("home_name") or "我的家")

    gw_devs: dict[str, dict[str, Any]] = {}
    cloud_devs: list[dict[str, Any]] = []
    if gw_manager().status()["connected"]:
        gw_devs = await gw_manager().get_devices()
    if xiaomi_cloud.logged_in():
        try:
            # 云端读接口是同步 httpx，丢线程池，别卡住事件循环
            cloud_devs = await asyncio.to_thread(xiaomi_cloud.device_list)
            if not home_id:
                hs = await asyncio.to_thread(xiaomi_cloud.homes)
                if hs:
                    home_id = hs[0]["id"]
                    home_name = hs[0]["name"] or home_name
        except xiaomi_cloud.CloudError as exc:
            log.warning("Cloud device scan fallback: %s", exc)

    if not gw_devs and not cloud_devs and isinstance(payload.get("devices"), list):
        cloud_devs = payload["devices"]

    if not home_id:
        home_id = "default_home"
    config.save({"gateway": {"home_id": home_id, "home_name": home_name}})
    profile = hp_mod.build_home_profile(
        home_id=home_id,
        home_name=home_name,
        gateway_devices=gw_devs,
        cloud_devices=cloud_devs,
    )
    return profile


@app.get("/api/home/profile")
def home_profile_get(home_id: str = ""):
    profile = store.get_home_profile(home_id)
    if not profile:
        return {"scanned": False, "devices": [], "calibration_questions": []}
    return {"scanned": True, **profile}


@app.post("/api/home/calibrate")
def home_calibrate(payload: dict = Body(...)):
    did = str(payload.get("did") or "").strip()
    if not did:
        raise HTTPException(400, "缺少设备 did")
    cal = store.get_calibrations().get(did) or {}
    for k in ("switch_mode", "mount_scene", "role", "spec_hints"):
        if k in payload:
            cal[k] = payload[k]
    store.save_calibration(did, cal)

    profile = store.get_home_profile()
    if profile:
        gw_map = {d["did"]: d for d in profile.get("devices") or [] if d.get("in_gateway")}
        cloud_list = [d for d in profile.get("devices") or [] if d.get("in_cloud")]
        profile = hp_mod.build_home_profile(
            home_id=profile["home_id"],
            home_name=profile["home_name"],
            gateway_devices=gw_map,
            cloud_devices=cloud_list,
        )
    return {"ok": True, "did": did, "calibration": cal, "profile": profile}


# ---------------------------------------------------------------- 蓝图模板、AI 规划与双边部署
@app.get("/api/spec/schema")
@app.get("/api/templates")
def spec_schema():
    return {"schema": SPEC_SCHEMA_DOC}


@app.post("/api/plan/generate")
async def plan_generate(payload: dict = Body(...)):
    text = str(payload.get("prompt") or "").strip()
    if not text:
        raise HTTPException(400, "请输入你想要的自动化描述")
    profile = store.get_home_profile()
    if not profile:
        raise HTTPException(400, "请先完成家庭设备扫描")
    preferred_placement = str(payload.get("preferred_placement") or "auto").strip()
    use_variables = bool(payload.get("use_variables", True))
    gw_vars: list[dict[str, Any]] = []
    if use_variables and gw_manager().status()["connected"]:
        try:
            gw_vars = await gw_manager().get_vars()
        except Exception:
            gw_vars = []
    try:
        return await planner.plan_from_text(
            text,
            profile,
            preferred_placement=preferred_placement,
            use_variables=use_variables,
            gateway_vars=gw_vars,
        )
    except ai_mod.AIError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/plan/compile")
def plan_compile(payload: dict = Body(...)):
    profile = store.get_home_profile()
    if not profile:
        raise HTTPException(400, "请先完成家庭设备扫描")
    # 只把「用户输入问题」转 400；编程错误必须留成 500 进日志，
    # 否则 AttributeError / KeyError 会被伪装成用户填错，永远查不出来。
    try:
        return planner.compile_and_validate(payload, profile)
    except (compiler.CompileError, ValueError, KeyError) as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/plan/deploy")
async def plan_deploy(payload: dict = Body(...)):
    plan = payload.get("plan")
    if not isinstance(plan, dict):
        raise HTTPException(400, "缺少 plan 对象")
    profile = store.get_home_profile()
    if not profile:
        raise HTTPException(400, "缺少家庭画像")
    enable = bool(payload.get("enable", False))
    try:
        return await planner.deploy_plan(plan, profile, enable=enable)
    except (ValueError, compiler.CompileError, xiaomi_cloud.CloudError) as exc:
        raise HTTPException(400, str(exc)) from exc


# ---------------------------------------------------------------- 托管自动化管理
@app.get("/api/automations")
def automations_list():
    return {"items": store.list_managed_automations()}


@app.post("/api/automations/{managed_id}/toggle")
async def automations_toggle(managed_id: str, payload: dict = Body(...)):
    try:
        return await planner.toggle_managed(managed_id, bool(payload.get("enable", False)))
    except (ValueError, xiaomi_cloud.CloudError) as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/automations/{managed_id}/rollback")
async def automations_rollback(managed_id: str):
    try:
        return await planner.rollback_managed(managed_id)
    except (ValueError, xiaomi_cloud.CloudError) as exc:
        raise HTTPException(400, str(exc)) from exc


@app.delete("/api/automations/{managed_id}")
async def automations_delete(managed_id: str):
    try:
        return await planner.delete_managed(managed_id)
    except (ValueError, xiaomi_cloud.CloudError) as exc:
        raise HTTPException(400, str(exc)) from exc


# ---------------------------------------------------------------- 桥接与进化闭环
@app.get("/api/bridges")
def bridges_list():
    return {"items": store.list_bridge_allocations()}


@app.post("/api/evolution/scan")
async def evolution_scan(payload: dict = Body(default={})):
    profile = store.get_home_profile()
    if not profile:
        raise HTTPException(400, "缺少家庭画像")
    logs = payload.get("logs")
    if not isinstance(logs, list):
        if gw_manager().status()["connected"]:
            logs = await gw_manager().get_logs(pages=4)
        else:
            logs = []
    facts = evolution.analyze_device_facts([str(x) for x in logs], profile)
    ver = evolution.run_verifications([str(x) for x in logs], profile)
    return {"facts_updated": len(facts), **ver}


@app.get("/api/evolution/insights")
def evolution_insights():
    return {
        "device_facts": store.list_device_facts(),
        "verifications": store.list_verifications(),
        "proposals": store.list_proposals(),
        "rules": store.list_learned_rules(only_enabled=False),
    }


@app.post("/api/evolution/proposals/{proposal_id}/apply")
async def evolution_apply_proposal(proposal_id: int):
    profile = store.get_home_profile()
    if not profile:
        raise HTTPException(400, "缺少家庭画像")
    try:
        return await evolution.apply_proposal(proposal_id, profile)
    except Exception as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/evolution/proposals/{proposal_id}/dismiss")
def evolution_dismiss_proposal(proposal_id: int):
    store.set_proposal_status(proposal_id, "dismissed")
    return {"ok": True, "proposal_id": proposal_id}


@app.get("/api/evolution/rules")
def evolution_rules_list():
    return {"items": store.list_learned_rules(only_enabled=False)}


@app.post("/api/evolution/rules")
def evolution_rules_add(payload: dict = Body(...)):
    title = str(payload.get("title") or "").strip()
    content = str(payload.get("content") or "").strip()
    if not title or not content:
        raise HTTPException(400, "规则标题和内容不能为空")
    rid = store.add_learned_rule(
        title,
        content,
        scope_type=str(payload.get("scope_type") or "global"),
        scope_key=str(payload.get("scope_key") or ""),
        rule_kind=str(payload.get("rule_kind") or "preference"),
        guard=payload.get("guard") if isinstance(payload.get("guard"), dict) else {},
        source="user",
    )
    return {"ok": True, "id": rid}


@app.delete("/api/evolution/rules/{rule_id}")
def evolution_rules_del(rule_id: int):
    return {"ok": store.delete_learned_rule(rule_id)}


# ---------------------------------------------------------------- 设置与备份
@app.get("/api/config")
def config_get():
    return config.public_view()


@app.post("/api/config")
def config_save(payload: dict = Body(...)):
    saved = config.save(payload)
    return config.public_view(saved)


@app.post("/api/ai/models")
async def ai_models(payload: dict = Body(default={})):
    try:
        models = await ai_mod.AIClient(override=payload).list_models()
        return {"ok": True, "models": models}
    except ai_mod.AIError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/ai/test")
async def ai_test(payload: dict = Body(default={})):
    try:
        return await ai_mod.AIClient(override=payload).test_connection()
    except ai_mod.AIError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.get("/api/knowledge/mandatory")
def knowledge_mandatory():
    return {"content": planner.load_mandatory_rules()}


@app.get("/api/backups")
def backups_list(limit: int = 50):
    return {"items": store.list_backups(limit=limit)}


# ---------------------------------------------------------------- 全景自动化详情与中枢变量
@app.get("/api/variables")
async def variables_list(with_usage: bool = True):
    if not gw_manager().status()["connected"]:
        return {"connected": False, "items": []}
    vars_list = await gw_manager().get_vars()
    if with_usage:
        try:
            glist = await gw_manager().get_graph_list()
            targets = [
                (str(item.get("id") or ""), str((item.get("userData") or {}).get("name") or item.get("id") or ""))
                for item in glist[:80]
                if item.get("id")
            ]
            # 串行拉 80 张图在真机上要几十秒，变量页首开会一直转圈。
            # 并发但限流，避免把网关打爆（网关对并发请求也有限制）。
            sem = asyncio.Semaphore(8)

            async def _fetch(gid: str, gname: str) -> dict[str, Any]:
                async with sem:
                    try:
                        g = await gw_manager().get_graph(gid)
                    except Exception as exc:  # noqa: BLE001
                        log.warning("拉取自动化 %s 失败：%s", gid, exc)
                        return {"id": gid, "name": gname, "nodes": []}
                    return {"id": gid, "name": gname, "nodes": g.get("nodes") or []}

            graphs = await asyncio.gather(*(_fetch(gid, gname) for gid, gname in targets))
            vars_list = inspector.analyze_variable_usage(vars_list, list(graphs))
        except Exception as exc:
            log.warning("Variable usage analysis skipped: %s", exc)
    return {"connected": True, "items": vars_list}


@app.get("/api/overview/automations")
async def overview_automations():
    prefix = str(config.load().get("managed_prefix") or "[AP]")
    managed = store.list_managed_automations()
    gw_items: list[dict[str, Any]] = []
    mh_items: list[dict[str, Any]] = []

    if gw_manager().status()["connected"]:
        try:
            for g in await gw_manager().get_graph_list():
                gid = str(g.get("id") or "")
                name = str((g.get("userData") or {}).get("name") or gid)
                gw_items.append({
                    "id": gid,
                    "source": "gateway",
                    "name": name,
                    "enable": bool(g.get("enable", False)),
                    "is_managed": bool(prefix and name.startswith(prefix)),
                })
        except Exception as exc:
            log.warning("Overview gateway list failed: %s", exc)

    if xiaomi_cloud.logged_in():
        try:
            cfg = config.load()
            home_id = str((cfg.get("gateway") or {}).get("home_id") or "")
            if not home_id:
                hs = await asyncio.to_thread(xiaomi_cloud.homes)
                home_id = hs[0]["id"] if hs else ""
            if home_id:
                for sc in await asyncio.to_thread(xiaomi_cloud.scene_list, home_id):
                    sid = str(sc.get("scene_id") or "")
                    name = str(sc.get("name") or sid)
                    mh_items.append({
                        "id": sid,
                        "source": "mihome",
                        "name": name,
                        "enable": bool(sc.get("enable", True)),
                        "is_managed": bool(prefix and name.startswith(prefix)),
                    })
        except Exception as exc:
            log.warning("Overview mihome list failed: %s", exc)

    return {"managed": managed, "gateway": gw_items, "mihome": mh_items}


@app.get("/api/overview/automations/gateway/{gid}")
async def overview_gateway_detail(gid: str):
    if not gw_manager().status()["connected"]:
        raise HTTPException(400, "中枢网关未连接")
    graph = await gw_manager().get_graph(gid)
    glist = await gw_manager().get_graph_list()
    cfg_item = next((x for x in glist if str(x.get("id")) == str(gid)), None)
    profile = store.get_home_profile() or {}
    dev_map = {str(d["did"]): d for d in (profile.get("devices") or [])}
    try:
        var_list = await gw_manager().get_vars()
    except Exception:
        var_list = []
    prefix = str(config.load().get("managed_prefix") or "[AP]")
    return inspector.parse_gateway_graph(graph, cfg_item, dev_map, var_list, managed_prefix=prefix)


@app.get("/api/overview/automations/mihome/{scene_id}")
def overview_mihome_detail(scene_id: str):
    if not xiaomi_cloud.logged_in():
        raise HTTPException(400, "尚未登录米家账号")
    scene = xiaomi_cloud.scene_info(scene_id)
    prefix = str(config.load().get("managed_prefix") or "[AP]")
    return inspector.parse_mihome_scene(scene, managed_prefix=prefix)


@app.get("/api/gateway/logs")
async def gateway_logs(q: str = "", limit: int = 80):
    if not gw_manager().status()["connected"]:
        return {"connected": False, "items": []}
    rows = await gw_manager().get_logs(pages=2)
    if q:
        rows = [r for r in rows if q in r]
    return {"connected": True, "items": rows[:limit]}


# ---------------------------------------------------------------- 聊天助手
# 设计要点：生成跑在独立 asyncio 任务里，SSE 只是订阅者。
# 客户端断开只退订、不打断生成；重连凭 job id 先拿回已生成部分再续。
def _sse(obj: dict[str, Any]) -> str:
    return f"data: {json.dumps(obj, ensure_ascii=False)}\n\n"


def _job_sse(job: chat.ChatJob, replay: bool = False) -> StreamingResponse:
    async def gen():
        yield _sse({"type": "job", "id": job.id})
        if replay:
            # 先补发已生成正文（整段覆盖，不是追加，否则内容会重复）
            if job.text:
                yield _sse({"type": "replay", "text": job.text})
            for item in job.tools:
                yield _sse({"type": "tool", "data": item})
            for pa in job.pending:
                yield _sse({"type": "pending", "data": pa})
        if job.status != "running":
            if job.status == "done":
                yield _sse({
                    "type": "done", "job": job.id, "tools": len(job.tools),
                    "final": job.text or None, "pending": job.pending,
                })
            else:
                yield _sse({"type": "error", "job": job.id, "error": job.error or job.status})
            return
        # 先订阅再拍快照，反过来会丢掉「拍快照到订阅之间」的 token。
        # 代价是那段 token 在快照和队列里各有一份，所以按长度差把队列里那份剪掉
        # （token 是严格顺序追加的，长度差就是重复的字符数）。
        q = job.subscribe()
        base = len(job.text)
        dup = 0
        try:
            if replay:
                dup = len(job.text) - base
            while True:
                try:
                    ev = await asyncio.wait_for(q.get(), timeout=20)
                except asyncio.TimeoutError:
                    # 心跳：防止中间代理因长时间无数据掐连接
                    yield ": ping\n\n"
                    continue
                if ev.get("type") == "token":
                    piece = ev.get("text") or ""
                    if dup > 0:
                        cut = min(dup, len(piece))
                        dup -= cut
                        piece = piece[cut:]
                        if not piece:
                            continue
                    yield _sse({"type": "token", "text": piece})
                else:
                    yield _sse(ev)
                    if ev.get("type") in ("done", "error"):
                        break
        finally:
            job.unsubscribe(q)

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive", "X-Accel-Buffering": "no"},
    )


@app.post("/api/chat")
async def chat_send(payload: dict = Body(...)):
    question = str(payload.get("message") or "").strip()
    if not question:
        raise HTTPException(400, "请先输入你想问的内容")
    if len(question) > 4000:
        raise HTTPException(400, "这条消息太长了，请精简后再发")
    try:
        chat.ChatAI().require_key()
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(400, str(exc)) from exc
    store.chat_add("user", question)
    job = chat.start_job(question)
    return _job_sse(job)


@app.get("/api/chat/jobs/{jid}/stream")
async def chat_job_stream(jid: int):
    job = chat.get_job(jid)
    if job is None:
        # 不在内存里：可能是服务重启前的旧任务，按库里的终态回放
        row = store.chat_job_get(jid)
        if not row:
            raise HTTPException(404, "找不到这次对话")
        async def replay_stale():
            yield _sse({"type": "job", "id": jid})
            if row.get("final"):
                yield _sse({"type": "replay", "text": row["final"]})
            if row["status"] == "done":
                yield _sse({"type": "done", "job": jid, "final": row.get("final"), "tools": len(row.get("tools") or [])})
            else:
                yield _sse({"type": "error", "job": jid, "error": row.get("error") or f"任务状态：{row['status']}"})
        return StreamingResponse(replay_stale(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
    return _job_sse(job, replay=True)


@app.get("/api/chat/jobs/latest")
def chat_job_latest(running: int = 0):
    """页面重开时：看看有没有还在跑（或刚跑完没看到）的任务，好自动接上。"""
    for job in reversed(list(chat._JOBS.values())):
        if not running or job.status == "running":
            return {"job": {"id": job.id, "status": job.status, "question": job.question}}
    return {"job": None}


@app.get("/api/chat/history")
def chat_history(limit: int = 40):
    return {"items": store.chat_history(limit=limit)}


@app.post("/api/chat/clear")
def chat_clear():
    store.chat_clear()
    return {"ok": True}


@app.post("/api/chat/jobs/{jid}/cancel")
async def chat_cancel(jid: int):
    ok = await chat.cancel_job(jid)
    return {"ok": ok}


@app.post("/api/chat/pending/confirm")
async def chat_pending_confirm(payload: dict = Body(...)):
    """用户点了「待确认卡片」上的按钮 → 这里才真正落库。

    聊天里的 AI 永远只能提议，不能直接改网关。这样即使模型理解错了，
    用户也总是在「真正发生之前」看到并确认。
    """
    act = payload.get("action") or {}
    if not isinstance(act, dict):
        raise HTTPException(400, "缺少待确认动作")
    kind = str(act.get("kind") or "")

    if kind == "deploy_plan":
        plan = act.get("plan")
        if not isinstance(plan, dict):
            raise HTTPException(400, "方案数据不完整，请重新生成")
        profile = store.get_home_profile()
        if not profile:
            raise HTTPException(400, "缺少家庭画像")
        try:
            res = await planner.deploy_plan(plan, profile, enable=bool(payload.get("enable", False)))
        except (ValueError, compiler.CompileError, xiaomi_cloud.CloudError) as exc:
            raise HTTPException(400, str(exc)) from exc
        store.add_audit_log("chat", "deploy_plan", "managed", res.get("item", {}).get("id", ""), {"name": plan.get("name")})
        chat_tools.invalidate_log_cache()
        return {"ok": True, "result": res, "message": "已按方案创建（默认先停用，确认无误后再启用）"}

    if kind == "toggle":
        mid = str(act.get("managed_id") or "")
        if not mid:
            raise HTTPException(400, "缺少托管规则 id")
        try:
            res = await planner.toggle_managed(mid, bool(act.get("enable")))
        except (ValueError, xiaomi_cloud.CloudError) as exc:
            raise HTTPException(400, str(exc)) from exc
        store.add_audit_log("chat", "toggle_managed", "managed", mid, {"reason": act.get("reason", "")})
        chat_tools.invalidate_log_cache()
        return {"ok": True, "result": res, "message": "已" + ("启用" if act.get("enable") else "停用")}

    raise HTTPException(400, f"不认识的待确认动作：{kind}")
