# JARVIS — Audit repo per la riprogettazione definitiva

Data: 22 dicembre 2026. Ambito: `~/workspace/jarvis-desktop/repo`, letto in
sola lettura (documenti, manifest, struttura, elenchi file). Nessun codice
del repo è stato eseguito in questo audit, nessuna modifica al repo.
Gli stati «verificato» citati sono quelli dichiarati dai documenti/collaudi
esistenti, non riverificati qui: dove manca prova indipendente è detto.

## 1. Stato git e identità

- Branch di lavoro: `jarvis-foundation`; commit di testa dichiarato
  `32f492ad` «Ciclo 4: Neural Router failover/checkpoint, proattivo,
  personalita, sfera viva, collaudo 12 punti».
- Albero non pulito al momento della lettura: due workflow GitHub modificati
  e non committati (CI sistema e installer Windows). Da decidere prima di
  qualsiasi riprogettazione: committarli, scartarli o isolarli, perché
  altrimenti non è chiaro quale CI/installer rappresenti il prodotto.
- Esistono branch di backup pre-redesign e numerosi branch remoti legacy/
  sperimentali (realtime, voice v2, feature core): rischio di confusione su
  quale linea sia viva. La linea viva dichiarata è `jarvis-foundation`,
  PR #5 aperta e non mergiata secondo memoria; `main` non è la produzione.
- Versione pacchetto Python `0.1.0`, frontend `0.2.1`, installer CI citato
  0.1.1: versionamento non allineato a una release unica riconoscibile da
  Andrea sul telefono/PC.

## 2. Architettura presente

Il repo contiene **tre generazioni sovrapposte**, ed è il principale debito
strutturale da risolvere nella riprogettazione:

1. **Sistema attuale** `jarvis/system/` (circa 35 moduli): core, event bus,
   provider router + Neural Router, conversazione persistente, memoria con
   knowledge graph/provenienza/contraddizioni, agenti e orchestratore con
   checkpoint/lease/retry, planner LLM con DAG e replanning, sezioni
   funzionali, integrazioni e adapter, sicurezza/conferme/audit, auth
   dispositivi con token hashati, coda/worker, proattività, notifiche,
   telefonia Asterisk/AudioSocket, voce, updater con SHA-256 e rollback,
   monitoraggio credito AWS/GCP, migrazione Oracle, UI servita come singolo
   `ui.html`.
2. **Runtime legacy desktop/voce**: `jarvis/desktop*.py`, `jarvis/agent/`,
   `jarvis/brain/` (LM Studio, hybrid, OpenJarvis adapter), `jarvis/voice/`
   con molti moduli paralleli (cosyvoice, fish, edge, full duplex, stable
   variants), `jarvis/tools/`, `jarvis/vision/`, listener remoto, presence.
   Utile come serbatoio, ma duplica concetti del sistema (router, memoria,
   orchestrazione, voce) con nomi simili.
3. **Frontend React legacy** `frontend/` (Create React App, React 18,
   `JarvisCore.js`, voice bridge in tre varianti stable/human) più
   `backend/server.py` e `jarvis/web/index.html`: non è la UI servita dal
   sistema attuale, ma resta nel repo senza un cartello chiaro di
   «legacy/non usare».

Documentazione ricca e insolitamente onesta: architettura, roadmap con
matrice di accettazione, parità MARK aggiornata per cicli, provider,
telefonia, ricerca tecnologie, collaudi. Il README però mescola il prodotto
cloud attuale con sezioni legacy LM Studio/Kokoro presentate quasi alla
pari: un nuovo lettore (o Andrea) non capisce in un minuto cosa è vivo.

## 3. Dipendenze

- Core volutamente leggero: FastAPI, Uvicorn, httpx, psutil, Pydantic;
  `requirements.txt` aggiunge pytest, numpy, pypdf. Python ≥3.11.
- Extra separati in `pyproject.toml`: voice (faster-whisper, openWakeWord,
  sounddevice, numpy), tray, semantic (sentence-transformers), agents
  (LangGraph + checkpoint SQLite), windows (pywin32). Buona separazione per
  il server 4 GB.
- `requirements-local.txt`: faster-whisper, openWakeWord, Kokoro solo
  Python <3.13 dichiarato legacy, sounddevice, pyautogui, pillow. Mancano
  in chiaro Piper/Qwen3-TTS/Silero come dipendenze gestite: la voce
  definitiva va ancora consolidata (vedi RICERCA.md §6–7).
- Frontend: react-scripts 5 (toolchain datata), nessuna libreria 3D/GSAP in
  `package.json`: la sfera WebGL attuale vive nella UI monofile del sistema,
  non nel frontend React. Decidere una sola shell UI definitiva.
- Nessun lockfile Python né pin esatti: intervalli larghi (`<1`, `<3`)
  rendono le build non riproducibili e gli aggiornamenti rischiosi su un
  sistema H24. Servono lock e aggiornamenti valutati, mai `latest`.
- `THIRD_PARTY.md` copre OpenJarvis (Apache-2.0, non vendorizzato) e
  isair/jarvis (non commerciale, nessun codice copiato, reimplementazione
  indipendente): buona pratica, da estendere a ogni adozione futura
  (GSAP, Piper GPL, pesi openWakeWord, modelli turn-detection LiveKit).

## 4. Test e collaudi (stati onesti)

- Circa 44 file di test Python coprono agente, API, audio guards,
  autonomia/planner, credito AWS/GCP, cloud brain, conferme, conversazione
  e voce, memoria avanzata, Neural Router, orchestratore/tool, proattivo,
  personalità, realtime, sezioni, sistema, provider, telefonia, workspace.
  Copertura ampia per un progetto personale.
- Esiti dichiarati nei documenti: suite 247 passed / 3 skipped al terzo
  ciclo; collaudo definitivo con obiettivo libero sospeso per quota gratuita
  del provider di prova esaurita; collaudo 12 punti del ciclo 4 **non
  superato per intero** (piano dinamico sospeso per quota). Registrazioni
  interfaccia reale in `preview4/collaudo`. Questi limiti sono dichiarati,
  non nascosti: è il comportamento giusto, ma significa che autonomia lunga
  e completamento end-to-end con provider reale restano da provare sul
  server di Andrea con Groq.
- In questo audit i test **non sono stati rieseguiti**: nessuno stato qui è
  una riverifica indipendente.
- Mancano evidenze di: test su Windows reale di Andrea (installer, wake
  word col Sound Blaster, azioni desktop, tray/autostart), prova iPhone
  della sfera su GPU vera (collaudo in SwiftShader), telefonata Ehiweb reale,
  integrazioni live con account di Andrea (mock dichiarati + GitHub pubblico
  reale), carico prolungato ore/giorni con ripresa dopo riavvio in
  produzione.

## 5. Cloud e deploy

- Produzione dichiarata: AWS EC2 Ubuntu 24.04, 2 vCPU / 4 GB / 30 GB,
  credito 100 $, HTTPS via sslip.io, healthz e backup verificati, chiave
  Groq inserita da Andrea nel `.env` del server. Costo stimato istanza
  circa 73,5 $/mese: il credito copre circa 41 giorni, quindi la migrazione
  (Oracle Always Free dichiarato bundle verificato) o il fermo protettivo
  sono decisioni con scadenza reale, non teoria.
- Deploy presenti: Docker Compose con healthcheck, Caddy di esempio,
  Asterisk con template PJSIP/Ehiweb e fail2ban, script AWS/GCP/Oracle/VPS,
  monitoraggio credito e fermo protettivo EC2 dichiarato implementato ma da
  provare senza spegnere la produzione.
- Rischi: dominio sslip.io non è un'identità stabile per PWA/passkey future;
  cifratura applicativa at-rest del DB dichiarata roadmap e non presente
  (volume provider + token hashati); backup presenti ma restore in
  produzione non evidenziato in questo audit; aggiornamento server via
  script remoto da branch: comodo, ma va fissato a commit/tag verificato
  con rollback provato.

## 6. UI attuale

- UI sistema monofile con sidebar 21 sezioni reali da DB/API, organigramma
  agenti, pannello incarichi realtime, chat parallele/⌘K dichiarati, nucleo
  WebGL a particelle con 7 stati, sezione Neural Router con endpoint reale,
  voce browser con trascrizione/barge-in/latenze dichiarati.
- Anteprime e screenshot desktop/mobile/tablet esistono in `preview*`
  fuori dal repo, con collaudi registrati: materiale buono, ma la prova che
  conta — Andrea su iPhone e PC reali — risulta ancora pendente per sfera,
  voce microfono e leggibilità.
- Debito UI: tre shell (ui.html sistema, React legacy, web/index.html),
  nessuna design system condivisa, grafica particellare da confrontare con
  i riferimenti FUI senza copiare MARK/Marvel; accessibilità (ridotta
  mobilità, contrasto, focus) non evidenziata nei documenti letti.

## 7. Sicurezza e privacy (da lettura documentale)

Punti forti dichiarati: conferme monouso per azioni sensibili, kill switch,
audit log, anti prompt-injection (contenuti esterni come dati), token
dispositivo hashati SHA-256, segreti solo in `.env` server, PIN telefonico
solo hash, allowlist chiamanti, outbound telefonico off, nessuna
registrazione audio di default, memoria automatica che blocca pattern
sensibili evidenti, Gemini disabilitato di default, updater con SHA-256
obbligatorio.

Da verificare nel codice prima della riprogettazione (non fatto qui, audit
documentale): autenticazione applicata a **ogni** endpoint inclusi SSE/
WebSocket e sezioni; CORS e header di sicurezza; rate limit login/API;
validazione input upload documenti; isolamento sandbox dei tool agenti e
confine MCP; gestione segreti nei log/audit; permessi file di `data/`
(SQLite, audit log presenti nella copia workspace: non devono finire in
commit o backup condivisi); dipendenze con advisory note; esposizione porte
SIP/RTP e hardening Asterisk in produzione reale.

## 8. Debiti e rischi prioritari

1. **Tre generazioni sovrapposte** (sistema / legacy desktop-voce / React):
   consolidare in un Core unico con moduli legacy archiviati o rimossi,
   altrimenti ogni funzione nuova nasce doppia.
2. **Albero git sporco e PR non mergiata**: la produzione non coincide con
   un commit pulito e taggato; fissare release, changelog e rollback.
3. **Quote gratuite come collo di bottiglia reale**: due collaudi sospesi per
   quota; servono più provider attivi con chiavi di Andrea, budget e coda
   provati, altrimenti l'autonomia lunga resta dimostrata a metà.
4. **Voce definitiva non consolidata**: molti moduli voce paralleli, TTS/
   STT finali e misura sul microfono reale ancora aperti; è il cuore
   dell'esperienza richiesta.
5. **Scadenza credito AWS**: migrazione Oracle o fermo protettivo da
   eseguire/provare prima che il credito finisca.
6. **Telefonia e integrazioni bloccate da credenziali**: codice predisposto,
   valore zero finché numero Ehiweb e account non sono collegati e provati.
7. **Riproducibilità**: niente lockfile, toolchain frontend datata,
   `__pycache__` e dati runtime nella copia di lavoro.
8. **README e versioni incoerenti** con il prodotto vivo.

## 9. Raccomandazione per la riprogettazione

Non riscrivere da zero: il sistema attuale ha già Core, router, memoria,
orchestratore, sicurezza e UI funzionanti dichiarati e testati. La
riprogettazione definitiva dovrebbe: (a) dichiarare `jarvis/system/` unica
linea viva e archiviare legacy/React in cartelle chiaramente marcate o
rimuoverli dal branch; (b) fissare una release pulita con lockfile e
versione unica; (c) consolidare la voce sulla cascata di RICERCA.md §6–7 con
misura WER/latenza sul Sound Blaster; (d) rifare la shell UI su un solo
stack (Three.js vanilla nella PWA servita dal Core, o React+R3F se si sceglie
React) con tier prestazionali e prova su iPhone/PC reali; (e) attivare più
provider gratuiti e ripetere il collaudo 12 punti fino a superarlo per
intero; (f) chiudere migrazione cloud prima della scadenza credito;
(g) collegare Ehiweb e una integrazione reale alla volta con prova live.
Ogni stato va riportato come in questo audit: verificato, implementato ma da
collaudare, bloccato da credenziali, non implementato.
