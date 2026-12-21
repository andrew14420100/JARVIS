# JARVIS Telephony Engine — numero italiano vero +39

Andrea chiama un **numero italiano vero** dall'app Telefono (iPhone/Android/
vivavoce auto): risponde JARVIS, conversazione continua interrompibile,
stessa memoria/thread dei client. Non è un pulsante in app.

## Architettura

```
Telefono Andrea ──PSTN/mobile──▶ Provider SIP (DID +39)
  ──SIP/RTP──▶ Asterisk PJSIP (Docker sul server cloud, deploy/asterisk/)
  ──AudioSocket PCM 8kHz──▶ TelephonyEngine (jarvis/system/telephony.py)
  ──▶ STT italiano (Faster-Whisper locale) ──▶ JarvisCore.chat
        (thread phone-<numero>, memoria, agenti, Neural Router)
  ──▶ TTS voce JARVIS (CosyVoice locale) ──▶ AudioSocket ──▶ Andrea
```

Valutato AVA / Asterisk AI Voice Agent (open source, AudioSocket
STT→LLM→TTS con barge-in): pattern adottato, ma integrato nel nostro Core
senza dipendenze SaaS né AI a pagamento obbligatoria.

## Verità sui costi (verifica 21/12/2026, ricontrollare)

Un numero italiano reale **non è gratuito in modo affidabile**:

| Provider | Numero IT | Note |
|---|---|---|
| DIDWW | da ~$2.50/mese, saldo minimo ~$30 | outbound ~$0.0038/min; trunk SIP |
| Denali | numero geografico IT ~5 €/mese | traffico in entrata incluso, trunk Asterisk |
| MessageNet / OlimonTel / Vohippo (IT) | variabile | documenti identità/codice fiscale, domicilio nel distretto per geografici |

**Nessun acquisto/contratto senza Andrea.** JARVIS predispone tutto
provider-agnostic; l'attivazione richiede account, documenti e pagamento
di Andrea presso il provider scelto.

## Sicurezza e anti-spesa (di serie)

- Allowlist chiamanti (`JARVIS_PHONE_ALLOWLIST`), PIN DTMF
  (`JARVIS_PHONE_PIN_SHA256`, solo hash), rate limit chiamate/ora.
- fail2ban SIP (`deploy/asterisk/fail2ban-jail.local`), porte RTP limitate.
- **Outbound disabilitato** (`JARVIS_PHONE_OUTBOUND=0`): nessuna chiamata
  in uscita autonoma senza autorizzazione esplicita.
- Tetti: minuti/giorno, budget €/giorno stimato, costo/minuto configurabile.
- **Nessuna registrazione audio** predefinita; solo trascrizione nel thread
  se `JARVIS_PHONE_TRANSCRIPT=1`.
- Operazioni sensibili: stesse conferme del Core.

## Checklist attivazione numero (passi di Andrea)

1. Scegli provider (consiglio: Denali per semplicità IT o DIDWW per costo).
2. Crea account, carica documenti richiesti, attiva DID +39 e trunk SIP.
3. Sul server, in `.env` (mai nel repo/chat): `SIP_SERVER`, `SIP_USERNAME`,
   `SIP_PASSWORD`, `JARVIS_PHONE_NUMBER=+39...`,
   `JARVIS_PHONE_ALLOWLIST=+39<tuo mobile>`,
   `JARVIS_PHONE_PIN_SHA256=<sha256 del PIN>`.
4. Genera `deploy/asterisk/pjsip.conf` dal template sostituendo le variabili.
5. `docker compose --profile telephony up -d` (Asterisk + core H24).
6. Apri sul firewall cloud: UDP 5060 (solo IP provider se possibile) e
   UDP 10000-10100 (RTP). Attiva fail2ban.
7. Chiama il numero dal tuo telefono: JARVIS risponde, chiedi il PIN se
   impostato, conversazione nel thread `phone-<numero>`.
8. Collauda: barge-in (parla mentre risponde), memoria progetti, tetti costi.

## Test locale senza numero

- Softphone SIP (es. Linphone) registrato su Asterisk locale → dialplan
  `jarvis-inbound` → AudioSocket echo/turno STT→Core→TTS.
- Unit test: `tests/test_system_telephony.py` (frame AudioSocket,
  allowlist/PIN, outbound off, budget, barge-in, trascrizione thread).
- Stato: `GET /api/system/telephony/status`.
