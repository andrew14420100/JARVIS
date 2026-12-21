#!/usr/bin/env bash
# Avvio VM: Docker + JARVIS H24 (restart unless-stopped, healthcheck compose).
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq && apt-get install -y -qq docker.io docker-compose-v2 git fail2ban >/dev/null
systemctl enable --now docker fail2ban
if [ ! -d /opt/jarvis/.git ]; then
  git clone https://github.com/andrew14420100/JARVIS.git /opt/jarvis
  cd /opt/jarvis && git checkout jarvis-foundation
fi
cd /opt/jarvis && git pull --ff-only || true
if [ ! -f .env ]; then
  cp .env.example .env
  sed -i "s|^JARVIS_API_TOKEN=.*|JARVIS_API_TOKEN=$(openssl rand -hex 32)|" .env
  echo "JARVIS_GCP_TRIAL_START_TS=$(date +%s)" >> .env
  chmod 600 .env
fi
IP="$(curl -fs -H 'Metadata-Flavor: Google' http://metadata.google.internal/computeMetadata/v1/instance/network-interfaces/0/access-configs/0/external-ip || true)"
DOMAIN="${JARVIS_DOMAIN:-${IP//./-}.sslip.io}"
printf '%s {\n    reverse_proxy jarvis-core:8765\n}\n' "$DOMAIN" > deploy/Caddyfile
docker compose --profile tls up -d --build
# Telefonia solo dopo credenziali SIP in .env: docker compose --profile tls --profile telephony up -d
