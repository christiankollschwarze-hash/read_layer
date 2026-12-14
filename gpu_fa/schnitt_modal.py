"""READ LAYER — AP 62 Punkt 4: Schnitt-Zeitpunkte (MMS_FA) fuer die Hoerspiel-Stufe 510 auf Modal-GPU.
Gleicher Aligner wie lokal (pipeline/fa_mms.py), nur READLAYER_FA_DEVICE=cuda.
Wird aus pipeline/s510_hoerspiel_hybrid.py (zeiten_modal) ueber `with app.run():` aufgerufen (je WAV eine Wortliste) –
genutzt von 510 (Schnitt), 520 (Raender) und 530 (Wortzeiten). Rueckfall: CPU (lokal). GPU-Liste ["L4", "A10G", "T4"].
"""
from pathlib import Path
import time as _time

import modal

import os as _os_region
# Modal-Region (28.11.2026, config.MODAL_REGION -> READLAYER_MODAL_REGION): "us"/leer = ohne Bindung (wie bisher),
# sonst region=<Wert> je Funktion (Modal-Aufschlag 1,15x). Datenfluss-Protokoll/EU-Modus: pipeline/datenfluss.py.
_REGION = (_os_region.environ.get("READLAYER_MODAL_REGION") or "").strip()
REGION_KW = {"region": _REGION} if _REGION and _REGION.lower() != "us" else {}
HIER = Path(__file__).resolve().parent
LESER = HIER.parent

app = modal.App("readlayer-schnitt510")
vol = modal.Volume.from_name("readlayer-tts", create_if_missing=True)
image = (
    modal.Image.debian_slim(python_version="3.11")
    .pip_install("torch", "torchaudio", "numpy")
    .env({"TORCH_HOME": "/vol/torch", "READLAYER_FA_DEVICE": "cuda", "PYTHONUNBUFFERED": "1"})
    .add_local_file(str(LESER / "pipeline" / "__init__.py"), remote_path="/rl/pipeline/__init__.py")
    .add_local_file(str(LESER / "pipeline" / "fa_mms.py"), remote_path="/rl/pipeline/fa_mms.py")
)


_AL = None
_T0 = _time.time()                        # Containerstart


def _messen(out, t0, neu):
    """Rechenzeit dieses Aufrufs unter "_lauf": bezahlt wird sie, nicht das Warten auf eine GPU (14.12.2026)."""
    import subprocess
    try:
        gpu = subprocess.run(["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"],
                             capture_output=True, text=True).stdout.strip()
    except OSError:
        gpu = ""
    out["_lauf"] = {"s": round(_time.time() - (_T0 if neu else t0), 1), "neu": neu, "gpu": gpu}


@app.function(image=image, gpu=["L4", "A10G", "T4"], volumes={"/vol": vol}, timeout=3 * 3600, **REGION_KW)
def zeiten(chunk: list) -> dict:
    """chunk: [{key, wav, woerter, guete?}] (wav relativ zum Volume). Gibt {key: [(t0, t1[, guete])|None je Wort]}.
    guete (Stage 500 neu): Trefferguete mitgeben; ein Text, der nicht ins Audio passt, gibt None statt Abbruch."""
    import sys
    sys.path.insert(0, "/rl")
    vol.reload()
    global _AL
    t0, neu = _time.time(), _AL is None
    if _AL is None:                       # je Container einmal laden (28.11.2026)
        from pipeline.fa_mms import Aligner
        _AL = Aligner()
    AL = _AL
    out = {}
    for j in chunk:
        AL.fenster = bool(j.get("guete"))          # ganze Bloecke: in Fenstern rechnen (Speicher)
        try:
            out[j["key"]] = AL.ausrichten("/vol" + j["wav"], j["woerter"], mit_guete=bool(j.get("guete")))
        except Exception as e:
            if not j.get("guete"):
                raise
            print(f"[FA] {j['key']}: {type(e).__name__}: {str(e)[:120]}", flush=True)
            out[j["key"]] = [None] * len(j["woerter"])
    if any(j.get("guete") for j in chunk):
        _messen(out, t0, neu)
    return out
