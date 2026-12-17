"""Woher Endfassung, Wortzeiten und Wortbruecke kommen (16.12.2026, Etappe 6 der Audio-Produktion).

Altkette (audio_produktion "alt"): Endfassung 520 (work/520_pruefung_<lg>.json), Wortzeiten 530
(work/530_wortzeiten_<lg>[_hoerspiel].json, "tags"), Wortbruecke 535 (work/535_wortbruecke.json).
Neue Stage 500 (audio_produktion "neu"): alles aus work/500_produktion_<lg>.json (Eintraege hoerbuch/<tid>,
hoerspiel/<tid> mit datei, datei_hash, woerter) und work/500_wortbruecke.json (gleicher Aufbau wie 535).
Die Formate sind gleich (woerter = 530-Tags [{i, t0, t1}]), deshalb lesen die Folgestages nur ueber diese Weiche.
"""
import json
import os

from config import config
from pipeline import kette, manifest


def neu(b):
    return kette.ist_neu(getattr(b, "roh", None) or {})


def stage(b):
    """Stage, die die Endfassung liefert ('500' neu, '520' alt) – fuer Ruecksprung und Texte."""
    return "500" if neu(b) else "520"


def wz_stage(b):
    return "500" if neu(b) else "530"


def manifest_name(b, lg):
    return f"500_produktion_{lg}" if neu(b) else f"520_pruefung_{lg}"


def manifest_end(werk, b, lg):
    """Manifest der Endfassung oder None (Datei fehlt)."""
    n = manifest_name(b, lg)
    if not os.path.exists(config.work_path(werk, n)):
        return None
    return manifest.Manifest(werk, n, stage=stage(b))


def vorgaenger(b, lg, spur="hoerbuch"):
    """Gate-Vorgaenger der Endfassung: [(stage, scope)]."""
    return [("500", f"{lg}:{spur}")] if neu(b) else [("520", None)]


def _json(p):
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def wortzeiten(werk, b, lg, spur="hoerbuch"):
    """{tid: [{i, t0, t1}]} oder None (Quelle fehlt). Neu: Hoerspiel = Hoerbuch-Zeiten, ueberschrieben von den Saetzen
    mit eigener Hoerspiel-Endfassung (nur diese haben eine)."""
    if not neu(b):
        from pipeline import s530_wortzeiten as s530
        d = _json(s530.pfad(werk, lg, spur))
        return (d or {}).get("tags") if d is not None else None
    m = manifest_end(werk, b, lg)
    if m is None:
        return None
    def _spur(sp):
        return {k.split("/", 1)[1]: e["woerter"] for k, e in m.eintraege.items()
                if k.startswith(sp + "/") and e.get("woerter")}
    tags = _spur("hoerbuch")
    if spur == "hoerspiel":
        tags = {**tags, **_spur("hoerspiel")}
    return tags


def wortbruecke(werk, b):
    """Inhalt der Wortbruecke (535 bzw. 500_wortbruecke) oder None."""
    return _json(config.work_path(werk, "500_wortbruecke" if neu(b) else "535_wortbruecke"))
