#!/usr/bin/env python3
"""Collaudo avanzato JARVIS, scenari 1-6 (esecuzione reale, ambiente isolato).

Autorizzazione Andrea: sviluppo/collaudo autonomi in ambiente isolato,
niente pubblicazione AWS, niente pagamenti/credenziali, niente merge PR.
Questo script NON committa, NON pusha, NON tocca file del repo tranne
docs/COLLAUDO-AVANZATO.md (riepilogo generato). Log dettagliati in
../preview/DEMO-AVANZATA.md e ../preview/demo-avanzata-log.json.
Tutti i dati di lavoro vivono in una sandbox /tmp usa-e-getta.

Scenari:
 1 Analisi AST/grep del codice reale, problema reale riprodotto, patch in
   sandbox /tmp, test prima/dopo, diff.
 2 Obiettivo complesso multi-agente con DAG di dipendenze reciproche sui
   moduli reali jarvis/system, handoff persistiti, verifica incrociata.
 3 Correzione dell'utente che generalizza su due contesti differenti.
 4 Processo separato reale ucciso con SIGKILL a metà incarico, riavvio e
   ripresa da checkpoint senza duplicati.
 5 Conversazione naturale imprevista su provider reale gratuito Kilo
   (opt-in dichiarato JARVIS_ENABLE_KILO_TRIAL=1, prompt sintetici) con
   fallback onesto al modello emergenza locale trial/ se irraggiungibile.
 6 GitHub API pubblica reale (andrew14420100/JARVIS) via adapter + tool;
   gli altri adapter sono provati solo con mock dichiarato, separatamente.
"""
from __future__ import annotations

import ast
import difflib
import json
import os
import re
import shutil
import signal
import sqlite3
import subprocess
import sys
import tempfile
import time
import traceback
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
PREVIEW = REPO.parent / "preview"
DOC = REPO / "docs" / "COLLAUDO-AVANZATO.md"
SANDBOX = Path(tempfile.mkdtemp(prefix="jarvis-demo-avanzata-"))

# Isolamento: nessuna chiave provider ereditata, dati solo in sandbox.
for _k in ("GROQ_API_KEY", "CLOUDFLARE_API_TOKEN", "CLOUDFLARE_ACCOUNT_ID",
           "OPENROUTER_API_KEY", "NVIDIA_API_KEY", "SAMBANOVA_API_KEY",
           "OVH_API_KEY", "HF_TOKEN", "COHERE_API_KEY", "GEMINI_API_KEY",
           "GOOGLE_API_KEY", "GITHUB_TOKEN", "JARVIS_ENABLE_KILO_TRIAL",
           "JARVIS_ENABLE_COHERE_TRIAL", "JARVIS_ENABLE_GEMINI_FREE"):
    os.environ.pop(_k, None)
os.environ["JARVIS_DATA_DIR"] = str(SANDBOX / "data")
os.environ["NO_PROXY"] = "127.0.0.1,localhost"
os.environ["no_proxy"] = "127.0.0.1,localhost"
sys.path.insert(0, str(REPO))

LOG: dict = {
    "started_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
    "repo": str(REPO), "sandbox": str(SANDBOX),
    "python": sys.version.split()[0],
    "constraints": ["niente AWS", "niente pagamenti", "niente credenziali reali",
                    "niente commit/push/merge", "dati solo in sandbox /tmp"],
    "scenarios": [],
}


def scenario(num: int, title: str, fn) -> dict:
    started = time.time()
    print(f"\n=== Scenario {num}: {title} ===", flush=True)
    try:
        detail = fn()
        ok = bool(detail.pop("ok", True)) if isinstance(detail, dict) else True
        blocked = bool(detail.pop("blocked", False)) if isinstance(detail, dict) else False
    except Exception as exc:  # un fallimento non nasconde gli altri scenari
        detail, ok, blocked = {"error": f"{type(exc).__name__}: {exc}",
                               "traceback": traceback.format_exc()[-3000:]}, False, False
    entry = {"scenario": num, "title": title, "ok": ok, "blocked": blocked,
             "duration_s": round(time.time() - started, 2), "detail": detail}
    LOG["scenarios"].append(entry)
    print(f"--- Scenario {num}: {'OK' if ok else 'BLOCCATO' if blocked else 'FALLITO'} "
          f"({entry['duration_s']}s)", flush=True)
    return entry


def run_py(code: str, cwd: Path, timeout: int = 120) -> dict:
    env = {**os.environ, "PYTHONPATH": str(cwd)}
    p = subprocess.run([sys.executable, "-c", code], cwd=cwd, env=env,
                       capture_output=True, text=True, timeout=timeout)
    return {"returncode": p.returncode, "stdout": p.stdout.strip()[-4000:],
            "stderr": p.stderr.strip()[-2000:]}


# ---------------------------------------------------------------- scenario 1
def s1_code_analysis() -> dict:
    system_dir = REPO / "jarvis" / "system"
    modules, total_lines, total_funcs, total_classes = {}, 0, 0, 0
    largest: list[tuple[int, str]] = []
    grep_counts = {"except Exception": 0, "TODO/FIXME": 0, "pass silenzioso": 0}
    for path in sorted(system_dir.glob("*.py")):
        src = path.read_text(encoding="utf-8")
        tree = ast.parse(src)
        funcs = [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
        classes = [n for n in ast.walk(tree) if isinstance(n, ast.ClassDef)]
        imports = sorted({(n.module or "").split(".")[0] for n in ast.walk(tree)
                          if isinstance(n, ast.ImportFrom) and n.level > 0 and n.module})
        modules[path.name] = {"lines": len(src.splitlines()), "functions": len(funcs),
                              "classes": len(classes), "internal_imports": imports}
        total_lines += len(src.splitlines()); total_funcs += len(funcs); total_classes += len(classes)
        for f in funcs:
            largest.append(((f.end_lineno or f.lineno) - f.lineno + 1,
                            f"{path.name}:{f.lineno} {f.name}"))
        grep_counts["except Exception"] += len(re.findall(r"except Exception", src))
        grep_counts["TODO/FIXME"] += len(re.findall(r"TODO|FIXME", src))
        grep_counts["pass silenzioso"] += len(re.findall(r"except[^\n]*:\s*\n\s*pass\b", src))

    # Problema reale: un'ora invalida detta dall'utente (25:99) fa crashare
    # deterministic_plan con ValueError non gestito in _parse_due/_tomorrow_at.
    probe = (
        "from jarvis.system.orchestrator import deterministic_plan\n"
        "import json\n"
        "for goal in [\"crea un evento domani alle 25:99 per la riunione collaudo\","
        " \"crea una attività con scadenza domani alle 9:75 per pagare la bolletta\","
        " \"crea un evento domani alle 10:30 per la riunione valida\"]:\n"
        "    try:\n"
        "        print(json.dumps({'goal': goal, 'plan': deterministic_plan(goal, 'personal-assistant')}, ensure_ascii=False))\n"
        "    except Exception as e:\n"
        "        print(json.dumps({'goal': goal, 'error': f'{type(e).__name__}: {e}'}, ensure_ascii=False))\n")
    # Patch SOLO in sandbox: copie del package jarvis in /tmp, mai il repo.
    # Riproducibile anche se il fix è già stato applicato al repo fuori dalla
    # demo: in quel caso la versione "prima" si ricostruisce in sandbox
    # rimuovendo la guard, e la "dopo" è quella corrente.
    guard = ("    if not (0 <= hour <= 23 and 0 <= minute <= 59):\n"
             "        hour, minute = 9, 0  # ora invalida detta dall'utente: fallback dichiarato\n")
    repo_src = (REPO / "jarvis" / "system" / "orchestrator.py").read_text(encoding="utf-8")
    already_fixed_in_repo = guard in repo_src
    if already_fixed_in_repo:
        original, patched = repo_src.replace(guard, "", 1), repo_src
    else:
        old = ("    hm = re.search(r\"alle\\s+(\\d{1,2})[:.](\\d{2})\", low)\n"
               "    hour, minute = (int(hm.group(1)), int(hm.group(2))) if hm else (9, 0)\n")
        assert old in repo_src, "ancora patch non trovata in orchestrator.py"
        original, patched = repo_src, repo_src.replace(old, old + guard, 1)
    roots = {}
    for label, src in (("prima", original), ("dopo", patched)):
        root = SANDBOX / f"patch-sandbox-{label}"
        shutil.copytree(REPO / "jarvis", root / "jarvis",
                        ignore=shutil.ignore_patterns("__pycache__"))
        (root / "jarvis" / "system" / "orchestrator.py").write_text(src, encoding="utf-8")
        roots[label] = root
    target = roots["dopo"] / "jarvis" / "system" / "orchestrator.py"
    diff = "".join(difflib.unified_diff(
        original.splitlines(keepends=True), patched.splitlines(keepends=True),
        fromfile="jarvis/system/orchestrator.py (prima, sandbox /tmp)",
        tofile="jarvis/system/orchestrator.py (dopo, sandbox /tmp)"))
    before = run_py(probe, roots["prima"])
    after = run_py(probe, roots["dopo"])

    def parse_lines(out: str) -> list[dict]:
        rows = []
        for line in out.splitlines():
            try: rows.append(json.loads(line))
            except json.JSONDecodeError: pass
        return rows

    b, a = parse_lines(before["stdout"]), parse_lines(after["stdout"])
    bug_reproduced = len(b) == 3 and "error" in b[0] and "error" in b[1] and "plan" in b[2]
    fixed = (len(a) == 3 and all("plan" in r and r["plan"] for r in a)
             and a[2]["plan"][0]["args"]["due"] == b[2]["plan"][0]["args"]["due"])
    return {
        "ok": bool(bug_reproduced and fixed),
        "analysis": {"modules": len(modules), "lines": total_lines,
                     "functions": total_funcs, "classes": total_classes,
                     "largest_functions": [f"{n} righe — {w}" for n, w in sorted(largest, reverse=True)[:5]],
                     "grep": grep_counts,
                     "orchestrator_imports": modules.get("orchestrator.py", {}).get("internal_imports")},
        "problem": ("_parse_due accetta ore/minuti fuori range (25:99, 9:75) e "
                    "_tomorrow_at solleva ValueError: deterministic_plan crasha "
                    "invece di pianificare con un fallback dichiarato."),
        "test_before_repo": b, "test_after_sandbox_patch": a,
        "patch_location": str(target), "diff": diff,
        "already_fixed_in_repo": already_fixed_in_repo,
        "note": ("Patch dimostrata in sandbox /tmp; la demo non modifica il repo. "
                 + ("Il fix risulta già applicato al repo fuori dalla demo: la "
                    "versione 'prima' è stata ricostruita in sandbox rimuovendo la guard."
                    if already_fixed_in_repo else
                    "Il repo non è stato modificato dalla demo.")),
    }


# ------------------------------------------------------- core condiviso 2/3/6
CORE = None


def get_core():
    global CORE
    if CORE is None:
        from jarvis.system.core import JarvisCore
        CORE = JarvisCore(db_path=str(SANDBOX / "data" / "jarvis.sqlite3"),
                          audit_path=str(SANDBOX / "data" / "audit.jsonl"),
                          models_dir=str(SANDBOX / "data" / "models"))
        CORE.workspace.set_autonomy("esecuzione-automatica")
    return CORE


def run_summary(core, run_id: str) -> dict:
    run = core.orchestrator.get_run(run_id)
    return {"run_id": run_id, "agent": run["agent"], "goal": run["goal"],
            "status": run["status"], "planner": run["planner"],
            "steps": [{"idx": s["idx"], "agent": s["agent"], "tool": s["tool"],
                       "status": s["status"]} for s in run["steps"]],
            "messages": [{"from": m["from_agent"], "to": m["to_agent"],
                          "kind": m["kind"], "body": m["body"][:240]}
                         for m in run["messages"]]}


# ---------------------------------------------------------------- scenario 2
def s2_dag_multi_agent() -> dict:
    core = get_core()
    # DAG: A -> {B, C} -> D. B e C dipendono da A e sono reciproche (onda
    # parallela); D è il join e dipende da entrambe. Ogni nodo è una run
    # persistente reale con handoff tra agenti diversi.
    dag = {
        "A-fonte": {"agent": "executive-manager", "depends_on": [],
                    "goal": "ricorda che il codice del progetto collaudo avanzato è DAG-42; "
                            "poi crea una nota dal titolo Fonte DAG con testo codice DAG-42 verificato"},
        "B-agenda": {"agent": "personal-assistant", "depends_on": ["A-fonte"],
                     "goal": "crea una attività per verificare la nota Fonte DAG; "
                             "poi crea un evento domani alle 10:30 per revisione DAG"},
        "C-codice": {"agent": "software-developer", "depends_on": ["A-fonte"],
                     "goal": "scrivi un file dag_check.py con contenuto CODICE = 'DAG-42'"},
        "D-sintesi": {"agent": "executive-manager", "depends_on": ["B-agenda", "C-codice"],
                      "goal": "crea una nota dal titolo Sintesi DAG con testo agenda e codice verificati; "
                              "poi avvisami che il DAG di collaudo è completato"},
    }
    # Ordinamento topologico (Kahn) calcolato, non dichiarato a mano.
    order, done, pending = [], set(), dict(dag)
    while pending:
        ready = [n for n, d in pending.items() if all(x in done for x in d["depends_on"])]
        assert ready, "ciclo nel DAG"
        order.append(sorted(ready))
        for n in ready:
            done.add(n); del pending[n]

    results: dict[str, dict] = {}
    for wave in order:
        if len(wave) == 1:
            node = wave[0]
            out = core.agents.submit(dag[node]["agent"], dag[node]["goal"], wait=True)
            results[node] = {"ok": out.get("ok"), "run_id": (out.get("task") or {}).get("id")}
        else:  # onda reciproca B+C in parallelo vero (thread pool orchestratore)
            jobs = [{"agent": dag[n]["agent"], "goal": dag[n]["goal"]} for n in wave]
            par = core.agents.run_parallel(jobs)
            for node, res in zip(wave, par["results"]):
                results[node] = {"ok": res.get("ok"),
                                 "run_id": (res.get("task") or {}).get("id")}
        # Verifica incrociata prima di sbloccare i dipendenti.
        if "A-fonte" in wave:
            mem = core.memory.search("DAG-42")
            note = core.workspace.search("Fonte DAG")["items"]
            assert mem and note, "verifica incrociata A fallita (memoria/nota)"
            results["A-fonte"]["cross_check"] = {
                "memory_hits": len(mem), "note_titles": [i["title"] for i in note]}
        if "B-agenda" in wave:
            tasks = [i["title"] for i in core.workspace.list_items("attivita", 50)
                     if "Fonte DAG" in i["title"]]
            events = [i["title"] for i in core.workspace.list_items("calendario", 50)
                      if "DAG" in i["title"]]
            assert tasks and events, "verifica incrociata B fallita (attività/evento)"
            results["B-agenda"]["cross_check"] = {"tasks": tasks, "events": events}
        if "C-codice" in wave:
            read = core.tools.execute("software-developer", "file_read",
                                      {"path": "dag_check.py"})
            assert read.get("ok") and "DAG-42" in str(read), "verifica incrociata C fallita"
            results["C-codice"]["cross_check"] = {"file_read_ok": True,
                                                  "content": str(read)[:200]}

    summaries = {n: run_summary(core, r["run_id"]) for n, r in results.items() if r["run_id"]}
    handoffs = {n: [m for m in s["messages"] if m["kind"] in ("handoff", "result")]
                for n, s in summaries.items()}
    sintesi = core.workspace.search("Sintesi DAG")["items"]
    ok = (all(r["ok"] for r in results.values())
          and all(s["status"] == "completed" for s in summaries.values())
          and all(s["planner"] == "deterministico" for s in summaries.values())
          and bool(handoffs["A-fonte"]) and bool(handoffs["D-sintesi"])
          and bool(sintesi))
    return {"ok": ok, "dag": {n: {"agent": d["agent"], "depends_on": d["depends_on"],
                                  "goal": d["goal"]} for n, d in dag.items()},
            "waves_topological": order, "results": results,
            "runs_persisted": summaries, "handoffs_persisted": handoffs,
            "planner_note": "Nessun provider LLM configurato in sandbox: planner deterministico dichiarato."}


# ---------------------------------------------------------------- scenario 3
def s3_correction_generalizes() -> dict:
    core = get_core()

    def note_title(goal: str) -> str:
        out = core.agents.submit("personal-assistant", goal, wait=True)
        assert out.get("ok"), out
        run = core.orchestrator.get_run(out["task"]["id"])
        for step in run["steps"]:
            if step["tool"] == "workspace_create":
                return step["result"]["item"]["title"]
        raise AssertionError(f"nessuna nota creata per: {goal}")

    before = {
        "studio": note_title("crea una nota dal titolo Appunti storia di studio"),
        "lavoro": note_title("crea una nota dal titolo Verbale riunione di lavoro"),
    }
    correction = ("Per le note di studio e di lavoro usa sempre il prefisso [Studio] "
                  "davanti al titolo")
    learning = core.agents.learnings.capture_correction(correction, approve=True)
    directives = {
        "studio": core.agents.learnings.directives("crea una nota dal titolo Appunti geografia di studio"),
        "lavoro": core.agents.learnings.directives("crea una nota dal titolo Verbale bilancio di lavoro"),
    }
    after = {
        "studio": note_title("crea una nota dal titolo Appunti geografia di studio"),
        "lavoro": note_title("crea una nota dal titolo Verbale bilancio di lavoro"),
    }
    ok = (not before["studio"].startswith("[Studio]")
          and not before["lavoro"].startswith("[Studio]")
          and after["studio"].startswith("[Studio]")
          and after["lavoro"].startswith("[Studio]"))
    return {"ok": ok, "correction": correction,
            "learning": {k: learning.get(k) for k in ("id", "title", "status", "version")},
            "before": before, "directives_extracted": directives, "after": after,
            "note": "Stessa correzione approvata applicata a due contesti differenti (studio/lavoro)."}


# ---------------------------------------------------------------- scenario 4
CHILD = '''
import os, sys, time
sys.path.insert(0, os.environ["JARVIS_REPO"])
os.environ["JARVIS_DATA_DIR"] = os.environ["JARVIS_CHILD_DATA"]
from jarvis.system.core import JarvisCore
mode, db, marker = sys.argv[1], sys.argv[2], sys.argv[3]
core = JarvisCore(db_path=db, audit_path=db + ".audit.jsonl",
                  models_dir=os.path.join(os.path.dirname(db), "models"))
core.workspace.set_autonomy("esecuzione-automatica")
core.orchestrator.lease_seconds = 2.0  # lease corto: ripresa rapida dopo crash
if mode == "start":
    goal = ("crea una nota dal titolo Checkpoint uno con testo primo passo; "
            "poi crea una nota dal titolo Checkpoint due con testo secondo passo; "
            "poi crea una attività per chiudere il checkpoint")
    sub = core.orchestrator.submit("executive-manager", goal,
                                   idempotency_key="demo-avanzata-sigkill")
    run_id = sub["run"]["id"]
    orig = core.tools.execute
    def slow(agent, tool, args=None, **kw):
        if tool == "workspace_create" and "Checkpoint due" in str((args or {}).get("title", "")):
            with open(marker, "w") as f: f.write(run_id)
            time.sleep(60)  # ucciso qui dal padre con SIGKILL, a metà incarico
        return orig(agent, tool, args, **kw)
    core.tools.execute = slow
    print(core.orchestrator.execute_run(run_id), flush=True)
else:  # resume: nuovo processo, stesso DB; recover_stale in __init__
    run_id = open(marker).read().strip()
    out = core.orchestrator.execute_run(run_id)
    run = core.orchestrator.get_run(run_id)
    print({"ok": out.get("ok"), "status": run["status"],
           "steps": [(s["idx"], s["tool"], s["status"], s["attempts"]) for s in run["steps"]]}, flush=True)
'''


def s4_sigkill_resume() -> dict:
    data = SANDBOX / "sigkill"
    data.mkdir(parents=True, exist_ok=True)
    db = data / "jarvis.sqlite3"
    marker = data / "marker.txt"
    child = data / "child.py"
    child.write_text(CHILD, encoding="utf-8")
    env = {**os.environ, "JARVIS_REPO": str(REPO), "JARVIS_CHILD_DATA": str(data),
           "PYTHONPATH": str(REPO)}
    env.pop("JARVIS_ENABLE_KILO_TRIAL", None)

    proc = subprocess.Popen([sys.executable, str(child), "start", str(db), str(marker)],
                            env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    deadline = time.time() + 60
    while not marker.exists():
        if proc.poll() is not None:
            raise RuntimeError(f"figlio terminato prima del marker: {proc.stdout.read()[-2000:]}")
        assert time.time() < deadline, "timeout attesa marker figlio"
        time.sleep(0.1)
    run_id = marker.read_text().strip()
    proc.send_signal(signal.SIGKILL)
    proc.wait(timeout=10)
    killed = {"pid": proc.pid, "returncode": proc.returncode,
              "signal": "SIGKILL" if proc.returncode == -signal.SIGKILL else str(proc.returncode)}

    def snapshot() -> dict:
        con = sqlite3.connect(db); con.row_factory = sqlite3.Row
        run = dict(con.execute("SELECT status,attempts,lease_owner FROM orch_runs WHERE id=?",
                               (run_id,)).fetchone())
        steps = [dict(r) for r in con.execute(
            "SELECT idx,tool,status,attempts FROM orch_steps WHERE run_id=? ORDER BY idx", (run_id,))]
        titles = [r[0] for r in con.execute(
            "SELECT title FROM ws_items WHERE title LIKE 'Checkpoint%' ORDER BY id")]
        deliveries = con.execute("SELECT COUNT(*) FROM orch_deliveries WHERE run_id=?",
                                 (run_id,)).fetchone()[0]
        con.close()
        return {"run": run, "steps": steps, "checkpoint_titles": titles,
                "deliveries": deliveries}

    after_kill = snapshot()
    time.sleep(2.6)  # scadenza lease (2s) -> recover_stale alla riapertura
    resume = subprocess.run([sys.executable, str(child), "resume", str(db), str(marker)],
                            env=env, capture_output=True, text=True, timeout=120)
    after_resume = snapshot()
    titles = after_resume["checkpoint_titles"]
    ok = (killed["returncode"] == -signal.SIGKILL
          and after_kill["run"]["status"] == "working"
          and after_kill["steps"][0]["status"] == "completed"
          and titles.count("Checkpoint uno") == 1
          and titles.count("Checkpoint due") == 1
          and after_resume["run"]["status"] == "completed"
          and all(s["status"] == "completed" for s in after_resume["steps"])
          and after_resume["deliveries"] == 1)
    return {"ok": ok, "run_id": run_id, "killed": killed,
            "after_sigkill": after_kill,
            "resume_stdout": resume.stdout.strip()[-1000:],
            "resume_stderr": resume.stderr.strip()[-1000:],
            "after_resume": after_resume,
            "note": "Lease impostato a 2s nel figlio per collaudo (default produzione 180s)."}


# ---------------------------------------------------------------- scenario 5
def s5_conversation() -> dict:
    prompts = [
        "Ciao JARVIS, domani ho un esame ma stasera voglio anche allenarmi: "
        "come divido due ore senza impazzire?",
        "Aspetta, cambio piano all'improvviso: l'esame è stato spostato a venerdì "
        "e fuori piove a dirotto. Niente corsa all'aperto quindi: rimodula tutto "
        "e dimmi cosa faresti tu al posto mio stasera.",
        "E se invece mollassi tutto e guardassi un film? Convincimi in due frasi, "
        "ma ricordati del piano nuovo con l'esame venerdì.",
    ]
    # Opt-in dichiarato per questo scenario: provider gratuito anonimo Kilo,
    # solo prompt sintetici senza dati personali (i modelli free possono
    # usare i prompt per addestramento, vedi cloud.py).
    os.environ["JARVIS_ENABLE_KILO_TRIAL"] = "1"
    transcript, provider_info = [], {}
    try:
        from jarvis.system.core import JarvisCore
        data = SANDBOX / "conversazione"
        core = JarvisCore(db_path=str(data / "jarvis.sqlite3"),
                          audit_path=str(data / "audit.jsonl"),
                          models_dir=str(data / "models"))
        thread_id = None
        for prompt in prompts:
            started = time.time()
            out = core.chat(prompt, thread_id=thread_id)
            attempts = 1
            if out.get("degraded"):  # un retry dichiarato per transienti Kilo
                time.sleep(5)
                out = core.chat(prompt, thread_id=thread_id)
                attempts = 2
            thread_id = out.get("thread_id") or thread_id
            transcript.append({
                "user": prompt, "assistant": out.get("content", ""),
                "provider": out.get("provider"), "model": out.get("model"),
                "source": out.get("source"), "degraded": bool(out.get("degraded")),
                "attempts": attempts,
                "latency_s": round(time.time() - started, 2),
                "provider_error": out.get("provider_error")})
            if out.get("degraded"):
                break  # blocco onesto: si passa all'emergenza locale
        persisted = core.conversation.messages(thread_id) if thread_id else []
        provider_info = {"thread_id": thread_id,
                         "persisted_messages": len(persisted),
                         "opt_in": "JARVIS_ENABLE_KILO_TRIAL=1 (dichiarato, solo scenario 5)",
                         "prompts": "sintetici, nessun dato personale"}
    finally:
        os.environ.pop("JARVIS_ENABLE_KILO_TRIAL", None)

    kilo_ok = (len(transcript) == len(prompts)
               and all(t["assistant"].strip() and not t["degraded"] for t in transcript)
               and any(t["provider"] == "kilo-anon-trial" for t in transcript))
    if kilo_ok:
        return {"ok": True, "provider": "kilo-anon-trial (reale, gratuito, opt-in)",
                **provider_info, "transcript": transcript}

    # Fallback onesto: modello emergenza locale già presente in trial/.
    trial = REPO.parent / "trial"
    llama = trial / "data" / "bin" / "llama-b13581" / "llama-completion"
    gguf = trial / "data" / "models" / "qwen2.5-0.5b-instruct-q4_k_m.gguf"
    if not (llama.exists() and gguf.exists()):
        return {"ok": False, "blocked": True,
                "provider": "Kilo irraggiungibile e emergenza locale assente",
                **provider_info, "transcript": transcript,
                "emergency_paths_checked": [str(llama), str(gguf)]}
    # Il binario in trial/ può non avere il bit di esecuzione: copia in
    # sandbox /tmp e chmod lì, senza modificare trial/.
    llama_copy_dir = SANDBOX / "llama-emergenza"
    try:
        shutil.copytree(llama.parent, llama_copy_dir)
        llama_copy = llama_copy_dir / "llama-completion"
        llama_copy.chmod(0o755)
    except Exception as exc:
        return {"ok": False, "blocked": True,
                "provider": f"Kilo irraggiungibile; copia emergenza fallita: {exc}",
                **provider_info, "kilo_attempt_transcript": transcript,
                "transcript": transcript}
    history, emergency = "", []
    for prompt in prompts:
        full = (history + f"<|im_start|>user\n{prompt}<|im_end|>\n"
                "<|im_start|>assistant\n")
        started = time.time()
        try:
            p = subprocess.run(
                [str(llama_copy), "-m", str(gguf), "-p", full, "-n", "80",
                 "--temp", "0.7", "-c", "2048", "--no-display-prompt"],
                capture_output=True, text=True, timeout=300,
                env={**os.environ, "LD_LIBRARY_PATH": str(llama_copy_dir)})
            reply = p.stdout.strip().split("<|im_end|>")[0].strip()
            rc, err = p.returncode, p.stderr.strip()[-500:]
        except Exception as exc:
            reply, rc, err = "", None, f"{type(exc).__name__}: {exc}"
        emergency.append({"user": prompt, "assistant": reply,
                          "provider": "emergenza-locale-llama.cpp (trial/, binario copiato in sandbox)",
                          "model": gguf.name, "returncode": rc,
                          "latency_s": round(time.time() - started, 2),
                          "stderr_tail": err})
        history = full + reply + "<|im_end|>\n"
    ok = all(t["assistant"] for t in emergency)
    return {"ok": ok, "blocked": not ok,
            "provider": "Kilo irraggiungibile -> emergenza locale trial/ (dichiarato)",
            **provider_info, "kilo_attempt_transcript": transcript,
            "transcript": emergency}


# ---------------------------------------------------------------- scenario 6
def s6_github_and_mocks() -> dict:
    core = get_core()
    from jarvis.system.integrations_adapters import AdapterRegistry
    import httpx

    # Reale: API pubblica GitHub senza token, via adapter e via tool agenti.
    # Retry dichiarato (max 3, backoff) per transienti di rete/rate-limit.
    registry = AdapterRegistry(env={})

    def with_retry(fn):
        attempts = []
        for i in range(3):
            out = fn()
            attempts.append({"attempt": i + 1, "ok": bool(out.get("ok")),
                             "error": out.get("error")})
            if out.get("ok"):
                return out, attempts
            time.sleep(2 * (i + 1))
        return out, attempts

    adapter_repo, att_a = with_retry(
        lambda: registry.get("github").repo("andrew14420100", "JARVIS"))
    tool_repo, att_t = with_retry(lambda: core.tools.execute(
        "research-agent", "github_repo", {"repo": "andrew14420100/JARVIS"}))
    tool_issues, att_i = with_retry(lambda: core.tools.execute(
        "research-agent", "github_issues",
        {"repo": "andrew14420100/JARVIS", "limit": 5}))
    real_ok = (adapter_repo.get("ok") and adapter_repo.get("full_name") == "andrew14420100/JARVIS"
               and adapter_repo.get("private") is False
               and tool_repo.get("ok")
               and tool_repo["repo"]["full_name"] == adapter_repo["full_name"]
               and tool_repo["repo"]["default_branch"] == adapter_repo["default_branch"]
               and tool_issues.get("ok"))

    # Stato onesto degli altri adapter senza credenziali (solo nomi env).
    statuses = [{"name": s["name"], "state": s["state"], "missing_env": s["missing_env"]}
                for s in registry.status()]

    # Mock DICHIARATO e separato: trasporto finto, credenziali finte, nessuna rete.
    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "api.telegram.org" in url and url.endswith("/getMe"):
            return httpx.Response(200, json={"ok": True, "result": {"username": "jarvis_mock_bot"}})
        if "api.telegram.org" in url and url.endswith("/sendMessage"):
            return httpx.Response(200, json={"ok": True, "result": {"message_id": 42}})
        if "discord.com" in url:
            return httpx.Response(200, json={"username": "jarvis-mock", "id": "1"})
        if "api.cloudflare.com" in url:
            return httpx.Response(200, json={"success": True, "result": {"name": "mock-account"}})
        return httpx.Response(404, json={"message": "mock: rotta non prevista"})

    mock_registry = AdapterRegistry(
        env={"TELEGRAM_BOT_TOKEN": "mock-token", "DISCORD_BOT_TOKEN": "mock-token",
             "CLOUDFLARE_API_TOKEN": "mock-token", "CLOUDFLARE_ACCOUNT_ID": "mock-account"},
        transport=httpx.MockTransport(handler), retries=0)
    mocks = {
        "telegram_health": mock_registry.health("telegram"),
        "telegram_send": mock_registry.send("telegram", "123", "collaudo mock"),
        "discord_health": mock_registry.health("discord"),
        "cloudflare_health": mock_registry.health("cloudflare"),
    }
    mock_ok = all(v.get("ok") for v in mocks.values())
    return {"ok": bool(real_ok and mock_ok),
            "real_github": {"via_adapter": adapter_repo,
                            "via_tool_repo": tool_repo.get("repo") or tool_repo,
                            "via_tool_issues": {"count": tool_issues.get("count"),
                                                "issues": tool_issues.get("issues"),
                                                "error": tool_issues.get("error")},
                            "attempts": {"adapter": att_a, "tool_repo": att_t,
                                         "tool_issues": att_i},
                            "note": "API pubblica reale, nessun token usato. "
                                    "open_issues=1 include la PR aperta; "
                                    "github_issues filtra le PR (count può essere 0)."},
            "other_adapters_status_no_credentials": statuses,
            "mock_declared_separate": {"transport": "httpx.MockTransport, nessuna rete",
                                       "credentials": "valori finti 'mock-*', mai reali",
                                       "results": mocks}}


# ------------------------------------------------------------------- output
def write_outputs() -> None:
    LOG["finished_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    LOG["ok"] = all(s["ok"] for s in LOG["scenarios"])
    PREVIEW.mkdir(parents=True, exist_ok=True)
    (PREVIEW / "demo-avanzata-log.json").write_text(
        json.dumps(LOG, ensure_ascii=False, indent=2, default=str), encoding="utf-8")

    lines = ["# Demo avanzata JARVIS — collaudo scenari 1-6", "",
             f"Esecuzione reale in ambiente isolato, sandbox `{SANDBOX}`. "
             "Niente AWS, pagamenti, credenziali reali, commit/push/merge.", ""]
    for s in LOG["scenarios"]:
        mark = "✅" if s["ok"] else ("⛔ BLOCCATO" if s["blocked"] else "❌")
        lines += [f"## {mark} Scenario {s['scenario']} — {s['title']} ({s['duration_s']}s)", ""]
        d = s["detail"]
        if s["scenario"] == 1 and "diff" in d:
            lines += [f"- Analisi: {d['analysis']['modules']} moduli, {d['analysis']['lines']} righe, "
                      f"{d['analysis']['functions']} funzioni, {d['analysis']['classes']} classi.",
                      f"- Problema reale: {d['problem']}",
                      "- Test prima (sandbox senza guard): " + "; ".join(
                          r.get("error", "plan ok") for r in d["test_before_repo"]),
                      "- Test dopo (patch sandbox): tutti i piani generati, ora valida invariata.",
                      "", "```diff", d["diff"].rstrip(), "```", ""]
        elif s["scenario"] == 5 and "transcript" in d:
            lines += [f"- Provider: {d.get('provider')}", "", "### Trascrizione completa", ""]
            for t in d["transcript"]:
                lines += [f"**Andrea (simulato):** {t['user']}", "",
                          f"**JARVIS** ({t.get('provider')}/{t.get('model')}, "
                          f"{t.get('latency_s')}s): {t['assistant']}", ""]
        else:
            lines += ["```json",
                      json.dumps(d, ensure_ascii=False, indent=2, default=str)[:6000],
                      "```", ""]
    lines += [f"**Esito complessivo: {'✅ tutti gli scenari ok' if LOG['ok'] else '⚠️ vedi scenari sopra'}**",
              "", "Log completo: `demo-avanzata-log.json` accanto a questo file."]
    (PREVIEW / "DEMO-AVANZATA.md").write_text("\n".join(lines), encoding="utf-8")

    doc = ["# Collaudo avanzato JARVIS — scenari 1-6", "",
           "Generato da `scripts/demo_avanzata.py` (esecuzione reale, sandbox /tmp,",
           "niente AWS/pagamenti/credenziali/commit). Log dettagliati fuori repo in",
           "`preview/DEMO-AVANZATA.md` + `preview/demo-avanzata-log.json`.", "",
           f"Ultima esecuzione: {LOG['finished_at']} — esito: "
           f"{'tutti ok' if LOG['ok'] else 'parziale, vedi log'}.", "",
           "| # | Scenario | Esito | Durata |", "|---|---|---|---|"]
    for s in LOG["scenarios"]:
        doc.append(f"| {s['scenario']} | {s['title']} | "
                   f"{'✅ ok' if s['ok'] else '⛔ bloccato' if s['blocked'] else '❌ fallito'} "
                   f"| {s['duration_s']}s |")
    doc += ["", "Note oneste:",
            "- Scenario 1: la patch è dimostrata solo in sandbox /tmp, non applicata al repo.",
            "- Scenario 4: lease 2s nel processo figlio per collaudo (default 180s).",
            "- Scenario 5: Kilo è opt-in dichiarato con prompt sintetici; in caso di",
            "  irraggiungibilità subentra il modello emergenza locale in trial/, dichiarato.",
            "- Scenario 6: GitHub è API pubblica reale senza token; gli altri adapter",
            "  sono provati solo con mock dichiarato (MockTransport), separatamente."]
    DOC.write_text("\n".join(doc) + "\n", encoding="utf-8")


def main() -> int:
    scenario(1, "Analisi codice reale, problema, patch sandbox, test prima/dopo",
             s1_code_analysis)
    scenario(2, "Obiettivo complesso multi-agente DAG con handoff e verifica incrociata",
             s2_dag_multi_agent)
    scenario(3, "Correzione utente generalizzata su due contesti",
             s3_correction_generalizes)
    scenario(4, "SIGKILL a metà incarico e ripresa da checkpoint senza duplicati",
             s4_sigkill_resume)
    scenario(5, "Conversazione naturale imprevista (Kilo opt-in / emergenza locale)",
             s5_conversation)
    scenario(6, "GitHub API pubblica reale via adapter; altri adapter mock dichiarati",
             s6_github_and_mocks)
    write_outputs()
    print(f"\nDEMO AVANZATA {'OK' if LOG['ok'] else 'PARZIALE'} — "
          f"{PREVIEW / 'DEMO-AVANZATA.md'}")
    return 0 if LOG["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
