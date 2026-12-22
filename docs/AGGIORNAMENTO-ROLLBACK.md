# JARVIS — piano di aggiornamento e rollback

Produzione AWS **non** si tocca senza approvazione esplicita di Andrea.
Questo piano vale per quando Andrea approverà il deployment.

## Aggiornamento (dopo approvazione)
1. Backup: snapshot EBS o copia dei volumi Docker (`/opt/jarvis` dati SQLite,
   `.env` escluso dai backup condivisi) + verifica integrità SQLite.
2. Tag del commit attualmente in produzione; annotare versione e data.
3. Rieseguire lo script di installazione esistente sul server: preserva
   `.env` (token e chiavi restano solo sul server), volumi dati e backup.
4. Verifiche post-deploy: `healthz`, UI HTTPS, login con token, chat locale
   («Jarvis?» → «Eccomi, signore.»), voce Piper se modello presente
   (`JARVIS_PIPER_MODEL`), worker/code, backup automatico presente.
5. Monitoraggio credito AWS: costi **stimati** c7i-flex.large circa
   73,5 $/mese, credito 100 $ circa 41 giorni; costi **effettivi** e credito
   residuo solo da console AWS/Budgets di Andrea, mai stimati come effettivi.
6. Fermo protettivo EC2 predisposto a soglia stimata: da verificare in
   produzione dopo approvazione, non dichiarato attivo finché non provato.

## Rollback
1. Fermare i container; ripristinare volumi/backup pre-aggiornamento.
2. Tornare al commit taggato pre-aggiornamento e rieseguire lo script.
3. Verificare `healthz`, UI, memoria/conversazioni ripristinate, backup.
4. Nessuna migrazione dati distruttiva senza copia verificata: le modifiche
   schema devono restare compatibili all'indietro o accompagnate da restore.

## Limiti noti
- Provider gratuiti con quote: degrado locale onesto, ripresa automatica.
- Voce cloud Piper Giorgio; Kokoro/Qwen solo su PC/RTX.
- Telefonia Ehiweb: credenziali/numero da Andrea, outbound bloccato.
