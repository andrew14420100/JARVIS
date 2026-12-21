# JARVIS — Architettura

Cuore del prodotto: **assistente conversazionale continuo** per progetti,
lavoro e vita quotidiana. Dashboard tecnica solo a supporto della chat.

## Principio: cervello cloud 24/7, client secondari

```
iPhone/Android/tablet (PWA) ─┐
PC Windows (client .exe) ────┼─ HTTPS + token dispositivo ─► JARVIS Core (cloud)
Browser (PWA) ───────────────┘                                   │
        ┌──────────────┬───────────────┬──────────────┬─────────┴────────┐
   Provider Router  Memoria+KG   Agent System   Coda/Worker    Notifiche
   (rotazione free) (SQLite)     (10 agenti)    (scheduler)    push/email/webhook
        │
   Groq · Cloudflare · OpenRouter · NVIDIA NIM · SambaNova · HF · OVH
   (Gemini solo opt-in) ── fallback ──► llama.cpp (server CPU o PC CUDA)
```

- Il Core vive su Oracle Always Free o VPS/server personale: operativo anche
  a PC e telefoni spenti (worker, routine, promemoria, attività in coda).
- Il client Windows aggiunge strumenti locali (app, file, volume, schermo,
  wake word) solo quando il PC è acceso. llama.cpp/CUDA locale è acceleratore.
- Identità, memoria, personalità («Lei», «signore») e thread sono centralizzati:
  la conversazione riprende su qualsiasi dispositivo, anche giorni dopo.
- Sicurezza: TLS (Caddy), token per dispositivo hashati (SHA-256) in DB,
  segreti solo in `.env` del server, conferme per azioni sensibili/distruttive,
  audit log, kill switch, contenuti esterni trattati come dati (anti
  prompt-injection). Cifratura at-rest: volume del provider + backup export;
  cifratura applicativa del DB è roadmap dichiarata, non presente.

## Conversazione economica (quote gratuite, uso intenso)

Thread persistenti con riassunto incrementale, ultimi messaggi entro budget
token, recupero memoria mirato (non tutto lo storico), cache risposte
fattuali, modello piccolo per compiti semplici, budget giornaliero con avvisi
80/100%, degrado elegante: a quote finite JARVIS risponde da memoria/sistema,
salva il filo e riprende — mai perdere il contesto. Dettaglio provider e
rotazione: `docs/PROVIDERS.md`.

## Sottosistemi (`jarvis/system/`)

Core, Event Bus, Provider Router + Neural Router locale, Memory Engine +
Knowledge Graph, Agent System (Coding, Research, System, Memory, Security,
Automation, Productivity, Vision, Planning, Diagnostics; dedupe anti-loop,
verifica risultati, separazione ragionamento/esecuzione), Security Engine,
System Monitor reale (psutil + nvidia-smi), Action Engine guardato, Voice
(wake «Jarvis» openWakeWord, Faster-Whisper IT, VAD/barge-in, CosyVoice 3 con
campione autorizzato — runtime legacy conservato), Vision autorizzata,
proattività con Non Disturbare, integrazioni on/off (GitHub, VS Code,
PowerShell, browser, FlixIT, GIMZZY; calendario/email/smart-home dichiarati
non collegati senza account di Andrea), updater verificato SHA-256+rollback,
auth dispositivi, coda attività, notifiche, PWA WebGL2 chat-first.

## Scelte framework agenti/router (valutate dic 2026)

| Opzione | Licenza | Decisione |
|---|---|---|
| Router proprio leggero | — | **Scelto**: rotazione/cooldown/quote su misura free-tier, gira su 2 OCPU |
| LiteLLM Router/Proxy | MIT | Valutato: ottimo load-balancing/cooldown 429, ma pesante e generico per Oracle free; non dipendenza obbligatoria |
| Agent System proprio + coda SQLite | — | **Scelto ora**: checkpoint attività, human-in-loop via conferme, zero dipendenze |
| LangGraph | MIT | Extra opzionale (`pip install .[agents]`): stato/checkpoint/interrupt maturi per workflow complessi futuri |
| CrewAI | MIT | Ruoli comodi ma più astrazione/peso del necessario |
| Microsoft Agent Framework | MIT | Successore AutoGen (AutoGen in maintenance/archiviato: non scelto per nuovo lavoro); da rivalutare |
| smolagents / Pydantic AI | Apache-2.0 / MIT | Leggeri e validi; non servono finché agenti propri bastano |

## Futuro dichiarato

CarPlay/Android Auto solo nei limiti ufficiali (template vocali, niente UI
libera): predisposto via PWA/voce, non presente. Trasferimento su server
personale: stesso Docker Compose, export/import memoria.
