# Autonomia JARVIS — planner dinamico, DAG, verifica semantica (terzo ciclo)

Un unico obiettivo in linguaggio naturale diventa un piano eseguibile
deciso dal provider LLM configurato — non da scenari precodificati.

## Flusso

1. **Pianificazione** (`jarvis/system/autonomy.py: DynamicPlanner`): il
   modello riceve schema JSON del piano (`PLAN_SCHEMA`), catalogo reale
   degli agenti (legacy + organigramma, con tool permessi), i 17 tool con
   parametri/rischio/conferme, contesto di memoria e apprendimenti.
   Decide suddivisione in sotto-incarichi, deleghe, dipendenze e
   parallelizzazione (nodi indipendenti = stessa ondata DAG), criteri di
   successo per nodo, rubric di verifica, autorizzazioni e strategia di
   recupero. I risultati di un nodo si citano negli argomenti dei
   dipendenti con `{{idNodo.campo}}`.
2. **Validazione** (`validate_plan`): schema + semantica — tool esistenti,
   permessi per agente, argomenti, DAG aciclico, placeholder solo verso
   dipendenze, `needs_authorization` forzata per i tool sensibili. Piano
   invalido → feedback di riparazione al modello (max 2 riparazioni).
3. **Esecuzione** (`orchestrator.py`): ondate DAG in parallelo (thread
   pool), checkpoint SQLite per nodo, lease/ripresa dopo riavvio,
   idempotenza dei create, permessi/autonomia/kill-switch/conferme del
   `ToolRegistry` invariati. Un nodo sensibile pausa la run in
   `awaiting_confirmation`: serve il sì esplicito di Andrea.
4. **Replanning**: fallimento di un tool o bocciatura semantica → nuovo
   piano di recupero LLM (id nuovi, strategia diversa); i nodi completati
   non si rieseguono mai, i falliti restano a verbale come `replanned`.
   Tetto: `max_replans` (default 2, anche dal piano).
5. **Verifica semantica** (`SemanticVerifier`): rubric + criteri per nodo.
   Controlli artefatti deterministici sempre (completato/verificato,
   risultato sostanzialmente non vuoto, letterali citati nei criteri
   presenti nell'artefatto); giudice LLM quando disponibile. Un risultato
   non vuoto ma sbagliato viene **bocciato** e la run fallisce (o ripianifica).
6. **Apprendimento** (`AgentMemory`, tabella `agent_learnings`):
   correzioni/preferenze/procedure/esiti di run con provenienza
   (fonte, run, storia modifiche). Consultabile, modificabile,
   eliminabile via API; entra nel contesto di pianificazione. In caso di
   conflitto con memoria/preferenze/sicurezza il piano dichiara
   `conflicts` e JARVIS contraddice Andrea con motivazione (Lei/signore).
7. **Eventi tempo reale** (`run_events`, `seq` monotono): `run.queued`,
   `run.planning`, `plan.created`, `node.assigned`, `delegation`,
   `run.parallel_wave`, `node.started/completed/failed`,
   `tool.started/finished`, `authorization.required`,
   `replan.requested/created/failed`, `verification.started/finished`,
   `conflict.raised`, `memory.learned`, `run.completed/failed/retry_wait`.

## Fallback deterministico

Solo quando **nessun provider LLM è disponibile**: regole dichiarate
(`deterministic_plan`) avvolte nello stesso formato piano, con
`planner: deterministico` e nota esplicita. Se l'LLM è disponibile ma il
piano resta invalido dopo le riparazioni, la run fallisce onestamente:
niente regole spacciate per ragionamento.

## Endpoint

- `GET  /api/system/orchestrator/plan-schema`
- `POST /api/system/orchestrator/plan` — piano a secco, nessuna esecuzione
- `GET  /api/system/orchestrator/runs/{id}/events?after_seq=N` — polling
- `GET  /api/system/orchestrator/runs/{id}/events/stream?after_seq=N` — SSE
  (replay + tempo reale, chiude a fine run o timeout)
- `GET/POST /api/system/agent-memory`, `GET/PATCH/DELETE
  /api/system/agent-memory/{id}` (delete con conferma `delete_memory`)

## Test

`tests/test_autonomy_planner.py`: validazione schema/DAG/permessi,
obiettivo generico con mock LLM (DAG parallelo, template, eventi seq),
replanning su tool fallito, bocciatura semantica di risultato sbagliato
non vuoto, memoria agenti CRUD/provenienza, conflitti dichiarati.
Provider reale gratuito Kilo solo opt-in:
`JARVIS_TEST_KILO=1 JARVIS_ENABLE_KILO_TRIAL=1 pytest -k kilo`
(obiettivo sintetico, sola pianificazione, nessun dato personale; i
modelli `:free` possono usare i prompt per addestramento).

## Limiti dichiarati

- La qualità del piano dipende dal provider: la validazione garantisce
  forma, permessi e sicurezza, non l'intelligenza della suddivisione.
- Il giudice LLM può sbagliare: per questo i controlli artefatti sono
  sempre attivi e la bocciatura di uno dei due basta a fermare la run.
- Parallelismo entro la singola run: ondate DAG con max 4 nodi
  contemporanei; le run indipendenti restano `run_parallel`.
- Nessun merge/deploy: commit locali sul branch di lavoro.
