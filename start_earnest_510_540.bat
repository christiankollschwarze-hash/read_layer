@echo off
REM Earnest: Kette 510 (VC) -> 520 (Audio-Pruefung) -> 530 (Wortzeiten) -> 540 (Trennung) ohne Klicken.
REM Haelt an, wenn eine Stage eine Entscheidung braucht (Mensch) oder stoppt.
cd /d %~dp0
py -3.11 run.py the-importance-of-being-earnest-a-trivial-comedy-for-serious-people --from 510 --to 540 --wer CK
pause
