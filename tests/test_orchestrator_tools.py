"""Collaudo modulo A: tool reali, orchestratore persistente, auto-learning.

Nessuna rete: opener/resolver iniettati. DB temporanei per test.
"""
import io
import json
import sqlite3
import time

import pytest

from jarvis.system.agents import AgentSystem
from jarvis.system.events import EventBus
from jarvis.system.memory_engine import MemoryEngine
from jarvis.system.orchestrator import LearningStore, Orchestrator, deterministic_plan
from jarvis.system.security import SecurityEngine
from jarvis.system.tools import ToolRegistry, assert_public_url, ToolError
from jarvis.system.workspace import Workspace


class FakeResp(io.BytesIO):
    def __init__(self, body: bytes, url: str, ctype="text/html"):
        super().__init__(body)
        self.status = 200
        self._url = url
        self.headers = type("H", (), {"get_content_type": lambda self: ctype})()

    def geturl(self):
        return self._url

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()


def public_resolver(host, port, proto=0):
    return [(2, 1, 6, "", ("93.184.216.34", port))]


def make(tmp_path, autonomy="esecuzione-autorizzata", opener=None, chat_fn=None,
         llm=False):
    db = str(tmp_path / "jarvis.db")
    memory = MemoryEngine(db)
    memory.seed_real_projects()
    security = SecurityEngine(str(tmp_path / "audit.jsonl"))
    workspace = Workspace(db, memory, security)
    workspace.set_autonomy(autonomy)
    notices = []
    notify_fn = lambda t, b, p=2: (notices.append((t, b, p)),
                                   {"ok": True, "delivered": {"in_app": True},
                                    "notice": {"title": t}})[1]
    tools = ToolRegistry(db, memory=memory, workspace=workspace, security=security,
                         notify_fn=notify_fn, autonomy_fn=workspace.autonomy,
                         sandbox_dir=tmp_path / "agent_files",
                         opener=opener, resolver=public_resolver)
    orch = Orchestrator(db, tools, workspace=workspace, memory=memory,
                        security=security, events=EventBus(), chat_fn=chat_fn,
                        llm_available_fn=lambda: llm, notify_fn=notify_fn,
                        retry_base_seconds=0.01)
    agents = AgentSystem(None, memory, security, EventBus(), lambda: {},
                         chat_fn=chat_fn, workspace=workspace, tools=tools,
                         orchestrator=orch, llm_available_fn=lambda: llm)
    orch.agent_profile_fn = agents.profile
    return dict(db=db, memory=memory, security=security, workspace=workspace,
                tools=tools, orch=orch, agents=agents, notices=notices)


# --------------------------------------------------------------------- tool
def test_tool_permissions_autonomy_validation_audit(tmp_path):
    env = make(tmp_path, autonomy="consultazione")
    tools = env["tools"]
    # consultazione: scrittura negata dall'autonomia consumata davvero
    out = tools.execute("coding", "file_write", {"path": "a.txt", "content": "x"})
    assert not out["ok"] and out["error"]["code"] == "autonomy_insufficient"
    # ruolo senza permesso
    out = tools.execute("research", "file_write", {"path": "a.txt", "content": "x"})
    assert out["error"]["code"] == "forbidden"
    # schema: parametro mancante / sconosciuto / tipo errato
    assert tools.execute("coding", "file_write", {"path": "a.txt"})["error"]["code"] == "invalid_args"
    assert tools.execute("coding", "file_read", {"path": "a.txt", "bogus": 1})["error"]["code"] == "invalid_args"
    assert tools.execute("coding", "nope", {})["error"]["code"] == "unknown_tool"
    # audit SQLite di ogni tentativo
    log = tools.audit_log()
    assert len(log) >= 5 and all("tool" in r and "agent" in r for r in log)


def test_tool_file_sandbox_and_code_run_confirmation(tmp_path):
    env = make(tmp_path)
    tools = env["tools"]
    out = tools.execute("software-developer", "file_write",
                        {"path": "sub/nota.txt", "content": "contenuto vero"})
    assert out["ok"] and out["verified"]
    assert tools.execute("software-developer", "file_read",
                         {"path": "sub/nota.txt"})["content"] == "contenuto vero"
    # traversal fuori sandbox rifiutato
    out = tools.execute("software-developer", "file_write",
                        {"path": "../fuori.txt", "content": "x"})
    assert not out["ok"] and out["error"]["code"] == "forbidden"
    # code_run sensibile: prima conferma, poi esecuzione vera in subprocess
    out = tools.execute("software-developer", "code_run", {"code": "print(6*7)"})
    assert out["needs_confirmation"] and out["confirmation"]["token"]
    token = out["confirmation"]["token"]
    out = tools.execute("software-developer", "code_run", {"code": "print(6*7)"},
                        confirmation_token=token)
    assert out["ok"] and out["stdout"].strip() == "42" and out["verified"]
    # token monouso
    out = tools.execute("software-developer", "code_run", {"code": "print(1)"},
                        confirmation_token=token)
    assert out["error"]["code"] == "confirmation_invalid"
    # timeout reale
    out = tools.execute("software-developer", "code_run",
                        {"code": "import time; time.sleep(5)", "timeout": 1},
                        confirmation_token=env["security"].request_confirmation("code_run").token)
    assert out["error"]["code"] == "timeout"


def test_tool_ssrf_and_web_and_github(tmp_path):
    def private_resolver(host, port, proto=0):
        return [(2, 1, 6, "", ("192.168.1.10", port))]
    with pytest.raises(ToolError) as exc:
        assert_public_url("http://interno.example/admin", private_resolver)
    assert exc.value.code == "ssrf_blocked"
    with pytest.raises(ToolError):
        assert_public_url("file:///etc/passwd", public_resolver)

    def opener(req, timeout=0):
        url = req.full_url
        if "duckduckgo" in url:
            html = ('<a class="result__a" href="/l/?uddg=https%3A%2F%2Fexample.org%2Fx">'
                    'Titolo vero</a><a class="result__snippet">Snippet vero</a>')
            return FakeResp(html.encode(), url)
        if "api.github.com" in url and url.endswith("/issues?state=open&per_page=10"):
            return FakeResp(json.dumps(
                [{"number": 7, "title": "Bug vero", "state": "open",
                  "html_url": "https://github.com/a/b/issues/7",
                  "created_at": "2026-12-22", "labels": [{"name": "bug"}]}]).encode(),
                url, "application/json")
        if "api.github.com" in url:
            return FakeResp(json.dumps(
                {"full_name": "a/b", "description": "Repo", "default_branch": "main",
                 "stargazers_count": 3, "open_issues_count": 1, "language": "Python",
                 "pushed_at": "2026-12-22", "html_url": "https://github.com/a/b",
                 "private": False}).encode(), url, "application/json")
        return FakeResp(b"<html><head><title>Pagina</title></head>"
                        b"<body>Contenuto pubblico</body></html>", url)

    env = make(tmp_path, opener=opener)
    tools = env["tools"]
    out = tools.execute("research-agent", "web_search", {"query": "jarvis"})
    assert out["ok"] and out["results"][0]["url"] == "https://example.org/x"
    assert out["results"][0]["snippet"] == "Snippet vero"
    out = tools.execute("research-agent", "web_fetch", {"url": "https://example.org/"})
    assert out["ok"] and "Contenuto pubblico" in out["content"]
    out = tools.execute("software-developer", "github_repo", {"repo": "a/b"})
    assert out["ok"] and out["repo"]["stars"] == 3
    out = tools.execute("software-developer", "github_issues", {"repo": "a/b"})
    assert out["issues"][0]["number"] == 7
    assert tools.execute("software-developer", "github_repo",
                         {"repo": "non valido!"})["error"]["code"] == "invalid_args"


def test_tool_workspace_crud_delete_confirmation_and_notify(tmp_path):
    env = make(tmp_path)
    tools, ws = env["tools"], env["workspace"]
    out = tools.execute("executive-manager", "workspace_create",
                        {"section": "note", "title": "Nota tool", "body": "corpo"})
    assert out["ok"] and out["verified"] and ws.get_item(out["item"]["id"])
    iid = out["item"]["id"]
    out = tools.execute("executive-manager", "workspace_update",
                        {"id": iid, "status": "fatta"})
    assert out["item"]["status"] == "fatta"
    out = tools.execute("executive-manager", "workspace_delete", {"id": iid})
    assert out["needs_confirmation"]
    out = tools.execute("executive-manager", "workspace_delete", {"id": iid},
                        confirmation_token=out["confirmation"]["token"])
    assert out["ok"] and ws.get_item(iid) is None
    out = tools.execute("communication-manager", "notify",
                        {"title": "Ciao", "body": "avviso"})
    assert out["ok"] and env["notices"][-1][0] == "Ciao"
    out = tools.execute("personal-assistant", "calendar_create",
                        {"title": "Dentista", "due": time.time() + 86400})
    assert out["ok"] and ws.list_items("calendario")[0]["title"] == "Dentista"


def test_org_agent_instructions_and_configured_tools(tmp_path):
    env = make(tmp_path)
    ws, agents = env["workspace"], env["agents"]
    ws.upsert_agent("research-agent", "Research Agent", role="Ricerca",
                    instructions="Cita sempre le fonti.",
                    tools=["web_search", "memory_search"], legacy_key="research")
    profile = agents.profile("research-agent")
    assert profile["instructions"] == "Cita sempre le fonti."
    assert env["tools"].allowed_tools(profile) == {"web_search", "memory_search"}
    assert "Cita sempre le fonti" in agents.context_for("research-agent", "x")
    catalog = {a["slug"]: a for a in agents.catalog()}
    assert len(catalog) == 23  # 10 legacy + 13 organigramma, niente collasso
    assert catalog["research-agent"]["configured_tools"] == ["web_search", "memory_search"]


# --------------------------------------------------------------- orchestratore
def test_multi_agent_run_creates_note_and_task_verified(tmp_path):
    env = make(tmp_path)
    out = env["agents"].submit(
        "executive-manager",
        "Crea una nota «Piano studio» con contenuto: ripassare gli integrali "
        "e poi crea un attività per ripassare gli integrali domani",
        wait=True)
    assert out["ok"], out
    task = out["task"]
    assert task["planner"] == "deterministico"
    assert [s["tool"] for s in task["steps"]] == ["workspace_create", "task_create"]
    assert task["steps"][1]["agent"] == "personal-assistant"  # handoff
    assert all(s["status"] == "completed" for s in task["steps"])
    assert env["workspace"].list_items("note")[0]["title"] == "Piano studio"
    assert env["workspace"].list_items("attivita")[0]["due"] is not None
    kinds = [m["kind"] for m in task["messages"]]
    assert "handoff" in kinds and "result" in kinds
    # avviso fine lavoro una volta sola
    assert len(env["notices"]) == 1 and "completato" in env["notices"][0][0]
    env["orch"].execute_run(task["id"])  # già finita: nessun secondo avviso
    assert len(env["notices"]) == 1


def test_run_resume_after_restart_same_db(tmp_path):
    env = make(tmp_path)
    sub = env["orch"].submit("executive-manager",
                             "Crea una nota «Ripresa» con contenuto: dopo riavvio")
    run_id = sub["run"]["id"]
    # Simula crash: run working con lease scaduto, passo mai completato.
    with sqlite3.connect(env["db"]) as c:
        c.execute("UPDATE orch_runs SET status='working',lease_owner='morto',"
                  "lease_expires=? WHERE id=?", (time.time() - 10, run_id))
        c.commit()
    # Nuova istanza sullo stesso DB = nuovo processo.
    env2 = make(tmp_path)
    assert env2["orch"].get_run(run_id)["status"] == "queued"  # recover_stale
    out = env2["orch"].process_due()
    assert out["processed"][0]["ok"]
    run = env2["orch"].get_run(run_id)
    assert run["status"] == "completed"
    notes = [i for i in env2["workspace"].list_items("note")
             if i["title"] == "Ripresa"]
    assert len(notes) == 1  # idempotenza: nessun duplicato
    # checkpoint: rieseguire non duplica
    env2["orch"].execute_run(run_id)
    assert len([i for i in env2["workspace"].list_items("note")
                if i["title"] == "Ripresa"]) == 1


def test_scheduling_tomorrow_and_idempotency(tmp_path):
    env = make(tmp_path)
    out = env["orch"].submit("executive-manager",
                             "Esegui domani: crea una nota «Domani» con contenuto: x",
                             idempotency_key="chiave-1")
    run = out["run"]
    assert run["run_at"] > time.time() + 3600
    again = env["orch"].submit("executive-manager", "altro", idempotency_key="chiave-1")
    assert again["deduplicated"] and again["run"]["id"] == run["id"]
    assert env["orch"].process_due()["processed"] == []  # non dovuta
    assert env["orch"].execute_run(run["id"]).get("scheduled")


def test_retry_backoff_then_success(tmp_path):
    calls = {"n": 0}
    def flaky_opener(req, timeout=0):
        calls["n"] += 1
        if calls["n"] == 1:
            raise ConnectionError("rete giù")
        return FakeResp(b"<html><body>ok ora</body></html>", req.full_url)
    env = make(tmp_path, opener=flaky_opener)
    sub = env["orch"].submit("research-agent", "Leggi https://example.org/pagina")
    out = env["orch"].execute_run(sub["run"]["id"])
    assert out["retry_wait"] and out["retry_in_seconds"] > 0
    time.sleep(0.05)
    out = env["orch"].process_due()
    assert out["processed"][0]["ok"]
    assert env["orch"].get_run(sub["run"]["id"])["status"] == "completed"


def test_parallel_delegation(tmp_path):
    env = make(tmp_path)
    out = env["agents"].run_parallel([
        {"agent": "executive-manager",
         "goal": "Crea una nota «Parallela A» con contenuto: a"},
        {"agent": "personal-assistant",
         "goal": "Crea un attività per chiamare il dentista"},
    ])
    assert out["ok"] and out["completed"] == 2
    titles = [i["title"] for i in env["workspace"].list_items("note")]
    assert "Parallela A" in titles


def test_llm_planner_validated_and_fallback(tmp_path):
    def chat_fn(messages, text, task):
        return {"ok": True, "provider": "fake", "content": json.dumps({"steps": [
            {"tool": "workspace_create", "agent": "executive-manager",
             "args": {"section": "note", "title": "Da LLM", "body": "piano"},
             "why": "richiesta"}]})}
    env = make(tmp_path, chat_fn=chat_fn, llm=True)
    out = env["agents"].submit("executive-manager", "Occupatene tu", wait=True)
    assert out["ok"] and out["task"]["planner"] == "llm"
    assert env["workspace"].list_items("note")[0]["title"] == "Da LLM"

    def bad_chat(messages, text, task):
        return {"ok": True, "content": '{"steps":[{"tool":"rm_rf","args":{}}]}'}
    env2 = make(tmp_path / "b", chat_fn=bad_chat, llm=True)
    out = env2["agents"].submit(
        "executive-manager", "Crea una nota «Fallback» con contenuto: x", wait=True)
    # Terzo ciclo: fallback deterministico SOLO se LLM assente. Con LLM
    # presente e piano invalido dopo le riparazioni: fallimento onesto,
    # nessuna nota creata da regole spacciate per ragionamento.
    assert not out["ok"] and out["task"]["planner"] == "llm"
    assert env2["workspace"].list_items("note") == []


def test_no_llm_no_pattern_honest_failure(tmp_path):
    env = make(tmp_path)
    out = env["agents"].submit("planning", "Fai qualcosa di generico", wait=True)
    assert not out["ok"]
    assert "non invento un piano" in out["task"]["result"]["content"]


def test_confirmation_flow_pauses_run(tmp_path):
    env = make(tmp_path)
    item = env["workspace"].create_item("note", "Da cancellare")
    # Piano LLM che chiede una delete sensibile.
    def chat_fn(messages, text, task):
        return {"ok": True, "content": json.dumps({"steps": [
            {"tool": "workspace_delete", "agent": "executive-manager",
             "args": {"id": item["id"]}, "why": "pulizia"}]})}
    env["orch"].chat_fn = chat_fn
    env["orch"].llm_available_fn = lambda: True
    out = env["agents"].submit("executive-manager", "Pulisci quella nota", wait=True)
    assert out["needs_confirmation"]
    assert env["workspace"].get_item(item["id"]) is not None  # non eseguita
    token = out["task"]["result"]["confirmation"]["token"]
    out2 = env["orch"].execute_run(out["task"]["id"], confirmation_token=token)
    assert out2["ok"] and env["workspace"].get_item(item["id"]) is None


# --------------------------------------------------------------- auto-learning
def test_learning_from_correction_changes_behavior_and_revert(tmp_path):
    env = make(tmp_path)
    store = LearningStore(env["workspace"])
    goal = "Crea una nota «Appunti studio» con contenuto: integrali"
    # Prima della correzione: titolo senza prefisso.
    out = env["agents"].submit("executive-manager", goal, wait=True)
    assert out["ok"]
    assert env["workspace"].list_items("note")[0]["title"] == "Appunti studio"
    # Correzione raccolta e approvata -> il piano cambia davvero.
    learning = store.capture_correction(
        "Le note di studio devono avere prefisso [Studio] nel titolo",
        approve=True)
    assert store.directives(goal)["note_title_prefix"] == "[Studio] "
    assert "[Studio]" in store.context_block(goal)
    plan = deterministic_plan(goal, "executive-manager", store.directives(goal))
    assert plan[0]["args"]["title"] == "[Studio] Appunti studio"
    out = env["agents"].submit(
        "executive-manager",
        "Crea una nota «Appunti studio due» con contenuto: derivate", wait=True)
    assert out["ok"]
    titles = [i["title"] for i in env["workspace"].list_items("note")]
    assert "[Studio] Appunti studio due" in titles
    # Revisione approvata, poi revert: riattiva la versione precedente.
    store.revise(learning["id"],
                 "Le note di studio devono avere prefisso [Uni] nel titolo")
    assert store.directives(goal)["note_title_prefix"] == "[Uni] "
    reverted = store.revert(learning["id"])
    assert reverted["status"] == "approvato"
    assert "[Studio]" in reverted["procedure"]
    assert store.directives(goal)["note_title_prefix"] == "[Studio] "


def test_parse_due_invalid_time_fallback_not_crash():
    # Collaudo avanzato scenario 1: «domani alle 25:99» non deve crashare
    for goal in ("crea una attività domani alle 25:99 per prova",
                 "crea un evento domani alle 9:75 per prova",
                 "crea una attività oggi alle 99:99 per prova"):
        plan = deterministic_plan(goal, "personal-assistant")
        assert plan, goal
