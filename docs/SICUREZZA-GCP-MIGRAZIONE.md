# Analisi sicurezza pre-deploy GCP (21 dicembre 2026)

Autorizzazione Andrea: analisi/modifica/collaudo/commit, ambiente isolato,
nessun componente sospetto eseguito senza verifica.

## Verifiche statiche
- Nessun `curl|sh`, `eval/exec` su input, `pickle.load`, `yaml.load` insicuro,
  `chmod 777` o CORS `*` in `jarvis/system`, deploy, script, workflow.
- Dipendenze cloud minime e pinnate per range maggiore (FastAPI, Uvicorn,
  httpx, psutil, Pydantic, NumPy). `OpenJarvis @ git main` solo in
  requirements-cognitive opzionale locale: **non** installato sul cloud.
- Workflow: permessi `contents: read`; scrittura solo job release su tag.
  Action ufficiali v3-v5, nessun segreto nel repo.
- Azioni Windows/PowerShell/processi: guardate da permessi + conferme monouso;
  su server Linux restituiscono errori strutturati, mai successi finti.
- Container: utente non-root, core solo su 127.0.0.1 dietro Caddy HTTPS,
  Asterisk host-network solo profilo telephony, password SIP solo `.env` 600.
- Rischi residui dichiarati: SIP Ehiweb UDP senza TLS/SRTP dichiarato
  (allowlist+PIN+fail2ban), token PWA in localStorage, DB non cifrato at-rest,
  bundle migrazione senza segreti (reinserimento manuale sul destinazione).

## GCP temporaneo / anti-spesa
Vedi deploy/gcp/README.md: e2-medium Milano ~35 $/mese stimati, alert
10/50/100/200/250/290 $, fermo protettivo, mai upgrade a pagamento.
Migrazione Oracle: bundle SHA-256 verificato, test ripristino in ambiente
pulito, rollback pre-backup (tests/test_gcp_migration.py).
