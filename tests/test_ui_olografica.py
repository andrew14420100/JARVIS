"""UI olografica JARVIS: interfaccia invisibile, 20 stati riconoscibili,
SPEAKING da AnalyserNode reale (fallback stimato dichiarato), sound design
a bus separati, ologrammi contestuali da API reali.

Test comportamentali, non solo stringhe: i parametri di stato vengono
estratti e confrontati numericamente; Sound/VoiceOut vengono eseguiti in
Node con stub minimi; se Playwright è disponibile, la pagina vera viene
guidata da tastiera (barra che compare digitando, Esc, menu, ologramma).
"""
import json
import re
import shutil
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

UI = (Path(__file__).parent.parent / "jarvis/system/ui.html").read_text("utf-8")

STATES = ["BOOT", "IDLE", "WAKE", "LISTENING", "UNDERSTANDING", "THINKING",
          "RESEARCHING", "PLANNING", "EXECUTING", "MULTITASKING", "SPEAKING",
          "INTERRUPTED", "CONFIRMATION", "SUCCESS", "WARNING", "ERROR",
          "RECONNECTING", "OFFLINE", "SLEEP", "SHUTDOWN"]


def _targets():
    m = re.search(r"const TARGET=\{(.*?)\n const cur=", UI, re.S)
    assert m, "TARGET assente"
    out = {}
    for name, body in re.findall(r"(\w+):\{([^}]+)\}", m.group(1)):
        out[name] = {k: float(v) for k, v in
                     re.findall(r"(\w+):(-?[\d.]+)", body)}
    return out


def test_venti_stati_parametri_distinti_e_riconoscibili():
    t = _targets()
    assert list(t) == STATES
    keys = set(t["IDLE"])
    assert {"energy", "gather", "assemble", "morph", "flow", "impulse",
            "ring", "filament", "jitter", "camera", "breath", "bloom",
            "spin"} <= keys
    # ogni stato ha una firma visiva unica
    sigs = {tuple(sorted(v.items())) for v in t.values()}
    assert len(sigs) == 20
    # semantica richiesta: ascolto raccoglie, comprensione stabilizza,
    # ragionamento riorganizza, ricerca espande, esecuzione impulsi,
    # conferma attesa, riposo respiro, spegnimento disassembla
    assert t["LISTENING"]["gather"] > 0.6
    assert t["UNDERSTANDING"]["jitter"] < t["LISTENING"]["jitter"]
    assert t["THINKING"]["morph"] > 0.8
    assert t["RESEARCHING"]["gather"] < -0.6
    assert t["RESEARCHING"]["camera"] > t["LISTENING"]["camera"]
    assert t["EXECUTING"]["impulse"] == 1 and t["EXECUTING"]["flow"] > 1.4
    assert t["CONFIRMATION"]["flow"] < 0.4 and t["CONFIRMATION"]["spin"] < 0.4
    assert t["SLEEP"]["breath"] == max(v["breath"] for v in t.values())
    assert t["SLEEP"]["energy"] < t["IDLE"]["energy"]
    assert t["SHUTDOWN"]["assemble"] == 0 and t["BOOT"]["assemble"] == 1
    assert t["OFFLINE"]["energy"] < 0.2 and t["ERROR"]["assemble"] < 0.8
    # inerzia: molle smorzate, fasi accumulate, niente salti/random a frame
    assert "molle smorzate" in UI and "vel[k]+=" in UI
    assert "phase+=dt*cur.spin" in UI


def test_interfaccia_invisibile_di_default():
    # solo il nucleo: barra scrittura nascosta finché non si digita
    assert "body.composer-open #composer{opacity:1" in UI
    assert "#composer{opacity:0" in UI
    assert "openComposer(e.key)" in UI          # digitando compare
    assert "if(e.key==='/')" in UI              # tasto /
    assert "body.chrome-idle #hudBrand" in UI   # chrome svanisce da sola
    assert "body.chat-dim #chat" in UI          # chat non permanente
    assert 'id="micOrb"' in UI                  # voce sempre raggiungibile
    # niente tecnica in scena: agenti/autonomia/latenze fuori dal default
    assert "agenti in organigramma" not in UI
    assert "Latenza ${" not in UI and "primo token '+" not in UI.split(
        "draft.meta")[0].split("noteLatency")[-1]
    # funzioni dal menu discreto / tastiera / voce
    for cid in ('id="menuWrite"', 'id="menuVoice"', 'id="menuHoloWeather"',
                'id="menuHoloCalendar"', 'id="menuHoloTelemetry"'):
        assert cid in UI, cid
    assert "k==='m'" in UI and "k==='v'" in UI


def test_speaking_analyser_reale_fallback_dichiarato():
    # niente pulsazione sinusoidale inventata per la voce
    assert "Math.sin(ms/105)" not in UI and "pulsazione del parlato" not in UI
    # percorso reale: TTS backend -> AnalyserNode -> bus voce
    assert "VoiceOut" in UI and "decodeAudioData" in UI
    assert "this.analyser.connect(Sound.buses.voice)" in UI
    assert "/api/system/voice/capabilities" in UI
    # fallback distinto in codice e in interfaccia
    assert "'fallback-stimato'" in UI and "onboundary" in UI
    assert "livello stimato" in UI and "audio reale" in UI


def test_ologrammi_da_api_reali():
    assert "/api/system/monitor" in UI                       # telemetria
    assert "/api/system/workspace/office/briefing" in UI     # calendario
    assert "sezioni/calendario/items" not in UI
    assert "/api/system/workspace/sections/calendario/items" in UI
    assert "api.open-meteo.com" in UI                        # meteo reale
    assert "non invento il meteo" in UI                      # onestà
    assert "contextualHologram" in UI and "Holo.close" in UI


def _run_node(script):
    node = shutil.which("node")
    if not node:
        pytest.skip("node non disponibile")
    r = subprocess.run([node, "-e", script], capture_output=True,
                       text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout.strip().splitlines()[-1])


def test_sound_bus_e_voiceout_comportamento_node():
    start = UI.index("const Sound={")
    end = UI.index("/* primo gesto utente")
    block = UI[start:end]
    script = """
const store={};const localStorage={getItem:k=>store[k]??null,
 setItem:(k,v)=>store[k]=String(v)};
const $=()=>null;const document={querySelectorAll:()=>[],
 activeElement:null};
const apiOptional=async()=>null;
""" + block + """
const out={};
out.normalFx=Sound.busGain('fx');
Sound.setMode; // esiste
Sound.mode='silent';out.silentFx=Sound.busGain('fx');
Sound.mode='night';out.nightFx=Sound.busGain('fx');
out.nightAmbient=Sound.busGain('ambient');
out.nightVoice=Sound.busGain('voice');
Sound.mode='normal';Sound.volumes.voice=.2;out.voiceVol=Sound.busGain('voice');
out.fxUnchanged=Sound.busGain('fx');
// VoiceOut fallback: impulso parola poi decadimento, mai sinusoide
VoiceOut.mode='fallback-stimato';VoiceOut.level=0;VoiceOut.wordPulse();
out.afterWord=VoiceOut.level;VoiceOut.sample();out.decayed=VoiceOut.level;
console.log(JSON.stringify(out));"""
    out = _run_node(script)
    assert out["normalFx"] == pytest.approx(0.5)
    assert out["silentFx"] == 0
    assert 0 < out["nightFx"] < out["normalFx"]
    assert out["nightAmbient"] < out["nightFx"]
    assert out["voiceVol"] == pytest.approx(0.2)
    assert out["fxUnchanged"] == pytest.approx(0.5)  # bus indipendenti
    assert out["afterWord"] > 0.4 and 0 < out["decayed"] < out["afterWord"]


# --- comportamento reale in browser, se Playwright è installato ---
_STUB = {
    "/api/system/workspace/sections": {"sections": [
        {"slug": "jarvis", "label": "JARVIS", "records": 0},
        {"slug": "calendario", "label": "Calendario", "records": 1}]},
    "/api/system/status": {"version": "test"},
    "/api/system/workspace/overview": {"agents": [], "open_tasks": 0,
                                       "autonomy": "test"},
    "/api/system/models": {"catalog": [], "installed": []},
    "/api/system/orchestrator/runs": {"runs": []},
    "/api/system/workspace/agents": {"agents": []},
    "/api/system/events": {"items": []},
    "/api/system/ui-state": {"state": "IDLE"},
    "/api/system/monitor": {"cpu": {"percent": 12},
                            "ram": {"percent": 40, "used_gb": 1.6,
                                    "total_gb": 4},
                            "gpu": {"available": False}, "disks": [],
                            "uptime_seconds": 3600},
    "/api/system/workspace/office/briefing": {
        "today_events": [], "tasks": {"open": 1, "overdue": 0,
                                      "due_today": 0}},
    "/api/system/workspace/sections/calendario/items": {"items": []},
    "/api/system/voice/capabilities": {"tts": {"available": False}},
    "/api/system/threads": {"threads": []},
}


def test_comportamento_browser_tastiera_e_ologramma():
    pw = pytest.importorskip("playwright.sync_api")

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            path = self.path.split("?")[0]
            if path.endswith("/ui"):
                body, ctype = UI.encode(), "text/html; charset=utf-8"
            else:
                body = json.dumps(_STUB.get(path, {})).encode()
                ctype = "application/json"
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.end_headers()
            self.wfile.write(body)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        with pw.sync_playwright() as p:
            browser = p.chromium.launch(args=[
                "--use-gl=swiftshader", "--enable-unsafe-swiftshader"])
            page = browser.new_page(viewport={"width": 1280, "height": 800})
            page.goto(f"http://127.0.0.1:{srv.server_address[1]}"
                      "/api/system/ui")
            page.wait_for_timeout(2500)
            vis = ("e=>{const s=getComputedStyle(e);"
                   "return +s.opacity>0.05&&s.pointerEvents!=='none'}")
            assert not page.eval_on_selector("#composer", vis)
            page.keyboard.press("/")
            page.wait_for_timeout(500)
            assert page.eval_on_selector("#composer", vis)
            assert page.evaluate("document.activeElement.id") == "chatText"
            page.keyboard.press("Escape")
            page.wait_for_timeout(500)
            assert not page.eval_on_selector("#composer", vis)
            page.keyboard.type("ciao")
            page.wait_for_timeout(500)
            assert page.eval_on_selector("#composer", vis)
            assert page.eval_on_selector("#chatText", "e=>e.value") == "ciao"
            page.keyboard.press("Escape")
            page.mouse.move(640, 400)
            page.click("#burger")
            page.wait_for_timeout(600)
            assert page.evaluate(
                "document.body.classList.contains('menu-open')")
            page.click("#menuHoloTelemetry")
            page.wait_for_timeout(1200)
            card = page.evaluate(
                "document.querySelector('#holo .holoCard')"
                "?.innerText||''")
            assert "TELEMETRIA" in card and "12%" in card
            page.keyboard.press("Escape")
            page.wait_for_timeout(600)
            assert page.evaluate(
                "!document.querySelector('#holo .holoCard')")
            # stati: parametri del nucleo si muovono davvero verso il target
            page.evaluate("window.JARVIS_UI.setState('LISTENING')")
            page.wait_for_timeout(1500)
            gather = page.evaluate(
                "window.JARVIS_UI.coreParams().gather")
            assert gather > 0.35
            page.evaluate("window.JARVIS_UI.setState('SPEAKING')")
            hud = page.evaluate(
                "document.getElementById('hudState').textContent")
            assert "livello stimato" in hud or "audio reale" in hud
            browser.close()
    finally:
        srv.shutdown()
