import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from jarvis.system.latency_router import (  # noqa: E402
    BargeInGate, Candidate, EndpointDetector, HealthTracker, RuntimeIdentity,
    SentenceEmitter, SentenceSpeechQueue, StageTimer, StreamingSanitizer,
    TTSCache, answer_cache_key, answer_cache_policy, parse_sse_delta,
    plan_attempts, public_payload, rank_candidates, sanitize_conversational,
)


class SanitizeTests(unittest.TestCase):
    def test_think_and_paths_and_provider_removed(self):
        raw = ("<think>ragionamento privato</think>Ho letto il file in "
               "/home/andrea/jarvis/data.sqlite3, signore. "
               "Il provider groq-free era in cooldown per quota esaurita. "
               "Il progetto è in orario, signore.")
        out = sanitize_conversational(raw, channel="voice")
        self.assertNotIn("ragionamento", out.text)
        self.assertNotIn("/home/", out.text)
        self.assertNotIn("groq", out.text.lower())
        self.assertNotIn("cooldown", out.text.lower())
        self.assertEqual(out.text.lower().count("signore"), 1)
        self.assertIn("progetto è in orario", out.text)

    def test_windows_path_and_secret_and_traceback(self):
        raw = ("Traceback (most recent call last)\n"
               "File \"C:\\jarvis\\core.py\", line 42, in chat\n"
               "Fatto, signore: token=abc123 salvato in C:\\Users\\Andrea\\x.txt")
        out = sanitize_conversational(raw)
        self.assertNotIn("Traceback", out.text)
        self.assertNotIn("abc123", out.text)
        self.assertNotIn("C:\\", out.text)

    def test_explicit_technical_keeps_provider_and_path_but_not_think(self):
        raw = "<think>x</think>Provider groq-free, log in /var/log/jarvis.log"
        out = sanitize_conversational(raw, explicit_technical=True)
        self.assertIn("groq-free", out.text)
        self.assertIn("/var/log/jarvis.log", out.text)
        self.assertNotIn("<think>", out.text)

    def test_all_internal_becomes_human_fallback(self):
        out = sanitize_conversational("groq-free: HTTP 429 quota esaurita, cooldown 900s.")
        self.assertIn("non riesco", out.text)

    def test_streaming_think_split_across_chunks(self):
        san = StreamingSanitizer()
        pieces = ["Ciao <th", "ink>segreto lungo", "</thi", "nk>signore, fatto."]
        out = "".join(san.feed(p) for p in pieces) + san.flush()
        self.assertEqual(out, "Ciao signore, fatto.")

    def test_streaming_unclosed_think_never_emitted(self):
        san = StreamingSanitizer()
        out = san.feed("Prima. <think>mai pronunciato") + san.flush()
        self.assertEqual(out, "Prima. ")


class SentenceEmitterTests(unittest.TestCase):
    def test_first_clause_emitted_before_sentence_end(self):
        em = SentenceEmitter(first_clause_min=40)
        out = em.feed("Ho controllato i suoi progetti e le scadenze di questa "
                      "settimana, e risulta tutto in ordine")
        self.assertEqual(len(out), 1)
        self.assertTrue(out[0].endswith("settimana,"))
        rest = em.feed(" senza eccezioni. Desidera il dettaglio?") + em.flush()
        self.assertEqual(len(rest), 2)

    def test_decimals_and_abbreviations_do_not_split(self):
        em = SentenceEmitter()
        out = em.feed("Il Sig. Rossi ha pagato 4,99 euro e 3.14 è pi greco. Fatto.")
        out += em.flush()
        self.assertEqual(len(out), 2)
        self.assertIn("4,99", out[0])

    def test_internal_sentence_dropped_from_speech(self):
        em = SentenceEmitter()
        out = em.feed("Fatto, signore. Il provider groq-free era in cooldown. "
                      "Procedo con il resto.") + em.flush()
        joined = " ".join(out)
        self.assertNotIn("groq", joined)
        self.assertIn("Procedo", joined)

    def test_sse_delta_ignores_reasoning(self):
        self.assertEqual(parse_sse_delta(
            'data: {"choices":[{"delta":{"content":"Ciao"}}]}'), "Ciao")
        self.assertIsNone(parse_sse_delta(
            'data: {"choices":[{"delta":{"reasoning_content":"segreto"}}]}'))
        self.assertIsNone(parse_sse_delta("data: [DONE]"))
        self.assertIsNone(parse_sse_delta(": keepalive"))


def cand(name, **kw):
    base = dict(quality=0.8, privacy_tier="no_retention", chain_rank=0)
    base.update(kw)
    return Candidate(name, **base)


class RouterTests(unittest.TestCase):
    def test_voice_prefers_fast_measured_over_slow_quality(self):
        slow = cand("lento", quality=0.95, p95_ms=9000, success_rate=0.99,
                    samples=50, chain_rank=0)
        fast = cand("veloce", quality=0.8, p95_ms=900, success_rate=0.97,
                    samples=50, chain_rank=1)
        ranked = rank_candidates([slow, fast], task="conversation",
                                 channel="voice", now=0)
        self.assertEqual(ranked[0].candidate.name, "veloce")

    def test_hard_filters_cooldown_budget_privacy_vision(self):
        now = 1000.0
        pool = [
            cand("cooldown", cooldown_until=now + 60),
            cand("budget", budget_ratio=1.0),
            cand("trial", privacy_tier="trial", vision=True),
            cand("ok", vision=True),
            cand("cieco"),
        ]
        ranked = rank_candidates(pool, task="vision", sensitive=True,
                                 needs_vision=True, now=now)
        self.assertEqual([r.candidate.name for r in ranked], ["ok"])

    def test_scarce_quota_saved_for_complex_tasks(self):
        scarce = cand("scarso", quality=0.9, budget_ratio=0.9, p95_ms=800,
                      success_rate=0.99, samples=50)
        plenty = cand("abbondante", quality=0.85, budget_ratio=0.1,
                      p95_ms=800, success_rate=0.99, samples=50, chain_rank=1)
        easy = rank_candidates([scarce, plenty], task="conversation",
                               channel="voice", complexity=1, now=0)
        hard = rank_candidates([scarce, plenty], task="coding",
                               channel="text", complexity=3, now=0)
        self.assertEqual(easy[0].candidate.name, "abbondante")
        self.assertEqual(hard[0].candidate.name, "scarso")

    def test_voice_plan_timeouts_are_short_and_bounded(self):
        pool = [cand(f"p{i}", chain_rank=i) for i in range(6)]
        plan = plan_attempts(pool, task="conversation", channel="voice", now=0)
        self.assertLessEqual(len(plan.attempts), 3)
        self.assertTrue(all(t <= 8 for _, _, t in plan.attempts))
        self.assertEqual(plan.max_tokens, 220)
        self.assertIsNone(plan.hedge_after_ms)  # hedging mai di default

    def test_hedge_only_voice_slow_first_with_quota(self):
        slow = cand("lento", p95_ms=8000, samples=20, success_rate=0.9)
        fast = cand("veloce", quality=0.6, p95_ms=900, samples=20,
                    success_rate=0.9, chain_rank=1, budget_ratio=0.2)
        plan = plan_attempts([slow, fast], task="conversation",
                             channel="voice", allow_hedge=True, now=0)
        # Se il veloce vince già il ranking, niente hedging: è il caso buono.
        if plan.attempts[0][0] == "lento":
            self.assertEqual(plan.hedge_after_ms, 2500)
        else:
            self.assertIsNone(plan.hedge_after_ms)

    def test_health_tracker_circuit_and_half_open_probe(self):
        clock = [0.0]
        health = HealthTracker(clock=lambda: clock[0])
        health.record("p", ok=False, latency_ms=9000, error_kind="timeout")
        self.assertFalse(health.allow("p"))
        clock[0] += 121
        self.assertTrue(health.allow("p"))       # sonda half-open
        self.assertFalse(health.allow("p"))      # una sola sonda
        health.record("p", ok=True, latency_ms=800)
        self.assertTrue(health.allow("p"))
        snap = health.snapshot("p")
        self.assertEqual(snap["samples"], 2)
        self.assertFalse(snap["circuit_open"])


class VoicePipelineTests(unittest.TestCase):
    def test_endpoint_after_silence_and_suspended_word_waits(self):
        det = EndpointDetector()
        events = [det.feed(0.05, 0.02) for _ in range(20)]  # 0.4 s voce
        self.assertIn("started", events)
        out = [det.feed(0.001, 0.02, partial_text="vorrei sapere se")
               for _ in range(30)]  # 0.6 s silenzio, frase sospesa
        self.assertNotIn("endpoint", out)
        out = [det.feed(0.001, 0.02, partial_text="vorrei sapere se")
               for _ in range(25)]
        self.assertIn("endpoint", out)

    def test_short_noise_discarded_not_a_turn(self):
        det = EndpointDetector()
        [det.feed(0.05, 0.02) for _ in range(3)]  # click 60 ms
        out = [det.feed(0.001, 0.02) for _ in range(60)]
        self.assertIn("discarded", out)
        self.assertNotIn("endpoint", out)

    def test_barge_in_duck_then_accept_echo_rejected(self):
        gate = BargeInGate()
        seq = [gate.feed(rms=0.05, noise_floor=0.004, echo_correlation=0.2,
                         frame_s=0.02, jarvis_speaking=True) for _ in range(20)]
        self.assertIn("duck", seq)
        self.assertIn("accept", seq)
        self.assertLess(seq.index("duck"), seq.index("accept"))
        echo = BargeInGate()
        seq = [echo.feed(rms=0.05, noise_floor=0.004, echo_correlation=0.95,
                         frame_s=0.02, jarvis_speaking=True) for _ in range(20)]
        self.assertNotIn("accept", seq)
        self.assertIn("reject", seq)

    def test_tts_cache_and_queue_prefetch_cancel(self):
        calls = []

        def synth(text):
            calls.append(text)
            return text.encode() * 10

        queue = SentenceSpeechQueue(synth, voice="giorgio")
        queue.enqueue(["Buongiorno, signore.", "Procedo subito."])
        self.assertTrue(queue.prefetch_next())
        first = queue.next_audio()
        self.assertEqual(first[0], "Buongiorno, signore.")
        queue.enqueue(["Buongiorno, signore."])
        queue.next_audio()  # dalla cache: nessuna nuova sintesi
        self.assertEqual(calls.count("Buongiorno, signore."), 1)
        queue.enqueue(["Frase da non dire."])
        queue.cancel()
        self.assertIsNone(queue.next_audio())

    def test_cancel_during_synthesis_discards_audio(self):
        holder = {}

        def synth(text):
            holder["q"].cancel()
            return b"audio-vecchio"

        queue = SentenceSpeechQueue(synth)
        holder["q"] = queue
        queue.enqueue(["Troppo tardi."])
        self.assertIsNone(queue.next_audio())

    def test_tts_cache_lru_byte_cap(self):
        cache = TTSCache(max_bytes=100)
        cache.put("a", "v", b"x" * 60)
        cache.put("b", "v", b"y" * 60)
        self.assertIsNone(cache.get("a", "v"))
        self.assertIsNotNone(cache.get("b", "v"))


class CacheProvenancePayloadTests(unittest.TestCase):
    def test_answer_cache_policy(self):
        self.assertTrue(answer_cache_policy("Che cos'è la fotosintesi?")[0])
        self.assertFalse(answer_cache_policy("Che tempo fa oggi?")[0])
        self.assertFalse(answer_cache_policy("Ricordi il mio progetto?")[0])
        self.assertFalse(answer_cache_policy("Apri il file")[0])

    def test_cache_key_ignores_provider_but_not_persona(self):
        k1 = answer_cache_key("Cos'è un buco nero?", scope="thread:1",
                              persona_version="v4")
        k2 = answer_cache_key("cos'è un buco nero", scope="thread:1",
                              persona_version="v4")
        k3 = answer_cache_key("Cos'è un buco nero?", scope="thread:1",
                              persona_version="v5")
        self.assertEqual(k1, k2)
        self.assertNotEqual(k1, k3)

    def test_runtime_identity_declared_not_guessed(self):
        ident = RuntimeIdentity.from_env(
            {"JARVIS_RUNTIME_ENV": "aws", "JARVIS_RUNTIME_REGION": "eu-west-1",
             "JARVIS_BUILD_COMMIT": "0cd56cc1234"})
        self.assertEqual(ident.environment, "aws")
        self.assertEqual(ident.conversational_label(), "il server cloud AWS")
        unknown = RuntimeIdentity.from_env({"HOSTNAME": "ip-172-31-0-1"})
        self.assertEqual(unknown.environment, "unknown")
        bad = RuntimeIdentity.from_env(
            {"JARVIS_RUNTIME_ENV": "aws", "JARVIS_RUNTIME_REGION": "/etc/passwd",
             "JARVIS_BUILD_COMMIT": "non-hex!"})
        self.assertEqual((bad.region, bad.build), ("", ""))

    def test_public_payload_allowlist(self):
        raw = {"ok": True, "content": "Fatto, signore.", "thread_id": "t1",
               "provider": "groq-free", "model": "openai/gpt-oss-20b",
               "attempted": ["groq-free"], "fallback_errors": ["groq-free: 429"],
               "budget": {"pct": 90}, "injection_scan": {"x": 1},
               "snapshot": {"cpu": 3}, "error": "/home/x traceback"}
        out = public_payload(raw)
        self.assertEqual(set(out), {"ok", "content", "thread_id"})
        failed = public_payload({"ok": False, "error": "groq-free HTTP 429 /var/log"})
        self.assertIn("user_message", failed)
        self.assertNotIn("groq", str(failed))

    def test_stage_timer_no_invented_numbers(self):
        timer = StageTimer()
        self.assertEqual(timer.summary(), {})
        for ms in (100, 200, 300, 400, 1000):
            timer.record("primo_audio", ms)
        s = timer.summary()["primo_audio"]
        self.assertEqual(s["samples"], 5)
        self.assertEqual(s["median_ms"], 300)
        self.assertEqual(s["p95_ms"], 1000)


if __name__ == "__main__":
    unittest.main()
