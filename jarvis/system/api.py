"""API FastAPI del sistema JARVIS: ogni endpoint chiama codice reale."""
from __future__ import annotations
import json
from pathlib import Path
from typing import Any, Literal
from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse, Response, StreamingResponse
from pydantic import BaseModel
from .core import JarvisCore
from .monitor import system_snapshot
from .security import Permission
from . import windows as win

core = JarvisCore()
router = APIRouter(prefix="/api/system", tags=["jarvis-system"])

class ChatIn(BaseModel):
    text: str; history: list[dict] = []
    thread_id: str | None = None; project: str | None = None
    channel: Literal["voice", "text"] = "text"
class ThreadIn(BaseModel): title: str = ""; project: str | None = None
class ActivityIn(BaseModel):
    title: str; status: str = "aperta"; project: str | None = None
    thread_id: str | None = None; scadenza: float | str | None = None
class MemoryIn(BaseModel): content: str; category: str = "long_term"; title: str = ""; tags: list[str] = []
class MemoryPatch(BaseModel): content: str | None = None; title: str | None = None; category: str | None = None
class AgentIn(BaseModel): agent: str; goal: str; wait: bool = True
class ParallelIn(BaseModel): jobs: list[dict]
class ActionIn(BaseModel): action: str; params: dict[str, Any] = {}; confirmation_token: str = ""
class ConfirmIn(BaseModel): action: str; detail: str = ""
class SettingIn(BaseModel): key: str; value: Any
class RoutineIn(BaseModel): name: str; schedule: str; action: str
class NodeIn(BaseModel): id: str; label: str; kind: str; data: dict = {}
class EdgeIn(BaseModel): src: str; dst: str; relation: str; weight: float = 1.0

@router.get("/status")
def status(): return core.status()
@router.get("/ui-state")
def ui_state():
    """Stato UI principale + stati attivi + catalogo 20 stati (eventi reali)."""
    return core.ui_state()
@router.get("/monitor")
def monitor(): return system_snapshot()
@router.get("/discovery")
def discovery():
    from .inference import hardware
    return {"hardware": hardware(), "binary": core.inference.binary_status(),
            "models_installed": core.router.available_models(), "disk": core.models.disk(),
            "first_run_guide": [] if core.router.available_models() else
              ["Benvenuto, signore. JARVIS è autonomo: scarico io runtime e modello.",
               "Consigliato per iniziare: Qwen3 8B (conversazione) oppure Ministral 8B.",
               "Il download è verificato con SHA-256 e riprende se interrotto."]}
@router.get("/models")
def models():
    return {"catalog": core.models.catalog(), "installed": core.router.available_models(),
            "inference": core.inference.status(), "disk": core.models.disk(),
            "manual_model": core.router.manual_model}
class ModelConfigIn(BaseModel):
    ctx: int | None = None; gpu_layers: int | None = None; temperature: float | None = None
@router.post("/models/{model_id}/download")
def model_download(model_id: str):
    try: return core.models.download(model_id)
    except ValueError as e: raise HTTPException(404, str(e))
@router.post("/models/{model_id}/load")
def model_load(model_id: str):
    try: return core.inference.ensure_loaded(model_id)
    except ValueError as e: raise HTTPException(404, str(e))
@router.post("/models/{model_id}/unload")
def model_unload(model_id: str): return core.inference.unload(model_id)
@router.delete("/models/{model_id}")
def model_remove(model_id: str, confirmation_token: str = ""):
    core.inference.unload(model_id)
    try: return core.models.remove(model_id, confirmation_token)
    except ValueError as e: raise HTTPException(404, str(e))
@router.post("/models/{model_id}/config")
def model_config(model_id: str, body: ModelConfigIn):
    cfg = {k: v for k, v in body.model_dump().items() if v is not None}
    core.inference.config[model_id] = {**core.inference.config.get(model_id, {}), **cfg}
    core.memory.set_setting(f"model_config.{model_id}", core.inference.config[model_id])
    return {"ok": True, "model": model_id, "config": core.inference.config[model_id],
            "note": "Applicata al prossimo caricamento del modello."}
@router.post("/models/select")
def model_select(model_id: str | None = None):
    core.router.manual_model = model_id or None
    return {"ok": True, "manual_model": core.router.manual_model,
            "mode": "manuale" if model_id else "automatica (Neural Router)"}
@router.get("/models/updates")
def model_updates(): return core.models.check_updates()
@router.post("/inference/binary/download")
def binary_download(): return core.inference.download_binary()
@router.post("/chat")
def chat(body: ChatIn):
    return core.chat(body.text, body.history, thread_id=body.thread_id, project=body.project, channel=body.channel)
@router.post("/chat/stream")
def chat_stream(body: ChatIn):
    def gen():
        for chunk in core.chat_stream(body.text, body.history, thread_id=body.thread_id, project=body.project, channel=body.channel):
            yield json.dumps(chunk, ensure_ascii=False) + "\n"
    return StreamingResponse(gen(), media_type="application/x-ndjson")
# conversazione persistente: thread, attività collegate, budget/cache
@router.get("/threads")
def threads_list(limit: int = 50): return {"threads": core.conversation.list_threads(limit)}
@router.post("/threads")
def thread_create(body: ThreadIn):
    return core.conversation.create_thread(body.title, body.project)
@router.get("/threads/{thread_id}")
def thread_get(thread_id: str, message_limit: int = 200):
    thread = core.conversation.get_thread(thread_id, include_messages=True,
                                          message_limit=message_limit)
    if not thread: raise HTTPException(404, "Thread inesistente.")
    thread["activities"] = core.conversation.list_activities(thread_id=thread_id)
    return thread
@router.post("/activities")
def activity_create(body: ActivityIn):
    try:
        return core.conversation.create_activity(
            body.title, status=body.status, project=body.project,
            thread_id=body.thread_id, scadenza=body.scadenza)
    except ValueError as e: raise HTTPException(400, str(e))
@router.get("/activities")
def activities_list(status: str | None = None, project: str | None = None,
                    thread_id: str | None = None, limit: int = 100):
    return {"activities": core.conversation.list_activities(status, project, thread_id, limit)}
@router.get("/conversation/status")
def conversation_status(): return core.conversation.status()
# memoria
@router.get("/memory")
def memory_list(category: str | None = None, limit: int = 100): return {"items": core.memory.list(category, limit)}
@router.post("/memory")
def memory_add(body: MemoryIn):
    try: return core.memory.add(body.content, body.category, body.title, body.tags)
    except ValueError as e: raise HTTPException(400, str(e))
@router.get("/memory/search")
def memory_search(q: str, limit: int = 8): return {"items": core.memory.search(q, limit)}
@router.patch("/memory/{mid}")
def memory_patch(mid: int, body: MemoryPatch):
    out = core.memory.update(mid, body.content, body.title, body.category)
    if not out: raise HTTPException(404, "Ricordo inesistente.")
    return out
@router.delete("/memory/{mid}")
def memory_delete(mid: int, confirmation_token: str = ""):
    ok, why = core.security.authorize("delete_memory", Permission.DESTRUCTIVE, confirmation_token)
    if not ok: return {"ok": False, "error": why, "needs_confirmation": True}
    return {"ok": core.memory.delete(mid)}
@router.get("/memory/export")
def memory_export(): return core.memory.export()
@router.get("/graph")
def graph(): return core.memory.graph()
@router.post("/graph/nodes")
def graph_node(body: NodeIn): return core.memory.upsert_node(body.id, body.label, body.kind, body.data)
@router.post("/graph/edges")
def graph_edge(body: EdgeIn):
    try: return core.memory.add_edge(body.src, body.dst, body.relation, body.weight)
    except ValueError as e: raise HTTPException(400, str(e))
# agenti
@router.get("/agents")
def agents(): return {"agents": core.agents.catalog(), "tasks": core.agents.list_tasks()}
@router.post("/agents/run")
def agent_run(body: AgentIn): return core.agents.submit(body.agent, body.goal, wait=body.wait)
@router.post("/agents/parallel")
def agent_parallel(body: ParallelIn): return core.agents.run_parallel(body.jobs)
# azioni e sicurezza
@router.get("/actions")
def actions(): return {"actions": core.actions.catalog(),
                        "automations_enabled": core.security.automations_enabled,
                        "grants": core.security.grants}
@router.post("/confirmations")
def confirm(body: ConfirmIn):
    c = core.security.request_confirmation(body.action, body.detail)
    return {"token": c.token, "action": c.action, "expires_at": c.expires,
            "prompt": f"Conferma l'azione «{body.action}», signore?"}
@router.post("/actions/run")
def action_run(body: ActionIn):
    p, a, t = body.params, body.action, body.confirmation_token
    core.set_state("executing")
    try:
        if a == "open_url": return core.actions.open_url(p.get("url",""))
        if a == "open_path": return core.actions.open_path(p.get("path",""))
        if a == "open_app": return core.actions.open_app(p.get("name",""))
        if a == "search_files": return core.actions.search_files(p.get("query",""), p.get("root",""))
        if a == "powershell": return core.actions.powershell(p.get("command",""), t)
        if a == "kill_process": return core.actions.kill_process(int(p.get("pid",0)), t)
        if a == "set_volume": return core.actions.set_volume(int(p.get("percent",50)), t)
        return {"ok": False, "error": f"Azione sconosciuta: {a}"}
    finally: core.set_state("idle")
@router.post("/kill-switch")
def kill_switch(enabled: bool): return {"kill_switch": core.security.kill_switch(enabled)}
@router.get("/audit")
def audit(limit: int = 100): return {"items": core.security.audit_tail(limit)}
@router.get("/events")
def events(limit: int = 100): return {"items": core.events.history(limit)}
# visione / voce / proattività / integrazioni / impostazioni
@router.get("/vision/status")
def vision_status(): return core.vision.status()
@router.post("/vision/analyze")
def vision_analyze(question: str = "Cosa vede sullo schermo, signore?", confirmation_token: str = ""):
    return core.vision.analyze(question, confirmation_token)
@router.get("/voice/capabilities")
def voice_caps(): return core.status()["voice"]
class TtsIn(BaseModel): text: str
@router.post("/voice/tts")
def voice_tts(body: TtsIn):
    """Audio TTS reale (Piper IT) per AnalyserNode UI; 503 dichiarato se assente."""
    from .voice import PiperTTS, pcm16_to_wav
    tts = PiperTTS(); pcm = tts.synthesize_pcm16(body.text[:1200])
    if not pcm:
        raise HTTPException(503, tts.status().get("fallback") or "TTS non disponibile")
    return Response(pcm16_to_wav(pcm, tts.sample_rate), media_type="audio/wav",
                    headers={"X-JARVIS-TTS-Engine": tts.name,
                             "X-JARVIS-TTS-Latency-Ms": str(tts.last_latency_ms or "")})
@router.post("/mic")
def mic(enabled: bool):
    core.mic_enabled = enabled
    core.events.publish("mic.toggle", {"enabled": enabled}, "voice")
    return {"mic_enabled": enabled, "indicator": "Microfono attivo" if enabled else "Microfono disattivato"}
@router.get("/proactive")
def proactive(): return {"do_not_disturb": core.proactive.dnd, "notices": core.proactive.list_notices(),
                          "routines": core.proactive.routines()}
@router.post("/proactive/check")
def proactive_check(): return {"notices": core.proactive.check_system()}
@router.post("/proactive/dnd")
def proactive_dnd(enabled: bool): return {"do_not_disturb": core.proactive.set_dnd(enabled)}
@router.post("/routines")
def routine_add(body: RoutineIn): return core.proactive.add_routine(body.name, body.schedule, body.action)
@router.get("/integrations")
def integrations(): return {"items": core.integrations.status()}
@router.post("/integrations/{name}")
def integration_toggle(name: str, enabled: bool):
    try: return core.integrations.set_enabled(name, enabled)
    except ValueError: raise HTTPException(404, "Integrazione sconosciuta.")
@router.get("/settings")
def settings(): return {"settings": core.memory.all_settings()}
@router.post("/settings")
def setting_set(body: SettingIn):
    core.memory.set_setting(body.key, body.value); return {"ok": True, "key": body.key}
# aggiornamenti e Windows
@router.get("/updates/check")
def updates_check(): return core.updater.check()
@router.post("/updates/download")
def updates_download(installer_url: str, manifest_url: str, confirmation_token: str = ""):
    return core.updater.download_and_verify(installer_url, manifest_url, confirmation_token)
@router.post("/updates/install")
def updates_install(installer: str, confirmation_token: str = ""):
    return core.updater.install(installer, confirmation_token)
@router.get("/windows")
def windows_status(): return {"autostart": win.autostart_status(), "tray": win.tray_status()}
@router.post("/windows/autostart")
def windows_autostart(enabled: bool): return win.set_autostart(enabled)
# UI sistema
_UI = Path(__file__).with_name("ui.html")
@router.get("/ui", include_in_schema=False)
def ui(): return FileResponse(_UI)


# --- Cloud core: provider, dispositivi, coda, notifiche, sync ---
@router.get("/cloud")
def cloud_status(): return core.providers.status()
@router.get("/neural-router")
def neural_router_status():
    st = core.providers.status(); providers = []
    for p in st["providers"]:
        m = p.get("metrics") or {}; budget = p.get("budget") or {}
        quota = None
        for kind, info in budget.items():
            quota = {"used": info.get("used"), "limit": info.get("limit"),
                     "unit": kind, "remaining": info.get("remaining")}
            break
        providers.append({
            "id": p["name"], "name": p["name"], "state": p.get("state"),
            "active": bool(p.get("configured") and p.get("enabled")),
            "priority": p.get("priority"), "privacy_tier": p.get("privacy_tier"),
            "models": [{"id": p.get("model"), "name": p.get("model"),
                        "state": p.get("state")}] if p.get("model") else [],
            "quota": quota, "latency_ms": m.get("last_latency_ms") or m.get("avg_latency_ms"),
            "errors": m.get("failures", 0), "last_error": m.get("last_error", ""),
            "usage": {"requests": m.get("requests", 0),
                      "tokens_in": m.get("tokens_in", 0),
                      "tokens_out": m.get("tokens_out", 0),
                      "cost_eur": m.get("cost_eur", 0)}})
    active = next((p for p in providers if p["active"] and p["state"] in ("ready", "degraded")), None)
    return {"mode": "failover automatico provider gratuiti autorizzati",
            "active_provider": active["id"] if active else None,
            "active_model": active["models"][0]["id"] if active and active["models"] else None,
            "providers": providers, "history": st.get("history", []),
            "suspended_checkpoints": st.get("suspended_checkpoints", []),
            "priorities": st.get("priorities", {}), "warnings": st.get("warnings", []),
            "anti_charge": st.get("anti_charge", {}),
            "totals": {"requests": sum(p["usage"]["requests"] for p in providers),
                       "cost_eur": sum(p["usage"]["cost_eur"] or 0 for p in providers)}}
class PrioritiesIn(BaseModel): priorities: dict[str, int]; task: str = "*"
@router.post("/neural-router/priorities")
def neural_router_priorities(body: PrioritiesIn):
    for name, prio in body.priorities.items():
        core.providers.set_priority(name, int(prio), task=body.task)
    return {"ok": True, "priorities": core.providers.priorities(body.task)}
@router.get("/proactive/status")
def proactive_status(): return core.proactive.status()
@router.get("/proactive/briefings")
def proactive_briefings(): return {"briefings": core.proactive.list_briefings()}
@router.post("/proactive/briefing")
def proactive_briefing(kind: str = "morning"):
    ctx = core.worker._proactive_context() if hasattr(core.worker, "_proactive_context") else {}
    return core.proactive.generate_briefing(kind, ctx, force=True)
@router.get("/proactive/suggestions")
def proactive_suggestions(): return {"suggestions": core.proactive.list_suggestions()}
@router.post("/proactive/suggestions/{sid}/approve")
def proactive_approve(sid: int): return core.proactive.approve_suggestion(sid)
@router.post("/proactive/suggestions/{sid}/reject")
def proactive_reject(sid: int): return core.proactive.reject_suggestion(sid)
@router.get("/devices")
def devices(): return {"devices": core.auth.devices()}
class DeviceIn(BaseModel): name: str; kind: str = "windows"
@router.post("/devices")
def device_register(body: DeviceIn): return core.auth.register_device(body.name, body.kind)
@router.delete("/devices/{device_id}")
def device_revoke(device_id: str): return {"ok": core.auth.revoke(device_id)}
@router.get("/queue")
def queue_list(): return {"tasks": core.queue.list()}
class QueueIn(BaseModel): kind: str; payload: dict = {}; run_at: float | None = None
@router.post("/queue")
def queue_add(body: QueueIn): return core.queue.enqueue(body.kind, body.payload, body.run_at)
@router.post("/worker/run-once")
def worker_once(): return core.worker.run_once()
@router.get("/notifications")
def notifications_status(): return core.notifications.status()
class NotifyIn(BaseModel): title: str; body: str; priority: int = 2
@router.post("/notifications/send")
def notifications_send(body: NotifyIn): return core.notifications.send(body.title, body.body, body.priority)
@router.get("/ops")
def ops_status(): return core.ops.status(core.providers.status().get("warnings", []))
@router.get("/backups")
def backups_list(): return {"backups": core.backups.list(), "status": core.backups.status()}
@router.post("/backups")
def backup_create(label: str = "manuale"): return core.backups.create(label)
@router.post("/backups/{name}/verify")
def backup_verify(name: str): return core.backups.verify(name)
@router.post("/backups/{name}/restore")
def backup_restore(name: str, confirmation_token: str = ""):
    ok, why = core.security.authorize("restore_backup", Permission.DESTRUCTIVE, confirmation_token)
    if not ok: return {"ok": False, "error": why, "needs_confirmation": True}
    return core.backups.restore(name)
@router.get("/telephony/status")
def telephony_status(): return core.telephony.status()
@router.get("/telephony/setup")
def telephony_setup(): return core.telephony.setup_status()
@router.post("/telephony/sip-test")
def telephony_sip_test(): return core.telephony.sip_options_ping()
@router.post("/telephony/outbound")
def telephony_outbound(number: str, authorized: bool = False):
    return core.telephony.outbound_call(number, authorized)
@router.get("/sync/export")
def sync_export(): return {"memory": core.memory.export(), "settings": core.memory.all_settings()}
class SyncIn(BaseModel): memories: list[dict] = []
@router.post("/sync/import")
def sync_import(body: SyncIn):
    imported = 0
    for m in body.memories:
        try:
            core.memory.add(m.get("content",""), m.get("category","long_term"), m.get("title","")); imported += 1
        except Exception: pass
    return {"ok": True, "imported": imported}


from fastapi.responses import JSONResponse, PlainTextResponse
@router.get("/manifest.webmanifest", include_in_schema=False)
def manifest():
    return JSONResponse({"name":"JARVIS","short_name":"JARVIS","start_url":"/api/system/ui",
      "display":"standalone","background_color":"#02060d","theme_color":"#041220",
      "icons":[{"src":"data:image/svg+xml,<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 100 100'><circle cx='50' cy='50' r='38' fill='none' stroke='%2350c8ff' stroke-width='6'/><circle cx='50' cy='50' r='12' fill='%23a0e6ff'/></svg>",
                "sizes":"any","type":"image/svg+xml"}]})
@router.get("/sw.js", include_in_schema=False)
def service_worker():
    return PlainTextResponse(
      "self.addEventListener('fetch',e=>{e.respondWith(fetch(e.request).catch(()=>caches.match('/api/system/ui')))});"
      "self.addEventListener('install',e=>{e.waitUntil(caches.open('jarvis-v1').then(c=>c.add('/api/system/ui')))});",
      media_type="application/javascript")

# --- Workspace redesign: sezioni, organigramma, auto-learning, autonomia ---
class ItemIn(BaseModel):
    title: str; body: str = ""; status: str = "aperto"; project: str = ""
    due: float | None = None; amount: float | None = None; kind: str = ""; meta: dict = {}
class ItemPatch(BaseModel):
    title: str | None = None; body: str | None = None; status: str | None = None
    project: str | None = None; due: float | None = None; amount: float | None = None
class OrgAgentIn(BaseModel):
    slug: str; name: str; role: str = ""; objectives: str = ""; instructions: str = ""
    tools: list = []; legacy_key: str = "planning"
class AssignIn(BaseModel): goal: str; project: str = ""; run: bool = False
class LearningIn(BaseModel): title: str; procedure: str; source: str = ""
class LearningActionIn(BaseModel): action: str; procedure: str = ""

@router.get("/workspace/overview")
def ws_overview(): return core.workspace.overview()
@router.get("/workspace/sections")
def ws_sections(): return {"sections": core.workspace.sections()}
@router.get("/workspace/search")
def ws_search(q: str): return core.workspace.search(q)
@router.get("/workspace/sections/{section}/items")
def ws_items(section: str, limit: int = 100):
    try: return {"section": section, "items": core.workspace.list_items(section, limit)}
    except ValueError as e: raise HTTPException(404, str(e))
@router.post("/workspace/sections/{section}/items")
def ws_item_create(section: str, body: ItemIn):
    try: return core.workspace.create_item(section, **body.model_dump())
    except ValueError as e: raise HTTPException(400, str(e))
@router.patch("/workspace/items/{iid}")
def ws_item_patch(iid: int, body: ItemPatch):
    out = core.workspace.update_item(iid, **body.model_dump())
    if not out: raise HTTPException(404, "Record inesistente.")
    return out
@router.delete("/workspace/items/{iid}")
def ws_item_delete(iid: int, confirmation_token: str = ""):
    ok, why = core.security.authorize("delete_workspace_item", Permission.DESTRUCTIVE, confirmation_token)
    if not ok: return {"ok": False, "error": why, "needs_confirmation": True}
    return {"ok": core.workspace.delete_item(iid)}
@router.get("/workspace/agents")
def ws_agents(): return {"agents": core.workspace.agents(), "director": "JARVIS"}
@router.post("/workspace/agents")
def ws_agent_upsert(body: OrgAgentIn):
    try: return core.workspace.upsert_agent(**body.model_dump())
    except ValueError as e: raise HTTPException(400, str(e))
@router.post("/workspace/agents/{slug}/state")
def ws_agent_state(slug: str, state: str):
    try: out = core.workspace.set_agent_state(slug, state)
    except ValueError as e: raise HTTPException(400, str(e))
    if not out: raise HTTPException(404, "Agente inesistente.")
    return out
@router.delete("/workspace/agents/{slug}")
def ws_agent_delete(slug: str, confirmation_token: str = ""):
    ok, why = core.security.authorize("delete_agent", Permission.DESTRUCTIVE, confirmation_token)
    if not ok: return {"ok": False, "error": why, "needs_confirmation": True}
    return {"ok": core.workspace.delete_agent(slug)}
@router.get("/workspace/agents/{slug}/history")
def ws_agent_history(slug: str): return {"history": core.workspace.agent_history(slug)}
@router.post("/workspace/agents/{slug}/assign")
def ws_agent_assign(slug: str, body: AssignIn):
    try: out = core.workspace.assign_task(slug, body.goal, body.project)
    except ValueError as e: raise HTTPException(400, str(e))
    if body.run:
        core.workspace.set_agent_state(slug, "working")
        res = core.agents.submit(out["agent"]["legacy_key"], body.goal, wait=True)
        ok = bool(res.get("ok") and (res.get("task") or {}).get("status") == "completed")
        core.workspace.agent_event(slug, "result" if ok else "error", body.goal,
                                   json.dumps(res, ensure_ascii=False)[:4000])
        core.workspace.update_item(out["task"]["id"], status="completata" if ok else "errore")
        core.workspace.set_agent_state(slug, "ready" if ok else "error")
        out["run"] = res
    return out
@router.get("/workspace/learnings")
def ws_learnings(): return {"learnings": core.workspace.learnings()}
@router.post("/workspace/learnings")
def ws_learning_add(body: LearningIn):
    try: return core.workspace.add_learning(**body.model_dump())
    except ValueError as e: raise HTTPException(400, str(e))
@router.post("/workspace/learnings/{lid}/action")
def ws_learning_action(lid: int, body: LearningActionIn):
    try: out = core.workspace.learning_action(lid, body.action, body.procedure)
    except ValueError as e: raise HTTPException(400, str(e))
    if not out: raise HTTPException(404, "Apprendimento inesistente.")
    return out
@router.get("/workspace/autonomy")
def ws_autonomy_get(): return {"level": core.workspace.autonomy()}
@router.post("/workspace/autonomy")
def ws_autonomy_set(level: str):
    try: return {"level": core.workspace.set_autonomy(level)}
    except ValueError as e: raise HTTPException(400, str(e))
@router.get("/workspace/integrations")
def ws_integrations(): return {"integrations": core.workspace.integrations()}

# --- Secondo giro: agenti operativi, orchestratore, sezioni, integrazioni ---
class ToolExecIn(BaseModel):
    agent: str = "planning"; args: dict[str, Any] = {}; confirmation_token: str = ""
class RunIn(BaseModel):
    agent: str; goal: str; run_at: float | None = None; idempotency_key: str | None = None
class GenericIn(BaseModel):
    data: dict[str, Any] = {}
@router.get("/tools")
def tools_catalog(agent: str | None = None): return {"tools": core.tools.catalog(agent)}
@router.post("/tools/{name}/execute")
def tool_execute(name: str, body: ToolExecIn):
    return core.tools.execute(body.agent, name, body.args, confirmation_token=body.confirmation_token)
@router.get("/tools/audit")
def tools_audit(limit: int = 50): return {"audit": core.tools.audit_log(limit)}
@router.get("/orchestrator/status")
def orch_status(): return core.orchestrator.status()
@router.get("/orchestrator/runs")
def orch_runs(limit: int = 50, status: str | None = None): return {"runs": core.orchestrator.list_runs(limit, status)}
@router.post("/orchestrator/runs")
def orch_submit(body: RunIn):
    return core.orchestrator.submit(body.agent, body.goal, run_at=body.run_at, idempotency_key=body.idempotency_key)
@router.get("/orchestrator/runs/{run_id}")
def orch_get(run_id: str):
    out = core.orchestrator.get_run(run_id)
    if not out: raise HTTPException(404, "Run inesistente.")
    return out
@router.post("/orchestrator/runs/{run_id}/execute")
def orch_execute(run_id: str, confirmation_token: str = ""):
    return core.orchestrator.execute_run(run_id, confirmation_token=confirmation_token)
@router.get("/orchestrator/plan-schema")
def orch_plan_schema():
    from .autonomy import PLAN_SCHEMA
    return {"schema": PLAN_SCHEMA, "planner": core.orchestrator.status()}
@router.post("/orchestrator/plan")
def orch_plan(body: RunIn):
    """Piano dinamico a secco: nessuna esecuzione, solo piano validato."""
    return core.orchestrator.plan_goal(body.agent, body.goal)
@router.get("/orchestrator/runs/{run_id}/events")
def orch_run_events(run_id: str, after_seq: int = 0, limit: int = 200):
    """Polling eventi run con seq monotono (incarichi/tool/errori/deleghe)."""
    if not core.orchestrator.get_run(run_id, with_steps=False):
        raise HTTPException(404, "Run inesistente.")
    return core.orchestrator.run_events_list(run_id, after_seq, limit)
@router.get("/orchestrator/runs/{run_id}/events/stream")
def orch_run_events_stream(run_id: str, after_seq: int = 0, timeout: float = 30.0):
    """SSE eventi run: replay da after_seq, poi tempo reale fino a fine run."""
    if not core.orchestrator.get_run(run_id, with_steps=False):
        raise HTTPException(404, "Run inesistente.")
    import time as _time
    def gen():
        seq, deadline = after_seq, _time.time() + max(1.0, min(timeout, 120.0))
        while True:
            out = core.orchestrator.run_events_list(run_id, seq, 200)
            for ev in out["events"]:
                seq = ev["seq"]
                yield (f"id: {ev['seq']}\nevent: {ev['type']}\n"
                       f"data: {json.dumps(ev, ensure_ascii=False)}\n\n")
            if out["run_status"] in ("completed", "failed", "cancelled",
                                     "awaiting_confirmation") \
                    and seq >= out["latest_seq"]:
                yield "event: stream.end\ndata: {}\n\n"
                return
            if _time.time() >= deadline:
                yield ": heartbeat timeout\n\n"
                return
            _time.sleep(0.25)
    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache",
                                      "X-Accel-Buffering": "no"})
# Memoria agenti: correzioni/preferenze/esiti con provenienza (CRUD)
@router.get("/agent-memory")
def agent_memory_list(kind: str | None = None, agent: str | None = None,
                      q: str | None = None, limit: int = 100):
    if q:
        return {"items": core.orchestrator.agent_memory.search(
            q, agent=agent or "", limit=limit)}
    return {"items": core.orchestrator.agent_memory.list(
        kind=kind, agent=agent, limit=limit),
        "stats": core.orchestrator.agent_memory.stats()}
class AgentMemoryIn(BaseModel):
    kind: str = "preference"; content: str; agent: str = ""
    source: str = "andrea"; context: str = ""
class AgentMemoryPatch(BaseModel):
    content: str | None = None; kind: str | None = None
    confidence: float | None = None; status: str | None = None
@router.post("/agent-memory")
def agent_memory_add(body: AgentMemoryIn):
    try:
        return core.orchestrator.learn(
            body.kind, body.content, agent=body.agent,
            source=body.source, context=body.context)
    except ValueError as e: raise HTTPException(400, str(e))
@router.get("/agent-memory/{lid}")
def agent_memory_get(lid: int):
    out = core.orchestrator.agent_memory.get(lid)
    if not out: raise HTTPException(404, "Apprendimento inesistente.")
    return out
@router.patch("/agent-memory/{lid}")
def agent_memory_patch(lid: int, body: AgentMemoryPatch):
    try:
        out = core.orchestrator.agent_memory.update(
            lid, content=body.content, kind=body.kind,
            confidence=body.confidence, status=body.status)
    except ValueError as e: raise HTTPException(400, str(e))
    if not out: raise HTTPException(404, "Apprendimento inesistente.")
    return out
@router.delete("/agent-memory/{lid}")
def agent_memory_delete(lid: int, confirmation_token: str = ""):
    ok, why = core.security.authorize("delete_memory", Permission.DESTRUCTIVE, confirmation_token)
    if not ok: return {"ok": False, "error": why, "needs_confirmation": True}
    return {"ok": core.orchestrator.agent_memory.delete(lid)}
@router.post("/orchestrator/process-due")
def orch_process_due(): return core.process_agent_due()
@router.get("/memory/contradictions")
def mem_contradictions(status: str = "pending"): return {"items": core.memory.contradictions(status)}
@router.post("/memory/contradictions/{cid}/resolve")
def mem_resolve(cid: int, approve: bool = True): return core.memory.resolve_contradiction(cid, approve)
@router.post("/learnings/capture")
def learning_capture(body: GenericIn):
    return core.agents.learnings.capture_correction(body.data.get("text",""), approve=bool(body.data.get("approve")))
@router.post("/learnings/{lid}/revert")
def learning_revert(lid: int): return core.agents.learnings.revert(lid)
@router.get("/sections/overview")
def sections_overview():
    return {"briefing": core.sections.office_briefing(), "tasks": core.sections.tasks_overview(),
            "finance": core.sections.finance_summary(), "projects": core.sections.projects_overview(),
            "deliveries": core.sections.pending_deliveries(), "automations": core.sections.automations_status()}
@router.get("/workspace/office/briefing")
def office_briefing(): return core.sections.office_briefing()
@router.get("/workspace/tasks/overview")
def tasks_overview(): return core.sections.tasks_overview()
@router.get("/workspace/finance/summary")
def finance_summary(month: str | None = None): return core.sections.finance_summary(month)
@router.post("/workspace/finance/movements")
def finance_movement(body: GenericIn): return core.sections.add_movement(**body.data)
@router.post("/workspace/documents")
def document_upload(body: GenericIn): return core.sections.upload_document(**body.data)
@router.get("/workspace/documents/search")
def document_search(q: str): return {"items": core.sections.search_documents(q)}
@router.get("/workspace/projects/overview")
def projects_overview(): return {"projects": core.sections.projects_overview()}
@router.post("/workspace/automations")
def automation_create(body: GenericIn): return core.sections.create_automation(**body.data)
@router.post("/workspace/automations/{iid}/run")
def automation_run(iid: int): return core.sections.run_automation(iid)
@router.post("/workspace/deliveries/{iid}/action")
def delivery_action(iid: int, body: GenericIn):
    return core.sections.delivery_action(iid, body.data.get("action","approve"), body.data.get("note",""))
@router.post("/workspace/communications")
def communication_queue(body: GenericIn): return core.sections.queue_communication(**body.data)
@router.post("/workspace/communications/{iid}/approve")
def communication_approve(iid: int): return core.sections.approve_communication(iid)
@router.get("/workspace/contacts/search")
def contacts_search(q: str): return {"items": core.sections.search_contacts(q)}
@router.get("/integrations/adapters")
def adapters_status(probe: bool = False): return {"adapters": core.integrations.adapter_status(probe=probe)}
@router.post("/integrations/{name}/health")
def adapter_health(name: str): return core.integrations.adapter_health(name)
@router.post("/integrations/{channel}/send")
def adapter_send(channel: str, body: GenericIn):
    return core.integrations.adapter_send(channel, body.data.get("recipient",""), body.data.get("body",""))
