"""Ciclo 3 parte B: voce (WER, guadagno microfono ovattato, latenze, TTS
progressivo) e interfaccia (nucleo dorato in area dedicata, organigramma
SVG, pannello incarichi realtime, chat streaming)."""
import math
from pathlib import Path

from jarvis.system.voice import (DeclaredFallbackTTS, EnergyVAD, LatencyTracker,
                                 normalize_gain_pcm16, pcm16_samples,
                                 samples_to_pcm16, synthesize_stream,
                                 word_error_rate)

UI = (Path(__file__).parent.parent / "jarvis/system/ui.html").read_text("utf-8")


def test_wer_italiano_normalizzato():
    assert word_error_rate("Buonasera, signore!", "buonasera signore") == 0.0
    assert word_error_rate("apri il progetto del sito",
                           "apri il progetto sito") == 0.2
    assert word_error_rate("tre attività chiuse", "tre attivita chiuse") == 0.0
    assert word_error_rate("", "") == 0.0
    assert word_error_rate("ciao", "") == 1.0


def _tone(seconds=0.5, rate=16000, amp=0.01, hz=180):
    return samples_to_pcm16(
        amp * 32768 * math.sin(2 * math.pi * hz * i / rate)
        for i in range(int(seconds * rate)))


def test_guadagno_microfono_ovattato():
    quiet = _tone(amp=0.008)  # microfono debole/ovattato
    boosted = normalize_gain_pcm16(quiet)
    rms = lambda p: math.sqrt(sum(s * s for s in pcm16_samples(p))
                              / len(pcm16_samples(p))) / 32768
    assert rms(boosted) > rms(quiet) * 4
    assert max(abs(s) for s in pcm16_samples(boosted)) <= 32768
    # il VAD vede il parlato dopo il guadagno, non prima
    assert not EnergyVAD().feed(quiet)["speaking"]
    assert EnergyVAD().feed(boosted)["speaking"]
    # silenzio e segnale già forte restano invariati
    assert normalize_gain_pcm16(b"\x00\x00" * 800) == b"\x00\x00" * 800
    loud = _tone(amp=0.5)
    assert normalize_gain_pcm16(loud) == loud


def test_latency_tracker_solo_misure_reali():
    t = LatencyTracker()
    assert t.status() == {"samples": 0, "last_ms": None, "avg_ms": None}
    t.record(100)
    out = t.record(300)
    assert out == {"samples": 2, "last_ms": 300, "avg_ms": 200}


def test_tts_progressivo_fallback_dichiarato():
    rows = list(synthesize_stream(
        DeclaredFallbackTTS(),
        "Buonasera, signore. I sistemi sono operativi."))
    assert [r[0] for r in rows] == ["Buonasera, signore.",
                                    "I sistemi sono operativi."]
    assert all(r[1] is None and r[2] >= 0 for r in rows)


def test_ui_nucleo_dorato_area_dedicata_senza_sovrapposizioni():
    assert 'id="coreBox"' in UI and 'id="gl"' in UI
    # canvas confinato nel box, non fullscreen dietro il testo
    assert "#gl{position:fixed" not in UI
    assert "#coreBox{position:relative" in UI
    assert "uMorph" in UI and "uPulse" in UI  # morph organico + eventi
    assert "prefers-reduced-motion" in UI
    assert "Math.min(devicePixelRatio||1,1.75)" in UI  # DPR cap 4K
    assert "frameMs>26" in UI  # FPS adattivo


def test_ui_tempo_reale_e_organigramma_svg():
    for endpoint in ("/api/system/orchestrator/runs",
                     "/api/system/workspace/agents",
                     "/api/system/events?limit=40"):
        assert endpoint in UI
    assert 'id="rail"' in UI and "Incarichi · tempo reale" in UI
    assert "orgSvg" in UI and "orgLink" in UI and "paintOrgStates" in UI
    assert "setInterval" in UI and "pollLive" in UI
    assert "nessun dato simulato" in UI  # degrado onesto dichiarato


def test_ui_voce_streaming_e_chat_parallele():
    assert "/api/system/chat/stream" in UI
    assert "primo token" in UI  # latenza misurata (telemetria, non in scena)
    assert "speakSentence" in UI and "armSilenceVAD" in UI
    assert "jarvis" in UI.lower() and "wakeBtn" in UI and "micBtn" in UI
    assert "Sound Blaster" in UI  # limite microfono dichiarato in UI
    assert "newTab" in UI and "historyBtn" in UI


def test_ui_sfera_neurale_viva_webgl():
    # nodi in volume, archi dinamici che si ricablano, impulsi viaggianti
    for marker in ("nodePos", "makeArc", "arcBirth", "impA", "uFrac",
                   "ricablaggio", "filamenti 3D instanziati"):
        assert marker in UI, marker
    # profondità volumetrica + bloom selettivo + transizioni di stato
    assert "strati di profondità" in UI and "bloom selettivo" in UI
    assert "TARGET=" in UI and "SPEAKING" in UI and "EXECUTING" in UI
    # reazione a voce ed eventi reali, qualità adattiva dispositivo/DPR/FPS
    assert "corePulse" in UI and "audioLevel" in UI
    assert "deviceMemory" in UI and "hardwareConcurrency" in UI
    assert "Math.min(devicePixelRatio||1,1.75)" in UI and "frameMs>26" in UI
    # nessun testo sopra la sfera: canvas nel box, didascalia separata sotto
    assert "#gl{position:fixed" not in UI and 'id="coreCaption"' in UI


def test_ui_neural_router_sezione_e_fallback_onesto():
    assert "/api/system/neural-router" in UI
    assert "/api/system/neural-router/priorities" in UI  # POST priorità
    assert "nrSavePriorities" in UI and "prioInput" in UI
    for label in ("Rotta attiva", "Quota", "Latenza media", "Errori",
                  "Consumo e costi complessivi",
                  "Cronologia dei cambi di rotta", "Priorità"):
        assert label in UI, label
    # endpoint assente: dichiarato, nessun numero simulato
    assert "endpoint non ancora attivo" in UI
    assert "non mostro numeri simulati" in UI


def test_ui_nessuna_dicitura_tecnica_e_autorizzazioni_separate():
    # mappa umana italiana per eventi/stati/tool
    assert "EVENT_LABEL" in UI and "humanEvent" in UI and "humanTool" in UI
    assert "'orchestrator.step_working':'Passo dell’incarico in corso'" in UI
    assert "awaiting_confirmation:'In attesa di autorizzazione'" in UI
    # i codici grezzi non vengono più stampati in interfaccia
    # (a.state resta solo come classe CSS, mai come testo visibile)
    assert ">${esc(e.type)}<" not in UI
    assert ">${esc(a.state)}<" not in UI
    assert "`${last.type}" not in UI
    # autorizzazioni in sezione separata e distinta dagli incarichi attivi
    assert 'class="authBox"' in UI
    assert "In attesa di autorizzazione (" in UI
    assert "nessuna azione sensibile parte senza consenso" in UI


def test_ui_pannello_incarichi_ridimensionabile_e_dettaglio():
    assert 'id="railGrip"' in UI and "jarvis_rail_w" in UI  # trascinabile
    assert "railCollapse" in UI and "jarvis_rail_collapsed" in UI
    assert 'id="railToggle"' in UI and 'id="railScrim"' in UI  # cassetto tablet/iPhone
    assert "toggleRun" in UI and "runDetail" in UI
    for label in ("Avanzamento", "Deleghe tra agenti", "Documenti e collegamenti",
                  "Autorizzazione richiesta"):
        assert label in UI, label
    # responsive: 4K, tablet (cassetto <=1380), iPhone
    assert "min-width:2200px" in UI and "max-width:1380px" in UI
    assert "max-width:760px" in UI
