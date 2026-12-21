# JARVIS su Amazon AWS EC2 (temporaneo, solo credito gratuito 100 $)

Server di Andrea: Ubuntu 24.04 LTS, 2 vCPU, 4 GB RAM, 30 GB disco,
utente `ubuntu`. Nessun servizio a pagamento aggiuntivo: solo l'istanza
EC2 esistente coperta dal credito. Migrazione verso Oracle già pronta
(bundle verificato, vedi docs/SICUREZZA-GCP-MIGRAZIONE.md).

## Installazione (one-command, nella sessione SSH di Andrea)
```bash
curl -fsSL https://raw.githubusercontent.com/andrew14420100/JARVIS/jarvis-foundation/deploy/aws/install.sh | bash
```
Lo script è idempotente: Docker, clone branch `jarvis-foundation`, `.env`
generato sul server con token casuale (chmod 600), Caddy HTTPS con
`<ip>.sslip.io` (o `JARVIS_DOMAIN` proprio), ufw, JARVIS core+worker H24
(restart unless-stopped, healthcheck, volumi persistenti memoria/agenti,
backup automatici 24 h), Asterisk/Ehiweb se credenziali SIP in `.env`,
cron monitoraggio credito, verifica healthz finale.

## Security Group AWS (console EC2 → istanza → Security → inbound)
- 22/tcp solo dal tuo IP (SSH)
- 80/tcp e 443/tcp da ovunque (HTTPS Let's Encrypt + PWA)
- 5060/udp da ovunque (SIP Ehiweb)
- 10000-10100/udp da ovunque (audio RTP telefonia)

## Dopo l'installazione (segreti solo in /opt/jarvis/.env sul server)
1. Chiavi gratuite provider AI: `GROQ_API_KEY`, `CLOUDFLARE_*`,
   `OPENROUTER_API_KEY` (rotazione automatica già nel core; senza chiavi
   resta il modello di emergenza CPU).
2. Telefonia: `JARVIS_PHONE_NUMBER`, `SIP_USERNAME` (= numero),
   `SIP_PASSWORD`, allowlist e PIN hash; poi riesegui install.sh.
3. Token PWA: `grep JARVIS_API_TOKEN /opt/jarvis/.env`.

## Credito AWS 100 $ — costi stimati e monitoraggio
Stima prudente ~37,5 $/mese (istanza classe t3.medium ~30,4 + EBS 30 GB
~2,4 + IPv4 pubblico ~3,7 + egress contenuto ~1; tipo/regione esatti da
confermare in console). Con 100 $: circa 2,5-2,7 mesi di funzionamento.
- AWS Budgets (console Billing → Budgets): crea budget mensile con alert
  email a 10/25/50/75/90/95 $ — gli alert avvisano, non bloccano.
- Monitor locale: `jarvis/system/aws_credit.py`, cron giornaliero,
  log `/var/log/jarvis-aws-credit.log`; a 95 $ stimati fermo protettivo
  dei container (dati intatti) e migrazione su Oracle.
- Attenzione alla scadenza del credito AWS: verifica data in Billing →
  Credits; migra prima che scada (bundle export/import già collaudato).
