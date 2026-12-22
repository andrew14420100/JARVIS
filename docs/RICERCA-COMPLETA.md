# JARVIS — Ricerca completa progetti, voce, cervello, nucleo

Data: 22 dicembre 2026. Destinazione prevista: `docs/RICERCA-COMPLETA.md`
nel repo JARVIS (branch `jarvis-foundation`).

Metodo: lettura di `docs/RICERCA-DEFINITIVA.md`, `docs/RICERCA-TECNOLOGIE.md`,
`docs/ARCHITECTURE.md` e dell'analisi locale del video MARK
(`~/workspace/jarvis-desktop/video-analysis/REPORT.md`: frame ogni ~30 s,
sequenza 88–121 s, trascrizione dai sottotitoli automatici IT); ricerca web
22/12/2026 su fonti primarie quando raggiungibili (repo GitHub, docs e
pagine prezzi dei vendor) e confronti datati dicembre 2026 che dichiarano
di aver letto le pagine vendor, usati per prezzi/quote e segnalati come
tali. Nessun codice di terzi è stato eseguito, clonato o installato: le
strutture di codice citate vengono da README, diagrammi pubblici del repo,
issue e documentazione, non da esecuzione.

Limiti dichiarati:

- Prezzi, quote free e nomi modello cambiano spesso (nel 2026 più volte
  l'anno): ogni numero va ricontrollato alla pagina vendor prima di
  impegnare budget o architettura.
- Per i prodotti proprietari (MARK, Jarvis Desktop, piattaforme voce
  hosted) le funzioni sono quelle dichiarate/demo pubbliche, non verificate
  con account proprio.
- Tutorial video: oltre al video MARK analizzato localmente con frame e
  trascrizione, in questa ricerca sono stati letti descrizioni, capitoli e
  una trascrizione di terzi (Pipecat), non scaricati/analizzati nuovi video
  frame per frame. Dove è così, è detto. Se Andrea fornisce link specifici,
  vanno analizzati come MARK prima di adottarne indicazioni.
- Compatibilità «AWS 2 vCPU/4 GB» = server attuale di JARVIS (Core +
  Asterisk + memoria SQLite già residenti): un componente è «compatibile»
  solo se ci sta *insieme* al resto, non da solo su macchina vuota.

Vincoli filtro (da memoria/architettura JARVIS): cervello cloud H24 anche a
PC spento; voce italiana naturale gratuita e senza costi ricorrenti
obbligatori; personalità «Lei/signore»; 10 agenti veri specializzati;
microfono Sound Blaster molto offuscato (trascrizione visibile + fallback
testo); conferme per azioni sensibili; Gemini disabilitato di default;
telefonia +39 con PIN/allowlist, outbound off, nessuna registrazione di
default; client Windows e iPhone (PWA).

## Sintesi operativa (leggere prima del dettaglio)

1. **Nucleo**: nessun runtime intero va adottato. OpenClaw, Hermes, Leon,
   Letta, OVOS, Home Assistant sono tutti «un secondo cervello»: affiancarli
   ai 4 GB duplica gateway/memoria/canali e superficie d'attacco. Si
   reimplementano pattern nel Core proprio (già la direzione del repo):
   memoria limitata + FTS5 + skills con approvazione (Hermes), pairing/
   allowlist + sandbox + audit (OpenClaw), componenti visivi in chat
   (Leon «Aurora» / canvas live), pipeline a stadi sostituibili e intenti
   deterministici per comandi frequenti (Assist/OVOS), validità temporale
   dei fatti (Graphiti), estrazione ADD-only con revisione (Mem0),
   checkpoint/interrupt per workflow lunghi (LangGraph, extra opzionale).
2. **Voce**: la cascata propria (wake locale → Silero VAD → faster-whisper
   IT → LLM in streaming frase per frase → Kokoro/Piper, barge-in) resta
   l'unica via gratuita senza costi obbligatori. Pipecat (BSD-2) è il
   candidato serio se la pipeline propria diventa fragile: è una libreria
   Python che gira sul server attuale, trasporto neutro (WebSocket anche
   verso Asterisk/AudioSocket), nessun server media aggiuntivo obbligatorio.
   LiveKit Agents è più «prodotto» (room WebRTC, SIP, turn detector) ma
   chiede server LiveKit + Redis/TURN/porte UDP o LiveKit Cloud: prova
   isolata con Cloud free (1.000 min agente/mese), self-host solo dopo
   misura. Le piattaforme hosted (ElevenLabs Agents, Vapi, Retell) costano
   circa 0,08–0,13 $/min tutto incluso: utili come confronto e come
   eventuale canale telefonico a pagamento opt-in, mai come dipendenza.
   OpenAI Realtime e Gemini Live sono speech-to-speech a consumo: qualità
   e latenza alte, ma costo per minuto, dati al provider e (Gemini) scelta
   di Andrea di tenerlo disabilitato. **Hume EVI/Octave sono stati ritirati
   il 13 novembre 2026: non costruire nulla sopra.** NVIDIA Riva/Speech NIM
   richiede GPU ≥16 GB VRAM e licenza AI Enterprise in produzione: fuori
   portata e fuori vincolo gratuito, salvo endpoint di prototipazione.
3. **Cervello**: rotazione provider free già prevista + memoria SQLite
   propria con provenienza/contraddizioni/approvazione. Mem0/Graphiti/Letta
   come riferimenti di design, non come servizi: Mem0 ha rimosso il grafo
   dall'open source (solo Platform Custom), Graphiti vuole un graph DB
   esterno (Neo4j/FalkorDB/Neptune) più chiamate LLM a ogni episodio,
   Letta è diventato un harness agente completo (Letta Code) e il vecchio
   server Python è archiviato da agosto 2026.
4. **Prodotto/UI**: MARK resta il modello di flusso (presenza centrale,
   composer unico, sala agenti, consegne con approvazione, audit live,
   pannelli di dominio) con design originale; Jarvis Desktop (Concept
   Bytes) il riferimento per wake word locale + approvazioni + widget su
   richiesta, ma è abbonamento proprietario. Animal Logic/Cantina/Territory
   danno principi FUI (stato leggibile, profondità, gerarchia), mai asset.

---

## 1. MARK — Dennis Avarello

- **URL**: video analizzato https://www.youtube.com/watch?v=VRy5vJzyb2w ·
  https://www.youtube.com/watch?v=sTJZU5By6bs (descrizione con link
  https://iltuomark.com/yt) · https://www.instagram.com/p/DgsjY5bDgnk/ ·
  https://www.linkedin.com/posts/dennisavarello_145-fatture-508-ospiti-non-ne-ho-aperta-activity-7535380051949756416-0h9Q
- **Licenza / mantenuto**: proprietario, installazione commerciale
  assistita; attivo e promosso a dicembre 2026 (post 6–16/12/2026). Prezzo
  non pubblico nelle fonti lette: vendita tramite call.
- **Funzioni reali (evidenza)**: dal video locale, unica schermata app
  1:31–2:00 (sidebar Mark/Voce «Presto»/Ufficio-Sala Agenti/Organigramma/
  Memoria/Auto learning badge 20/Note, pannelli Consegne/Clienti/Vendite/
  Finanza/Lead/Case/Audit Live, tab chat parallele, composer con chip
  modello «Opus 5.5» e sforzo «Massimo», presenza dorata di particelle in
  idle). Nessuna sezione aperta, nessuna risposta in chat, voce non attiva
  in quella build. Il resto è dimostrato in strumenti esterni: pipeline
  outreach in Google Sheets (imbuto, quote giornaliere, «ultimo giro
  eseguito»), ads Meta, fatture/autofatture in Fatture in Cloud, PMS e sito
  con calendario sincronizzato, CRM kanban aggiornato di notte, editing
  video, agente «sponsor manager» che negozia via email e chiede conferma
  sul prezzo, fattura in bozza finché il pagamento non arriva. Dichiarati
  10 agenti (Fatture, Lead, Preventivi, Recensioni, Call, Posta,
  Gestionale, Contenuti, Agenda, Report), «~90% locale» su MacBook/Mac mini
  aziendale, installazione in call di circa un'ora, numeri commerciali
  auto-dichiarati (clienti, agenti installati) non verificabili.
- **Gratis vs costi**: nessun free tier/self-service; costo commerciale non
  pubblicato. Non è una tecnologia acquistabile a componenti.
- **Limiti**: materiale VSL; autonomia non distinguibile da automazione
  classica/lavoro umano assistito; GDPR/NIS2/AI Act affermati non
  dimostrati; dati di terzi esposti a schermo; azioni autonome rischiose
  mostrate senza conferma (email a freddo a nome di una persona, invio
  coordinate bancarie, registrazioni a piattaforme).
- **Compatibilità**: modello locale-first opposto al cloud H24 di JARVIS;
  dichiarato Mac/Windows/iPhone/Android ma visto solo su Mac.
- **Riutilizzabile / integrare**: solo concetti, design e testi originali:
  presenza centrale + composer unico modello/sforzo; tab parallele + ⌘K
  «cerca o chiedi»; sidebar per domini con pannelli dai progetti di Andrea
  e «+ Crea pannello»; sala agenti/organigramma con stato, ultimo giro,
  consegne; pipeline con imbuto/quote/prossimo run/eccezioni; Consegne con
  approvazione in un tap; Audit Live con link all'artefatto; Memoria/Auto
  learning con proposte numerate da approvare; briefing mattutino; agenti
  di dominio con giri programmati che scrivono negli strumenti reali;
  pattern «bozza + ok umano» esteso, non ridotto.
- **Evitare**: copia di nome/design/testi/elenco agenti; email a freddo
  massive; invio autonomo di coordinate bancarie; apprendimento silenzioso;
  promesse amministrative prima di collaudo sui dati reali di Andrea.

## 2. Jarvis Desktop (Concept Bytes) e JarvisV3

- **URL**: https://www.getjarvis.us/ ·
  https://www.patreon.com/ConceptBytes/posts/jarvis-desktop-177276727
  (lancio 4/12/2026) · repo pubblico: https://github.com/orgs/Concept-Bytes/repositories
  (JarvisV3, aggiornato 23/3/2025) · diagramma codice
  https://gitdiagram.com/concept-bytes/jarvisv3 · issue nota
  https://github.com/Concept-Bytes/JarvisV3/issues/1
- **Licenza / mantenuto**: Jarvis Desktop proprietario, attivo (versione
  2.7 dichiarata sul sito, lancio dicembre 2026). JarvisV3 pubblico su
  GitHub ma fermo a marzo 2025; licenza del repo non verificata alla
  primaria in questa ricerca (non riusare codice senza leggerla).
- **Funzioni reali**: Desktop Windows/Mac/Linux, wake word locale «Hey
  Jarvis» (piccolo modello on-device, nulla inviato prima del wake),
  conversazione realtime, controllo computer con prompt di approvazione,
  smart home via Home Assistant, progetti con blueprint board (modelli,
  codice, render, note), modelli 3D da una frase con codice allegato,
  widget su richiesta (mercati/meteo/musica/calendario), personaggi
  Jarvis/Friday/Karen/Edith con voce/look propri, minuti vocali gratuiti
  poi piani. JarvisV3 (codice, dal diagramma pubblico): Streamlit,
  `app.py` ingresso UI, `s2s.py` client speech-to-speech WebSocket OpenAI
  con dispatch function call, `functions.py` azioni OS e generazione
  STL/3D; issue pubblica su `experimental_rerun` rimosso da Streamlit =
  manutenzione ferma e dipendenza da unico provider a pagamento.
- **Gratis vs costi**: download gratuito con minuti vocali free, poi
  19/29/49 $/mese (Regular 19 $ o 180 $/anno; ogni piano include minuti
  voce, token e crediti design). Nessuna chiave/modello da configurare:
  il costo è l'abbonamento.
- **Limiti**: non open source; non affiliato Marvel; voce/personaggi
  Marvel-imitativi; gira sul PC (a PC spento non è H24); qualità/latenza
  italiane non documentate nelle fonti lette.
- **Compatibilità**: Windows sì (client), iPhone no come cervello; AWS
  irrilevante (app desktop + loro cloud).
- **Riutilizzabile / integrare**: pattern wake word locale con privacy
  («niente esce prima del wake»), approvazioni prima di azioni sul PC,
  widget su richiesta, progetti come board, separazione UI/client
  realtime/registro funzioni con schema (da JarvisV3).
- **Evitare**: abbonamento come dipendenza; Streamlit come shell; function
  calling che esegue comandi OS senza policy/sandbox; personaggi/voce
  Marvel.

## 3. OpenClaw

- **URL**: https://github.com/openclaw/openclaw
- **Licenza / mantenuto**: MIT, stewardship fondazione non-profit (dal
  luglio 2026 secondo fonti secondarie); mantenutissimo, release a
  calendario (v2026.11.2 a novembre 2026).
- **Funzioni reali**: assistente personale self-hosted: un Gateway
  Node/TypeScript possiede tutte le superfici di messaggistica (WhatsApp,
  Telegram, Slack, Discord, Signal, iMessage, WebChat e 20+ canali),
  sessioni, memoria a file, skills, cron, nodi compagni macOS/iOS/Android,
  pairing dispositivo con firma challenge, allowlist DM, sandbox tool
  (Docker/Podman/SSH) **disattivata di default**, `security audit`
  integrato, bind loopback 127.0.0.1:18789 (0.0.0.0 nei container).
- **Gratis vs costi**: software gratuito; si paga il provider modello.
  Nessun tier a pagamento.
- **Limiti / sicurezza**: storico pesante — 723 advisory GitHub pubblicati
  gen–nov 2026 (14 critici, 250 alti) secondo analisi dicembre 2026 su dati
  GitHub; CVE-2026-25253 (furto token one-click, CVSS 8.8); decine di
  migliaia di istanze esposte a internet a inizio 2026; centinaia di
  skills malevole in ClawHub; trust model «un gateway = un confine di
  fiducia», gateway stesso mai sandboxato. Ritmo advisory ~75/mese:
  un'installazione non aggiornata per settimane accumula fix alti mancati.
- **Compatibilità**: Node 24+; gateway ~1–1,5 GB RAM in uso (misure di
  terzi), in pratica vuole 4 GB per sé: **non affiancabile** a JARVIS sui
  2 vCPU/4 GB. iPhone/Windows come nodi compagni sì.
- **Riutilizzabile / integrare**: pattern gateway unico multi-canale con
  sessioni/identità per canale, pairing/allowlist restrittivi di default,
  idempotency key sulle azioni con effetti, audit di sicurezza, token +
  loopback/tunnel invece di esposizione.
- **Evitare**: runtime intero sul server JARVIS; gateway esposto; skills
  di terzi non verificate; sandbox off; aggiornamenti rimandati.

## 4. Hermes Agent (Nous Research)

- **URL**: https://github.com/NousResearch/hermes-agent
- **Licenza / mantenuto**: MIT (release iniziale febbraio 2026; nota
  separata sulle credenziali OAuth Google di Nous, non riusabili dai
  fork); attivissimo: v1.0 l'8/12/2026, v1.0.8 il 20/12/2026, app
  iPhone/Android dal 16/12/2026 secondo fonti dicembre 2026.
- **Funzioni reali**: agente personale «self-improving»: terminale, file,
  browser, MCP, gateway Telegram/Discord/Slack/WhatsApp/Signal, cron in
  linguaggio naturale, subagenti paralleli, backend esecuzione locale/
  Docker/SSH/Modal/Daytona, model-agnostic. Memoria a due file limitati
  (`MEMORY.md` ~2.200 caratteri, `USER.md` ~1.375) caricati a inizio
  sessione + SQLite FTS5 sulle sessioni; skills Markdown (formato
  agentskills.io) che l'agente scrive/patcha dopo compiti complessi, con
  curator che marca stale/archivia le inutilizzate e ledger delle
  mutazioni; memoria anche via provider plugin (Honcho, Mem0, ecc.).
- **Gratis vs costi**: software MIT gratuito con provider propri; Nous
  vende piani opzionali da 20 $/mese (modelli hosted, agente cloud
  always-on). Costo vero = token provider.
- **Limiti**: scrittura autonoma di memoria/skills attiva di default
  (`write_approval` off) — per JARVIS va invertita; ritmo di rilascio
  altissimo (fissare versione, mai `latest`); browser automation
  (Playwright/Chromium) è la parte più affamata di RAM; lookalike
  installer malevoli segnalati nel 2026 (solo fonti ufficiali).
- **Compatibilità**: con modello via API minimo documentato 1 GB RAM/1
  core, consigliati 2–4 GB/2 core; misure terze ~0,4–0,45 GB a riposo.
  Da solo starebbe sui 4 GB, **accanto** a JARVIS duplica gateway/memoria
  e contende RAM: non affiancarlo. Windows/iPhone: app/client sì.
- **Riutilizzabile / integrare**: pattern principale già adottato nel
  repo — memoria limitata e ispezionabile, FTS5, skills con approvazione
  e curator/ledger, cron naturale, import da altri agenti, segreti solo
  via scope dedicato ai plugin.
- **Evitare**: due gateway/memorie insieme; apprendimento senza revisione;
  skills/plugin non verificati con accesso a credenziali.

## 5. Leon AI

- **URL**: https://github.com/leon-ai/leon · https://getleon.ai
- **Licenza / mantenuto**: MIT; attivissimo nel 2026 (commit quasi
  quotidiani, ~2.400 commit in 12 mesi secondo indici dicembre 2026) ma in
  transizione: 2.0 Developer Preview su branch `develop` (default),
  desktop pre-alpha (v2.0.0-alpha.0.38), documentazione nuova non pronta;
  `master` = versione precedente intent-based; ultima release stabile
  core v1.0.0-beta.8 (2023). Un solo autore principale (Louis Grenard).
- **Funzioni reali**: assistente personale self-hosted TypeScript/Node
  (pnpm workspace `core/ server/ apps/ skills/ tools/`), modelli locali o
  remoti (adattatori OpenAI-compatibili, Anthropic, Groq, OpenRouter,
  Hugging Face), loop agente continuo con tool in worker isolati, skills
  native + skills `SKILL.md`, client MCP, memoria multilivello per
  profilo (contesto temporaneo vs fatti/preferenze persistenti, riassunti
  giornalieri), «Aurora» component library per risposte visive
  interattive (grafici, form) in conversazione, app desktop
  macOS/Windows/Linux in pre-alpha (installer Windows non firmato).
  Benchmark auto-pubblicati (WildClawBench/PinchBench) da prendere come
  dichiarazioni.
- **Gratis vs costi**: gratuito MIT, nessun tier hosted; costi = modelli
  scelti. Sponsorizzazioni.
- **Limiti**: 2.0 instabile e senza docs; analisi terze segnalano nella
  preview: ascolto su tutte le interfacce con autenticazione client
  disattivata, pulse proattivo ogni 30 minuti senza approvazione,
  telemetria attiva in config di esempio, assenza di SECURITY.md/privacy
  policy — da riverificare sul codice prima di qualsiasi prova, e mai
  esposto così com'è. Italiano/voce nella 2.0 non documentati.
- **Compatibilità**: Node ≥24, Linux/macOS/Windows; peso RAM non
  documentato alla primaria: presumibilmente compatibile con 4 GB da
  solo, ma è un secondo cervello completo. iPhone: solo via web.
- **Riutilizzabile / integrare**: idea Aurora (risposte visive
  componenti, non solo testo — affine al canvas live), separazione
  contesto temporaneo/persistente per profilo, tool in worker isolati,
  skills native controllate vs skills dichiarative.
- **Evitare**: adottare la preview come runtime; esporla in rete;
  telemetria/default insicuri; dipendere da un progetto a un autore in
  piena riscrittura per il nucleo.

## 6. OpenVoiceOS (OVOS)

- **URL**: https://openvoiceos.org · manuale tecnico
  https://openvoiceos.github.io/beta-technical-manual/ · tabelle lingue
  https://openvoiceos.github.io/beta-technical-manual/lang-support-tables/
- **Licenza / mantenuto**: prevalentemente Apache-2.0/BSD («universal
  donor», eccezioni elencate); community + OVOS Foundation (non-profit NL,
  2024); mantenuto (installer v11.0.0 agosto 2026, ovos-core 2.1.1
  novembre 2025 con commit continui; immagini raspOVOS stabili di metà
  2025 dichiarate non mantenute).
- **Funzioni reali**: piattaforma assistente vocale modulare erede di
  Mycroft: servizi su messagebus (ovos-core intenti, ovos-dinkum-listener
  wake+STT, ovos-audio TTS, PHAL hardware, GUI legacy/deprecata), skills
  come plugin (timer, meteo, musica, smart home), plugin STT/TTS/wake
  sostituibili, fallback LLM via ovos-persona/solver OpenAI-compatibili,
  HiveMind per satelliti leggeri. Italiano: canale stabile raccomanda STT
  offline anche `it-it` (plugin Citrinet), skills tradotte ≥80% per
  it-IT secondo un client derivato; STT di default però richiede internet,
  offline è opzione da configurare.
- **Gratis vs costi**: gratuito, nessun tier a pagamento; costi solo
  eventuali servizi cloud scelti (STT/TTS/LLM).
- **Limiti**: nato per smart speaker Linux/Raspberry, non per cloud H24
  multi-dispositivo; qualità skill disomogenea (eredità Mycroft);
  installazione via installer/Docker/immagini, frammentata; conversazione
  libera solo con LLM aggiunto; GUI deprecata.
- **Compatibilità**: Linux/Docker/Raspberry Pi 3B+/4/Zero 2, Mark I/II;
  leggero a stadi, ma come stack intero sui 4 GB duplica la pipeline
  vocale JARVIS. Windows/iPhone: non nativo (client derivati/browser in
  alpha).
- **Riutilizzabile / integrare**: architettura a servizi/plugin con
  contratti chiari (listener/STT/core/TTS separati), skills con locale
  `it-IT` e dialoghi dichiarativi, satelliti leggeri tipo HiveMind come
  modello per endpoint casa futuri, STT offline italiano Citrinet da
  valutare come alternativa a Whisper su CPU.
- **Evitare**: adottare lo stack intero; dipendere da skills Mycroft
  legacy non mantenute; STT cloud di default senza accorgersene.

## 7. Home Assistant Assist

- **URL**: lingue/intenti https://contributors.home-assistant.io/translate/voice/languages/
  (italiano presente, 66 lingue nel repo intenti) · guida locale verificata
  https://exitzero.hd-baba.com/tutorials/home-assistant-assist-wyoming-piper-faster-whisper-debian-13/
- **Licenza / mantenuto**: Apache-2.0; mantenutissimo (2026.12.2 il
  10/12/2026; aggiornare: fix critici annunciati 11/12/2026). Nabu Casa
  vende Home Assistant Link (ex Cloud) e hardware Voice Preview Edition
  (~59 $).
- **Funzioni reali**: assistente vocale dentro Home Assistant: pipeline a
  4 stadi sostituibili (wake word microWakeWord/openWakeWord → STT
  Speech-to-Phrase o Whisper/faster-whisper → agente conversazione
  intenti locali o LLM Ollama/cloud → TTS Piper), servizi locali via
  protocollo Wyoming (TCP, eventi JSON + audio), frasi/intenti italiani
  attivi e in espansione (aggiornamenti dicembre 2026 su luci/termostato/
  scene in italiano), entità esposte selettivamente alla voce, satelliti
  ESPHome/Voice PE, app companion iPhone/Android.
- **Gratis vs costi**: software gratuito; pagano solo Link (cloud
  opzionale), API LLM a pagamento, hardware satellite.
- **Limiti**: è il livello voce di una piattaforma domotica: senza casa
  smart collegata il valore crolla; pipeline locale completa richiede
  Home Assistant OS (app/add-on) o servizi Wyoming separati; Whisper su
  hardware debole è lento (~8 s/comando su Pi 4, <1 s su NUC; italiano
  vuole almeno `small-int8`); intenti deterministici ≠ conversazione
  libera; Piper italiano corretto ma piatto.
- **Compatibilità**: HA da solo sta in 2 vCPU/4 GB, ma insieme a JARVIS +
  Whisper + Piper sullo stesso server è stretto (guide usano nodo voce
  separato 3 vCPU/6 GB); Windows solo come client/browser, iPhone app
  companion sì.
- **Riutilizzabile / integrare**: **il pattern più utile per i comandi
  frequenti**: intenti deterministici italiani con frasi template e
  slot (fast-path senza LLM, zero quota, latenza minima) davanti
  all'agente conversazionale; protocollo Wyoming come modello di
  contratto semplice per servizi voce separati; esposizione selettiva
  delle entità/azioni alla voce; pipeline per-contesto (casa/telefono/
  telefono fisso) con stadi diversi.
- **Evitare**: installare HA intero sul server JARVIS solo per Assist;
  Whisper tiny per l'italiano; esporre tutte le azioni alla voce senza
  allowlist.

## 8. LiveKit Agents

- **URL**: https://github.com/livekit/agents · https://docs.livekit.io/agents/
- **Licenza / mantenuto**: framework e server Apache-2.0; **modelli di
  turn-detection con LiveKit Model License separata** (usabili solo dentro
  LiveKit Agents, niente training derivato; detector hosted a consumo
  oltre allowance, modello locale `v1-mini` su CPU). Mantenutissimo
  (livekit-agents 1.9.x novembre 2026, push quotidiani).
- **Funzioni reali**: agenti Python/Node come partecipanti programmabili
  in room WebRTC LiveKit: pipeline STT→LLM→TTS o modelli realtime,
  turn detection, barge-in/interruzioni adattive, dispatch job, tool MCP,
  handoff multi-agente, telefonia SIP (servizio separato), SDK client
  web/mobile, simulazioni di test con chiamanti simulati. Cloud aggiunge
  hosting agenti, Inference (modelli con una chiave), numeri US,
  osservabilità, cancellazione rumore Krisp.
- **Gratis vs costi**: self-host gratuito (licenze); LiveKit Cloud Build
  0 $ (1.000 min sessione agente/mese, 5 sessioni concorrenti, 5.000 min
  WebRTC, 2,50 $ crediti inference, 1 numero US), Ship da 50 $/mese
  (5.000 min poi 0,01 $/min), Scale da 500 $/mese; modelli/telefonia a
  parte. Prezzi letti da confronti dicembre 2026 sulle pagine vendor.
- **Limiti**: lock-in sul livello media (uscire = rifare il trasporto);
  self-host produzione = dominio, TLS valido, porte UDP 50000–60000 +
  3478/7881, Redis multi-nodo, TURN, servizi egress/ingress/SIP separati;
  funzioni migliori (hosting gestito, inference, detector pieno) sono
  Cloud; numeri telefonici solo US in entrata.
- **Compatibilità**: worker leggero se modelli sono API; server media +
  Redis + SIP + Asterisk + Core insieme sui 2 vCPU/4 GB è da misurare e
  probabilmente stretto. iPhone/Windows: SDK client buoni.
- **Riutilizzabile / integrare**: candidato per prova isolata voce
  realtime/telefonia su Cloud free collegata al Telephony Engine,
  misurando latenza/RAM/CPU/qualità IT con provider free, isolato dietro
  interfaccia interna JARVIS; pattern simulazioni pre-rilascio.
- **Evitare**: self-host completo subito; dipendenza da Inference a
  consumo; detector hosted come unico percorso.

## 9. Pipecat

- **URL**: https://github.com/pipecat-ai/pipecat · https://docs.pipecat.ai
- **Licenza / mantenuto**: BSD-2-Clause; mantenuto da Daily + community,
  v1.0 aprile 2026, release frequenti (1.14–1.18 tra ottobre e dicembre
  2026 secondo fonti). Nota governance: Deepgram ha annunciato
  (29/10/2026, non completata) l'acquisizione di Daily dichiarando
  Pipecat open source sotto fondazione indipendente: seguire l'esito.
- **Funzioni reali**: framework Python pipeline a frame tipizzati per
  agenti voce/multimodali: STT/LLM/TTS di decine di provider come
  processori componibili, cancellazione/backpressure, VAD Silero,
  Smart Turn, barge-in, trasporti WebRTC (Daily/LiveKit), WebSocket,
  telefonia (Twilio/Telnyx/SIP), Pipecat Flows per conversazioni
  strutturate, multi-agente su bus messaggi (v1.3+), esempi e client SDK.
  Trasporto neutro: la stessa pipeline gira locale, su server proprio o
  Pipecat Cloud.
- **Gratis vs costi**: framework gratuito; Pipecat Cloud opzionale
  0,01 $/min attivo agent-1x (0,5 vCPU/1 GB), 0,02/0,03 $ i profili
  maggiori, riservati caldi ~0,0005–0,0015 $/min, PSTN Daily
  0,018 $/min; provider STT/LLM/TTS sempre a parte.
- **Limiti**: è una libreria, non un prodotto: trasporto, scaling,
  osservabilità e telefonia restano da gestire; API cambiate in v1.0
  (tutorial 0.x non girano invariati); qualità dipende dai provider
  collegati; governance in transizione (vedi sopra).
- **Compatibilità**: **la migliore del gruppo per il server attuale**:
  Python ≥3.11, profilo 0,5 vCPU/1 GB dichiarato per agenti voce, gira
  accanto al Core e può parlare WebSocket con Asterisk/AudioSocket o col
  browser PWA; Windows/iPhone come client WebRTC/WebSocket.
- **Riutilizzabile / integrare**: primo candidato se la pipeline voce
  propria va sostituita/irrobustita: frame tipizzati, gestione
  interruzioni e latenza per-turno, Flows per procedure guidate
  (es. conferma azioni), observer di latenza. Adozione come dipendenza
  fissata a versione, dietro interfaccia interna, provider free/locali
  (faster-whisper, Kokoro/Piper) per restare a costo zero.
- **Evitare**: Pipecat Cloud come dipendenza obbligatoria; provider a
  pagamento di default nei tutorial (AssemblyAI/OpenAI/Cartesia) copiati
  senza sostituirli con la cascata gratuita.

## 10. Letta (ex MemGPT)

- **URL**: https://github.com/letta-ai/letta-code (codice attuale;
  `letta-ai/letta` rimanda qui) · prezzi docs.letta.com/pricing
- **Licenza / mantenuto**: Apache-2.0; mantenutissimo ma **cambiato di
  natura**: oggi è Letta Code, harness agente (CLI, web app, SDK
  TypeScript) con memoria MemFS git-versionata che l'agente edita,
  subagenti «dreaming» di consolidamento. Il vecchio server Python API
  (memory blocks + archival) è stato archiviato il 16/8/2026, senza fix
  di sicurezza, sconsigliato in produzione.
- **Funzioni reali**: agenti stateful con identità/memoria persistente
  tra sessioni/modelli/macchine, blocchi memoria tipizzati ispezionabili
  (persona, utente), archivio vettoriale, tool, backend locale
  (~/.letta, nessun account) o Letta Cloud; dreaming automatico spento
  di default su Windows nativo secondo fonti.
- **Gratis vs costi**: locale gratuito con chiavi proprie; Cloud Free
  0 $ (3 agenti, 5 MiB/repo memoria), Pro 20 $/mese (20 agenti, 50 MiB,
  20 $ crediti), API 20 $/mese + 0,10 $/agente attivo + tool CPU a
  consumo; stime vendor uso coding ~100–200+ $/mese. Privacy Cloud:
  richieste/risposte hosted possono essere usate per migliorare servizi
  incl. training secondo policy citata da fonti terze — verificare.
- **Limiti**: è un runtime agente completo, non una libreria memoria:
  duplicazione col Core; interfacce in movimento rapido (release quasi
  quotidiane); limiti storage Cloud piccoli; vecchio percorso API morto.
- **Compatibilità**: locale leggero in sé, ma accanto a JARVIS è un
  secondo cervello; Windows supportato con limiti, iPhone via web.
- **Riutilizzabile / integrare**: pattern memoria come file git-versionati
  editabili e ispezionabili dall'utente, blocchi tipizzati piccoli in
  contesto, consolidamento in background (sleep-time) **con approvazione**
  prima di scrivere in memoria permanente.
- **Evitare**: adottare harness/server; Cloud per memoria personale senza
  verifica privacy; costruire sul server archiviato.

## 11. Mem0

- **URL**: https://github.com/mem0ai/mem0
- **Licenza / mantenuto**: Apache-2.0 open source (librerie Python/Node,
  server self-host Docker); mantenuto (mem0ai 2.2.1 / Node 3.3.1,
  25/9/2026) ma con **divergenza OSS/Platform crescente**: algoritmo
  aprile 2026 ADD-only, **graph memory rimossa dall'OSS** (solo Platform,
  piano Custom), temporal reasoning/decay/Dream solo Platform. Incidente
  dicembre 2026 dichiarato dal vendor: accesso non autorizzato a 721
  account Platform, memorie lette in pochi account e cancellate in due —
  promemoria sul rischio di affidare memoria personale a un hosted.
- **Funzioni reali**: layer memoria tra app e LLM: `add()` estrae fatti
  con una chiamata LLM ADD-only (niente update/delete automatici),
  `search()` retrieval ibrido semantico+BM25+entità (+temporale su
  Platform), profili utente e consolidamento Dream su Platform.
- **Gratis vs costi**: OSS gratuito (paghi LLM + DB vettoriale); Platform
  Free (10k add/1k retrieval al mese per 30 giorni, poi 50k/10k con
  chiave LLM propria), Custom a preventivo per grafo/profili/Dream/SSO/
  on-prem. Vecchi piani 19/249 $ sostituiti ottobre 2026.
- **Limiti**: ogni scrittura costa una chiamata LLM (quote free!);
  benchmark vendor riferiti alla Platform, non all'OSS; server OSS senza
  rate limit su endpoint a pagamento secondo analisi terze; fatti
  estratti possono essere sbagliati e ADD-only accumula contraddizioni
  se non c'è revisione.
- **Compatibilità**: libreria leggera, ma vuole store vettoriale e LLM a
  ogni add: sui 4 GB possibile solo con store embedded e provider free,
  contendendo quota al cervello. Windows/iPhone irrilevanti (server).
- **Riutilizzabile / integrare**: pattern estrazione ADD-only con
  provenienza e revisione umana, retrieval ibrido (semantico+keyword+
  entità+tempo) reimplementato su SQLite FTS5+embedding locali, API
  add/search come confine interno.
- **Evitare**: Platform hosted per memoria personale; dipendere da
  funzioni solo-Custom; estrazione automatica senza approvazione/audit.

## 12. Graphiti (Zep)

- **URL**: https://github.com/getzep/graphiti
- **Licenza / mantenuto**: Apache-2.0; mantenuto (v0.31.2 ottobre 2026,
  v1.0.1 dicembre 2026 secondo fonti; MCP server versionato a parte).
  Zep commerciale è il prodotto gestito sopra Graphiti (grafo proprietario
  Konig); vecchio server open source Zep ritirato nel 2025.
- **Funzioni reali**: framework Python per grafi di contesto temporali:
  episodi (messaggi/testi) → estrazione LLM di entità/fatti con finestre
  di validità (`valid_at`/`invalid_at`/`expired_at`), invalidazione
  automatica dei fatti superati senza cancellare la storia, provenienza
  all'episodio sorgente, ontologia prescritta (Pydantic) o appresa,
  retrieval ibrido BM25+coseno+espansione grafo con reranking, backend
  Neo4j/FalkorDB/Amazon Neptune/Relate embedded, LLM OpenAI di default o
  Anthropic/Gemini/OpenAI-compatibili (Groq, Ollama, vLLM). Paper
  arXiv:2501.13956 valuta il servizio Zep, non la libreria attuale.
- **Gratis vs costi**: libreria gratuita; paghi graph DB + chiamate
  LLM/embedding a ogni episodio. Zep gestito: Free 10k crediti/mese,
  Flex 125 $/mese, Flex Plus 375 $/mese (fonti dicembre 2026).
- **Limiti**: vuole un graph DB esterno (Neo4j Community GPL-3.0 e
  pesante per 4 GB condivisi; FalkorDB più leggero; Relate embedded da
  valutare), estrazione LLM a ogni scrittura (quota/qualità), servizio
  circostante (ingestion, tenancy, accessi, ops) tutto da costruire,
  benchmark indipendenti sulla libreria corrente assenti nelle fonti.
- **Compatibilità**: Python ≥3.11; con FalkorDB/Relate potrebbe stare sui
  4 GB, ma sommato a Core+Asterisk+voce va misurato; Windows/iPhone
  irrilevanti (libreria server).
- **Riutilizzabile / integrare**: **il pattern temporale**: fatti con
  validità, invalidazione invece di cancellazione, provenienza a
  episodio, query «cosa era vero allora» — da reimplementare in SQLite
  nel Memory Engine esistente. Eventuale prova isolata Graphiti+FalkorDB
  solo se il grafo proprio non basta, con misura RAM/quota.
- **Evitare**: Neo4j sul server attuale; Zep Cloud per dati personali;
  estrazione automatica senza revisione delle contraddizioni.

## 13. LangGraph

- **URL**: repo `langchain-ai/langgraph` (GitHub) · prezzi/limiti
  https://www.opensourcedrop.com/tools/langchain-ai/langgraph
- **Licenza / mantenuto**: libreria Python/JS MIT; mantenutissima (1.3.3
  dicembre 2026, Python ≥3.11 da 1.3.0, linea 1.x senza breaking fino a
  2.0 dichiarata). **Agent Server/LangSmith Deployment non è MIT**:
  Elastic License/proprietario, produzione self-host solo Enterprise con
  chiave licenza.
- **Funzioni reali**: grafi di stato espliciti per agenti long-running:
  nodi/archi/condizioni, checkpoint per thread (SQLite/Postgres),
  `interrupt()` human-in-loop con resume `Command(resume=...)` anche
  giorni dopo da altro processo, streaming eventi, store memoria.
  LangSmith aggiunge tracing/eval e hosting gestito.
- **Gratis vs costi**: libreria gratuita ovunque; LangSmith Developer
  0 $ (1 seat, 5k trace/mese), Plus 39 $/seat/mese (10k trace, 1 Agent
  Server serverless piccolo incluso, extra a consumo risorse),
  Enterprise custom. Self-host della libreria nel proprio processo: 0 $.
- **Limiti**: astrazione in più rispetto alla coda/checkpoint SQLite già
  nel repo; tentazione lock-in verso Agent Server/LangSmith; cambi API
  frequenti in streaming; nodi prima di `interrupt()` devono essere
  idempotenti (regola da rispettare nel design).
- **Compatibilità**: libreria leggera, gira nel Core sui 4 GB; Windows/
  iPhone irrilevanti. Già previsto nel repo come extra opzionale
  (`pip install .[agents]`).
- **Riutilizzabile / integrare**: extra opzionale per workflow lunghi con
  approvazioni (interrupt/checkpoint) quando la coda propria non basta;
  pattern idempotenza + resume tipizzato.
- **Evitare**: Agent Server/LangSmith come dipendenza; riscrivere
  l'orchestratore sopra LangGraph senza bisogno misurato.

## 14. Open Interpreter

- **URL**: https://github.com/openinterpreter/openinterpreter ·
  https://www.openinterpreter.com/docs/terminal/project-license
- **Licenza / mantenuto**: **storia da non confondere**: progetto Python
  2023 (MIT poi AGPL-3.0) oggi vive nel fork community
  `endolith/open-interpreter` (AGPL); il repo principale è stato
  ricostruito nel 2026 in Rust come fork di OpenAI Codex, **Apache-2.0**,
  agente di coding per modelli aperti/economici (Kimi, GLM), release
  frequenti (7/12/2026), Windows/macOS/Linux.
- **Funzioni reali**: agente terminale coding provider-agnostic,
  compatibile ACP (editor/client), skill QA che guida browser
  (agent-browser) e app native (trycua) per test interfacce, sandbox
  nativa macOS/Linux/Windows (read-only/workspace-write/full-access,
  rete off di default in workspace-write, fail-closed dichiarato),
  stato locale `~/.openinterpreter`, standard AGENTS.md/skills/MCP.
  Prodotto desktop separato «Interpreter Workstation».
- **Gratis vs costi**: software gratuito Apache-2.0; costi = modelli
  (chiave propria, piano ChatGPT, o locale). Privacy: richieste a
  modelli hosted passano dai server Open Interpreter con log fino a
  30 giorni secondo policy citata; con chiave propria vanno dirette al
  provider — verificare prima dell'uso.
- **Limiti**: non è più il «computer-use generico» del 2023: è un coding
  agent; computer-use via skill QA, da provare; bug Windows segnalati
  (finestre vuote, EPERM skill); nome/marchio Codex non licenziato.
- **Compatibilità**: binario Rust leggero su Windows (client PC di
  Andrea) e Linux server; iPhone no. Sul server 4 GB come worker coding
  sandboxato è plausibile, ma condivide CPU/RAM col Core.
- **Riutilizzabile / integrare**: candidato worker di coding isolato
  invocato dal Core con sandbox workspace-write + conferme, modelli
  free/economici; pattern sandbox fail-closed e skill QA per testare
  interfacce (anche la PWA JARVIS).
- **Evitare**: full-access; chiavi/dati personali nel workspace agente;
  confonderlo col vecchio Python AGPL (licenza e funzioni diverse);
  percorso hosted con log se si possono usare chiavi proprie.

## 15. NVIDIA Riva / Speech NIM

- **URL**: https://docs.nvidia.com/nim/speech/latest/reference/support-matrix/asr.html ·
  https://docs.nvidia.com/deeplearning/riva/user-guide/docs/support-matrix/support-matrix.html ·
  https://docs.nvidia.com/nim/speech/26.07.0/about/release-notes.html
- **Licenza / mantenuto**: proprietario NVIDIA; Riva consolidato in
  «NVIDIA Speech NIM Microservices» (release 26.02.0 in poi), SDK Riva
  rimasto per embedded Jetson (Thor/Orin). Mantenuto attivamente.
  Produzione = NVIDIA AI Enterprise (listino ~4.500 $/GPU/anno, trial
  90 giorni; marketplace cloud ~1 $/GPU-ora + istanza, fonti dicembre
  2026 su pagine NVIDIA).
- **Funzioni reali**: container NIM ASR/TTS/NMT su GPU propria: Parakeet/
  Nemotron ASR streaming multilingue (italiano it-IT tra le lingue
  «transcription-ready»), diarizzazione Sortformer, Magpie TTS
  multilingue 12 lingue incluso italiano con varianti emotive e
  zero-shot cloning, traduzione; endpoint gRPC/WebSocket/HTTP,
  throughput altissimo su GPU datacenter.
- **Gratis vs costi**: endpoint gestiti gratuiti solo per prototipazione
  (build.nvidia.com/Developer Program, limiti non sempre pubblicati);
  produzione a licenza per GPU + hardware. Nessun free tier di
  produzione.
- **Limiti**: richiede GPU compute capability ≥8.0 con **≥16 GB VRAM**
  (RTX 40/50, L4/L40, A100/H100, DGX Spark; WSL2 su Windows 11 per alcuni
  modelli), driver/Docker NVIDIA, chiave NGC; TTS HTTP max 2.000
  caratteri/richiesta; italiano presente ma ecosistema e voci centrati
  su inglese.
- **Compatibilità**: **incompatibile con AWS 2 vCPU/4 GB senza GPU**;
  sul PC di Andrea (RTX 5070 Ti 16 GB) tecnicamente possibile via WSL2
  come acceleratore locale quando acceso, ma licenza produzione e
  complessità lo escludono dai vincoli; iPhone solo client API.
- **Riutilizzabile / integrare**: nulla nel percorso gratuito; al massimo
  endpoint prototipazione per confrontare qualità ASR/TTS italiano, e
  riferimento architetturale (streaming, diarizzazione) per la pipeline
  propria. I modelli NeMo/Parakeet open vanno valutati separatamente
  per licenza pesi prima di qualsiasi riuso CPU.
- **Evitare**: dipendenza NIM/Riva; licenza Enterprise; progettare la
  voce attorno a GPU che il cloud H24 non ha.

## 16. ElevenLabs Agents (ElevenAgents)

- **URL**: elevenlabs.io/pricing/agents · SIP
  https://elevenlabs.docs.buildwithfern.com/docs/eleven-agents/phone-numbers/sip-trunking
- **Licenza / mantenuto**: piattaforma proprietaria hosted; attiva
  (ex Conversational AI, rinominata ElevenAgents).
- **Funzioni reali**: agenti voce/chat hosted: STT+turn-taking+TTS
  ElevenLabs, LLM a scelta (hosted Google/OpenAI/Anthropic/open o
  endpoint proprio, backup LLM), knowledge base full-context o RAG
  (~+250 ms dichiarati), workflow a nodi con subagenti, 5 tipi di tool
  (client, webhook, code JS sandbox, MCP, system: fine chiamata,
  trasferimento agente/numero, DTMF, voicemail detection…), widget/SDK
  web-mobile (JS/React/React Native/Swift/Kotlin), WebSocket, telefonia
  Twilio nativa o SIP trunking in/out (G.711/G.722, TLS/SRTP), test e
  monitoraggio, residency EU/India/Singapore per Enterprise.
- **Gratis vs costi**: Free 0 $ con 15 min/mese; piani 6/22/99/299/990
  $/mese con minuti inclusi al ritmo di **0,08 $/min**; minuti extra
  0,08 $, burst oltre concorrenza 0,16 $, testi 0,010 $; **LLM a parte**
  (stime calcolatore vendor ~0,001–0,045 $/min secondo modello) e
  telefonia a parte. 1.000 min ≈ 80 $ + LLM + linea.
- **Limiti**: costo per minuto incompatibile con «gratuito senza costi
  obbligatori» per uso continuo; dati voce/testo su infrastruttura
  ElevenLabs e sub-processor LLM; tool client eseguibili/visibili lato
  utente (mai logica sensibile lì); qualità italiana voce alta ma da
  provare su frasi reali; lock-in workflow/KB.
- **Compatibilità**: hosted, zero peso su AWS; iPhone/Windows via SDK/
  widget; SIP collegabile ad Asterisk in teoria (trunk verso ElevenLabs)
  ma sposta cervello e dati fuori.
- **Riutilizzabile / integrare**: confronto qualità/latenza e modello di
  tool (webhook server-side per dati/chiavi, system tool di chiamata);
  eventuale canale telefonico opt-in a pagamento deciso da Andrea, con
  tetto minuti/budget e outbound off.
- **Evitare**: dipendenza principale; KB con documenti personali senza
  valutazione privacy; cloning voci senza diritti/consenso.

## 17. Vapi

- **URL**: vapi.ai/pricing · EU https://docs.vapi.ai/security-and-privacy/eu-region
- **Licenza / mantenuto**: piattaforma proprietaria hosted; attiva.
  CLI e repo GitOps open per config-as-code secondo fonti.
- **Funzioni reali**: orchestrazione voice agent componibile: scegli
  transcriber (Deepgram, AssemblyAI, Gladia, Speechmatics, OpenAI…),
  modello (OpenAI, Anthropic, Google, Groq, Cerebras, Mistral, xAI,
  OpenRouter…), voce (ElevenLabs, Cartesia, Rime, OpenAI…) con fallback
  per stadio; assistants e squads con handoff; telefonia numeri Vapi,
  SIP trunk proprio, web SDK; tool/webhook, simulazioni/eval, config in
  git con PR.
- **Gratis vs costi**: 5 $ credito iniziale, poi **hosting 0,05 $/min +
  provider a costo** (calcolatore vendor ~0,08–0,13 $/min tutto incluso
  con default Deepgram/OpenAI/ElevenLabs); pacchetti opzionali Core
  29 $/mese, Pro min 999 $/mese, Premier custom; HIPAA +2.000 $/mese.
  Retention raw 14 giorni senza pacchetto, 30 Core, 180 Pro; Zero Data
  Retention da Core; **regione EU solo Premier** (dashboard/API/SIP EU
  separati, ma residency completa richiede anche storage e modelli in
  regione; log di sistema restano su Vapi).
- **Limiti**: costo per minuto; dati su Vapi + provider scelti (DPA/SCC,
  processing anche fuori EU fuori Premier); registrazione/log/SIP capture
  attivi di default da spegnere; EU vera = contratto sales.
- **Compatibilità**: hosted, zero peso AWS; iPhone/Windows via web SDK;
  SIP verso Asterisk possibile ma cervello fuori.
- **Riutilizzabile / integrare**: modello componibilità/fallback per
  stadio e config-as-code con review; confronto costi; eventuale canale
  a pagamento opt-in come ElevenLabs, preferendo provider EU/ZDR se mai.
- **Evitare**: dipendenza; default con registrazione attiva; pensare che
  «EU region» da sola = residency GDPR completa.

## 18. Retell AI

- **URL**: https://www.retellai.com/pricing ·
  https://www.retellai.com/integrations/custom-llm
- **Licenza / mantenuto**: piattaforma proprietaria hosted; attiva
  (modello proprio Tell-1 beta novembre 2026, Dialer outbound).
- **Funzioni reali**: agenti telefonici/chat: single/multi-prompt,
  conversation flow, **Custom LLM via WebSocket** (il modello gira sul
  tuo server, Retell gestisce telefonia/voce/interruzioni/analytics;
  tool/KB/transfer da costruire lato proprio), KB sincronizzata
  (Drive/OneDrive/Notion/URL/upload, refresh 24 h), tool built-in e HTTP,
  MCP, numeri Retell o SIP trunk proprio (elastic SIP, header X- come
  variabili), trasferimenti, IVR navigation, QA/analytics.
- **Gratis vs costi**: pay-as-you-go senza fee piattaforma, 10 $ crediti,
  20 chiamate concorrenti incluse; **0,055 $/min infrastruttura voce +
  LLM (da ~0,0016 $) + voce (0,015 $ standard, ElevenLabs 0,04–0,10 $) +
  linea (US 0,015 $, SIP proprio 0 da Retell)**; range dichiarato
  0,07–0,31 $/min, esempi realistici ~0,11–0,13 $/min; add-on KB/
  denoising/guardrail +0,005 $/min, PII +0,01 $. Fatturazione al secondo.
- **Limiti**: costo per minuto; focus contact-center/outbound (KYC per
  outbound, batch/dialer) lontano dal bisogno personale; EU/residency
  non risultano offerti nelle fonti lette (verificare); Custom LLM
  sposta latenza e affidabilità sul server proprio.
- **Compatibilità**: hosted; Custom LLM potrebbe puntare al Core AWS via
  WebSocket (peso trascurabile), iPhone/Windows via web call.
- **Riutilizzabile / integrare**: pattern Custom LLM (cervello proprio,
  piattaforma solo trasporto voce) come riferimento se mai si compra
  telefonia gestita; trasparenza prezzi per componente come modello di
  budget interno.
- **Evitare**: outbound/dialer; dipendenza; KB personale hosted senza
  verifica privacy/EU.

## 19. Google Gemini Live

- **URL**: prezzi aistudio.google.com/docs/pricing (citato da fonti
  dicembre 2026)
- **Licenza / mantenuto**: proprietario Google; attivissimo (Gemini 4
  Live 2/12/2026, gemini-live-1 GA 16/12/2026, variante Duplex beta;
  modelli preview con shutdown annunciati, es. native-audio preview
  chiude 31/3/2027).
- **Funzioni reali**: speech-to-speech nativo via WebSocket/WebRTC:
  audio PCM 16 kHz in / 24 kHz out, video/camera/screen, tool calling,
  grounding Search, trascrizione, 70+ lingue, latenza primo audio
  dichiarata ~0,39 s, contesto ~128k, sessioni audio ~15 min (2 min con
  video) senza compressione/ripresa contesto, connessione ~10 min.
- **Gratis vs costi**: free tier gratuito ma piccolo (per Live 1: 5
  req/min, 65k token/min, 20 req/giorno, 5 sessioni secondo fonti su
  pagina prezzi) e **contenuti free usati per migliorare i prodotti**
  (fuori EEA/UK/CH regole diverse; per app EEA serve tier a pagamento
  secondo ricerca precedente); paid ~0,005 $/min audio in + 0,018 $/min
  out (testo/grounding a parte), Duplex ~0,09 $/min sessione.
- **Limiti**: **Gemini disabilitato di default per scelta di Andrea**;
  privacy free tier; sessioni corte con ripresa da gestire; output
  nativo solo audio (testo via trascrizione); churn modelli/shutdown.
- **Compatibilità**: hosted, zero peso AWS; iPhone/Windows client
  WebSocket/WebRTC; telefonia solo via bridge proprio (Asterisk↔PCM).
- **Riutilizzabile / integrare**: solo opt-in consapevole e dichiarato,
  mai dati sensibili, come confronto qualità/latenza speech-to-speech o
  canale temporaneo se Andrea cambia decisione; interfaccia provider
  già prevista disabilitata.
- **Evitare**: free tier per conversazioni personali; dipendenza da
  modelli preview; riattivarlo di default.

## 20. OpenAI Realtime

- **URL**: https://platform.openai.com/pricing ·
  https://developers.openai.com/api/docs/pricing?latest-pricing=fast
- **Licenza / mantenuto**: proprietario OpenAI; attivo (gpt-realtime-2.1
  e 2.1-mini correnti; gpt-realtime/mini shutdown 20/1/2027; separata
  GPT-Live ~0,05 $/min sessione + modello backend).
- **Funzioni reali**: speech-to-speech via WebRTC/WebSocket/SIP, tool
  calling, trascrizione input opzionale, voci preset, gestione
  interruzioni/VAD lato modello, contesto conversazione reinviato a ogni
  turno (caching decisivo).
- **Gratis vs costi**: nessun free tier API; token audio gpt-realtime-2.1
  32 $/1M in (0,40 cached) e 64 $/1M out; mini 10/20 $. Stime terze da
  tariffe ufficiali: ~0,05–0,11 $/min conversazione flagship con cache
  efficace, 0,02–0,05 $ mini; senza cache i costi crescono con la
  lunghezza della chiamata (fino a ~0,19–0,47 $/min in esempi lunghi).
  Residency regionale +10% per modelli recenti.
- **Limiti**: costo a consumo non prevedibile senza disciplina contesto;
  dati audio/testo a OpenAI; voce italiana da provare; shutdown modelli
  da inseguire; nessuna memoria/agenti: è solo il turno vocale.
- **Compatibilità**: hosted; iPhone/Windows WebRTC ottimi; SIP diretto
  possibile ma sposta la telefonia fuori da Asterisk/PIN/allowlist.
- **Riutilizzabile / integrare**: confronto qualità e pattern sessione
  (token effimeri lato client, tool con conferme server-side); eventuale
  modalità «voce premium» opt-in a pagamento con tetto budget, mini
  prima del flagship.
- **Evitare**: dipendenza gratuita inesistente; contesto lungo non
  cachato; SIP diretto che bypassa le protezioni telefoniche JARVIS.

## 21. Hume AI (EVI/Octave) — ritirato

- **URL**: https://dev.hume.ai/home/support/retired-voice-apis
- **Licenza / mantenuto**: proprietario; **API EVI speech-to-speech e
  Octave TTS ritirate il 13 novembre 2026**, accesso chiuso a nuove e
  vecchie integrazioni (fonte primaria Hume). L'azienda prosegue su
  valutazione/misurazione espressione («Audio Decisions» da aggiungere a
  framework come Pipecat/LiveKit secondo Hume stessa).
- **Funzioni reali (storiche)**: EVI leggeva espressione vocale
  (tono/tempo/emozione) e adattava risposta/voce, function calling, LLM
  supplementare; Octave TTS espressivo; Expression Measurement API su
  50+ dimensioni. Prezzi storici ~0,04–0,07 $/min EVI oltre quota, free
  5 min/mese: **non più acquistabili**.
- **Gratis vs costi**: non applicabile, prodotto chiuso.
- **Limiti**: esempio perfetto di rischio piattaforma: chi aveva costruito
  sopra EVI ha dovuto migrare con ~6 settimane di preavviso. Inferenza
  emotiva inoltre da trattare con cautela (accuratezza, privacy, dati
  biometrici/emotivi).
- **Compatibilità**: irrilevante.
- **Riutilizzabile / integrare**: solo il concetto: adattare ritmo/tono
  della risposta a segnali prosodici semplici calcolati localmente
  (volume, velocità, pause) senza profilazione emotiva e senza inviare
  audio a terzi.
- **Evitare**: qualsiasi integrazione Hume voice; emotion recognition
  come funzione centrale; dipendenze hosted senza piano di uscita
  (lezione generale per ElevenLabs/Vapi/Retell/OpenAI/Gemini).

## 22. Animal Logic

- **URL**: https://animallogic.com/portfolio/projects/avengersageofultron/ ·
  https://www.awn.com/vfxworld/animal-logic-gets-graphic-avengers-age-ultron ·
  https://www.sidefx.com/community/the-avengers-age-of-ultron/
- **Licenza / mantenuto**: studio VFX; lavoro 2015 su Avengers: Age of
  Ultron (~80 shot grafici: ologrammi JARVIS/Ultron, cyberspace). Asset e
  design Marvel/Disney protetti.
- **Funzioni reali (design)**: JARVIS come oggetto volumetrico
  percorribile: prima direzione rettilinea «fatto di codice/dati» scartata
  perché non comunicava il personaggio; ridisegno con base sferica, cuore
  centrale e anelli rotanti con dati che scorrono tra strati; moto guidato
  dalla waveform del dialogo (quando parla, dati/anelli vibrano); Ultron
  più organico/biologico in contrasto; Houdini/Maya/After Effects,
  integrazione luce/riflessi su fondi chiari difficili.
- **Gratis vs costi**: riferimento gratuito da studiare; nessuna licenza
  d'uso degli asset.
- **Limiti**: cinema, non UI usabile: densità e moto vanno tradotti, non
  copiati; marchi/nome/forma riconoscibile da evitare.
- **Compatibilità**: principi implementabili in Three.js su Windows/
  iPhone con budget DPR/postprocessing; rendering offline Houdini non
  trasferibile.
- **Riutilizzabile / integrare**: forma che comunica stato/intenzione
  (idle/ascolto/pensiero/parola/lavoro) con moto audio-reattivo sobrio,
  cuore+strati come metafora originale rielaborata, contrasto curato
  anche su fondi non neri.
- **Evitare**: replica ologramma JARVIS, palette/asset Marvel, moto
  continuo che distrae o consuma batteria.

## 23. Cantina Creative

- **URL**: https://www.maxon.net/en/article/maxon-cinema-4d-inspires-vfx-and-animation-artistry-on-avengers-age-of-ultron ·
  https://www.creativebloq.com/3d/cinema-4d-secrets-iron-mans-interface-61515419
- **Licenza / mantenuto**: studio design/VFX LA; HUD Iron Man 2/3,
  Avengers, Age of Ultron (95+ shot, HUD Mark 42–45), Civil War, Black
  Panther. Asset Marvel protetti.
- **Funzioni reali (design)**: HUD 3D fotorealistici in Cinema 4D: spazio
  e luce volumetrici, flare ottici, diagnostica leggibile in un colpo
  d'occhio, miniature olografiche, transizioni live-action→schematico CG
  con tracking camera.
- **Gratis vs costi**: studio da riferimento; nessuna licenza asset.
- **Limiti**: HUD da casco cinematografico: in un'app reale la densità va
  ridotta drasticamente, specie su iPhone.
- **Compatibilità**: principi (profondità, gerarchia, pochi colori
  funzionali) implementabili web; fotorealismo Cinema 4D no.
- **Riutilizzabile / integrare**: gerarchia informativa da strumento
  (primario subito, dettaglio a richiesta), profondità reale con strati
  funzionali, diagnostica sintetica dello stato sistema/agenti.
- **Evitare**: replica HUD/armatura, flare/decorazione sopra la
  leggibilità, testo minuscolo «da film».

## 24. Territory Studio

- **URL**: https://www.maxon.net/en/article/maxon-cinema-4d-inspires-vfx-and-animation-artistry-on-avengers-age-of-ultron ·
  https://gfxspeak.com/archives/artistry-avengers-ultron/
- **Licenza / mantenuto**: studio screen-graphics Londra; Age of Ultron
  200+ schermi, 80 minuti animazioni, 11 set (laboratorio Stark/Banner,
  Quinjet, base Strucker, laboratorio medico Cho); anche Prometheus,
  Guardians, Ex Machina, Martian, Blade Runner 2049. Asset protetti.
- **Funzioni reali (design)**: linguaggio visivo unico per tecnologie
  diverse dentro lo stesso mondo, ricerca da militare/robotica/avionica
  per autenticità, dettaglio che regge lo scrutinio ravvicinato ma si
  legge in un istante, identità UI distinte per luogo/funzione coerenti
  nel sistema.
- **Gratis vs costi**: riferimento; nessuna licenza asset.
- **Limiti**: screen graphics per set/playback, non interazione reale;
  densità da cinema.
- **Compatibilità**: principi di design system trasferibili a PWA
  Windows/iPhone; produzione Cinema 4D no.
- **Riutilizzabile / integrare**: design system coerente tra sezioni
  JARVIS (chat, sala agenti, memoria, telefonia, diagnostica) con
  varianti per dominio, densità controllata, micro-dettagli veri
  (stati, tempi, conteggi reali — mai numeri decorativi copiati).
- **Evitare**: copie di schermi/icone Marvel, finte telemetrie, densità
  che sacrifica uso quotidiano.

---

## Tutorial video pertinenti (con limiti)

- **MARK (Dennis Avarello)**, https://www.youtube.com/watch?v=VRy5vJzyb2w
  — analizzato localmente frame+trascrizione (vedi §1 e REPORT locale):
  unico video in questa ricerca con analisi completa.
- **Building Jarvis Part 1 (HUD)**,
  https://www.youtube.com/watch?v=LngJPHQ8IZk — letta descrizione/capitoli:
  FUI Iron Man (profondità a strati, densità leggibile, moto trattenuto),
  HUD PixiJS+Three.js 60 FPS, pausa ticker a tab nascosta, single-file.
  Trascrizione/frame non analizzati: indicazioni da verificare prima
  dell'uso; marchi Marvel dei proprietari, progetto fan/educativo
  dichiarato.
- **Pipecat deploy tutorial** — trascrizione di terzi letta:
  https://youtubetotranscript.com/transcript?v=h5E2GMudS5E (build/package/
  deploy Pipecat Cloud con AssemblyAI+OpenAI+Cartesia: stack a pagamento,
  sostituire con cascata gratuita); video serie
  https://www.youtube.com/watch?v=URnVU5OyEQI letto solo da descrizione/
  capitoli.
- **LiveKit** — https://www.youtube.com/watch?v=ycSxhQTKX7Y (simulazioni
  agenti) letto da descrizione/capitoli; tutorial scritto derivato da
  video «Build Your First Voice AI Agent in 20 Minutes with LiveKit»:
  https://github.com/jakecusack/ottomator-agents/blob/HEAD/livekit-agent/TUTORIAL.md
- **Home Assistant Assist locale** — guide scritte verificate invece di
  video: https://exitzero.hd-baba.com/tutorials/home-assistant-assist-wyoming-piper-faster-whisper-debian-13/
  (comandi e licenze controllati dall'autore, nodo voce separato) e
  https://domoticasa.it/assist-assistente-vocale-locale-home-assistant/
  (italiano: Whisper small-int8 language it, Piper it_IT).
- **LangGraph human-in-loop** — guide scritte con codice testato datato:
  https://www.ajayk.sh/blog/langgraph-agent-human-in-the-loop-guide/
  (interrupt + Postgres + approve/edit/reject, versioni fissate).

Limite generale: nessun tutorial è stato eseguito; i tutorial voce
usano quasi sempre provider a pagamento di default e vanno tradotti
nella cascata gratuita JARVIS prima di trarne conclusioni di costo/
latenza.

## Confronto costi voce (ordine di grandezza, dicembre 2026)

| Percorso | Costo/min conversazione | Note |
|---|---:|---|
| Cascata propria (faster-whisper+LLM free+Kokoro/Piper) | ~0 $ | Solo server già pagato e quote free; qualità da misurare |
| Pipecat self-host + provider free/locali | ~0 $ | Come sopra, framework BSD-2 |
| LiveKit Cloud Build free | 0 $ fino a 1.000 min/mese | Poi Ship 50 $/mese; modelli a parte |
| Gemini Live paid | ~0,023 $ (in+out) | Free piccolo con uso contenuti; disabilitato da Andrea |
| OpenAI Realtime mini / flagship | ~0,02–0,05 / 0,05–0,11 $ | Con cache efficace; senza, cresce con la durata |
| ElevenLabs Agents | 0,08 $ + LLM + linea | Free 15 min/mese |
| Vapi | ~0,08–0,13 $ tutto incluso | Hosting 0,05 $ + provider |
| Retell | ~0,07–0,31 $, tipico ~0,11–0,13 $ | Componenti trasparenti |
| Hume EVI | — | Ritirato 13/11/2026 |
| NVIDIA Riva produzione | licenza ~4.500 $/GPU/anno + GPU | Prototipazione gratuita limitata |

## Conclusioni operative

### Nucleo (Core, agenti, memoria)
- Core proprio leggero resta la scelta: coda/checkpoint SQLite, 10 agenti
  di dominio con input/output/criterio «fatto», giri programmati, consegne
  con approvazione, audit live (modello MARK senza copia).
- Pattern da assorbire: Hermes (memoria limitata+FTS5+skills approvate+
  curator), OpenClaw (pairing/allowlist/sandbox/audit/idempotenza),
  Leon (risposte visive a componenti, contesto temporaneo vs persistente),
  Assist (fast-path intenti deterministici italiani prima dell'LLM),
  OVOS (contratti a stadi/plugin, locale it-IT), Graphiti (validità
  temporale+provenienza in SQLite), Mem0 (ADD-only con revisione),
  Letta (memoria file versionata ispezionabile, consolidamento approvato),
  LangGraph extra per workflow con interrupt.
- Nessun secondo runtime sui 4 GB; worker coding isolato (Open
  Interpreter Rust o equivalente) solo sandboxato, con conferme, su PC o
  in processo separato limitato.

### Voce (browser, PC, telefono)
- Percorso gratuito: wake locale client → VAD Silero → faster-whisper IT
  (modello non tiny; misura WER sul microfono Sound Blaster di Andrea,
  trascrizione parziale visibile, conferma testuale per azioni sensibili)
  → LLM streaming frase per frase → Kokoro/Piper IT, barge-in, cache frasi
  frequenti. Telefonia resta Asterisk+AudioSocket PIN/allowlist.
- Se la pipeline propria si rivela fragile: adottare Pipecat come
  dipendenza fissata (BSD-2, 0,5 vCPU/1 GB) mantenendo provider
  free/locali e trasporto WebSocket/Asterisk; LiveKit solo prova Cloud
  free isolata con misura prima di qualsiasi self-host.
- Piattaforme hosted e speech-to-speech (ElevenLabs/Vapi/Retell/OpenAI/
  Gemini) solo opt-in a pagamento con tetto budget/minuti, mai default;
  Hume escluso (ritirato), Riva escluso (GPU+licenza).

### Cervello (provider, ragionamento)
- Rotazione free multi-provider con cooldown/budget/degrado onesto già
  prevista; nessun componente nuovo deve introdurre provider unico
  obbligatorio o costo a consumo obbligatorio.
- Memoria sul server proprio; ai provider solo inferenza con contesto
  minimo necessario; estrazioni/consolidamenti proposti e approvati, mai
  silenziosi; contraddizioni con validità temporale, non sovrascritture.
- Sicurezza di default ovunque: conferme azioni sensibili, tool sandbox/
  allowlist, gateway mai esposto senza auth, versioni fissate,
  aggiornamenti valutati (lezione OpenClaw/Hume: superficie e dipendenze
  si pagano).

## Fonti principali

Repo e analisi locale JARVIS/MARK; GitHub/docs vendor: leon-ai/leon,
OpenVoiceOS manual, livekit/agents, pipecat-ai/pipecat, letta-ai/letta-code,
mem0ai/mem0, getzep/graphiti, openinterpreter/openinterpreter,
Concept-Bytes (org/JarvisV3 issue), NousResearch/hermes-agent e
openclaw/openclaw via ricerca precedente del repo; prezzi vendor letti
tramite confronti datati dicembre 2026 che citano le pagine ufficiali
(ElevenLabs Agents, Vapi, Retell, LiveKit Cloud, Pipecat Cloud, LangSmith,
Mem0, Letta, Zep) e pagine ufficiali OpenAI pricing, NVIDIA docs/support
matrix, Hume retirement notice, Vapi EU docs, ElevenLabs SIP docs, Retell
Custom LLM; design: Animal Logic/AWN/SideFX, Maxon su Cantina/Territory;
tutorial come elencati sopra con i limiti dichiarati. Gli URL completi
sono inline nelle sezioni; nessun link è stato ricostruito da domini.
