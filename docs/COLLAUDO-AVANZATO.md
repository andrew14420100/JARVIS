# Collaudo avanzato JARVIS — scenari 1-6

Generato da `scripts/demo_avanzata.py` (esecuzione reale, sandbox /tmp,
niente AWS/pagamenti/credenziali/commit). Log dettagliati fuori repo in
`preview/DEMO-AVANZATA.md` + `preview/demo-avanzata-log.json`.

Ultima esecuzione: 2026-12-21T23:29:33+0000 — esito: tutti ok.

| # | Scenario | Esito | Durata |
|---|---|---|---|
| 1 | Analisi codice reale, problema, patch sandbox, test prima/dopo | ✅ ok | 1.4s |
| 2 | Obiettivo complesso multi-agente DAG con handoff e verifica incrociata | ✅ ok | 0.4s |
| 3 | Correzione utente generalizzata su due contesti | ✅ ok | 0.14s |
| 4 | SIGKILL a metà incarico e ripresa da checkpoint senza duplicati | ✅ ok | 3.32s |
| 5 | Conversazione naturale imprevista (Kilo opt-in / emergenza locale) | ✅ ok | 51.32s |
| 6 | GitHub API pubblica reale via adapter; altri adapter mock dichiarati | ✅ ok | 2.12s |

Note oneste:
- Scenario 1: la patch è dimostrata solo in sandbox /tmp, non applicata al repo.
- Scenario 4: lease 2s nel processo figlio per collaudo (default 180s).
- Scenario 5: Kilo è opt-in dichiarato con prompt sintetici; in caso di
  irraggiungibilità subentra il modello emergenza locale in trial/, dichiarato.
- Scenario 6: GitHub è API pubblica reale senza token; gli altri adapter
  sono provati solo con mock dichiarato (MockTransport), separatamente.
