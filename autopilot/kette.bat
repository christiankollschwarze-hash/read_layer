@echo off
REM Autopilot Earnest: Kette 520 -> 710, Ausgabe in autopilot\kette.log (Claude liest mit)
cd /d %~dp0\..
set PYTHONIOENCODING=utf-8
set PYTHONUNBUFFERED=1
echo START %date% %time% > autopilot\kette.log
py -3.11 run.py the-importance-of-being-earnest-a-trivial-comedy-for-serious-people --from 530 --to 710 --wer CK >> autopilot\kette.log 2>&1
echo ENDE %errorlevel% >> autopilot\kette.log
