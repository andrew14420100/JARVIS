"""Collaudo memoria avanzata: provenienza, contraddizioni, KG, contesto chat."""
from jarvis.system.conversation import ConversationEngine
from jarvis.system.memory_engine import MemoryEngine, extract_fact, reliability_of
from jarvis.system.workspace import Workspace


def mem(tmp_path):
    m = MemoryEngine(str(tmp_path / "jarvis.db"))
    m.seed_real_projects()
    return m


def test_provenance_and_reliability(tmp_path):
    m = mem(tmp_path)
    saved = m.add("Andrea studia a UniMarconi", source="user", confidence=1.0,
                  created_by="andrea")
    assert saved["source"] == "user" and saved["created_by"] == "andrea"
    assert saved["reliability"] == 1.0
    web = m.add("Notizia letta sul web su UniMarconi", source="web",
                confidence=0.9, created_by="agent:research-agent")
    assert web["reliability"] == reliability_of("web", 0.9) < saved["reliability"]
    hits = m.search("UniMarconi")
    assert hits[0]["id"] == saved["id"]  # affidabilità pesa nel recupero
    assert hits[0]["retrieval"].startswith("TF-IDF")
    assert "TF-IDF" in hits[0]["semantic_backend"] or \
        "sentence-transformers" in hits[0]["semantic_backend"]


def test_contradiction_needs_approval_then_supersedes(tmp_path):
    m = mem(tmp_path)
    m.add("Il mio colore preferito è il blu", source="user", confidence=1.0,
          created_by="andrea")
    contested = m.add("Il mio colore preferito è il verde", source="agent",
                      created_by="agent:research")
    assert contested["status"] == "contested"
    assert contested["contradiction"]["old_value"] == "il blu"
    # Finché non approva Andrea, il contesto usa solo il fatto attivo.
    hits = m.search("colore preferito")
    assert [h["content"] for h in hits] == ["Il mio colore preferito è il blu"]
    assert m.stats()["contradictions_pending"] == 1
    resolved = m.resolve_contradiction(contested["contradiction"]["id"],
                                       approve=True)
    assert resolved["status"] == "approved"
    assert resolved["active_memory"]["content"].endswith("verde")
    hits = m.search("colore preferito")
    assert [h["content"] for h in hits] == ["Il mio colore preferito è il verde"]
    assert m.stats()["by_status"] == {"active": 1, "superseded": 1}


def test_contradiction_rejected_keeps_original(tmp_path):
    m = mem(tmp_path)
    m.add("Preferisco le risposte brevi", source="user", created_by="andrea")
    contested = m.add("Preferisco le risposte lunghissime", source="web")
    assert contested["status"] == "contested"
    m.resolve_contradiction(contested["contradiction"]["id"], approve=False)
    hits = m.search("risposte preferisco")
    assert hits and "brevi" in hits[0]["content"]
    assert m.get(contested["id"])["status"] == "rejected"


def test_same_fact_is_confirmation_not_contradiction(tmp_path):
    m = mem(tmp_path)
    m.add("Il mio colore preferito è il blu", source="user")
    again = m.add("Il mio colore preferito è il blu", source="agent")
    assert again["status"] == "active" and "contradiction" not in again


def test_fact_extraction_declared_patterns():
    assert extract_fact("La mia università è UniMarconi") == \
        ("andrea", "università", "UniMarconi")
    assert extract_fact("Oggi piove forte a Roma") is None


def test_memory_survives_restart_and_kg_context(tmp_path):
    db = str(tmp_path / "jarvis.db")
    m = MemoryEngine(db)
    m.seed_real_projects()
    m.add("Il progetto JARVIS usa provider gratuiti in rotazione",
          category="project", source="user", created_by="andrea")
    # Nuova istanza sullo stesso DB = riavvio processo/server.
    m2 = MemoryEngine(db)
    hits = m2.search("JARVIS provider gratuiti")
    assert hits and "rotazione" in hits[0]["content"]
    recall = m2.contextual_recall("progetto JARVIS")
    assert recall["memories"]
    assert any("JARVIS" in line for line in recall["graph"]["lines"])
    assert recall["graph"]["nodes"]


def test_chat_context_injects_memory_kg_and_approved_learning(tmp_path):
    db = str(tmp_path / "jarvis.db")
    m = MemoryEngine(db)
    m.seed_real_projects()
    m.add("Andrea preferisce risposte brevi e dirette in italiano",
          category="preference", source="user", confidence=1.0,
          created_by="andrea")
    ws = Workspace(db, m)
    learning = ws.add_learning(
        "Stile risposte studio",
        "Per lo studio italiano rispondi con esempi numerati brevi",
        source="correzione Andrea")
    ws.learning_action(learning["id"], "approve")
    conv = ConversationEngine(db, m)
    thread = conv.ensure_thread(title_hint="studio")
    conv.add_message(thread["id"], "user",
                     "Come preferisce le risposte Andrea per lo studio italiano nel progetto JARVIS?")
    messages, stats = conv.build_context(
        thread["id"],
        "Come preferisce le risposte Andrea per lo studio italiano nel progetto JARVIS?",
        persona="Sei JARVIS.")
    system = messages[0]["content"]
    assert "risposte brevi" in system
    assert "fonte: user" in system  # provenienza nel contesto
    assert "esempi numerati" in system  # auto-learning approvato consumato
    assert "Knowledge Graph" in system
    assert stats["memories_used"] >= 1
    assert stats["learnings_used"] == 1
    assert stats["graph_lines_used"] >= 1
    # Learning non approvato: non entra nel contesto.
    ws.add_learning("Studio italiano segreto",
                    "Per lo studio italiano usa sempre le maiuscole",
                    source="proposta")
    messages2, stats2 = conv.build_context(
        thread["id"], "studio italiano risposte", persona="Sei JARVIS.")
    assert "maiuscole" not in messages2[0]["content"]
    assert stats2["learnings_used"] == 1
