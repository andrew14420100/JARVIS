# JARVIS — Acceptance matrix onesta

Aggiornata 21 dicembre 2026. Nessuna funzione simulata: ciò che non è
verificato è dichiarato tale.

## Fatto e verificato su Linux (questo ambiente)
- Core, Event Bus, Security (conferme monouso, kill switch, audit,
  anti-injection), Memory Engine SQLite CRUD/search/export + Knowledge Graph
  con progetti reali, System Monitor reale, Action Engine guardato (errori
  onesti non-Windows), auth dispositivi token hashati, coda attività,
  updater con verifica SHA-256 obbligatoria.
- Provider Router cloud con rotazione su quota/429, cooldown, budget e
  fallback llama.cpp locale (test con mock; chiavi reali non presenti qui).
- Conversazione persistente: thread, riassunto incrementale, contesto entro
  budget, cache, budget giornaliero, degrado elegante (test automatici).
- Catalogo modelli GGUF con hash SHA-256 reali da Hugging Face, download con
  ripresa e verifica, budget VRAM/carico-scarico dinamico (logica testata,
  GPU non presente qui).
- API FastAPI `/api/system/*`, PWA WebGL2 chat-first, manifest/service worker.
- Docker Compose + healthcheck, CI pytest/Docker, pipeline Windows
  PyInstaller+Inno Setup con manifest SHA-256 (compila su GitHub Actions).
- Suite test legacy + nuovi test sistema eseguiti qui (esiti nel report).

## Da verificare sul PC di Andrea (Windows 11, RTX 5070 Ti)
- Wake word «Jarvis» col microfono Sound Blaster, STT italiano, barge-in,
  voce CosyVoice col campione `private/voices/jarvis.wav` (mai nel repo).
- llama.cpp CUDA: token/sec reali, VRAM, scarico idle, watchdog, tray,
  autostart, installer .exe, aggiornamento con rollback.
- Azioni Windows reali: app/file/volume/processi/PowerShell allowlist,
  screenshot+vision autorizzati, monitor GPU/temperature.

## Da attivare con account di Andrea (passi minimi nei docs)
- Oracle Always Free (o VPS) + dominio/TLS: `deploy/oracle-free.md`.
- Chiavi gratuite provider in `.env` del server: `docs/PROVIDERS.md`.
- Push VAPID, SMTP/webhook notifiche; calendario/email/smart-home.
- iPhone/Android/tablet: PWA da aggiungere alla Home dopo il deploy.

## Mancante / futuro dichiarato
- Voce cloud real-time paragonabile a ChatGPT gratis: non esiste; percorso
  voce = STT/TTS locali sul client + cervello cloud. Da collaudare con Andrea.
- Cifratura applicativa at-rest del DB (oggi: volume provider + token hashati).
- CarPlay/Android Auto: solo limiti ufficiali, non presente.
- LangGraph: extra opzionale, non ancora usato dai 10 agenti propri.
