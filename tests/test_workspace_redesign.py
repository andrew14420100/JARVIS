import tempfile, os
from jarvis.system.workspace import Workspace, SECTIONS

def ws():
    return Workspace(os.path.join(tempfile.mkdtemp(), "t.db"))

def test_sections_and_seed():
    w = ws(); assert len(w.sections()) == 21 and len(SECTIONS) == 21
    assert len(w.agents()) == 13
    assert {p["title"] for p in w.list_items("progetti")} >= {"JARVIS","FlixIT","Università UniMarconi"}

def test_items_crud_search():
    w = ws(); it = w.create_item("note", "Idea prova", body="contenuto")
    assert w.update_item(it["id"], status="fatta")["status"] == "fatta"
    assert w.search("Idea")["items"][0]["id"] == it["id"]
    assert w.delete_item(it["id"]) and w.get_item(it["id"]) is None

def test_org_agent_lifecycle():
    w = ws()
    a = w.upsert_agent("test-agent", "Test Agent", role="Prova")
    assert a["state"] == "ready"
    assert w.set_agent_state("test-agent", "suspended")["state"] == "suspended"
    try:
        w.assign_task("test-agent", "x"); assert False
    except ValueError: pass
    w.set_agent_state("test-agent", "ready")
    assert w.assign_task("test-agent", "Obiettivo")["task"]["status"] == "assegnata"
    assert w.agent_history("test-agent")
    assert w.delete_agent("test-agent")

def test_auto_learning_versions():
    w = ws(); l = w.add_learning("Procedura", "passo 1", source="correzione Andrea")
    assert l["status"] == "proposto"
    l = w.learning_action(l["id"], "revise", "passo 1 migliorato")
    assert l["version"] == 2 and l["previous"] == "passo 1"
    l = w.learning_action(l["id"], "revert"); assert l["procedure"] == "passo 1"
    assert w.learning_action(l["id"], "approve")["status"] == "approvato"

def test_integrations_honest_state(monkeypatch):
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    w = ws(); tg = next(i for i in w.integrations() if i["slug"] == "telegram")
    assert tg["state"] == "BLOCCATA DA CREDENZIALI"
