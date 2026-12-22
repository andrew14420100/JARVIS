"""UI cinematografica JARVIS: nucleo WebGL fullscreen stratificato,
menu discreto on-demand (niente sidebar/dashboard di default), 20 stati
da BOOT a SHUTDOWN guidati da eventi reali, suoni WebAudio originali
regolabili/muto, analizzatore audio a bande, funzioni esistenti intatte."""
import re
from pathlib import Path

UI = (Path(__file__).parent.parent / "jarvis/system/ui.html").read_text("utf-8")

EXPECTED_STATES = [  # 20 stati di specifica, ordine esatto
    "BOOT", "IDLE", "WAKE", "LISTENING", "UNDERSTANDING", "THINKING",
    "RESEARCHING", "PLANNING", "EXECUTING", "MULTITASKING", "SPEAKING",
    "INTERRUPTED", "CONFIRMATION", "SUCCESS", "WARNING", "ERROR",
    "RECONNECTING", "OFFLINE", "SLEEP", "SHUTDOWN",
]


def test_venti_stati_da_boot_a_shutdown():
    m = re.search(r"const CORE_STATES=\[(.*?)\];", UI, re.S)
    assert m, "CORE_STATES assente"
    states = re.findall(r"'([A-Z_]+)'", m.group(1))
    assert states == EXPECTED_STATES
    assert len(states) == 20
    # ogni stato ha colore oro/ambra adattivo e parametri di movimento
    for st in EXPECTED_STATES:
        assert f"{st}:[" in UI, f"colore mancante per {st}"
        assert f"{st}:{{energy:" in UI, f"TARGET mancante per {st}"
    # etichette italiane discrete per l'HUD
    assert "STATE_LABEL" in UI and "CONFIRMATION:'In attesa di autorizzazione'" in UI


def test_stati_guidati_da_eventi_reali():
    # avvio/autenticazione/spegnimento
    assert "let state='BOOT'" in UI
    assert "setState('CONFIRMATION')" in UI  # 401 -> token/approvazione
    assert "addEventListener('pagehide',()=>setState('SHUTDOWN'))" in UI
    assert "setState('OFFLINE')" in UI  # backend irraggiungibile / polling KO
    # voce: wake word, trascrizione, ascolto
    assert "setState('WAKE',900)" in UI
    assert "setState('UNDERSTANDING')" in UI
    # chat: comprensione/instradamento -> elaborazione -> parola al primo token
    assert "setState('THINKING')" in UI
    assert "setState('SPEAKING')" in UI
    # barge-in reale -> INTERRUPTED; riposo da non-disturbare backend
    assert "setState('INTERRUPTED',700)" in UI
    assert "backend==='SLEEP'" in UI and "/api/system/ui-state" in UI
    # lavoro reale dal polling: ricerca, multitasking, conferma, esiti, retry
    for marker in ("'RESEARCHING':'EXECUTING',2600", "setState('MULTITASKING')",
                   "setState('CONFIRMATION')", "setState('SUCCESS',2800)",
                   "setState('RECONNECTING',2400)", "setState('EXECUTING')",
                   "setState('PLANNING')"):
        assert marker in UI, marker
    # gli stati protetti non vengono rubati dal polling
    assert "PROTECTED_STATES" in UI and "stateProtected()" in UI


def test_nucleo_fullscreen_senza_sidebar_dashboard_default():
    # canvas a tutto schermo dentro il suo contenitore
    assert "#homeView{position:absolute;inset:0}" in UI
    assert "#coreBox{position:relative;width:100%;height:100%" in UI
    assert "#gl{position:fixed" not in UI
    # menu funzioni chiuso di default, cassetto on-demand
    assert "transform:translateX(106%)" in UI
    assert "body.menu-open #side{transform:translateX(0)}" in UI
    assert 'id="burger"' in UI and "toggleMenu" in UI
    # pannello incarichi mai aperto di default
    assert "rail.classList.add('collapsed')" in UI
    assert "#rail.open{transform:translateX(0)}" in UI
    # tab/contatori non invadono la scena
    assert "#tabs,#newTabBtn,#historyBtn,#railToggle,#counters{display:none!important}" in UI
    # testo discreto: HUD minimo, saluto che svanisce con la conversazione
    assert 'id="hudBrand"' in UI and 'id="hudState"' in UI
    assert "body.has-msgs #greet" in UI
    # microfono protagonista nel composer minimale
    assert 'id="micBtn"' in UI and "#micBtn{width:48px" in UI
    # schermo intero vero
    assert "requestFullscreen" in UI and 'id="fsBtn"' in UI


def test_webgl_stratificato_procedurale_bloom():
    for marker in (
        "NUCLEO OLOGRAFICO",                    # non pianeta/scheda sferica
        "filamenti 3D instanziati",              # filamenti organici
        "anelli concentrici incompleti",         # anelli con varco proprio
        "connessioni neurali dinamiche",         # nodi in volume + archi
        "particelle coerenti con inerzia",       # molle smorzate
        "assemblaggio/disassemblaggio",
        "centro luminoso volumetrico",           # cuore Fresnel
        "bloom selettivo", "profondità di campo simulata",
        "rifrazione leggera", "camera delicata",
        "WebGL2/GLSL", "drawArraysInstanced",    # instancing GPU
        "nodePos", "makeArc", "impA",            # rete + impulsi esistenti
        "ricablaggio lento",
    ):
        assert marker in UI, marker
    # qualità adattiva: DPR con tetto, budget pixel 4K, scala su FPS reali
    assert "Math.min(devicePixelRatio||1,1.75)" in UI
    assert "budget pixel a tutto schermo" in UI
    assert "frameMs>26" in UI
    assert "prefers-reduced-motion" in UI
    # nessun asset esterno: tutto procedurale in un file
    assert not re.search(r'<script[^>]+src=', UI)
    assert not re.search(r'<link[^>]+href="https?://', UI)


def test_suoni_webaudio_originali_regolabili_muto():
    assert "const Sound={" in UI
    assert "createOscillator" in UI and "createDynamicsCompressor" in UI
    assert "nessun campione" in UI  # sintesi originale, niente sample
    for name in ("'boot'", "'wake'", "'listen'", "'complete'", "'error'",
                 "'shutdown'", "'confirm'", "'warn'"):
        assert name in UI, name
    # volumi separati voce/effetti/ambiente + modalità, persistenti
    for key in ("jarvis_vol_voice", "jarvis_vol_fx", "jarvis_vol_ambient",
                "jarvis_sound_mode", "jarvis_sound_muted"):
        assert key in UI, key
    for cid in ('id="volVoice"', 'id="volFx"', 'id="volAmbient"',
                'id="soundMode"', 'id="soundBtn"'):
        assert cid in UI, cid
    assert "setVolume" in UI and "toggleMute" in UI and "setMode" in UI
    for name in ("'think'", "'holo'", "'holoClose'"):
        assert name in UI, name
    # niente autoplay prima del gesto utente
    assert "niente autoplay" in UI


def test_analizzatore_audio_a_bande():
    # microfono reale: livello + bande bassi/medi/alti
    assert "getByteFrequencyData" in UI
    assert "audioBands={bass:band(1,9),mid:band(9,64),treble:band(64,190)}" in UI
    # le bande alimentano gli shader del nucleo
    for uniform in ("uBass", "uMid", "uTreble"):
        assert uniform in UI, uniform
    # anche i suoni di interfaccia passano da un AnalyserNode reale
    assert "Sound.analyser" in UI
    assert "armSilenceVAD" in UI and "wakeBtn" in UI  # voce esistente intatta


def test_funzioni_esistenti_preservate_on_demand():
    for endpoint in ("/api/system/chat/stream", "/api/system/workspace/sections",
                     "/api/system/workspace/agents", "/api/system/events?limit=40",
                     "/api/system/orchestrator/runs", "/api/system/neural-router",
                     "/api/system/memory?limit=40", "/api/system/threads?limit=40",
                     "/api/system/voice/capabilities", "/api/system/models"):
        assert endpoint in UI, endpoint
    for marker in ('id="nav"', 'id="rail"', "Incarichi · tempo reale",
                   "orgSvg", "paintOrgStates", "pollLive", "speakSentence",
                   "newTab", "historyBtn", "Sound Blaster",
                   "nessun dato simulato", 'id="menuRail"', 'id="menuHistory"',
                   'id="menuNewTab"', 'id="menuFullscreen"'):
        assert marker in UI, marker
    # perf reale esposta per il benchmark
    assert "window.__jarvisPerf" in UI and "window.JARVIS_UI" in UI
