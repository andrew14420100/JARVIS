# Ricerca tecnologie per il redesign di JARVIS

> Ricerca documentale del 21 dicembre 2026. Vincoli di riferimento: JARVIS
> centralizzato in cloud su AWS (2 vCPU / 4 GB RAM), operativo 24/7 a PC
> spento, provider AI gratuiti con rotazione/fallback, voce italiana,
> conferme per le azioni sensibili. Nessun progetto qui sotto va adottato
> in blocco senza un collaudo isolato: si prendono idee e, dove la licenza
> lo permette, componenti singoli.

## Sintesi

| Progetto | Licenza | Peso su 2 vCPU / 4 GB | Verdetto per JARVIS |
|---|---|---|---|
| NousResearch/hermes-agent | MIT | Min. 1 GB RAM/1 core, consigliati 2–4 GB/2 core (modello via API) | **Ispirazione principale** per memoria/skills; non affiancarlo intero a JARVIS sulla stessa macchina |
| openclaw/openclaw | MIT | Gateway ~1–1,5 GB RAM a riposo/in uso; consigliati ≥2 GB, in pratica 4 GB | **Pattern da studiare** (gateway, canali, pairing, sandbox); runtime intero troppo pesante e rischioso da esporre |
| livekit/agents | Apache-2.0 (modelli turn-detection: licenza separata) | Worker leggero se STT/LLM/TTS sono API; server+Redis+SIP+TURN aggiungono porte e CPU | **Candidato per la voce realtime/telefonia**, prima via LiveKit Cloud free tier, self-host solo dopo misura |
| sebastianrenker/rencora-public | CC BY-NC 4.0 (derivato) | Python 3.11/3.12, richiede chiave Gemini; superfici 3D pensate per PC/proiettore | **Solo idee UI/UX**; niente codice: non commerciale e attribuzione obbligatoria |
| coffee-for-coding/Aurix-Voice-Assistant | MIT dichiarata nel README (nessun file `LICENSE` in root al momento della ricerca: da riverificare) | Ollama locale (modelli 3B+1B), Electron, sentence-transformers: pensato per desktop | **Idee mirate** (fast-path, wake word lato client, memoria a grafo semplificata); inferenza locale non adatta al cloud 4 GB |
| MARK (Dennis Avarello) | Proprietario, commerciale | Dichiarato ~90% locale su computer aziendali/MacBook standard | **Modello di prodotto/flusso**, non tecnologia riusabile; niente copia di design o testi |

## 1. NousResearch/hermes-agent

- **Scopo:** agente personale «self-improving» già pronto (non una libreria):
  terminale, file, browser, MCP, gateway verso Telegram/Discord/Slack/
  WhatsApp/Signal, cron in linguaggio naturale, subagenti, backend di
  esecuzione locale/Docker/SSH/Modal/Daytona/Vercel Sandbox. Model-agnostic
  (provider API o endpoint proprio).
- **Licenza:** MIT (con nota separata sulle credenziali OAuth Google di
  Nous, non riusabili dai fork).
- **Consumi/requisiti:** con modello via API bastano 1 GB RAM/1 core/500 MB
  disco come minimo documentato; consigliati 2–4 GB e 2 core. L'automazione
  browser (Playwright/Chromium) è la parte più affamata di RAM. Misure di
  terzi: ~0,4–0,45 GB a riposo/in conversazione su installazione recente.
- **Componenti utili per JARVIS:**
  - *Memoria a due file limitati* (`MEMORY.md` ~2.200 caratteri, `USER.md`
    ~1.375) caricati a inizio sessione + ricerca full-text (SQLite FTS5)
    sulle sessioni passate: contesto piccolo, prevedibile, economico in
    token — ideale con quote gratuite.
  - *Skills che l'agente scrive/patcha* dopo compiti complessi, riusabili:
    è il «loop di apprendimento» senza riaddestrare modelli.
  - Cron in linguaggio naturale e gateway multi-canale in un solo processo.
- **Da integrare con cautela / evitare:**
  - La scrittura autonoma di memoria e skills è attiva di default
    (`write_approval` disattivato): per JARVIS va invertita — approvazione
    o almeno revisione/audit, coerente con le conferme già previste.
  - Non eseguire Hermes intero *accanto* a JARVIS sui 4 GB: due gateway,
    due memorie e browser automation si contendono RAM e creano doppioni.
    Meglio reimplementare i pattern (memoria limitata, FTS5, skills con
    approvazione) dentro JARVIS, o valutare Hermes come runtime sostitutivo
    solo in un ambiente di prova separato.
  - Ritmo di rilascio molto alto: fissare una versione, mai `latest` in
    produzione.

Fonti: https://github.com/NousResearch/hermes-agent ·
https://aikanary.com/en/stories/guide-hermes-agent ·
https://hermesatlas.com/guide/install/vps/ ·
https://playnhost.com/knowledgebase/hermes-agent-hosting/how-to-run-hermes-agent-24-7/

## 2. openclaw/openclaw

- **Scopo:** assistente personale self-hosted: un Gateway (Node.js/TypeScript)
  collega molte app di chat e app native a modelli hosted o locali, con
  sessioni, memoria, tool, skills e nodi compagni.
- **Licenza:** MIT, stewardship di una fondazione non-profit; nessun tier
  a pagamento, si paga solo il provider del modello.
- **Consumi/requisiti:** Node 24.16+/26.1+; docs: min. 1 GB RAM con swap,
  consigliati ≥2 GB con modello via API. Misure di terzi più severe:
  gateway ~1 GB a riposo e 1,4–1,5 GB sotto carico, picco ~1,38 GB con sei
  chat parallele; con limite 2 GB un comando sandboxato ha fatto uccidere
  il gateway per OOM. In pratica vuole una macchina da 4 GB per sé.
- **Componenti/pattern utili per JARVIS:**
  - Gateway unico come punto di ingresso di canali diversi, con sessioni e
    identità separate per canale.
  - *Pairing/allowlist* per i contatti in ingresso e policy DM restrittive
    di default: modello giusto per Telegram/WhatsApp/telefonia di JARVIS.
  - Sandbox separata per l'esecuzione dei tool, audit di sicurezza
    integrato (`security audit`), token e bind su loopback con tunnel/
    Tailscale per l'accesso remoto.
- **Da evitare:**
  - Adottare il runtime intero sul server JARVIS: da solo occuperebbe gran
    parte dei 4 GB e duplicherebbe orchestrazione, memoria e canali.
  - Esporre il gateway: storico ampio di CVE/advisory e istanze esposte;
    i tool girano sull'host se non si attiva la sandbox. Per JARVIS la
    lezione è opposta: superficie minima, sandbox e conferme di default,
    aggiornamenti di sicurezza seguiti attivamente.

Fonti: https://github.com/openclaw/openclaw ·
https://openagents.org/agents/openclaw ·
https://rscomputers-ks.com/openclaw-vps-self-host-secure/ ·
https://playnhost.com/knowledgebase/openclaw-hosting/how-to-host-openclaw/

## 3. livekit/agents

- **Scopo:** framework (Python e Node) per agenti vocali/video realtime che
  entrano in una «room» LiveKit come partecipanti programmabili: pipeline
  STT→LLM→TTS o modelli realtime, rilevamento fine turno, gestione delle
  interruzioni (barge-in), dispatch dei job, tool MCP, telefonia SIP.
- **Licenza:** framework Apache-2.0; **attenzione**: i modelli di
  turn-detection hanno una licenza separata (LiveKit Model License):
  usabili solo insieme a LiveKit Agents, non per addestrare altri modelli.
  Self-hosted: allowance gratuita sul detector hosted, poi a consumo, o
  modello locale `v1-mini` su CPU (<500 MB RAM secondo fonti terze).
- **Consumi/requisiti:** Python ≥3.10 (o Node); servono un server LiveKit
  (Cloud o self-hosted) e chiavi dei provider STT/LLM/TTS o LiveKit
  Inference. Il worker in sé è leggero se i modelli sono API; il costo
  vero è l'infrastruttura media: server WebRTC + Redis (produzione) +
  eventuale servizio SIP + TURN, con porte UDP per i media e certificato
  TLS valido. Per solo audio e un utente le stime terze partono da
  2 core/2 GB, ma su JARVIS si sommerebbero a tutto il resto. LiveKit
  Cloud ha un piano Build gratuito (1.000 minuti agente/mese, 5 sessioni
  concorrenti, crediti inference) secondo fonti del dicembre 2026:
  verificare i termini vigenti prima di farci affidamento.
- **Componenti utili per JARVIS:**
  - Pipeline vocale realtime con turn detection e interruzioni: è il pezzo
    che rende una conversazione telefonica/vocale naturale, difficile da
    reimplementare bene da zero.
  - SIP integrato: si innesta sul Telephony Engine già previsto (numero
    +39, PIN/allowlist, outbound disattivato) senza scrivere uno stack
    WebRTC/SIP proprio.
  - Plugin per molti provider: compatibile con la strategia «provider
    gratuiti a rotazione», se esistono plugin per i provider scelti o si
    passa da endpoint OpenAI-compatibili.
- **Da evitare / rischi:**
  - Lock-in sul livello media: uscire da LiveKit significa rifare il
    trasporto, non solo il codice agente. Isolare LiveKit dietro
    un'interfaccia interna di JARVIS.
  - Self-host completo subito sui 4 GB insieme a JARVIS e Asterisk:
    prima prova con LiveKit Cloud free tier (o worker self-hosted + Cloud
    per le room), misura di RAM/CPU/latenza, poi decisione.
  - Dipendere da Inference a consumo come unica via: contraddice il
    vincolo «gratuito senza costi ricorrenti obbligatori».

Fonti: https://github.com/livekit/agents ·
https://docs.livekit.io/agents/ ·
https://www.vaquill.ai/blog/open-source-voice-ai-agent-frameworks ·
https://repoquarry.dev/projects/livekit-agents

## 4. sebastianrenker/rencora-public

- **Scopo:** assistente vocale «stile JARVIS» con superfici olografiche:
  dashboard web per PC/telefono/proiettore, controllo gestuale 3D via
  webcam, globo satellitare, info wall (meteo, news RSS, task), documenti,
  briefing mattutino, plugin. Derivato pesantemente rielaborato di
  Mark LI/JARVIS di FatihMakes.
- **Licenza:** **CC BY-NC 4.0** — attribuzione obbligatoria, **uso
  commerciale vietato**. Quindi: niente copia di codice, asset o testi in
  JARVIS, anche solo come base da modificare.
- **Consumi/requisiti:** Python 3.11/3.12; chiave **Google Gemini
  obbligatoria** per la voce live; opzionali Groq/xAI come provider
  secondario, ffmpeg, token Cesium per il terreno 3D, webcam, Tailscale.
  Pensato headless in locale con superfici grafiche: il carico grafico sta
  sul client, ma il progetto non è nato come servizio cloud multi-device
  leggero.
- **Idee utili (da reimplementare da zero):**
  - Più «superfici» specializzate dalla stessa intelligenza: hub, pannello
    compatto, remote da telefono, vista TV/proiettore, pagina di stato.
  - Info wall e briefing mattutino come vista di sintesi, non come chat.
  - Provider secondario economico per i compiti pesanti (risparmio token):
    stessa logica della rotazione gratuita di JARVIS.
  - Setup guidato al primo avvio con pagina dedicata per la chiave API.
- **Da evitare:** dipendenza da un unico provider (Gemini) per la voce;
  riconoscimento facciale/gestuale come funzioni centrali (costi privacy e
  complessità); superfici 3D pesanti come interfaccia primaria su iPhone.

Fonti: https://github.com/sebastianrenker/rencora-public/blob/HEAD/README.md ·
https://sebastianrenker.github.io/rencora-public/

## 5. coffee-for-coding/Aurix-Voice-Assistant

- **Scopo:** assistente vocale desktop «stile JARVIS», dichiaratamente
  locale: wake word offline (openWakeWord), LLM via Ollama
  (`llama3.2:3b`/`1b` con routing fast/smart), memoria a grafo (NetworkX +
  sentence-transformers) che impara scorciatoie da sequenze ripetute,
  GUI olografica Electron/Three.js + HUD Tkinter, 20+ tool di sistema.
  Repo giovane e piccolo (2 commit, 0 stelle alla data della ricerca):
  trattarlo come prototipo da cui prendere spunti, non come base solida.
- **Licenza:** README dichiara MIT, ma in root non risulta un file
  `LICENSE`: **non riusare codice finché la licenza non è verificata** nel
  repo. Nota di coerenza: dichiara «nessuna API key, nessun cloud», ma STT
  (Google Speech Recognition) e TTS (gTTS) passano da servizi Google.
- **Consumi/requisiti:** Python 3.12+, Node 18+ per Electron, Ollama con
  due modelli locali. Su 2 vCPU/4 GB senza GPU, un 3B quantizzato occupa
  gran parte della RAM e risponde lento in italiano: **incompatibile** con
  JARVIS cloud reattivo e con la qualità attesa; l'inferenza resta su
  provider gratuiti remoti, l'eventuale modello locale CPU solo come
  emergenza (già previsto).
- **Idee utili (da reimplementare):**
  - *Fast-path deterministico*: calcoli e comandi diretti saltano l'LLM —
    latenza zero e zero consumo di quota gratuita. Da applicare a comandi
    frequenti e sicuri di JARVIS.
  - *Routing fast/smart*: modello piccolo per i turni semplici, grande per
    quelli complessi — nella versione JARVIS: provider/modello gratuito
    più leggero vs più capace, con fallback.
  - Wake word **lato client** (PC/telefono) che sveglia il cloud: il
    server non ascolta in continuo, privacy e costi migliori.
  - Memoria a grafo per relazioni e abitudini, ma in forma semplificata
    (SQLite) e solo se la memoria testuale+FTS5 non basta: un grafo con
    embeddings è un costo permanente da giustificare.
  - Modalità silenziosa (solo testo) accanto alla voce.
- **Da evitare:** Electron/HUD desktop come client principale (JARVIS deve
  andare su iPhone/Android/tablet via web), macro tastiera/mouse senza
  conferme, STT/TTS Google «gratis» non ufficiali come dipendenza.

Fonti: https://github.com/coffee-for-coding/Aurix-Voice-Assistant

## 6. MARK di Dennis Avarello (riferimento di prodotto)

- **Limite dichiarato:** il video YouTube `VRy5vJzyb2w` indicato come
  riferimento **non è accessibile via fetch** in questa ricerca e non è
  stato visionato. Quanto segue viene solo da fonti pubbliche reperite
  (descrizione di un altro video dell'autore e post pubblici), che sono
  materiale promozionale: le affermazioni tecniche vanno prese come
  dichiarazioni del venditore, non come fatti verificati.
- **Cosa risulta dalle fonti pubbliche:** MARK è presentato come «partner
  AI» aziendale, non una chat: agenti su misura per ufficio, fatturazione,
  amministrazione, assistenza clienti e vendite, collegati ai gestionali e
  software già in uso; orchestrazione autonoma degli agenti (es. fatture
  registrate/inviate, risposte ai contatti, preventivi dopo le call,
  recap, agenda, briefing mattutino); circa **90% di esecuzione locale**
  sui computer dell'azienda, su hardware standard; installazione
  commerciale assistita, architettura proprietaria non open source.
- **Cosa prendere come lezione per JARVIS (concetti, non design/testi):**
  - *Agenti per funzione con un lavoro concreto e misurabile* (fatture,
    posta, agenda, report), non dieci personalità generiche: ogni agente
    JARVIS dovrebbe avere input, output e criterio di «fatto» chiari.
  - *Collegamento ai sistemi reali* dell'utente (email, calendario,
    documenti, progetti) come valore centrale, più della conversazione.
  - *Briefing periodico* e notifiche solo per le decisioni che servono:
    l'autonomia utile è «fatto, ecco il riepilogo», con approvazione
    richiesta prima delle azioni irreversibili (coerente con le conferme
    già previste in JARVIS).
  - *Orchestrazione autonoma con supervisione*: gli agenti si passano
    compiti e si riportano a vicenda, l'utente fa da supervisore.
- **Differenza da non perdere:** MARK dichiara il locale come scelta di
  privacy/controllo; JARVIS ha scelto l'opposto consapevole (cloud H24 a
  PC spento, client leggeri). La lezione trasferibile non è «spostare
  tutto in locale», ma minimizzare i dati che lasciano il perimetro:
  memoria sul server proprio, provider gratuiti solo per l'inferenza,
  niente registrazioni di default, conferme e audit.
- **Da evitare:** copiare nome, identità visiva, testi promozionali o
  l'elenco degli agenti così com'è; promettere automazioni amministrative
  «senza aprire mai il gestionale» prima di averle collaudate sui dati
  reali di Andrea.

Fonti: https://www.youtube.com/watch?v=sTJZU5By6bs ·
https://www.instagram.com/p/DgsjY5bDgnk/ ·
https://www.instagram.com/reel/De4Z5BFuk0Z/ ·
https://www.linkedin.com/posts/dennisavarello_145-fatture-508-ospiti-non-ne-ho-aperta-activity-7535380051949756416-0h9Q

## Raccomandazione per il redesign

1. **Nucleo JARVIS proprio, leggero** (come ora): niente runtime Hermes o
   OpenClaw interi sulla macchina da 4 GB. Da Hermes prendere memoria
   limitata + FTS5 + skills con approvazione; da OpenClaw pairing/
   allowlist, sandbox dei tool e audit; da Aurix fast-path e routing
   fast/smart; da Rencora l'idea delle superfici multiple e del briefing;
   da MARK agenti-funzione con output verificabili.
2. **Voce/telefonia:** provare LiveKit Agents in isolamento (Cloud free
   tier o worker separato) collegato al Telephony Engine, misurando
   latenza, RAM/CPU e qualità italiana con provider gratuiti; decidere il
   self-host solo con i numeri in mano e isolando LiveKit dietro
   un'interfaccia interna.
3. **Provider gratuiti:** restare multi-provider con rotazione e fallback
   (quote e termini cambiano): nessun componente nuovo deve introdurre un
   provider unico obbligatorio (come Gemini in Rencora) o costi a consumo
   obbligatori (come Inference/turn-detector hosted oltre l'allowance).
4. **Licenze:** MIT/Apache-2.0 riusabili con attribuzione (Hermes,
   OpenClaw, LiveKit framework); CC BY-NC (Rencora) e proprietario (MARK)
   solo come ispirazione concettuale; Aurix da riverificare prima di
   qualsiasi riuso. Aggiornare `THIRD_PARTY.md` a ogni adozione reale.
5. **Sicurezza di default:** conferme per azioni sensibili, tool in
   sandbox, gateway mai esposto senza autenticazione, versioni fissate e
   aggiornamenti valutati: è la lezione più costosa dell'ecosistema
   OpenClaw/Hermes e va applicata dall'inizio.

## Aggiornamento secondo giro
- Hermes Agent (MIT): pattern learning loop/skills approvate/memoria FTS — adottati come pattern originali, runtime non importato (pesante).
- OpenClaw (MIT): pattern gateway/pairing/sicurezza — solo pattern, runtime TypeScript non adottato per peso e storia CVE.
- LiveKit Agents (Apache-2.0, modelli turn-detection licenza separata): candidato voce/SIP self-hosted futuro; ora Asterisk+AudioSocket esistente, nessun costo cloud.
