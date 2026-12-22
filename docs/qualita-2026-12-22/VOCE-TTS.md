# JARVIS — Ricerca voce maschile italiana adulta

Data: 22 dicembre 2026. Obiettivo: voce maschile italiana adulta, profonda, elegante, calma, autorevole (registro «Lei/signore»), gratuita o senza pagamenti ricorrenti obbligatori, adatta a conversazione continua. **Nessuna scelta definitiva**: Andrea deve ascoltare i 5 campioni. Nessuna clonazione di persone reali. Repo/AWS/produzione non toccati.

## Frasi usate per tutti i campioni (`frasi.txt`)

1. **Saluto:** «Buongiorno, signore. Sono JARVIS, al suo servizio. Spero abbia riposato bene.»
2. **Briefing:** «Briefing del mattino: tre attività in agenda, due messaggi importanti e nessun problema critico rilevato. Posso procedere con la prima, quando desidera.»
3. **Ironia / risposta complessa:** «Certamente, signore: ho analizzato milleduecentoquarantasette possibilità. La migliore è sorprendentemente quella semplice, ma non si preoccupi: ho comunque preparato un piano di riserva, nel caso la semplicità la mettesse a disagio.»

## 5 campioni ascoltabili (`samples/`)

| # | File | Motore / voce | Impostazioni | Durata | Note oneste |
|---|---|---|---|---|---|
| 1 | `01-muse-steadfast-risonante.mp3` | Muse TTS, voce italiana maschile «Steadfast Flagstone» (catalogo: Resonant, Warm) | lingua `it`, velocità 94 | 32,4 s | Riferimento qualità/eleganza; non è un motore installabile su AWS, serve come metro di paragone |
| 2 | `02-muse-reassuring-profonda.mp3` | Muse TTS, «Reassuring Pitcher» (Deep, Warm) | lingua `it`, velocità 94 | 33,8 s | La più profonda/calda dei due riferimenti Muse |
| 3 | `03-piper-riccardo.mp3` | Piper locale, `it_IT-riccardo-x_low` | length-scale 1.08, pausa frase 0,4 s | 29,2 s, 16 kHz | Vero open source locale, velocissimo, ma x_low = qualità telefonica/meccanica |
| 4 | `04-piper-riccardo-profondo.mp3` | Piper Riccardo + pitch −12% (ffmpeg asetrate/atempo) | come sopra | 29,2 s | Variante più profonda/autorevole della stessa voce; possibile artefatto, da giudicare a orecchio |
| 5 | `05-kokoro-nicola.mp3` | Kokoro-82M ONNX int8 locale, `im_nicola` | velocità 0,92, lang `it` | 33,0 s, 24 kHz | Open source Apache-2.0, più naturale di Piper; italiano con sole 2 voci (Sara, Nicola) |

Verifica file: MP3 mono validi via ffprobe, hash SHA-256 in `metrics.json`.

### Latenze misurate su questa VM (1,5 CPU condivise — non è il PC di Andrea né AWS)

- **Piper Riccardo:** 29,2 s di audio in **3,3 s** (RTF ≈ 0,11); frase breve 3,6 s audio in **1,24 s** incluso avvio processo. Streaming a frasi: primo audio quasi immediato su hardware normale.
- **Kokoro Nicola int8:** caricamento modello 1,2 s; 33,0 s audio in **28,6 s** (RTF 0,87); saluto breve 3,6 s audio in **3,1 s**. Su questa VM è al limite del tempo reale: per conversazione serve sintesi a segmenti/frasi e/o CPU migliore (il PC di Andrea è molto più potente; su EC2 piccola va misurato).
- **Muse TTS (cloud):** intero campione generato in **12,4–13,5 s** (batch, non misura di streaming/primo audio).
- **Edge TTS:** generazione **fallita in questa VM**: websocket verso Microsoft in timeout attraverso il proxy (60 s), dopo aver corretto CA/proxy. Non è una prova che Edge non funzioni su AWS/PC: va riprovato fuori da questa rete. Per questo non c'è un campione Giuseppe/Diego, che sulla carta sono tra i più adatti gratuiti.

## Confronto 14 TTS reali

Legenda costo: **0** = gratuito/illimitato locale; **free tier** = quota gratuita con account; **pagamento** = oltre quota o piano.

### Open source / locali (gratuiti, illimitati, privati)

| TTS | Italiano maschile | Licenza | Streaming / latenza | Pregi per JARVIS | Limiti |
|---|---|---|---|---|---|
| **Piper** (Rhasspy/Open Home) | Riccardo (x_low), Giorgio/Ugo/Leonardo (community, qualità superiore da verificare), Paola/Serena/Aurora femminili | Engine attuale GPL-3.0 (`piper1-gpl`), voci con licenza singola (MIT/CC BY/CC BY-NC-SA a seconda della voce: controllare MODEL_CARD) | Locale CPU, anche Raspberry Pi; a frasi, RTF misurato 0,11 | 0 €, offline, velocissimo, ideale fallback 24/7 | Riccardo x_low meccanico; voci italiane buone da selezionare/verificare licenza |
| **Kokoro-82M** (hexgrad) | Nicola (`im_nicola`), Sara | **Apache-2.0** codice+pesi, uso commerciale ok | Segmento per segmento, niente streaming token; RTF misurato 0,87 su VM debole | 0 €, naturale per 82M, 24 kHz, ONNX/sherpa | Solo 2 voci italiane, prosodia a volte piatta, ironia limitata |
| **sherpa-onnx** (k2-fsa) | Esegue Piper/Kokoro/Matcha italiani | Apache-2.0 runtime; licenze dei modelli separate | Runtime ONNX CPU/mobile/WASM, TTS a segmenti | Stesso motore su server, PC, telefono, browser | Non è una voce: qualità = modello scelto |
| **Chatterbox Multilingual** (Resemble AI) | 23+ lingue incl. italiano; voce da riferimento o default | **MIT** codice+pesi; watermark Perth nell'audio | GPU consigliata; servizio hosted dichiara <200 ms, locale più lento | Espressività/emozione, possibile voce originale JARVIS da riferimento sintetico/consenziente | Progetto dichiarato retired/non mantenuto (2026); CPU lenta; non clonare persone |
| **CosyVoice 2/3** (Alibaba FunAudioLLM) | 9 lingue incl. italiano | Apache-2.0 codice e model card | Bi-streaming, primo pacchetto ~150 ms dichiarato | Streaming vero, istruzioni stile/emozione | 0,5B, GPU per fluidità; voce di riferimento da costruire legalmente |
| **Coqui XTTS v2** | 17 lingue incl. italiano, speaker integrati/clonazione | Codice MPL-2.0, **pesi CPML non commerciali** (anche output) | Streaming <200 ms dichiarato su GPU | Naturale, multilingua | Licenza blocca uso commerciale; azienda chiusa, fork community |
| **F5-TTS** | Base EN/ZH; fine-tune community italiano | Codice MIT, **pesi CC BY-NC** | Niente streaming nativo; RTF 0,04 solo su GPU L20 ottimizzata | Qualità alta con riferimento | Non commerciale, italiano non ufficiale, GPU |

### Gratuiti online / free tier commerciali

| TTS | Italiano maschile | Costo | Streaming / latenza | Pregi | Limiti |
|---|---|---|---|---|---|
| **Microsoft Edge TTS** (`edge-tts`) | **Giuseppe Multilingual**, **Diego** | 0 €, nessuna chiave | Online, chunk MP3; pitch/rate regolabili | Probabilmente miglior rapporto qualità/prezzo: Giuseppe naturale, Diego più classico; abbassare pitch/rate per effetto JARVIS | Non è API ufficiale stabile: Microsoft può cambiare/bloccare; termini d'uso da rispettare; in questa VM websocket bloccato dal proxy |
| **Azure AI Speech** | Giuseppe, Diego + voci HD | Free F0 **0,5M caratteri/mese** ricorrenti; poi ~15 $/1M neural, 22 $/1M HD | SSML completo (pitch, pause, enfasi), <300 ms dichiarato | Stesse voci Edge ma API ufficiale, SSML per eleganza/pause | Serve account Azure/carta anche per free tier; oltre quota paga |
| **Google Cloud TTS** | Chirp 3 HD / Neural2 / WaveNet it-IT maschili | Free mensile: 1M Chirp3 HD/Neural2, 4M Standard/WaveNet; poi 30 $/1M Chirp3 | Streaming/bidirezionale | Quota gratuita enorme, voci HD buone | Billing da abilitare (rischio addebiti oltre quota: mettere budget/alert e hard cap applicativo) |
| **Amazon Polly** | Giorgio e altre it-IT neural/generative | Standard 5M/mese sempre gratis; Neural 1M/mese solo primi 12 mesi; poi 16 $/1M neural | Streaming, SSML, speech marks | Già in ecosistema AWS di Andrea | Neural gratis scade dopo 12 mesi; espressività inferiore a Eleven/Cartesia |

### Commerciali premium (riferimento qualità, non gratuiti illimitati)

| TTS | Italiano | Costo | Latenza | Pregi | Limiti per il vincolo «gratuito» |
|---|---|---|---|---|---|
| **ElevenLabs** Flash v2.5 / Multilingual | Sì, ampia libreria voci maschili profonde | Free 10k crediti/mese non commerciale; Starter da ~6 $/mese | Flash ~75–100 ms modello dichiarato, websocket | Probabile top per eleganza/ironia/prosodia | Quota free piccola; commerciale a pagamento |
| **Cartesia Sonic 3.6** | Sì, 44 lingue | Free 20k crediti/mese non commerciale; Pro ~5 $/mese | <90 ms modello dichiarato, ~166–190 ms reali misurati da terzi | Velocissimo per conversazione | Free limitato/non commerciale |
| **OpenAI TTS** gpt-4o-mini-tts | Sì, voci ottimizzate inglese, istruzioni di tono | Nessun free tier; ~0,015 $/min; modelli TTS in dismissione gen 2027 secondo fonti 2026 | Streaming, ~0,5 s | Controllo tono via istruzioni («calmo, profondo, elegante») | Pagamento, accento italiano da verificare, roadmap incerta |

## Lettura pratica (senza scelta definitiva)

1. **Se il vincolo è 0 € illimitato e 24/7:** architettura a due livelli — **Kokoro Nicola** come voce principale locale/cloud CPU (Apache-2.0 pulita) + **Piper** come fallback istantaneo/offline. Prima però provare voci Piper italiane migliori di Riccardo x_low (Giorgio/Ugo/Leonardo) verificando licenza per voce: potrebbero superare Kokoro in profondità.
2. **Se accetta un free tier con account:** **Azure F0 Giuseppe/Diego con SSML** (pitch −5/−10%, rate −5%, pause) è il candidato più JARVIS-like gratuito; Edge TTS stesso timbro senza account ma senza garanzie. Google Chirp 3 HD è l'alternativa con quota più larga.
3. **Se la priorità assoluta è naturalezza/ironia:** ElevenLabs/Cartesia vincono, ma contraddicono «gratuito illimitato»: usarli solo come metro o con quota free per frasi speciali, mai come dipendenza unica.
4. **Voce originale JARVIS:** Chatterbox/CosyVoice (MIT/Apache) con riferimento **sintetico generato o registrato da persona consenziente** — mai clonare attori/doppiatori. Richiede GPU per latenza conversazionale: sul PC di Andrea (RTX 5070 Ti) è realistico, su EC2 piccola no.
5. **Regia vocale conta quanto il motore:** frasi brevi, pause prima delle battute ironiche, numeri scritti in lettere, «signore» con pausa, velocità 0,92–0,95, pitch leggermente abbassato. Streaming a frasi (prima frase subito, resto in parallelo) per nascondere latenza LLM+TTS.

## Metodo e riproducibilità

- Ambiente: venv Python 3.12 in `/tmp`, pacchetti `edge-tts`, `piper-tts`, `kokoro-onnx`, `soundfile`; ffmpeg per MP3/variante pitch.
- Piper: `python -m piper.download_voices it_IT-riccardo-x_low`, poi sintesi length-scale 1.08.
- Kokoro: modello `kokoro-v1.0.int8.onnx` + `voices-v1.0.bin` (release kokoro-onnx), voce `im_nicola`, speed 0.92, lang `it`.
- Muse: `/opt/hatch/bin/tts speak --language it --speed 94` con le due voci italiane maschili profonde del catalogo.
- Edge: tentativo Giuseppe/Diego fallito per timeout websocket via proxy VM (documentato sopra); da riprovare su PC/AWS prima di scartarlo.
- Nessun pagamento, nessun account creato, nessuna chiave usata, repo/AWS non toccati.

## Fonti / tutorial (consultate 22 dic 2026)

- Piper voci/licenze: https://tts.ai/voices/piper/ · https://huggingface.co/ruslanmv/hp-piper-voices · https://switzerland-hosting.com/use-cases/self-hosted-tts-api/
- Kokoro: https://www.assemblyai.com/blog/how-to-run-kokoro-tts-locally · https://www.assemblyai.com/blog/free-open-source-text-to-speech
- XTTS v2: https://coqui-tts.readthedocs.io/en/latest/_sources/models/xtts.md.txt · https://supavocal.com/models/coqui-tts
- Chatterbox: https://huggingface.co/ResembleAI/chatterbox/blob/main/README.md · https://dev.to/haroonch_rashid_72f1d7e31/chatterbox-free-open-source-ai-voice-cloning-in-23-languages-complete-guide-2bjm
- F5-TTS: https://duowave.live/models/f5-tts · https://money-lab.app/blog/can-you-use-f5-tts-commercially-licence-checkpoints-voice-cloning-2026
- CosyVoice: https://github.com/QwenAudio/CosyVoice · https://selfhostmap.com/apps/cosyvoice/
- sherpa-onnx: https://github.com/kadirnar/voice-agent-next/blob/HEAD/docs/providers/sherpa-onnx.md · https://ttsusecases.com/guides/on-device-tts/
- Edge TTS italiano: https://savemetools.com/audio/text-to-speech/italian/
- Azure: https://litmustools.com/review/azure-speech/ · https://bestaivoicegenerator.com/reviews/azure-speech
- Google: https://apio.sh/apis/google-text-to-speech · https://keenverdict.com/review/google-cloud-text-to-speech
- Polly: https://aws.amazon.com/polly/pricing/
- ElevenLabs: https://dev.to/taime_ai/elevenlabs-api-cost-model-guide-2026-flash-v25-vs-multilingual-v2-web-vs-api-credits--4igm
- Cartesia: https://www.cartesia.ai/learn/cartesia-sonic · https://invideo.io/blog/cartesia-sonic-ai-voice/
- OpenAI: https://apio.sh/apis/openai-tts · https://voiceagent-tts.com/guides/best-text-to-speech-api/

Prezzi/quote/latenze commerciali sono dichiarazioni dei vendor o di fonti secondarie 2026: riverificare sulle pagine ufficiali prima di qualsiasi account/pagamento (qui non è stato fatto nessuno dei due).
