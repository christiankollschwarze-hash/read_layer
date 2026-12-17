"""Hoerprobe Klangteppich (550) – Pegel und Ducking unter der echten Sprache vergleichen (CK 17.12.2026).

Je Szene ein Fenster (Standard 60 s ab Szenenbeginn) der Sprachspur aus der Endfassung (Weiche endfassung.py),
Teppich wie in 550 (Clip normiert, Loop, Blende, Pegel, Ducking) und eingemischt wie in 650 extern
(mono 24 kHz, Sprache roh + Teppich, dann normiert auf das Profil extern), MP3 wie extern.
Je Szene: Varianten Pegel x Ducking + Clip solo. Ablage <ziel>/ mit liste.txt. Kostet 0 $ (Clips muessen da sein).

Aufruf: py -3.11 tools/teppich_hoerprobe.py <werk> <ziel> --szene ID [--szene ID ...] [--sprache de]
        [--pegel -12 -15 -18] [--ducking -8 -12] [--sek 60]
"""
import argparse
import json
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from config import config
from pipeline import bestellung
from pipeline import s550_klangteppich as T
from pipeline import s650_hoerbuch as H


def fenster(werk, lg, spur, sid, sek):
    """-> (Saetze [(tid, a, b)] relativ zum Fensterbeginn, Szene, Kapitelachse-Ausschnitt)."""
    doc = T._json(T.pfad_szenen(werk), {}) or {}
    s = next(x for x in doc["szenen"] if x["id"] == sid)
    achse, fehlt, _ = T.kapitel_zeitachse(werk, lg, spur, b=bestellung.lesen(werk))
    ach = achse[s["kapitel"]]
    z = {t: (a, b) for t, a, b in ach}
    t0 = z[s["von_knoten"]][0]
    t1 = min(z[s["bis_knoten"]][1], t0 + sek)
    teil = [(t, a - t0, min(b, t1) - t0) for t, a, b in ach if a < t1 and b > t0 and s["von_knoten"] <= t <= s["bis_knoten"]]
    return s, teil, round(t1 - t0, 3)


def sprache_spur(werk, lg, teil, dauer):
    """Sprache mono 24 kHz roh (wie 650 vor dem Normieren), Saetze an ihre Zeiten gesetzt."""
    m5 = T.endfassung.manifest_end(werk, bestellung.lesen(werk), lg)
    n = int(round(dauer * H.SR))
    y = np.zeros(n, np.float32)
    for tid, a, b in teil:
        x = T.mono_fuer_mix(m5._abs(m5.get(f"hoerbuch/{tid}")["datei"]), H.SR)
        i = int(round(a * H.SR))
        k = min(len(x), n - i)
        y[i:i + k] += x[:k]
    return y


def teppich_spur(werk, s, teil, dauer, pegel, ducking):
    """Teppich stereo 44,1 kHz wie 550.kapitel_mix, fuer das Fenster (Szene beginnt bei 0)."""
    rg = {**T.regler(werk), "pegel_db": pegel, "ducking_db": ducking}
    n = int(round(dauer * T.SR))
    y = T.szene_signal([T._lade_clip(os.path.join(T.clip_dir(werk), s["clip"]))], n, rg)
    y *= 10 ** (rg["pegel_db"] / 20)
    y *= T.ducking_kurve(n, [(a, b) for _, a, b in teil], rg)[:, None]
    return y


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("werk")
    ap.add_argument("ziel")
    ap.add_argument("--szene", action="append", required=True)
    ap.add_argument("--sprache", default="de")
    ap.add_argument("--pegel", type=float, nargs="+", default=[-12.0, -15.0, -18.0])
    ap.add_argument("--ducking", type=float, nargs="+", default=[-8.0, -12.0])
    ap.add_argument("--sek", type=float, default=60.0)
    a = ap.parse_args(argv)
    pw = H.profil_werte(T._json(config.work_path(a.werk, "650_entscheidungen"), {}) or {}, "extern")
    os.makedirs(a.ziel, exist_ok=True)
    zeilen = [f"Hoerprobe Klangteppich {a.werk} ({a.sprache}, Hoerbuch), je Szene {a.sek:g} s ab Szenenbeginn.",
              f"Mix wie 650 extern: Sprache roh + Teppich (mono {H.SR} Hz), normiert auf {pw['lufs']} LUFS, MP3 {pw['bitrate']}.",
              "Pegel = Teppich ueber dem normierten Clip (RMS " f"{T.CLIP_RMS_DB:g} dBFS); Ducking = Absenkung unter der Sprache.",
              "Bisheriger Standard (vorlaeufig): Pegel -12 dB, Ducking -8 dB.", ""]
    for nr, sid in enumerate(a.szene, 1):
        s, teil, dauer = fenster(a.werk, a.sprache, "hoerbuch", sid, a.sek)
        sp = sprache_spur(a.werk, a.sprache, teil, dauer)
        rms = T.clip_rms_db(os.path.join(T.clip_dir(a.werk), s["clip"]))
        zeilen += [f"Szene {nr}: {sid} – {s['ort']} ({s['tageszeit']}, {s['stimmung']})",
                   f"  Prompt: {s['prompt']}", f"  Clip {s['clip']} (Roh-RMS {rms:.1f} dBFS), {len(teil)} Saetze im Fenster"]
        solo = T.szene_signal([T._lade_clip(os.path.join(T.clip_dir(a.werk), s["clip"]))], int(round(dauer * T.SR)),
                              T.regler(a.werk)) * 10 ** (-12 / 20)
        varianten = [(f"{nr}_{sid}_0_clip_solo.mp3", "Clip allein, ohne Sprache, zum Reinhoeren auf ca. -20 dBFS RMS angehoben", None, None)]
        varianten += [(f"{nr}_{sid}_p{abs(int(p))}_d{abs(int(d))}.mp3", f"Pegel {p:g} dB, Ducking {d:g} dB", p, d)
                      for p in a.pegel for d in a.ducking]
        for datei, txt, p, d in varianten:
            tmp = os.path.join(a.ziel, "_tp.wav")
            T.wav_schreiben(tmp, solo if p is None else teppich_spur(a.werk, s, teil, dauer, p, d))
            t = T.mono_fuer_mix(tmp, H.SR)
            os.remove(tmp)
            y = (np.zeros_like(sp) if p is None else sp.copy())
            k = min(len(y), len(t))
            y[:k] += t[:k]
            z, gain = H.normieren(y, pw) if p is not None else (y * 10 ** ((-20 - 10 * np.log10(np.mean(y ** 2) + 1e-12)) / 20), 0)
            H.kodieren(z.astype(np.float32), os.path.join(a.ziel, datei), pw)
            zeilen.append(f"  {datei:40s} {txt}")
        zeilen.append("")
    with open(os.path.join(a.ziel, "liste.txt"), "w", encoding="utf-8") as f:
        f.write("\n".join(zeilen) + "\n")
    print("\n".join(zeilen))


if __name__ == "__main__":
    raise SystemExit(main())
