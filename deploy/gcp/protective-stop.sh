#!/usr/bin/env bash
# Fermo protettivo a soglia critica: ferma la VM, dati/disco intatti,
# nessun upgrade, nessuna distruzione. Riavvio manuale dopo migrazione.
set -euo pipefail
ZONE="${ZONE:-europe-west8-a}"; VM="${VM:-jarvis-trial}"
read -r -p "Fermare la VM $VM per proteggere il credito? [si/no] " ok
[ "$ok" = "si" ] || exit 1
gcloud compute instances stop "$VM" --zone "$ZONE"
echo "VM ferma. Disco e dati conservati per migrazione Oracle."
