"""Risposte locali semplici di JARVIS: saluto, novità, scadenze, progetti.

Queste risposte NON chiamano nessun provider: funzionano anche con tutti i
provider irraggiungibili e non devono mai contenere messaggi tecnici
(quota, cooldown, budget, nomi di provider). Usano solo dati reali locali
forniti dal chiamante in uno snapshot (briefing/avvisi, attività/scadenze,
progetti, incarichi in background); se i dati mancano lo dicono, senza
inventare nulla.

Personalità: Lei costante, «signore» al massimo una volta per risposta e
varianti ruotate in modo deterministico (seed = turno del thread), così il
saluto non è una formula ripetuta identica a ogni scambio.
"""
from __future__ import annotations

import re
import unicodedata
from datetime import datetime
from typing import Any

# Parole che non devono mai comparire in una risposta locale ad Andrea.
TECHNICAL_WORDS = ("quota", "cooldown", "provider", "budget", "token",
                   "mezzanotte utc", "429", "api key", "fallback")

_WEEKDAYS = ("lunedì", "martedì", "mercoledì", "giovedì", "venerdì",
             "sabato", "domenica")
_MONTHS = ("gennaio", "febbraio", "marzo", "aprile", "maggio", "giugno",
           "luglio", "agosto", "settembre", "ottobre", "novembre", "dicembre")

# Una richiesta composta non è mai un saluto/domanda semplice da dirottare.
_COMPLEX = re.compile(
    r"\b(poi|inoltre|e anche|infine|dopo di che|inoltre|però|pero|ma anche)\b|;")


def _norm(text: str) -> str:
    t = unicodedata.normalize("NFKD", (text or "").strip().lower())
    t = "".join(c for c in t if not unicodedata.combining(c))
    t = re.sub(r"[^a-z0-9' ]+", " ", t)
    return re.sub(r"\s+", " ", t).strip()


_PATTERNS: list[tuple[str, re.Pattern]] = [
    ("wake", re.compile(
        r"^(ehi |hey |ciao )?jarvis( ci sei| mi senti| sei sveglio|"
        r" sei attivo| sei online| rispondi)?$|"
        r"^(ci sei|mi senti|sei sveglio|sei attivo|sei online)( jarvis)?$")),
    ("farewell", re.compile(
        r"^(buonanotte|a dopo|a presto|ci sentiamo dopo|"
        r"per ora basta|basta cosi)( jarvis)?$")),
    ("greeting", re.compile(
        r"^(ciao|salve|buongiorno|buonasera|buon pomeriggio)"
        r"( jarvis| andrea)?$|"
        r"^(buongiorno|buonasera) signore$")),
    ("how_are_you", re.compile(
        r"^(come stai|come va|tutto bene|come ti senti)( jarvis| oggi)?$")),
    ("thanks", re.compile(
        r"^(grazie|grazie mille|perfetto grazie|ottimo grazie|"
        r"grazie jarvis|molto bene grazie)$")),
    ("identity", re.compile(
        r"^(chi sei|come ti chiami|che cosa sei|cosa sei)( jarvis)?$")),
    ("capabilities", re.compile(
        r"^(aiuto|help|cosa sai fare|cosa puoi fare|che cosa sai fare|"
        r"come funzioni|a cosa servi)( jarvis)?$")),
    ("time", re.compile(
        r"^(che ore sono|che ora e|dimmi l'ora|che ore hai|"
        r"mi dici l'ora)( jarvis)?$")),
    ("date", re.compile(
        r"^(che giorno e oggi|che giorno e|che data e oggi|che data e|"
        r"quanti ne abbiamo( oggi)?|che giorno della settimana e)( jarvis)?$")),
    ("news", re.compile(
        r"^(novita|ci sono novita|qualche novita|hai novita|aggiornamenti|"
        r"ci sono aggiornamenti|dammi il briefing|briefing|"
        r"riepilogo della giornata|come va la giornata|"
        r"cosa c'e di nuovo|che novita ci sono|novita di oggi)( jarvis)?$")),
    ("deadlines", re.compile(
        r"^(scadenze|quali scadenze ho|che scadenze ho|prossime scadenze|"
        r"scadenze di oggi|cosa scade oggi|cosa scade|"
        r"ho scadenze( oggi)?|dimmi le scadenze)( jarvis)?$")),
    ("projects", re.compile(
        r"^(progetti|come vanno i progetti|stato dei progetti|"
        r"a che punto sono i progetti|i miei progetti|"
        r"dimmi dei progetti|aggiornamento progetti)( jarvis)?$")),
]

LOCAL_INTENTS = tuple(name for name, _ in _PATTERNS)


def classify_local_intent(text: str) -> str | None:
    """Intento semplice e inequivocabile, oppure None (va al modello).

    Solo frasi brevi e interamente riconoscibili: «Ciao, poi controlla il
    sito» non è un saluto da chiudere in locale, è una richiesta vera.
    """
    norm = _norm(text)
    if not norm:
        return None
    # frasi naturali brevi con intento inequivocabile
    if len(norm.split()) <= 12 and not _COMPLEX.search(norm):
        if "come sta andando" in norm or "come sta andando" in norm:
            return "how_are_you"
        if "novita" in norm or "che cosa abbiamo oggi" in norm \
                or "cosa abbiamo oggi" in norm:
            return "news"
        if norm.startswith("grazie"):
            return "thanks"
    if len(norm.split()) > 7 or _COMPLEX.search(norm):
        return None
    for name, pattern in _PATTERNS:
        if pattern.match(norm):
            return name
    return None


def _pick(variants: tuple[str, ...], seed: int) -> str:
    return variants[abs(int(seed or 0)) % len(variants)]


def _fmt_due(ts: float | None, *, with_time: bool = True) -> str:
    if not ts:
        return "senza data"
    dt = datetime.fromtimestamp(float(ts))
    base = f"{dt.day:02d}/{dt.month:02d}/{dt.year}"
    return base + (f" alle {dt.hour:02d}:{dt.minute:02d}" if with_time else "")


def _task_lines(tasks: list[dict], label: str, limit: int = 5) -> list[str]:
    return [f"- {label}: {t.get('title', 'attività senza titolo')} "
            f"({_fmt_due(t.get('due'))})" for t in tasks[:limit]]


def _news_reply(snap: dict) -> tuple[str, list[str]]:
    sources: list[str] = []
    lines: list[str] = []
    notices = [n for n in (snap.get("notices") or [])
               if isinstance(n, dict) and n.get("status") != "completed"
               and not re.search(r"(?i)disco|filesystem|/opt/|provider|quota|container|log",
                                 f"{n.get('title','')} {n.get('body','')}")]
    approvals = [n for n in notices if n.get("requires_approval")
                 or n.get("status") == "awaiting_confirmation"]
    for n in (approvals + [n for n in notices if n not in approvals])[:4]:
        title = str(n.get("title") or "").strip()
        if not title:
            continue
        body = str(n.get("body") or "").strip()
        suffix = " — serve la sua approvazione" if n in approvals else ""
        lines.append(f"- {title}{suffix}"
                     + (f": {body[:160]}" if body and body.lower() not in title.lower() else ""))
    if notices:
        sources.append("avvisi locali")
    tasks = snap.get("tasks") or {}
    overdue = tasks.get("overdue") or []
    today = tasks.get("due_today") or []
    lines += _task_lines(overdue, "Scaduta")
    lines += _task_lines(today, "Scade oggi")
    if overdue or today:
        sources.append("scadenze locali")
    jobs = [j for j in (snap.get("jobs_human") or []) if j]
    if jobs:
        lines.append("- Incarichi in corso: " + " ".join(jobs[:3]))
        sources.append("incarichi in background")
    now = float(snap.get("now") or 0)
    for p in (snap.get("projects") or [])[:6]:
        if not isinstance(p, dict):
            continue
        ptasks = p.get("tasks") or {}
        next_due = p.get("next_due")
        if ptasks.get("overdue") or (next_due and now and next_due - now <= 48 * 3600):
            lines.append(
                f"- Progetto {p.get('project')}: {ptasks.get('open', 0)} attività "
                f"aperte, {ptasks.get('overdue', 0)} scadute"
                + (f", prossima scadenza {_fmt_due(next_due)}" if next_due else ""))
            if "progetti locali" not in sources:
                sources.append("progetti locali")
    briefing = str(snap.get("briefing_text") or "").strip()
    briefing_at = snap.get("briefing_at")
    if not lines and briefing and briefing_at and now \
            and now - float(briefing_at) <= 24 * 3600:
        excerpt = " ".join(briefing.split())[:400]
        lines.append(f"- Ultimo briefing: {excerpt}")
        sources.append("briefing locale")
    if not lines:
        return ("Nessuna novità da segnalarle, signore: nei dati locali non "
                "risultano avvisi in attesa, scadenze urgenti o incarichi "
                "in corso. Se desidera, posso controllare un progetto in "
                "particolare."), ["avvisi locali", "scadenze locali",
                                   "incarichi in background"]
    return ("Ecco le novità, signore:\n" + "\n".join(lines[:10])
            + "\nPossiamo parlarne mentre il resto procede."), sources


def _deadlines_reply(snap: dict) -> tuple[str, list[str]]:
    tasks = snap.get("tasks") or {}
    overdue = tasks.get("overdue") or []
    today = tasks.get("due_today") or []
    upcoming = sorted(tasks.get("upcoming") or [],
                      key=lambda t: t.get("due") or 0)
    lines = (_task_lines(overdue, "Scaduta") + _task_lines(today, "Scade oggi")
             + _task_lines(upcoming, "In arrivo"))
    if not lines:
        return ("Nessuna scadenza registrata, signore: non risultano attività "
                "scadute, in scadenza oggi o in arrivo nei dati locali."), \
            ["scadenze locali"]
    return ("Ecco le sue scadenze, signore:\n" + "\n".join(lines[:10])), \
        ["scadenze locali"]


def _projects_reply(snap: dict) -> tuple[str, list[str]]:
    projects = [p for p in (snap.get("projects") or []) if isinstance(p, dict)]
    if projects:
        lines = []
        for p in projects[:8]:
            ptasks = p.get("tasks") or {}
            line = (f"- {p.get('project')}: {ptasks.get('open', 0)} attività "
                    f"aperte, {ptasks.get('done', 0)} completate")
            if ptasks.get("overdue"):
                line += f", {ptasks['overdue']} scadute"
            if p.get("next_due"):
                line += f"; prossima scadenza {_fmt_due(p['next_due'])}"
            if p.get("pending_deliveries"):
                line += f"; {p['pending_deliveries']} consegne da approvare"
            lines.append(line)
        return ("Ecco i suoi progetti, signore:\n" + "\n".join(lines)), \
            ["progetti locali"]
    known = [str(k) for k in (snap.get("known_projects") or []) if k]
    if known:
        return ("I progetti che conosco sono: " + ", ".join(known[:8])
                + ". Nel workspace non risultano ancora attività registrate "
                  "per seguirne l'avanzamento: appena ne aggiungiamo, "
                  "glielo riporto da qui, signore."), ["memoria progetti"]
    return ("Non risultano progetti registrati, signore: né nel workspace né "
            "in memoria. Me ne indichi uno e lo registro subito."), \
        ["progetti locali", "memoria progetti"]


def build_local_reply(intent: str, snapshot: dict | None = None,
                      *, seed: int = 0) -> tuple[str, dict[str, Any]]:
    """Risposta locale per un intento classificato. Ritorna (testo, meta)."""
    snap = dict(snapshot or {})
    now = float(snap.get("now") or datetime.now().timestamp())
    snap.setdefault("now", now)
    dt = datetime.fromtimestamp(now)
    sources: list[str] = []
    if intent == "wake":
        text = _pick(("Eccomi, signore.",
                      "Eccomi. Sono in ascolto, mi dica.",
                      "Sono qui, signore. Di cosa ha bisogno?"), seed)
    elif intent == "greeting":
        saluto = ("Buongiorno" if 5 <= dt.hour < 13
                  else "Buon pomeriggio" if dt.hour < 18 else "Buonasera")
        text = _pick((f"{saluto}, signore. Mi dica pure.",
                      f"{saluto}. Eccomi, sono in ascolto.",
                      f"{saluto}, signore. Da dove cominciamo?"), seed)
    elif intent == "farewell":
        text = _pick(("A dopo, signore. Resto operativo qui.",
                      "Va bene, signore: resto in ascolto se le serve altro.",
                      "Buonanotte, signore. Veglio io sul resto."
                      if dt.hour >= 21 or dt.hour < 5 else
                      "A presto, signore. Resto operativo qui."), seed)
    elif intent == "how_are_you":
        jobs = [j for j in (snap.get("jobs_human") or []) if j]
        text = "Operativo, signore, grazie."
        text += (f" In background: {' '.join(jobs[:2])}" if jobs
                 else " Nessun incarico in corso al momento.")
        sources = ["incarichi in background"] if jobs else []
    elif intent == "thanks":
        text = _pick(("Prego, signore. Resto a disposizione.",
                      "È un piacere. Mi dica se serve altro.",
                      "Prego. Sono qui per il prossimo punto."), seed)
    elif intent == "identity":
        text = ("Sono JARVIS, il suo assistente personale, signore: la aiuto "
                "con progetti, memoria, scadenze e incarichi, anche mentre "
                "altri agenti lavorano in background.")
    elif intent == "capabilities":
        text = ("Posso seguirla su progetti e scadenze, ricordare ciò che mi "
                "dice, preparare briefing, delegare incarichi agli agenti e "
                "riferirle lo stato del lavoro in corso, signore. Mi dica "
                "pure da cosa vuole cominciare: «novità» è un buon inizio.")
    elif intent == "time":
        text = f"Sono le {dt.hour:02d}:{dt.minute:02d}, signore."
        sources = ["orologio locale"]
    elif intent == "date":
        text = (f"Oggi è {_WEEKDAYS[dt.weekday()]} {dt.day} "
                f"{_MONTHS[dt.month - 1]} {dt.year}, signore.")
        sources = ["orologio locale"]
    elif intent == "news":
        text, sources = _news_reply(snap)
    elif intent == "deadlines":
        text, sources = _deadlines_reply(snap)
    elif intent == "projects":
        text, sources = _projects_reply(snap)
    else:
        raise ValueError(f"intento locale sconosciuto: {intent}")
    # «signore» al massimo una volta: le righe dati possono contenerlo
    parts = re.split(r"(?i)(signore)", text)
    seen = 0; out = []
    for part in parts:
        if part.lower() == "signore":
            seen += 1
            out.append(part if seen == 1 else "")
        else:
            out.append(part)
    text = re.sub(r"\s+([,.:])", r"\1", "".join(out))
    return text, {"intent": intent, "sources": sources,
                  "method": "risposta locale da dati reali, nessun provider"}
