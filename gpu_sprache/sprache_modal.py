"""READ LAYER - Sprachpruefung auf Modal (Stage 520): Whisper large-v3 (faster-whisper) je Satz-Audio.
Wird aus pipeline/s520_audio_pruefung.py (sprache_modal) ueber `with app.run():` aufgerufen; Rueckfall CPU (lokal).
Je Satz: erkannte Sprache + Wahrscheinlichkeit der Zielsprache (frei) und Abschrift in der Zielsprache (CER).
Eingang je Job: {key, wav (16 kHz mono WAV-Bytes), lg}. GPU-Liste wie fa_modal.py.
"""
import time as _time

import modal


import os as _os_region
# Modal-Region (28.11.2026, config.MODAL_REGION -> READLAYER_MODAL_REGION): "us"/leer = ohne Bindung (wie bisher),
# sonst region=<Wert> je Funktion (Modal-Aufschlag 1,15x). Datenfluss-Protokoll/EU-Modus: pipeline/datenfluss.py.
_REGION = (_os_region.environ.get("READLAYER_MODAL_REGION") or "").strip()
REGION_KW = {"region": _REGION} if _REGION and _REGION.lower() != "us" else {}
def _modell_laden():
    from huggingface_hub import snapshot_download
    snapshot_download("Systran/faster-whisper-large-v3", local_dir="/modell")


app = modal.App("readlayer-sprache520")
image = (
    modal.Image.from_registry("nvidia/cuda:12.4.1-cudnn-runtime-ubuntu22.04", add_python="3.11")
    .apt_install("ffmpeg")
    .pip_install("faster-whisper==1.1.1", "huggingface_hub", "requests")
    .run_function(_modell_laden)
)


_M = None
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


def _sprache_erkennen(m, a):
    """-> (top, {sprache: p}). detect_language (faster-whisper >= 1.1) statt einer zweiten vollen Abschrift;
    sonst wie bisher transcribe(language=None)."""
    if hasattr(m, "detect_language"):
        top, _p, alle = m.detect_language(a)
        return top, dict(alle or [])
    segs, info = m.transcribe(a, language=None, beam_size=1, without_timestamps=True,
                              condition_on_previous_text=False, vad_filter=False)
    list(segs)
    return info.language, dict(info.all_language_probs or [])


@app.function(image=image, gpu=["L4", "A10G", "T4"], timeout=3600, **REGION_KW)
def pruefen(chunk: list) -> dict:
    import io
    from faster_whisper import WhisperModel
    from faster_whisper.audio import decode_audio
    global _M
    t0, neu = _time.time(), _M is None
    if _M is None:                        # je Container einmal laden (28.11.2026)
        _M = WhisperModel("/modell", device="cuda", compute_type="float16")
    m = _M
    out = {}
    for j in chunk:
        try:
            a = decode_audio(io.BytesIO(j["wav"]), sampling_rate=16000)
            top, probs = _sprache_erkennen(m, a)
            segs, _ = m.transcribe(a, language=j["lg"], beam_size=1, without_timestamps=True,
                                   condition_on_previous_text=False, vad_filter=False)
            out[j["key"]] = {"top": top, "p": round(float(probs.get(j["lg"], 0.0)), 4),
                             "text": " ".join(s.text.strip() for s in segs), "dauer": round(len(a) / 16000, 2)}
        except Exception as e:
            out[j["key"]] = {"fehler": f"{type(e).__name__}: {e}"[:200]}
    if any(j.get("mess") for j in chunk):
        _messen(out, t0, neu)
    return out


@app.function(image=image, gpu=["L4", "A10G", "T4"], timeout=3600, **REGION_KW)
def woerter(chunk: list) -> dict:
    """(04.12.2026) Anker fuer Stage 500/503 (Fish auf Modal liefert keine Wortzeiten): je Block-Audio die Woerter mit
    Zeit, so wie Whisper sie hoert. Eingang je Job {key, wav (16 kHz), lg} -> {key: [{w, a, b}] | {fehler}}."""
    import io
    from faster_whisper import WhisperModel
    from faster_whisper.audio import decode_audio
    global _M
    if _M is None:
        _M = WhisperModel("/modell", device="cuda", compute_type="float16")
    out = {}
    for j in chunk:
        try:
            a = decode_audio(io.BytesIO(j["wav"]), sampling_rate=16000)
            segs, _ = _M.transcribe(a, language=j["lg"], beam_size=1, word_timestamps=True,
                                    condition_on_previous_text=False, vad_filter=False)
            out[j["key"]] = [{"w": w.word.strip(), "a": round(float(w.start), 3), "b": round(float(w.end), 3)}
                             for s in segs for w in (s.words or [])]
        except Exception as e:
            out[j["key"]] = {"fehler": f"{type(e).__name__}: {e}"[:200]}
    return out
