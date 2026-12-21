"""Monitoraggio credito Google Cloud Free Trial (300$ / 90 giorni).

Nessun upgrade a pagamento, nessuna spesa: stima prudente del consumo,
soglie di allerta e decisione di fermo protettivo. Il dato reale va letto
dalla console/billing export di Andrea; qui la stima e' dichiarata tale.
"""
from __future__ import annotations
import json, os, time
from pathlib import Path

THRESHOLDS_USD = [10, 50, 100, 200, 250, 290]
# Stima prudente e2-medium europe-west8 (Milano): VM ~28.4 + disco 30GB ~1.3
# + IPv4 in uso ~2.9 + egress contenuto ~2  => ~35$/mese. e2-small ~19$/mese
# ma 2GB RAM insufficienti per core+Asterisk+modello emergenza: scartata.
ESTIMATED_MONTHLY_USD = {"e2-medium": 35.0, "e2-small": 19.0}

def credit_status(*, trial_start_ts=None, spent_usd=None, machine="e2-medium",
                  credit_usd=300.0, trial_days=90, critical_usd=290.0, now=None) -> dict:
    now = now or time.time()
    monthly = float(os.environ.get("JARVIS_GCP_EST_MONTHLY_USD",
                                   ESTIMATED_MONTHLY_USD.get(machine, 35.0)))
    daily = monthly / 30.44
    elapsed_days = max(0.0, (now - trial_start_ts) / 86400) if trial_start_ts else 0.0
    estimated_spent = round(daily * elapsed_days, 2)
    spent = float(spent_usd) if spent_usd is not None else estimated_spent
    remaining = round(credit_usd - spent, 2)
    days_left_trial = round(max(0.0, trial_days - elapsed_days), 1)
    projected_total = round(spent + daily * days_left_trial, 2)
    crossed = [t for t in THRESHOLDS_USD if spent >= t]
    return {"credit_usd": credit_usd, "spent_usd": round(spent, 2),
            "spent_is_estimate": spent_usd is None, "remaining_usd": remaining,
            "machine": machine, "estimated_monthly_usd": monthly,
            "estimated_daily_usd": round(daily, 3), "elapsed_days": round(elapsed_days, 1),
            "days_left_trial": days_left_trial, "projected_trial_total_usd": projected_total,
            "within_credit": projected_total <= credit_usd,
            "thresholds_crossed_usd": crossed,
            "protective_stop": spent >= critical_usd,
            "critical_usd": critical_usd,
            "rule": "Mai upgrade a pagamento: a soglia critica fermare la VM, dati intatti."}

def load_billing_export(path) -> float | None:
    """Legge un export JSON billing (costo reale) se Andrea lo fornisce."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        if isinstance(data, dict): return float(data.get("spent_usd"))
        return round(sum(float(r.get("cost", 0)) for r in data), 2)
    except Exception:
        return None

def status_from_env(now=None) -> dict:
    start = os.environ.get("JARVIS_GCP_TRIAL_START_TS")
    export = os.environ.get("JARVIS_GCP_BILLING_EXPORT", "")
    spent = load_billing_export(export) if export else None
    return credit_status(trial_start_ts=float(start) if start else None, spent_usd=spent,
                         machine=os.environ.get("JARVIS_GCP_MACHINE", "e2-medium"),
                         critical_usd=float(os.environ.get("JARVIS_GCP_CRITICAL_USD", "290")),
                         now=now)
