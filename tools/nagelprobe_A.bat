@echo off
cd /d %~dp0..
set O=Claude outputs\regie_nagelprobe
start "GEM" cmd /c "py -3.11 tools\test_regie_nagelprobe.py A GEM > "%O%\log_A_GEM.txt" 2>&1"
start "DS" cmd /c "py -3.11 tools\test_regie_nagelprobe.py A DS > "%O%\log_A_DS.txt" 2>&1"
start "GLM" cmd /c "py -3.11 tools\test_regie_nagelprobe.py A GLM > "%O%\log_A_GLM.txt" 2>&1"
start "KIMI" cmd /c "py -3.11 tools\test_regie_nagelprobe.py A KIMI > "%O%\log_A_KIMI.txt" 2>&1"
echo Phase A laeuft in 4 Fenstern. Fertig, wenn alle Fenster zu sind.
pause
