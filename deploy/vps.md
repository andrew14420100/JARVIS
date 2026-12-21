# Deploy su VPS / server personale

Stesso `docker-compose.yml` di Oracle: qualsiasi Linux con Docker, 2 vCPU/4 GB
bastano per core+worker+memoria (i modelli girano sui provider gratuiti).
Con GPU NVIDIA sul server, llama.cpp CUDA diventa fallback locale serio:
scarica i modelli dalla sezione Modelli della UI. Aggiornamento:
`git pull && docker compose up -d --build` (dati nel volume, preservati).
