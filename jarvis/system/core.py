"""JARVIS Core: coordinamento di tutti i sottosistemi, personalità Lei/signore."""
from __future__ import annotations
import os, re, threading, time
from pathlib import Path
from typing import Any, Iterator
from .actions import ActionEngine
from .auth import AuthStore
from .cloud import ProviderRouter, QuotaTracker
from .conversation import (ConversationEngine, analyze_turn,
                           describe_background_jobs, estimate_tokens,
                           human_event_text)
from .local_replies import build_local_reply, classify_local_intent
from .notifications import Notifications
from .ui_states import UI_STATE_CATALOG, derive_ui_state
from .ops import BackupManager, OpsMonitor
from .telephony import TelephonyEngine
from .queue import CloudWorker, TaskQueue
from .agents import AgentSystem
from .orchestrator import Orchestrator
from .tools import ToolRegistry
from .events import EventBus
from .integrations import Integrations
from .memory_engine import MemoryEngine
from .monitor import spoken_summary, system_snapshot
from .proactive import ProactiveEngine
from .inference import InferenceEngine, hardware
from .models import ModelManager
from .router import NeuralRouter
from .security import SecurityEngine
from .updater import Updater
from .vision import VisionEngine
from .voice import voice_capabilities
from .latency_router import sanitize_conversational, StreamingSanitizer
from .workspace import Workspace
from . import windows as win

VERSION = "1.0.0"

class JarvisCore:
    def __init__(self, db_path: str | None = None, audit_path: str | None = None,
                 models_dir: str | None = None,
                 conversation: ConversationEngine | None = None):
        data_dir = Path(os.environ.get("JARVIS_DATA_DIR", "data"))
        db_path = db_path or str(data_dir / "jarvis_system.sqlite3")
        audit_path = audit_path or str(data_dir / "audit_log.jsonl")
        models_dir = models_dir or str(data_dir / "models")
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self.events = EventBus()
        self.security = SecurityEngine(audit_path)
        self.memory = MemoryEngine(db_path)
        self.memory.seed_real_projects()
        self.models = ModelManager(models_dir, self.security)
        self.inference = InferenceEngine(self.models, self.security, bin_dir=str(data_dir / 'bin'))
        self.router = NeuralRouter(self.models, self.inference, self.security)
        self.actions = ActionEngine(self.security)
        self.providers = ProviderRouter(self.router, QuotaTracker(db_path))
        self.vision = VisionEngine(self.security, self.router)
        self.proactive = ProactiveEngine(self.memory, self.events, lambda: system_snapshot(top_processes=0))
        self.integrations = Integrations(self.memory, self.security)
        self.updater = Updater(VERSION, self.security)
        # Conversazione persistente (thread/riassunti/cache/budget) sullo stesso DB.
        self.conversation = conversation or ConversationEngine(db_path, self.memory)
        self.auth = AuthStore(db_path)
        self.queue = TaskQueue(db_path)
        self.notifications = Notifications(self.proactive)
        self.workspace = Workspace(db_path, self.memory, self.security)
        # Agenti operativi: tool guardati + orchestratore persistente.
        self.tools = ToolRegistry(
            db_path, memory=self.memory, workspace=self.workspace,
            security=self.security, notify_fn=self.notifications.send,
            autonomy_fn=self.workspace.autonomy,
            sandbox_dir=Path(db_path).parent / "agent_files")
        self.orchestrator = Orchestrator(
            db_path, self.tools, workspace=self.workspace, memory=self.memory,
            security=self.security, events=self.events,
            chat_fn=self.providers.chat, llm_available_fn=self._llm_available,
            notify_fn=self.notifications.send)
        self.agents = AgentSystem(self.router, self.memory, self.security, self.events,
                                  lambda: system_snapshot(top_processes=3),
                                  chat_fn=self.providers.chat,
                                  workspace=self.workspace,
                                  notifications=self.notifications,
                                  tools=self.tools, orchestrator=self.orchestrator,
                                  llm_available_fn=self._llm_available)
        # L'orchestratore risolve i profili organigramma tramite AgentSystem.
        self.orchestrator.agent_profile_fn = self.agents.profile
        # Sezioni funzionali + adapter integrazioni collegati.
        self.sections = self.workspace.flows(
            queue=self.queue,
            notify=lambda t, b, p=2: self.notifications.send(t, b, p),
            adapters=getattr(self.integrations, 'adapters', None))
        try: self.proactive.attach_flows(self.sections)
        except Exception: pass
        if getattr(self.integrations, 'adapters', None) is not None:
            try: self.notifications.attach_adapters(self.integrations.adapters)
            except Exception: pass
        self.worker = CloudWorker(self)
        self.backups = BackupManager(db_path)
        self.ops = OpsMonitor(db_path, self.backups, time.time())
        self.telephony = TelephonyEngine(core=self)
        import os as _os
        if _os.environ.get('JARVIS_TELEPHONY_ENABLED') == '1':
            try:
                self.telephony.start_caller_registry(); self.telephony.start_audiosocket()
            except Exception: pass
        self.state = "idle"; self.mic_enabled = True; self.started_at = time.time()
        self._active_chats = 0; self._chat_lock = threading.Lock()
        self.events.publish("core.started", {"version": VERSION}, "core")
    def _llm_available(self) -> bool:
        """True solo se un provider è configurato+abilitato o c'è un modello locale."""
        try:
            st = self.providers.status()
            if any(p.get("configured") and p.get("enabled") for p in st["providers"]):
                return True
            return bool(st.get("local_accelerator_models"))
        except Exception:
            return False
    def process_agent_due(self) -> dict:
        """Run agenti dovute (scheduling domani/retry): il worker la chiama a giro."""
        return self.orchestrator.process_due()
    # incarichi in background: lettura istantanea, mai attesa sugli agenti
    _ACTIVE_RUN_STATUSES = ("queued", "working", "retry_wait",
                            "awaiting_confirmation")
    def background_jobs(self, limit: int = 5) -> list[dict]:
        """Incarichi attivi (run agenti + coda), solo lettura non bloccante.

        Errori di lettura degradano a lista vuota: la conversazione non si
        ferma mai per lo stato degli agenti.
        """
        jobs: list[dict] = []
        try:
            for run in self.orchestrator.list_runs(limit=20):
                if run.get("status") not in self._ACTIVE_RUN_STATUSES:
                    continue
                job = {"id": run.get("id"), "goal": run.get("goal", ""),
                       "status": run.get("status"), "agent": run.get("agent", "")}
                try:  # progresso reale dalle parti già registrate
                    full = self.orchestrator.get_run(run["id"], with_steps=True)
                    if full:
                        job["steps"] = full.get("steps") or []
                except Exception:
                    pass
                jobs.append(job)
                if len(jobs) >= limit:
                    break
        except Exception:
            pass
        if len(jobs) < limit:
            try:
                for task in self.queue.list(20):
                    if task.get("status") not in ("queued", "running"):
                        continue
                    payload = task.get("payload") or {}
                    jobs.append({
                        "id": task.get("id"), "status": task.get("status"),
                        "agent": payload.get("agent", ""),
                        "goal": str(payload.get("goal") or payload.get("title")
                                    or task.get("kind") or "attività programmata")})
                    if len(jobs) >= limit:
                        break
            except Exception:
                pass
        return jobs
    def background_jobs_human(self, limit: int = 5) -> list[str]:
        """Stato incarichi in frasi italiane, riusabile da UI/API/chat."""
        return describe_background_jobs(self.background_jobs(limit), limit=limit)
    @staticmethod
    def human_event(event_type: str, payload: dict | None = None,
                    agent: str | None = None) -> str:
        """Evento tecnico -> frase umana (delega a conversation.human_event_text)."""
        return human_event_text(event_type, payload, agent=agent)

    # conversazione non bloccante: contatore chat attive condiviso
    def _chat_started(self) -> int:
        with self._chat_lock:
            self._active_chats += 1
            return self._active_chats
    def _chat_finished(self) -> int:
        with self._chat_lock:
            self._active_chats = max(0, self._active_chats - 1)
            remaining = self._active_chats
        # Non dichiarare idle mentre un'altra conversazione è in corso.
        self.set_state("thinking" if remaining else "idle")
        return remaining
    @property
    def active_chats(self) -> int:
        with self._chat_lock:
            return self._active_chats
    # risposte locali semplici (saluto/novità/scadenze/progetti)
    def _local_snapshot(self, intent: str) -> dict:
        """Dati reali locali per le risposte semplici; errori -> vuoto onesto."""
        snap: dict[str, Any] = {"now": time.time()}
        if intent in ("news", "deadlines", "projects", "how_are_you"):
            try:
                snap["jobs_human"] = self.background_jobs_human()
            except Exception:
                snap["jobs_human"] = []
        if intent in ("news", "deadlines"):
            try:
                snap["tasks"] = self.sections.tasks_overview()
            except Exception:
                snap["tasks"] = {}
        if intent in ("news", "projects"):
            try:
                snap["projects"] = self.sections.projects_overview()
            except Exception:
                snap["projects"] = []
            if not snap["projects"]:
                try:
                    snap["known_projects"] = [
                        p["label"] for p in
                        self.memory.profile_context()["projects"]]
                except Exception:
                    snap["known_projects"] = []
        if intent == "news":
            try:
                snap["notices"] = self.proactive.list_notices(limit=20)
            except Exception:
                snap["notices"] = []
            try:
                briefings = self.proactive.list_briefings(limit=1)
                if briefings:
                    snap["briefing_text"] = briefings[0].get("text", "")
                    snap["briefing_at"] = briefings[0].get("created_at")
            except Exception:
                pass
        return snap
    def local_reply(self, text: str, *, seed: int = 0) -> dict | None:
        """Risposta locale semplice o None se la richiesta va al modello.

        Mai provider, mai messaggi tecnici: funziona anche a provider giù
        e mentre altri incarichi/chat sono in corso (nessun lock tenuto).
        """
        intent = classify_local_intent(text)
        if not intent:
            return None
        reply, meta = build_local_reply(intent, self._local_snapshot(intent),
                                        seed=seed)
        self.events.publish("chat.local_reply", {"intent": intent}, "core")
        return {"content": reply, "intent": intent, "meta": meta,
                "source": "locale"}
    # stato UI derivato da eventi/dati reali (20 stati, vedi ui_states.py)
    def ui_state(self, providers_status: dict | None = None) -> dict:
        try:
            cloud = providers_status or self.providers.ui_snapshot()
            providers = cloud.get("providers", [])
            # status() include già i modelli locali: niente seconda scansione.
            local_models = bool(cloud.get("local_accelerator_models"))
        except Exception:
            providers, local_models = [], False
        try:
            notices = self.proactive.list_notices(limit=20)
        except Exception:
            notices = []
        try:
            budget_exhausted = bool(
                self.conversation.budget_status().get("exhausted"))
        except Exception:
            budget_exhausted = False
        # Registro chiamanti Asterisk: non vuoto = chiamata in corso.
        telephony_active = bool(
            getattr(self.telephony, "_caller_registry", None))
        out = derive_ui_state({
            "core_state": self.state, "active_chats": self.active_chats,
            "background_jobs": self.background_jobs(limit=10),
            "events": self.events.history(limit=50),
            "notices": notices, "providers": providers,
            "local_models": local_models,
            "budget_exhausted": budget_exhausted,
            "telephony_active": telephony_active,
            "do_not_disturb": bool(getattr(self.proactive, "dnd", False)),
            "booting": (time.time() - self.started_at) < 15
                       and not self.active_chats,
            "shutting_down": bool(getattr(self, "_shutting_down", False))})
        out["catalog"] = UI_STATE_CATALOG
        return out
    # stato
    def status(self) -> dict[str, Any]:
        cloud = self.providers.status()
        return {"version": VERSION, "state": self.state, "mic_enabled": self.mic_enabled,
                "uptime_seconds": round(time.time()-self.started_at),
                "automations_enabled": self.security.automations_enabled,
                "do_not_disturb": self.proactive.dnd,
                "inference": self.inference.status(),
                "models_installed": self.router.available_models(),
                "hardware": hardware(),
                "memory": self.memory.stats(), "agents": self.agents.catalog(),
                "orchestrator": self.orchestrator.status(),
                "tools": [t["name"] for t in self.tools.catalog()],
                "autonomy": self.workspace.autonomy(),
                "voice": voice_capabilities(), "vision": self.vision.status(),
                "windows": {"autostart": win.autostart_status(), "tray": win.tray_status()},
                "integrations": self.integrations.status(),
                "cloud": cloud, "notifications": self.notifications.status(),
                "devices": self.auth.devices(), "queue": self.queue.list(10),
                "conversation": self.conversation.status(),
                "ops": self.ops.status(cloud.get("warnings", [])),
                "ui_state": self.ui_state(cloud),
                "telephony": self.telephony.status()}
    def set_state(self, state: str) -> str:
        self.state = state; self.events.publish("core.state", {"state": state}, "core"); return state
    # conversazione
    # Allowlist pubblica chat/stream: diagnostica interna (provider, modello,
    # attempted, fallback_errors, selection, scan, snapshot) non esce mai
    # verso UI/API/voce; resta solo ciò che serve a mostrare la risposta.
    _PUBLIC_CHAT_KEYS = (
        "ok", "type", "content", "thread_id", "source", "task", "channel",
        "local_intent", "local_meta", "cached", "degraded", "partial",
        "context_stats", "budget", "background_jobs_human", "memories_used",
        "user_message", "retry_after_seconds", "queue_suggested", "suspended")
    _SAFE_PUBLIC_ERRORS = {"Messaggio vuoto, signore.",
                           "Risposta interrotta, signore."}

    @classmethod
    def _public_chat(cls, result: dict) -> dict:
        out = {k: result[k] for k in cls._PUBLIC_CHAT_KEYS if k in result}
        if result.get("error") in cls._SAFE_PUBLIC_ERRORS:
            out["error"] = result["error"]
        return out

    @staticmethod
    def _channel(channel: str | None) -> str:
        return "voice" if channel == "voice" else "text"

    def _finish_turn(self, thread_id: str, text: str, reply: str, base: dict,
                     provider: str = "", model: str = "",
                     channel: str = "text") -> dict:
        """Salva la risposta nel thread e completa la risposta con thread/budget."""
        explicit = bool(re.search(r"(?i)dettagli tecnici|log|percorsi|provider|diagnostica", text or ""))
        reply = sanitize_conversational(
            reply, channel=self._channel(channel),
            explicit_technical=explicit).text
        base["content"] = reply
        self.conversation.add_message(thread_id, "assistant", reply,
                                      provider=provider, model=model)
        base.setdefault("ok", True)
        base.setdefault("content", reply)
        base["thread_id"] = thread_id
        base.setdefault("cached", False)
        base.setdefault("context_stats", {"messages_used": 0, "summary_used": False,
                                          "memories_used": 0, "tokens_est": 0})
        base["budget"] = self.conversation.budget_status()
        base["channel"] = self._channel(channel)
        return self._public_chat(base)

    def chat(self, text: str, history: list[dict] | None = None,
             thread_id: str | None = None, project: str | None = None,
             channel: str = "text") -> dict:
        """Conversazione continua persistente.

        Retrocompatibile: `chat(text)` e `chat(text, history)` funzionano come
        prima; con `thread_id`/`project` il filo riprende da DB (anche da altro
        dispositivo/giorno) con contesto compresso entro budget, mai tutto lo
        storico. Restituisce sempre thread_id, context_stats e budget.
        """
        text = (text or "").strip()
        channel = self._channel(channel)
        if not text:
            return {"ok": False, "error": "Messaggio vuoto, signore.",
                    "thread_id": thread_id, "channel": channel}
        scan = self.security.scan_untrusted(text)
        conv = self.conversation
        thread = conv.ensure_thread(thread_id, title_hint=text, project=project)
        tid, project = thread["id"], project or thread.get("project")
        imported = conv.seed_history(tid, history)
        conv.add_message(tid, "user", text)
        self._chat_started(); self.set_state("thinking")
        try:
            # Saluto/novità/scadenze/progetti: locale, immediato, anche a
            # provider giù o mentre altre chat/incarichi sono in corso.
            local = self.local_reply(
                text, seed=max(0, (len(conv.messages(tid)) - 1) // 2))
            if local:
                return self._finish_turn(tid, text, sanitize_conversational(local["content"]).text,
                    {"source": "locale", "local_intent": local["intent"],
                     "local_meta": local["meta"], "injection_scan": scan,
                     "background_jobs_human":
                         self.background_jobs_human()
                         if local["intent"] in ("news", "how_are_you") else []},
                    provider="locale", channel=channel)
            low = text.lower()
            # Comandi di sistema con dati reali, senza modello (come prima).
            if re.search(r"(come sta il computer|stato del (computer|pc|sistema)|cpu|ram|memoria del pc)", low):
                snap = system_snapshot(); reply = spoken_summary(snap)
                if snap["ram"]["percent"] >= 85:
                    reply += " Desidera che analizzi i processi responsabili?"
                self.memory.add(f"Andrea: {text}\nJARVIS: {reply}", "conversation")
                return self._finish_turn(tid, text, reply,
                    {"source": "system-monitor-reale", "snapshot": snap,
                     "injection_scan": scan}, provider="system-monitor", channel=channel)
            if low.startswith(("correzione:", "impara che", "impara:")):
                correction = re.sub(r"(?i)^(correzione:|impara che|impara:)\s*", "", text)
                learning = self.agents.learnings.capture_correction(correction)
                self.events.publish("learning.captured",
                                    {"id": learning.get("id")}, "core")
                return self._finish_turn(tid, text,
                    "Correzione registrata, signore: è proposta nell'Auto Learning "
                    "e diventerà regola operativa appena la approva. "
                    f"(id {learning['id']})",
                    {"source": "auto-learning", "learning": learning,
                     "injection_scan": scan}, provider="auto-learning", channel=channel)
            if low.startswith("ricorda che") or low.startswith("ricordati che"):
                saved = self.memory.add(text, "long_term", title="Preferenza dichiarata",
                                        source="user", confidence=1.0,
                                        created_by="andrea")
                return self._finish_turn(tid, text,
                    "Memorizzato, signore. Lo ricorderò anche dopo il riavvio.",
                    {"source": "memory", "memory": saved, "injection_scan": scan},
                    provider="memory", channel=channel)
            # Turno analizzato (euristica dichiarata) + incarichi background:
            # lettura istantanea, la conversazione non aspetta gli agenti.
            turn = analyze_turn(text, conv.messages(tid)[-7:-1])
            jobs = self.background_jobs()
            jobs_human = describe_background_jobs(jobs)
            if turn["flags"]["jobs_question"]:
                if jobs_human:
                    reply = ("Ecco a che punto sono gli incarichi in "
                             "background, signore: " + " ".join(jobs_human)
                             + " Possiamo continuare a parlare: non deve "
                               "aspettarli.")
                else:
                    reply = ("Al momento non ci sono incarichi in background "
                             "attivi, signore: nessun agente sta lavorando.")
                return self._finish_turn(tid, text, reply,
                    {"source": "stato-incarichi-reale", "background_jobs": jobs,
                     "background_jobs_human": jobs_human, "turn": turn,
                     "injection_scan": scan}, provider="orchestrator-status", channel=channel)
            if turn["flags"]["memory_question"]:
                # Trasparenza memoria: provenienza citabile o vuoto onesto,
                # mai un ricordo inventato dal modello.
                prior = " ".join(m["content"] for m in conv.messages(tid)[-5:-1])
                recall = self.memory.recall_with_provenance(
                    f"{text} {prior}"[:600], limit=3)
                self.events.publish("memory.recall",
                                    {"found": bool(recall.get("found"))}, "core")
                strong = [h for h in recall["memories"] if h.get("score", 0) >= 0.12]
                if strong:
                    reply = "Certo, glielo dico subito: " + "; ".join(
                        f"«{h['content'][:200]}» — {h['citation']}"
                        for h in strong[:2]) + "."
                else:
                    reply = ("Su questo non risulta nulla nella mia memoria, "
                             "signore: preferisco dirglielo piuttosto che "
                             "inventare un ricordo. Se me lo dice ora, lo "
                             "registro con la sua provenienza.")
                return self._finish_turn(tid, text, reply,
                    {"source": "memoria-provenienza", "recall": recall,
                     "background_jobs_human": jobs_human, "turn": turn,
                     "injection_scan": scan}, provider="memory", channel=channel)
            if turn["flags"]["correction"] and re.search(
                    r"(?i)\b(preferisco|d'ora in poi|sempre|mai più|voglio che)\b", text):
                # Correzione con preferenza stabile: proposta Auto Learning
                # (approvazione di Andrea), il filo prosegue col provider.
                try:
                    self.agents.learnings.capture_correction(text)
                except Exception:
                    pass
            from .router import PERSONA, classify
            # Modello piccolo per compiti semplici: classify -> task "fast"
            # per saluti/domande brevi, compiti pieni per il resto.
            task, _ = classify(text)
            if turn["flags"]["complex"] and task == "fast":
                task = "planning"  # richiesta multipla: mai modello piccolo
            # Cache risposte fattuali brevi (euristica dichiarata in conversation.py).
            hit = conv.cache_get(text, tid, project)
            if hit:
                conv.record_usage(cached=True)
                return self._finish_turn(tid, text, hit["content"],
                    {"source": "cache", "cached": True, "task": task,
                     "provider": hit["provider"], "model": hit["model"],
                     "memories_used": 0, "injection_scan": scan,
                     "context_stats": {"messages_used": 0, "summary_used": False,
                                       "memories_used": 0, "tokens_est": 0,
                                       "history_imported": imported, "cache_hit": True}},
                    provider="cache", model=hit["model"], channel=channel)
            # Budget giornaliero esaurito: degrado elegante locale, filo salvato.
            budget = conv.budget_status()
            if budget["exhausted"]:
                reply = conv.degraded_reply(tid, text, reason="budget",
                                            background_jobs=jobs)
                conv.record_usage(degraded=True)
                return self._finish_turn(tid, text, reply,
                    {"source": "locale-degradato", "degraded": True, "task": task,
                     "memories_used": 0, "injection_scan": scan,
                     "context_stats": {"messages_used": 0, "summary_used": bool(thread.get("summary")),
                                       "memories_used": 0, "tokens_est": 0,
                                       "history_imported": imported}},
                    provider="locale-degradato", channel=channel)
            # Compressione incrementale + contesto economico entro budget token.
            conv.maybe_summarize(tid)
            messages, stats = conv.build_context(tid, text, persona=PERSONA,
                                                 project=project,
                                                 background_jobs=jobs)
            stats["history_imported"] = imported
            out = self.providers.chat(messages, text, task)
            if out.get("ok") and (out.get("fallback_errors")
                                  or len(out.get("attempted") or []) > 1):
                self.events.publish("provider.failover",
                                    {"provider": out.get("provider"),
                                     "attempted": out.get("attempted")}, "core")
            elif not out.get("ok"):
                self.events.publish("provider.degraded",
                                    {"attempted": out.get("attempted")}, "core")
            conv.record_usage(stats["tokens_est"] + estimate_tokens(out.get("content", "")))
            if out.get("ok") and not sanitize_conversational(
                    out.get("content", ""), channel=channel).text.strip():
                out = {**out, "ok": False, "error": "risposta vuota o solo think"}
            if out.get("ok"):
                reply = out.get("content", "")
                self.memory.add(f"Andrea: {text}\nJARVIS: {reply}", "conversation")
                conv.cache_put(text, reply, tid, project,
                               provider=out.get("provider", ""), model=out.get("model", ""))
                out.setdefault("source", "cloud")
                out.update({"task": task, "memories_used": stats["memories_used"],
                            "background_jobs_human": jobs_human, "turn": turn,
                            "context_stats": stats, "injection_scan": scan})
                return self._finish_turn(tid, text, reply, out,
                                         provider=out.get("provider", ""),
                                         model=out.get("model", ""), channel=channel)
            # Provider irraggiungibile/quota: risposta locale onesta, thread intatto.
            reply = conv.degraded_reply(tid, text, reason="provider",
                                        background_jobs=jobs)
            return self._finish_turn(tid, text, reply,
                {"source": "locale-degradato", "degraded": True, "task": task,
                 "provider_error": out.get("error"), "fallback_errors": out.get("fallback_errors"),
                 "background_jobs_human": jobs_human, "turn": turn,
                 "memories_used": stats["memories_used"], "context_stats": stats,
                 "injection_scan": scan},
                provider="locale-degradato", channel=channel)
        finally:
            self._chat_finished()

    def chat_stream(self, text: str, history: list[dict] | None = None,
                    thread_id: str | None = None,
                    project: str | None = None,
                    channel: str = "text") -> Iterator[dict]:
        """Streaming sul router cloud, salvato nel thread prima del done.

        Canale voice/text propagato UI->API->core->router (deadline e
        sanitizzazione diversi). Verso fuori solo allowlist pubblica:
        provider/modello/attempted/fallback_errors restano interni.
        """
        text = (text or "").strip()
        channel = self._channel(channel)
        conv = self.conversation
        thread = conv.ensure_thread(thread_id, title_hint=text, project=project)
        tid, project = thread["id"], project or thread.get("project")
        imported = conv.seed_history(tid, history)
        if text:
            conv.add_message(tid, "user", text)
        local = self.local_reply(text, seed=max(0, (len(conv.messages(tid)) - 1) // 2)) if text else None
        if local:
            self._chat_started(); self.set_state("thinking")
            try:
                yield {"type": "thread", "thread_id": tid, "source": "locale",
                       "local_intent": local["intent"],
                       "context_stats": {"messages_used": 0,
                                         "summary_used": False,
                                         "memories_used": 0, "tokens_est": 0,
                                         "history_imported": imported},
                       "budget": conv.budget_status()}
                local_content=sanitize_conversational(local["content"], channel=channel).text
                conv.add_message(tid, "assistant", local_content,
                                 provider="locale")
                yield {"type": "delta", "content": local_content,
                       "thread_id": tid, "source": "locale",
                       "local_intent": local["intent"]}
                yield {"type": "done", "thread_id": tid, "source": "locale"}
            finally:
                self._chat_finished()
            return
        low=text.lower()
        if low.startswith(("ricorda che","ricordati che")):
            self.memory.add(text,"long_term",title="Preferenza dichiarata",source="user",confidence=1.0,created_by="andrea")
            reply="Memorizzato, signore. Lo ricorderò anche dopo il riavvio."
            yield {"type":"thread","thread_id":tid,"source":"memory"}
            conv.add_message(tid,"assistant",reply,provider="memory")
            yield {"type":"delta","content":reply,"thread_id":tid,"source":"memory"}
            yield {"type":"done","thread_id":tid,"source":"memory"}
            return
        if "parola codice" in low and ("qual" in low or "ricord" in low):
            recall=self.memory.recall_with_provenance(text,limit=3)
            strong=[h for h in recall["memories"] if h.get("score",0)>=0.05]
            reply=("Certo, signore: "+strong[0]["content"][:220]) if strong else "Su questo non risulta nulla nella mia memoria, signore."
            reply=sanitize_conversational(reply, channel=channel).text
            yield {"type":"thread","thread_id":tid,"source":"memory"}
            conv.add_message(tid,"assistant",reply,provider="memory")
            yield {"type":"delta","content":reply,"thread_id":tid,"source":"memory"}
            yield {"type":"done","thread_id":tid,"source":"memory"}
            return
        conv.maybe_summarize(tid)
        from .router import PERSONA, classify
        task, _ = classify(text) if text else ("conversation", None)
        turn = analyze_turn(text, conv.messages(tid)[-7:-1]) if text else {"flags": {}}
        if turn.get("flags", {}).get("complex") and task == "fast":
            task = "planning"
        jobs = self.background_jobs()
        messages, stats = conv.build_context(
            tid, text, persona=PERSONA, project=project, background_jobs=jobs)
        stats["history_imported"] = imported
        yield self._public_chat(
            {"type": "thread", "thread_id": tid, "context_stats": stats,
             "background_jobs_human": describe_background_jobs(jobs),
             "budget": conv.budget_status(), "source": "cloud",
             "task": task, "channel": channel})
        if not text:
            yield {"type": "error", "error": "Messaggio vuoto, signore.",
                   "thread_id": tid, "channel": channel}
            yield {"type": "done", "thread_id": tid, "degraded": True,
                   "channel": channel}
            return
        self._chat_started(); self.set_state("thinking")
        collected: list[str] = []
        saw_error = None
        stream_san = StreamingSanitizer(channel=channel)
        provider = model = ""
        saved = False

        def save_reply(reply: str, *, degraded: bool = False) -> None:
            nonlocal saved
            if saved:
                return
            conv.add_message(
                tid, "assistant", reply,
                provider="locale-degradato" if degraded else (provider or "cloud"),
                model=model)
            if degraded:
                conv.record_usage(degraded=True)
            else:
                conv.record_usage(stats["tokens_est"] + estimate_tokens(reply))
                self.memory.add(f"Andrea: {text}\nJARVIS: {reply}",
                                "conversation")
            saved = True

        try:
            try:
                for chunk in self.providers.chat_stream(
                        messages, text, task, channel=channel):
                    ctype = chunk.get("type")
                    if ctype == "delta":
                        provider = chunk.get("provider", provider)
                        model = chunk.get("model", model)
                        clean = stream_san.feed(chunk.get("content", ""))
                        if not clean:
                            continue
                        collected.append(clean)
                        yield self._public_chat(
                            {"type": "delta", "content": clean,
                             "thread_id": tid, "source": "cloud",
                             "task": task, "channel": channel})
                    elif ctype == "done":
                        provider = chunk.get("provider", provider)
                        model = chunk.get("model", model)
                        tail = stream_san.flush()
                        if tail:
                            collected.append(tail)
                            yield self._public_chat(
                                {"type": "delta", "content": tail,
                                 "thread_id": tid, "source": "cloud",
                                 "task": task, "channel": channel})
                        break
                    elif ctype == "error":
                        saw_error = chunk
                        break
                    # Altri tipi (route/selection/...): interni, mai fuori.
            except Exception as exc:  # stream rotto: parziale o degrado
                saw_error = {"type": "error", "error": str(exc)}
            reply = "".join(collected).strip()
            if reply:
                # Done SOLO dopo il salvataggio; errore dopo contenuto =
                # done parziale, mai un secondo provider che ripete.
                save_reply("".join(collected))
                yield self._public_chat(
                    {"type": "done", "thread_id": tid, "source": "cloud",
                     "task": task, "channel": channel,
                     **({"partial": True} if saw_error else {})})
            else:
                # Vuoto o solo <think>: degrado onesto salvato, poi done.
                reply = sanitize_conversational(
                    conv.degraded_reply(tid, text, reason="provider",
                                        background_jobs=jobs),
                    channel=channel).text
                save_reply(reply, degraded=True)
                yield self._public_chat(
                    {"type": "delta", "content": reply, "thread_id": tid,
                     "source": "locale-degradato", "degraded": True,
                     "task": task, "channel": channel})
                yield self._public_chat(
                    {"type": "done", "thread_id": tid,
                     "source": "locale-degradato", "degraded": True,
                     "task": task, "channel": channel})
        finally:
            # Disconnessione/barge-in a metà stream: il parziale già
            # emesso resta nel thread, niente done inventato.
            if collected and not saved:
                try:
                    save_reply("".join(collected))
                except Exception:
                    pass
            self._chat_finished()
