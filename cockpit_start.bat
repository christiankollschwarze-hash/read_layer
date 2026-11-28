@echo off
chcp 65001 >nul
set PYTHONIOENCODING=utf-8
cd /d "%~dp0"
rem Pflicht-Paket Spracherkennung (Stage 120 Fremdsprache, 28.11.2026): fehlt es, wird es nachinstalliert
py -3.11 -c "import lingua" 2>nul || (echo lingua-language-detector fehlt - wird installiert ... & py -3.11 -m pip install lingua-language-detector)
start "" http://127.0.0.1:8765
py -3.11 cockpit\server.py
pause
