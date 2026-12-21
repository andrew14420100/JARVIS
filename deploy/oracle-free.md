# Deploy cloud gratuito — Oracle Cloud Always Free

Verificato dicembre 2026 (ricontrollare prima dell'attivazione): Ampere A1
Always Free circa 2 OCPU / 12 GB RAM equivalenti, 200 GB block storage,
10 TB outbound/mese. Istanze idle a lungo possono essere reclamate; Oracle può
modificare le allowance. Nessuna GPU: il cervello usa provider gratuiti in
rotazione, llama.cpp su CPU è solo fallback lento.

## Passi minimi di Andrea (una volta sola)
1. Crea account Oracle Cloud (carta richiesta per verifica, piano Always Free).
2. Crea istanza ARM Ubuntu 24.04 (shape VM.Standard.A1.Flex, 2 OCPU/12 GB),
   scarica la chiave SSH.
3. Security List della subnet: apri 80 e 443 (solo se usi dominio+Caddy).
4. SSH nell'istanza, poi:
   `sudo apt update && sudo apt install -y docker.io docker-compose-v2 git`
   `sudo usermod -aG docker $USER` (poi rientra in SSH)
5. `git clone https://github.com/andrew14420100/JARVIS.git && cd JARVIS`
   `git checkout jarvis-foundation` (finché non è su main)
6. `cp .env.example .env` e compila: token API generato sul server
   (`openssl rand -hex 32`) + chiavi gratuite provider (docs/PROVIDERS.md).
   Le chiavi restano solo in `.env` sul server.
7. `docker compose up -d --build` — verifica `docker compose ps` (healthy) e
   `curl http://127.0.0.1:8765/healthz`.
8. Dominio (consigliato): punta un record A all'IP, copia
   `deploy/Caddyfile.example` in `deploy/Caddyfile` col tuo dominio, poi
   `docker compose --profile tls up -d` per HTTPS automatico.
9. Sul telefono apri `https://tuo-dominio/api/system/ui`, aggiungi alla Home
   (PWA). Sul PC usa il client Windows .exe o la stessa PWA.

Backup memoria: `docker compose exec jarvis-core python -c "from jarvis.system.api import core; import json; print(json.dumps(core.memory.export()))" > backup.json`
