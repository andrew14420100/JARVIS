"""Ciclo 4 proattivo persistente: briefing mattina/sera idempotenti,
suggerimenti autonomi vs approvazione, incompleti, anomalie, notifiche
con awaiting_confirmation separato da completed, ripresa orchestratore.
"""
import time
from datetime import datetime

import pytest

from jarvis.system.memory_engine import MemoryEngine
from jarvis.system.notifications import Notifications
from jarvis.system.proactive import ProactiveEngine
from jarvis.system.queue import CloudWorker, TaskQueue


class FakeEvents:
    def __init__(self):
        self.published = []

    def publish(self, *a):
        self.published.append(a)


@pytest.fixture()
def engine(tmp_path):
    memory = MemoryEngine(tmp_path / "m.sqlite3")
    return ProactiveEngine(memory, FakeEvents(), lambda: {}), memory, tmp_path


def ts_at(hour, minute=0):
    base = datetime.now().replace(hour=hour, minute=minute, second=0,
                                  microsecond=0)
    return base.timestamp()


CTX = {
    "tasks": {"counts": {"open": 3, "overdue": 1, "due_today": 2}},
    "projects": [{"project": "JARVIS", "tasks": {"open": 2, "overdue": 1}}],
    "deadlines": [{"title": "Scadenza dominio"}],
    "automations": {"enabled": 2, "total": 3, "failed_last": [{"title": "Backup"}]},
    "services": [{"name": "groq-free", "state": "cooldown"},
                 {"name": "cloudflare-workers-ai", "state": "ready"}],
    "anomalies": ["Disco quasi pieno"],
    "incomplete_runs": [
        {"id": "run1", "status": "awaiting_confirmation", "goal": "invia email"},
        {"id": "run2", "status": "suspended", "goal": "ricerca"},
        {"id": "run3", "status": "completed", "goal": "fatto"}],
}


def test_briefing_mattina_sera_persistente_idempotente(engine):
    eng, memory, tmp_path = engine
    morning = eng.generate_briefing("morning", context=CTX, now=ts_at(8, 5))
    assert "Briefing del mattino" in morning["text"]
    assert "Progetti: JARVIS" in morning["text"]
    assert "Scadenze: Scadenza dominio" in morning["text"]
    assert "groq-free=cooldown" in morning["text"]
    assert "in attesa della sua conferma" in morning["text"]
    again = eng.generate_briefing("morning", context=CTX, now=ts_at(9, 0))
    assert again["deduplicated"] is True and again["id"] == morning["id"]
    evening = eng.generate_briefing("evening", context=CTX, now=ts_at(21, 5))
    assert "Briefing della sera" in evening["text"]
    # persistenza: nuova istanza stesso DB li ritrova
    eng2 = ProactiveEngine(MemoryEngine(tmp_path / "m.sqlite3"),
                           FakeEvents(), lambda: {})
    assert eng2.persistent is True
    assert eng2.get_briefing("morning")["id"] == morning["id"]
    assert len(eng2.list_briefings()) == 2


def test_due_briefings_con_recupero_e_config(engine):
    eng, _, _ = engine
    eng.configure_briefings(morning="07:30", evening="22:00")
    assert eng.due_briefings(now=ts_at(7, 0)) == []
    assert eng.due_briefings(now=ts_at(12, 0)) == ["morning"]  # recupero
    eng.generate_briefing("morning", context={}, now=ts_at(12, 0))
    assert eng.due_briefings(now=ts_at(12, 30)) == []
    assert eng.due_briefings(now=ts_at(22, 30)) == ["evening"]
    with pytest.raises(ValueError):
        eng.configure_briefings(morning="25:99")


def test_suggerimenti_autonomi_vs_approvazione(engine):
    eng, _, _ = engine
    auto = eng.add_suggestion("Pulisci cache", requires_approval=False,
                              action={"type": "cleanup"}, dedupe_key="clean")
    gated = eng.add_suggestion("Invia email", requires_approval=True,
                               action={"type": "email"}, dedupe_key="mail")
    assert auto["status"] == "autonomous" and auto["completed"] is False
    assert gated["status"] == "awaiting_confirmation"
    assert gated["awaiting_confirmation"] is True and gated["completed"] is False
    dup = eng.add_suggestion("Invia email", requires_approval=True,
                             dedupe_key="mail")
    assert dup["deduplicated"] is True
    executed = []
    out = eng.run_autonomous_suggestions(
        lambda s: executed.append(s["id"]) or {"ok": True})
    assert executed == [auto["id"]]  # awaiting mai eseguito dal tick
    assert eng.get_suggestion(auto["id"])["status"] == "completed"
    assert eng.get_suggestion(gated["id"])["status"] == "awaiting_confirmation"
    # approvazione senza executor: non completato
    approved = eng.approve_suggestion(gated["id"])
    assert approved["executed"] is False
    assert eng.get_suggestion(gated["id"])["completed"] is False
    done = eng.approve_suggestion(gated["id"], executor=lambda s: {"ok": True})
    assert done["ok"] and eng.get_suggestion(gated["id"])["status"] == "completed"
    # idempotente: riapprovare un completato non riesegue
    again = eng.approve_suggestion(gated["id"],
                                   executor=lambda s: (_ for _ in ()).throw(
                                       AssertionError("rieseguito")))
    assert again["deduplicated"] is True


def test_tick_briefing_anomalie_incompleti(engine):
    eng, _, _ = engine
    eng.configure_briefings(morning="08:00", evening="21:00")
    out = eng.tick(now=ts_at(8, 10), context=CTX)
    assert [b["kind"] for b in out["briefings"]] == ["morning"]
    assert out["anomalies"]  # anomalia + servizio + automazione fallita
    kinds = {n["kind"] for n in eng.list_notices(limit=50)}
    assert {"anomaly", "service", "automation", "briefing"} <= kinds
    sugg = eng.list_suggestions(limit=50)
    by_action = {s["action"].get("id"): s for s in sugg}
    assert by_action["run1"]["requires_approval"] is True
    assert by_action["run2"]["requires_approval"] is False
    assert "run3" not in by_action  # completato: nessun suggerimento
    assert out["awaiting_confirmation"] >= 1
    # secondo tick: briefing dedupe, suggerimenti dedupe
    out2 = eng.tick(now=ts_at(8, 20), context=CTX)
    assert out2["briefings"] == []
    assert len(eng.list_suggestions(limit=50)) == len(sugg)


def test_notifiche_awaiting_separato_da_completed(engine):
    eng, _, _ = engine
    notif = Notifications(eng)
    approval = notif.notify_approval_needed("Consegna 1")
    assert approval["status"] == "awaiting_confirmation"
    assert approval["completed"] is False
    assert approval["awaiting_confirmation"] is True
    done = notif.notify_work_done("Deploy", ok=True)
    assert done["status"] == "completed" and done["completed"] is True
    failed = notif.notify_work_done("Backup", ok=False)
    assert failed["status"] == "failed" and failed["completed"] is False
    history = notif.history(status="awaiting_confirmation")
    assert len(history) == 1 and history[0]["completed"] is False
    # acknowledge non chiude un awaiting
    ack = eng.acknowledge_notice(history[0]["id"])
    assert ack["acknowledged"] is False
    assert ack["status"] == "awaiting_confirmation"
    st = eng.status()
    assert st["awaiting_confirmation"] == 0  # suggerimenti, non avvisi
    assert st["notices_by_status"]["awaiting_confirmation"] == 1


def test_worker_riprende_sospesi_e_tick_proattivo(engine, tmp_path):
    eng, _, _ = engine
    eng.configure_briefings(morning="00:00", evening="23:59")
    queue = TaskQueue(tmp_path / "q.sqlite3")
    task = queue.enqueue("reminder", {"title": "x", "body": "y"})
    claimed = queue.claim_due()
    queue.finish(claimed["id"], {"ok": False, "suspended": True,
                                 "retry_after_seconds": 0}, ok=False)

    class Core:
        pass

    core = Core()
    core.queue, core.proactive = queue, eng
    core.notifications = Notifications(eng)
    out = CloudWorker(core).run_once()
    assert out["resumed_queue"]["count"] == 1
    assert any(p["id"] == task["id"] and p["status"] == "done"
               and p["completed"] for p in out["processed"])
    assert out["proactive_tick"] is not None
    assert eng.get_briefing("morning") is not None


def test_orchestrator_awaiting_non_completato_ne_rieseguito(tmp_path):
    from jarvis.system.orchestrator import Orchestrator
    from jarvis.system.tools import ToolRegistry
    from jarvis.system.workspace import Workspace
    from jarvis.system.security import SecurityEngine

    db = str(tmp_path / "o.sqlite3")
    memory = MemoryEngine(db)
    security = SecurityEngine(str(tmp_path / "audit.jsonl"))
    workspace = Workspace(db, memory, security)
    tools = ToolRegistry(db, memory=memory, workspace=workspace,
                         security=security, sandbox_dir=tmp_path / "files")
    orch = Orchestrator(db, tools, workspace=workspace, memory=memory,
                        security=security)
    # workspace_delete è sensibile: richiede conferma
    item = workspace.create_item("note", "Da cancellare", body="x")
    submitted = orch.submit("executive-manager",
                            f"cancella nota {item['id']}", idempotency_key="del-1")
    # piano deterministico potrebbe non riconoscere: forza run awaiting a mano
    run_id = submitted["run"]["id"]
    orch._set_run(run_id, status="awaiting_confirmation")
    out = orch.execute_run(run_id)
    assert out["needs_confirmation"] is True
    assert out["completed"] is False and out["awaiting_confirmation"] is True
    assert orch.get_run(run_id)["status"] == "awaiting_confirmation"
    assert orch.process_due()["processed"] == []  # mai processata da sola
    cp = orch.checkpoint(run_id)
    assert cp["awaiting_confirmation"] is True and cp["completed"] is False
    incomplete = orch.incomplete_runs()
    assert incomplete["awaiting_confirmation"]
    assert orch.status()["awaiting_confirmation"] == 1
    assert orch.status()["completed"] == 0


def test_orchestrator_sospeso_quota_e_ripresa(tmp_path):
    from jarvis.system.orchestrator import Orchestrator
    from jarvis.system.tools import ToolRegistry
    from jarvis.system.workspace import Workspace
    from jarvis.system.security import SecurityEngine

    db = str(tmp_path / "o2.sqlite3")
    memory = MemoryEngine(db)
    security = SecurityEngine(str(tmp_path / "audit.jsonl"))
    workspace = Workspace(db, memory, security)
    tools = ToolRegistry(db, memory=memory, workspace=workspace,
                         security=security, sandbox_dir=tmp_path / "files")
    state = {"suspended": True}

    def chat_fn(messages, goal, task):
        if state["suspended"]:
            return {"ok": False, "suspended": True, "queue_suggested": True,
                    "retry_after_seconds": 0, "error": "quota esaurita"}
        return {"ok": True, "provider": "fake", "model": "m",
                "content": '{"version":1,"objective":"nota","nodes":['
                           '{"id":"n1","title":"nota","agent":"executive-manager",'
                           '"kind":"tool","tool":"workspace_create",'
                           '"args":{"section":"note","title":"Ripresa ok",'
                           '"body":"fatto"},"depends_on":[],"why":"nota",'
                           '"success_criteria":["nota creata"],'
                           '"risk":"write","needs_authorization":false}],'
                           '"verification":{"pass_threshold":0.7,"rubric":['
                           '{"id":"r1","criterion":"nota creata",'
                           '"required":true,"weight":1}]}}'}

    orch = Orchestrator(db, tools, workspace=workspace, memory=memory,
                        security=security, chat_fn=chat_fn,
                        llm_available_fn=lambda: True)
    run_id = orch.submit("executive-manager", "crea nota Ripresa ok")["run"]["id"]
    out = orch.execute_run(run_id)
    assert out["suspended"] is True and out["completed"] is False
    assert orch.get_run(run_id)["status"] == "suspended"
    state["suspended"] = False
    processed = orch.process_due()["processed"]
    assert processed and processed[0]["completed"] is True
    assert orch.get_run(run_id)["status"] == "completed"
