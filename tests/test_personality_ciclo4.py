"""Personalità ciclo 4: Lei/signore naturale, riferimenti impliciti, cambi
argomento, correzioni, interruzioni, richieste complesse, memoria con
provenienza citabile, contraddizione motivata, conversazione mentre gli
agenti lavorano in background (frasi umane, mai nomi tecnici).

Provider sempre finto (mock unitario dichiarato), DB sempre temporaneo.
Nessuna prova con provider reale: nessuna credenziale toccata in questo ciclo.
"""
from __future__ import annotations

import pytest

from jarvis.system.conversation import (
    STYLE_GUIDE, ConversationEngine, analyze_turn, describe_background_jobs,
    human_event_text, human_status_text, persona_with_style)
from jarvis.system.core import JarvisCore
from jarvis.system.memory_engine import MemoryEngine, provenance_label
from jarvis.system.router import PERSONA


class FakeProvider:
    def __init__(self, reply="Fatto, senza fronzoli."):
        self.reply = reply
        self.calls = []

    def chat(self, messages, text, task="conversation"):
        self.calls.append({"messages": messages, "text": text, "task": task})
        return {"ok": True, "content": self.reply, "provider": "fake",
                "model": "fake-1", "source": "cloud"}


def make_core(tmp_path, **conv_kwargs):
    db = str(tmp_path / "jarvis.sqlite3")
    memory = MemoryEngine(db)
    conv = ConversationEngine(db, memory, **conv_kwargs)
    core = JarvisCore(db_path=db, audit_path=str(tmp_path / "audit.jsonl"),
                      models_dir=str(tmp_path / "models"), conversation=conv)
    conv.memory = core.memory
    fake = FakeProvider()
    core.providers.chat = fake.chat  # type: ignore[method-assign]
    return core, fake


# ------------------------------------------------------------ guida di stile
def test_guida_stile_lei_signore_con_misura_e_tutti_i_casi():
    guide = STYLE_GUIDE.lower()
    assert "lei" in guide
    assert "al massimo una volta per risposta" in guide  # signore non a ogni frase
    assert "mai a ogni frase" in guide
    for tema in ("riferimenti impliciti", "cambio di argomento", "correzione",
                 "interruzione", "richiesta complessa", "provenienza",
                 "contraddizione", "background", "chatbot"):
        assert tema in guide, tema
    assert "dissentire" in guide  # contraddizione motivata, non accondiscendenza
    assert "non inventi ricordi" in guide


def test_persona_con_stile_senza_duplicati_e_versione_breve():
    merged = persona_with_style(PERSONA)
    assert merged.startswith(PERSONA) and "Stile JARVIS:" in merged
    assert persona_with_style(merged) == merged  # mai duplicata
    short = persona_with_style(PERSONA, short=True)
    assert len(short) < len(merged) and "signore" in short.lower()
    assert persona_with_style(None).startswith("Stile JARVIS:")
    assert persona_with_style("") == persona_with_style(None)


# ------------------------------------------------- eventi tecnici -> umano
@pytest.mark.parametrize("event,payload,atteso", [
    ("orchestrator.step_working", {"agent": "software-developer",
                                   "title": "Correggere il player"},
     "sviluppatore"),
    ("node.started", {"agent": "researcher", "title": "Fonti trailer"}, "ricercatore"),
    ("run.queued", {"goal": "Aggiornare il catalogo"}, "in attesa di partire"),
    ("run.planning", {}, "piano di lavoro"),
    ("plan.created", {}, "Piano pronto"),
    ("authorization.required", {"goal": "Pubblicare in produzione"},
     "sua approvazione"),
    ("run.retry_wait", {}, "riprovo tra poco"),
    ("verification.started", {}, "verificando il risultato"),
    ("run.completed", {"goal": "Backup"}, "completato"),
    ("run.failed", {}, "non riuscito"),
    ("agent.task.started", {"agent": "personal-assistant"}, "assistente personale"),
    ("tool.started", {"tool": "web_search"}, "cercare sul web"),
    ("queued", {}, "in attesa di partire"),
    ("awaiting_confirmation", {}, "sua approvazione"),
])
def test_eventi_tecnici_diventano_frasi_umane(event, payload, atteso):
    text = human_event_text(event, payload)
    assert atteso in text
    assert event not in text  # mai il nome tecnico ad Andrea
    assert "_" not in text and "orchestrator" not in text


def test_evento_sconosciuto_mai_nome_tecnico():
    text = human_event_text("orchestrator.qualcosa_di_nuovo", {"goal": "X"})
    assert "orchestrator" not in text and "qualcosa_di_nuovo" not in text
    assert "incarico" in text.lower()


def test_stato_e_descrizione_incarichi_con_progresso():
    assert "in corso" in human_status_text("working", "Rilascio", "software-developer")
    lines = describe_background_jobs([
        {"goal": "Aggiornare doveguardarlo.eu", "status": "working",
         "agent": "software-developer",
         "steps": [{"status": "completed", "title": "Analisi"},
                   {"status": "working", "title": "Correggere hover"},
                   {"status": "pending", "title": "Verifica"}]},
        {"goal": "Pubblicare", "status": "awaiting_confirmation", "agent": "core"},
    ])
    assert "1/3 parti completate" in lines[0] and "Correggere hover" in lines[0]
    assert "sua approvazione" in lines[1]
    assert describe_background_jobs(None) == []
    assert describe_background_jobs([{"status": "working"}], limit=0) == []


# ------------------------------------------------------------ analisi turno
@pytest.mark.parametrize("text,flag", [
    ("No, intendevo domani, non oggi", "correction"),
    ("Aspetta, fermati un attimo", "interruption"),
    ("Riprendiamo, dove eravamo rimasti?", "resume"),
    ("Cambiamo argomento, parliamo del Bracelli", "topic_change"),
    ("A proposito, altra cosa: il launcher", "topic_change"),
    ("Fallo come prima, con quello stesso", "implicit_reference"),
    ("Come fai a saperlo? Chi te l'ha detto?", "memory_question"),
    ("Ti ricordi che preferisco risposte brevi?", "memory_question"),
    ("A che punto sono gli agenti in background?", "jobs_question"),
    ("Cosa stanno facendo gli agenti?", "jobs_question"),
])
def test_analisi_turno_flag(text, flag):
    turn = analyze_turn(text, [{"role": "user", "content": "prima"}])
    assert turn["flags"][flag] is True
    assert turn["guidance"]  # ogni flag dà una guida mirata al modello
    assert "euristica" in turn["method"]  # metodo dichiarato, non semantica


def test_richiesta_complessa_e_followup_breve():
    complex_text = ("Prima controlla il sito, poi aggiorna i prezzi; inoltre "
                    "prepara il riepilogo e infine dimmi cosa manca? "
                    "E anche: la scadenza è confermata?")
    assert analyze_turn(complex_text)["flags"]["complex"] is True
    turn = analyze_turn("E quello?", [{"role": "assistant", "content": "x"}])
    assert turn["flags"]["short_followup"] is True
    assert analyze_turn("Grazie")["flags"]["complex"] is False


# ------------------------------------------------- contesto: stile/turno/job
def test_contesto_include_stile_guida_turno_incarichi_umani(tmp_path):
    db = str(tmp_path / "db.sqlite3")
    conv = ConversationEngine(db, MemoryEngine(db))
    tid = conv.create_thread("T")["id"]
    conv.add_message(tid, "user", "Pubblichiamo venerdì")
    conv.add_message(tid, "assistant", "Va bene.")
    conv.add_message(tid, "user", "No, intendevo sabato, correggo")
    messages, stats = conv.build_context(
        tid, "No, intendevo sabato, correggo", persona=PERSONA,
        background_jobs=[{"goal": "Verificare il deploy", "status": "working",
                          "agent": "software-developer"}])
    system = messages[0]["content"]
    assert "Stile JARVIS:" in system and "signore" in system.lower()
    assert "sta correggendo" in system  # guida mirata per questo turno
    assert "Verificare il deploy" in system and "in corso" in system
    assert "orchestrator" not in system and "step_working" not in system
    assert stats["background_jobs_used"] == 1
    assert stats["turn"]["flags"]["correction"] is True


def test_contesto_budget_stretto_resta_entro_budget(tmp_path):
    db = str(tmp_path / "db.sqlite3")
    conv = ConversationEngine(db, MemoryEngine(db), context_token_budget=600,
                              max_context_messages=6)
    tid = conv.create_thread("Lungo")["id"]
    for i in range(40):
        conv.add_message(tid, "user" if i % 2 == 0 else "assistant",
                         f"Messaggio {i} " + "parola " * 60)
    conv.add_message(tid, "user", "Ultima domanda corrente?")
    messages, stats = conv.build_context(tid, "Ultima domanda corrente?",
                                         persona=PERSONA)
    assert stats["tokens_est"] <= 620
    assert "Ultima domanda corrente?" in "\n".join(m["content"] for m in messages)
    assert "Stile JARVIS:" in messages[0]["content"]  # versione breve presente


# --------------------------------------------------- memoria: provenienza
def test_provenienza_citabile_e_fonte_sconosciuta_dichiarata(tmp_path):
    mem = MemoryEngine(str(tmp_path / "db.sqlite3"))
    saved = mem.add("Preferisco risposte brevi e dirette", "preference",
                    source="user", confidence=1.0, created_by="andrea")
    assert "me lo ha detto Lei il" in saved["citation"]
    assert f"memoria #{saved['id']}" in saved["citation"]
    explained = mem.explain_memory(saved["id"])
    assert explained["citation"] == saved["citation"]
    assert "Preferisco risposte brevi" in explained["explanation"]
    assert mem.explain_memory(999999) is None
    unknown = mem.add("Dato senza fonte registrata", "semantic")
    assert "fonte non è registrata" in unknown["citation"]
    assert provenance_label({"source": "web", "created_at": 0}) \
        .startswith("proviene da una fonte web")


def test_recall_vuoto_onesto_e_profilo_progetti_abitudini(tmp_path):
    mem = MemoryEngine(str(tmp_path / "db.sqlite3"))
    mem.seed_real_projects()
    mem.add("Preferisco risposte brevi e dirette", "preference",
            source="user", confidence=1.0, created_by="andrea")
    empty = mem.recall_with_provenance("argomento mai registrato xyzzy")
    assert empty["found"] is False and "non invento" in empty["honest_empty"]
    profile = mem.profile_context()
    labels = [p["label"] for p in profile["projects"]]
    assert any("JARVIS" in label for label in labels)
    assert any("doveguardarlo" in label for label in labels)
    assert profile["habits"] and "me lo ha detto Lei" in profile["habits"][0]["citation"]
    assert any("Progetto noto:" in line for line in profile["lines"])


def test_contraddizione_motivata_decisione_di_andrea(tmp_path):
    mem = MemoryEngine(str(tmp_path / "db.sqlite3"))
    old = mem.add("Il mio colore preferito è il blu", "preference",
                  source="import", confidence=0.6)
    new = mem.add("Il mio colore preferito è il verde", "preference",
                  source="user", confidence=1.0, created_by="andrea")
    assert new["status"] == "contested"  # nessuna sovrascrittura silenziosa
    brief = mem.contradiction_brief(new["contradiction"]["id"])
    assert "Mi permetto di segnalare una contraddizione" in brief["spoken"]
    assert "blu" in brief["spoken"] and "verde" in brief["spoken"]
    assert "me lo ha detto Lei" in brief["spoken"]  # provenienza entrambe
    assert brief["reasons"]  # motivo esplicito (affidabilità/recenza)
    assert "di Andrea" in brief["decision"]
    assert mem.get(old["id"])["status"] == "active"  # resta il vecchio


# ------------------------------------------------------------- core: chat
def test_chat_stato_incarichi_locale_umano_senza_provider(tmp_path):
    core, fake = make_core(tmp_path)
    core.orchestrator.submit("software-developer", "Correggere l'hover delle card")
    out = core.chat("A che punto sono gli agenti in background?")
    assert out["source"] == "stato-incarichi-reale"
    assert "Correggere l'hover delle card" in out["content"]
    assert "in attesa di partire" in out["content"]
    assert "orchestrator" not in out["content"] and "_" not in out["content"]
    assert fake.calls == []  # stato reale locale, nessun provider
    assert out["background_jobs_human"]


def test_chat_conversa_mentre_agenti_lavorano_senza_bloccarsi(tmp_path):
    core, fake = make_core(tmp_path)
    core.orchestrator.submit("software-developer", "Verificare il deploy")
    out = core.chat("Intanto dimmi: che tempo fa a Roma in generale?")
    assert out["ok"] and len(fake.calls) == 1  # conversazione non bloccata
    system = fake.calls[0]["messages"][0]["content"]
    assert "Incarichi in background" in system
    assert "Verificare il deploy" in system
    assert out["background_jobs_human"]
    assert core.background_jobs_human()  # riusabile da UI/API
    assert "incarico" in core.human_event("orchestrator.step_working",
                                          {"title": "Deploy"}).lower()


def test_chat_nessun_incarico_dichiarato(tmp_path):
    core, fake = make_core(tmp_path)
    out = core.chat("Cosa stanno facendo gli agenti?")
    assert "non ci sono incarichi in background" in out["content"]
    assert fake.calls == []


def test_chat_provenienza_memoria_citata_e_vuoto_onesto(tmp_path):
    core, fake = make_core(tmp_path)
    core.memory.add("Preferisco risposte brevi e dirette", "preference",
                    source="user", confidence=1.0, created_by="andrea")
    out = core.chat("Ti ricordi che preferisco risposte brevi?")
    assert out["source"] == "memoria-provenienza"
    assert "me lo ha detto Lei il" in out["content"]
    assert fake.calls == []  # provenienza dai metadati, non dal modello

    core2, fake2 = make_core(tmp_path / "altro")
    out2 = core2.chat("Come fai a saperlo? Chi te l'ha detto?")
    assert "non risulta nulla nella mia memoria" in out2["content"]
    assert fake2.calls == []


def test_chat_richiesta_complessa_non_modello_piccolo(tmp_path):
    core, fake = make_core(tmp_path)
    out = core.chat("Ciao, poi dimmi tutto? E anche il resto?")
    assert out["ok"] and "turn" not in out  # analisi turno interna
    assert fake.calls[0]["task"] == "planning"


def test_chat_correzione_preferenza_proposta_learning(tmp_path):
    core, fake = make_core(tmp_path)
    out = core.chat("No, correggo: d'ora in poi preferisco sempre risposte brevi")
    assert out["ok"] and "turn" not in out  # analisi turno interna
    system = fake.calls[0]["messages"][0]["content"]
    assert "sta correggendo" in system
    proposals = core.workspace.learnings()
    assert proposals and proposals[0]["status"] != "approvato"
    # proposta registrata, approvazione resta di Andrea


def test_degrado_locale_con_incarichi_e_signore_una_volta(tmp_path):
    core, fake = make_core(tmp_path)
    core.orchestrator.submit("software-developer", "Verificare il deploy")
    core.providers.chat = lambda *a, **k: {"ok": False, "error": "quota"}  # type: ignore
    out = core.chat("Domanda mentre gli agenti lavorano")
    assert out["degraded"] is True
    assert "Verificare il deploy" in out["content"]
    assert out["content"].lower().count("signore") == 1
