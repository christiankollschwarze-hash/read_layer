@echo off
REM AP Android-APK (07.12.2026): Demo-Spiegel – Mock-up-Werke (Schema 1, WAV) als MP3 in die Cloud (werke/<werk_id>/ + werke/catalog.json).
REM Ohne Gate 700, bewusst fuer die Testversion (Freigabe CK 06.12.2026). Erneuter Start laedt nur Fehlendes.
cd /d %~dp0
set GOOGLE_APPLICATION_CREDENTIALS=%~dp0JSON_Key\readlayercloud-103027cd453c.json
set PYTHONIOENCODING=utf-8
py -3.11 tools\demo_nach_cloud.py the-legend-of-sleepy-hollow
py -3.11 tools\demo_nach_cloud.py --regal mikemustermann u-mikemustermann-peter-and-wendy
pause
