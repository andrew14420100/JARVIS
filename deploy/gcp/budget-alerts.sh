#!/usr/bin/env bash
# Budget alert trial: 10/50/100/200/250/290 USD. NON bloccano la spesa:
# il fermo protettivo e' protective-stop.sh + monitoraggio gcp_credit.py.
set -euo pipefail
: "${BILLING_ACCOUNT:?Imposta BILLING_ACCOUNT=XXXXXX-XXXXXX-XXXXXX (console Billing)}"
gcloud services enable billingbudgets.googleapis.com
gcloud billing budgets create --billing-account "$BILLING_ACCOUNT" \
  --display-name "JARVIS Free Trial guard" --budget-amount 300USD \
  --threshold-rule percent=0.033 --threshold-rule percent=0.167 \
  --threshold-rule percent=0.333 --threshold-rule percent=0.667 \
  --threshold-rule percent=0.833 --threshold-rule percent=0.967 \
  --threshold-rule percent=1.0 || echo "Budget gia' esistente o da creare in console Billing > Budgets"
