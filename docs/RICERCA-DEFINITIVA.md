# JARVIS — Ricerca definitiva per la riprogettazione

Data: 22 dicembre 2026. Metodo: analisi locale del video MARK
(`~/workspace/jarvis-desktop/video-analysis/REPORT.md`, frame e trascrizione),
documenti del repo JARVIS, ricerca web sulle fonti elencate nella specifica.
Nessun codice di terzi è stato eseguito, clonato o installato.
Limite dichiarato: nella specifica ricevuta non erano presenti gli URL dei
«tutorial YouTube indicati» né link diretti oltre ai nomi dei progetti; sono
stati cercati per nome. Dove una fonte non è stata verificata alla primaria,
è detto esplicitamente. Prezzi/quote free cambiano spesso: ricontrollare
prima di farci affidamento.

Vincoli di Andrea assunti come filtro di ogni scelta: cervello cloud H24 anche
a PC spento (server attuale 2 vCPU / 4 GB), voce italiana naturale gratuita e
senza costi ricorrenti obbligatori, personalità «Lei/signore», agenti veri
specializzati, microfono Sound Blaster molto offuscato da tollerare con
trascrizione visibile e fallback testo, conferme per azioni sensibili,
Gemini disabilitato di default, numero telefonico vero +39 con PIN/allowlist
e outbound off.

## 1. MARK (iltuomark / app / LinkedIn) e analisi video locale

Fonti: video YouTube `VRy5vJzyb2w` analizzato localmente (18:53, frame ogni
~30 s, sequenza 88–121 s, trascrizione dai sottotitoli automatici IT);
post LinkedIn e Instagram pubblici di Dennis Avarello; descrizione del video
«Come ho creato JARVIS in REAL LIFE» con link iltuomark.com/yt e /li.

Cosa il video **mostra davvero** (1:31–2:00, unica schermata dell'app):
app desktop Mac, sidebar scura con Mark / Voce (badge «Presto», quindi voce
non attiva in quella build) / Ufficio («Sala Agenti») / Organigramma /
Memoria / Auto learning (badge 20) / Note, pannelli personalizzati
(Consegne, Clienti, Vendite, Finanza, Lead, Case, Audit Live), tab di chat
parallele, composer centrato con chip modello e sforzo, allegato, microfono,
presenza centrale dorata di particelle che si deforma in idle. Nessuna
sezione viene aperta, nessuna risposta in chat viene mostrata.

Cosa il video **dichiara** tramite artefatti esterni: outreach con pipeline
in Google Sheets (imbuto, quote giornaliere, «ultimo giro eseguito»), ads
Meta, fatture/autofatture in Fatture in Cloud, PMS e sito con calendario
sincronizzato, CRM kanban aggiornato di notte, editing video, agente
«sponsor manager» che negozia via email e chiede conferma sul prezzo prima
di accettare, fattura in bozza finché il pagamento non arriva. LinkedIn/
Instagram aggiungono i 10 agenti nominati (Fatture, Lead, Preventivi,
Recensioni, Call, Posta, Gestionale, Contenuti, Agenda, Report) e la tesi
«~90% locale sui computer aziendali, installazione commerciale assistita».

Limiti onesti: è materiale commerciale (VSL), numeri auto-dichiarati, nessuna
prova di autonomia distinta da automazione classica o lavoro umano assistito,
architettura/privacy (GDPR/NIS2/AI Act) affermate e non dimostrate, dati di
terzi esposti a schermo. MARK è proprietario: **solo modello di prodotto e
di flusso, design e testi originali, nessuna copia**.

Da integrare (concetti): presenza centrale + composer unico con
modello/sforzo; tab parallele + ⌘K «cerca o chiedi»; sidebar per domini con
pannelli dai progetti di Andrea e «+ Crea pannello»; Sala agenti/organigramma
con stato, ultimo giro, consegne; pipeline con imbuto, quote, prossimo run,
eccezioni; sezione Consegne con approvazione in un tap; Audit Live con link
all'artefatto; Memoria/Auto-learning con proposte numerate da approvare;
stato dispositivi; agenti di dominio con giri programmati che scrivono negli
strumenti reali. Da evitare: email a freddo massive a nome di una persona,
invio autonomo di coordinate bancarie, registrazioni a piattaforme con dati
personali, apprendimento silenzioso. Il pattern «bozza + ok umano» va esteso,
non ridotto. Differenza strutturale da mantenere: MARK dichiara il locale,
JARVIS ha scelto consapevolmente il cloud H24 con client leggeri; la lezione
trasferibile è minimizzare i dati che escono dal perimetro.

## 2. Jarvis Desktop (Concept Bytes) e JarvisV3

Due cose diverse con lo stesso marchio. **Jarvis Desktop** commerciale
(jarvisdesktop.com, lancio dicembre 2026): app Windows/Mac/Linux, wake word
«Hey Jarvis», controllo computer con prompt di approvazione, smart home via
Home Assistant, progetti con blueprint board, modelli 3D da una frase con
codice allegato, widget su richiesta (mercati, meteo, musica, calendario),
personaggi Jarvis/Friday/Karen/Edith con voce e look propri, minuti gratuiti
poi piani circa 19/29/49 $/mese. Non open source, non affiliato a Marvel.
**JarvisV3** (GitHub Concept-Bytes, pubblico, aggiornato marzo 2025):
assistente Streamlit con chat testuale e audio realtime via API OpenAI,
impostazioni di sessione, selezione voce, function calling opzionale.
Struttura dai file citati in specifica e dal diagramma pubblico del repo:
`app.py` è l'ingresso UI (crea il client, gestisce prompt testuali e avvio/
stop dello streaming audio), `s2s.py` contiene il client speech-to-speech
(WebSocket realtime, eventi risposta/tool, dispatch delle function call),
`functions.py` raccoglie le azioni invocabili dal modello (comandi OS e
generazione STL/3D). Issue pubblica nota: errore Streamlit su
`experimental_rerun` rimosso nelle versioni recenti — segnale di manutenzione
ferma e dipendenza da un unico provider a pagamento.

Da integrare: l'idea widget su richiesta e progetti come board; separazione
netta UI / client realtime / registro funzioni con schema; approvazione prima
delle azioni sul computer. Da evitare: Streamlit come shell definitiva,
dipendenza OpenAI realtime a pagamento, function calling che esegue comandi
OS senza policy di conferma e sandbox, personaggi/voce Marvel-imitativi.

## 3. Altri assistenti «Jarvis» e voice UI

| Progetto | Natura / licenza | Cosa prendere | Limiti |
|---|---|---|---|
| jarvis.institute (J.A.R.V.I.S.) | Prodotto Windows (+Android/Linux), circa 9,99 $ una tantum su Microsoft Store secondo confronti pubblici; voce beta | Wake word locale, scelta motore STT/TTS per estremità (Whisper locale, Windows Speech, chiavi proprie, Kokoro locale di default), risposta frase per frase, 70+ tool con approval gate, memoria condivisa PC/telefono | Proprietario, solo Windows per la voce, installer non firmati fuori Store, modello locale richiede 8–16 GB RAM e GPU per tool; non è cloud H24 |
| Proscris Jarvis | Prodotto locale Windows, early access; Ollama con Qwen/Gemma, setup ~60 MB senza admin | Scelta automatica del modello in base a RAM/GPU, privacy check prima di ogni richiesta esterna, accesso telefono via Tailscale mai su internet aperta, note di memoria editabili, workspace separati personale/business | Locale-first opposto al vincolo H24 a PC spento; proprietario; qualità limitata dal modello locale |
| Jarvis-Live (samukbg) | MIT per il codice, ma motore avatar `live_avatar/` derivato AVTR-1 con PolyForm Noncommercial + licenza community sui pesi | Delega a coding agent (Claude Code/Codex/Gemini/Ollama), client iPhone/Watch/Mac con server proprio, setup guidato da agente | Avatar fotorealistico = licenze non commerciali e peso GPU; dipende da Gemini o API a pagamento; escludere l'avatar, al massimo studiare la delega |
| OpenVoiceUI (MCERQUA) | MIT, Flask + JS vanilla, frontend per OpenClaw | Canvas live: l'agente mostra HTML interattivo (dashboard, report, gallerie) mentre parla; separazione interfaccia/intelligenza; TTS/LLM intercambiabili | Richiede OpenClaw come gateway (peso e superficie di rischio, vedi §8); giovane |
| kiwi-voice (ekleziast) | Voice interface per OpenClaw; licenza da riverificare nel repo prima di riuso codice | Pipeline completa: openWakeWord ML (~80 ms, ~2% CPU dichiarati), Silero VAD, faster-whisper locale, speaker ID con voiceprint e policy di sicurezza per voce, barge-in, 5 TTS (ElevenLabs, Kokoro ONNX, Piper, Qwen3-TTS), dashboard realtime, integrazione Home Assistant | Legato a OpenClaw; speaker ID biometrico = trattamento dati sensibile, da usare solo locale e con consenso; Apple Silicon favorito |
| openclaw-voice (Purple-Horizons) | MIT, skill per agenti di coding | Voice chat browser per agenti OpenClaw, installabile come skill | È una skill, non un runtime; dipende dall'ecosistema OpenClaw |

Regola comune: nessuno va adottato in blocco. Si prendono pattern
(canvas live, privacy check in uscita, scelta modello per hardware,
speaker-gating opzionale) reimplementati nel Core proprio.

## 4. Riferimenti cinematografici UI e sound design

- **Animal Logic, Avengers: Age of Ultron**: ologrammi di JARVIS e Ultron
  come oggetti volumetrici percorribili; JARVIS arancione, «fatto di codice/
  dati», moduli che scorrono dentro il volume; prima direzione rettilinea
  scartata perché non comunicava il personaggio, ridisegnato perché si
  capisse che parla e pensa. Lezione: la forma deve comunicare stato e
  intenzione (ascolto/pensiero/parola), non solo decorare; contrasto curato
  anche su fondi chiari.
- **Cantina Creative, Iron Man 2/3 e Age of Ultron** (con John Likens, Jayse
  Hansen e altri): HUD 3D fotorealistici in Cinema 4D, luce volumetrica e
  flare ottici, diagnostica leggibile in un colpo d'occhio, miniature
  olografiche dell'armatura. Lezione: gerarchia informativa da strumento,
  profondità reale, pochi colori funzionali.
- **Territory Studio, Age of Ultron**: oltre 200 schermi e 80 minuti di
  animazioni per laboratorio, Quinjet, base Strucker, laboratorio medico;
  linguaggio visivo unico per tecnologie diverse, ricerca da militare/
  robotica/avionica, dettaglio che regge lo scrutinio ma si legge in un
  istante. Lezione: sistema di design coerente tra sezioni, densità
  controllata.
- **Prologue Films, Iron Man 2**: desktop di Stark, diagnostica, finestre
  terminale, superfici olografiche di lavoro. Lezione: interfaccia diegetica
  da banco di lavoro, pannelli come strumenti.
- **Likens (John Likens)**: process reel HUD Iron Man 3, costruzione 3D degli
  elementi e dell'elmo olografico. Lezione: prototipare il moto, non solo il
  frame statico.

Tutti riferimenti protetti da copyright/marchi Marvel-Disney: ispirazione di
principi (profondità, luce, gerarchia, stato leggibile), mai asset, logo,
nome o replica dell'HUD. **Sound**: nessun campione dei film. Direzione
sicura: SFX procedurali Web Audio generati da zero (sweep di avvio, chime
armonici brevi, hum ambientale opzionale e disattivabile, buzz d'errore
sobrio), zero asset, volume basso, mai sopra la voce, rispetto di
`prefers-reduced-motion` e di una modalità silenziosa. Il suono deve
segnalare stato (sveglia, ascolto, conferma, errore), non fare scena.

## 5. Grafica web: Three.js, Babylon, GSAP, postprocessing, R3F, tsParticles, Shadertoy

| Libreria | Licenza | Valutazione per JARVIS |
|---|---|---|
| Three.js | MIT | Scelta principale per la sfera/nucleo: bundle contenuto con tree-shaking, ShaderMaterial GLSL, WebGPURenderer con fallback WebGL2. Controllare DPR (max 2 desktop, 1,5 mobile), draw call basse, pausa a tab nascosta |
| Babylon.js | Apache-2.0 | Motore completo (inspector, Node Material Editor, fisica Havok, WebGPU maturo) ma payload più pesante e orientato a giochi/configuratori: eccessivo per una presenza + pannelli |
| GSAP | Licenza standard «no charge», gratuita anche commerciale con eccezioni (es. strumenti visuali concorrenti di Webflow) | Ottima per timeline UI, transizioni di stato, uniform shader guidate; non è MIT: leggere la licenza e registrarla in THIRD_PARTY |
| postprocessing (pmndrs) | Zlib | Bloom e effetti componibili per Three/R3F; ogni effetto è un pass a schermo intero: opt-in desktop, spento o ridotto su mobile per batteria/termica |
| React Three Fiber (+ drei) | MIT | Solo se la UI definitiva è React: dichiarativo, `useFrame` per il loop, mai stato React per valori per-frame. Se la UI resta un singolo file servito dal Core, Three vanilla pesa meno |
| tsParticles | MIT | Particelle 2D/configurabili rapide per sfondi leggeri; non sostituisce un nucleo volumetrico con shader |
| Shadertoy | Shader dei singoli autori, licenze variabili per shader | Solo studio di tecniche (SDF, noise, raymarching); mai copiare shader senza licenza esplicita compatibile e attribuzione |

Budget prestazionale consigliato: tier alto (desktop GPU discreta: scena
completa, postprocessing, DPR 2), medio (laptop/telefono moderno: DPR 1,5,
niente postprocessing, shader semplificati), basso (ridotta mobilità, niente
WebGL: poster statico/CSS, nessun loop). Misurare su iPhone reale e in
sustained load, non solo il primo frame; SwiftShader in collaudo non prova
la GPU vera.

## 6. TTS: Piper, Chatterbox, Kokoro, Qwen3, Coqui, ElevenLabs, Azure

| Motore | Licenza codice/pesi | Italiano e uso | Verdetto |
|---|---|---|---|
| Piper (piper1-gpl) | Engine GPL-3.0, ogni voce licenza propria; repo originale MIT archiviato 2025 | Velocissimo su CPU (~0,07–0,10 s per secondo di parlato, ~200 MB), voci IT ufficiali corrette ma piatte, maschile Riccardo bassa qualità, voci community CC-BY migliori | Ideale telefonia 8 kHz e fallback server CPU; obblighi GPL se incorporato/distribuito, verificare licenza della voce scelta |
| Kokoro-82M | Apache-2.0 codice e pesi | 54 voci, 8 lingue, IT Sara e Nicola; CPU ~0,70 s/s con PyTorch (~3 GB), meglio via ONNX | Default locale ragionevole già previsto; niente cloning, espressività limitata |
| Qwen3-TTS 0,6B/1,7B | Apache-2.0 | 10 lingue incluso italiano, cloning da ~3 s (Base), VoiceDesign da descrizione, streaming dichiarato ~97 ms; CPU lenta (1,5–4 s/s secondo thread/modello), RAM 1,3–2,4 GB | Candidato voce «propria» su PC con GPU o server più grande; su 2 vCPU/4 GB solo frasi brevi o pre-sintesi |
| Chatterbox (Resemble) | MIT, output watermarked | 23 lingue, zero-shot cloning | Ritirato/non mantenuto da agosto 2026: non costruire sopra |
| Coqui XTTS-v2 | Libreria MPL-2.0, pesi Coqui Public Model License non commerciale | 17 lingue, cloning 6 s | Evitare per uso oltre personale/non commerciale; azienda chiusa, fork Idiap per la libreria |
| ElevenLabs | Proprietario, a consumo (free ~10k crediti/mese; Flash circa 40 $/1M caratteri secondo confronti 2026) | Qualità ed espressività alte, streaming WebSocket, cloning rapido | Solo opt-in a pagamento di Andrea; termini dati/cloning da verificare; mai dipendenza obbligatoria |
| Azure AI Speech | Proprietario, free F0 ~0,5M caratteri/mese neural, poi circa 15–22 $/1M caratteri | Molte voci IT, SSML, streaming, container on-prem a condizioni enterprise | Possibile ponte gratuito limitato se Andrea crea l'account; resta cloud Microsoft con costi oltre quota |

Strategia: cascata TTS con interfacce interne — Kokoro/Piper locali gratuiti
come base, Qwen3-TTS per la voce caratteristica dove l'hardware lo regge,
ElevenLabs/Azure solo opt-in dichiarati. Sintesi frase per frase in
streaming, cache delle frasi frequenti, normalizzazione numeri/date IT,
misura reale di time-to-first-audio sul percorso completo.

## 7. STT e pipeline vocale: Whisper, faster-whisper, whisper.cpp, openWakeWord, Silero, SpeechBrain, Pipecat, LiveKit

| Componente | Licenza | Ruolo e limiti |
|---|---|---|
| Whisper (OpenAI) | MIT codice e pesi | Multilingue, italiano buono con modelli medi/grandi; batch, possibili allucinazioni su silenzio: VAD e soglie obbligatori |
| faster-whisper | MIT | CTranslate2, fino a ~4× più veloce, quantizzazione int8, filtro VAD Silero integrato; default server/PC |
| whisper.cpp | MIT | C/C++ senza Python, CPU/mobile/edge; fallback leggero e client |
| openWakeWord | Codice Apache-2.0, modelli wake word pre-addestrati con termini non commerciali da verificare | «hey_jarvis» pronto, basso consumo; per distribuzione commerciale serve modello proprio o verifica licenza pesi |
| Silero VAD | MIT | Standard de facto, <1 ms per chunk 30 ms, ONNX ~2 MB; inizio/fine parlato |
| SpeechBrain | Apache-2.0 | Toolkit ricerca (ASR, speaker ID, enhancement): utile per esperimenti su microfono offuscato e speaker embedding, pesante come dipendenza runtime |
| Pipecat | BSD-2-Clause | Framework Python pipeline a frame tipizzati, cancellazione/backpressure, WebRTC/WebSocket/telefonia, Smart Turn BSD-2; massima flessibilità, trasporto da gestire |
| LiveKit Agents | Apache-2.0 framework; modelli turn-detection con LiveKit Model License separata | Runtime WebRTC/SIP prodotto, barge-in e dispatch maturi; richiede server LiveKit (Cloud free limitato o self-host con Redis/TURN/porte UDP) |

Per il microfono Sound Blaster offuscato: guadagno/AGC, riduzione rumore,
VAD conservativo con pre-buffer, trascrizione parziale visibile, conferma
testuale per azioni sensibili, modello STT non troppo piccolo, vocabolario
di progetto come prompt/contesto, misura WER su frasi reali di Andrea.
Architettura consigliata: pipeline propria leggera ora (Silero + faster-
whisper + TTS in streaming + barge-in), Pipecat come riferimento di design
dei frame, LiveKit solo in prova isolata per voce realtime/telefonia
misurando RAM/CPU/latenza prima di decidere il self-host sui 4 GB.

## 8. Agenti e orchestrazione: OpenClaw, Hermes, LangGraph, CrewAI, AutoGen, OpenHands, Open Interpreter, browser-use, n8n, MCP

| Sistema | Licenza | Valutazione |
|---|---|---|
| OpenClaw | MIT | Assistente personale completo: gateway multi-canale, pairing/allowlist, sandbox tool, audit sicurezza. Runtime Node pesante (~1–1,5 GB), storico ampio di advisory/CVE e istanze esposte: prendere pattern, non affiancarlo intero sui 4 GB né esporre il gateway |
| Hermes Agent (Nous) | MIT | Learning loop: skills scritte/patchate dall'agente, memoria a file limitati + FTS5, cron naturale, gateway multi-canale. Pattern principale da reimplementare con approvazione (default suo: scrittura autonoma attiva — da invertire). Non eseguire due gateway/memorie insieme |
| LangGraph | MIT | Grafi di stato espliciti, checkpoint, interrupt human-in-loop: adatto a workflow lunghi futuri come extra opzionale, già previsto nel repo |
| CrewAI | MIT | Ruoli/crew rapidi da prototipare, più astrazione e peso del necessario per il Core |
| AutoGen | Codice MIT (docs CC-BY), archiviato da Microsoft novembre 2026 | Non iniziare nuovo lavoro; successore Microsoft Agent Framework da rivalutare |
| OpenHands | MIT | Piattaforma agenti di coding in Docker/VM: utile come worker di coding isolato, non come cervello personale |
| Open Interpreter | Apache-2.0 | Agente computer-use per modelli aperti: potente e rischioso, solo sandbox + conferme |
| browser-use | MIT | Libreria Python per guidare browser con modello; cloud stealth a pagamento separato. Usabile come tool guardato, attenzione a ToS dei siti e prompt injection nelle pagine |
| n8n | Sustainable Use License (fair-code, non OSI) | Builder visuale con molte integrazioni; limiti commerciali/embedding da leggere; storico advisory. Al massimo servizio separato opt-in, non cuore |
| MCP | Specifica aperta, SDK MIT/Apache secondo componente | Standard per tool/integrazioni intercambiabili: adottare come interfaccia, con allowlist server, permessi per tool, niente server MCP non fidati con accesso libero |

Decisione confermata dalla ricerca precedente del repo: orchestratore
proprio leggero + coda/checkpoint SQLite, pattern Hermes/OpenClaw, LangGraph
extra, MCP come confine tool. Ogni runtime esterno intero duplica memoria,
canali e superficie d'attacco.

## 9. Provider LLM gratuiti (Gemini disabilitato)

Quote indicative dicembre 2026 da fonti comparative che citano le pagine dei
provider; i numeri divergono tra fonti e cambiano senza preavviso (es. Groq
riportato sia 1.000 sia 100 richieste/giorno a seconda di data/modello):
il router deve leggere limiti reali dall'account e trattare ogni numero come
provvisorio.

| Provider | Free indicativo | Privacy/termini | Ruolo |
|---|---|---|---|
| Groq | 30 req/min, token/giorno limitati per modello, senza carta | Dichiara zero retention di default, niente training | Primo in catena, già attivo sul server |
| Cloudflare Workers AI | 10.000 Neurons/giorno, reset UTC | Dichiara niente training sui contenuti | Secondo, modelli vari inclusa vision |
| OpenRouter `:free` | 20 req/min, ~50/giorno senza crediti acquistati | Prompt al provider a monte, privacy variabile per modello | Riserva ampia ma quota piccola |
| NVIDIA NIM | Prototipazione gratuita, fino a ~40 req/min dichiarato, limiti non sempre pubblicati | Termini trial da verificare su uso dati/produzione | Riserva, non produzione garantita |
| SambaNova | ~20 req/min e 20/giorno per modello free, 200k token/giorno, finché nessun metodo di pagamento collegato | Verificare ritenzione | Riserva piccola |
| Hugging Face Inference | Nessun free reale per account free secondo confronti recenti; crediti PRO | Prompt al provider scelto | Non farci affidamento come free |
| Gemini | Free ampio ma contenuti usati per migliorare prodotti fuori EEA/UK/CH; app per utenti EEA richiedono tier a pagamento | **Disabilitato di default per scelta di Andrea**, ultimo opt-in consapevole, mai dati sensibili | Escluso dalla catena normale |

Regole: rotazione con cooldown su 429/402/403 rispettando Retry-After,
budget giornalieri con avviso 80%, modello piccolo per compiti semplici,
contesto economico (riassunti, recupero mirato), cache fattuale, degrado
onesto a quote finite con coda e ripresa, fallback locale llama.cpp come
emergenza. Nessun provider unico obbligatorio.

## 10. Memoria: Mem0, Letta, Graphiti, Qdrant, Chroma, Neo4j

| Sistema | Licenza | Valutazione |
|---|---|---|
| Mem0 | Apache-2.0 self-host; piattaforma hosted a pagamento | Estrazione fatti ADD-only, retrieval ibrido semantico+BM25+entità, prompt piccolo; graph completo solo hosted/Pro. Buon riferimento API, ma aggiunge store vettoriale e chiamate LLM a ogni scrittura |
| Letta | Apache-2.0 | Agente che edita i propri blocchi/file di memoria (MemFS git-backed), sleep-time compute; è un runtime agente, non solo memoria: duplicazione col Core |
| Graphiti (Zep) | Apache-2.0; Zep Cloud commerciale, Community Edition ritirata | Knowledge graph temporale bi-temporale, fatti con finestre di validità, retrieval ibrido+grafo; richiede Neo4j/FalkorDB/Neptune. Pattern temporale eccellente da reimplementare in SQLite |
| Qdrant | Apache-2.0 | Vector DB Rust leggero, filtri payload, mmap; idle contenuto. Candidato se SQLite+TF-IDF/embedding locali non bastano più |
| Chroma | Apache-2.0 open source; Chroma Cloud in chiusura dicembre 2026 secondo fonti | Prototipazione rapida embedded; non basarsi sul cloud, server proprio da mantenere |
| Neo4j Community | GPL-3.0, Enterprise commerciale | Grafo Cypher maturo ma pesante per 4 GB condivisi e copyleft da gestire in distribuzione |

Decisione: restare su SQLite (FTS5 + embedding locali dichiarati + grafo
proprio con provenienza/contraddizioni/approvazione), prendere da Graphiti
la validità temporale, da Mem0 l'estrazione ADD-only con revisione, da
Hermes i file di memoria limitati. Qdrant solo con misura che lo giustifichi.

## 11. Automazione desktop e telemetria: Playwright, PowerShell, AutoHotkey, LibreHardwareMonitor

| Strumento | Licenza | Uso sicuro |
|---|---|---|
| Playwright | Apache-2.0 (browser scaricati con licenze proprie) | Automazione/test browser deterministica, screenshot, accessibilità; preferire API/DOM a click ciechi; profilo isolato, niente credenziali nel profilo agente |
| PowerShell | MIT (PowerShell 7); Windows PowerShell componente di sistema | Tool locali allowlist con parametri validati, mai stringhe libere dal modello; log e conferma per distruttivi |
| AutoHotkey | GPL-2.0 | Macro/hotkey Windows potenti; fragile su UI che cambia, copyleft se distribuito modificato; ultimo ricorso dopo API/UI Automation |
| LibreHardwareMonitor | MPL-2.0, libreria .NET/NuGet | Temperature/ventole/voltaggi/clock CPU-GPU-dischi reali; alcuni sensori richiedono admin e driver kernel: processo separato privilegiato minimo, sola lettura, mai esposto in rete |

Ordine di preferenza azioni PC: API ufficiale → UI Automation/accessibilità
→ Playwright → PowerShell allowlist → mouse/tastiera con conferma e
screenshot di verifica.

## 12. Telefonia: Ehiweb, Asterisk, LiveKit SIP, FreeSWITCH

Ehiweb VivaVox Numero Pro: circa 2 €/mese, numero geografico col prefisso
della località, fino a 3 chiamate contemporanee, account SIP normale con
registrazione REGISTER, parametri in area riservata dopo attivazione con
documenti; adatto alla sola ricezione senza soglie minime. Stato Andrea:
ordini Ehiweb di dicembre 2026 e pagamento simbolico risultano dalle email,
numero non ancora assegnato/collegato secondo memoria: attivazione bloccata
da credenziali/documenti suoi, non da codice.

| Stack | Licenza | Valutazione |
|---|---|---|
| Asterisk | GPL-2.0 (licenze alternative Sangoma) | Già predisposto nel repo con AudioSocket PCM 8 kHz, PIN/allowlist, outbound off; PJSIP maturo, NAT/RTP e fail2ban da curare |
| LiveKit SIP | Apache-2.0 (turn detector licenza separata) | Integra telefonia e agenti WebRTC; aggiunge server media/Redis/TURN o dipendenza Cloud |
| FreeSWITCH | MPL (1.1/2.0 secondo fonte/componente) | Piattaforma telecom scalabile, più complessa del bisogno singolo numero |

Restare su Asterisk+AudioSocket; LiveKit solo se la voce realtime browser
giustifica un secondo trasporto. Sicurezza non negoziabile: allowlist,
PIN hash, rate limit, tetti minuti/budget, nessuna registrazione di default,
outbound disabilitato, porte RTP ristrette, fail2ban, codec G.711 per
STT/TTS anche se il provider preferisce G.729.

## 13. Tutorial YouTube

Nella specifica non erano inclusi URL specifici: limite dichiarato, nessun
tutorial è stato visionato per questa ricerca oltre all'analisi locale MARK.
Dalla ricerca per nome emerge una serie «Building Jarvis» (HUD con PixiJS/
Three.js, principi FUI: profondità a strati, densità leggibile, moto
trattenuto, pausa ticker a tab nascosta) coerente con §4–5, da trattare come
materiale didattico non verificato e con marchi Marvel dei rispettivi
proprietari. Se Andrea fornisce i link, vanno analizzati frame/trascrizione
come fatto per MARK prima di adottarne indicazioni.

## 14. Sintesi: integrare / evitare

**Integrare (pattern o componenti con licenza compatibile):** modello di
prodotto MARK senza copia; canvas live OpenVoiceUI; privacy check Proscris;
separazione UI/client realtime/funzioni di JarvisV3; principi FUI Animal
Logic/Cantina/Territory/Prologue con asset originali e SFX procedurali;
Three.js MIT (+ postprocessing Zlib solo desktop, GSAP con licenza
registrata); Kokoro/Piper locali, Qwen3-TTS dove regge l'hardware; Silero
VAD + faster-whisper/whisper.cpp + openWakeWord verificando i pesi;
orchestratore proprio con pattern Hermes/OpenClaw, LangGraph extra, MCP come
confine tool; rotazione provider free con Gemini disabilitato; memoria
SQLite con validità temporale tipo Graphiti; Playwright/PowerShell
allowlist, LibreHardwareMonitor sola lettura; Asterisk/Ehiweb esistenti.

**Evitare:** runtime interi OpenClaw/Hermes/Letta/n8n sui 4 GB; AutoGen
archiviato; Chatterbox ritirato; pesi XTTS non commerciali; avatar
Jarvis-Live non commerciale; shader Shadertoy copiati senza licenza; asset/
suoni/nomi Marvel e design MARK; provider unico a pagamento (OpenAI
realtime, ElevenLabs, Azure) come dipendenza; Gemini free per dati
personali; speaker ID biometrico non locale; comandi OS liberi dal modello;
gateway esposti senza autenticazione.

## Fonti principali consultate

Analisi locale MARK e documenti repo JARVIS; LinkedIn/Instagram/YouTube
pubblici su MARK; Patreon Concept Bytes e confronti Jarvis Desktop;
GitDiagram/GitHub Concept-Bytes JarvisV3; jarvis.institute; proscris.com;
GitHub OpenVoiceUI, Jarvis-Live, kiwi-voice docs, openclaw-voice; AWN su
Animal Logic; Maxon su Cantina/Territory; Vimeo process reel Iron Man 3;
confronti TTS 2026 (MA-NO, Cartesia, AssemblyAI, VoiceAgent-TTS);
confronti voice agent (Pipecat/LiveKit/Silero/faster-whisper); confronti
agenti open source dicembre 2026 (licenze verificate sui repo); confronti
free tier LLM dicembre 2026; confronti memoria agenti dicembre 2026;
confronti vector DB; documentazione Ehiweb e guide SIP Italia; elenchi
licenze Asterisk/FreeSWITCH/LiveKit; confronti Playwright/AutoHotkey/GSAP.
URL completi delle pagine di confronto sono conservati nei risultati di
ricerca della sessione; qui sono citati i nomi per non inventare link non
verificati alla primaria.
