@echo off
REM AP Android-APK (06.12.2026): Werke mit freiem Gate 700 in die Cloud (Kanal taella, Ziel GCS).
REM Erstes Freischalten im oeffentlichen Katalog (--freigeben) ist hier ausdruecklich gewollt (CK).
REM Katalog: werke/catalog.json. Bricht ein Werk ab, laufen die anderen weiter; erneuter Start laedt nur Fehlendes.
cd /d %~dp0
set GOOGLE_APPLICATION_CREDENTIALS=%~dp0JSON_Key\readlayercloud-103027cd453c.json
set PYTHONIOENCODING=utf-8
for %%W in (the-war-of-the-worlds the-importance-of-being-earnest-a-trivial-comedy-for-serious-people le-comte-de-monte-cristo-1-1 die-kunst-des-krieges) do (
  echo ===== %%W
  py -3.11 -m pipeline.s710_cloud_export %%W --ziel gcs --kanal taella --freigeben --wer CK
)
echo FERTIG
pause
