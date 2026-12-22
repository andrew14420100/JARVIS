# JARVIS ciclo correzioni 22 dicembre 2026

## Commit/CI
- Commit principale: b536a027e1fc94c4129c99ca5dc5db7263bcc4ba su jarvis-foundation.
- CI run #33 in coda al controllo; aggiornare esito nel rapporto finale.
- Nessun merge, nessuna modifica AWS/produzione, nessun pagamento.

## Correzioni
1. Streaming UI collegato a ProviderRouter cloud con latency_router.plan_attempts, SSE/fallback dichiarato, fallback solo prima del primo delta, errore parziale senza duplicati, cooldown 429, memoria unica, sanitizzazione streaming/locale/novità.
2. Stop audio: generazione, AbortController, AudioBufferSourceNode attiva, coda seriale, speechSynthesis cancel, misura stop.
3. VAD adattivo 380–900 ms in base a punteggiatura/testo e rumore; campioni latenza UI.
4. Memoria streaming: ricorda/parola codice dopo riavvio nel video.
5. Novità: avvisi disco/filesystem/provider/log esclusi dalla conversazione.

## Misure reali
- Kilo anonimo opt-in, prompt sintetici: primo token streaming iniziale 2771,2 ms.
- Conversazione 15 turni: mediana first-token/total proxy 2372,5 ms, p95 16112,7 ms; obiettivo 1,5 s non raggiunto con provider gratuito in quota.
- Video app reale 45,67 s, 15 turni, restart server, memoria aurora-742 recuperata, interruzione clip UI.
- Orchestratore: planner LLM reale, deleghe coding/diagnostics, letture completate; llm_reason sospeso per quota modello, file_write/code_run pending, ripresa salvata senza duplicare letture.

## Prove/lacune
| Componente | Stato |
|---|---|
| Router cloud streaming | verificato test + Kilo reale |
| Fallback 429/no duplicati | verificato regressioni |
| Stop backend audio | verificato UI/clip, non microfono |
| VAD adattivo | codice/test; misura microfono reale mancante |
| 13 profili | matrice verificata |
| 17 strumenti | matrice quasi completa; web_search fallito, delete/update limiti dichiarati |
| Orchestratore modello reale | parziale: planner/deleghe/letture, sospeso quota |
| Video 15 turni | app reale, prompt iniettati UI, audio Piper muxato |
| Sound Blaster/iPhone PC spento/Ehiweb | non verificati, serve hardware/numero |
| Voce/grafica definitiva | in attesa scelta Andrea |

## Audit successivo (isolato, solo jarvis-foundation)
- Stop TTS: resolver registrati e risolti da `stop()` per backend WebAudio e
  fallback `speechSynthesis`; niente deadlock né secondo loop concorrente.
- VAD: niente riarmo a ogni frame, deadline dal fine-parlato reale;
  barge-in cattura il nuovo turno e abortisce la richiesta LLM in corso
  senza fallback che la riavvii.
- Canale `voice`/`text` propagato UI -> API -> core -> router/provider.
- Core: allowlist pubblica chat/stream (fuori provider/modello/attempted/
  fallback_errors), `done` solo dopo salvataggio, vuoto/solo-think degrada
  con delta+done, errore parziale salva ed emette `done` parziale.
- Cloud: deadline primo token con fallback solo pre-emissione, usage
  riportato o stimato dichiarato e registrato, p50/p95 reali dai campioni
  primo-token (niente media*1.6), vision solo per modelli multimodali reali.
- Regressioni: `tests/test_audit_regressions_20261222.py` (prima 14 fallite,
  poi verdi); suite completa locale 449 passed, 6 skipped.
- Nessun merge, nessuna modifica AWS/produzione, nessun servizio a pagamento.
