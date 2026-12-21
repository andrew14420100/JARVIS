# JARVIS temporaneo su Google Cloud Free Trial → migrazione Oracle

Solo credito gratuito 300 $ / 90 giorni. **Mai** upgrade a pagamento, mai
abbonamenti: senza upgrade manuale Google non addebita la carta; a credito o
periodo finiti le risorse si fermano (dati sul disco da migrare prima).

## Scelta server (minor credito, voce stabile)
`e2-medium` europe-west8 (Milano), 4 GB RAM, disco pd-balanced 30 GB, IP
effimero. Stima prudente ~35 $/mese (VM ~28,4 + disco ~1,3 + IPv4 ~2,9 +
egress contenuto), ~105 $ in 90 giorni. `e2-small` (2 GB, ~19 $/mese) scartata:
core + Asterisk + modello emergenza CPU non ci stanno stabili.

## Passi di Andrea (credenziali personali, una volta)
1. console.cloud.google.com → attiva Free Trial (carta solo verifica), crea
   progetto `jarvis-trial`. **Non** premere "Upgrade".
2. Sul PC: installa Google Cloud CLI, `gcloud auth login`,
   `gcloud config set project jarvis-trial`.
3. Budget alert (non bloccano la spesa, servono da campanello):
   `BILLING_ACCOUNT=XXXXXX-XXXXXX-XXXXXX bash deploy/gcp/budget-alerts.sh`
4. Deploy: `bash deploy/gcp/deploy.sh` (idempotente: VM, firewall minimo
   80/443, 5060/udp, RTP 10000-10100/udp, SSH solo dal tuo IP).
5. HTTPS: con dominio proprio punta record A all'IP e imposta `JARVIS_DOMAIN`;
   senza dominio lo script usa `<ip>.sslip.io` temporaneo dichiarato.
6. Chiavi gratuite provider + credenziali SIP Ehiweb: solo in `.env` sulla VM
   via SSH, mai in chat/repo. Poi `docker compose --profile tls --profile telephony up -d`.

## Monitoraggio credito
- Alert budget a 10/50/100/200/250/290 $ (script sopra).
- Stima in JARVIS: `jarvis/system/gcp_credit.py` (costo giornaliero, residuo,
  proiezione fine trial); dato reale da console Billing o export JSON
  (`JARVIS_GCP_BILLING_EXPORT`). A soglia critica (default 290 $) fermo
  protettivo VM: `bash deploy/gcp/protective-stop.sh` — dati intatti, nessun upgrade.

## Backup e migrazione verso Oracle
Backup automatici gia' nel core (24 h, rotazione 14, SHA-256, restore verificato).
Migrazione completa: `python -m jarvis.system.migration_cli export` sulla VM GCP,
copia bundle su Oracle, `... import` li', verifica integrita'/conteggi,
reinserisci segreti in `.env`, cambia DNS/IP, rollback dal pre-backup automatico.
Bundle senza segreti in chiaro (solo elenco chiavi da reinserire).
