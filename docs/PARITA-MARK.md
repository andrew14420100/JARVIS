# JARVIS — Matrice di parità funzionale MARK (design originale)

Riferimento: video Dennis Avarello su MARK Intelligence
(https://www.youtube.com/watch?v=VRy5vJzyb2w). **Limite dichiarato:** il video
non è stato accessibile via fetch in questo ambiente e non è stato visionato
frame per frame (incluso il minuto 1:33); analisi basata su specifica di
Andrea e fonti pubbliche su MARK. Nessun design/testo copiato.

Stati: VERIFICATA / IMPLEMENTATA MA DA COLLAUDARE / BLOCCATA DA CREDENZIALI /
NON IMPLEMENTATA.

| Funzione | Stato | Note |
|---|---|---|
| Core H24 AWS, PC spento | VERIFICATA | https://16-171-10-125.sslip.io healthz ok, backup |
| Conversazione persistente + memoria | VERIFICATA | thread SQLite, riavvio collaudato fase 2 |
| Provider gratuiti rotazione (Groq attivo) | VERIFICATA | chiave Andrea sul server; OpenRouter/Cloudflare da aggiungere |
| Pianificazione/delega/parallelo agenti | IMPLEMENTATA MA DA COLLAUDARE | organigramma assign+run reale via provider |
| Lavoro ore/giorni, ripresa attività | IMPLEMENTATA MA DA COLLAUDARE | coda/worker/background esistenti, collaudo lungo da fare |
| UI premium WebGL 4200 particelle, 7 stati | IMPLEMENTATA MA DA COLLAUDARE | servita 200 locale; screenshot/prova Andrea pendenti |
| Sidebar 21 sezioni reali DB/API | VERIFICATA | test automatici + API locale |
| Organigramma 13 agenti CRUD/sospensione | VERIFICATA | test automatici; esecuzione reale da collaudare live |
| Memoria completa + Knowledge Graph + vettoriale | VERIFICATA | categorie, embedding locale fallback dichiarato |
| Contraddizioni/provenienza memoria | NON IMPLEMENTATA | da progettare sopra memories esistenti |
| Auto Learning approvabile/reversibile | VERIFICATA | versioni/revert testati; raccolta automatica da feedback da collaudare |
| Voce browser IT, trascrizione, barge-in | IMPLEMENTATA MA DA COLLAUDARE | Web Speech; prova microfono Andrea pendente |
| Wake word continua / eco / rumore | NON IMPLEMENTATA | openWakeWord opzionale locale esistente, non in PWA cloud |
| Telefonia Ehiweb/Asterisk PIN/allowlist | BLOCCATA DA CREDENZIALI | numero/credenziali SIP Andrea; outbound off |
| STT/TTS telefonici reali | NON IMPLEMENTATA | callback pluggabili dichiarati |
| Integrazioni Gmail/Calendar/Drive/WhatsApp/Telegram/Discord/Office | BLOCCATA DA CREDENZIALI | stato onesto in UI, env richiesti elencati |
| GitHub/Cloudflare/AWS/Oracle/Docker/PDF/browser | IMPLEMENTATA MA DA COLLAUDARE | stato da credenziali; GitHub pubblico già usato |
| Coda operazioni locali PC spento | IMPLEMENTATA MA DA COLLAUDARE | TaskQueue/worker esistenti |
| Progetti separati (7 ambienti) | VERIFICATA | seed + record reali per progetto |
| Costi AWS c7i-flex.large ~73,5 $/mese | VERIFICATA | stima dichiarata, credito ~41 giorni |
| Fermo protettivo EC2 (non solo Docker) | IMPLEMENTATA MA DA COLLAUDARE | shutdown SO a soglia, da provare senza spegnere produzione |
| Autonomia 4 livelli + conferme | VERIFICATA | setting persistente + authorize esistente |
| Migrazione Oracle bundle verificato | VERIFICATA | export/import collaudati fase GCP |
| Installer Windows PR | VERIFICATA | artefatto CI 0.1.1, prova PC Andrea pendente |

## Aggiornamento server AWS (preserva .env e dati)
```bash
curl -fsSL https://raw.githubusercontent.com/andrew14420100/JARVIS/jarvis-foundation/deploy/aws/install.sh | bash
```

## Secondo giro (22 dicembre 2026) — stati onesti

- VERIFICATA: agenti operativi con 17 tool guardati, loop pianifica/esegui/verifica/correggi, handoff, delega parallela, orchestratore persistente checkpoint/lease/retry/idempotenza/scheduling, ripresa dopo riavvio, avviso fine lavoro.
- VERIFICATA: memoria provenienza/affidabilità/contraddizioni con approvazione, TF-IDF locale dichiarato, KG nel contesto; auto-learning da correzioni approvato/reversibile e consumato in contesto/planner.
- VERIFICATA: sezioni funzionali (automazioni scheduler, calendario promemoria, finanze aggregazioni/budget, documenti upload/ricerca, progetti aggregati, briefing Ufficio, consegne approvabili, comunicazioni coda approvazione).
- VERIFICATA con mock dichiarati + GitHub pubblico reale: adapter integrazioni health autenticata (GitHub, Telegram, Discord, Cloudflare, Google OAuth, WhatsApp ufficiale, AWS SigV4); BLOCCATA DA CREDENZIALI: prove live con account Andrea, Oracle probe.
- IMPLEMENTATA MA DA COLLAUDARE: UI premium chat parallele/⌘K/nucleo 3D 6.500 particelle/7 stati (anteprima screenshot desktop+mobile), voce browser wake word/VAD/barge-in/latenza (microfono Andrea), telefonia AudioSocket caller/allowlist/PIN/VAD/persistenza (Ehiweb credenziali, faster-whisper/Piper da installare sul server).
- Collaudo demo reale: repo GitHub analizzato via API, multi-agente parallelo, modifica sandbox verificata da test, memoria dopo riavvio, learning cambia decisione, checkpoint domani, delega complessa inizio-fine: scripts/demo_operativa.py.
- NON IMPLEMENTATA: wake word cloud sempre attiva fuori browser, analisi visiva allegati, parità commerciale MARK (fatturazione SDI ecc. fuori scope personale).

## Terzo ciclo (intelligenza/autonomia/qualità) — stati onesti
- VERIFICATA: planner LLM dinamico schema validato, DAG parallelo, replanning, verifica semantica boccia sbagliato non vuoto, memoria agenti provenienza/CRUD, eventi run SSE/polling, UI dorata area dedicata senza sovrapposizioni, organigramma SVG live, pannello incarichi realtime, voce streaming con misure TTS/STT reali locali. Suite 247 passed, 3 skipped.
- IMPLEMENTATA MA DA COLLAUDARE: collaudo definitivo obiettivo libero (scripts/collaudo_definitivo.py): piano dinamico reale generato e replanning tentato, run fallita per quota provider gratuito di prova esaurita — completamento dipende da provider con quota (Groq sul server Andrea). Anteprima interattiva isolata un comando, AWS intatto.
- BLOCCATA DA CREDENZIALI: Ehiweb/integrazioni Andrea, voce microfono Sound Blaster sul suo PC.

## Ciclo 4 — continuità, intelligenza, UX (22 dicembre 2026)
- VERIFICATA: Neural Router failover quota/timeout/lentezza/irraggiungibile,
  checkpoint/idempotenza, sospensione e ripresa automatica, metriche e
  priorità persistenti, sezione UI Neural Router con endpoint reale.
- VERIFICATA: proattivo persistente briefing mattina/sera, suggerimenti
  autonomi vs awaiting_confirmation (mai completato senza approvazione).
- IMPLEMENTATA MA DA COLLAUDARE: personalità Lei/signore e riferimenti
  impliciti (guida iniettata, qualità da verificare col provider di Andrea);
  sfera neurale viva WebGL (SwiftShader, GPU/iPhone reali da confermare).
- COLLAUDO 12 PUNTI NON SUPERATO per intero: interruzione/ripresa provider
  reale, conversazione parallela, riavvio e memoria verificati; piano
  dinamico sospeso per quota gratuita Kilo esaurita, dichiarato sospeso.
- Registrazione diretta interfaccia vera in preview4/collaudo (MP4/WebM).
