"""Flussi funzionali delle sezioni JARVIS (modulo B).

Le 21 sezioni non sono più CRUD generico scollegato: qui vivono le logiche
reali che consumano scadenze, importi, meta e code esistenti.

- Automazioni -> scheduler: trigger (intervallo/giornaliero/una-tantum/manuale)
  e azioni eseguite davvero (notifica, attività, record, coda, briefing,
  comunicazione in coda). Ogni esecuzione è registrata nel meta del record.
- Calendario -> promemoria dispatchati una sola volta; Attività overdue.
- Finanze -> aggregazioni per categoria/mese, budget con alert 80%/100%.
- Documenti -> upload testo/base64, estrazione txt/md/csv/json (+pdf se una
  libreria PDF è installata, altrimenti stato onesto), ricerca nel testo.
- Progetti -> aggregazione trasversale; Ufficio -> briefing da dati reali.
- Consegne -> approvabili con artefatti e storico; Comunicazioni -> coda con
  approvazione e invio tramite adapter (mai "inviata" senza ok dell'adapter).
- Contatti/Note -> ricerca mirata.

Dipendenze iniettate (duck-typing, niente cicli): ``workspace`` obbligatorio,
``queue`` (TaskQueue), ``notify(title, body, priority)``, ``adapters``
(AdapterRegistry). Senza notify/queue le notifiche finiscono nel risultato
del tick, dichiarate, non simulate come consegnate.
"""
from __future__ import annotations

import base64
import binascii
import csv
import hashlib
import io
import json
import re
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

DONE_STATUSES = ("completata", "chiusa", "fatta", "done")
MAX_DOC_BYTES = 8 * 1024 * 1024
MAX_EXTRACT_CHARS = 200_000
TEXT_EXTS = {".txt", ".md", ".markdown", ".csv", ".json", ".log", ".tsv"}
AUTOMATION_ACTIONS = ("notify", "create_task", "create_item", "enqueue",
                      "briefing", "queue_communication")
DELIVERY_ACTIONS = {"approve": "approvata", "reject": "rifiutata",
                    "request_changes": "modifiche-richieste"}


def _day_bounds(ts: float) -> tuple[float, float]:
    d = datetime.fromtimestamp(ts).replace(hour=0, minute=0, second=0, microsecond=0)
    return d.timestamp(), d.timestamp() + 86400


def _month_key(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%Y-%m")


class SectionFlows:
    def __init__(self, workspace, queue=None,
                 notify: Callable[[str, str, int], Any] | None = None,
                 adapters=None, clock: Callable[[], float] = time.time):
        self.ws = workspace
        self.queue = queue
        self.notify_fn = notify
        self.adapters = adapters
        self.clock = clock
        self._ensure_doc_table()

    # ------------------------------------------------------------------ util
    def _now(self, now: float | None) -> float:
        return float(now if now is not None else self.clock())

    def _notify(self, title: str, body: str, priority: int = 2) -> dict:
        """Notifica reale se collegata; altrimenti dichiarata non consegnata."""
        if self.notify_fn is not None:
            try:
                out = self.notify_fn(title, body, priority)
                return {"delivered": True, "via": "notify", "result": out}
            except Exception as exc:
                return {"delivered": False, "via": "notify", "error": str(exc)}
        if self.queue is not None:
            task = self.queue.enqueue("reminder", {"title": title, "body": body,
                                                   "priority": priority})
            return {"delivered": False, "via": "queue", "task_id": task["id"],
                    "note": "In coda: consegna al prossimo giro del worker."}
        return {"delivered": False, "via": None,
                "note": "Nessun canale notifiche collegato."}

    def _ensure_doc_table(self) -> None:
        path = getattr(self.ws, "path", None)
        if path is None:
            return
        with sqlite3.connect(path) as c:
            c.execute("""CREATE TABLE IF NOT EXISTS ws_documents(
              id INTEGER PRIMARY KEY AUTOINCREMENT, item_id INTEGER NOT NULL,
              filename TEXT NOT NULL, ext TEXT NOT NULL, size INTEGER NOT NULL,
              sha256 TEXT NOT NULL, extraction TEXT NOT NULL,
              extracted_text TEXT NOT NULL DEFAULT '', created_at REAL NOT NULL)""")
            c.commit()

    # ------------------------------------------------------------- automazioni
    def create_automation(self, title: str, trigger: dict, action: dict,
                          project: str = "", enabled: bool = True) -> dict:
        """trigger: {type: interval, minutes} | {type: daily, at: 'HH:MM'} |
        {type: once, at_ts} | {type: manual}. action: {type, ...} vedi
        AUTOMATION_ACTIONS."""
        ttype = (trigger or {}).get("type", "manual")
        if ttype not in ("interval", "daily", "once", "manual"):
            raise ValueError(f"Trigger sconosciuto: {ttype}")
        if ttype == "interval" and float(trigger.get("minutes") or 0) <= 0:
            raise ValueError("Trigger interval: 'minutes' > 0 richiesto.")
        if ttype == "daily" and not re.fullmatch(r"\d{2}:\d{2}", str(trigger.get("at", ""))):
            raise ValueError("Trigger daily: 'at' nel formato HH:MM richiesto.")
        if ttype == "once" and trigger.get("at_ts") is None:
            raise ValueError("Trigger once: 'at_ts' richiesto.")
        atype = (action or {}).get("type", "")
        if atype not in AUTOMATION_ACTIONS:
            raise ValueError(f"Azione sconosciuta: {atype}. Valide: {AUTOMATION_ACTIONS}")
        now = self._now(None)
        meta = {"trigger": trigger, "action": action, "enabled": bool(enabled),
                "last_run": None, "next_run": self._next_run(trigger, now),
                "runs": 0, "failures": 0, "last_result": None, "history": []}
        return self.ws.create_item("automazioni", title, status="attiva" if enabled
                                   else "disattivata", project=project, meta=meta)

    @staticmethod
    def _next_run(trigger: dict, now: float, last_run: float | None = None) -> float | None:
        ttype = trigger.get("type", "manual")
        if ttype == "interval":
            base = last_run if last_run else now
            return base + float(trigger["minutes"]) * 60
        if ttype == "once":
            at = float(trigger["at_ts"])
            return at if not last_run else None
        if ttype == "daily":
            hh, mm = (int(x) for x in str(trigger["at"]).split(":"))
            day_start, _ = _day_bounds(now)
            candidate = day_start + hh * 3600 + mm * 60
            if candidate <= now or (last_run and candidate <= last_run):
                candidate += 86400
            return candidate
        return None

    def automation_due(self, item: dict, now: float) -> bool:
        meta = item.get("meta") or {}
        if not meta.get("enabled", True):
            return False
        trigger = meta.get("trigger") or {}
        if trigger.get("type") == "manual":
            return False
        next_run = meta.get("next_run")
        if next_run is None:
            next_run = self._next_run(trigger, now, meta.get("last_run"))
        return next_run is not None and now >= float(next_run)

    def run_automation(self, iid: int, now: float | None = None,
                       force: bool = False) -> dict:
        now = self._now(now)
        item = self.ws.get_item(iid)
        if not item or item["section"] != "automazioni":
            raise ValueError(f"Automazione inesistente: {iid}")
        meta = item.get("meta") or {}
        if not force and not self.automation_due(item, now):
            return {"ok": False, "id": iid, "skipped": True,
                    "reason": "non dovuta o disabilitata", "next_run": meta.get("next_run")}
        action = meta.get("action") or {}
        try:
            result = self._execute_action(action, item, now)
            ok = bool(result.get("ok", True))
        except Exception as exc:
            result, ok = {"ok": False, "error": str(exc)}, False
        history = (meta.get("history") or [])[-19:] + [
            {"ts": now, "ok": ok, "action": action.get("type"),
             "detail": str(result.get("detail") or result.get("error") or "")[:300]}]
        trigger = meta.get("trigger") or {}
        next_run = self._next_run(trigger, now, last_run=now)
        if trigger.get("type") == "once":
            next_run = None
        updated = self.ws.update_meta(
            iid, last_run=now, next_run=next_run,
            runs=int(meta.get("runs") or 0) + 1,
            failures=int(meta.get("failures") or 0) + (0 if ok else 1),
            last_result=result, history=history,
            enabled=bool(meta.get("enabled", True)) and trigger.get("type") != "once")
        if trigger.get("type") == "once":
            self.ws.update_item(iid, status="completata" if ok else "errore")
        if not ok:
            self._notify(f"Automazione fallita: {item['title']}",
                         str(result.get("error", ""))[:300], 3)
        return {"ok": ok, "id": iid, "title": item["title"], "result": result,
                "next_run": next_run, "item": updated}

    def _execute_action(self, action: dict, item: dict, now: float) -> dict:
        atype = action.get("type")
        if atype == "notify":
            out = self._notify(action.get("title") or item["title"],
                               action.get("body", ""), int(action.get("priority", 2)))
            return {"ok": True, "detail": f"notifica via {out.get('via')}", **out}
        if atype == "create_task":
            task = self.ws.create_item(
                "attivita", action.get("title") or item["title"],
                body=action.get("body", ""), status="aperto",
                project=action.get("project", item.get("project", "")),
                due=(now + float(action["due_in_minutes"]) * 60
                     if action.get("due_in_minutes") else action.get("due")),
                meta={"source_automation": item["id"],
                      "priority": action.get("priority", "normale")})
            return {"ok": True, "detail": f"attività #{task['id']} creata",
                    "task_id": task["id"]}
        if atype == "create_item":
            created = self.ws.create_item(
                action.get("section", "note"), action.get("title") or item["title"],
                body=action.get("body", ""), project=item.get("project", ""),
                meta={"source_automation": item["id"]})
            return {"ok": True, "detail": f"record #{created['id']} in "
                    f"{created['section']}", "item_id": created["id"]}
        if atype == "enqueue":
            if self.queue is None:
                return {"ok": False, "error": "Coda non collegata: azione enqueue impossibile."}
            task = self.queue.enqueue(action.get("kind", "chat"),
                                      action.get("payload") or {})
            return {"ok": True, "detail": f"task {task['id']} in coda",
                    "task_id": task["id"]}
        if atype == "briefing":
            briefing = self.save_briefing(now=now)
            out = self._notify("Briefing JARVIS", briefing["text"][:1000], 2)
            return {"ok": True, "detail": "briefing salvato in Ufficio",
                    "briefing_id": briefing["item"]["id"], "notify": out}
        if atype == "queue_communication":
            comm = self.queue_communication(
                action.get("channel", "telegram"), action.get("recipient", ""),
                action.get("body", ""), subject=action.get("subject", ""),
                project=item.get("project", ""),
                requires_approval=bool(action.get("requires_approval", True)))
            return {"ok": True, "detail": f"comunicazione #{comm['id']} in coda "
                    f"({comm['status']})", "communication_id": comm["id"]}
        return {"ok": False, "error": f"Azione sconosciuta: {atype}"}

    def run_due_automations(self, now: float | None = None) -> list[dict]:
        now = self._now(now)
        return [self.run_automation(i["id"], now=now)
                for i in self.ws.list_items("automazioni", limit=500)
                if self.automation_due(i, now)]

    def automations_status(self, now: float | None = None) -> dict:
        now = self._now(now)
        items = self.ws.list_items("automazioni", limit=500)
        return {"total": len(items),
                "enabled": sum(1 for i in items if (i["meta"] or {}).get("enabled")),
                "due_now": [i["id"] for i in items if self.automation_due(i, now)],
                "failed_last": [i["id"] for i in items
                                if (i["meta"] or {}).get("last_result")
                                and not i["meta"]["last_result"].get("ok", True)],
                "items": items}

    # --------------------------------------------------------------- calendario
    def create_event(self, title: str, start_ts: float, end_ts: float | None = None,
                     remind_before_minutes: float = 30, project: str = "",
                     body: str = "", location: str = "") -> dict:
        remind_at = float(start_ts) - float(remind_before_minutes) * 60
        return self.ws.create_item(
            "calendario", title, body=body, status="programmato", project=project,
            due=float(start_ts),
            meta={"start": float(start_ts), "end": end_ts, "remind_at": remind_at,
                  "remind_before_minutes": remind_before_minutes,
                  "location": location, "reminded": False})

    def agenda(self, from_ts: float | None = None, to_ts: float | None = None) -> list[dict]:
        now = self._now(from_ts)
        return self.ws.items_where(section="calendario", due_after=now,
                                   due_before=to_ts, limit=200)

    def dispatch_reminders(self, now: float | None = None) -> list[dict]:
        """Promemoria calendario dovuti, inviati una sola volta (flag reminded)."""
        now = self._now(now)
        sent = []
        for event in self.ws.list_items("calendario", limit=500):
            meta = event.get("meta") or {}
            if meta.get("reminded") or event["status"] in DONE_STATUSES:
                continue
            remind_at, start = meta.get("remind_at"), meta.get("start") or event.get("due")
            if remind_at is None or start is None:
                continue
            if float(remind_at) <= now < float(start) + 3600:
                when = datetime.fromtimestamp(float(start)).strftime("%d/%m %H:%M")
                out = self._notify(f"Promemoria: {event['title']}",
                                   f"Inizia alle {when}."
                                   + (f" Luogo: {meta['location']}" if meta.get("location") else ""),
                                   3)
                self.ws.update_meta(event["id"], reminded=True, reminded_at=now)
                sent.append({"event_id": event["id"], "title": event["title"],
                             "start": start, "notify": out})
        return sent

    # ---------------------------------------------------------------- attività
    def tasks_overview(self, now: float | None = None) -> dict:
        now = self._now(now)
        day_start, day_end = _day_bounds(now)
        tasks = [t for t in self.ws.list_items("attivita", limit=1000)
                 if t["status"] not in DONE_STATUSES]
        overdue = [t for t in tasks if t.get("due") and t["due"] < now]
        today = [t for t in tasks if t.get("due") and day_start <= t["due"] < day_end
                 and t["due"] >= now]
        upcoming = [t for t in tasks if t.get("due") and t["due"] >= day_end]
        no_due = [t for t in tasks if not t.get("due")]
        done = [t for t in self.ws.list_items("attivita", limit=1000)
                if t["status"] in DONE_STATUSES]
        return {"open": len(tasks), "overdue": overdue, "due_today": today,
                "upcoming": upcoming, "no_due": no_due, "done": len(done),
                "counts": {"open": len(tasks), "overdue": len(overdue),
                           "due_today": len(today), "upcoming": len(upcoming),
                           "no_due": len(no_due), "done": len(done)}}

    def complete_task(self, iid: int) -> dict | None:
        item = self.ws.get_item(iid)
        if not item:
            return None
        self.ws.update_meta(iid, completed_at=self._now(None))
        return self.ws.update_item(iid, status="completata")

    def overdue_alerts(self, now: float | None = None,
                       cooldown_hours: float = 24) -> list[dict]:
        """Avvisa sulle attività scadute, con cooldown per attività (meta)."""
        now = self._now(now)
        alerts = []
        for task in self.tasks_overview(now)["overdue"]:
            last = (task.get("meta") or {}).get("overdue_alerted_at") or 0
            if now - float(last) < cooldown_hours * 3600:
                continue
            days = max(0, int((now - task["due"]) // 86400))
            out = self._notify(f"Attività scaduta: {task['title']}",
                               f"Scaduta da {days} giorni, signore.", 3)
            self.ws.update_meta(task["id"], overdue_alerted_at=now)
            alerts.append({"task_id": task["id"], "title": task["title"],
                           "days_overdue": days, "notify": out})
        return alerts

    # ----------------------------------------------------------------- finanze
    def add_movement(self, title: str, amount: float, category: str = "generale",
                     kind: str | None = None, when_ts: float | None = None,
                     project: str = "", body: str = "") -> dict:
        """amount con segno, oppure kind='entrata'|'uscita' con amount positivo."""
        value = abs(float(amount))
        if kind == "uscita":
            value = -value
        elif kind == "entrata":
            pass
        elif kind is None:
            value = float(amount)
        else:
            raise ValueError(f"kind sconosciuto: {kind}")
        when = self._now(when_ts)
        return self.ws.create_item(
            "finanze", title, body=body, status="registrato", project=project,
            due=when, amount=round(value, 2),
            meta={"category": category or "generale",
                  "kind": "entrata" if value >= 0 else "uscita", "when": when})

    def set_budget(self, category: str, monthly_limit: float) -> dict:
        if float(monthly_limit) <= 0:
            raise ValueError("Limite budget deve essere > 0.")
        for item in self.ws.list_items("finanze", limit=1000):
            if item["kind"] == "budget" and (item["meta"] or {}).get("category") == category:
                self.ws.update_meta(item["id"], monthly_limit=float(monthly_limit))
                return self.ws.update_item(item["id"], amount=float(monthly_limit))
        return self.ws.create_item(
            "finanze", f"Budget {category}", status="attivo", kind="budget",
            amount=float(monthly_limit),
            meta={"category": category, "monthly_limit": float(monthly_limit)})

    def _movements(self) -> list[dict]:
        return [i for i in self.ws.list_items("finanze", limit=5000)
                if i["kind"] != "budget" and i.get("amount") is not None]

    def finance_summary(self, month: str | None = None,
                        now: float | None = None) -> dict:
        now = self._now(now)
        month = month or _month_key(now)
        movements = self._movements()
        in_month = [m for m in movements
                    if _month_key((m["meta"] or {}).get("when") or m["created_at"]) == month]
        income = round(sum(m["amount"] for m in in_month if m["amount"] > 0), 2)
        expenses = round(-sum(m["amount"] for m in in_month if m["amount"] < 0), 2)
        by_category: dict[str, dict] = {}
        for m in in_month:
            cat = (m["meta"] or {}).get("category", "generale")
            slot = by_category.setdefault(cat, {"income": 0.0, "expenses": 0.0, "net": 0.0})
            if m["amount"] >= 0:
                slot["income"] += m["amount"]
            else:
                slot["expenses"] += -m["amount"]
            slot["net"] += m["amount"]
        for slot in by_category.values():
            for k in slot:
                slot[k] = round(slot[k], 2)
        by_month: dict[str, dict] = {}
        for m in movements:
            key = _month_key((m["meta"] or {}).get("when") or m["created_at"])
            slot = by_month.setdefault(key, {"income": 0.0, "expenses": 0.0, "net": 0.0})
            if m["amount"] >= 0:
                slot["income"] += m["amount"]
            else:
                slot["expenses"] += -m["amount"]
            slot["net"] += m["amount"]
        for slot in by_month.values():
            for k in slot:
                slot[k] = round(slot[k], 2)
        budgets = []
        for item in self.ws.list_items("finanze", limit=1000):
            if item["kind"] != "budget":
                continue
            cat = (item["meta"] or {}).get("category", "")
            limit = float((item["meta"] or {}).get("monthly_limit") or item["amount"] or 0)
            spent = by_category.get(cat, {}).get("expenses", 0.0)
            pct = round(100 * spent / limit, 1) if limit else 0.0
            budgets.append({"category": cat, "limit": limit, "spent": spent,
                            "remaining": round(limit - spent, 2), "percent": pct,
                            "alert": "superato" if pct >= 100 else
                                     "attenzione" if pct >= 80 else None})
        return {"month": month, "income": income, "expenses": expenses,
                "balance": round(income - expenses, 2),
                "movements": len(in_month), "by_category": by_category,
                "by_month": dict(sorted(by_month.items())[-6:]),
                "budgets": budgets,
                "alerts": [b for b in budgets if b["alert"]]}

    def finance_alerts(self, now: float | None = None) -> list[dict]:
        summary = self.finance_summary(now=now)
        out = []
        for alert in summary["alerts"]:
            note = self._notify(
                f"Budget {alert['category']}: {alert['alert']}",
                f"Spesi {alert['spent']:.2f} € su {alert['limit']:.2f} € "
                f"({alert['percent']:.0f}%) nel mese {summary['month']}.",
                4 if alert["alert"] == "superato" else 3)
            out.append({**alert, "notify": note})
        return out

    # --------------------------------------------------------------- documenti
    @staticmethod
    def _extract_text(filename: str, data: bytes) -> tuple[str, str]:
        ext = Path(filename).suffix.lower()
        if ext in TEXT_EXTS or ext == "":
            text = data.decode("utf-8", errors="replace")
            if ext == ".csv" or ext == ".tsv":
                delim = "\t" if ext == ".tsv" else ","
                try:
                    rows = list(csv.reader(io.StringIO(text), delimiter=delim))
                    header = rows[0] if rows else []
                    text = (f"CSV: {len(rows)} righe, colonne: {', '.join(header)}\n"
                            + text)
                except csv.Error:
                    pass
            return text[:MAX_EXTRACT_CHARS], "estratto"
        if ext == ".pdf":
            for module in ("pypdf", "PyPDF2"):
                try:
                    import importlib
                    lib = importlib.import_module(module)
                    reader = lib.PdfReader(io.BytesIO(data))
                    text = "\n".join((page.extract_text() or "")
                                     for page in reader.pages)
                    return text[:MAX_EXTRACT_CHARS], f"estratto ({module})"
                except ImportError:
                    continue
                except Exception as exc:
                    return "", f"non-estratto: errore estrazione PDF: {exc}"
            return "", ("non-estratto: libreria PDF assente "
                        "(installare pypdf per l'estrazione)")
        return "", f"non-estratto: formato {ext or 'sconosciuto'} non supportato"

    def upload_document(self, filename: str, content_text: str | None = None,
                        content_base64: str | None = None, project: str = "",
                        title: str = "") -> dict:
        if content_text is not None:
            data = content_text.encode("utf-8")
        elif content_base64:
            try:
                data = base64.b64decode(content_base64, validate=True)
            except (binascii.Error, ValueError) as exc:
                raise ValueError(f"content_base64 non valido: {exc}") from exc
        else:
            raise ValueError("Serve content_text oppure content_base64.")
        if len(data) > MAX_DOC_BYTES:
            raise ValueError(f"Documento troppo grande: {len(data)} byte "
                             f"(max {MAX_DOC_BYTES}).")
        filename = Path(filename or "documento.txt").name
        text, extraction = self._extract_text(filename, data)
        digest = hashlib.sha256(data).hexdigest()
        item = self.ws.create_item(
            "documenti", title or filename, body=text[:2000],
            status="archiviato", project=project,
            meta={"filename": filename, "size": len(data), "sha256": digest,
                  "extraction": extraction, "chars_extracted": len(text)})
        doc_id = None
        path = getattr(self.ws, "path", None)
        if path is not None:
            with sqlite3.connect(path) as c:
                cur = c.execute(
                    "INSERT INTO ws_documents(item_id,filename,ext,size,sha256,"
                    "extraction,extracted_text,created_at) VALUES(?,?,?,?,?,?,?,?)",
                    (item["id"], filename, Path(filename).suffix.lower(), len(data),
                     digest, extraction, text, self._now(None)))
                c.commit()
                doc_id = int(cur.lastrowid)
        return {"item": item, "document_id": doc_id, "filename": filename,
                "size": len(data), "sha256": digest, "extraction": extraction,
                "chars_extracted": len(text), "preview": text[:500]}

    def search_documents(self, query: str, limit: int = 20) -> list[dict]:
        q = f"%{(query or '').strip()}%"
        path = getattr(self.ws, "path", None)
        results = []
        if path is not None and (query or "").strip():
            with sqlite3.connect(path) as c:
                c.row_factory = sqlite3.Row
                rows = c.execute(
                    "SELECT * FROM ws_documents WHERE extracted_text LIKE ? "
                    "OR filename LIKE ? ORDER BY id DESC LIMIT ?",
                    (q, q, int(limit))).fetchall()
            needle = query.strip().lower()
            for r in rows:
                text = r["extracted_text"] or ""
                idx = text.lower().find(needle)
                snippet = (text[max(0, idx - 80):idx + 160].replace("\n", " ")
                           if idx >= 0 else text[:160].replace("\n", " "))
                results.append({"document_id": r["id"], "item_id": r["item_id"],
                                "filename": r["filename"], "extraction": r["extraction"],
                                "snippet": snippet})
        return results

    def get_document(self, document_id: int) -> dict | None:
        path = getattr(self.ws, "path", None)
        if path is None:
            return None
        with sqlite3.connect(path) as c:
            c.row_factory = sqlite3.Row
            r = c.execute("SELECT * FROM ws_documents WHERE id=?",
                          (document_id,)).fetchone()
        return dict(r) if r else None

    # ---------------------------------------------------------------- progetti
    def project_overview(self, project: str, now: float | None = None) -> dict:
        now = self._now(now)
        items = self.ws.items_where(project=project, limit=2000)
        by_section: dict[str, int] = {}
        for i in items:
            by_section[i["section"]] = by_section.get(i["section"], 0) + 1
        tasks = [i for i in items if i["section"] == "attivita"]
        open_tasks = [t for t in tasks if t["status"] not in DONE_STATUSES]
        finance = [i for i in items if i["section"] == "finanze"
                   and i["kind"] != "budget" and i.get("amount") is not None]
        return {
            "project": project, "records": len(items), "by_section": by_section,
            "tasks": {"open": len(open_tasks),
                      "done": len(tasks) - len(open_tasks),
                      "overdue": sum(1 for t in open_tasks
                                     if t.get("due") and t["due"] < now)},
            "documents": by_section.get("documenti", 0),
            "finance_balance": round(sum(i["amount"] for i in finance), 2),
            "upcoming_events": [i for i in items if i["section"] == "calendario"
                                and i.get("due") and i["due"] >= now][:5],
            "pending_deliveries": sum(1 for i in items
                                      if i["section"] == "consegne"
                                      and i["status"] == "in-attesa-approvazione"),
            "queued_communications": sum(1 for i in items
                                         if i["section"] == "comunicazioni"
                                         and i["status"] in ("in-coda", "da-approvare")),
            "automations": by_section.get("automazioni", 0),
            "next_due": min((t["due"] for t in open_tasks if t.get("due")),
                            default=None),
        }

    def projects_overview(self, now: float | None = None) -> list[dict]:
        names = {p["title"] for p in self.ws.list_items("progetti", limit=500)}
        names |= {i["project"] for i in self.ws.items_where(limit=2000) if i["project"]}
        return [self.project_overview(name, now=now) for name in sorted(names)]

    # ----------------------------------------------------------------- ufficio
    def office_briefing(self, now: float | None = None) -> dict:
        """Briefing Ufficio costruito SOLO da dati reali del workspace."""
        now = self._now(now)
        tasks = self.tasks_overview(now)
        day_start, day_end = _day_bounds(now)
        today_events = [e for e in self.ws.list_items("calendario", limit=500)
                        if e.get("due") and day_start <= e["due"] < day_end]
        finance = self.finance_summary(now=now)
        pending = self.pending_deliveries()
        queued = [c for c in self.ws.list_items("comunicazioni", limit=500)
                  if c["status"] in ("in-coda", "da-approvare", "bloccata")]
        automations = self.automations_status(now)
        lines = [f"Briefing del {datetime.fromtimestamp(now).strftime('%d/%m/%Y %H:%M')}, signore."]
        lines.append(f"Attività: {tasks['counts']['open']} aperte, "
                     f"{tasks['counts']['overdue']} scadute, "
                     f"{tasks['counts']['due_today']} in scadenza oggi.")
        for t in tasks["overdue"][:5]:
            lines.append(f"  - SCADUTA: {t['title']}")
        lines.append(f"Eventi oggi: {len(today_events)}.")
        for e in today_events[:5]:
            lines.append(f"  - {datetime.fromtimestamp(e['due']).strftime('%H:%M')} {e['title']}")
        lines.append(f"Finanze {finance['month']}: entrate {finance['income']:.2f} €, "
                     f"uscite {finance['expenses']:.2f} €, "
                     f"saldo {finance['balance']:.2f} €.")
        for a in finance["alerts"]:
            lines.append(f"  - Budget {a['category']} {a['alert']} "
                         f"({a['percent']:.0f}% di {a['limit']:.2f} €).")
        lines.append(f"Consegne in attesa di approvazione: {len(pending)}; "
                     f"comunicazioni in coda/bloccate: {len(queued)}; "
                     f"automazioni attive: {automations['enabled']}/{automations['total']}"
                     + (f", fallite all'ultimo giro: {len(automations['failed_last'])}."
                        if automations["failed_last"] else "."))
        return {"generated_at": now, "text": "\n".join(lines),
                "tasks": tasks["counts"], "today_events": today_events,
                "finance": {k: finance[k] for k in
                            ("month", "income", "expenses", "balance", "alerts")},
                "pending_deliveries": len(pending),
                "queued_communications": len(queued),
                "automations": {k: automations[k] for k in
                                ("total", "enabled", "due_now", "failed_last")}}

    def save_briefing(self, now: float | None = None) -> dict:
        briefing = self.office_briefing(now)
        item = self.ws.create_item("ufficio", "Briefing giornaliero",
                                   body=briefing["text"], status="pronto",
                                   meta={"generated_at": briefing["generated_at"]})
        return {**briefing, "item": item}

    # ---------------------------------------------------------------- consegne
    def create_delivery(self, title: str, artifacts: list[dict] | None = None,
                        project: str = "", body: str = "",
                        agent: str = "") -> dict:
        """Consegna approvabile: artefatti [{name, path|url, kind}] dichiarati."""
        clean = []
        for a in artifacts or []:
            if not isinstance(a, dict) or not a.get("name"):
                raise ValueError("Ogni artefatto richiede almeno 'name'.")
            entry = {"name": str(a["name"])[:200],
                     "path": str(a.get("path") or ""), "url": str(a.get("url") or ""),
                     "kind": str(a.get("kind") or "file")}
            if entry["path"]:
                entry["exists"] = Path(entry["path"]).expanduser().exists()
            clean.append(entry)
        return self.ws.create_item(
            "consegne", title, body=body, status="in-attesa-approvazione",
            project=project,
            meta={"artifacts": clean, "agent": agent, "history": [
                {"ts": self._now(None), "action": "created", "note": ""}]})

    def delivery_action(self, iid: int, action: str, note: str = "") -> dict:
        if action not in DELIVERY_ACTIONS:
            raise ValueError(f"Azione consegna sconosciuta: {action}. "
                             f"Valide: {tuple(DELIVERY_ACTIONS)}")
        item = self.ws.get_item(iid)
        if not item or item["section"] != "consegne":
            raise ValueError(f"Consegna inesistente: {iid}")
        if item["status"] not in ("in-attesa-approvazione", "modifiche-richieste"):
            raise ValueError(f"Consegna già decisa ({item['status']}): "
                             "nessuna ulteriore azione.")
        meta = item.get("meta") or {}
        history = (meta.get("history") or []) + [
            {"ts": self._now(None), "action": action, "note": note[:500]}]
        self.ws.update_meta(iid, history=history,
                            decided_at=self._now(None), decision_note=note[:500])
        updated = self.ws.update_item(iid, status=DELIVERY_ACTIONS[action])
        self._notify(f"Consegna {DELIVERY_ACTIONS[action]}: {item['title']}",
                     note or "Decisione registrata, signore.", 2)
        return updated

    def pending_deliveries(self) -> list[dict]:
        return [d for d in self.ws.list_items("consegne", limit=500)
                if d["status"] == "in-attesa-approvazione"]

    # ------------------------------------------------------------ comunicazioni
    def queue_communication(self, channel: str, recipient: str, body: str,
                            subject: str = "", project: str = "",
                            requires_approval: bool = True) -> dict:
        if not (body or "").strip():
            raise ValueError("Testo comunicazione vuoto.")
        status = "da-approvare" if requires_approval else "in-coda"
        item = self.ws.create_item(
            "comunicazioni", subject or f"Messaggio {channel}", body=body,
            status=status, project=project,
            meta={"channel": channel, "recipient": recipient, "subject": subject,
                  "attempts": 0, "last_error": None, "sent_at": None})
        if requires_approval:
            self._notify(f"Approvazione richiesta: comunicazione {channel}",
                         f"A {recipient or '(destinatario da definire)'}: "
                         f"{body[:200]}", 3)
        return item

    def approve_communication(self, iid: int) -> dict:
        item = self.ws.get_item(iid)
        if not item or item["section"] != "comunicazioni":
            raise ValueError(f"Comunicazione inesistente: {iid}")
        if item["status"] not in ("da-approvare", "bloccata", "errore"):
            raise ValueError(f"Comunicazione non approvabile da stato {item['status']}.")
        return self.ws.update_item(iid, status="in-coda")

    def dispatch_communications(self, limit: int = 20) -> list[dict]:
        """Invia le comunicazioni in coda tramite adapter reali.

        Senza adapter collegato o con canale non configurato la comunicazione
        diventa 'bloccata' con errore onesto: mai marcata inviata a vuoto.
        """
        results = []
        queued = [c for c in reversed(self.ws.list_items("comunicazioni", limit=500))
                  if c["status"] == "in-coda"][:limit]
        for comm in queued:
            meta = comm.get("meta") or {}
            channel = meta.get("channel", "")
            if self.adapters is None:
                outcome = {"ok": False, "state": "bloccata",
                           "error": "Nessun adapter collegato al modulo sezioni."}
            else:
                outcome = self.adapters.send(channel, meta.get("recipient", ""),
                                             comm["body"], meta.get("subject", ""))
            attempts = int(meta.get("attempts") or 0) + 1
            if outcome.get("ok"):
                self.ws.update_meta(comm["id"], attempts=attempts,
                                    sent_at=self._now(None), last_error=None,
                                    provider_result=outcome)
                self.ws.update_item(comm["id"], status="inviata")
                self._notify(f"Comunicazione inviata ({channel})",
                             f"A {meta.get('recipient', '')}: {comm['title']}", 2)
            else:
                blocked = outcome.get("state") in ("non-configurata", "bloccata")
                self.ws.update_meta(comm["id"], attempts=attempts,
                                    last_error=str(outcome.get("error", ""))[:500])
                self.ws.update_item(comm["id"],
                                    status="bloccata" if blocked else "errore")
            results.append({"id": comm["id"], "channel": channel, **outcome})
        return results

    # ---------------------------------------------------------- contatti / note
    def add_contact(self, name: str, email: str = "", phone: str = "",
                    tags: list[str] | None = None, body: str = "") -> dict:
        if email and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
            raise ValueError(f"Email non valida: {email}")
        return self.ws.create_item(
            "contatti", name, body=body, status="attivo",
            meta={"email": email, "phone": phone, "tags": tags or []})

    def _search_section(self, section: str, query: str, limit: int = 30) -> list[dict]:
        needle = (query or "").strip().lower()
        if not needle:
            return self.ws.list_items(section, limit=limit)
        out = []
        for item in self.ws.list_items(section, limit=1000):
            haystack = " ".join([item["title"], item.get("body", ""),
                                 json.dumps(item.get("meta") or {},
                                            ensure_ascii=False)]).lower()
            if needle in haystack:
                out.append(item)
            if len(out) >= limit:
                break
        return out

    def search_contacts(self, query: str, limit: int = 30) -> list[dict]:
        return self._search_section("contatti", query, limit)

    def search_notes(self, query: str, limit: int = 30) -> list[dict]:
        return self._search_section("note", query, limit)

    # -------------------------------------------------------------------- tick
    def tick(self, now: float | None = None) -> dict:
        """Giro completo dello scheduler di sezione (chiamato dal worker).

        Promemoria calendario + automazioni dovute + alert overdue + dispatch
        comunicazioni approvate. Ritorna evidenze, non promesse.
        """
        now = self._now(now)
        reminders = self.dispatch_reminders(now)
        automations = self.run_due_automations(now)
        overdue = self.overdue_alerts(now)
        communications = self.dispatch_communications()
        return {"ts": now, "reminders": reminders, "automations": automations,
                "overdue_alerts": overdue, "communications": communications,
                "counts": {"reminders": len(reminders),
                           "automations": len(automations),
                           "overdue_alerts": len(overdue),
                           "communications": len(communications)}}
