#!/usr/bin/env bash
# Deploy temporaneo JARVIS su GCP Free Trial. Idempotente, nessuna spesa oltre
# il credito gratuito: crea SOLO VM e2-medium + firewall minimo.
set -euo pipefail
PROJECT="${PROJECT:-$(gcloud config get-value project)}"
ZONE="${ZONE:-europe-west8-a}"; VM="${VM:-jarvis-trial}"
MACHINE="${MACHINE:-e2-medium}"; DISK_GB="${DISK_GB:-30}"
MY_IP="$(curl -fs https://api.ipify.org)"
echo "Progetto=$PROJECT zona=$ZONE VM=$VM macchina=$MACHINE (stima ~35 USD/mese, trial 300 USD/90gg)"
read -r -p "Confermi creazione risorse SOLO entro Free Trial? [si/no] " ok
[ "$ok" = "si" ] || { echo "Annullato."; exit 1; }
gcloud services enable compute.googleapis.com --project "$PROJECT"
for rule in "jarvis-web tcp:80,tcp:443 0.0.0.0/0" "jarvis-sip udp:5060,udp:10000-10100 0.0.0.0/0" "jarvis-ssh tcp:22 ${MY_IP}/32"; do
  set -- $rule
  gcloud compute firewall-rules describe "$1" --project "$PROJECT" >/dev/null 2>&1 || \
    gcloud compute firewall-rules create "$1" --project "$PROJECT" --allow "$2" \
      --source-ranges "$3" --target-tags jarvis
done
if ! gcloud compute instances describe "$VM" --zone "$ZONE" --project "$PROJECT" >/dev/null 2>&1; then
  gcloud compute instances create "$VM" --project "$PROJECT" --zone "$ZONE" \
    --machine-type "$MACHINE" --image-family ubuntu-2404-lts-amd64 \
    --image-project ubuntu-os-cloud --boot-disk-size "${DISK_GB}GB" \
    --boot-disk-type pd-balanced --tags jarvis \
    --metadata-from-file startup-script=deploy/gcp/startup.sh
fi
IP="$(gcloud compute instances describe "$VM" --zone "$ZONE" --project "$PROJECT" \
  --format='value(networkInterfaces[0].accessConfigs[0].natIP)')"
echo "VM pronta. IP=$IP  HTTPS temporaneo: https://${IP//./-}.sslip.io (o dominio proprio)"
echo "SSH: gcloud compute ssh $VM --zone $ZONE  poi compila .env (chiavi/SIP solo li')"
