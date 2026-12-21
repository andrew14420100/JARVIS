# Provider LLM gratuiti di JARVIS — rotazione quote

JARVIS cloud è gratuito e sempre attivo: nessun singolo provider free basta da
solo, quindi il router (`jarvis/system/cloud.py`) **ruota** tra più provider
free. Se uno finisce la quota, passa automaticamente al successivo; in coda c'è
il modello locale llama.cpp (server cloud CPU o PC di Andrea come acceleratore).

> **Verifica del 21/12/2026.** Limiti, modelli free e termini cambiano spesso:
> ricontrollare prima di fare affidamento su un numero qui sotto. Fonti in fondo.

## Regole fisse

- **Mai chiavi in chat o nel repo.** Le chiavi vanno solo nelle variabili
  d'ambiente del server (o nel file env locale non versionato). Andrea crea la
  chiave dal sito del provider e la incolla lì, mai in conversazione.
- **Ordine privacy:** prima i provider che dichiarano di non trattenere i dati
  (Groq, Cloudflare), poi gli altri; **Gemini free è ultimo e opt-in**
  (disattivato finché Andrea non imposta `JARVIS_ENABLE_GEMINI_FREE=1`).
- Nessun provider è obbligatorio: senza chiave viene semplicemente saltato.
  Con zero provider e nessun modello locale, JARVIS lo dice onestamente e
  suggerisce di accodare il compito (`queue_suggested=true`), non simula risposte.

## Tabella provider

| Provider (nome router) | Limiti free (dic 2026, da ricontrollare) | Privacy / uso dati | Chiave env | Modello default (env per cambiarlo) |
|---|---|---|---|---|
| Groq (`groq-free`) | Free tier senza carta; limiti RPM/RPD/TPM per modello | Dichiara zero data retention di default, niente addestramento sui dati | `GROQ_API_KEY` | reasoning/coding/planning/research: `openai/gpt-oss-120b`; fast/conversation: `openai/gpt-oss-20b` (`JARVIS_GROQ_MODEL` forza un modello unico) |
| Cloudflare Workers AI (`cloudflare-workers-ai`) | 10.000 Neurons/giorno gratis; oltre, sul piano Free le richieste falliscono fino al reset UTC | Dichiara di non usare i dati clienti per addestrare modelli | `CLOUDFLARE_ACCOUNT_ID` + `CLOUDFLARE_API_TOKEN` | Per compito (llama-3.1-8b, gpt-oss-20b, qwen2.5-coder-32b, llama-3.2-11b-vision); override `JARVIS_CLOUDFLARE_MODEL` |
| OVHcloud AI Endpoints (`ovhcloud-ai-endpoints`) | Tier gratuito con rate limit per endpoint | Provider europeo (Francia), dati in UE secondo le condizioni OVH | `OVH_API_KEY` (+ `OVH_BASE_URL` se l'endpoint cambia) | `Meta-Llama-3.3-70B-Instruct` (`JARVIS_OVH_MODEL`) |
| SambaNova (`sambanova-free`) | Free tier senza carta, rate limit per modello | Verificare ritenzione nei termini aggiornati | `SAMBANOVA_API_KEY` | `Meta-Llama-3.3-70B-Instruct` (`JARVIS_SAMBANOVA_MODEL`) |
| NVIDIA NIM (`nvidia-nim`) | Accesso gratuito build.nvidia.com, ~40 richieste/minuto | Dichiara di non usare prompt/output degli endpoint di prova per addestramento; verificare termini | `NVIDIA_API_KEY` | `meta/llama-3.3-70b-instruct` su `integrate.api.nvidia.com/v1` (`JARVIS_NVIDIA_MODEL`) |
| OpenRouter (`openrouter-free`) | Modelli `:free`: ~20 RPM, quota giornaliera ridotta (50/giorno senza crediti acquistati) | I prompt vanno al provider a monte: privacy variabile per modello | `OPENROUTER_API_KEY` | `meta-llama/llama-3.3-70b-instruct:free` (`JARVIS_OPENROUTER_MODEL`) — i modelli free ruotano: ricontrollare su openrouter.ai/models |
| Hugging Face (`huggingface-inference`) | Quota free dell'account, piccola; oltre quota errori/crediti | I prompt vanno al provider di inferenza scelto da HF | `HF_TOKEN` | `Qwen/Qwen3-8B` (`JARVIS_HF_MODEL`) |
| Cohere (`cohere-trial`) | **Solo chiave trial**: limiti bassi, termini non produttivi. Non è un free tier permanente | Verificare termini trial | `COHERE_API_KEY` | `command-a-03-2025` (`JARVIS_COHERE_MODEL`), endpoint compat `api.cohere.com/compatibility/v1` |
| Google Gemini (`gemini-free-optin`) ⚠️ opt-in | Free tier con quote RPM/RPD per modello, endpoint OpenAI-compat `generativelanguage.googleapis.com/v1beta/openai/` | **Sul free tier Google dichiara di usare prompt e risposte per migliorare i prodotti; per app rivolte a utenti EEA/UE richiede il tier a pagamento.** Perciò disattivato di default, ultimo in catena, mai per dati sensibili | `GEMINI_API_KEY` **e** `JARVIS_ENABLE_GEMINI_FREE=1` | `gemini-2.5-flash` (`JARVIS_GEMINI_MODEL`) |

Tutti i provider OpenAI-compatibili accettano anche override della base URL
(`GROQ_BASE_URL`, `SAMBANOVA_BASE_URL`, `NVIDIA_BASE_URL`, `OVH_BASE_URL`,
`COHERE_BASE_URL`, `GEMINI_BASE_URL`, `OPENROUTER_BASE_URL`) se il provider
cambia endpoint: si corregge da env, senza toccare il codice.

## Come creare le chiavi (passi minimi per Andrea)

Per ognuno: registrati col tuo account, crea la chiave API, incollala **solo**
nell'env del server. Mai in chat, mai nel repo, mai in screenshot.

1. **Groq** — console.groq.com → API Keys → Create API Key → `GROQ_API_KEY`.
2. **Cloudflare** — dash.cloudflare.com → Workers AI → usa Account ID e crea un
   API Token con permesso Workers AI → `CLOUDFLARE_ACCOUNT_ID`, `CLOUDFLARE_API_TOKEN`.
3. **OVHcloud** — pannello OVHcloud → AI Endpoints → crea token di accesso →
   `OVH_API_KEY` (verifica lì base URL e nome modello esatto).
4. **SambaNova** — cloud.sambanova.ai → API Keys → `SAMBANOVA_API_KEY`.
5. **NVIDIA** — build.nvidia.com → scegli un modello → Get API Key → `NVIDIA_API_KEY`.
6. **OpenRouter** — openrouter.ai → Keys → Create Key → `OPENROUTER_API_KEY`.
7. **Hugging Face** — huggingface.co/settings/tokens → token con permesso di
   inferenza → `HF_TOKEN`.
8. **Cohere** — dashboard.cohere.com → API Keys → chiave **trial** → `COHERE_API_KEY`.
9. **Gemini (solo se decidi consapevolmente)** — aistudio.google.com → Get API
   key → `GEMINI_API_KEY`, e in più imposta `JARVIS_ENABLE_GEMINI_FREE=1`
   sapendo che sul free tier Google può usare prompt/risposte per migliorare i
   prodotti (vedi tabella). Senza quel flag JARVIS lo ignora anche con la chiave.

## Catene per compito

`fast`, `conversation`, `reasoning`, `coding`, `planning`, `research`, `vision`
hanno ordini propri (definiti in `TASK_CHAINS` in `cloud.py`, esposti nello
status). Principio: Groq/Cloudflare davanti per privacy; la `vision` parte da
Cloudflare/NVIDIA perché i modelli Groq gpt-oss non vedono immagini; Gemini
sempre ultimo. I provider senza chiave o in cooldown vengono saltati.

## Quote esaurite: cooldown, budget, coda

- **Circuit breaker:** su HTTP **429/402/403** (quota/rate limit/crediti) il
  provider entra in **cooldown persistito** in SQLite (tabella
  `provider_cooldown`), rispettando l'header `Retry-After` se presente;
  altrimenti 15 minuti per 429, 24 ore per 402/403 (override:
  `JARVIS_PROVIDER_COOLDOWN_SECONDS`). Durante il cooldown viene saltato e il
  router ruota al successivo. Il cooldown sopravvive ai riavvii.
- **Budget giornaliero per provider**, configurabile via env:
  `JARVIS_BUDGET_<PROVIDER>_REQUESTS` e `JARVIS_BUDGET_<PROVIDER>_TOKENS`
  (provider in maiuscolo con `_`, es. `JARVIS_BUDGET_GROQ_FREE_REQUESTS=800`,
  `JARVIS_BUDGET_OPENROUTER_FREE_REQUESTS=45`). Raggiunto il budget, il provider
  viene saltato fino al reset giornaliero UTC. Lo status segnala un **avviso
  all'80%** del budget (`warnings`). Per Cloudflare resta il budget Neurons
  giornaliero (default 9.500 su 10.000 gratis).
- **Uso tracciato:** richieste/token/Neurons del giorno per provider in SQLite
  (`provider_usage`), visibili nello status cloud insieme a cooldown e budget.
- **Tutte le quote finite:** si prova il modello locale llama.cpp; se anche
  quello manca, risposta onesta `ok=false` con `queue_suggested=true` e
  `retry_after_seconds` (primo cooldown in scadenza): il compito va in coda e
  si riprova al reset, non viene perso né simulato.

## Provider esclusi (e perché)

- **Cerebras** — il tier gratuito richiede carta di credito (trial): escluso,
  JARVIS deve restare gratuito senza carta.
- **GitHub Models** — ritirato il 30/07/2026: non più disponibile.
- **Mistral API free** — esclusa per scelta (tier gratuito con condizioni/
  limiti non adatti a questo uso).
- **LiteLLM** — valutato e **non adottato** come dipendenza: è un proxy/router
  completo ma pesante (molte dipendenze, processo/servizio in più) per un
  server Oracle Always Free da 2 OCPU/12 GB, e duplicherebbe il router già
  presente. Qui è implementato l'equivalente leggero che serve davvero:
  catene per compito, rotazione su 429/402/403, cooldown con Retry-After,
  budget giornalieri e fallback locale, in un solo modulo senza dipendenze
  oltre a httpx. Se un domani servissero decine di provider o formati non
  OpenAI-compatibili, si rivaluta.

## Fonti (verifica 21/12/2026 — ricontrollare)

- awesome-free-llm-apis (GitHub): elenco community di API LLM gratuite e limiti.
- Documentazione ufficiale dei provider: Groq (console.groq.com/docs),
  Cloudflare Workers AI (developers.cloudflare.com/workers-ai), OVHcloud AI
  Endpoints, SambaNova Cloud, NVIDIA build.nvidia.com / NIM, OpenRouter
  (openrouter.ai/docs, modelli `:free`), Hugging Face Inference Providers,
  Cohere (docs.cohere.com, chiave trial), Google Gemini API
  (ai.google.dev: endpoint OpenAI-compatibile, termini free tier e nota EEA).
- Termini/limiti free cambiano senza preavviso: prima di aggiungere una chiave
  o alzare un budget, verificare la pagina del provider e aggiornare questa
  tabella con la nuova data.
