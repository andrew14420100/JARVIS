"""Pipeline voce italiana: normalizzazione, streaming, sessione, latenze."""
from jarvis.voice.italian import (EchoGate, EndpointPolicy, StageLatencies,
                                  WakeSession, apply_volume_pcm16,
                                  duck_pcm16, normalize_for_speech_it,
                                  numero_in_parole, ordinale_in_parole,
                                  split_for_streaming)


def test_numeri_in_parole():
    assert numero_in_parole(0) == "zero"
    assert numero_in_parole(21) == "ventuno"
    assert numero_in_parole(28) == "ventotto"
    assert numero_in_parole(33) == "trentatré"
    assert numero_in_parole(108) == "centotto"
    assert numero_in_parole(1000) == "mille"
    assert numero_in_parole(2026) == "duemilaventisei"
    assert numero_in_parole(1_250_000) == "un milione duecentocinquantamila"
    assert ordinale_in_parole(1) == "primo"
    assert ordinale_in_parole(23) == "ventitreesimo"


def test_normalizzazione_date_ore_valute():
    n = normalize_for_speech_it
    assert n("Sono le 21:45 del 22/12/2026.") == (
        "Sono le ventuno e quarantacinque del ventidue dicembre "
        "duemilaventisei.")
    assert n("Costa 4,99 €, sconto 20% fino al 1/1/2027.") == (
        "Costa quattro euro e novantanove centesimi, sconto venti per "
        "cento fino al primo gennaio duemilaventisette.")
    assert n("1.250 file, 3,5 GB, 18°C, 25 km/h") == (
        "milleduecentocinquanta file, tre virgola cinque gigabyte, "
        "diciotto gradi, venticinque chilometri orari")
    assert n("È il 1° tentativo, Sig. Colazzo.") == (
        "È il primo tentativo, Signor Colazzo.")
    assert n("fino al 1 gennaio 2027") == "fino al primo gennaio duemilaventisette"
    # markdown/link/emoji mai letti ad alta voce
    assert "http" not in n("**Vedi** https://esempio.it/x subito")
    # nomi tecnici pronunciabili
    assert n("Jarvis, apri WhatsApp") == "Giarvis, apri Uotsapp"
    # idempotente sul testo già in parole
    testo = "Buonasera, signore. I sistemi sono operativi."
    assert n(testo) == testo
    assert n(n("Alle 9:05 del 3/3/2026, 85%.")) == n("Alle 9:05 del 3/3/2026, 85%.")


def test_streaming_pause_e_prima_clausola_corta():
    chunks = split_for_streaming(
        "Buonasera, signore, i sistemi sono operativi e la rete è stabile, "
        "procedo con il controllo completo di tutti i moduli. Fatto?")
    assert len(chunks) >= 3
    assert len(chunks[0].text) <= 95  # primo audio rapido
    assert chunks[0].pause_after_ms == 140   # virgola
    assert chunks[-2].pause_after_ms == 320  # punto
    assert chunks[-1].pause_after_ms == 0
    assert split_for_streaming("") == []


def test_volume_costante_e_ducking():
    import struct
    quiet = struct.pack("<8000h", *([300] * 8000))
    loud = struct.pack("<8000h", *([20000] * 8000))
    for pcm in (quiet, loud):
        out = apply_volume_pcm16(pcm)
        samples = struct.unpack("<8000h", out)
        peak = max(abs(s) for s in samples) / 32768
        assert peak <= 0.93  # limiter
    ducked = duck_pcm16(loud)
    assert max(struct.unpack("<8000h", ducked)) < 20000 // 3  # circa -12 dB
    assert apply_volume_pcm16(b"\x00\x00" * 100) == b"\x00\x00" * 100


def test_sessione_wake_senza_ripetere():
    now = [1000.0]
    session = WakeSession(followup_seconds=12, clock=lambda: now[0])
    assert session.needs_wake_word()
    assert not session.on_user_turn()          # standby: serve "Jarvis"
    assert session.on_wake()                   # attivazione
    assert not session.on_wake()               # eco in sessione: non riattiva
    session.on_reply_start()
    now[0] += 30                               # risposta lunga: niente timeout
    assert session.tick() == "active"
    session.on_reply_end()
    now[0] += 5
    assert not session.needs_wake_word()       # follow-up: niente ripetizione
    assert session.on_user_turn()
    assert session.followup_turns == 1
    session.on_reply_end()
    now[0] += 13                               # finestra scaduta
    assert session.needs_wake_word()
    session.on_wake()
    session.on_stop()                          # "Jarvis stop"
    assert session.needs_wake_word()
    assert session.wake_count == 2


def test_endpoint_frase_sospesa():
    policy = EndpointPolicy()
    assert policy.is_endpoint(silence=0.45, speech=2.0, partial_text="apri la porta")
    assert not policy.is_endpoint(silence=0.45, speech=2.0,
                                  partial_text="apri la porta e")
    assert policy.is_endpoint(silence=1.0, speech=2.0,
                              partial_text="apri la porta e")
    assert not policy.is_endpoint(silence=2.0, speech=0.1)  # troppo breve


def test_echo_gate_barge_in():
    gate = EchoGate()
    # eco delle casse: respinta anche se forte
    assert gate.decide(mic_rms=0.05, noise_floor=0.001, echo_correlation=0.95,
                       speech_seconds=0.6, jarvis_speaking=True) == "reject"
    # voce vera sopra il rumore: accettata
    assert gate.decide(mic_rms=0.05, noise_floor=0.001, echo_correlation=0.2,
                       speech_seconds=0.6, jarvis_speaking=True) == "accept"
    # troppo breve: ducking e verifica, niente taglio immediato
    assert gate.decide(mic_rms=0.05, noise_floor=0.001, echo_correlation=0.2,
                       speech_seconds=0.1, jarvis_speaking=True) == "duck"
    # sotto il rumore di fondo: respinta
    assert gate.decide(mic_rms=0.001, noise_floor=0.001, echo_correlation=0.0,
                       speech_seconds=0.6, jarvis_speaking=False) == "reject"


def test_latenze_mediana_p95_solo_misure():
    lat = StageLatencies()
    assert lat.summary()["primo_audio"]["median_ms"] is None
    for ms in (100, 120, 110, 130, 900):
        lat.record("primo_audio", ms)
    out = lat.summary()["primo_audio"]
    assert out == {"samples": 5, "last_ms": 900, "median_ms": 120,
                   "p95_ms": 900}
