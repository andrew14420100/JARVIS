# JARVIS — Matrice di parità funzionale MARK (design originale)

Riferimento: video Dennis Avarello su MARK Intelligence
(https://www.youtube.com/watch?v=VRy5vJzyb2w). **Limite dichiarato:** il video
non è stato accessibile via fetch in questo ambiente e non è stato visionato
frame per frame (incluso il minuto 1:33); analisi basata su specifica di
Andrea e fonti pubbliche su MARK. Nessun design/testo copiato.

Stati: VERIFICATA / IMPLEMENTATA MA DA COLLAUDARE / BLOCCATA DA CREDENZIALI /
NON IMPLEMENTATA.

| Funzione | Stato | Note |
|---|---|---|
| Core H24 AWS, PC spento | VERIFICATA | https://16-171-10-125.sslip.io healthz ok, backup |
| Conversazione persistente + memoria | VERIFICATA | thread SQLite, riavvio collaudato fase 2 |
| Provider gratuiti rotazione (Groq attivo) | VERIFICATA | chiave Andrea sul server; OpenRouter/Cloudflare da aggiungere |
| Pianificazione/delega/parallelo agenti | IMPLEMENTATA MA DA COLLAUDARE | organigramma assign+run reale via provider |
| Lavoro ore/giorni, ripresa attività | IMPLEMENTATA MA DA COLLAUDARE | coda/worker/background esistenti, collaudo lungo da fare |
| UI premium WebGL 4200 particelle, 7 stati | IMPLEMENTATA MA DA COLLAUDARE | servita 200 locale; screenshot/prova Andrea pendenti |
| Sidebar 21 sezioni reali DB/API | VERIFICATA | test automatici + API locale |
| Organigramma 13 agenti CRUD/sospensione | VERIFICATA | test automatici; esecuzione reale da collaudare live |
| Memoria completa + Knowledge Graph + vettoriale | VERIFICATA | categorie, embedding locale fallback dichiarato |
| Contraddizioni/provenienza memoria | NON IMPLEMENTATA | da progettare sopra memories esistenti |
| Auto Learning approvabile/reversibile | VERIFICATA | versioni/revert testati; raccolta automatica da feedback da collaudare |
| Voce browser IT, trascrizione, barge-in | IMPLEMENTATA MA DA COLLAUDARE | Web Speech; prova microfono Andrea pendente |
| Wake word continua / eco / rumore | NON IMPLEMENTATA | openWakeWord opzionale locale esistente, non in PWA cloud |
| Telefonia Ehiweb/Asterisk PIN/allowlist | BLOCCATA DA CREDENZIALI | numero/credenziali SIP Andrea; outbound off |
| STT/TTS telefonici reali | NON IMPLEMENTATA | callback pluggabili dichiarati |
| Integrazioni Gmail/Calendar/Drive/WhatsApp/Telegram/Discord/Office | BLOCCATA DA CREDENZIALI | stato onesto in UI, env richiesti elencati |
| GitHub/Cloudflare/AWS/Oracle/Docker/PDF/browser | IMPLEMENTATA MA DA COLLAUDARE | stato da credenziali; GitHub pubblico già usato |
| Coda operazioni locali PC spento | IMPLEMENTATA MA DA COLLAUDARE | TaskQueue/worker esistenti |
| Progetti separati (7 ambienti) | VERIFICATA | seed + record reali per progetto |
| Costi AWS c7i-flex.large ~73,5 $/mese | VERIFICATA | stima dichiarata, credito ~41 giorni |
| Fermo protettivo EC2 (non solo Docker) | IMPLEMENTATA MA DA COLLAUDARE | shutdown SO a soglia, da provare senza spegnere produzione |
| Autonomia 4 livelli + conferme | VERIFICATA | setting persistente + authorize esistente |
| Migrazione Oracle bundle verificato | VERIFICATA | export/import collaudati fase GCP |
| Installer Windows PR | VERIFICATA | artefatto CI 0.1.1, prova PC Andrea pendente |

## Aggiornamento server AWS (preserva .env e dati)
```bash
curl -fsSL https://raw.githubusercontent.com/andrew14420100/JARVIS/jarvis-foundation/deploy/aws/install.sh | bash
```
