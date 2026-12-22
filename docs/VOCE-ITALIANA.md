# Voce italiana JARVIS — confronto reale e pipeline

Obiettivo: voce **maschile adulta, elegante, calma, autorevole, con ironia
asciutta**, originale (nessun clone di attori/doppiatori o di chiunque senza
consenso), gratuita o quasi, che giri sul server AWS 2 vCPU / 4 GB attivo
24/7 e/o sul PC Windows di Andrea (RTX 5070 Ti).

Campioni confrontabili (stesse 6 frasi) e misure: `~/workspace/jarvis-desktop/voci-confronto/`
(README + `risultati.json`), generati da `scripts/benchmark_voci.py`.
Pipeline: `jarvis/voice/italian.py` (stdlib pura) + test `tests/test_voce_italiana.py`.

> Onestà sulle misure: benchmark eseguito su questa macchina limitando il
> processo a 2 CPU (`taskset -c 0,1`), ma la CPU host è condivisa e diversa
> da quella AWS: i valori assoluti su AWS vanno riverificati, i rapporti tra
> motori (Piper ≪ Kokoro) sono il dato solido. La qualità percepita va
> giudicata ascoltando i campioni: qui sotto WER e caratteristiche, non
> un giudizio d'ascolto inventato.

## Confronto motori

| Motore | Italiano | Voce maschile originale | Licenza | RAM / CPU 2vCPU·4GB | Streaming | Qualità IT attesa |
|---|---|---|---|---|---|---|
| **Piper** (VITS ONNX) | Sì, voci dedicate | Riccardo (x_low, 16 kHz), **Giorgio** (high, community MLS), Paola/Serena (F) | Motore GPL-3 (fork OHF; originale MIT archiviato); voci: Paola CC0, Serena CC BY 4.0, Giorgio CC BY 4.0 (MLS), Riccardo dataset M-AILABS licenza non verificabile | **Ottimo**: modello 27–61 MB, RTF misurato 0,09–0,28 | Per frasi (chunk per frase dal motore) | Intelligibile, prosodia piatta/robotica; Riccardo ovattato |
| **Kokoro-82M** (ONNX int8/fp32) | Sì: `im_nicola` (M), `if_sara` (F) | Nicola, giovane-adulto | **Apache-2.0** (pesi+codice) | Buono int8: ~89 MB modello, RSS ~0,4 GB; RTF misurato >1 fp32, ~0,7 int8 a caldo su 2 CPU condivise → primo audio lento su AWS | Per frasi/clausole | Naturale per la taglia, accento pulito; poca espressività/ironia |
| **XTTS v2** (Coqui) | Sì (17 lingue) | Solo clone da riferimento o preset studio | **CPML non commerciale**, Coqui chiusa nel 2024: nessuna licenza commerciale acquistabile nota | No: ~2,1 GB pesi, 4–6 GB VRAM pratici; CPU molto lenta | Chunk sì | Alta, ma è un clonatore: senza riferimento autorizzato non è la strada |
| **Chatterbox Multilingual V3** (Resemble) | Sì (23 lingue, incl. IT) | Clone da clip 5–10 s (serve voce propria/autorizzata) | **MIT** codice+pesi; progetto **ritirato ago 2026**, niente supporto; watermark PerTh nell'audio | No su AWS: 500M + PyTorch, CPU lenta; Nano 110M è solo inglese. Sul PC con GPU sì | Non nativo dichiarato | Alta, espressiva; rischio manutenzione zero |
| **Fish Speech / Fish Audio** | Sì (S1 13 lingue, S2 80+) | Clone/preset cloud | Pesi S2-Pro **Research License non commerciale**; S1-mini CC BY-NC-SA; codice Community License (commerciale <500k $ ricavi, mai come servizio TTS ospitato) | No locale AWS: S1-mini 0,5B / S2 4B con PyTorch, CPU non realtime | API sì | Molto alta (cloud S2.1/S3 Pro), ma pesi locali non commerciali |
| **Qwen3-TTS** 0.6B/1.7B | Sì (10 lingue, incl. IT) | **VoiceDesign 1.7B**: voce originale da descrizione testuale; CustomVoice 9 timbri preset | **Apache-2.0** | 0.6B su AWS: borderline (PyTorch, RAM ~2–3 GB, CPU lenta); 1.7B no. Sul PC RTX: ideale | Sì, dual-track, 97 ms primo pacchetto **dichiarati su GPU** | Molto alta; WER italiano dichiarato tra i migliori (0,948 1.7B-12Hz) |
| **ElevenLabs** (cloud) | Sì (Flash 32 lingue, v3/v4 70–90+) | Voice Design + libreria (occhio ai diritti delle voci community) | Proprietaria; **Free 10.000 crediti/mese ≈10 min, non commerciale, attribuzione**; Starter 6 $/mese commerciale | Zero locale; latenza Flash ~75–100 ms dichiarati + rete | Sì (HTTP chunked/WebSocket) | Riferimento di qualità/espressività, ma quota gratuita irrisoria per un assistente 24/7 |
| **Edge TTS** (già in repo) | Sì: Giuseppe/Diego/Elsa/Isabella | Giuseppe Multilingual (M adulto) | **Endpoint Microsoft non ufficiale**: nessuna garanzia, nessun diritto commerciale esplicito; la licenza GPL copre solo il wrapper | Zero locale | Sì (chunk MP3) | Molto naturale (stesse voci Azure), ma può rompersi/essere bloccato senza preavviso |
| **Azure Speech F0** (ufficiale) | Sì, stesse voci neurali IT | Giuseppe/Diego neurali | Ufficiale Microsoft | Zero locale | Sì | Come Edge ma difendibile: **500.000 caratteri neurali gratis/mese**, poi 15 $/1M |
| **Google Cloud TTS** | Sì (Neural2/Chirp 3 HD IT) | Voci IT maschili Neural2/Chirp | Ufficiale, serve billing attivo | Zero locale | Sì | **4M caratteri Standard/WaveNet + 1M Neural2/Chirp gratis/mese**, poi 4–30 $/1M |
| **AWS Polly** | Sì (Giorgio/Bianca IT) | Giorgio neurale | Ufficiale, già su AWS | Zero locale | Sì | 5M Standard gratis/mese senza scadenza dichiarata; **1M Neural gratis/mese solo primi 12 mesi**, poi 16 $/1M |

Fonti principali (verificate dic 2026): documentazione/model card dei
progetti (OHF-Voice/piper1-gpl COMMERCIAL_USE, hexgrad/Kokoro-82M,
QwenLM/Qwen3-TTS, resemble-ai/chatterbox, fishaudio/fish-speech,
coqui/XTTS-v2), pagine prezzi ElevenLabs/Azure/Google/Polly. Le quote
gratuite cambiano: riverificare prima di basarci la produzione.

## Raccomandazione per JARVIS

1. **Server AWS 24/7 (voce sempre disponibile, zero costi)**: **Piper
   Giorgio** come voce maschile principale (high, CC BY: attribuzione da
   mettere nei crediti), Riccardo x_low solo come ripiego leggerissimo,
   Paola/Serena se Andrea preferisce una voce femminile più pulita.
   Streaming per frasi + normalizzazione italiana = primo audio rapido.
2. **Qualità superiore senza pagare**: **Azure Speech F0** (500k
   caratteri/mese ≈ 8 ore di parlato: per un assistente personale è
   tantissimo) con Giuseppe neurale, oppure Google Chirp 3 HD (1M/mese).
   Edge TTS resta solo fallback personale non garantito: nel benchmark di
   questa macchina l'endpoint ha rifiutato la connessione TLS, a conferma
   della fragilità.
3. **Voce "vera" di JARVIS sul PC**: **Qwen3-TTS 1.7B VoiceDesign** sulla
   RTX 5070 Ti, descrivendo la voce originale ("uomo adulto, elegante,
   calmo, autorevole, ironia asciutta, italiano neutro") e fissando il
   timbro generato come identità. Apache-2.0, nessun clone. In alternativa
   Chatterbox con una clip registrata da Andrea stesso o da un doppiatore
   consenziente (MIT, ma progetto ritirato e watermark).
4. **Da evitare come base**: XTTS (licenza non commerciale senza venditore),
   Fish locale (pesi non commerciali), ElevenLabs Free (10 min/mese non
   commerciali: ok solo per provare timbri), clone di voci famose in
   qualsiasi motore.

Kokoro `im_nicola` è la via di mezzo Apache-2.0 più pulita legalmente e
suona più naturale di Piper, ma su 2 CPU condivise il RTF misurato è
~0,7 (int8) / >1 (fp32): su AWS il primo audio arriverebbe dopo secondi.
Sul PC (CPU forte/GPU) o con clausole corte può diventare la voce
principale; su AWS va provato dal vivo prima di promuoverlo.

## Misure reali (benchmark 22 dic 2026, 2 CPU)

Stesse 6 frasi per tutti (saluto, numeri/date/valute, ironia, frase
lunga, domanda con nomi tecnici, presentazione "Sono Jarvis"), testo
normalizzato dalla pipeline, volume normalizzato. Primo audio = sintesi
della prima clausola della frase lunga, 5 prove a caldo. WER =
trascrizione faster-whisper base int8 italiano dei campioni (ipotesi
normalizzata: Whisper scrive le cifre, il riferimento è in parole).
RSS = picco del processo benchmark (cumulativo tra motori nello stesso
processo: il delta del primo motore, Piper Riccardo +94 MB, è il dato
pulito; Kokoro int8 da solo ~0,39 GB misurati a parte).

| Motore | Caricamento | Primo audio mediana / p95 | RTF medio | WER medio |
|---|---|---|---|---|
| Piper Riccardo x_low (M, 16 kHz) | 0,97 s | 417 / 490 ms | 0,094 | 0,280 |
| Piper Giorgio high (M) | 0,80 s | 661 / 923 ms | 0,130 | 0,237 |
| Piper Paola medium (F) | 0,52 s | 610 / 676 ms | 0,132 | 0,248 |
| Piper Serena medium (F) | 0,74 s | 634 / 829 ms | 0,146 | 0,115 |
| Kokoro im_nicola fp32 (M) | 2,64 s | 5.014 / 5.771 ms | 0,975 | 0,097 |
| Kokoro im_nicola int8 (M) | 0,69 s | 3.811 / 4.129 ms | 0,812 | **0,042** |
| Kokoro if_sara fp32 (F) | 2,35 s | 4.405 / 5.129 ms | 1,048 | 0,072 |
| Edge Giuseppe (cloud) | — | **bloccato**: endpoint rifiuta TLS da questa macchina | — | — |

Trascrizione (stadio STT, faster-whisper base int8, 2 thread, 42 frasi):
mediana **1.109 ms**, p95 **1.291 ms** per frase (~6 s di audio),
caricamento modello 1,8 s, RSS picco processo 716 MB.

Lettura dei numeri:

- **Piper è l'unico motore locale con primo audio sotto il secondo** su
  2 CPU: è la voce giusta per il server AWS 24/7. Tra i maschili Giorgio
  (high) è più presente di Riccardo (x_low, WER peggiore, 16 kHz
  ovattato); Serena è la Piper più intelligibile in assoluto.
- **Kokoro Nicola int8 è il più intelligibile** (WER 0,042, "Jarvis"
  trascritto perfetto) e il più naturale, ma il primo audio a ~3,8 s su
  2 CPU condivise è troppo per una conversazione fluida su AWS: va sul
  PC o va riverificato su CPU AWS vera con clausole più corte.
- La normalizzazione funziona: date/ore/valute vengono trascritte
  correttamente da Kokoro e Serena (WER 0,000–0,067 sulla frase
  numeri/date); Giorgio inciampa su "Giarvis" ("di Arvisio") e su
  "quattro euro" ("4,999 centesimi"): se si sceglie Giorgio, la frase di
  presentazione va ascoltata e magari riformulata.

## Pipeline implementata

`jarvis/voice/italian.py` (solo stdlib, gira su AWS senza dipendenze):

- **Normalizzazione italiana** `normalize_for_speech_it`: date
  (`22/12/2026` → "ventidue dicembre duemilaventisei", `1/1` → "primo
  gennaio"), ore (`21:45` → "ventuno e quarantacinque"), valute (`4,99 €`
  → "quattro euro e novantanove centesimi"), percentuali, decimali con
  virgola, migliaia col punto, ordinali (`1°` → "primo"), gradi, sigle
  (km/h, GB, CPU), abbreviazioni (Sig., Dott., es.), numeri lunghi cifra
  per cifra, markdown/link/email/emoji rimossi, pronunce tecniche
  (Jarvis→Giarvis, WhatsApp→Uotsapp, iPhone→Aifon). Applicata in Piper
  (server/telefonia), Kokoro desktop ed Edge cloud.
- **Streaming per frasi** `split_for_streaming`: prima clausola corta per
  il primo audio, pause prosodiche esplicite inserite come silenzio PCM
  (virgola 140 ms, punto e virgola 220, punto 320, domanda 360) in
  `synthesize_stream` (server) e nel `_speak` telefonico a 8 kHz.
- **Volume** `apply_volume_pcm16`: RMS costante + limiter sul picco +
  fade anti-click, così cambiare motore non cambia il volume percepito.
  `duck_pcm16` abbassa JARVIS di 12 dB mentre si verifica un barge-in.
- **Sessione wake continua** `WakeSession`: "Jarvis" una volta → sessione
  attiva → dopo la risposta finestra follow-up (default 12 s, da
  `listener_followup_silence_seconds`) in cui si parla **senza ripetere
  la wake word**; stop esplicito ("Jarvis stop", "vai in standby", anche
  forme naturali via `is_stop_phrase`) o scadenza → standby. Agganciata
  al `remote_listener`; i loop desktop avevano già il follow-up, questa è
  la macchina a stati canonica testata.
- **Fine frase VAD** `EndpointPolicy`: silenzio 0,42 s per chiudere il
  turno, 0,95 s se l'ultima parola è sospesa ("…e", "…perché", "…di"),
  minimo 0,25 s di parlato, massimo 45 s. Si affianca al VAD a energia
  adattivo esistente (`EnergyVAD`, full-duplex con pre-roll).
- **Eco/rumore** `EchoGate`: barge-in accettato solo se correlazione con
  il riferimento TTS < 0,82 (eco casse respinta), livello sopra il rumore
  di fondo stimato e durata ≥0,30 s; sotto durata minima si fa ducking e
  si verifica, senza tagliare subito (niente falsi stop da tosse/porte).
  L'eco-cancellazione vera resta quella del browser (WebRTC) / del
  sistema operativo: qui c'è la guardia logica, non un AEC DSP.
- **Bidirezionale**: microfono full-duplex persistente esistente
  (`FullDuplexMicrophone`) + barge-in naturale in sessione senza wake
  word (`wake_stable`), telefonia AudioSocket 8 kHz con barge-in.
- **Latenze per stadio** `StageLatencies`: wake / trascrizione / primo
  audio / interruzione / sintesi frase, con **mediana e p95** da campioni
  veri (senza campioni: `None`, mai numeri inventati). Esposte in
  `voice_capabilities()`.

### Latenze misurate / non misurate (onestà)

- **Primo audio** (sintesi prima clausola): misurato nel benchmark per
  motore, mediana/p95 su 5 prove a caldo.
- **Trascrizione**: misurato nel benchmark (faster-whisper base int8,
  2 thread, frasi campione): mediana/p95 in `risultati.json`. In
  produzione STT è `small`: più lento e più accurato, da misurare su AWS.
- **Wake**: non misurato qui (niente microfono/modello openWakeWord in
  questa macchina). Il percorso è: frame 80 ms → score → callback;
  va misurato sul PC di Andrea col suo microfono Sound Blaster.
- **Interruzione**: per progetto ≥0,30 s di voce verificata prima dello
  stop (anti-eco), più il frame audio; il ducking copre l'attesa. Da
  misurare dal vivo con casse accese: è il numero che dipende dalla
  stanza, non dal codice.

## Limiti onesti

- Nessun motore locale gratuito su 2 vCPU dà oggi l'espressività di
  ElevenLabs/Qwen su GPU: Piper è intelligibile ma piatto, Kokoro
  naturale ma lento su AWS. L'ironia la fa il testo e la pausa, non il
  timbro.
- Giorgio (Piper) è una voce community da Multilingual LibriSpeech:
  qualità high ma dataset da audiolibri, licenza CC BY da attribuire;
  Riccardo ha licenza dataset non verificabile: non usarlo in un prodotto
  commerciale senza chiarimento.
- Le quote cloud gratuite richiedono account/billing (Google/Azure/AWS)
  e possono cambiare; oltre quota si paga in automatico: servono tetti
  di spesa impostati da Andrea.
- Qwen3-TTS VoiceDesign va provato sulla RTX: tempi reali, stabilità del
  timbro tra frasi e pronuncia italiana sono da verificare ascoltando.
- WER del benchmark = intelligibilità per Whisper base, non qualità
  percepita: l'ultima parola è l'ascolto di Andrea sui campioni.
