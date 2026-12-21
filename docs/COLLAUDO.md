# Collaudo JARVIS fase 2 — checklist 1-11 (21/12/2026)

Stato onesto: **provato davvero** vs **in attesa di Andrea** (credenziali/prova fisica).
PR #5 NON mergiata finché il collaudo non è completo.

| # | Obiettivo | Stato | Prova / limite |
|---|---|---|---|
| 1 | Server cloud gratuito attivo | ⚠️ Pronto, non acceso | Deploy Docker Oracle Always Free/VPS pronto (`deploy/oracle-free.md`). Accensione richiede account Oracle di Andrea. Ambiente di prova locale attivo su questa macchina (non è il cloud di Andrea). |
| 2 | Accessibile iPhone + PC | ⚠️ PWA pronta | PWA chat-first con token, manifest, service worker, voce browser. URL HTTPS pubblico di prova: tunnel gratuiti bloccati dall'egress di questo ambiente (Cloudflare quick tunnel TLS, SSH reset, localtunnel senza risposta) — vedi sotto. Con Oracle+Caddy: `https://dominio/api/system/ui`. |
| 3 | Conversazione con PC spento | ✅ Architettura + prova | Backend indipendente dal PC di Andrea: chat persistente provata end-to-end sul server di prova; su Oracle gira H24 a PC spento. |
| 4 | API reali, non mock | ✅ Provato | Kilo AI Gateway anonimo opt-in (`kilo-anon-trial`, etichettato PROVA, può addestrarsi sui prompt): chiamata reale 7,3s, modello `nvidia/nemotron-3.5-super-vl:free`. Provider con chiave gratuita (Groq/Cloudflare/OpenRouter) pronti: chiavi di Andrea solo in `.env` server. |
| 5 | Memoria dopo riavvio | ✅ Provato | Stop/start processo: thread e ricordo "Collaudo JARVIS" recuperati da SQLite. |
| 6 | Rotazione a quota esaurita | ✅ Provato | 429 controllato (Retry-After 120s) su primo provider → cooldown persistito → risposta reale Kilo. Test automatici rotazione/cooldown/budget. |
| 7 | Modello emergenza server | ✅ Provato | Qwen2.5 0.5B Q4_K_M (491.400.032 B, SHA-256 verificato) + llama.cpp b13581 Linux scaricato/verificato; generazione reale 8,3 tok/s su CPU condivisa qui; ctx 4096, max 160 token, GPU layers 0 in server mode. Su Oracle ARM: asset `bin-ubuntu-arm64` selezionato automaticamente, benchmark da fare sull'istanza. |
| 8 | Voce su iPhone | ⚠️ Pronta, prova fisica Andrea | PWA: `webkitSpeechRecognition` it-IT con trascrizione visibile interim, barge-in (cancel TTS), `speechSynthesis` italiano, fallback testo. HTTPS obbligatorio per microfono: prova su iPhone reale di Andrea. |
| 9 | Workflow + installer Windows | ✅ Provato su PR | Installer su pull_request: run 50869153461, artefatto JARVIS-Setup 16 MB, versione dinamica 0.1.1, manifest sha256/commit/run_id, nessuna release (solo tag). CI system verde run 50869970216: 159 passed dopo numpy in requirements. Locale ora 164+ test. |
| 10 | Monitoraggio H24, backup, ripristino | ✅ Implementato+testato | Backup SQLite online con checksum/rotazione (14), restore verificato con pre-backup, scheduler 24h, `/api/system/ops`, healthcheck DB, alert webhook al cambio stato. Uptime esterno gratuito: configurare checker (es. UptimeRobot free) su `GET /healthz` ogni 5 min. Copia off-site backup: da collegare (Object Storage) dopo account Andrea. |
| 11 | Nessun addebito automatico | ✅ Di serie | Budget zero: solo tier gratuiti, tetti giornalieri prudenti sotto le quote, stop a quota/cooldown, trial/anonimi opt-in, Gemini/Cohere opt-in, outbound telefonico off. Oracle: restare Always Free, NON upgrade Pay As You Go, budget alert 1$ (vedi deploy/oracle-free.md). Carta Oracle solo verifica identità se non si fa upgrade. |

## Telefonia (modulo aggiuntivo)

Telephony Engine predisposto (Asterisk PJSIP + AudioSocket + Core unico,
allowlist/PIN/rate-limit/budget, outbound off, niente registrazione audio):
`docs/TELEFONIA.md`. Numero +39 reale richiede provider a pagamento e
documenti di Andrea: nessun acquisto automatico.

## Passi che richiedono Andrea (solo credenziali/scelte sue)

1. Account Oracle Cloud Always Free (carta per verifica, niente upgrade PAYG)
   + budget alert 1$.
2. Chiavi gratuite Groq/Cloudflare/OpenRouter in `.env` sul server (mai in chat).
3. Dominio (o sottodominio) per HTTPS Caddy, oppure IP + certificato.
4. Prova iPhone: PWA, microfono, voce, conversazione a PC spento.
5. Se vuole il numero: scelta provider SIP + documenti (docs/TELEFONIA.md).

## Note ambiente di prova

- Server di prova locale: `~/workspace/jarvis-desktop/trial/` (dati, backup,
  modello emergenza, binario llama.cpp). Non è raggiungibile da Internet:
  l'egress di questo ambiente blocca i tunnel gratuiti provati.
- Lo space Muse `jarvis` esistente resta interfaccia dimostrativa separata:
  non è collegato a questo backend (nessun ponte pubblico sicuro senza
  account/hosting di Andrea).
