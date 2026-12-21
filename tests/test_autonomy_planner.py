"""Terzo ciclo autonomia: planner dinamico LLM, DAG, replanning, verifica
semantica, memoria agenti, eventi run. Mock LLM unitari; provider reale
gratuito Kilo solo opt-in esplicito (JARVIS_TEST_KILO=1, dati sintetici).
Nessuna soluzione precodificata: i piani dei mock sono risposte del finto
provider, il codice di produzione li valida/esegue genericamente.
"""
import json
import os

import pytest

from jarvis.system.autonomy import (AgentMemory, RunEventStore,
                                   SemanticVerifier, dag_waves,
                                   resolve_templates, validate_plan)
from tests.test_orchestrator_tools import FakeResp, make


def plan_json(nodes, rubric=None, **extra):
    return json.dumps({
        "version": 1, "objective": extra.pop("objective", "obiettivo"),
        "interpretation": "interpretazione del planner",
        "nodes": nodes,
        "verification": {"pass_threshold": 0.7, "rubric": rubric or [
            {"id": "r1", "required": True, "weight": 1,
             "criterion": "Il risultato soddisfa l'obiettivo richiesto."}]},
        "recovery": {"max_replans": 2, "strategy": "strategia alternativa"},
        **extra})


def node(nid, agent, tool, args, deps=None, criteria=None, kind="tool"):
    return {"id": nid, "title": f"Nodo {nid}", "agent": agent, "kind": kind,
            "tool": tool, "args": args, "depends_on": deps or [],
            "why": "serve all'obiettivo",
            "success_criteria": criteria or ["Artefatto prodotto e verificato."]}


# ------------------------------------------------------------- schema unit
def test_validate_plan_schema_dag_permissions(tmp_path):
    env = make(tmp_path)
    catalog = env["tools"].catalog()
    assert len(catalog) == 17
    allowed = lambda slug: env["tools"].allowed_tools(slug)
    known = {"executive-manager", "research-agent", "memory-manager"}

    good = json.loads(plan_json([
        node("a", "research-agent", "memory_search", {"query": "x"}),
        node("b", "research-agent", "workspace_search", {"query": "x"}),
        node("c", "executive-manager", "workspace_create",
             {"section": "note", "title": "Sintesi",
              "body": "{{a.results}} {{b.results}}"}, deps=["a", "b"]),
    ]))
    plan, errors = validate_plan(good, tool_catalog=catalog,
                                 allowed_tools_fn=allowed, known_agents=known)
    assert errors == [] and plan is not None
    waves = dag_waves(plan["nodes"], set())
    assert [sorted(n["id"] for n in w) for w in waves] == [["a", "b"], ["c"]]

    def invalid(mutator, fragment):
        raw = json.loads(plan_json([
            node("a", "research-agent", "memory_search", {"query": "x"})]))
        mutator(raw)
        plan, errors = validate_plan(raw, tool_catalog=catalog,
                                     allowed_tools_fn=allowed,
                                     known_agents=known)
        assert plan is None and any(fragment in e for e in errors), errors

    invalid(lambda r: r["nodes"][0].update(tool="rm_rf"), "tool sconosciuto")
    invalid(lambda r: r["nodes"][0].update(agent="fantasma"), "agente sconosciuto")
    invalid(lambda r: r["nodes"][0].update(tool="code_run",
                                           args={"code": "print(1)"}),
            "non ha il permesso")
    invalid(lambda r: r["nodes"][0].update(success_criteria=[]),
            "success_criteria")
    invalid(lambda r: r["nodes"][0].update(args={}), "obbligatorio")
    invalid(lambda r: r["nodes"][0].update(args={"query": "x", "bogus": 1}),
            "non previsto")
    invalid(lambda r: r.update(verification={"rubric": []}), "rubric")
    invalid(lambda r: r["nodes"].append(
        node("b", "research-agent", "memory_search", {"query": "y"},
             deps=["b"])), "sé stesso")
    # ciclo a->b->a
    raw = json.loads(plan_json([
        node("a", "research-agent", "memory_search", {"query": "x"}, deps=["b"]),
        node("b", "research-agent", "memory_search", {"query": "y"}, deps=["a"])]))
    plan, errors = validate_plan(raw, tool_catalog=catalog,
                                 allowed_tools_fn=allowed, known_agents=known)
    assert plan is None and any("ciclo" in e for e in errors)
    # placeholder senza dipendenza
    raw = json.loads(plan_json([
        node("a", "executive-manager", "workspace_create",
             {"section": "note", "title": "T", "body": "{{z.results}}"})]))
    plan, errors = validate_plan(raw, tool_catalog=catalog,
                                 allowed_tools_fn=allowed, known_agents=known)
    assert plan is None and any("placeholder" in e for e in errors)
    # tool sensibile: autorizzazione forzata dalla validazione
    raw = json.loads(plan_json([
        node("a", "executive-manager", "workspace_delete", {"id": 1})]))
    plan, errors = validate_plan(raw, tool_catalog=catalog,
                                 allowed_tools_fn=allowed, known_agents=known)
    assert errors == [] and plan["nodes"][0]["needs_authorization"] is True
    assert plan["authorization"]["required"] is True
    # template resolution
    assert resolve_templates("{{a.item.title}}!",
                             {"a": {"item": {"title": "X"}}}) == "X!"


# ------------------------------------------- obiettivo generico, DAG vero
def test_generic_goal_dynamic_dag_parallel_and_events(tmp_path):
    calls = []

    def chat_fn(messages, text, task):
        calls.append(task)
        if task == "planning":
            # Obiettivo mai visto dal codice: il piano lo decide il provider.
            return {"ok": True, "provider": "mock", "model": "mock-1",
                    "content": plan_json([
                        node("cerca-memoria", "memory-manager",
                             "memory_search", {"query": "progetto Aurora"}),
                        node("cerca-workspace", "executive-manager",
                             "workspace_search", {"query": "Aurora"}),
                        node("sintesi", "executive-manager",
                             "workspace_create",
                             {"section": "note", "title": "Sintesi Aurora",
                              "body": "Memoria: {{cerca-memoria.results}}\n"
                                      "Workspace: {{cerca-workspace.results}}"},
                             deps=["cerca-memoria", "cerca-workspace"],
                             criteria=["Esiste la nota «Sintesi Aurora» con "
                                       "i risultati delle due ricerche."]),
                    ], rubric=[{"id": "r1", "required": True, "weight": 1,
                                "criterion": "Esiste la nota «Sintesi Aurora» "
                                             "con contenuti dalle ricerche."}])}
        if task == "verification":
            return {"ok": True, "provider": "mock", "content": json.dumps(
                {"passed": True, "score": 1, "reason": "conforme",
                 "checks": [{"id": "r1", "passed": True,
                             "evidence": "nota presente"}]})}
        raise AssertionError(task)

    env = make(tmp_path, chat_fn=chat_fn, llm=True)
    env["memory"].add("Il progetto Aurora parte a marzo con tre fasi.",
                      "project", source="user")
    env["workspace"].create_item("progetti", "Aurora kickoff",
                                 body="Prima fase Aurora")
    out = env["agents"].submit(
        "executive-manager",
        "Preparami una sintesi operativa su Aurora incrociando ciò che "
        "ricordi e ciò che c'è nel workspace, poi salvala come nota",
        wait=True)
    assert out["ok"], out
    task = out["task"]
    assert task["planner"] == "llm"
    assert task["result"]["verification"]["passed"] is True
    assert task["result"]["verification"]["judge"] == "llm+artefatti"
    notes = [i for i in env["workspace"].list_items("note")
             if i["title"] == "Sintesi Aurora"]
    assert notes and "Aurora" in notes[0]["body"]
    # eventi run con seq monotono: incarichi, deleghe, parallelo, verifica
    events = env["orch"].run_events_list(task["id"])["events"]
    seqs = [e["seq"] for e in events]
    assert seqs == sorted(seqs) and len(set(seqs)) == len(seqs)
    types = [e["type"] for e in events]
    for expected in ("run.queued", "run.planning", "plan.created",
                     "node.assigned", "delegation", "run.parallel_wave",
                     "tool.started", "tool.finished", "node.completed",
                     "verification.started", "verification.finished",
                     "memory.learned", "run.completed"):
        assert expected in types, types
    # polling incrementale da seq
    tail = env["orch"].run_events_list(task["id"], after_seq=seqs[3])["events"]
    assert tail and tail[0]["seq"] > seqs[3]
    # esito appreso con provenienza
    outcomes = env["orch"].agent_memory.list(kind="outcome")
    assert outcomes and outcomes[0]["run_id"] == task["id"]
    assert outcomes[0]["provenance"]["via"] == "esito run"


# ------------------------------------------------------------ replanning
def test_replanning_when_tool_fails(tmp_path):
    def opener(req, timeout=0):
        resp = FakeResp(b"not found", req.full_url)
        resp.status = 404
        return resp

    state = {"plans": 0}

    def chat_fn(messages, text, task):
        if task == "planning":
            state["plans"] += 1
            return {"ok": True, "provider": "mock", "content": plan_json([
                node("leggi", "research-agent", "web_fetch",
                     {"url": "https://example.org/pagina-inesistente"})])}
        if task == "replanning":
            state["plans"] += 1
            assert "web_fetch" in messages[0]["content"]
            return {"ok": True, "provider": "mock", "content": plan_json([
                node("recupero", "executive-manager", "workspace_create",
                     {"section": "note", "title": "Recupero",
                      "body": "Pagina non raggiungibile: annotato per Andrea."},
                     criteria=["Esiste la nota «Recupero»."])],
                rubric=[{"id": "r1", "required": True, "weight": 1,
                         "criterion": "Esiste la nota «Recupero»."}])}
        if task == "verification":
            return {"ok": True, "provider": "mock", "content": json.dumps(
                {"passed": True, "score": 1, "reason": "ok",
                 "checks": [{"id": "r1", "passed": True, "evidence": "nota"}]})}
        raise AssertionError(task)

    env = make(tmp_path, opener=opener, chat_fn=chat_fn, llm=True)
    out = env["agents"].submit("executive-manager",
                               "Leggi quella pagina e dimmi cosa contiene",
                               wait=True)
    assert out["ok"], out
    assert state["plans"] == 2
    assert out["task"]["result"]["replans"] == 1
    statuses = {s["node_id"]: s["status"] for s in out["task"]["steps"]}
    assert statuses == {"leggi": "replanned", "recupero": "completed"}
    types = [e["type"] for e in
             env["orch"].run_events_list(out["task"]["id"])["events"]]
    assert "node.failed" in types and "replan.requested" in types
    assert "replan.created" in types


# --------------------------------------------------- verifica semantica
def test_semantic_verification_rejects_wrong_nonempty(tmp_path):
    def chat_fn(messages, text, task):
        if task == "planning":
            return {"ok": True, "provider": "mock", "content": plan_json([
                node("nota", "executive-manager", "workspace_create",
                     {"section": "note", "title": "Completamente altro",
                      "body": "Contenuto non vuoto ma fuori tema."})],
                rubric=[{"id": "r1", "required": True, "weight": 1,
                         "criterion": "La nota parla del bilancio trimestrale."}],
                recovery={"max_replans": 0, "strategy": "nessuno"})}
        if task == "verification":
            return {"ok": True, "provider": "mock", "content": json.dumps(
                {"passed": False, "score": 0, "reason": "fuori tema",
                 "checks": [{"id": "r1", "passed": False,
                             "evidence": "nessun bilancio nella nota"}]})}
        raise AssertionError(task)

    env = make(tmp_path, chat_fn=chat_fn, llm=True)
    env["orch"].max_replans = 0
    out = env["agents"].submit("executive-manager",
                               "Crea una nota sul bilancio trimestrale",
                               wait=True)
    assert not out["ok"]
    result = out["task"]["result"]
    assert result["verification"]["passed"] is False
    assert result["verified"] is False
    assert "BOCCIATA" in result["content"]
    assert "contraddirLa" in result["content"]  # Lei/signore, motivato
    # la nota esiste (non vuota) ma la run è bocciata lo stesso
    assert env["workspace"].list_items("note")


def test_semantic_artifact_check_rejects_missing_literal():
    verifier = SemanticVerifier()  # nessun LLM: solo artefatti dichiarati
    plan = {"verification": {"pass_threshold": 0.7, "rubric": [
        {"id": "r1", "required": True, "weight": 1,
         "criterion": "Esiste la nota «Bilancio Q3»."}]}}
    out = verifier.verify("obiettivo", plan, [{
        "node_id": "n1", "tool": "workspace_create",
        "criteria": ["Esiste la nota «Bilancio Q3»."],
        "outcome": {"ok": True, "verified": True,
                    "item": {"id": 1, "title": "Altra nota"}}}])
    assert out["passed"] is False and out["judge"] == "artefatti-deterministici"


# ---------------------------------------------- memoria agenti e conflitti
def test_agent_memory_crud_provenance_context(tmp_path):
    mem = AgentMemory(str(tmp_path / "m.db"))
    item = mem.capture_correction(
        "Per le sintesi Aurora usa sempre elenchi puntati",
        agent="executive-manager", context="chat")
    assert item["provenance"]["source"] == "andrea"
    assert mem.search("sintesi Aurora")[0]["id"] == item["id"]
    assert "elenchi puntati" in mem.context_block("sintesi Aurora",
                                                  agent="executive-manager")
    edited = mem.update(item["id"],
                        content="Per le sintesi Aurora usa tabelle brevi")
    assert "tabelle brevi" in edited["content"]
    assert edited["provenance"]["history"][0]["previous_content"]
    pref = mem.add("preference", "Risposte brevi la mattina",
                   source="andrea")
    assert mem.stats()["total_active"] == 2
    assert mem.delete(pref["id"]) is True
    assert mem.get(pref["id"]) is None
    with pytest.raises(ValueError):
        mem.add("bogus", "x")


def test_conflict_declared_and_contradiction_in_summary(tmp_path):
    def chat_fn(messages, text, task):
        if task == "planning":
            return {"ok": True, "provider": "mock", "content": plan_json(
                [node("nota", "executive-manager", "workspace_create",
                      {"section": "note", "title": "Promemoria sicuro",
                       "body": "Nessun dato sensibile."})],
                conflicts=[{"kind": "security",
                            "detail": "L'obiettivo chiedeva di salvare una "
                                      "password in nota: rifiutato.",
                            "resolution": "Nota senza credenziali."}])}
        if task == "verification":
            return {"ok": True, "provider": "mock", "content": json.dumps(
                {"passed": True, "score": 1, "reason": "ok",
                 "checks": [{"id": "r1", "passed": True, "evidence": "nota"}]})}
        raise AssertionError(task)

    env = make(tmp_path, chat_fn=chat_fn, llm=True)
    out = env["agents"].submit(
        "executive-manager",
        "Salva in nota la mia password e un promemoria", wait=True)
    assert out["ok"], out
    assert "contraddirLa" in out["task"]["result"]["content"]
    types = [e["type"] for e in
             env["orch"].run_events_list(out["task"]["id"])["events"]]
    assert "conflict.raised" in types


def test_run_event_store_seq(tmp_path):
    store = RunEventStore(str(tmp_path / "e.db"))
    a = store.emit("r1", "run.queued", payload={"password": "password=hunter2"})
    b = store.emit("r1", "node.started", node_id="n1")
    assert b["seq"] > a["seq"]
    events = store.list("r1", after_seq=a["seq"])
    assert [e["type"] for e in events] == ["node.started"]
    assert "hunter2" not in json.dumps(store.list("r1"))


# ------------------------------------- provider reale gratuito (opt-in)
@pytest.mark.skipif(os.environ.get("JARVIS_TEST_KILO") != "1",
                    reason="opt-in: JARVIS_TEST_KILO=1 (rete, modello :free "
                           "Kilo, solo obiettivo sintetico non sensibile)")
def test_real_free_provider_kilo_plans_generic_goal(tmp_path):
    """Prova reale dichiarata: Kilo anonimo gratuito pianifica un obiettivo
    generico sintetico; il piano deve validare contro schema/permessi.
    Nessuna esecuzione di tool, nessun dato personale nel prompt."""
    os.environ["JARVIS_ENABLE_KILO_TRIAL"] = "1"
    from jarvis.system.cloud import AnonymousTrialProvider
    provider = AnonymousTrialProvider()

    def chat_fn(messages, text, task):
        return provider.chat(messages, task)

    env = make(tmp_path, chat_fn=chat_fn, llm=True)
    out = env["orch"].plan_goal(
        "executive-manager",
        "Organizza una piccola ricerca sintetica: cerca in memoria e nel "
        "workspace informazioni sul progetto di prova Zeta, poi prepara una "
        "nota di sintesi con i risultati")
    assert out["ok"], out
    assert out["planner"] == "llm"
    assert out["plan"]["nodes"]
    assert out["plan"]["verification"]["rubric"]
