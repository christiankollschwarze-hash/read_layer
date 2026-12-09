"""STAGE 520 — Audio-Pruefungen (neu als Stage, GATE_KATALOG.md Zeile 520, Phase 2, 02.11.2026)
Funktion:     Macht aus der Rohfassung die Endfassung je Audiosprache und Spur: Hoerbuch fassungen/<lg>/audio/
              (Manifest 500) -> audio_final/, Hoerspiel fassungen/<lg>/hoerspiel/ (Manifest 510, nur Saetze mit
              Figurenanteil, Rest = audio_final/) -> hoerspiel_final/. Je Satz: Raender aus FA-Wortzeiten (MMS_FA,
              Modal mit CPU-Rueckfall) auf Rand vor/nach geschnitten, Tempo (atempo) einmal angewandt; je Kapitel:
              Lautheit auf LUFS-Ziel normiert, Spitzenpegel begrenzt (ffmpeg ebur128). Danach Sprachpruefung je
              Satz (Whisper: erkannte Sprache + CER gegen Sprechtext); gekippte Saetze -> bis 2x automatisch neu in
              500 bzw. 510, danach Hoerliste. Rohfassungen bleiben unberuehrt.
Wirkungsweise: Manifest work/520_pruefung_<lg>.json (Schluessel <spur>/<tid>): Eingangs-Hash (WAV 500/510 + Sprechtext
              + Tempo + Raender), FA-Raender (w0/w1, eigener Hash), Tempo, Rand, Dauer, Sprachergebnis (je Datei-Hash
              der Endfassung); meta.kapitel je <spur>/<kap> (Hash, LUFS vor/nach, Verstaerkung, Spitze). Nur geaenderte
              Saetze/Kapitel werden neu gebaut bzw. geprueft (geaenderte WAV -> automatisch neu).
Eingang:      fassungen/<lg>/audio + work/500_vertonung.json (Gate 500 frei), fassungen/<lg>/hoerspiel +
              work/510_overlay.json (Gate 510 frei), work/400_regie.json (Sprechtext, Lexikon wie 500), book.json
              (Bestellung, pruefung_regler).
Ausgabe:      fassungen/<lg>/audio_final/<tid>.wav, fassungen/<lg>/hoerspiel_final/<tid>.wav,
              work/520_pruefung_<lg>.json, work/520_hoerliste.json (gekippt / Verdacht / ohne FA / Kapitel ausserhalb).
Gate:         je Sprache x Spur: Spur bestellt, Gate 500/510 frei, WAV + Manifest aktuell fuer jeden Satz, ffmpeg/FA/
              Whisper verfuegbar, Mock im Live-Lauf = 0 -> sonst Stopp; gekippt = 0 nach Wiederholung, Verdacht <= 2 %,
              ohne FA-Raender <= 1 %, Rand <= 0,15 s, LUFS Ziel +- Toleranz, Spitze <= -1 dBTP -> sonst Mensch
              (Hoerliste); gleicher Name in >= 3 Verdachtssaetzen -> Hinweis (Ruecksprung 400). Mensch-Freigabe gilt bei
              gleichem ausgabe_hash.
Kosten:       usage_log Stage 520 (Modal-Sekunden FA + Whisper, je Sprache); CPU 0 $.
Regler:       book.json pruefung_regler: --tempo [LG=]F (Standard: Chatterbox Adapter-Tempo, Gemini 1,0), --vor/--nach S,
              --rand-max, --lufs, --lufs-tol, --peak-max, --fa modal|cpu, --fa-uebernahme-ms (50; Hoerspiel uebernimmt
              FA-Raender des Hoerbuch-Satzes bei |Dauer-Differenz| <= ms), Buendel: FA und Whisper je Lauf EINMAL fuer
              alle Sprachen x Spuren (08.12.2026), Kleinlaeufe < 20 Saetze lokal (spuren.lokal_unter), --sprache modal|cpu|aus, --stichprobe P (%),
              --stichprobe-art stimmen|prozent (Standard stimmen: je Stimme kuerzester/mittlerer/laengster Satz),
              --cer-verdacht, --p-min, --kurz-s, --verdacht-max, --ohne-fa-max, --versuche, --nachvertonen an|aus;
              Segment-Lautheit (pipeline/lautheit.py, 27.11.2026): --segment-lautheit an|aus (Standard aus; an -> peak_max
              hoechstens -3 dBTP, CSV work/520_lautheit_<lg>_<spur>.csv), --segment-lufs (-19), --segment-kurz-s (3),
              --segment-gain-max (10), --master an|aus (Kompression);
              dazu --satz ID (neu), --kapitel c001,c002, --lang, --spur hoerbuch|hoerspiel, --neu, --trocken;
              --annehmen ID --grund TEXT (mit --lang/--spur; Vermerk work/520_entscheidungen.json, gilt bei gleicher
              Endfassung).
Aufruf:       py -3.11 -m pipeline.s520_audio_pruefung <werk> [Regler] [--wer CK]
Exit: 0 auto, 2 Stopp, 3 Mensch, 1 Fehler.
"""
import argparse
import collections
import difflib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import tempfile
import time
import unicodedata
import wave

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from config import config
from pipeline import bestellung, gate, manifest, mock, status, usage_log
from pipeline import s420_sprecher as s420
from pipeline import s500_vertonung_gemini as s500
from pipeline import s502_vertonung_chatterbox as cb
from pipeline import s510_hoerspiel_hybrid as s510
from pipeline import lautheit as L

STAGE = "520"
SR = 24000
VERSION = 1
SCHNITT = 2                      # 21.11.2026: Raender ab Klangende/-anfang statt FA-Wortgrenze (Auslaute)
KLANG_DB = -40.0                 # Klang = Frame ueber Satzpegel (p95) -40 dB
KLANG_LUECKE = 0.08              # Luecke im Klang (Plosiv-Verschluss) bis 80 ms gehoert noch zum Wort
KLANG_NACH_MAX = 0.35            # Suche hinter dem FA-Wortende hoechstens 350 ms (kein Atmer)
KLANG_VOR_MAX = 0.20             # Suche vor dem FA-Wortanfang hoechstens 200 ms
SPUREN = ("hoerbuch", "hoerspiel")
QUELLE = {"hoerbuch": "500", "hoerspiel": "510"}
FINAL = {"hoerbuch": "audio_final", "hoerspiel": "hoerspiel_final"}
EIN, AUS = 0.01, 0.01            # Ein-/Ausblendung an den Raendern (s); Ende 10 ms (vorher 30, Auslaut)
GAIN_MAX = 20.0                  # dB
REGLER_STD = {"tempo": {}, "vor": 0.05, "nach": 0.12, "rand_max": 0.15, "lufs": -18.0, "lufs_tol": 1.0,
              "peak_max": -1.0, "fa": "modal", "sprache": "modal", "stichprobe": 100, "cer_verdacht": 0.35,
              # 05.12.2026 (CK): Whisper-Sprachpruefung je Stimme nur kuerzester, mittlerer, laengster Satz
              # ("stimmen"); "prozent" = alter Weg mit stichprobe %. 503 hoert ohnehin jeden Satz per Whisper.
              "stichprobe_art": "stimmen",
              "p_min": 0.5, "kurz_s": 1.0, "verdacht_max": 0.02, "ohne_fa_max": 0.01, "versuche": 2,
              "nachvertonen": False,      # 06.12.2026 (CK): kein stiller Neubau 500/510 -> Vorschlag im Befund
              # 08.12.2026 (CK): Hoerspiel-Satz uebernimmt die FA-Raender des Hoerbuch-Satzes, wenn die Roh-WAVs
              # hoechstens so viele ms auseinander liegen (0 = immer neu ausrichten)
              "fa_uebernahme_ms": 50,
              # AP Lautheit 27.11.2026 (pipeline/lautheit.py): Segmente vor dem Zusammenfuegen auf segment_lufs,
              # Kapitel-Mastering (Kompression + True-Peak-Limiter peak_max). Aus = bisheriger Weg, bitgleich.
              "segment_lautheit": False, "segment_lufs": -19.0, "segment_kurz_s": 3.0, "segment_gain_max": 10.0,
              "master": True}
SEGMENT_PEAK = -3.0              # peak_max, wenn segment_lautheit an und das Werk keinen eigenen Wert setzt
WHISPER_CPU = getattr(config, "WHISPER_CPU_MODELL", "small")


# ============================================================ Ablage
def pfad(werk, lg):
    return config.work_path(werk, f"520_pruefung_{lg}")


def final_dir(werk, lg, spur):
    return os.path.join(config.book_dir(werk), "fassungen", lg, FINAL[spur])


def hoerliste_pfad(werk):
    return os.path.join(config.work_dir(werk), "520_hoerliste.json")


def _json(p, leer=None):
    if not os.path.exists(p):
        return leer
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def entsch_pfad(werk):
    return os.path.join(config.work_dir(werk), "520_entscheidungen.json")


def annehmen(werk, lg, spur, ids, wer, grund):
    """Hoerliste annehmen (gekippt/Verdacht/ohne FA): Vermerk wer/wann/grund + datei_hash der Endfassung; gilt, solange
    die Endfassung gleich bleibt."""
    grund = " ".join(str(grund or "").split())
    if not grund:
        raise ValueError("--annehmen braucht --grund")
    if spur not in SPUREN:
        raise ValueError(f"Spur {spur!r}")
    m = manifest.Manifest(werk, f"520_pruefung_{lg}", stage=STAGE)
    d = _json(entsch_pfad(werk), {}) or {}
    for t in ids:
        k = f"{spur}/{t}"
        e = m.get(k) or {}
        if not e.get("datei_hash"):
            raise ValueError(f"{lg}/{k}: keine Endfassung im Manifest")
        d[f"{lg}/{k}"] = {"wer": wer, "wann": status.jetzt(), "grund": grund, "datei_hash": e["datei_hash"],
                          "stufe": (e.get("sprache") or {}).get("stufe"), "rand": bool(e.get("rand"))}
    manifest.json_atomar(entsch_pfad(werk), d, indent=1)
    return d


def kap_von(tid):
    return str(tid).split("_")[0]


# ============================================================ Audio
def tempo_anwenden(x, faktor):
    """atempo (ffmpeg, Tonhoehe bleibt); 1,0 = unveraendert."""
    if abs(float(faktor) - 1.0) < 1e-6 or not len(x):
        return x
    with tempfile.TemporaryDirectory() as d:
        q, z = os.path.join(d, "q.wav"), os.path.join(d, "z.wav")
        s510.schreiben(q, x)
        cb.atempo(q, z, faktor)
        return s510.lesen(z)


def lautheit(y):
    """(integrierte Lautheit LUFS, True Peak dBTP) per ffmpeg ebur128."""
    if not len(y):
        return -70.0, -70.0
    with tempfile.TemporaryDirectory() as d:
        q = os.path.join(d, "k.wav")
        s510.schreiben(q, y)
        r = subprocess.run(["ffmpeg", "-nostats", "-hide_banner", "-i", q, "-af", "ebur128=peak=true", "-f", "null", "-"],
                           capture_output=True, text=True, encoding="utf-8", errors="replace")
    t = r.stderr
    i = re.findall(r"I:\s+(-?[\d.]+|-inf) LUFS", t)
    p = re.findall(r"Peak:\s+(-?[\d.]+|-inf) dBFS", t)
    f = lambda v: -70.0 if (not v or v[-1] == "-inf") else max(-70.0, float(v[-1]))
    return f(i), f(p)


def begrenzen(y, grenze_db, halb_ms=2.0, spitzen=None, block_s=30.0):
    """Spitzenbegrenzer: Verstaerkung je Sample <= grenze/|y|, gegen Nachbarn (Minimum +-2w) und geglaettet
    (Mittel +-w) – an jeder Spitze bleibt die Verstaerkung <= noetig, ohne harte Spruenge.
    spitzen: optional |Spitze| je Sample (z. B. True Peak aus lautheit.true_peaks) statt |y|.
    Speicherschonend (08.12.2026, Thief 650 ArrayMemoryError): float32, scipy minimum_filter1d/uniform_filter1d,
    blockweise (block_s) mit Rand 3w – Ergebnis wie am Stueck; Bloecke ohne Spitze bleiben unberuehrt."""
    try:
        from scipy import ndimage as _ndi
    except ImportError:                       # ohne scipy (z. B. schlankes Modal-Image): bisherige Fassung
        return _begrenzen_alt(y, grenze_db, halb_ms, spitzen)
    lim = 10 ** (grenze_db / 20)
    n = len(y)
    if not n:
        return y
    w = max(1, int(halb_ms / 1000 * SR))
    rand, B = 3 * w, max(1, int(block_s * SR))
    quelle = y if spitzen is None else spitzen
    out = None
    for s0 in range(0, n, B):
        s1 = min(n, s0 + B)
        lo, hi = max(0, s0 - rand), min(n, s1 + rand)
        a = np.asarray(quelle[lo:hi], np.float32)
        a = np.abs(a) if spitzen is None else a
        if not len(a) or a.max() <= lim:
            continue
        g = np.minimum(np.float32(1.0), np.float32(lim) / np.maximum(a, np.float32(1e-9))).astype(np.float32)
        del a
        gm = _ndi.minimum_filter1d(g, size=4 * w + 1, mode="constant", cval=1.0)
        gs = _ndi.uniform_filter1d(gm, size=2 * w + 1, mode="constant", cval=1.0)
        if out is None:
            out = np.asarray(y, np.float32).copy()
        out[s0:s1] = np.asarray(y[s0:s1], np.float32) * gs[s0 - lo:s1 - lo]
    return y if out is None else out


def _begrenzen_alt(y, grenze_db, halb_ms=2.0, spitzen=None):
    """Bisherige Fassung (bis 08.12.2026) – nur fuer den Vergleichstest."""
    lim = 10 ** (grenze_db / 20)
    a = np.abs(y) if spitzen is None else np.asarray(spitzen, np.float32)
    if not len(y) or a.max() <= lim:
        return y
    w = max(1, int(halb_ms / 1000 * SR))
    g = np.minimum(1.0, lim / np.maximum(a, 1e-9)).astype(np.float32)
    pad = np.pad(g, (2 * w, 2 * w), constant_values=1.0)
    gm = g.copy()
    for k in range(4 * w + 1):
        np.minimum(gm, pad[k:k + len(g)], out=gm)
    c = np.concatenate([[0.0], np.cumsum(np.pad(gm, (w, w), constant_values=1.0), dtype=np.float64)])
    gs = ((c[2 * w + 1:] - c[:-(2 * w + 1)]) / (2 * w + 1)).astype(np.float32)
    return (y * gs).astype(np.float32)


def raender(zeit):
    """FA-Wortzeiten -> (erster Wortanfang, letztes Wortende) in s oder None."""
    z = [x for x in (zeit or []) if x]
    return (min(a for a, _ in z), max(b for _, b in z)) if z else None


def klang(x, w):
    """Klanganfang/-ende um die FA-Wortgrenzen (s). MMS_FA setzt das Wortende oft vor leise stimmlose Auslaute
    (-s/-t/-sch) und den Anfang hinter stimmlose Anlaute: ab der FA-Grenze nach aussen gehen, solange Klang
    (> p95 - 40 dB) folgt; Luecken bis 80 ms (Plosiv-Verschluss) zaehlen mit, Suche hoechstens 350 ms hinten /
    200 ms vorn (Atmer bleiben draussen)."""
    fr = int(0.005 * SR)
    n = len(x) // fr
    if n == 0:
        return w
    rms = np.sqrt((x[:n * fr].astype(np.float32).reshape(n, fr) ** 2).mean(1))
    i0, i1 = max(0, min(n - 1, int(w[0] / 0.005))), max(0, min(n - 1, int(w[1] / 0.005)))
    ref = float(np.percentile(rms[i0:i1 + 1], 95)) if i1 > i0 else float(rms.max())
    laut = rms > max(ref * 10 ** (KLANG_DB / 20), 1e-4)
    luecke = int(KLANG_LUECKE / 0.005)
    ende, still = w[1], 0
    for i in range(i1 + 1, min(n, i1 + 1 + int(KLANG_NACH_MAX / 0.005))):
        if laut[i]:
            ende, still = (i + 1) * 0.005, 0
        else:
            still += 1
            if still > luecke:
                break
    anf, still = w[0], 0
    for i in range(i0 - 1, max(-1, i0 - 1 - int(KLANG_VOR_MAX / 0.005)), -1):
        if laut[i]:
            anf, still = i * 0.005, 0
        else:
            still += 1
            if still > luecke:
                break
    return (min(anf, w[0]), max(ende, w[1]))


def schneiden(x, w, vor, nach, tempo, mit_start=False):
    """Satz auf Klanganteil schneiden; Raender so, dass sie nach dem Tempo vor/nach s betragen (gemessen ab
    Klanganfang/-ende, nicht ab FA-Wortgrenze – Auslaute bleiben ganz, 21.11.2026).
    mit_start: zusaetzlich Schnittanfang in s (Abbildung der Spannen auf die Endfassung, Segment-Lautheit)."""
    if not w:
        return (x, None, 0.0) if mit_start else (x, None)
    w = klang(x, w)
    a = max(0, int((w[0] - vor * tempo) * SR))
    b = min(len(x), int((w[1] + nach * tempo) * SR))
    if b - a < int(0.1 * SR):
        return (x, None, 0.0) if mit_start else (x, None)
    y = x[a:b].astype(np.float32).copy()
    fi, fo = min(int(EIN * SR), len(y)), min(int(AUS * SR), len(y))
    y[:fi] *= np.linspace(0, 1, fi, dtype=np.float32)
    y[len(y) - fo:] *= np.linspace(1, 0, fo, dtype=np.float32)
    r_vor = (w[0] - a / SR) / tempo
    r_nach = (b / SR - w[1]) / tempo
    rand = (round(r_vor, 3), round(r_nach, 3))
    return (y, rand, a / SR) if mit_start else (y, rand)


# ============================================================ Werkzeuge (patchbar)
def werkzeuge_pruefen(fa, sprache, brauche_fa, brauche_sprache):
    """Vor jeder Ausgabe: ffmpeg, FA (torch bzw. modal), Whisper (faster_whisper bzw. modal). -> [Fehlertexte]."""
    fe = []
    if not shutil.which("ffmpeg"):
        fe.append("ffmpeg fehlt")
    if brauche_fa:
        e = s510.aligner_pruefen(fa, False)
        if e:
            fe.append(f"FA ({fa}): {e}")
    if brauche_sprache and sprache != "aus":
        try:
            if sprache == "modal":
                import modal  # noqa: F401
            else:
                import faster_whisper  # noqa: F401
        except Exception as e:
            fe.append(f"Whisper ({sprache}): {type(e).__name__}: {str(e)[:80]}")
    return fe


def fa_zeiten(jobs, werk, lg, art):
    """jobs [(key, wav, woerter)] -> {key: [(t0, t1)|None]}; Modal mit CPU-Rueckfall, Modal-Sekunden geloggt."""
    if not jobs:
        return {}
    t0 = time.time()
    print(f"[520] Raender {lg}: Ausrichtung (FA, {art}) fuer {len(jobs)} Saetze ...", flush=True)
    out = s510.zeiten(jobs, werk, lg, art)
    print(f"[520] Raender {lg}: Ausrichtung fertig ({(time.time() - t0) / 60:.1f} min)", flush=True)
    from pipeline import spuren as SP
    if art == "modal" and not SP.lokal(len(jobs)):
        usage_log.log_gpu(werk, STAGE, time.time() - t0, extra={"sprache": lg, "teil": "fa"})
    return out


def _wav16(p):
    x = s510.lesen(p)
    n = int(round(len(x) * 16000 / SR))
    y = np.interp(np.linspace(0, len(x) - 1, n), np.arange(len(x)), x).astype(np.float32) if len(x) else x
    b = io.BytesIO()
    with wave.open(b, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes((np.clip(y, -1, 1) * 32767).astype("<i2").tobytes())
    return b.getvalue()


def _job_lg(j, lg):
    """Whisper-Job (key, wav) oder (key, wav, lg) -> (key, wav, lg)."""
    return (j[0], j[1], j[2] if len(j) > 2 else lg)


def sprache_cpu(jobs, lg):
    from faster_whisper import WhisperModel
    m = WhisperModel(WHISPER_CPU, device="cpu", compute_type="int8")
    out = {}
    for key, p, l2 in (_job_lg(j, lg) for j in jobs):
        out[key] = _whisper(m, io.BytesIO(_wav16(p)), l2)
    return out


def _whisper(m, quelle, lg):
    """Erkannte Sprache (frei) + Abschrift in der Zielsprache (fuer CER)."""
    from faster_whisper.audio import decode_audio
    a = decode_audio(quelle, sampling_rate=16000)
    segs, info = m.transcribe(a, language=None, beam_size=1, without_timestamps=True,
                              condition_on_previous_text=False, vad_filter=False)
    list(segs)
    probs = dict(info.all_language_probs or [])
    segs, _ = m.transcribe(a, language=lg, beam_size=1, without_timestamps=True,
                           condition_on_previous_text=False, vad_filter=False)
    return {"top": info.language, "p": round(float(probs.get(lg, 0.0)), 4),
            "text": " ".join(s.text.strip() for s in segs), "dauer": round(len(a) / 16000, 2)}


def sprache_modal(jobs, werk, lg):
    from gpu_sprache.sprache_modal import app, pruefen
    t0 = time.time()
    arbeit = [{"key": k, "wav": _wav16(p), "lg": l2} for k, p, l2 in (_job_lg(j, lg) for j in jobs)]
    out = {}
    with app.run():
        from pipeline import spuren as SP              # Modal-Grenze (10 Jobs, alle Stages)
        stuecke = SP.modal_stuecke(arbeit)
        print(f"[520] Whisper {lg} auf Modal: {len(arbeit)} Saetze "
              f"({', '.join(sorted({a['lg'] for a in arbeit}))}) in {len(stuecke)} Aufrufen ...", flush=True)
        for res in SP.modal_map(pruefen, stuecke):
            out.update(res)
    print(f"[520] Whisper {lg} fertig ({(time.time() - t0) / 60:.1f} min)", flush=True)
    usage_log.log_gpu(werk, STAGE, time.time() - t0, extra={"sprache": lg, "teil": "whisper"})
    return out


def sprache(jobs, werk, lg, art):
    """jobs [(key, wav)] -> {key: {top, p, text, dauer} | {fehler}}; Modal mit CPU-Rueckfall."""
    if not jobs:
        return {}
    from pipeline import spuren as SP
    if art == "modal" and SP.lokal(len(jobs)):
        print(f"[520] Whisper {lg}: {len(jobs)} Saetze lokal (CPU, unter {SP.lokal_unter()})", flush=True)
        art = "cpu"
    if art == "modal":
        try:
            return sprache_modal(jobs, werk, lg)
        except Exception as e:
            print(f"[520] Modal-Whisper nicht nutzbar -> CPU: {type(e).__name__}: {str(e)[:120]}")
    return sprache_cpu(jobs, lg)


# ============================================================ Sprachurteil
def _norm(s):
    s = unicodedata.normalize("NFKC", str(s or "")).lower().replace("ß", "ss")
    s = re.sub(r"[^\w\s]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def cer(soll, ist):
    a, b = _norm(soll), _norm(ist)
    if not a:
        return 0.0
    return round(1 - difflib.SequenceMatcher(None, a, b, autojunk=False).ratio(), 4)


def urteil(r, soll, lg, rg):
    """Whisper-Ergebnis -> (stufe ok|verdacht|gekippt, cer)."""
    if not r or r.get("fehler"):
        return "verdacht", None
    c = cer(soll, r.get("text"))
    kurz = (r.get("dauer") or 0) < float(rg["kurz_s"]) or len(_norm(soll).split()) < 3
    fremd = r.get("top") != lg and float(r.get("p") or 0) < float(rg["p_min"])
    if fremd and c is not None and c < float(rg["cer_verdacht"]):
        return "ok", c          # 06.12.2026: Text stimmt (englische Namen/Adressen im DE-Text) -> Spracherkennung irrt
    if fremd and not kurz:
        return "gekippt", c
    if fremd or c >= float(rg["cer_verdacht"]):
        return "verdacht", c
    return "ok", c


def stimmen_auswahl(soll, fig_von):
    """Je Stimme (Figur, sonst Erzaehler) der kuerzeste, mittlere (Median) und laengste Satz -> set(tids)."""
    gruppen = collections.defaultdict(list)
    for t, s in soll.items():
        if not s.get("fremd"):
            gruppen[fig_von.get(t) or "Erzaehler"].append(t)
    aus = set()
    for ts in gruppen.values():
        ts = sorted(ts, key=lambda t: (len(soll[t]["text"] or ""), t))
        aus.update({ts[0], ts[len(ts) // 2], ts[-1]})
    return aus


def figur_von(m5, lg, ids):
    """tid -> Stimme des Satzes: erste Figur (nicht Erzaehler) aus den 500-Spannen, sonst Erzaehler."""
    out = {}
    for t in ids:
        sp = ((m5.get(f"{lg}/{t}") if m5 else None) or {}).get("spannen") or []
        figs = [x.get("fig") for x in sp if x.get("fig") and x.get("fig") != "Erzaehler"]
        out[t] = figs[0] if figs else "Erzaehler"
    return out


def stichprobe(tid, prozent):
    if prozent >= 100:
        return True
    return int(manifest.hash_text(tid)[:6], 16) % 100 < prozent


def namen(saetze):
    """Grossgeschriebene Woerter (nicht am Satzanfang) in >= 3 Saetzen -> {name: n}."""
    z = collections.Counter()
    for s in saetze:
        w = re.findall(r"\w+", s or "")
        z.update({x for x in w[1:] if x[:1].isupper() and len(x) > 2})
    return {k: v for k, v in z.most_common(10) if v >= 3}


AUSSPRACHE_MIN = 2          # je Form mindestens so oft, damit "uneinheitlich" (Einzelfall = Whisper-Rauschen)
AUSSPRACHE_AEHNLICH = 0.6   # Mindest-Aehnlichkeit des Whisper-Ausschnitts zum Begriff
AUSSPRACHE_GLEICH = 1       # Formen mit hoechstens so vielen Buchstaben Abstand = Schreibvariante (zusammengefasst);
                            # 2 trennt Ferraio/Ferracho (i -> ch), 1 fasst Morel/Morell, Danglar/Danglas zusammen


def _abstand(a, b):
    """Levenshtein-Abstand (kurze Woerter)."""
    v = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        w = [i]
        for j, cb_ in enumerate(b, 1):
            w.append(min(v[j] + 1, w[j - 1] + 1, v[j - 1] + (ca != cb_)))
        v = w
    return v[-1]


def _grund(s):
    """_norm ohne Akzente (Whisper schreibt Dantès/Dantes beliebig)."""
    s = unicodedata.normalize("NFKD", _norm(s))
    return "".join(c for c in s if not unicodedata.combining(c))


def begriffe_aussprache(data, lg, lex):
    """Fremde Namen/Begriffe aus dem Profil (400_regie meta.profile): Figuren (Zielform) + Unuebersetztes, wie im
    Sprechtext (Lexikon angewandt). -> {Begriff: Sprechform}."""
    prof = (data.get("meta") or {}).get("profile") or {}
    out = {}
    for k, e in (prof.get("characters") or {}).items():
        n = (e.get(lg) if isinstance(e, dict) else None) or k
        out[n] = lex(n)
    for k in prof.get("untranslated") or {}:
        out[k] = lex(k)
    return {k: v for k, v in out.items() if _grund(v)}


def _form_im_asr(begriff, asr):
    """Ausschnitt der Whisper-Abschrift, der dem Begriff am naechsten kommt (gleich viele Woerter +-1). -> str|None"""
    b, w = _grund(begriff).split(), _grund(asr).split()
    best, form = 0.0, None
    for n in {max(1, len(b) - 1), len(b), len(b) + 1}:
        for i in range(len(w) - n + 1):
            kand = " ".join(w[i:i + n])
            r = difflib.SequenceMatcher(None, " ".join(b), kand, autojunk=False).ratio()
            if r > best:
                best, form = r, kand
    return form if best >= AUSSPRACHE_AEHNLICH else None


def aussprache_varianten(saetze, begriffe):
    """Werkweit je Begriff: wie hat Whisper ihn in den Saetzen gehoert, die ihn enthalten (27.11.2026, CK:
    "Porto-Ferrajo" 10x Ferraio, 5x Ferracho, 3x Ferrajo gehoert). saetze: {tid: (sprechtext, whisper_text)}.
    -> [{begriff, formen {form: n}, ids {form: [tid]}}] fuer Begriffe mit >= 2 Formen je >= AUSSPRACHE_MIN."""
    out = []
    for name, sprech in begriffe.items():
        muster = re.compile(r"(?<!\w)" + re.escape(_grund(sprech)) + r"(?!\w)")
        roh = collections.defaultdict(list)
        for t, (soll, ist) in saetze.items():
            if ist and muster.search(_grund(soll)):
                f = _form_im_asr(sprech, ist)
                if f:
                    roh[f.replace(" ", "")].append(t)     # Worttrennung ist Whisper-Sache, keine Aussprache
        formen = {}
        for f, ids in sorted(roh.items(), key=lambda x: -len(x[1])):
            gleich = next((h for h in formen if _abstand(h, f) <= AUSSPRACHE_GLEICH), None)
            formen.setdefault(gleich or f, []).extend(ids)
        haeufig = {f: ids for f, ids in formen.items() if len(ids) >= AUSSPRACHE_MIN}
        if len(haeufig) >= 2:
            out.append({"begriff": name, "formen": {f: len(ids) for f, ids in sorted(formen.items(),
                                                                                    key=lambda x: -len(x[1]))},
                        "ids": {f: ids[:5] for f, ids in haeufig.items()}})
    return out


# ============================================================ Regler
def _regler(roh):
    rg = json.loads(json.dumps(REGLER_STD))
    eigen = roh.get("pruefung_regler") or {}
    rg.update({k: v for k, v in eigen.items() if k in REGLER_STD})
    if rg["segment_lautheit"] and ("peak_max" not in eigen or float(rg["peak_max"]) > SEGMENT_PEAK):
        rg["peak_max"] = SEGMENT_PEAK
    return rg


def regler_anwenden(rg, aend):
    rg = dict(rg)
    for k, v in (aend or {}).items():
        if v is None:
            continue
        rg[k] = {**(rg.get(k) or {}), **v} if k == "tempo" else v
    return rg


def _regler_gueltig(rg):
    try:
        return (rg["fa"] in ("modal", "cpu") and rg["sprache"] in ("modal", "cpu", "aus")
                and all(0.5 <= float(v) <= 2.0 for v in (rg.get("tempo") or {}).values())
                and 0 <= float(rg["vor"]) <= float(rg["rand_max"]) and 0 <= float(rg["nach"]) <= float(rg["rand_max"])
                and -30 <= float(rg["lufs"]) <= -10 and 0 < float(rg["lufs_tol"]) <= 3
                and -6 <= float(rg["peak_max"]) <= 0 and 0 <= int(rg["stichprobe"]) <= 100
                and rg.get("stichprobe_art", "stimmen") in ("stimmen", "prozent")
                and 0 < float(rg["cer_verdacht"]) <= 1 and 0 <= float(rg["p_min"]) <= 1
                and 0 <= float(rg["verdacht_max"]) <= 1 and 0 <= float(rg["ohne_fa_max"]) <= 1
                and 0 <= int(rg["versuche"]) <= 3 and 0 <= float(rg.get("fa_uebernahme_ms", 50)) <= 500
                and isinstance(rg["segment_lautheit"], bool) and isinstance(rg["master"], bool)
                and -30 <= float(rg["segment_lufs"]) <= -10 and 0.5 <= float(rg["segment_kurz_s"]) <= 10
                and 0 <= float(rg["segment_gain_max"]) <= 20)
    except (KeyError, TypeError, ValueError):
        return False


def tempo_fuer(rg, lg, m5):
    """Regler je Sprache bzw. '*'; sonst Chatterbox -> Adapter-Tempo, Gemini -> 1,0 (Engine aus Manifest 500)."""
    t = (rg.get("tempo") or {}).get(lg)
    if t is None:
        t = (rg.get("tempo") or {}).get("*")
    if t is None:
        js = (m5.meta.get("je_sprache") or {}).get(lg) or {}
        t = cb.lora_werte((js.get("adapter") or {}).get("name"))[1] if js.get("engine") == "chatterbox" else 1.0
    return float(t)


# ============================================================ Lauf
def _spuren(b):
    """{lg: [spur]}: Hoerbuchspur je Audiosprache (500), Hoerspielspur je Hoerspiel-Sprache (510)."""
    out = {lg: ["hoerbuch"] for lg in s500._stufen(b)}
    for lg in s420._ziele(b):
        out.setdefault(lg, ["hoerbuch"]).append("hoerspiel")
    return out


def _quellen(werk):
    m5, _ = s500._manifest(werk, False)
    m51 = manifest.Manifest(werk, "510_overlay", stage="510") \
        if os.path.exists(config.work_path(werk, "510_overlay")) else None
    return {"hoerbuch": m5, "hoerspiel": m51}


def nachvertonen(werk, spur, lg, ids, wer):
    """Gekippte Saetze in 500 bzw. 510 neu erzeugen. -> Ergebnis der Stage (auto/mensch/stopp)."""
    mod = s500 if spur == "hoerbuch" else s510
    g = mod.run(werk, wer=wer, saetze=sorted(ids), nur_lang=lg)
    return (g.ergebnis or {}).get("ergebnis")


def run(werk, wer=None, regler=None, saetze=None, kapitel=None, nur_lang=None, nur_spur=None, neu=False, trocken=False):
    wer = wer or "pipeline"
    g = gate.Gate(werk, STAGE, ruecksprung="520", wer=wer)
    b = bestellung.lesen(werk)
    rg = _regler(dict(b.roh))
    if regler and any(v is not None for v in regler.values()):
        rg = regler_anwenden(rg, regler)
        if rg.get("segment_lautheit") and float(rg["peak_max"]) > SEGMENT_PEAK:
            rg["peak_max"] = SEGMENT_PEAK
        if not trocken:
            b = bestellung.feld_setzen(werk, pruefung_regler=rg)
    sp = _spuren(b)
    sp_alle = dict(sp)
    if nur_lang:
        sp = {k: v for k, v in sp.items() if k == nur_lang}
    if nur_spur:
        sp = {k: [s for s in v if s == nur_spur] for k, v in sp.items()}
    g.metrik("spuren", sp)
    g.metrik("regler", rg)
    ip = config.work_path(werk, "400_regie")
    ok = g.pflicht("audio", any(sp.values()), ruecksprung="095", text="Audio (Hoerbuch/Hoerspiel) bestellt")
    ok = g.pflicht("eingang", os.path.exists(ip), ruecksprung="400", text="400_regie.json vorhanden") and ok
    ok = g.pflicht("regler", _regler_gueltig(rg), wert=rg, text="Regler im Bereich") and ok
    vor = {"500"} | ({"510"} if any("hoerspiel" in v for v in sp.values()) else set())
    for v in sorted(vor):
        z = status.zustand(werk, v)
        if trocken:
            g.hinweis(f"gate_{v}", z in status.FREI, text=f"Gate {v}: {z}")
        else:
            ok = g.pflicht(f"gate_{v}", z in status.FREI, wert=z, ruecksprung=v, text=f"Gate {v} frei ({z})") and ok
    if not ok:
        g.entscheide(schreiben=not trocken)
        return g
    data = _json(ip)
    q = _quellen(werk)
    saetze, kap = set(saetze or []), set(kapitel or [])
    teil = bool(saetze or kap or nur_lang or nur_spur or trocken)

    # ---- Planung
    plan = {}
    for lg in sorted(sp):
        units, _ = s500.einheiten(data, lg)
        lex, _ = s500._lexikon(werk, lg)
        tts = {u["id"]: lex(u["text"]) for u in units}
        tempo = tempo_fuer(rg, lg, q["hoerbuch"])
        m = manifest.Manifest(werk, f"520_pruefung_{lg}", stage=STAGE)
        for spur in sp[lg]:
            mq = q[spur]
            if spur == "hoerspiel":
                ids = [u["id"] for u in units if mq and f"{lg}/{u['id']}" in mq.eintraege]
            else:
                ids = [u["id"] for u in units]
            fehlt, mocks, soll = [], 0, {}
            for t in ids:
                k = f"{lg}/{t}"
                e = (mq.get(k) if mq else None) or {}
                if not e or not mq.datei_aktuell(k):
                    fehlt.append(t)
                    continue
                if e.get("q") == "mock":
                    mocks += 1
                soll[t] = {"quelle": mq._abs(e["datei"]), "q_hash": e["datei_hash"], "text": tts[t],
                           "fremd": ((data.get("content") or {}).get(t) or {}).get("sprache_satz"),
                           "fa": manifest.hash_obj({"d": e["datei_hash"], "t": tts[t], "v": VERSION}),
                           "ein": manifest.hash_obj({"d": e["datei_hash"], "t": tts[t], "tempo": tempo,
                                                     "r": [rg["vor"], rg["nach"]], "v": VERSION, "s": SCHNITT})}
            auswahl = {t for t in ids if kap_von(t) in kap or t in saetze} if (kap or saetze) else None
            plan[(lg, spur)] = {"m": m, "ids": ids, "fehlt": fehlt, "mock": mocks, "soll": soll, "tempo": tempo,
                                "auswahl": auswahl, "begriffe": begriffe_aussprache(data, lg, lex),
                                "stimmen": stimmen_auswahl(soll, figur_von(q["hoerbuch"], lg, ids))}

    # ---- Werkzeuge vor jeder Ausgabe
    def offen_fa(p, lg, spur):
        m = p["m"]
        return [t for t in p["soll"] if neu or t in saetze
                or ((m.get(f"{spur}/{t}") or {}).get("fa_hash") != p["soll"][t]["fa"])]
    brauche_fa = any(offen_fa(p, lg, spur) for (lg, spur), p in plan.items())
    fe = werkzeuge_pruefen(rg["fa"], rg["sprache"], brauche_fa, True)
    if trocken:
        for x in fe:
            g.hinweis("werkzeug", False, text=f"Werkzeug fehlt: {x} (live Stopp)")
    elif fe:
        g.pflicht("werkzeug", False, wert=fe, ruecksprung="520", text="Werkzeuge verfuegbar – " + "; ".join(fe))
        g.entscheide(schreiben=True)
        return g

    # ---- Bauen + Pruefen, gekippte Saetze bis rg['versuche'] x neu in 500/510
    hoer, je = {}, {}
    nachvertont = collections.defaultdict(set)
    # 08.12.2026 (CK): ein Container-Start je Phase – FA fuer alle Spuren, dann Bauen (lokal), dann Whisper fuer alle
    buendel = {}
    if not trocken:
        fa_v, fa_q, fa_info = _fa_buendel(werk, plan, rg, saetze, neu)
        buendel.update(fa_info)
        for (lg, spur), p in plan.items():
            _bauen(werk, lg, spur, p, rg, saetze, kap, neu, fa_vorab=fa_v.get((lg, spur)) or {},
                   fa_quelle=fa_q.get((lg, spur)))
        t_w = time.time()
        sp_v = _sprache_buendel(werk, plan, rg)
        buendel["whisper_saetze"] = sum(len(v) for v in sp_v.values())
        buendel["whisper_min"] = round((time.time() - t_w) / 60, 2)
        g.metrik("buendel", buendel)
    for (lg, spur), p in plan.items():
        if trocken:
            nfa = len(offen_fa(p, lg, spur))
            je[f"{lg}/{spur}"] = {"saetze": len(p["ids"]), "fehlt": len(p["fehlt"]), "fa_offen": nfa,
                                  "tempo": p["tempo"]}
            g.hinweis(f"abdeckung_{lg}_{spur}", not p["fehlt"], wert=len(p["fehlt"]),
                      text=f"{lg}/{spur}: {len(p['ids']) - len(p['fehlt'])}/{len(p['ids'])} Saetze mit aktueller "
                           f"Roh-WAV ({QUELLE[spur]}); FA offen {nfa}; Tempo {p['tempo']}")
            continue
        runde, erst = 0, True
        while True:
            if not erst or p.pop("neu_quellen", False):   # Nachrunde bzw. Quellen nach Hoerbuch-Nachvertonung neu
                _bauen(werk, lg, spur, p, rg, saetze, kap, neu)
            erst = False
            gek = _sprache_pruefen(werk, lg, spur, p, rg, res_vorab=sp_v.get((lg, spur)))
            n_vt = p["m"].meta.setdefault("nachvertont", {})
            wieder = sorted(t for t in gek if n_vt.get(f"{spur}/{t}", 0) < int(rg["versuche"]))
            if not (wieder and rg.get("nachvertonen") and runde < int(rg["versuche"])):
                break
            runde += 1
            for t in wieder:
                n_vt[f"{spur}/{t}"] = n_vt.get(f"{spur}/{t}", 0) + 1
            p["m"].speichern()
            erg = nachvertonen(werk, spur, lg, wieder, wer)
            nachvertont[(lg, spur)] |= set(wieder)
            if erg != "auto":
                g.hinweis(f"nachvertonen_{lg}_{spur}", False, wert=len(wieder), text=f"{lg}/{spur}: Nachvertonung "
                          f"{QUELLE[spur]} -> {erg} (Gate {QUELLE[spur]} pruefen, z. B. Kostenfreigabe) – "
                          f"{len(wieder)} gekippte Saetze bleiben")
                break
            q = _quellen(werk)
            _soll_neu(p, q[spur], lg, rg)
            if spur == "hoerbuch" and (lg, "hoerspiel") in plan:
                betr = nachvertont[(lg, spur)] & set((plan[(lg, "hoerspiel")]["ids"]))
                if betr:
                    nachvertonen(werk, "hoerspiel", lg, betr, wer)
                    _soll_neu(plan[(lg, "hoerspiel")], _quellen(werk)["hoerspiel"], lg, rg)
                    plan[(lg, "hoerspiel")]["neu_quellen"] = True
        je[f"{lg}/{spur}"] = {"saetze": len(p["ids"]), "tempo": p["tempo"],
                              "nachvertont": len(nachvertont[(lg, spur)])}
    for (lg, spur), p in plan.items():
        hoer.setdefault(lg, {})[spur] = _gate_spur(g, werk, lg, spur, p, rg, trocken, teil)
    n_mock = sum(p["mock"] for p in plan.values())
    g.mock(n_mock, ruecksprung="500")
    alle = {f"{lg}/{spur}/{t}": (p["m"].get(f"{spur}/{t}") or {}).get("datei_hash")
            for (lg, spur), p in plan.items() for t in p["ids"]}
    # 06.12.2026: Teillauf (--lang) -> uebrige Sprachen aus ihrem Manifest, damit der Hash zum Volllauf passt
    for lg in sp_alle:
        if lg in sp:
            continue
        mx = manifest.Manifest(werk, f"520_pruefung_{lg}", stage=STAGE)
        for k in mx.eintraege:
            if k.split("/", 1)[0] in sp_alle[lg]:
                alle[f"{lg}/{k}"] = (mx.get(k) or {}).get("datei_hash")
    aus_hash = manifest.hash_obj(alle)
    g.metrik("ausgabe_hash", aus_hash)
    g.metrik("je_spur", je)
    st0 = status.vor_lauf(werk, STAGE)
    if st0.get("zustand") == "frei" and (st0.get("gate") or {}).get("ergebnis") == "mensch" \
            and (st0.get("metriken") or {}).get("ausgabe_hash") == aus_hash:
        for x in g.pruefungen:
            if not x["ok"] and x["bei_fehler"] == "mensch":
                x["bei_fehler"] = "hinweis"
                x["text"] = (x.get("text") or x["name"]) + " [Mensch-Freigabe gilt, Endfassung unveraendert]"
    if not trocken:
        for p in {id(p["m"]): p for p in plan.values()}.values():
            p["m"].meta.update({"regler": rg, "version": VERSION})
            p["m"].speichern()
        manifest.json_atomar(hoerliste_pfad(werk), hoer, indent=1)
    g.entscheide(schreiben=not trocken)
    g.hoerliste = hoer
    return g


def _soll_neu(p, mq, lg, rg):
    """Nach Nachvertonung: Eingaenge der Spur neu einlesen."""
    for t in list(p["soll"]):
        k = f"{lg}/{t}"
        e = (mq.get(k) if mq else None) or {}
        if not e or not mq.datei_aktuell(k):
            p["soll"].pop(t)
            p["fehlt"].append(t)
            continue
        s = p["soll"][t]
        s.update(quelle=mq._abs(e["datei"]), q_hash=e["datei_hash"],
                 fa=manifest.hash_obj({"d": e["datei_hash"], "t": s["text"], "v": VERSION}),
                 ein=manifest.hash_obj({"d": e["datei_hash"], "t": s["text"], "tempo": p["tempo"],
                                        "r": [rg["vor"], rg["nach"]], "v": VERSION, "s": SCHNITT}))


# ============================================================ Segment-Lautheit (AP Lautheit 27.11.2026)
def lautheit_csv(werk, lg, spur):
    return os.path.join(config.work_dir(werk), f"520_lautheit_{lg}_{spur}.csv")


def segment_kontext(werk, lg, spur, rg, quellen=None):
    """Spannen-Quellen (500/510), Offset-Tabelle und Offsets je Beitrag (430) fuer eine Sprache x Spur."""
    q = quellen or _quellen(werk)
    tab = L.offset_tabelle(bestellung.lesen(werk).roh)
    return {"lg": lg, "spur": spur, "m5": q["hoerbuch"], "m51": q["hoerspiel"], "tab": tab,
            "off": L.offsets_laden(werk, lg, tab)}


def _e(m, k):
    return (m.get(k) if m else None) or {}


def seg_spannen(seg, t, dauer_s):
    k = f"{seg['lg']}/{t}"
    if seg["spur"] == "hoerbuch":
        return L.spannen_hoerbuch(_e(seg["m5"], k), dauer_s)
    return L.spannen_hoerspiel(_e(seg["m5"], k), _e(seg["m51"], k), dauer_s)


def seg_hash(seg, tids, rg):
    """Eingang der Segment-Lautheit je Kapitel: Regler, Offsets, Spannen 500/510."""
    k = lambda t: f"{seg['lg']}/{t}"
    sp = [(t, _e(seg["m5"], k(t)).get("spannen"), _e(seg["m51"], k(t)).get("schnitt") if seg["spur"] == "hoerspiel"
           else None) for t in tids]
    ids = {s["id"] for _t, s5, _s in sp for s in (s5 or [])}
    return manifest.hash_obj({"r": [rg[x] for x in ("segment_lufs", "segment_kurz_s", "segment_gain_max", "master")],
                              "tab": seg["tab"], "kal": getattr(config, "LAUTHEIT_KALIB_STD", 2.5),
                              "komp": getattr(config, "LAUTHEIT_KOMPRESSOR", {}),
                              "off": {i: v for i, v in seg["off"].items() if i in ids}, "sp": sp, "v": L.VERSION})


def segmente_kapitel(seg, roh_x, rg):
    """{tid: Roh-WAV} eines Kapitels -> ({tid: normiert}, info {kal, saetze: {tid: {prot, vor, seg, spannen}}})."""
    sp = {t: seg_spannen(seg, t, len(x) / SR) for t, x in roh_x.items()}
    stuecke = [(s["fig"], x[int(s["a"] * SR):int(s["b"] * SR)]) for t, x in roh_x.items() for s in sp[t]]
    kal = L.kalibrierung(stuecke, float(rg["segment_kurz_s"]))
    out, saetze = {}, {}
    for t, x in roh_x.items():
        y, prot = L.segmente_normieren(x, sp[t], kal, seg["off"], rg)
        out[t] = y
        saetze[t] = {"prot": prot, "vor": x, "seg": y, "spannen": sp[t]}
    return out, {"kal": kal, "saetze": saetze}


def segment_report(k, tids, sp_info, stuecke, info, ges, tempo, rg):
    """CSV-Zeilen eines Kapitels: je Segment vorher (roh), nach Segmentnorm (roh), nach Master (Endfassung:
    Spanne -> (t - Schnittanfang) / Tempo)."""
    segs, pos = [], 0
    for t in tids:
        n = len(stuecke[t])
        st = info[t].get("start") or 0.0
        s_t = sp_info["saetze"][t]
        for s in s_t["spannen"]:
            a, b = int(s["a"] * SR), int(s["b"] * SR)
            ma = pos + max(0, min(n, int((s["a"] - st) / tempo * SR)))
            mb = pos + max(0, min(n, int((s["b"] - st) / tempo * SR)))
            segs.append({"fig": s["fig"], "vor": s_t["vor"][a:b], "seg": s_t["seg"][a:b], "master": ges[ma:mb]})
        pos += n
    return L.report_zeilen(k, segs, sp_info["kal"], rg)


def _fa_jobs(p, spur, saetze, neu):
    """Offene FA-Saetze einer Spur: [(tid, roh_wav, woerter)]."""
    m, jobs = p["m"], []
    for t, s in p["soll"].items():
        e = m.get(f"{spur}/{t}") or {}
        if neu or t in saetze or e.get("fa_hash") != s["fa"]:
            jobs.append((t, s["quelle"], s510.woerter(s["text"])))
    return jobs


def _wav_dauer(p):
    try:
        with wave.open(p, "rb") as w:
            return w.getnframes() / float(w.getframerate() or SR)
    except (OSError, wave.Error, EOFError):
        return None


def _fa_buendel(werk, plan, rg, saetze, neu):
    """FA fuer ALLE Sprachen x Spuren in einem Lauf (eine Modal-Sitzung statt je Spur; CK 08.12.2026).
    Hoerspiel-Saetze uebernehmen die Raender des Hoerbuch-Satzes, wenn |Dauer Hoerspiel - Hoerbuch| <= fa_uebernahme_ms.
    -> ({(lg, spur): {tid: (w0, w1) | None}}, {(lg, spur): {tid: 'hoerbuch'}}, info)."""
    tol = float(rg.get("fa_uebernahme_ms", 50) or 0) / 1000.0
    alle, uebern = [], {}
    for (lg, spur), p in plan.items():
        jobs = _fa_jobs(p, spur, saetze, neu)
        pb = plan.get((lg, "hoerbuch")) if spur == "hoerspiel" else None
        for t, q, w in jobs:
            if pb and tol > 0 and t in pb["soll"]:
                d1, d2 = _wav_dauer(q), _wav_dauer(pb["soll"][t]["quelle"])
                if d1 is not None and d2 is not None and abs(d1 - d2) <= tol:
                    uebern.setdefault((lg, spur), {})[t] = (q, w)
                    continue
            alle.append((f"{lg}|{spur}|{t}", q, w))
    out = {k: {} for k in plan}
    t0 = time.time()
    if alle:
        from pipeline import spuren as _SP
        print(f"[520] FA-Buendel: {len(alle)} Saetze ueber "
              f"{len({k.rsplit('|', 1)[0] for k, _, _ in alle})} Spur(en) in einem Lauf, erwartet "
              f"~{_SP.modal_schaetzung(len(alle), 'fa')} min "
              f"(inkl. Anlauf)", flush=True)
        zeit = fa_zeiten(alle, werk, "alle", rg["fa"])
        for k, _, _ in alle:
            lg, spur, t = k.split("|", 2)
            out[(lg, spur)][t] = raender(zeit.get(k))
    # Uebernahme aus dem Hoerbuch (neu ausgerichtet oder aktuell im Manifest)
    quelle, nach = {}, []
    for (lg, spur), xs in uebern.items():
        pb = plan[(lg, "hoerbuch")]
        for t, (q, w) in xs.items():
            if t in out[(lg, "hoerbuch")]:
                r = out[(lg, "hoerbuch")][t]
            else:
                e = pb["m"].get(f"hoerbuch/{t}") or {}
                r = tuple(e["w"]) if e.get("w") and e.get("fa_hash") == pb["soll"][t]["fa"] else None
            if r:
                out[(lg, spur)][t] = r
                quelle.setdefault((lg, spur), {})[t] = "hoerbuch"
            else:
                nach.append((f"{lg}|{spur}|{t}", q, w))
    if nach:                                       # Hoerbuch ohne Raender -> diese Hoerspiel-Saetze selbst ausrichten
        zeit = fa_zeiten(nach, werk, "alle", rg["fa"])
        for k, _, _ in nach:
            lg, spur, t = k.split("|", 2)
            out[(lg, spur)][t] = raender(zeit.get(k))
    info = {"fa_saetze": len(alle) + len(nach), "fa_uebernommen": sum(len(v) for v in quelle.values()),
            "fa_min": round((time.time() - t0) / 60, 2)}
    return out, quelle, info


def _bauen(werk, lg, spur, p, rg, saetze, kap, neu, fa_vorab=None, fa_quelle=None):
    """FA fuer offene Saetze, dann je betroffenem Kapitel: schneiden, Tempo, Lautheit -> Endfassung.
    fa_vorab {tid: raender}: Ergebnis aus _fa_buendel (dann keine eigene Ausrichtung)."""
    m, soll, tempo = p["m"], p["soll"], p["tempo"]
    zd = final_dir(werk, lg, spur)
    fa_quelle = fa_quelle or {}
    # FA-Raender
    jobs = _fa_jobs(p, spur, saetze, neu)
    if fa_vorab is None:
        zeit = fa_zeiten(jobs, werk, lg, rg["fa"]) if jobs else {}
        fa = {t: raender(zeit.get(t)) for t, _, _ in jobs}
    else:
        fa = {t: fa_vorab.get(t) for t, _, _ in jobs}
    # Kapitel
    kapitel = collections.OrderedDict()
    for t in p["ids"]:
        if t in soll:
            kapitel.setdefault(kap_von(t), []).append(t)
    km = m.meta.setdefault("kapitel", {})
    m_sperre = threading.Lock()                     # Manifest: Eintraege + Speichern je Kapitel unter Sperre
    seg = segment_kontext(werk, lg, spur, rg) if rg.get("segment_lautheit") else None
    report = {}
    offen_k = []
    for k, tids in kapitel.items():
        if kap and k not in kap and not (set(tids) & saetze):
            continue
        hk = {"s": [(t, soll[t]["ein"]) for t in tids],
              "l": [rg["lufs"], rg["peak_max"]], "v": VERSION, "schnitt": SCHNITT}
        if seg:                                      # nur wenn an: Altwerke behalten ihren Kapitel-Hash
            hk["seg"] = seg_hash(seg, tids, rg)
        kh = manifest.hash_obj(hk)
        alt = km.get(f"{spur}/{k}") or {}
        aktuell = all(m.get(f"{spur}/{t}") and m.datei_aktuell(f"{spur}/{t}") for t in tids)
        if alt.get("hash") == kh and aktuell and not neu and not (set(tids) & saetze) and not (set(tids) & set(fa)):
            continue
        offen_k.append((k, tids, kh))

    def kapitel_job(a):
        """Ein Kapitel (eine Spur): schneiden, Tempo (ffmpeg je Satz), Lautheit -> Endfassungen; sichert sofort."""
        k, tids, kh = a
        stuecke, info = {}, {}
        roh_x = {t: s510.lesen(soll[t]["quelle"]) for t in tids}
        if seg:
            roh_x, sp_info = segmente_kapitel(seg, roh_x, rg)
        for t in tids:
            e = m.get(f"{spur}/{t}") or {}
            w = fa[t] if t in fa else (tuple(e["w"]) if e.get("w") else None)
            y, rand, start = schneiden(roh_x[t], w, float(rg["vor"]), float(rg["nach"]), tempo, mit_start=True)
            y = tempo_anwenden(y, tempo)
            stuecke[t] = y
            info[t] = {"w": list(w) if w else None, "rand": rand, "start": start}
        roh = np.concatenate([stuecke[t] for t in tids]) if tids else np.zeros(0, np.float32)
        seg_meta = None
        if seg:
            ges, mi = L.mastern(roh, float(rg["lufs"]), float(rg["peak_max"]), rg)
            lu, gain, lu2, pk2, begrenzt = mi["lufs_vor"], mi["gain_db"], mi["lufs"], mi["peak"], mi["begrenzt"]
            report[k] = segment_report(k, tids, sp_info, stuecke, info, ges, tempo, rg)
            seg_meta = {"segmente": sum(len(v["prot"]) for v in sp_info["saetze"].values()),
                        "kalibrierung": round(sp_info["kal"].get(None, 0.0), 2), "kompression": mi["kompression"],
                        "peak_vor": mi["peak_vor"]}
        else:
            lu, pk = lautheit(roh)
            gain = max(-GAIN_MAX, min(GAIN_MAX, float(rg["lufs"]) - lu))
            ges = roh * 10 ** (gain / 20)
            begrenzt = pk + gain > float(rg["peak_max"])
            if begrenzt:
                ges = begrenzen(ges, float(rg["peak_max"]) - 1.0)
            lu2, pk2 = lautheit(ges)
            grenze = float(rg["peak_max"])
            for _ in range(3):          # 06.12.2026: True Peak (Messung ebur128) sicher <= peak_max, z. B. VC-Hoerspiel
                if pk2 <= float(rg["peak_max"]):
                    break
                begrenzt = True
                grenze -= (pk2 - float(rg["peak_max"])) + 0.1
                ges = L.tp_begrenzen(ges, grenze)
                lu2, pk2 = lautheit(ges)
        pos, neu_e = 0, []
        for t in tids:
            y = ges[pos:pos + len(stuecke[t])]
            pos += len(stuecke[t])
            z = os.path.join(zd, f"{t}.wav")
            s510.schreiben(z, y)
            neu_e.append((t, z, round(len(y) / SR, 3)))
        with m_sperre:
            for t, z, dauer in neu_e:
                alt_e = m.get(f"{spur}/{t}") or {}
                fq = fa_quelle.get(t) if t in fa else (alt_e.get("fa_quelle") if alt_e.get("fa_hash") == soll[t]["fa"]
                                                       else None)
                m.setzen(f"{spur}/{t}", soll[t]["ein"], datei=z, fa_hash=soll[t]["fa"], w=info[t]["w"],
                         rand=info[t]["rand"], tempo=tempo, quelle_hash=soll[t]["q_hash"], kapitel=k,
                         dauer=dauer, sprache=alt_e.get("sprache"), **({"fa_quelle": fq} if fq else {}))
            km[f"{spur}/{k}"] = {"hash": kh, "lufs_vor": round(lu, 2), "gain_db": round(gain, 2), "begrenzt": begrenzt,
                                 "lufs": round(lu2, 2), "peak": round(pk2, 2), "saetze": len(tids)}
            if seg_meta:
                km[f"{spur}/{k}"].update(segment=seg_meta, master=True)
            m.speichern()

    from pipeline import spuren as SP
    SP.parallel(werk, STAGE, offen_k, kapitel_job, SP.anzahl(stage=STAGE), einheit=f"Kapitel {lg}/{spur}",
                gewicht=[len(tids) for _k, tids, _h in offen_k])
    if seg and report:
        L.csv_schreiben(lautheit_csv(werk, lg, spur), [z for k in sorted(report) for z in report[k]],
                        ersetzt_kapitel=list(report))
    # Verwaiste Endfassungen (Satz nicht mehr in der Spur)
    for key in [k for k in m.eintraege if k.startswith(f"{spur}/")]:
        t = key.split("/", 1)[1]
        if t not in p["ids"]:
            d = m._abs((m.get(key) or {}).get("datei") or "")
            if d and os.path.exists(d):
                os.remove(d)
            m.entfernen(key)
    m.speichern()


def _sprache_jobs(p, spur, rg):
    """Whisper-Jobs einer Spur: [(tid, endfassung)] – nur neue Datei-Hashes, Stichprobe, ohne Fremdsaetze."""
    m, jobs = p["m"], []
    nach_stimme = rg.get("stichprobe_art", "stimmen") == "stimmen"
    for t in p["soll"]:
        e = m.get(f"{spur}/{t}") or {}
        dabei = t in (p.get("stimmen") or ()) if nach_stimme else stichprobe(t, int(rg["stichprobe"]))
        if not e or not dabei or p["soll"][t].get("fremd"):
            continue
        if (e.get("sprache") or {}).get("datei_hash") != e.get("datei_hash"):
            jobs.append((t, m._abs(e["datei"])))
    return jobs


def _sprache_buendel(werk, plan, rg):
    """Whisper fuer ALLE Sprachen x Spuren in einem Lauf (CK 08.12.2026). -> {(lg, spur): {tid: (datei_hash, r)}}."""
    if rg["sprache"] == "aus":
        return {}
    alle, hs = [], {}
    for (lg, spur), p in plan.items():
        for t, pf in _sprache_jobs(p, spur, rg):
            k = f"{lg}|{spur}|{t}"
            alle.append((k, pf, lg))
            hs[k] = (p["m"].get(f"{spur}/{t}") or {}).get("datei_hash")
    if not alle:
        return {}
    from pipeline import spuren as SP
    print(f"[520] Whisper-Buendel: {len(alle)} Saetze, erwartet ~{SP.modal_schaetzung(len(alle), 'whisper')} min "
          f"(inkl. Anlauf)", flush=True)
    res = sprache(alle, werk, "alle", rg["sprache"])      # eine Sitzung, Sprache je Eintrag
    out = {}
    for k, _, _ in alle:
        lg, spur, t = k.split("|", 2)
        out.setdefault((lg, spur), {})[t] = (hs[k], res.get(k) or {"fehler": "kein Ergebnis"})
    return out


def _sprache_pruefen(werk, lg, spur, p, rg, res_vorab=None):
    """Whisper je Endfassung (nur neue Datei-Hashes, Stichprobe); -> gekippte tids.
    res_vorab {tid: (datei_hash, ergebnis)} aus _sprache_buendel – gilt nur bei gleichem Datei-Hash."""
    m = p["m"]
    if rg["sprache"] == "aus":
        return []
    jobs = []
    nach_stimme = rg.get("stichprobe_art", "stimmen") == "stimmen"
    for t in p["soll"]:
        e = m.get(f"{spur}/{t}") or {}
        dabei = t in (p.get("stimmen") or ()) if nach_stimme else stichprobe(t, int(rg["stichprobe"]))
        if not e or not dabei or p["soll"][t].get("fremd"):
            continue                                    # Fremdsatz (120 behalten): Whisper-Sprachpruefung entfaellt
        if (e.get("sprache") or {}).get("datei_hash") != e.get("datei_hash"):
            jobs.append((t, m._abs(e["datei"])))
    # 06.12.2026: vorhandene Whisper-Ergebnisse nach der aktuellen Regel neu bewerten (ohne neuen Whisper-Lauf)
    neu_j = {t for t, _ in jobs}
    for t in p["soll"]:
        e = m.get(f"{spur}/{t}") or {}
        sx = e.get("sprache") or {}
        if t in neu_j or not sx or sx.get("datei_hash") != e.get("datei_hash") or sx.get("stufe") not in ("gekippt", "verdacht"):
            continue
        st, c = urteil({"text": sx.get("text"), "top": sx.get("top"), "p": sx.get("p"), "dauer": e.get("dauer")},
                       p["soll"][t]["text"], lg, rg)
        sx.update(stufe=st, cer=c)
    res = {}
    for t, _ in jobs:
        dh, r = (res_vorab or {}).get(t) or (None, None)
        if r is not None and dh == (m.get(f"{spur}/{t}") or {}).get("datei_hash"):
            res[t] = r
    rest = [(t, pf) for t, pf in jobs if t not in res]
    if rest:
        res.update(sprache(rest, werk, lg, rg["sprache"]))
    for t, _ in jobs:
        e = m.get(f"{spur}/{t}")
        r = res.get(t) or {"fehler": "kein Ergebnis"}
        st, c = urteil(r, p["soll"][t]["text"], lg, rg)
        e["sprache"] = {"datei_hash": e["datei_hash"], "stufe": st, "cer": c, "top": r.get("top"), "p": r.get("p"),
                        "text": (r.get("text") or r.get("fehler") or "")[:300]}
    m.speichern()
    return [t for t in p["soll"] if ((m.get(f"{spur}/{t}") or {}).get("sprache") or {}).get("stufe") == "gekippt"]


def _gate_spur(g, werk, lg, spur, p, rg, trocken, teil):
    m, ids, q = p["m"], p["ids"], QUELLE[spur]
    n = len(ids) or 1
    if trocken:
        return {"fehlt": p["fehlt"][:200]}
    pre = f"{lg}/{spur}"
    fehlt = [t for t in p["fehlt"] if not p.get("auswahl") or t in p["auswahl"]]
    rest = [t for t in p["fehlt"] if t not in fehlt]
    if fehlt:
        g.pflicht(f"eingang_{lg}_{spur}", False, wert=len(fehlt), ruecksprung=q,
                  text=f"{pre}: {len(fehlt)} Saetze ohne aktuelle Roh-WAV {q} – {', '.join(fehlt[:3])}")
    if rest:
        g.hinweis(f"eingang_rest_{lg}_{spur}", False, wert=len(rest),
                  text=f"{pre}: {len(rest)} Saetze ausserhalb der Auswahl ohne aktuelle Roh-WAV {q}")
    fertig = [t for t in ids if m.get(f"{spur}/{t}") and m.datei_aktuell(f"{spur}/{t}")
              and (m.get(f"{spur}/{t}") or {}).get("eingang") == (p["soll"].get(t) or {}).get("ein")]
    if teil:
        g.hinweis(f"abdeckung_{lg}_{spur}", len(fertig) == len(ids), wert=len(ids) - len(fertig),
                  text=f"{pre}: {len(fertig)}/{len(ids)} Saetze mit aktueller Endfassung (Teillauf)")
    else:
        g.pflicht(f"abdeckung_{lg}_{spur}", len(fertig) == len(ids), wert=round(len(fertig) / n, 4), ruecksprung="520",
                  text=f"{pre}: Endfassung je Satz {len(fertig)}/{len(ids)}")
    ein = [m.get(f"{spur}/{t}") for t in fertig]
    ent = _json(entsch_pfad(werk), {}) or {}
    angen = {t for t, e in zip(fertig, ein)
             if (ent.get(f"{lg}/{spur}/{t}") or {}).get("datei_hash") == e.get("datei_hash")}
    ohne_fa = [t for t, e in zip(fertig, ein) if not e.get("rand") and t not in angen]
    g.max(f"ohne_fa_{lg}_{spur}", round(len(ohne_fa) / n, 4), float(rg["ohne_fa_max"]), ruecksprung=q)
    rmax = max([max(e["rand"]) for e in ein if e.get("rand")] or [0.0])
    g.max(f"rand_{lg}_{spur}", round(rmax, 3), float(rg["rand_max"]), ruecksprung="520")
    km = m.meta.get("kapitel") or {}
    kaps = {k: v for k, v in km.items() if k.startswith(f"{spur}/")}
    aus_l = [k.split("/", 1)[1] for k, v in kaps.items() if abs(v["lufs"] - float(rg["lufs"])) > float(rg["lufs_tol"])]
    aus_p = [k.split("/", 1)[1] for k, v in kaps.items() if v["peak"] > float(rg["peak_max"]) + 0.05]
    g.max(f"lufs_{lg}_{spur}", len(aus_l), 0, ruecksprung="520")
    g.max(f"spitze_{lg}_{spur}", len(aus_p), 0, ruecksprung="520")
    sp = {t: (e.get("sprache") or {}) for t, e in zip(fertig, ein)}
    gepr = [t for t, s in sp.items() if s.get("datei_hash") == (m.get(f"{spur}/{t}") or {}).get("datei_hash")]
    gek = [t for t in gepr if sp[t].get("stufe") == "gekippt" and t not in angen]
    ver = [t for t in gepr if sp[t].get("stufe") == "verdacht" and t not in angen]
    if angen:
        g.hinweis(f"angenommen_{lg}_{spur}", False, wert=len(angen),
                  text=f"{pre}: {len(angen)} Saetze der Hoerliste angenommen (Vermerk 520_entscheidungen.json)")
    if rg["sprache"] == "aus":
        g.hinweis(f"sprache_{lg}_{spur}", False, text=f"{pre}: Sprachpruefung aus")
    else:
        g.pruefe(f"gekippt_{lg}_{spur}", not gek, len(gek), "= 0 nach Wiederholung", "mensch", q,
                 f"{pre}: gekippte Saetze {len(gek)}" + (f" – {', '.join(gek[:3])}" if gek else "")
                 + (f" – Vorschlag: in {q} neu erzeugen (py -3.11 -m "
                    f"{'pipeline.s500_vertonung_gemini' if q == '500' else 'pipeline.s510_hoerspiel_hybrid'} <werk> "
                    f"--lang {lg} " + " ".join(f"--satz {t}" for t in gek[:10]) + ") oder anhoeren und annehmen"
                    if gek else ""))
        g.max(f"verdacht_{lg}_{spur}", round(len(ver) / (len(gepr) or 1), 4), float(rg["verdacht_max"]),
              ruecksprung=q)
        nm = namen(p["soll"][t]["text"] for t in ver + gek)
        if nm:
            g.hinweis(f"namen_{lg}_{spur}", False, wert=nm, text=f"{pre}: wiederholte Namen in Verdachtssaetzen "
                      f"{', '.join(nm)} – Aussprache in 400 pruefen")
    # Aussprache werkweit (Whisper-Abschrift; nur Hinweis, Whisper hoert nicht fehlerfrei -> Hoerliste)
    av = aussprache_varianten({t: (p["soll"][t]["text"], sp[t].get("text")) for t in gepr}, p.get("begriffe") or {})
    if rg["sprache"] != "aus":
        g.hinweis(f"aussprache_{lg}_{spur}", not av, wert=len(av), text=f"{pre}: Aussprache uneinheitlich {len(av)}" + (
            " – " + "; ".join(f"{x['begriff']}: " + ", ".join(f"{f} {n}x" for f, n in list(x["formen"].items())[:3])
                              for x in av[:5]) + " – feste Lautschreibung in work/aussprache_" + lg + ".json"
            if av else ""))
    zeile = lambda t: {"id": t, "text": p["soll"][t]["text"], "datei": (m.get(f"{spur}/{t}") or {}).get("datei"),
                       "sprache": sp.get(t)}
    return {"gekippt": [zeile(t) for t in gek], "verdacht": [zeile(t) for t in ver][:200],
            "angenommen": [dict(zeile(t), **{k: ent[f"{lg}/{spur}/{t}"].get(k) for k in ("wer", "wann", "grund")})
                           for t in sorted(angen)][:200],
            "aussprache": av, "ohne_fa": ohne_fa[:200], "kapitel_lufs": aus_l, "kapitel_spitze": aus_p, "fehlt": p["fehlt"][:200],
            "nachvertont": dict(m.meta.get("nachvertont") or {})}


# ============================================================ CLI
def main(argv=None):
    ap = argparse.ArgumentParser(description="Stage 520 Audio-Pruefungen")
    ap.add_argument("werk")
    ap.add_argument("--wer")
    ap.add_argument("--tempo", action="append", metavar="[LG=]F")
    for k in ("vor", "nach", "rand-max", "lufs", "lufs-tol", "peak-max", "cer-verdacht", "p-min", "kurz-s",
              "verdacht-max", "ohne-fa-max", "fa-uebernahme-ms"):
        ap.add_argument(f"--{k}", type=float)
    for k in ("stichprobe", "versuche"):
        ap.add_argument(f"--{k}", type=int)
    ap.add_argument("--fa", choices=("modal", "cpu"))
    ap.add_argument("--sprache", choices=("modal", "cpu", "aus"))
    ap.add_argument("--nachvertonen", choices=("an", "aus"))
    ap.add_argument("--stichprobe-art", choices=("stimmen", "prozent"),
                    help="Whisper: je Stimme kuerzester/mittlerer/laengster Satz (Standard) oder --stichprobe %%")
    ap.add_argument("--segment-lautheit", choices=("an", "aus"))
    ap.add_argument("--master", choices=("an", "aus"))
    for k in ("segment-lufs", "segment-kurz-s", "segment-gain-max"):
        ap.add_argument(f"--{k}", type=float)
    ap.add_argument("--satz", action="append")
    ap.add_argument("--kapitel")
    ap.add_argument("--lang")
    ap.add_argument("--spur", choices=SPUREN)
    ap.add_argument("--neu", action="store_true")
    ap.add_argument("--trocken", action="store_true")
    ap.add_argument("--annehmen", action="append", metavar="ID")
    ap.add_argument("--grund")
    a = ap.parse_args(argv)
    tempo = None
    if a.tempo:
        tempo = {}
        for x in a.tempo:
            k, _, v = x.rpartition("=")
            tempo[k or "*"] = float(v)
    regler = {"tempo": tempo, "vor": a.vor, "nach": a.nach, "rand_max": a.rand_max, "lufs": a.lufs,
              "lufs_tol": a.lufs_tol, "peak_max": a.peak_max, "cer_verdacht": a.cer_verdacht, "p_min": a.p_min,
              "kurz_s": a.kurz_s, "verdacht_max": a.verdacht_max, "ohne_fa_max": a.ohne_fa_max,
              "fa_uebernahme_ms": a.fa_uebernahme_ms,
              "stichprobe": a.stichprobe, "stichprobe_art": a.stichprobe_art, "versuche": a.versuche, "fa": a.fa, "sprache": a.sprache,
              "nachvertonen": None if a.nachvertonen is None else a.nachvertonen == "an",
              "segment_lautheit": None if a.segment_lautheit is None else a.segment_lautheit == "an",
              "master": None if a.master is None else a.master == "an",
              "segment_lufs": a.segment_lufs, "segment_kurz_s": a.segment_kurz_s, "segment_gain_max": a.segment_gain_max}
    wer = a.wer or "pipeline"
    try:
        if (a.annehmen or any(v is not None for v in regler.values())) and not a.trocken:
            from pipeline import s080_mandant
            s080_mandant.darf(a.werk, "entscheiden", wer)
        if a.annehmen:
            if not (a.lang and a.spur):
                raise ValueError("--annehmen braucht --lang und --spur")
            if a.trocken:
                raise ValueError("--annehmen nicht mit --trocken")
            annehmen(a.werk, a.lang, a.spur, a.annehmen, wer, a.grund)
        g = run(a.werk, wer, regler=regler, saetze=a.satz, kapitel=a.kapitel.split(",") if a.kapitel else None,
                nur_lang=a.lang if not a.annehmen or a.satz or a.neu else None,
                nur_spur=a.spur if not a.annehmen or a.satz or a.neu else None, neu=a.neu, trocken=a.trocken)
    except gate.GateHalt as e:
        print(e)
        return e.exit_code
    except (ValueError, PermissionError, RuntimeError) as e:
        print(f"[520] Fehler: {e}")
        return 1
    print(g.bericht())
    return gate.EXIT[g.ergebnis["ergebnis"]]

if __name__ == "__main__":
    sys.exit(main())
