# Collaudo definitivo JARVIS (terzo ciclo)

Obiettivo libero assegnato da Andrea al momento, nessuna soluzione
precodificata: `python scripts/collaudo_definitivo.py "obiettivo"`
(`--kilo` = provider gratuito di prova opt-in, prompt sintetici).
Piano dinamico LLM con schema validato, agenti/tool scelti dal planner,
DAG parallelo, replanning su errori, verifica semantica rubric+artefatti
(una risposta non vuota ma sbagliata viene bocciata: controllo negativo
incluso in ogni registrazione). Registrazione senza tagli: JSONL con
timestamp comando/piano/agenti/tool/errori/correzioni/risultato + video
MP4 dei frame di log. Anteprima interattiva isolata: pacchetto
`anteprima-interattiva/` (un comando, dati separati, AWS intatto).
