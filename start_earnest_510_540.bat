@echo off
REM Earnest: Kette 520 (Audio-Pruefung) -> 530 (Wortzeiten) -> 540 (Trennung) -> 600-640 -> 700 -> 710 (Export) ohne Klicken.
REM Haelt an, wenn eine Stage eine Entscheidung braucht (Mensch) oder stoppt.
cd /d %~dp0
py -3.11 run.py the-importance-of-being-earnest-a-trivial-comedy-for-serious-people --from 520 --to 710 --wer CK
pause
