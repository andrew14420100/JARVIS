"""Monitoraggio credito AWS (100 $) per JARVIS temporaneo su EC2.

Istanza reale dichiarata da Andrea: c7i-flex.large (2 vCPU / 4 GiB).
Prezzo on-demand Linux eu-north-1 ~0,0908 $/h = ~66,3 $/mese (730h),
+ EBS gp3 30 GB ~2,4 + IPv4 pubblico ~3,7 + egress ~1 => ~73,5 $/mese.
Credito 100 $ => circa 41 giorni H24. Dato reale da AWS Billing/Budgets.
A soglia critica: fermo protettivo EC2 (shutdown istanza via IMDSv2 +
docker stop), dati EBS intatti, nessun servizio a pagamento attivato.
"""
from __future__ import annotations
import os, subprocess, time

THRESHOLDS_USD = [10, 25, 50, 75, 90, 95]
# c7i-flex.large eu-north-1 0.0908$/h*730=66.3 + EBS 2.4 + IPv4 3.7 + egress 1 = ~73.5 $/mese.
ESTIMATED_MONTHLY_USD = 73.5
INSTANCE_TYPE = "c7i-flex.large"

def credit_status(*, start_ts=None, spent_usd=None, credit_usd=100.0,
                  critical_usd=95.0, now=None) -> dict:
    now = now or time.time()
    monthly = float(os.environ.get("JARVIS_AWS_EST_MONTHLY_USD", ESTIMATED_MONTHLY_USD))
    daily = monthly / 30.44
    elapsed_days = max(0.0, (now - start_ts) / 86400) if start_ts is not None else 0.0
    estimated_spent = round(daily * elapsed_days, 2)
    spent = float(spent_usd) if spent_usd is not None else estimated_spent
    remaining = round(credit_usd - spent, 2)
    return {"credit_usd": credit_usd, "spent_usd": round(spent, 2),
            "spent_is_estimate": spent_usd is None, "remaining_usd": remaining,
            "estimated_monthly_usd": monthly, "estimated_daily_usd": round(daily, 3),
            "elapsed_days": round(elapsed_days, 1),
            "days_of_credit_left": round(remaining / daily, 1) if daily else None,
            "thresholds_crossed_usd": [t for t in THRESHOLDS_USD if spent >= t],
            "protective_stop": spent >= critical_usd, "critical_usd": critical_usd,
            "instance_type": INSTANCE_TYPE,
            "rule": "Solo credito gratuito: a soglia critica fermare istanza EC2 "
                    "(non solo Docker), migrare su Oracle, mai servizi a pagamento."}

def status_from_env(now=None) -> dict:
    start = os.environ.get("JARVIS_AWS_START_TS")
    spent = os.environ.get("JARVIS_AWS_SPENT_USD")
    return credit_status(start_ts=float(start) if start else None,
                         spent_usd=float(spent) if spent else None,
                         credit_usd=float(os.environ.get("JARVIS_AWS_CREDIT_USD", "100")),
                         critical_usd=float(os.environ.get("JARVIS_AWS_CRITICAL_USD", "95")),
                         now=now)

if __name__ == "__main__":
    # Carica .env locale se presente (cron sul server).
    from pathlib import Path
    env_file = Path(".env")
    if env_file.exists():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.startswith("#"):
                k, v = line.split("=", 1); os.environ.setdefault(k.strip(), v.strip())
    status = status_from_env()
    print(status)
    if status["protective_stop"]:
        print("FERMO PROTETTIVO EC2: credito stimato quasi esaurito.")
        subprocess.run(["docker", "compose", "--profile", "tls",
                        "--profile", "telephony", "stop"], check=False)
        # Stop istanza EC2: shutdown SO (InstanceInitiatedShutdownBehavior=stop
        # di default su EBS) ferma anche il costo compute, EBS resta intatto.
        if os.environ.get("JARVIS_AWS_EC2_STOP", "1") == "1":
            subprocess.run(["sudo", "-n", "shutdown", "-h", "now"], check=False)
