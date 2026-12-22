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

## Integrazione finale — matrice a 7 livelli onesti (22 dicembre 2026)

Livelli usati sotto, senza eccezioni: **VERIFICATO REALMENTE** (provato
dal vivo su produzione/dispositivo di Andrea) · **IMPLEMENTATO E TESTATO
IN ISOLAMENTO** (suite/collaudo in ambiente isolato, non produzione) ·
**IMPLEMENTATO DA COLLAUDARE** (codice presente, prova mancante) ·
**BLOCCATO DA CREDENZIALI** · **BLOCCATO DA HARDWARE** ·
**PARZIALMENTE** · **NON IMPLEMENTATO**.
Ricerca e audit completi: `docs/RICERCA-DEFINITIVA.md`,
`docs/AUDIT-DEFINITIVO.md`.

| Componente | Livello | Note oneste |
|---|---|---|
| Core H24 AWS a PC spento | VERIFICATO REALMENTE | healthz/backup verificati sul server; credito a scadenza |
| Conversazione persistente + memoria | VERIFICATO REALMENTE | riavvio e ripresa collaudati; qualità risposte da provider |
| 20 stati di specifica UI+backend | IMPLEMENTATO E TESTATO IN ISOLAMENTO | BOOT…SHUTDOWN esatti in `ui.html` e `ui_states.py`, eventi reali, alias legacy; prova visiva Andrea pendente |
| UI cinematografica WebGL fullscreen | IMPLEMENTATO DA COLLAUDARE | FPS misurati solo con SwiftShader (rendering software): non rappresentano GPU/iPhone reali |
| Risposte locali immediate (local replies) | IMPLEMENTATO E TESTATO IN ISOLAMENTO | saluti/stato/ora senza provider, anche a chat in corso |
| Neural Router failover/checkpoint | IMPLEMENTATO E TESTATO IN ISOLAMENTO | quota/timeout/lentezza; provider reali gratuiti a quota variabile |
| Provider Groq sul server Andrea | VERIFICATO REALMENTE | chiave inserita da Andrea sul server; altri provider da aggiungere |
| Provider di prova gratuito (Kilo) | PARZIALMENTE | quota anonima esauribile: collaudi sospesi dichiarati, non completati |
| Planner dinamico DAG + replanning | PARZIALMENTE | piano generato reale; completamento lungo sospeso per quota gratuita |
| Orchestratore checkpoint/lease/retry | IMPLEMENTATO E TESTATO IN ISOLAMENTO | ripresa dopo riavvio e idempotenza testate |
| Agenti specializzati + organigramma | IMPLEMENTATO E TESTATO IN ISOLAMENTO | esecuzione reale lunga con provider di Andrea da collaudare |
| Memoria provenienza/contraddizioni/KG | IMPLEMENTATO E TESTATO IN ISOLAMENTO | embedding locale TF-IDF dichiarato, non vettoriale cloud |
| Auto-learning approvabile/reversibile | IMPLEMENTATO E TESTATO IN ISOLAMENTO | raccolta da feedback reale da collaudare |
| Voce browser IT, wake word, barge-in | BLOCCATO DA HARDWARE | serve prova microfono Sound Blaster sul PC di Andrea |
| Wake word sempre attiva fuori browser | NON IMPLEMENTATO | openWakeWord locale opzionale, non in PWA cloud |
| Telefonia Ehiweb/Asterisk PIN/allowlist | BLOCCATO DA CREDENZIALI | numero/credenziali SIP non ancora collegati; outbound off |
| Integrazioni Gmail/Calendar/Drive/WhatsApp/Telegram/Discord | BLOCCATO DA CREDENZIALI | adapter/health testati con mock dichiarati, prove live mancanti |
| Sicurezza conferme/audit/token hashati | IMPLEMENTATO E TESTATO IN ISOLAMENTO | audit documentale: auth su ogni endpoint da riverificare |
| Installer Windows | IMPLEMENTATO DA COLLAUDARE | artefatto CI presente; prova sul PC di Andrea pendente |
| Migrazione Oracle / fermo protettivo EC2 | IMPLEMENTATO DA COLLAUDARE | bundle verificato in isolamento; non provato su produzione |
| Analisi visiva allegati | NON IMPLEMENTATO | allegato dichiarato in chat, nessuna visione reale |
| Parità commerciale MARK (fatturazione ecc.) | NON IMPLEMENTATO | fuori scope personale, dichiarato |

### Collaudo 12 punti (`scripts/collaudo_ciclo4.py`) — stato per punto

| # | Punto | Livello |
|---|---|---|
| 1 | Obiettivo nuovo in linguaggio naturale | IMPLEMENTATO E TESTATO IN ISOLAMENTO |
| 2 | Piano generato dinamicamente | PARZIALMENTE — generato, run sospesa per quota gratuita esaurita |
| 3 | Agenti scelti autonomamente | PARZIALMENTE — scelta avvenuta, completamento sospeso per quota |
| 4 | Strumenti reali eseguiti | PARZIALMENTE — eventi presenti, esito finale sospeso per quota |
| 5 | Interruzione provider (429 iniettato dichiarato) | IMPLEMENTATO E TESTATO IN ISOLAMENTO |
| 6 | Passaggio/ripresa automatica su provider reale gratuito | IMPLEMENTATO E TESTATO IN ISOLAMENTO |
| 7 | Ripresa senza duplicazioni (idempotenza) | IMPLEMENTATO E TESTATO IN ISOLAMENTO |
| 8 | Verifica semantica indipendente | IMPLEMENTATO E TESTATO IN ISOLAMENTO |
| 9 | Risultato concretamente consultabile | IMPLEMENTATO E TESTATO IN ISOLAMENTO |
| 10 | Conversazione durante esecuzione | IMPLEMENTATO E TESTATO IN ISOLAMENTO |
| 11 | Riavvio servizio e recupero stato | IMPLEMENTATO E TESTATO IN ISOLAMENTO |
| 12 | Memorizzazione esperienza autorizzata | IMPLEMENTATO E TESTATO IN ISOLAMENTO |

**Collaudo 12 punti NON superato per intero**: punti 2–4 parziali finché
un provider con quota (Groq di Andrea) non completa la run; nessun punto
è dichiarato VERIFICATO REALMENTE senza prova di Andrea/produzione.
