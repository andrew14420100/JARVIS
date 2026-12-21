#!/usr/bin/env bash
# JARVIS su Amazon AWS EC2 (Ubuntu 24.04) — installazione idempotente one-command.
# Uso (nella sessione SSH di Andrea, utente ubuntu):
#   curl -fsSL https://raw.githubusercontent.com/andrew14420100/JARVIS/jarvis-foundation/deploy/aws/install.sh | bash
# Oppure da clone locale: bash deploy/aws/install.sh
# Solo credito AWS gratuito: nessun servizio a pagamento aggiuntivo viene attivato.
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
APP_DIR="${JARVIS_DIR:-/opt/jarvis}"
BRANCH="${JARVIS_BRANCH:-jarvis-foundation}"
SUDO=""; [ "$(id -u)" -ne 0 ] && SUDO="sudo"

echo "== JARVIS AWS: pacchetti (Docker, git, ufw, fail2ban) =="
$SUDO apt-get update -qq
$SUDO apt-get install -y -qq docker.io docker-compose-v2 git ufw fail2ban curl openssl >/dev/null
$SUDO systemctl enable --now docker fail2ban
$SUDO usermod -aG docker "$USER" || true

echo "== Codice JARVIS ($BRANCH) =="
if [ ! -d "$APP_DIR/.git" ]; then
  $SUDO git clone --branch "$BRANCH" https://github.com/andrew14420100/JARVIS.git "$APP_DIR"
  $SUDO chown -R "$USER":"$USER" "$APP_DIR"
fi
cd "$APP_DIR"
git fetch origin "$BRANCH" -q && git checkout -q "$BRANCH" && git pull --ff-only -q || true

echo "== Configurazione .env (segreti solo su questo server) =="
if [ ! -f .env ]; then
  cp .env.example .env
  TOKEN="$(openssl rand -hex 24)"
  sed -i "s|^JARVIS_API_TOKEN=.*|JARVIS_API_TOKEN=$TOKEN|" .env
  echo "JARVIS_AWS_START_TS=$(date +%s)" >> .env
  echo "JARVIS_AWS_CREDIT_USD=100" >> .env
  chmod 600 .env
  echo "Token API generato e salvato in $APP_DIR/.env (serve per entrare nella PWA)."
fi

echo "== HTTPS (Caddy + Let's Encrypt) =="
PUBLIC_IP="${JARVIS_PUBLIC_IP:-}"
if [ -z "$PUBLIC_IP" ]; then
  IMDS_TOKEN="$(curl -fs -X PUT -H 'X-aws-ec2-metadata-token-ttl-seconds: 60' http://169.254.169.254/latest/api/token || true)"
  PUBLIC_IP="$(curl -fs -H "X-aws-ec2-metadata-token: $IMDS_TOKEN" http://169.254.169.254/latest/meta-data/public-ipv4 || curl -fs https://checkip.amazonaws.com || true)"
fi
DOMAIN="${JARVIS_DOMAIN:-${PUBLIC_IP//./-}.sslip.io}"
printf '%s {\n    reverse_proxy jarvis-core:8765\n}\n' "$DOMAIN" > deploy/Caddyfile
echo "Dominio HTTPS: https://$DOMAIN  (IP pubblico: $PUBLIC_IP)"

echo "== Firewall locale ufw (aprire le stesse porte nel Security Group AWS) =="
$SUDO ufw allow 22/tcp >/dev/null; $SUDO ufw allow 80/tcp >/dev/null; $SUDO ufw allow 443/tcp >/dev/null
$SUDO ufw allow 5060/udp >/dev/null; $SUDO ufw allow 10000:10100/udp >/dev/null
$SUDO ufw --force enable >/dev/null

# Telefonia Asterisk/Ehiweb: attiva solo con credenziali SIP presenti in .env
PROFILES="--profile tls"
if grep -qE '^SIP_USERNAME=.+' .env && grep -qE '^SIP_PASSWORD=.+' .env; then
  set -a; . ./.env; set +a
  LOCAL_NET="$(ip -o -f inet addr show scope global | awk '{print $4}' | head -1)"
  PUBLIC_IP="$PUBLIC_IP" LOCAL_NET="${LOCAL_NET:-172.31.0.0/16}" \
    envsubst '${SIP_USERNAME} ${SIP_PASSWORD} ${PUBLIC_IP} ${LOCAL_NET}' \
    < deploy/asterisk/pjsip-ehiweb.conf.template > deploy/asterisk/pjsip.conf
  chmod 600 deploy/asterisk/pjsip.conf
  PROFILES="$PROFILES --profile telephony"
  echo "Asterisk/Ehiweb: credenziali SIP trovate, centralino attivo."
else
  echo "Asterisk/Ehiweb: mancano SIP_USERNAME/SIP_PASSWORD in .env — centralino pronto ma non avviato."
  echo "  Inseriscili in $APP_DIR/.env e riesegui questo script."
fi

echo "== Avvio JARVIS H24 (core, worker interno, Caddy, backup automatici) =="
# shellcheck disable=SC2086
$SUDO docker compose $PROFILES up -d --build

echo "== Monitoraggio credito AWS (cron giornaliero + fermo protettivo) =="
$SUDO tee /etc/cron.d/jarvis-aws-credit >/dev/null <<CRON
17 6 * * * root cd $APP_DIR && python3 -m jarvis.system.aws_credit >> /var/log/jarvis-aws-credit.log 2>&1
CRON

echo "== Verifica salute =="
for i in $(seq 1 30); do
  if curl -fs http://127.0.0.1:8765/healthz >/dev/null 2>&1; then echo "healthz OK"; break; fi
  sleep 2; [ "$i" = 30 ] && { echo "healthz non risponde: $SUDO docker compose logs jarvis-core"; exit 1; }
done
echo
echo "JARVIS pronto: https://$DOMAIN"
echo "Token di accesso PWA: grep JARVIS_API_TOKEN $APP_DIR/.env"
echo "Chiavi gratuite provider AI (Groq/Cloudflare/OpenRouter): inseriscile in $APP_DIR/.env, poi riesegui questo script."
