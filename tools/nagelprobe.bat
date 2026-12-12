@echo off
cd /d %~dp0..
set PH=%1
if "%PH%"=="" set PH=A
for %%K in (GEM DS GLM KIMI) do start "Nagelprobe %PH% %%K" py -3.11 tools\test_regie_nagelprobe.py %PH% %%K
echo Phase %PH% laeuft in 4 Fenstern. Fertig, wenn alle Fenster zu sind.
