# Avvio JARVIS client su Windows (sviluppo, senza installer)
$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)
if (-not (Test-Path ".venv\Scripts\python.exe")) { py -3.11 -m venv .venv }
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python -m jarvis.desktop_app --tray
