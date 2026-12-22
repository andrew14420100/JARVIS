# Ciclo correzioni qualità — 22 dicembre 2026

Ambiente isolato, branch `jarvis-foundation`. Nessun merge, nessuna modifica AWS/produzione, nessun servizio a pagamento, credenziali di produzione non usate. Voce e grafica definitive restano in sospeso; campioni e varianti precedenti invariati.

## Correzioni

1. `JarvisCore.chat_stream` usa `ProviderRouter.chat_stream` (cloud), non il router locale. `latency_router.plan_attempts/rank_candidates` seleziona per compito, canale, latenza storica stimata, quota/budget, cooldown e privacy. Provider OpenAI-compatibili, Hugging Face e Kilo anonimo opt-in usano SSE reale; Cloudflare usa fallback non-streaming dichiarato a delta unico. Fallback solo prima del primo delta; errore dopo contenuto parziale chiude senza duplicare con un altro provider. Saluti locali rapidi invariati; `StreamingSanitizer` filtra percorsi/diagnostica anche in streaming; user/assistant salvati una sola volta nel thread condiviso.
2. UI: `VoiceOut.stop()` incrementa generazione, svuota coda frasi, abortisce fetch TTS in corso, ferma/disconnette `AudioBufferSourceNode` attivo; `stopSpeaking()` ferma anche `speechSynthesis`. Coda TTS seriale, niente sovrapposizioni o ripartenze tardive da generazioni vecchie.
3. VAD: rimosso timer fisso 1200 ms. Rumore di fondo adattivo da RMS microfono, soglia voce dinamica, silenzio richiesto 380–900 ms in base a punteggiatura/lunghezza/frase incompleta. Timestamp fine voce, invio, primo token/audio e stop registrati in `window.__jarvisLatencySamples`.
4. Matrice: 13 profili organigramma e 17 strumenti enumerati e verificati per permessi; strumenti locali/web/GitHub eseguiti in isolamento dove possibile, sensibili con conferma. Dettagli nel rapporto di consegna esterno al repo.
5. Collaudo: conversazione/app reale e video continuo registrati separatamente dalle prove tecniche precedenti; blocchi quota/hardware dichiarati, senza attribuire prove a iPhone a PC spento, Sound Blaster o Ehiweb.

## Test

- Baseline mirata prima: 84 passed.
- Regressioni nuove + conversazione/latenza/UI dopo patch: 58 passed.
- Suite completa: 435 passed, 5 skipped, 1 failure ambientale proxy su telefonia; lo stesso test passa isolato senza proxy (1 passed).

## Limiti dichiarati

- Provider gratuito anonimo usato solo con prompt sintetici e opt-in: quota 429 reale osservata, cooldown rispettato.
- Primo audio conversazionale obiettivo 1,5 s non raggiunto nelle misure reali con quel provider; valori effettivi nel rapporto di consegna.
- Microfono Sound Blaster, iPhone a PC spento ed Ehiweb non verificati in questo ambiente.
