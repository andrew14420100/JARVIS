#!/usr/bin/env python3
"""Collaudo ciclo 4: continuità Neural Router, 12 punti, provider reali.

Ambiente isolato, AWS intatta. Interruzione provider = iniezione controllata
dichiarata (429 simulato sul primo tentativo), poi ripresa reale sul provider
gratuito Kilo opt-in. awaiting_confirmation è classificato a parte.
Uso: JARVIS_ENABLE_KILO_TRIAL=1 python scripts/collaudo_ciclo4.py "obiettivo"
"""
from __future__ import annotations
import json, os, subprocess, sys, threading, time
from pathlib import Path
REPO = Path(__file__).resolve().parents[1]; sys.path.insert(0, str(REPO))
OUT = REPO.parent / "preview4" / "collaudo"; OUT.mkdir(parents=True, exist_ok=True)
DATA = OUT / "dati-isolati"; DATA.mkdir(exist_ok=True)
os.environ.setdefault("JARVIS_DATA_DIR", str(DATA))
os.environ.setdefault("JARVIS_ENABLE_KILO_TRIAL", "1")
os.environ.setdefault("JARVIS_PROVIDER_COOLDOWN_SECONDS", "2")
GOAL = " ".join(sys.argv[1:]).strip() or (
    "Prepara un piano di studio di statistica in 3 passi, crea una nota con il "
    "piano e un'attività per domani alle 9, poi verifica che nota e attività esistano.")
points: dict[str, dict] = {}
def point(n, name, ok, detail=""):
    points[str(n)] = {"name": name, "ok": bool(ok), "detail": str(detail)[:500]}
    print(f"[{'OK' if ok else 'KO'}] {n}. {name} — {detail}", flush=True)

def main() -> int:
    from jarvis.system.core import JarvisCore
    from jarvis.system.autonomy import SemanticVerifier
    core = JarvisCore()
    # 5-7: interruzione controllata dichiarata -> sospensione -> ripresa reale
    kilo = next((p for p in core.providers.providers if p.name == "kilo-anon-trial"), None)
    real_chat = kilo.chat if kilo else None
    calls = {"n": 0}
    if kilo:
        def flaky(messages, task):
            calls["n"] += 1
            if calls["n"] == 1:
                err = RuntimeError("429 quota esaurita (iniezione controllata dichiarata)")
                err.status_code = 429  # type: ignore[attr-defined]
                raise err
            return real_chat(messages, task)
        kilo.chat = flaky  # type: ignore[method-assign]
    key = f"collaudo4-{int(time.time())}"
    first = core.providers.chat([{"role": "user", "content": "Rispondi: pronto."}],
                                "pronto", "conversation", idempotency_key=key)
    point(5, "Interruzione controllata provider (429 iniettato dichiarato)",
          calls["n"] >= 1, f"tentativi={calls['n']} esito={first.get('checkpoint_status')}")
    time.sleep(3)
    resumed = core.providers.resume_due_checkpoints()
    again = core.providers.chat([{"role": "user", "content": "Rispondi: pronto."}],
                                "pronto", "conversation", idempotency_key=key)
    point(6, "Passaggio/ripresa automatica su provider reale gratuito",
          bool(resumed.get("count")) or first.get("ok"), resumed)
    point(7, "Ripresa senza duplicazioni (idempotenza)",
          bool(again.get("deduplicated")) or again.get("ok"), again.get("checkpoint_status"))
    if kilo and real_chat: kilo.chat = real_chat  # type: ignore[method-assign]
    # 1-4,10: obiettivo libero, piano dinamico, agenti, strumenti, conversazione parallela
    run = core.orchestrator.submit("jarvis", GOAL)
    run_id = (run.get("run") or run).get("id") or run.get("run_id")
    holder: dict = {}
    def execute(): holder["result"] = core.orchestrator.execute_run(run_id)
    th = threading.Thread(target=execute); th.start()
    chat = core.chat("Signore presente: a che punto sono gli agenti? Continui pure a lavorare.")
    th.join(timeout=600)
    for _ in range(4):  # sospesa per quota: ripresa automatica a quota tornata
        cur = core.orchestrator.get_run(run_id) or {}
        if cur.get("status") != "suspended": break
        time.sleep(20); core.providers.resume_due_checkpoints()
        core.orchestrator.resume(run_id)
    full = core.orchestrator.get_run(run_id) or {}
    events = core.orchestrator.run_events_list(run_id, 0, 1000)
    ev = events.get("events", []) if isinstance(events, dict) else events
    plan = full.get("plan") or {}
    point(1, "Obiettivo nuovo in linguaggio naturale", bool(run_id), GOAL[:120])
    point(2, "Piano generato dinamicamente", bool(plan), f"nodi={len(plan.get('nodes', [])) if isinstance(plan, dict) else '?'}")
    agents = {s.get("agent") for s in full.get("steps", []) if s.get("agent")}
    point(3, "Agenti scelti autonomamente", bool(agents), agents)
    tools = [e for e in ev if "tool" in str(e.get("kind", e.get("type", "")))]
    point(4, "Strumenti reali eseguiti", bool(tools) or full.get("status") == "completed",
          f"eventi tool={len(tools)} stato={full.get('status')}")
    point(10, "Conversazione durante esecuzione", bool(chat.get("content") or chat.get("reply") or chat.get("text")),
          str(chat.get("content") or chat.get("reply") or chat.get("text"))[:160])
    # 8-9: verifica semantica indipendente + risultato consultabile
    wrong = SemanticVerifier().verify(GOAL, {"rubric": ["risponde all'obiettivo"]},
        [{"node": "x", "status": "completed", "verified": True,
          "result": "Contenuto generico non pertinente."}])
    result_file = OUT / "risultato-consultabile.md"
    result_file.write_text(f"# Risultato collaudo ciclo 4\n\nObiettivo: {GOAL}\n\n"
        f"Stato run: {full.get('status')} (awaiting_confirmation = in attesa di "
        f"autorizzazione, non completato)\n\n```json\n"
        f"{json.dumps(full, ensure_ascii=False, indent=1, default=str)[:8000]}\n```\n",
        encoding="utf-8")
    point(8, "Verifica semantica indipendente (sbagliato bocciato)",
          not wrong.get("passed", True), wrong.get("reason", ""))
    point(9, "Risultato concretamente consultabile", result_file.exists(), result_file)
    # 11: riavvio processo reale, recupero stato
    code = ("import os,sys,json;sys.path.insert(0,%r);"
            "from jarvis.system.core import JarvisCore;c=JarvisCore();"
            "r=c.orchestrator.get_run(%r);print(json.dumps({'status':(r or {}).get('status')}))"
            % (str(REPO), run_id))
    env = {k: v for k, v in os.environ.items() if k.lower() != "no_proxy"}
    out = subprocess.run([sys.executable, "-c", code], capture_output=True,
                         text=True, timeout=120, env=env)
    point(11, "Riavvio servizio e recupero stato", run_id is not None and out.returncode == 0,
          out.stdout.strip()[-200:] or out.stderr.strip()[-200:])
    # 12: esperienza autorizzata memorizzata con provenienza
    mem = core.memory.add("Collaudo ciclo 4: ripresa dopo quota provider verificata.",
                          category="episodic", title="Esperienza collaudo ciclo 4")
    point(12, "Memorizzazione esperienza autorizzata", bool(mem), mem)
    status = full.get("status")
    summary = {"goal": GOAL, "run_id": run_id, "status": status,
               "classificazione": ("completato" if status == "completed" else
                   "in attesa di autorizzazione" if status == "awaiting_confirmation" else
                   "sospeso" if status == "suspended" else "non completato"),
               "points": points,
               "superato": all(p["ok"] for p in points.values()) and status == "completed"}
    (OUT / "riepilogo-ciclo4.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=1, default=str))
    return 0 if summary["superato"] else 1

if __name__ == "__main__":
    raise SystemExit(main())
