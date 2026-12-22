# JARVIS — latenza, router, intelligenza: audit e miglioramenti isolati

Data: 22 dicembre 2026. Repo ispezionata in sola lettura testuale:
`https://github.com/andrew14420100/JARVIS`, branch `jarvis-foundation`,
commit `0cd56cc`, copia in `~/workspace/jarvis-quality/repo-audit`.
Nessun push, merge, deploy AWS o modifica al repo.

**Limite dichiarato:** il contenuto clonato ha fallito un controllo di rischio
esecuzione del sistema: non è stato eseguito, importato né testato. L'audit è
statico (lettura del testo, riferimenti file:riga). Il codice nuovo in questa
cartella è originale, isolato, e i suoi test/benchmark sono stati eseguiti.
La patch di integrazione **non è applicata e non è collaudata sul repo**:
va applicata solo dopo approvazione di Andrea, poi va eseguita la suite del
repo e una prova reale (voce compresa) prima di qualsiasi pubblicazione.

## Il problema principale, in una frase

La UI parla in streaming, ma lo streaming usa **solo il modello locale**;
il cervello cloud (provider gratuiti) risponde **solo a risposta completa**,
con deadline per tentativo di 90 secondi. Su un server senza modello locale
il percorso principale degrada, e il ripiego cloud fa aspettare tutto il
testo prima di mostrare o pronunciare una parola.

## Audit

### 1. Pipeline voce / streaming

- UI: `send()` chiama `/api/system/chat/stream` e pronuncia le frasi man mano
  (`jarvis/system/ui.html:1063-1086`, `feedSpeech` 1053-1059).
- Ma `JarvisCore.chat_stream` instrada solo su `self.router.chat_stream`,
  cioè il Neural Router locale llama.cpp (`jarvis/system/core.py:497-570`,
  in particolare 548). Niente provider cloud, niente cache risposte, niente
  budget conversazione, niente intenti di sistema/memoria/incarichi che
  `chat()` ha (core.py:334-495): solo risposte locali semplici.
- Se lo stream fallisce o è vuoto, la UI ripiega su `/api/system/chat`
  non-streaming e pronuncia la risposta intera alla fine
  (ui.html:1087-1097). È il percorso cloud vero, ma senza primo token.
- `feedSpeech` avanza `spokenUpTo` con la lunghezza delle frasi unite
  (ui.html:1059): approssimazione che può far risaltare o saltare testo.
  `speakSentence` sonda il backend TTS a ogni frase in modo asincrono
  (ui.html:1115): rischio di frasi fuori ordine tra backend e fallback.
- Pezzi buoni già presenti ma non agganciati: `EndpointPolicy` ed `EchoGate`
  (`jarvis/voice/italian.py:475-530`) risultano usati solo nei test;
  `synthesize_stream` (`jarvis/system/voice.py:496-513`) idem. Il VAD di
  sistema usa 0,7 s di silenzio fisso (`voice.py:155`) invece della policy
  0,42/0,95 s; il barge-in di sistema è sola energia, senza eco
  (`voice.py:206-227`).
- STT faster-whisper `small`, beam 1, `vad_filter`, ma nessuna trascrizione
  parziale, lock che serializza, caricamento pigro alla prima chiamata
  (`voice.py:229-291`): la prima frase paga il caricamento del modello.
- Latenze per stadio: solo `sintesi_frase` viene registrata davvero
  (`voice.py:509`); wake/trascrizione/primo audio/interruzione restano
  senza campioni nel percorso di sistema.
- Nessuna cache TTS né prefetch della frase successiva nel percorso server:
  ogni frase frequente (saluti, conferme) viene risintetizzata.

### 2. Router provider: quote e fallback

Punti forti già presenti (`jarvis/system/cloud.py`): catene per compito con
ordine privacy, Gemini/Cohere/Kilo opt-in, cooldown persistito con
Retry-After, budget giornalieri con avviso all'80%, privacy `sensitive`,
checkpoint/idempotenza e ripresa, fallback locale onesto con
`queue_suggested`. Da tenere.

Problemi:

- **Nessuno streaming cloud**: tutti i provider fanno POST completa senza
  `stream`, `max_tokens` né `temperature` (cloud.py:555-641). Risposte
  lunghe = latenza e quota bruciata; a voce è insostenibile.
- **Deadline enormi**: timeout HTTP 120 s, deadline per tentativo 90 s,
  soglia "lento" 45 s (cloud.py:777-783). La catena è sequenziale senza
  tetto totale né numero massimo di tentativi: nel caso peggiore si sommano
  molti tentativi da 90 s prima del degrado.
- **Le metriche non guidano la scelta**: latenza media storica e successi
  sono registrati (cloud.py:350-421) ma `chain_for` ordina solo per
  priorità manuale e catena statica (cloud.py:795-808). Un provider
  diventato lento resta primo finché non va in cooldown.
- **Modello per compito solo per Groq e Cloudflare** (cloud.py:531-566,
  643-652); gli altri usano lo stesso modello per chiacchiera e codice.
- Classificazione compito debole nel percorso di sistema:
  `router.classify` (jarvis/system/router.py:62-71) usa sottostringhe senza
  confini di parola ("test" dentro "testo", "foto", "guarda") e complessità
  = conteggio parole. Il classificatore migliore
  (`jarvis/brain/core_router.py`) serve solo l'orchestratore desktop:
  due cervelli, due criteri.
- Quota: controllo budget prima, registrazione dopo (corsa con richieste
  parallele); token contati solo se il provider li dichiara; nessuna
  riserva di quota scarsa per i compiti complessi; nessun pacing RPM
  (si scopre il limite dal 429); 403 = 24 h di cooldown anche se è un
  problema di autenticazione/permessi, non di quota.

### 3. Fughe tecniche in conversazione

- La risposta del provider entra **grezza** in thread, memoria, cache e
  valore restituito (`core.py:473-482`). Il filtro `<think>` esiste solo
  nel TTS CosyVoice desktop (`jarvis/voice/cosyvoice_stable.py:183-203`),
  non in chat cloud, UI, telefonia.
- Il risultato cloud contiene `attempted`, `fallback_errors` con nomi
  provider ed eccezioni grezze, `provider`, `model` (cloud.py, costruzione
  del risultato in `chat()`); `core.chat` restituisce l'intero dizionario
  più `budget`, `turn`, `injection_scan`, `context_stats`, snapshot e
  recall (core.py:481-493). La UI normalmente mostra solo `content`, ma il
  ripiego fa `JSON.stringify(r)` se manca il contenuto (ui.html:1092) e
  mette `e.message` nel meta (ui.html:1095): il payload tecnico può
  finire in chat.
- Telefonia: `reply = out.get("content") or out.get("error")`
  (`jarvis/system/telephony.py:423`): un errore grezzo può essere
  **pronunciato** al telefono.
- Realtime gateway: `detail: str(exc)` al client e provider/modello nel
  messaggio `done` (`jarvis/realtime_gateway.py:74-84`).
- API: molti `HTTPException(..., str(e))` (`jarvis/system/api.py` passim).
- UI voce: `speakSentence` toglie solo `*_`#` (ui.html:1112 circa):
  percorsi, nomi provider e blocchi think verrebbero letti ad alta voce.

### 4. Provenienza ambienti

La provenienza dei ricordi è curata (memory_engine, citazioni in
conversazione), ma **dove gira JARVIS non è dichiarato da nessuna parte**:
nessuna identità runtime esplicita (AWS/Oracle/PC/dev), le etichette
`source` mescolano luogo e meccanismo ("locale", "cloud", "router-locale",
"locale-degradato"), `aws_credit.py` presuppone AWS mentre i documenti
parlano anche di Oracle/GCP. Il modello non può rispondere onestamente a
"dove stai girando?" e i log di ambienti diversi si confondono. Dedurre
l'ambiente da hostname/IP sarebbe peggio: serve dichiarazione esplicita.

### 5. Contesto e intelligenza conversazionale

Buono: contesto economico con budget (3.000 token stimati di default,
conversation.py:422), riassunto incrementale, memorie mirate con
provenienza, guida di stile Lei/signore, cache fattuale con euristica
dichiarata (TTL 24 h, conversation.py:426-428). Limiti: la cache è per
thread/progetto (pochi hit tra thread), la chiave non include versione
persona, la risposta cache è quella grezza; persona+stile lunghi a ogni
turno su provider gratuiti; nessun tetto di output cloud (vedi sopra).

## Implementato in questa cartella (isolato, testato)

`jarvis_latency.py` — stdlib pura, nessuna rete/credenziale/pagamento:

1. **Sanitizzazione conversazionale** `sanitize_conversational`:
   blocchi think/reasoning (anche non chiusi), segreti, righe log/traceback,
   percorsi assoluti Windows/Unix, frasi su provider/quota/cooldown/modello
   usato; a voce via markdown e codice; «signore» al massimo una volta.
   Con `explicit_technical=True` (Andrea chiede i dettagli) provider e
   percorsi restano, think e segreti no. Se resta solo materiale interno,
   esce un messaggio umano onesto, mai il grezzo.
2. **Streaming sicuro**: `StreamingSanitizer` (tag think spezzati tra chunk
   non trapelano), `SentenceEmitter` (prima frase alla prima clausola
   lunga, decimali/abbreviazioni protetti, frasi interne scartate prima
   del TTS), `parse_sse_delta` (SSE OpenAI-compatibile, `reasoning_content`
   ignorato).
3. **Selezione per compito/latenza/quota**: `rank_candidates` con filtri
   duri (privacy, vision, cooldown, budget) e punteggio qualità/p95
   misurato contro deadline del canale/successo con shrinkage/margine
   quota; quota quasi finita risparmiata per i compiti complessi.
   `plan_attempts`: profili per compito+canale (a voce: primo token
   1,8-2,5 s, tentativo 6-8 s, max 140-220 token; codice testo: 60 s,
   1.500 token), tetto totale, hedging solo a voce, solo se dichiarato,
   con costo quota esplicito. `HealthTracker`: EWMA invece di media
   storica, circuit breaker con sonda half-open singola e backoff.
4. **VAD/barge-in deterministici**: `EndpointDetector` (soglia adattiva,
   conferma 2 frame anti-click, silenzio 0,42 s / 0,95 s se frase sospesa,
   rumori brevi scartati) e `BargeInGate` (duck a ~80 ms, accept a 300 ms
   solo se non è eco e sopra il rumore, reject eco).
5. **Cache**: `TTSCache` LRU a byte + `SentenceSpeechQueue` con prefetch
   della frase successiva e cancellazione per generazione al barge-in
   (audio sintetizzato durante l'interruzione scartato);
   `answer_cache_policy/key` con volatilità dichiarata e chiave senza
   provider (il failover non frammenta) ma con versione persona.
6. **Provenienza e payload**: `RuntimeIdentity.from_env` (solo dichiarazione
   esplicita `JARVIS_RUNTIME_ENV=aws|oracle|pc|dev|test`, regione/build
   validati, mai hostname/IP/percorsi; senza dichiarazione "unknown"
   onesto) e `public_payload` allowlist per API/UI/voce.
7. **Misura stadi** `StageTimer`: mediana/p95 da campioni veri, `None`
   senza campioni.

Test: `tests/test_jarvis_latency.py`, **27 test, tutti verdi**
(`python3 -m unittest discover -s tests`).

### Misure reali locali (`benchmark.py`, questa macchina)

| Misura | Mediana | p95 |
|---|---|---|
| Sanitizzazione di una risposta con think/provider/percorso | 0,085 ms | 0,137 ms |
| Piano tentativi su 10 candidati | 0,050 ms | 0,077 ms |
| VAD, 1.000 frame da 20 ms | 1,027 ms | 1,26 ms |
| Hit cache TTS | 0,002 ms | 0,002 ms |

Stream LLM **simulato e dichiarato** (chunk ~4 caratteri ogni 30 ms,
risposta di 212 caratteri): prima frase pronta per il TTS a **510 ms**,
risposta completa a 1.590 ms: **1.080 ms risparmiati** prima del primo
audio rispetto all'attesa completa attuale; costo CPU dell'emitter
1,5 ms totali. Il risparmio reale dipende dal provider: va misurato dal
vivo con le chiavi di Andrea, non promesso da qui.

## Patch di integrazione proposta (`integration.patch`, non applicata)

1. Nuovo modulo `jarvis/system/latency_router.py` (il file qui sopra).
2. `core.py`: sanitizzazione nel punto unico `_finish_turn` (copre locale,
   memoria, cache, cloud, degrado) + campo `public` allowlist; la UI deve
   leggere `public`.
3. `telephony.py`: mai `error` grezzo pronunciato; solo contenuto
   sanitizzato o messaggio umano.
4. `realtime_gateway.py`: dettaglio tecnico solo nel log server.

Passi successivi consigliati (in ordine, ognuno collaudabile):

1. **Streaming cloud vero in `chat_stream`**: provider OpenAI-compatibili
   con `stream=True`, `max_tokens`/`temperature` dal profilo, deadline
   primo token per canale, failover **solo prima del primo token utile**
   (dopo, si completa o si degrada dichiarandolo: niente doppia risposta),
   `SentenceEmitter` verso TTS, stessi intenti/cache/budget di `chat()`.
   Cloudflare/HF restano non-streaming finché non verificati.
2. **Router guidato dalle misure**: alimentare `Candidate` da
   `provider_metrics` (p95 da EWMA, non media totale), `plan_attempts` al
   posto della catena sequenziale senza tetto, pacing RPM per provider.
3. **Voce**: agganciare `EndpointDetector`/`BargeInGate` ai loop reali,
   pre-caricare STT/TTS all'avvio, cache+prefetch frasi, registrare tutti
   gli stadi in `StageTimer` ed esporli solo in telemetria.
4. **Provenienza**: impostare `JARVIS_RUNTIME_ENV` su ogni ambiente
   (AWS ora, Oracle/PC dopo) e includerla in log/status interni, mai in
   chat se non chiesto.
5. **Un solo classificatore** compito/complessità condiviso tra sistema e
   desktop, con confini di parola.

## Cosa resta da provare dal vivo (non dichiarato fatto)

- Latenza primo token/audio reale per provider con le chiavi gratuite di
  Andrea, su AWS e sul suo PC/microfono Sound Blaster.
- Che lo streaming SSE di ciascun provider free si comporti come atteso
  (formato, usage finale, errori a metà stream).
- Qualità voce e barge-in con casse accese nella sua stanza.
- Suite completa del repo dopo l'applicazione della patch.
