@echo off
REM Autopilot: Entscheidungen aus autopilot\entscheidung.cmd ausfuehren, Ausgabe in autopilot\entscheidung.log
cd /d %~dp0\..
set PYTHONIOENCODING=utf-8
echo START > autopilot\entscheidung.log
call autopilot\entscheidung.cmd >> autopilot\entscheidung.log 2>&1
echo ENDE %errorlevel% >> autopilot\entscheidung.log
