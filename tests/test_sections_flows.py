"""Flussi funzionali sezioni (modulo B): automazioni/scheduler, scadenze,
finanze, documenti, progetti, briefing, consegne, comunicazioni, tick worker."""
import base64
import os
import tempfile
from datetime import datetime

import pytest

from jarvis.system.proactive import ProactiveEngine
from jarvis.system.queue import CloudWorker, TaskQueue
from jarvis.system.sections import SectionFlows
from jarvis.system.workspace import Workspace

NOW = datetime(2026, 12, 22, 10, 0).timestamp()  # martedì 10:00 locale


def make(tmp=None, **kw):
    path = os.path.join(tmp or tempfile.mkdtemp(), "t.db")
    ws = Workspace(path)
    sent = []
    flows = SectionFlows(ws, notify=lambda t, b, p=2: sent.append((t, b, p)) or {"ok": True},
                         clock=lambda: NOW, **kw)
    return ws, flows, sent


def test_automation_interval_executes_and_reschedules():
    ws, flows, sent = make()
    auto = flows.create_automation(
        "Ricorda acqua", {"type": "interval", "minutes": 60},
        {"type": "notify", "title": "Acqua", "body": "Bevi, signore."})
    assert flows.run_due_automations(NOW + 59 * 60) == []          # non ancora dovuta
    out = flows.run_due_automations(NOW + 61 * 60)
    assert len(out) == 1 and out[0]["ok"] and sent[0][0] == "Acqua"
    item = ws.get_item(auto["id"])
    assert item["meta"]["runs"] == 1 and item["meta"]["last_result"]["ok"]
    assert item["meta"]["next_run"] == NOW + 61 * 60 + 3600
    assert flows.run_due_automations(NOW + 62 * 60) == []          # niente doppioni


def test_automation_daily_once_manual_and_actions():
    ws, flows, sent = make()
    daily = flows.create_automation("Briefing mattino", {"type": "daily", "at": "09:00"},
                                    {"type": "briefing"})
    assert daily["meta"]["next_run"] > NOW  # 09:00 di oggi è passato -> domani
    once = flows.create_automation("Task una tantum", {"type": "once", "at_ts": NOW + 60},
                                   {"type": "create_task", "title": "Chiamare idraulico",
                                    "due_in_minutes": 120})
    manual = flows.create_automation("Manuale", {"type": "manual"},
                                     {"type": "create_item", "section": "note",
                                      "title": "Nota da automazione"})
    out = flows.run_due_automations(NOW + 120)
    assert [o["id"] for o in out] == [once["id"]]
    tasks = ws.list_items("attivita")
    assert tasks[0]["title"] == "Chiamare idraulico" and tasks[0]["due"] == NOW + 120 + 7200
    assert ws.get_item(once["id"])["status"] == "completata"
    assert flows.run_automation(manual["id"], force=True)["ok"]
    assert ws.list_items("note")[0]["title"] == "Nota da automazione"
    with pytest.raises(ValueError):
        flows.create_automation("x", {"type": "interval", "minutes": 0},
                                {"type": "notify"})
    with pytest.raises(ValueError):
        flows.create_automation("x", {"type": "manual"}, {"type": "esplodi"})


def test_automation_failure_recorded_and_notified():
    ws, flows, sent = make()  # queue non collegata -> enqueue fallisce onestamente
    auto = flows.create_automation("In coda", {"type": "once", "at_ts": NOW},
                                   {"type": "enqueue", "kind": "chat",
                                    "payload": {"text": "ciao"}})
    out = flows.run_automation(auto["id"], now=NOW)
    assert not out["ok"] and "Coda non collegata" in out["result"]["error"]
    assert ws.get_item(auto["id"])["meta"]["failures"] == 1
    assert any("fallita" in t for t, _, _ in sent)


def test_calendar_reminder_once_and_agenda():
    ws, flows, sent = make()
    flows.create_event("Dentista", NOW + 3600, remind_before_minutes=30)
    assert flows.dispatch_reminders(NOW) == []
    out = flows.dispatch_reminders(NOW + 31 * 60)
    assert len(out) == 1 and "Dentista" in sent[0][0]
    assert flows.dispatch_reminders(NOW + 32 * 60) == []  # una sola volta
    assert flows.agenda(NOW)[0]["title"] == "Dentista"


def test_tasks_overview_overdue_alerts_complete():
    ws, flows, sent = make()
    ws.create_item("attivita", "Scaduta", due=NOW - 2 * 86400)
    ws.create_item("attivita", "Oggi", due=NOW + 3600)
    ws.create_item("attivita", "Futura", due=NOW + 3 * 86400)
    ws.create_item("attivita", "Senza scadenza")
    done = ws.create_item("attivita", "Fatta", due=NOW - 86400)
    flows.complete_task(done["id"])
    ov = flows.tasks_overview(NOW)
    assert ov["counts"] == {"open": 4, "overdue": 1, "due_today": 1,
                            "upcoming": 1, "no_due": 1, "done": 1}
    alerts = flows.overdue_alerts(NOW)
    assert alerts[0]["days_overdue"] == 2
    assert flows.overdue_alerts(NOW + 3600) == []  # cooldown 24h


def test_finance_aggregations_budgets_alerts():
    ws, flows, sent = make()
    flows.add_movement("Stipendio", 2000, "lavoro", kind="entrata", when_ts=NOW)
    flows.add_movement("Spesa", 450, "cibo", kind="uscita", when_ts=NOW)
    flows.add_movement("Affitto", 700, "casa", kind="uscita", when_ts=NOW)
    flows.add_movement("Vecchia spesa", 100, "cibo", kind="uscita",
                       when_ts=NOW - 40 * 86400)
    flows.set_budget("cibo", 500)
    flows.set_budget("casa", 600)
    s = flows.finance_summary(now=NOW)
    assert (s["income"], s["expenses"], s["balance"]) == (2000, 1150, 850)
    assert s["by_category"]["cibo"]["expenses"] == 450
    assert len(s["by_month"]) == 2
    alerts = {a["category"]: a["alert"] for a in s["alerts"]}
    assert alerts == {"cibo": "attenzione", "casa": "superato"}  # 90% e 116%
    assert len(flows.finance_alerts(NOW)) == 2 and sent


def test_documents_upload_extract_search():
    ws, flows, _ = make()
    doc = flows.upload_document("appunti.md", content_text="# Titolo\nContenuto segreto alfa")
    assert doc["extraction"] == "estratto" and doc["chars_extracted"] > 10
    csv_doc = flows.upload_document(
        "spese.csv", content_base64=base64.b64encode(
            b"voce,importo\npane,2\nlatte,1\n").decode())
    assert "3 righe" in csv_doc["preview"] and "voce" in csv_doc["preview"]
    pdf = flows.upload_document("doc.pdf", content_base64=base64.b64encode(
        b"%PDF-1.4 fake").decode())
    # PDF corrotto: mai spacciato per estratto, con o senza pypdf installato
    assert pdf["extraction"].startswith("non-estratto")
    pypdf = pytest.importorskip("pypdf")
    import io as _io
    writer = pypdf.PdfWriter()
    writer.add_blank_page(200, 200)
    buf = _io.BytesIO()
    writer.write(buf)
    real = flows.upload_document("vero.pdf", content_base64=base64.b64encode(
        buf.getvalue()).decode())
    assert real["extraction"].startswith("estratto")
    hits = flows.search_documents("segreto alfa")
    assert hits and hits[0]["filename"] == "appunti.md" and "alfa" in hits[0]["snippet"]
    assert flows.get_document(doc["document_id"])["sha256"] == doc["sha256"]
    with pytest.raises(ValueError):
        flows.upload_document("x.txt", content_base64="!!!non-base64!!!")


def test_projects_aggregation_and_briefing_real_data():
    ws, flows, _ = make()
    ws.create_item("attivita", "Task JARVIS scaduta", project="JARVIS", due=NOW - 86400)
    ws.create_item("attivita", "Task JARVIS ok", project="JARVIS", due=NOW + 86400)
    flows.add_movement("Server", 20, "cloud", kind="uscita", when_ts=NOW, project="JARVIS")
    flows.upload_document("spec.txt", content_text="spec", project="JARVIS")
    flows.create_delivery("Release", artifacts=[{"name": "build.zip", "path": "/tmp"}],
                          project="JARVIS")
    ov = flows.project_overview("JARVIS", now=NOW)
    assert ov["tasks"] == {"open": 2, "done": 0, "overdue": 1}
    assert ov["finance_balance"] == -20 and ov["documents"] == 1
    assert ov["pending_deliveries"] == 1
    assert any(p["project"] == "JARVIS" for p in flows.projects_overview(NOW))
    briefing = flows.office_briefing(NOW)
    assert "SCADUTA: Task JARVIS scaduta" in briefing["text"]
    assert "saldo -20.00" in briefing["text"]
    assert flows.save_briefing(NOW)["item"]["section"] == "ufficio"


def test_deliveries_approval_flow():
    ws, flows, sent = make()
    d = flows.create_delivery("Consegna sito", artifacts=[
        {"name": "index.html", "path": __file__}, {"name": "report", "url": "https://x"}])
    assert d["status"] == "in-attesa-approvazione"
    assert d["meta"]["artifacts"][0]["exists"] is True
    assert flows.pending_deliveries()[0]["id"] == d["id"]
    approved = flows.delivery_action(d["id"], "approve", "Ottimo")
    assert approved["status"] == "approvata"
    assert approved["meta"]["history"][-1]["action"] == "approve"
    with pytest.raises(ValueError):
        flows.delivery_action(d["id"], "reject")  # già decisa
    d2 = flows.create_delivery("Altra")
    assert flows.delivery_action(d2["id"], "request_changes")["status"] == "modifiche-richieste"
    assert flows.delivery_action(d2["id"], "reject")["status"] == "rifiutata"


class FakeAdapters:
    def __init__(self, outcome):
        self.outcome, self.calls = outcome, []
    def send(self, channel, recipient, text, subject=""):
        self.calls.append((channel, recipient, text, subject))
        return dict(self.outcome)


def test_communications_approval_dispatch_and_blocked():
    ws, flows, sent = make(adapters=FakeAdapters({"ok": True, "message_id": 7}))
    comm = flows.queue_communication("telegram", "123", "Ciao", subject="Saluti")
    assert comm["status"] == "da-approvare"
    assert any("Approvazione richiesta" in t for t, _, _ in sent)
    assert flows.dispatch_communications() == []  # non approvata: non parte
    flows.approve_communication(comm["id"])
    out = flows.dispatch_communications()
    assert out[0]["ok"] and ws.get_item(comm["id"])["status"] == "inviata"

    ws2, flows2, _ = make(adapters=FakeAdapters(
        {"ok": False, "state": "non-configurata", "error": "manca TELEGRAM_BOT_TOKEN"}))
    c2 = flows2.queue_communication("telegram", "123", "Ciao", requires_approval=False)
    flows2.dispatch_communications()
    item = ws2.get_item(c2["id"])
    assert item["status"] == "bloccata" and "TELEGRAM" in item["meta"]["last_error"]


def test_contacts_notes_search():
    ws, flows, _ = make()
    flows.add_contact("Mario Rossi", email="mario@example.it", phone="+39 333",
                      tags=["amico"])
    flows.add_contact("Luigi Verdi", email="luigi@example.it")
    ws.create_item("note", "Idea", body="Comprare la batteria nuova")
    assert flows.search_contacts("mario@")[0]["title"] == "Mario Rossi"
    assert flows.search_contacts("amico")[0]["title"] == "Mario Rossi"
    assert flows.search_notes("batteria")[0]["title"] == "Idea"
    with pytest.raises(ValueError):
        flows.add_contact("X", email="non-una-email")


def test_tick_end_to_end_and_queue_worker_kinds():
    tmp = tempfile.mkdtemp()
    queue = TaskQueue(os.path.join(tmp, "t.db"))
    ws, flows, sent = make(tmp, queue=queue,
                           adapters=FakeAdapters({"ok": True}))
    flows.create_event("Riunione", NOW + 1800, remind_before_minutes=60)
    flows.create_automation("Ogni ora", {"type": "interval", "minutes": 60},
                            {"type": "notify", "title": "Ping", "body": "ok"})
    ws.create_item("attivita", "Scaduta", due=NOW - 86400)
    flows.queue_communication("telegram", "1", "ciao", requires_approval=False)
    tick = flows.tick(NOW + 3601)
    assert tick["counts"] == {"reminders": 1, "automations": 1,
                              "overdue_alerts": 1, "communications": 1}
    # coda: dedupe, cancel, retry con backoff
    a = queue.enqueue("chat", {"text": "x"}, dedupe_key="k1")
    b = queue.enqueue("chat", {"text": "x"}, dedupe_key="k1")
    assert a["id"] == b["id"] and b["deduped"]
    assert queue.cancel(a["id"]) and not queue.cancel(a["id"])
    t = queue.enqueue("reminder", {"title": "t"})
    claimed = queue.claim_due()
    assert queue.finish(claimed["id"], {"ok": False}, ok=False, retry=True) == "queued"
    assert queue.get(t["id"])["status"] == "queued"
    # worker con core finto: kind briefing + sections_tick nel giro
    class FakeProactive:
        def due_routines(self): return []
        def check_system(self): return []
        def notify_work_done(self, *a, **k): return {}
    class FakeCore:
        pass
    core = FakeCore()
    core.queue, core.proactive, core.sections = queue, FakeProactive(), flows
    core.notifications = type("N", (), {"send": lambda s, *a: {"ok": True}})()
    queue.enqueue("briefing", {})
    out = CloudWorker(core).run_once()
    assert out["sections_tick"] is not None
    assert any(p["kind"] == "briefing" and p["ok"] for p in out["processed"])


def test_proactive_dedupe_work_done_routines():
    class FakeMemory:
        def __init__(self): self.settings, self.routine_rows = {}, []
        def get_setting(self, k, d=None): return self.settings.get(k, d)
        def set_setting(self, k, v): self.settings[k] = v
    class FakeEvents:
        def __init__(self): self.published = []
        def publish(self, *a): self.published.append(a)
    memory = FakeMemory()
    engine = ProactiveEngine(memory, FakeEvents(), lambda: {})
    first = engine.notify_approval_needed("Consegna 1")
    second = engine.notify_approval_needed("Consegna 1")
    assert first["delivered"] and second.get("suppressed")
    assert engine.notify_work_done("Deploy", ok=False)["priority"] == 4
    assert engine.run_sections_tick()["ok"] is False  # non collegato: onesto
