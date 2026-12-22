# Collaudo autonomia JARVIS — report (22 dicembre 2026)

Tutto locale in `~/workspace/jarvis-quality/`. Nessun AWS, merge,
pagamento o credenziale toccati. La fix in `autonomy-test/src/cart.py`
è volutamente **non committata**: `git diff` la mostra, `git checkout
src/cart.py` + rimozione di `runs/` rendono la prova rieseguibile.

## Legenda classificazione (mai mescolata)
- **reale** — processi, test, patch, thread e misure realmente avvenuti.
- **registrato** — stato persistito riletto (memoria) e artefatti dai log.
- **simulato** — crash iniettato, turni utente scriptati, audio a toni.
  Il simulato non è mai presentato come reale.

## 1. Autonomia su problema reale (`autonomy-test/`)
Repo git locale; `src/cart.py` con 3 bug rispetto alla specifica,
4 test unittest. Ruoli **processi separati deterministici** (planner,
coder, verifier via subprocess, PID distinti in `events.jsonl`) —
non agenti LLM: si prova la meccanica, non l'intelligenza di JARVIS.

| Passo | Esito reale |
|---|---|
| Verifier iniziale | exit 1 — 3 fallimenti: coupon 136,40≠134,20; spedizione 65,99≠61,00; arrotondamento 18,10≠18,11 |
| Piano iter. 1 (dinamico dai fallimenti) | `COUPON_ORDER`, rinviati `SHIPPING_BOUNDARY`, `ROUNDING_HALF_UP` (scoping deliberato, dichiarato) |
| Coder iter. 1 + verifier | patch applicata; ancora 2 fallimenti → correzione parziale rilevata |
| Crash dopo checkpoint | **simulato**, exit 75; checkpoint atomico in `runs/memory.json` |
| Ripresa `--resume` | **registrato**: memoria recuperata (obiettivo + 4 passi fatti); contatori esecuzioni tutti =1 → nessun passo rifatto |
| Piano iter. 2 (ripianificazione) | `SHIPPING_BOUNDARY` + `ROUNDING_HALF_UP` dai fallimenti residui |
| Verifier finale + verifica indipendente | **4/4 test OK**, exit 0; diff in `fix.diff` |

Eventi: 18 righe in `events.jsonl`, ognuna con ruolo, PID, durata e
classificazione (16 reale, 1 registrato, 1 simulato).

## 2. Conversazione 15 turni + interruzione (`collaudo_conversazione.py`)
Turni utente **simulati** (scriptati), risposte da motore locale a
regole con memoria di conversazione e strumenti file reali (legge
`final_report.json`, scrive/rilegge `promemoria.txt`, ricorda
appellativo/stile/progetto, calcola, riporta la latenza misurata).

- Interruzione turno 11 sul riassunto lungo del turno 10: meccanismo
  **reale** (thread di riproduzione fermato da evento) — assistente
  fermato dopo 0,34 s di riproduzione, **latenza di stop 0,07 ms**.
- Latenza elaborazione (15 turni, `latenze.csv`): media 0,098 ms,
  mediana 0,009 ms, max 0,36 ms. È la latenza del motore a regole,
  **non** la latenza voce/LLM di JARVIS.
- Audio `conversazione_15_turni.wav` (27,6 s, stereo): toni generati,
  utente 520 Hz canale sinistro, assistente 260 Hz destro;
  interruzione **udibile** con 0,180 s di sovrapposizione verificata
  (3.967 frame con entrambi i canali attivi). Non è voce naturale:
  nessun TTS offline disponibile sulla macchina (niente espeak/flite).

## 3. Video
`collaudo_autonomia.mp4` (32,2 s, 1280×720, H.264+AAC): 7 slide
generate dai numeri reali dei log + audio della conversazione.
È un artefatto **registrato/generato**, non uno screen capture live.
Frame campione verificato visivamente (leggibile, nero/oro).

## Cosa NON è provato
Intelligenza conversazionale di JARVIS, voce italiana naturale,
microfono Sound Blaster, uso da telefono a PC spento, provider LLM,
parità con MARK. I ruoli sono script deterministici e i turni sono
scriptati: questo collaudo valida orchestrazione → delega → verifica
→ correzione → ripresa con memoria, e il meccanismo di interruzione
con latenze misurate. Il resto richiede la prova vera su JARVIS.

## File
- `autonomy-test/` — repo (README, orchestrator, agents/, src/, tests/, runs/)
- `collaudo/REPORT.md` — questo report
- `collaudo/collaudo_autonomia.mp4`, `conversazione_15_turni.wav`
- `collaudo/collaudo_conversazione.py`, `genera_video.py`
- `collaudo/events.jsonl`, `final_report.json`, `memory.json`, `fix.diff`
- `collaudo/conversazione_15_turni.json`, `latenze.csv`, transcript `.txt`
