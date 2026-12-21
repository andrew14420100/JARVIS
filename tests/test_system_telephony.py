"""Telephony Engine: AudioSocket, allowlist/PIN, costi, outbound, barge-in."""
import hashlib
import struct
import uuid

from jarvis.system.telephony import (
    AS_AUDIO, AS_DTMF, AS_UUID, CallSession, TelephonyEngine,
    encode_frame, normalize_number, parse_frames,
)


def test_audiosocket_frame_roundtrip():
    uid = uuid.uuid4()
    data = encode_frame(AS_UUID, uid.bytes) + encode_frame(AS_DTMF, b"5") \
        + encode_frame(AS_AUDIO, b"\x01\x00" * 160)
    frames, rest = parse_frames(data)
    assert rest == b""
    assert [k for k, _ in frames] == [AS_UUID, AS_DTMF, AS_AUDIO]
    assert uuid.UUID(bytes=frames[0][1]) == uid
    frames2, rest2 = parse_frames(data[:5])
    assert frames2 == [] and rest2 == data[:5]


def test_normalize_number_it():
    assert normalize_number("3331234567") == "+393331234567"
    assert normalize_number("0039 333 1234567") == "+393331234567"
    assert normalize_number("+39 06 123456") == "+3906123456"


def test_allowlist_pin_rate_limit(monkeypatch):
    monkeypatch.setenv("JARVIS_PHONE_ALLOWLIST", "+393331234567")
    monkeypatch.setenv("JARVIS_PHONE_PIN_SHA256",
                       hashlib.sha256(b"2468").hexdigest())
    tel = TelephonyEngine()
    assert tel.authorize_caller("3331234567")["ok"] is True
    assert tel.authorize_caller("+3906123456")["ok"] is False
    session = CallSession("c1", "+393331234567")
    for digit in "2468#":
        tel.check_pin(session, digit)
    assert session.authorized is True
    bad = CallSession("c2", "+393331234567")
    for digit in "0000#":
        tel.check_pin(bad, digit)
    assert bad.authorized is False


def test_outbound_disabilitato_e_budget(monkeypatch):
    monkeypatch.delenv("JARVIS_PHONE_OUTBOUND", raising=False)
    tel = TelephonyEngine()
    assert tel.outbound_call("+393331234567", authorized=True)["ok"] is False
    assert tel.record_audio is False
    status = tel.status()
    assert status["outbound_enabled"] is False
    assert status["budget_eur_day"] > 0


def test_barge_in_e_trascrizione_thread():
    class FakeCore:
        def chat(self, text, thread_id=None, project=None):
            return {"ok": True, "content": f"Ricevuto, signore: {text}",
                    "thread_id": thread_id}

    tel = TelephonyEngine(core=FakeCore())
    session = CallSession("c1", "+393331234567", authorized=True)
    reply = tel.handle_utterance(session, "come sta il progetto?")
    assert "Ricevuto" in reply
    assert [t["role"] for t in session.transcript] == ["user", "assistant"]
    session.speaking = True
    loud = struct.pack("<160h", *([4000] * 160))
    assert tel.note_audio_while_speaking(session, loud) is True
    assert session.barge_ins == 1 and session.speaking is False


def test_preset_ehiweb_e_password_mai_esposta(monkeypatch):
    monkeypatch.setenv("JARVIS_PHONE_NUMBER", "+3906123456")
    monkeypatch.setenv("SIP_USERNAME", "06123456")
    monkeypatch.setenv("SIP_PASSWORD", "segreto-di-prova")
    tel = TelephonyEngine()
    setup = tel.setup_status()
    assert setup["preset"]["sip_server"] == "sip.vivavox.it"
    assert setup["preset"]["stun_server"] == "stun.sip.vivavox.it"
    assert setup["fields"]["sip_password_configured"] is True
    assert "segreto-di-prova" not in str(setup)
    assert setup["ready_for_registration_test"] is True


def test_sip_options_ping_server_locale():
    import socket as _socket
    import threading as _threading
    srv = _socket.socket(_socket.AF_INET, _socket.SOCK_DGRAM)
    srv.bind(("127.0.0.1", 0))
    port = srv.getsockname()[1]

    def reply():
        data, addr = srv.recvfrom(4096)
        assert data.startswith(b"OPTIONS")
        srv.sendto(b"SIP/2.0 200 OK\r\nContent-Length: 0\r\n\r\n", addr)

    _threading.Thread(target=reply, daemon=True).start()
    out = TelephonyEngine().sip_options_ping("127.0.0.1", port, timeout=3)
    srv.close()
    if not out["ok"] and "permitted" in out.get("error", ""):
        import pytest
        pytest.skip("UDP non consentito in questo ambiente sandbox")
    assert out["ok"] is True and "200" in out["response"]
