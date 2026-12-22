#!/usr/bin/env python3
"""Collaudo definitivo JARVIS: obiettivo libero, nessuna soluzione precodificata.

Andrea assegna personalmente un obiettivo sconosciuto in anticipo:
  python scripts/collaudo_definitivo.py "il suo obiettivo in linguaggio naturale"
oppure senza argomento: lo chiede da tastiera. JARVIS genera il piano
dinamicamente (LLM planner; fallback deterministico dichiarato solo se
nessun provider), esegue con agenti/tool, verifica semanticamente.
Registrazione intera senza tagli: log JSONL con timestamp di comando,
piano, agenti, tool, errori, replanning, verifica, risultato + video
MP4 dei frame di log se ffmpeg/Pillow disponibili (dichiarato).
Ambiente isolato: dati in cartella separata, AWS/produzione intatti.
Provider reale gratuito di prova: --kilo (opt-in, prompt sintetici).
"""
from __future__ import annotations
import argparse, json, os, subprocess, sys, time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("goal", nargs="*", help="obiettivo libero (vuoto = chiede)")
    ap.add_argument("--out", default=str(REPO.parent / "preview3" / "collaudo-definitivo"))
    ap.add_argument("--kilo", action="store_true", help="provider gratuito prova Kilo opt-in")
    ap.add_argument("--agent", default="jarvis")
    a = ap.parse_args()
    goal = " ".join(a.goal).strip() or input("Signore, il suo obiettivo: ").strip()
    if not goal:
        print("Nessun obiettivo, signore."); return 2
    out = Path(a.out); out.mkdir(parents=True, exist_ok=True)
    data = out / "dati-isolati"; data.mkdir(exist_ok=True)
    os.environ["JARVIS_DATA_DIR"] = str(data)
    if a.kilo: os.environ["JARVIS_ENABLE_KILO_TRIAL"] = "1"
    log_path = out / "registrazione.jsonl"
    def rec(kind, payload):
        with log_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps({"ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                                "kind": kind, "payload": payload},
                               ensure_ascii=False, default=str) + "\n")
    rec("comando.iniziale", {"goal": goal, "kilo_optin": a.kilo})
    from jarvis.system.core import JarvisCore
    from jarvis.system.autonomy import SemanticVerifier
    core = JarvisCore()
    t0 = time.time()
    run = core.orchestrator.submit(a.agent, goal)
    run_id = run.get("id") or run.get("run_id") or (run.get("run") or {}).get("id")
    rec("run.creata", run)
    result = core.orchestrator.execute_run(run_id)
    rec("run.risultato", result)
    events = core.orchestrator.run_events_list(run_id, 0, 1000)
    for ev in events.get("events", events if isinstance(events, list) else []):
        rec("evento", ev)
    full = core.orchestrator.get_run(run_id)
    rec("run.completa", full)
    # Controllo semantico negativo: risposta non vuota ma sbagliata = bocciata.
    wrong = SemanticVerifier().verify(
        goal, {"rubric": ["il risultato deve rispondere all'obiettivo"]},
        [{"node": "x", "status": "completed", "verified": True,
          "result": "Contenuto generico non pertinente all'obiettivo richiesto."}])
    rec("verifica.semantica.esempio_sbagliato", wrong)
    video = make_video(log_path, out / "registrazione.mp4")
    summary = {"goal": goal, "run_id": run_id, "status": (full or {}).get("status"),
               "durata_s": round(time.time() - t0, 1),
               "eventi": len(events.get("events", [])) if isinstance(events, dict) else len(events),
               "esempio_sbagliato_bocciato": not wrong.get("passed", True),
               "video": video, "log": str(log_path)}
    rec("riepilogo", summary)
    (out / "RIEPILOGO.md").write_text(
        "# Collaudo definitivo — registrazione\n\n"
        f"- Obiettivo (assegnato al momento, nessuna soluzione precodificata): {goal}\n"
        f"- Run: {run_id} · stato: {summary['status']} · durata {summary['durata_s']}s\n"
        f"- Eventi registrati senza tagli: {summary['eventi']} in `registrazione.jsonl`\n"
        f"- Esempio sbagliato non vuoto bocciato dalla verifica semantica: "
        f"{summary['esempio_sbagliato_bocciato']}\n"
        f"- Video: {video}\n", encoding="utf-8")
    summary["classificazione"] = (
        "completato" if summary["status"] == "completed" else
        "in attesa di autorizzazione" if summary["status"] == "awaiting_confirmation" else
        "sospeso" if summary["status"] == "suspended" else "non completato")
    print(json.dumps(summary, ensure_ascii=False, indent=1))
    # awaiting_confirmation NON è un successo: exit code dedicato 3.
    if summary["status"] == "completed": return 0
    if summary["status"] == "awaiting_confirmation": return 3
    if summary["status"] == "suspended": return 4
    return 1

def make_video(log_path: Path, mp4: Path) -> str:
    try:
        from PIL import Image, ImageDraw
    except Exception:
        # Fallback: python di sistema con Pillow genera i frame.
        code = ("import json,sys;from pathlib import Path;"
                "from PIL import Image,ImageDraw;"
                "lines=Path(sys.argv[1]).read_text(encoding='utf-8').splitlines();"
                "frames=Path(sys.argv[2]);frames.mkdir(exist_ok=True);shown=[]\n"
                "for i,line in enumerate(lines):\n"
                " d=json.loads(line);shown.append(d['ts']+' '+d['kind'])\n"
                " img=Image.new('RGB',(1280,800),(5,5,8));dr=ImageDraw.Draw(img)\n"
                " dr.text((40,30),'JARVIS collaudo definitivo',fill=(212,175,55))\n"
                " [dr.text((40,80+j*24),s[:110],fill=(230,230,230)) for j,s in enumerate(shown[-28:])]\n"
                " img.save(frames/f'f{i:04d}.png')\n")
        frames = mp4.parent / "frames"
        r0 = subprocess.run(["/usr/bin/python3", "-c", code, str(log_path), str(frames)],
                            capture_output=True, text=True)
        if r0.returncode != 0:
            return "non disponibile: Pillow assente, resta log JSONL completo"
        r = subprocess.run(["ffmpeg", "-y", "-framerate", "2", "-i", str(frames / "f%04d.png"),
                            "-c:v", "libx264", "-pix_fmt", "yuv420p", str(mp4)],
                           capture_output=True, text=True)
        return str(mp4) if r.returncode == 0 and mp4.exists() else \
            "non disponibile: ffmpeg fallito, restano frame+log JSONL"
    lines = log_path.read_text(encoding="utf-8").splitlines()
    frames = mp4.parent / "frames"; frames.mkdir(exist_ok=True)
    shown: list[str] = []
    for i, line in enumerate(lines):
        try: d = json.loads(line); shown.append(f"{d['ts']} {d['kind']}")
        except Exception: shown.append(line[:90])
        img = Image.new("RGB", (1280, 800), (5, 5, 8)); dr = ImageDraw.Draw(img)
        dr.text((40, 30), "JARVIS — collaudo definitivo (registrazione senza tagli)",
                fill=(212, 175, 55))
        for j, s in enumerate(shown[-28:]): dr.text((40, 80 + j * 24), s[:110], fill=(230, 230, 230))
        img.save(frames / f"f{i:04d}.png")
    r = subprocess.run(["ffmpeg", "-y", "-framerate", "2", "-i", str(frames / "f%04d.png"),
                        "-c:v", "libx264", "-pix_fmt", "yuv420p", str(mp4)],
                       capture_output=True, text=True)
    return str(mp4) if r.returncode == 0 and mp4.exists() else \
        "non disponibile: ffmpeg fallito, restano frame+log JSONL"

if __name__ == "__main__":
    raise SystemExit(main())
