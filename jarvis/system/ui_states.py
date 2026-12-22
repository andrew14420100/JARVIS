"""Stati del sistema per la UI: i 20 stati di specifica, da eventi reali.

Catalogo esatto (ordine di specifica): BOOT IDLE WAKE LISTENING
UNDERSTANDING THINKING RESEARCHING PLANNING EXECUTING MULTITASKING
SPEAKING INTERRUPTED CONFIRMATION SUCCESS WARNING ERROR RECONNECTING
OFFLINE SLEEP SHUTDOWN.

Ogni stato nasce da un fatto verificabile — stato del core, incarichi in
background, eventi dell'EventBus/orchestratore, avvisi in attesa, salute
dei provider, chiamata attiva, non-disturbare, avvio/spegnimento.
`derive_ui_state` è una funzione pura su uno snapshot: il core raccoglie
i dati reali, qui si decide solo la priorità. I vecchi nomi interni
(DELEGATING, SEARCHING, WAITING_CONFIRMATION, DEGRADED, ...) restano
come alias di compatibilità in `LEGACY_STATE_ALIASES`, mai esposti come
stato principale.
"""
from __future__ import annotations

import time
from typing import Any

SPEC_STATES: tuple[str, ...] = (
    "BOOT", "IDLE", "WAKE", "LISTENING", "UNDERSTANDING", "THINKING",
    "RESEARCHING", "PLANNING", "EXECUTING", "MULTITASKING", "SPEAKING",
    "INTERRUPTED", "CONFIRMATION", "SUCCESS", "WARNING", "ERROR",
    "RECONNECTING", "OFFLINE", "SLEEP", "SHUTDOWN",
)

# (id, etichetta italiana, descrizione, sorgenti reali)
_CATALOG: tuple[tuple[str, str, str, tuple[str, ...]], ...] = (
    ("BOOT", "Avvio", "Avvio del sistema in corso.",
     ("core.state=boot/starting", "uptime breve senza attività",
      "system.boot")),
    ("IDLE", "In attesa", "Nessun lavoro in corso, pronto ad ascoltare.",
     ("core.state=idle", "nessun incarico attivo")),
    ("WAKE", "Richiamato", "Wake word rilevata, in attesa del comando.",
     ("voice.wake", "wake.detected")),
    ("LISTENING", "In ascolto", "Microfono aperto, sta ascoltando Andrea.",
     ("core.state=listening", "mic.toggle")),
    ("UNDERSTANDING", "Comprensione",
     "Trascrizione/interpretazione della richiesta.",
     ("voice.transcribing", "chat.received", "core.state=understanding")),
    ("THINKING", "Sta pensando", "Elaborazione di una risposta in conversazione.",
     ("core.state=thinking", "chat attive")),
    ("RESEARCHING", "Ricerca", "Ricerca sul web o consultazione di fonti/memoria.",
     ("tool.started web_search/web_fetch/memory_search", "memory.recall")),
    ("PLANNING", "Pianificazione", "Preparazione o revisione del piano di un incarico.",
     ("run.planning", "plan.created", "replan.*")),
    ("EXECUTING", "Esecuzione",
     "Un agente lavora: delega, strumenti, verifica, coda, chiamata.",
     ("node.started", "delegation", "verification.*", "run queued/working",
      "telephony.call.*", "memory.learned")),
    ("MULTITASKING", "Multitasking",
     "Conversazione in corso mentre gli agenti lavorano in background.",
     ("chat attiva + incarico working",)),
    ("SPEAKING", "Sta parlando", "Sintesi vocale in uscita.",
     ("core.state=speaking",)),
    ("INTERRUPTED", "Interrotto",
     "Parola o lavoro interrotti (barge-in, annullamento, sospensione).",
     ("voice.barge_in", "chat.interrupted", "run.interrupted/cancelled")),
    ("CONFIRMATION", "Attesa approvazione",
     "Serve una decisione di Andrea per proseguire.",
     ("authorization.required", "run awaiting_confirmation",
      "avviso requires_approval")),
    ("SUCCESS", "Completato", "Incarico o passaggio completato con verifica.",
     ("run.completed", "verification.finished passed", "delivery.*")),
    ("WARNING", "Attenzione", "Avviso importante o scadenza critica da segnalare.",
     ("proactive.notice priorità alta", "avviso deadline/anomaly",
      "budget esaurito")),
    ("ERROR", "Errore", "Un incarico o un passaggio è fallito di recente.",
     ("run.failed", "run.planning_failed", "replan.failed")),
    ("RECONNECTING", "Riconnessione",
     "Provider/servizio non disponibile: nuovo tentativo o failover in corso.",
     ("run.retry_wait", "provider.failover/degraded", "provider in cooldown")),
    ("OFFLINE", "Offline", "Nessun servizio esterno né modello locale configurato.",
     ("nessun provider configurato", "nessun modello locale")),
    ("SLEEP", "Riposo", "Non disturbare attivo: nessuna iniziativa proattiva.",
     ("do_not_disturb", "core.state=sleep")),
    ("SHUTDOWN", "Spegnimento", "Spegnimento del sistema in corso.",
     ("core.state=shutdown/stopping", "system.shutdown")),
)
assert tuple(sid for sid, *_ in _CATALOG) == SPEC_STATES

UI_STATE_CATALOG: list[dict[str, Any]] = [
    {"state": sid, "label": label, "description": desc, "sources": list(src)}
    for sid, label, desc, src in _CATALOG
]
UI_STATES: tuple[str, ...] = SPEC_STATES
_LABELS = {sid: label for sid, label, *_ in _CATALOG}

# Compatibilità: nomi interni precedenti -> stato di specifica.
LEGACY_STATE_ALIASES: dict[str, str] = {
    "AUTHENTICATING": "CONFIRMATION", "WAKE_DETECTED": "WAKE",
    "TRANSCRIBING": "UNDERSTANDING", "ROUTING": "UNDERSTANDING",
    "STREAMING": "THINKING", "DELEGATING": "EXECUTING",
    "TOOL_USE": "EXECUTING", "SEARCHING": "RESEARCHING",
    "VERIFYING": "EXECUTING", "WAITING_CONFIRMATION": "CONFIRMATION",
    "AWAITING_CONFIRMATION": "CONFIRMATION", "RETRYING": "RECONNECTING",
    "QUEUED": "EXECUTING", "LEARNING": "EXECUTING",
    "MEMORY_RECALL": "RESEARCHING", "CALLING": "EXECUTING",
    "ALERT": "WARNING", "DEGRADED": "RECONNECTING",
    "COMPLETED": "SUCCESS",
}


def normalize_ui_state(state: str | None) -> str | None:
    """Nome (anche legacy) -> stato di specifica, o None se sconosciuto."""
    name = str(state or "").strip().upper()
    if name in SPEC_STATES:
        return name
    return LEGACY_STATE_ALIASES.get(name)


# Eventi transitori: guidano lo stato solo se recenti (secondi).
TRANSIENT_WINDOW_SECONDS = 180.0
ERROR_WINDOW_SECONDS = 120.0
SUCCESS_WINDOW_SECONDS = 120.0

_TOOL_STATES = {"web_search": "RESEARCHING", "web_fetch": "RESEARCHING",
                "memory_search": "RESEARCHING"}
_EVENT_STATES = {
    "system.boot": "BOOT", "core.boot": "BOOT", "system.started": "BOOT",
    "voice.wake": "WAKE", "wake.detected": "WAKE", "wake_word.detected": "WAKE",
    "voice.transcribing": "UNDERSTANDING", "chat.received": "UNDERSTANDING",
    "run.planning": "PLANNING", "plan.created": "PLANNING",
    "replan.requested": "PLANNING", "replan.created": "PLANNING",
    "delegation": "EXECUTING", "node.assigned": "EXECUTING",
    "node.started": "EXECUTING", "step.started": "EXECUTING",
    "step.working": "EXECUTING", "orchestrator.step_working": "EXECUTING",
    "run.started": "EXECUTING", "run.parallel_wave": "EXECUTING",
    "agent.task.started": "EXECUTING",
    "verification.started": "EXECUTING",
    "authorization.required": "CONFIRMATION",
    "run.retry_wait": "RECONNECTING", "provider.failover": "RECONNECTING",
    "provider.degraded": "RECONNECTING", "provider.reconnecting": "RECONNECTING",
    "run.queued": "EXECUTING",
    "memory.learned": "EXECUTING", "learning.captured": "EXECUTING",
    "memory.recall": "RESEARCHING",
    "run.completed": "SUCCESS", "agent.task.completed": "SUCCESS",
    "delivery.completed": "SUCCESS", "run.delivered": "SUCCESS",
    "voice.barge_in": "INTERRUPTED", "chat.interrupted": "INTERRUPTED",
    "run.interrupted": "INTERRUPTED", "run.cancelled": "INTERRUPTED",
    "speech.interrupted": "INTERRUPTED",
    "run.failed": "ERROR", "run.planning_failed": "ERROR",
    "replan.failed": "ERROR", "node.failed": "ERROR", "step.failed": "ERROR",
    "conflict.raised": "WARNING",
    "system.shutdown": "SHUTDOWN", "core.shutdown": "SHUTDOWN",
    "system.sleep": "SLEEP",
}
_CORE_STATES = {"boot": "BOOT", "starting": "BOOT", "idle": "IDLE",
                "wake": "WAKE", "listening": "LISTENING",
                "understanding": "UNDERSTANDING", "transcribing": "UNDERSTANDING",
                "thinking": "THINKING", "researching": "RESEARCHING",
                "speaking": "SPEAKING", "executing": "EXECUTING",
                "learning": "EXECUTING", "error": "ERROR",
                "planning": "PLANNING", "interrupted": "INTERRUPTED",
                "confirmation": "CONFIRMATION", "success": "SUCCESS",
                "warning": "WARNING", "reconnecting": "RECONNECTING",
                "offline": "OFFLINE", "sleep": "SLEEP",
                "shutdown": "SHUTDOWN", "stopping": "SHUTDOWN"}


def event_to_ui_state(event: dict | None) -> str | None:
    """Evento reale (EventBus/orchestratore) -> stato UI, o None se neutro."""
    if not isinstance(event, dict):
        return None
    kind = str(event.get("type") or event.get("event") or "").strip()
    payload = event.get("payload") if isinstance(event.get("payload"), dict) else {}
    merged = {**payload, **{k: v for k, v in event.items() if k != "payload"}}
    if kind == "core.state":
        return _CORE_STATES.get(str(merged.get("state") or "").lower())
    if kind == "mic.toggle":
        return "LISTENING" if merged.get("enabled") else None
    if kind in ("tool.started", "tool.finished"):
        return _TOOL_STATES.get(str(merged.get("tool") or ""), "EXECUTING")
    if kind == "verification.finished":
        return "SUCCESS" if merged.get("passed", True) else "WARNING"
    if kind == "proactive.notice":
        if merged.get("requires_approval"):
            return "CONFIRMATION"
        if int(merged.get("priority") or 0) >= 3 or \
                merged.get("kind") in ("deadline", "anomaly", "work_failed"):
            return "WARNING"
        return None
    if kind.startswith("telephony.call"):
        return None if kind.endswith(("ended", "failed")) else "EXECUTING"
    if kind in _EVENT_STATES:
        return _EVENT_STATES[kind]
    # Varianti con prefisso (orchestrator.run.failed, agent.step_working).
    tail = ".".join(kind.rsplit(".", 2)[-2:]) if "." in kind else kind
    return _EVENT_STATES.get(tail)


def derive_ui_state(snapshot: dict | None = None,
                    *, now: float | None = None) -> dict[str, Any]:
    """Stato UI principale + tutti gli stati attivi, da snapshot reale.

    Snapshot (tutti opzionali): core_state, active_chats, speaking,
    listening, understanding, wake_detected, interrupted, booting,
    shutting_down, do_not_disturb, background_jobs [{status}],
    events [{type,ts,payload}],
    notices [{status,requires_approval,priority,kind}],
    providers [{configured,enabled,state,in_cooldown}], local_models (bool),
    budget_exhausted, telephony_active.
    """
    snap = dict(snapshot or {})
    now = float(now if now is not None else time.time())
    active: dict[str, str] = {}  # stato -> motivo umano

    def mark(state: str, reason: str) -> None:
        active.setdefault(state, reason)

    jobs = [j for j in (snap.get("background_jobs") or []) if isinstance(j, dict)]
    statuses = [str(j.get("status") or "") for j in jobs]
    working = any(s in ("working", "running") for s in statuses)
    if any(s == "awaiting_confirmation" for s in statuses):
        mark("CONFIRMATION", "Un incarico attende la sua approvazione.")
    if any(s in ("retry_wait", "suspended") for s in statuses):
        mark("RECONNECTING", "Un incarico riprova tra poco.")
    if any(s in ("interrupted", "cancelled") for s in statuses):
        mark("INTERRUPTED", "Un incarico è stato interrotto.")
    if working:
        mark("EXECUTING", "Agenti al lavoro in background.")
    if any(s in ("queued", "pending") for s in statuses):
        mark("EXECUTING", "Incarichi in coda, in attesa di partire.")

    notices = [n for n in (snap.get("notices") or []) if isinstance(n, dict)
               and n.get("status") != "completed"]
    if any(n.get("requires_approval")
           or n.get("status") == "awaiting_confirmation" for n in notices):
        mark("CONFIRMATION", "Un avviso attende la sua approvazione.")
    if any(int(n.get("priority") or 0) >= 3
           or n.get("kind") in ("deadline", "anomaly", "work_failed")
           for n in notices):
        mark("WARNING", "Avviso importante da segnalarle.")

    if snap.get("telephony_active"):
        mark("EXECUTING", "Chiamata telefonica in corso.")
    if snap.get("do_not_disturb"):
        mark("SLEEP", "Non disturbare attivo.")
    if snap.get("booting"):
        mark("BOOT", "Avvio del sistema in corso.")
    if snap.get("shutting_down"):
        mark("SHUTDOWN", "Spegnimento in corso.")
    if snap.get("interrupted"):
        mark("INTERRUPTED", "Interrotto, signore: la ascolto.")

    core_state = str(snap.get("core_state") or "idle").lower()
    foreground = None
    if snap.get("speaking") or core_state == "speaking":
        foreground = "SPEAKING"
    elif snap.get("wake_detected") or core_state == "wake":
        foreground = "WAKE"
    elif snap.get("listening") or core_state == "listening":
        foreground = "LISTENING"
    elif snap.get("understanding") or core_state in ("understanding",
                                                      "transcribing"):
        foreground = "UNDERSTANDING"
    elif int(snap.get("active_chats") or 0) > 0 or core_state == "thinking":
        foreground = "THINKING"
    if foreground:
        mark(foreground, {"SPEAKING": "Sto parlando con Lei.",
                          "WAKE": "Eccomi, signore.",
                          "LISTENING": "La sto ascoltando.",
                          "UNDERSTANDING": "Sto capendo la richiesta.",
                          "THINKING": "Sto elaborando la risposta."}[foreground])
        if working:
            mark("MULTITASKING",
                 "Conversazione in corso mentre gli agenti lavorano.")

    # Eventi recenti: il più recente guida lo stato transitorio.
    events = [e for e in (snap.get("events") or []) if isinstance(e, dict)]
    events.sort(key=lambda e: float(e.get("ts") or 0))
    transient: str | None = None
    for ev in events:
        state = event_to_ui_state(ev)
        if not state:
            continue
        age = now - float(ev.get("ts") or now)
        window = (ERROR_WINDOW_SECONDS if state == "ERROR"
                  else SUCCESS_WINDOW_SECONDS if state == "SUCCESS"
                  else TRANSIENT_WINDOW_SECONDS)
        if age <= window:
            mark(state, f"Evento recente: {ev.get('type')}.")
            transient = state
    if core_state in _CORE_STATES and core_state != "idle":
        mapped = _CORE_STATES[core_state]
        mark(mapped, f"Stato del sistema: {core_state}.")
        transient = transient or mapped

    providers = [p for p in (snap.get("providers") or []) if isinstance(p, dict)]
    configured = [p for p in providers if p.get("configured") and p.get("enabled")]
    ready = [p for p in configured
             if p.get("state") in ("ready", "degraded") and not p.get("in_cooldown")]
    local = bool(snap.get("local_models"))
    if snap.get("budget_exhausted"):
        mark("WARNING", "Budget esaurito: risposte locali operative.")
        mark("RECONNECTING", "Elaborazione completa in pausa, riprovo.")
    elif "providers" in snap and not configured and not local:
        mark("OFFLINE", "Nessun servizio esterno né modello locale: rispondo in locale.")
    elif configured and not ready and not local:
        mark("RECONNECTING", "Servizi esterni non disponibili: rispondo in locale.")

    if not active:
        mark("IDLE", "Pronto, in attesa.")

    def pick(*states: str) -> str | None:
        return next((s for s in states if s in active), None)

    main = (pick("SHUTDOWN", "CONFIRMATION", "INTERRUPTED", "WARNING",
                 "MULTITASKING")
            or foreground
            or pick("ERROR", "BOOT")
            or (transient if transient in active else None)
            or pick("EXECUTING", "RECONNECTING", "OFFLINE", "SLEEP")
            or "IDLE")
    return {
        "state": main,
        "label": _LABELS[main],
        "reason": active.get(main, ""),
        "active_states": [{"state": s, "label": _LABELS[s], "reason": r}
                          for s, r in active.items()],
        "foreground": foreground,
        "background": {"active_jobs": len(jobs), "working": working,
                       "awaiting_confirmation":
                           statuses.count("awaiting_confirmation")},
        "generated_at": now,
        "method": "derivato da eventi e stato reali, nessuna animazione inventata",
    }
