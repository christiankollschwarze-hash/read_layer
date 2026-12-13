"""STAGE 503 — Fish-Engine der Stage 500 (Motor fish, AP Fish-Regie 25.11.2026), kein eigenes Gate (Katalogzeile 500).
Funktion:     Block-Vertonung mit Fish Drama 3 (bis Modal-Hosting: Fish-API /v1/tts/stream/with-timestamp, Header
              model drama-3 geprueft): je Block (430, sonst Hoerbuch-Bloecke ohne Anweisungen) EIN Aufruf in der
              Erzaehlerstimme; Figuren spielt der Erzaehler per Anweisung. Wort-Zeitmarken -> Schnittpunkte je
              Redebeitrag (Grenze in die Pause zwischen den Woertern, leisester Punkt) -> Satz-WAVs
              fassungen/<lg>/audio/<tid>.wav (Rohfassung wie Gemini/Chatterbox; Tempo/Raender/Lautheit erst 520) mit
              Spannen je Beitrag im Manifest (fuer 510-VC).
Wirkungsweise: Manifest work/500_vertonung.json: Block-Eintraege <lg>/_fish/<erste Beitrags-ID> (Hash: Fish-Text inkl.
              Lexikon, Fish-Modell-ID, Modell, Version) + Satz-Eintraege <lg>/<tid> (spannen [{id, fig, a, b}] in s).
              Nur neue/geaenderte Bloecke werden vertont (Resume); --satz ID vertont den Block des Satzes neu.
              Kosten: Listenpreis $/Byte (config.FISH_USD_JE_MIO_BYTES) -> Freigabe je Sprache wie 500 (Somnio im
              Budget, Kleinbetrag, sonst --kosten-freigeben). Concurrency <= 3, Retry 429.
Pruefung:     je Block Zeitmarken-Abdeckung (Fish-Woerter vs. Text, 0,85–1,15) und je Satz leer/Clipping/Dauer je
              Zeichen (Median der Sprache); auffaellige Bloecke bis rg['versuche'] x neu. Modell-Rueckfall -> Stopp.
Weiche:       fish_motor.weg (book.json fish_weg api|modal|auto, AP Fish-Modal 25.11.2026): je Sprache api (Fish-API,
              Kosten $/Byte) oder modal (gpu_fish/fish_modal.py, eigene Gewichte, ein Stapel-Lauf je Werk x Sprache,
              Zeitmarken per MMS_FA im Container, Kosten GPU-s -> $ + Kaltstart). Entscheidung + Grund in
              Manifest-meta fish_weg; Blockhash ohne Weg (Wegwechsel allein vertont nicht neu).
Aufrufer:     pipeline/s500_vertonung_gemini.run (alle Audiosprachen des Werks mit Motor fish).
"""
import concurrent.futures as cf
import json
import os
import re
import shutil
import subprocess
import sys
import time
import unicodedata

import numpy as np

from config import config
from pipeline import fish_motor, kanten, manifest, mock, status, usage_log
from pipeline import s410_casting as s410
from pipeline import s430_fish_regie as s430

VERSION = 1
SR = fish_motor.SR
ABDECKUNG = (0.85, 1.15)


def block_dir(werk, lg):
    return os.path.join(config.work_dir(werk), "_500", lg, "fish")


def _lesen(p):
    from pipeline.s510_hoerspiel_hybrid import lesen
    return lesen(p)


def _schreiben(p, y):
    from pipeline.s510_hoerspiel_hybrid import schreiben
    schreiben(p, y)


# ============================================================ Zeitmarken -> Schnitt
def _klartext(s):
    """Gesprochener Text eines Blocks: Anweisungen [..] und Markup <..> entfernt, Leerraum verdichtet."""
    return " ".join(re.sub(r"<[^>]+>|\[[^\]]*\]", " ", s or "").split())


def _buchst(s):
    s = unicodedata.normalize("NFKC", re.sub(r"<[^>]+>|\[[^\]]*\]", " ", s or "")).casefold()
    return "".join(ch for ch in s if ch.isalnum())


def schnittpunkte(beitraege, woerter, x=None, sr=SR):
    """Beitraege [{text}] eines Blocks + Fish-Woerter [{w,a,b}] -> (grenzen_s [k-1 Werte], abdeckung).
    Abgleich ueber Buchstabenstroeme (robust gegen andere Tokenisierung); Grenze = leisester Punkt in der Pause
    zwischen letztem Wort von k und erstem Wort von k+1 (sonst Mitte)."""
    soll = [len(_buchst(b["text"])) for b in beitraege]
    ww = [(len(_buchst(w["w"])), float(w["a"]), float(w["b"])) for w in woerter]
    ww = [w for w in ww if w[0] > 0]
    ges_soll, ges_ist = sum(soll), sum(w[0] for w in ww)
    abd = ges_ist / ges_soll if ges_soll else 0.0
    if not ww or not ges_soll:
        return None, abd
    f = ges_ist / ges_soll                                    # Streckung bei kleinen Abweichungen
    kum, c = [], 0
    for w in ww:
        c += w[0]
        kum.append(c)
    grenzen, c_soll = [], 0
    for k in range(len(beitraege) - 1):
        c_soll += soll[k] * f
        i = min(range(len(kum)), key=lambda j: abs(kum[j] - c_soll))     # letztes Wort von k
        i = min(i, len(ww) - 2) if len(ww) > 1 else 0
        ende, anfang = ww[i][2], ww[min(i + 1, len(ww) - 1)][1]
        if anfang < ende:
            anfang = ende
        g = (ende + anfang) / 2
        if x is not None and anfang - ende >= 0.04:
            a0, a1 = int(ende * sr), int(anfang * sr)
            fr = max(1, int(0.01 * sr))
            seg = x[a0:a1]
            if len(seg) >= 2 * fr:
                e = [float(np.mean(seg[j:j + fr] ** 2)) for j in range(0, len(seg) - fr + 1, fr // 2 or 1)]
                g = (a0 + int(np.argmin(e)) * (fr // 2 or 1) + fr // 2) / sr
        grenzen.append(round(g, 3))
    for j in range(1, len(grenzen)):                          # monoton
        grenzen[j] = max(grenzen[j], grenzen[j - 1])
    return grenzen, abd


TEMPO_MAX = 24.0        # Buchstaben/s; normales Sprechen ~11-15, darueber = Zeitmarken verrutscht (03.12.2026)
TEMPO_MIN_BEITRAEGE = 3


def tempo_ok(beitraege, grenzen, ende_s):
    """Plausibilitaet der Zeitmarken: je Beitrag Buchstaben/s aus den Schnittgrenzen. Verrutschte Marken (Blockanfang
    nach Ueberschrift 'Szene') geben mehrere Beitraege mit unmoeglichem Tempo -> False (Block wird neu vertont).
    -> (ok, Anzahl zu schneller Beitraege)."""
    if not grenzen:
        return True, 0
    g = [0.0] + list(grenzen) + [float(ende_s)]
    schnell = 0
    for i, b in enumerate(beitraege):
        n, dt = len(_buchst(b["text"])), g[i + 1] - g[i]
        if n >= 20 and dt > 0 and n / dt > TEMPO_MAX:
            schnell += 1
    return schnell < TEMPO_MIN_BEITRAEGE, schnell


# ============================================================ Whisper-Anker (04.12.2026)
# Fish auf Modal liefert keine Wortzeiten; MMS_FA zwingt den Text auf das Audio und kann am Blockanfang verrutschen.
# Whisper hoert, was tatsaechlich gesprochen wurde: dessen Wortzeiten verankern die Beitragsanfaenge; MMS_FA bleibt
# fuer den Feinschnitt, solange es hoechstens ANKER_TOL_S abweicht. Zugleich Inhaltspruefung des Blocks.
WHISPER_ANKER = os.environ.get("READLAYER_WHISPER_ANKER", "an") != "aus"
ANKER_TOL_S = 0.6
ANKER_TREFFER_MIN = 0.7      # Anteil Text-Woerter, die Whisper wiederfindet; darunter = Block inhaltlich zweifelhaft
ANKER_WOERTER_MIN = 8        # kuerzere Bloecke (Ueberschrift 'Szene.'): keine Trefferpruefung (Whisper unsicher, nichts zu schneiden)


def _leise(x, a_s, b_s, sr=SR):
    """Leisester Punkt (10-ms-Rahmen) zwischen a_s und b_s Sekunden; ohne Audio die Mitte."""
    if x is None or b_s - a_s < 0.04:
        return (a_s + b_s) / 2
    a0, a1 = max(0, int(a_s * sr)), min(len(x), int(b_s * sr))
    fr = max(1, int(0.01 * sr))
    seg = x[a0:a1]
    if len(seg) < 2 * fr:
        return (a_s + b_s) / 2
    st = fr // 2 or 1
    e = [float(np.mean(seg[j:j + fr] ** 2)) for j in range(0, len(seg) - fr + 1, st)]
    return (a0 + int(np.argmin(e)) * st + fr // 2) / sr


def anker(beitraege, grenzen, whisper, x=None, tol=ANKER_TOL_S, sr=SR):
    """Schnittgrenzen (MMS_FA) gegen Whisper-Wortzeiten pruefen. Je Grenze (Anfang Beitrag k+1): Whisper-Zeit des
    ersten wiedergefundenen Worts; weicht MMS_FA mehr als tol ab, gilt Whisper (leisester Punkt davor).
    -> (grenzen, {treffer: Anteil, korrigiert: n, ohne_anker: n})."""
    import difflib
    soll, start = [], []
    for b in beitraege:
        start.append(len(soll))
        soll += [w for w in (_buchst(t) for t in _klartext(b["text"]).split()) if w]
    ist = [(_buchst(w["w"]), float(w["a"])) for w in whisper or []]
    ist = [w for w in ist if w[0]]
    if len(soll) < ANKER_WOERTER_MIN:                         # 04.12.2026: Mini-Bloecke nie wegen Whisper verwerfen
        return grenzen, {"treffer": None, "korrigiert": 0, "ohne_anker": len(grenzen or [])}
    if not ist:
        return grenzen, {"treffer": 0.0, "korrigiert": 0, "ohne_anker": len(grenzen or [])}
    sm = difflib.SequenceMatcher(None, soll, [w[0] for w in ist], autojunk=False)
    zu = {}
    for blk in sm.get_matching_blocks():
        for i in range(blk.size):
            zu[blk.a + i] = blk.b + i
    treffer = len(zu) / len(soll)
    neu, korr, ohne = list(grenzen), 0, 0
    for k in range(len(grenzen)):
        s0 = start[k + 1]
        ende = start[k + 2] if k + 2 < len(start) else len(soll)
        j = next((i for i in range(s0, min(s0 + 3, ende)) if i in zu), None)
        if j is None:
            ohne += 1
            continue
        t = ist[zu[j]][1]
        if abs(t - grenzen[k]) > tol:
            vor = neu[k - 1] if k else 0.0
            neu[k] = round(max(vor, _leise(x, max(vor, t - 0.5), t, sr)), 3)
            korr += 1
    for j in range(1, len(neu)):
        neu[j] = max(neu[j], neu[j - 1])
    return neu, {"treffer": round(treffer, 3), "korrigiert": korr, "ohne_anker": ohne}


# ============================================================ Schnitt nach Whisper (04.12.2026, "Salami")
# Whisper entscheidet, WAS gesprochen wurde und WO. Ein Forced Aligner (MMS_FA) muss jedes Wort irgendwo unterbringen,
# auch wenn Fish es nicht gesprochen hat, und kennt keine Lacher; Whisper schreibt nur auf, was es hoert. Darum:
# - Sollwoerter (Sprechtext ohne Anweisungen) und Whisper-Woerter werden der Reihe nach abgeglichen (unscharf fuer
#   verhoerte Namen); jeder Beitrag liegt zwischen seinem ersten und letzten wiedergefundenen Wort.
# - Geschnitten wird in der Luecke zwischen zwei Beitraegen an der ERSTEN Stille nach dem letzten Wort: was danach
#   kommt (Lacher, Atem vor der naechsten Replik) gehoert zur naechsten Replik. Ohne Stille: leisester Punkt.
# - Findet Whisper einen Beitrag nicht, wird nichts erzwungen: Befund "nicht_gehoert" (Ursache meist im Text).
# MMS_FA bleibt Rueckfall, wenn keine Whisper-Woerter da sind.
UNSCHARF_MIN = 0.6          # Aehnlichkeit fuer verhoerte Woerter (Algernon/Algernoon)
STILLE_S = 0.08             # Mindestlaenge einer Stille als Schnittstelle
NICHT_GEHOERT = 0.5         # Beitrag ab 4 Woertern mit weniger Treffern = nicht gehoert (kuerzere: gar kein Treffer)


# Ausrufe schreibt Whisper uneinheitlich (Hm/Hmm/Mm, Ah/Ahh, Oh/O): fuer den Abgleich gleichsetzen (04.12.2026)
_AUSRUF = {}
for _k, _vs in {"hm": ("hm", "hmm", "hmmm", "mm", "mmm", "mhm", "hum"), "ah": ("ah", "ahh", "aah", "aha"),
                "oh": ("oh", "ohh", "o", "oo"), "ahem": ("ahem", "ehem", "hem"), "eh": ("eh", "ehm", "äh", "ähm", "uh", "um")}.items():
    for _v in _vs:
        _AUSRUF[_v] = _k


def _wort(s):
    n = _buchst(s)
    return _AUSRUF.get(n, n)


LAUTE = set(_AUSRUF.values())


def _ist_laut(text):
    """Beitrag besteht nur aus Ausrufen (Hm, Oh, Ah, Ahem, Aeh) -> Lautblock-Ersatz erlaubt."""
    w = [t for t in (_wort(x) for x in _klartext(text).split()) if t]
    return bool(w) and all(t in LAUTE for t in w)


def _pause_nach(pegel, e, s):
    """Ende der ersten echten Pause (< PAUSE_DB, >= PAUSE_MIN_S) ab e vor s (s); None = keine (Audio verbraucht)."""
    if pegel is None:
        return e
    n = len(pegel)
    i, i1 = max(0, int(e / 0.01)), min(n, int(s / 0.01) + 1)
    while i < i1:
        if pegel[i] >= PAUSE_DB:
            i += 1
            continue
        b = i
        while b < n and pegel[b] < PAUSE_DB:
            b += 1
        if (b - i) * 0.01 >= PAUSE_MIN_S:
            return b * 0.01
        i = b
    return None


def _inseln(x, a_s, b_s, schwelle, sr=SR):
    """Lautbloecke (Energie ueber Schwelle, >= 60 ms, Luecken < 80 ms verbunden) zwischen a_s und b_s -> [(a, b)] s."""
    if x is None or b_s - a_s < 0.06:
        return []
    fr = max(1, int(0.01 * sr))
    a0, a1 = max(0, int(a_s * sr)), min(len(x), int(b_s * sr))
    st = [float(np.mean(x[j:j + fr] ** 2)) > 3 * schwelle for j in range(a0, max(a0, a1 - fr + 1), fr)]
    out, i = [], 0
    while i < len(st):
        if not st[i]:
            i += 1
            continue
        j, luecke = i, 0
        while j + 1 < len(st) and (st[j + 1] or luecke < 7):
            luecke = 0 if st[j + 1] else luecke + 1
            j += 1
        j -= luecke
        if j - i + 1 >= 6:
            out.append(((a0 + i * fr) / sr, (a0 + (j + 1) * fr) / sr))
        i = j + 1 + luecke
    return out


def _ziffern_als_woerter(whisper, lg):
    """Whisper schreibt Zahlen als Ziffern ("149", "130 .000"), der Sprechtext hat Zahlwoerter (400). Ziffern-Token
    (auch getrennt geschriebene Tausender) -> Zahlwort-Token wie in 400 (sprechtext.zahlwort), Zeit wie das Original.
    Ohne Sprache oder ohne Zahlwort bleibt das Token unveraendert (05.12.2026)."""
    if not lg or not whisper:
        return whisper or []
    try:
        from pipeline.sprechtext import zahlwort
    except Exception:
        return whisper
    zs = []
    for w in whisper:
        t = str(w["w"]).strip()
        if zs and re.fullmatch(r"[.,]\d{3}\W*", t) and re.search(r"\d\W*$", zs[-1]["w"]) and zs[-1].get("_z"):
            zs[-1] = dict(zs[-1], w=zs[-1]["w"].rstrip(".,!?;:") + t, b=w["b"])
            continue
        zs.append(dict(w, _z=bool(re.search(r"\d", t))))
    out = []
    for w in zs:
        if not w.pop("_z"):
            out.append(w)
            continue
        ziffern = re.sub(r"[^\d]", "", w["w"])
        try:
            wort = zahlwort(int(ziffern), lg) if ziffern and len(ziffern) <= 9 else None
        except Exception:
            wort = None
        if not wort:
            out.append(w)
            continue
        out += [dict(w, w=x) for x in wort.replace(",", " ").split()]
    return out


def _abgleich(soll, ist):
    """Sollwoerter vs. Whisper-Woerter (beide normalisiert) -> {soll_idx: ist_idx}, monoton."""
    import difflib
    sm = difflib.SequenceMatcher(None, soll, ist, autojunk=False)
    zu = {}
    for op, i1, i2, j1, j2 in sm.get_opcodes():
        if op == "equal":
            zu.update({i1 + k: j1 + k for k in range(i2 - i1)})
        elif op == "replace" and i2 - i1 == j2 - j1:          # gleich viele Woerter: verhoerte Namen zulassen
            for k in range(i2 - i1):
                if difflib.SequenceMatcher(None, soll[i1 + k], ist[j1 + k]).ratio() >= UNSCHARF_MIN:
                    zu[i1 + k] = j1 + k
    return zu


def _erste_stille(x, a_s, b_s, schwelle, sr=SR):
    """Mitte der ersten Stille (>= STILLE_S) zwischen a_s und b_s; sonst leisester Punkt; ohne Audio die Mitte."""
    if x is None or b_s - a_s < 0.04:
        return (a_s + b_s) / 2
    fr = max(1, int(0.01 * sr))
    a0, a1 = max(0, int(a_s * sr)), min(len(x), int(b_s * sr))
    e = [float(np.mean(x[j:j + fr] ** 2)) for j in range(a0, max(a0, a1 - fr + 1), fr)]
    if not e:
        return (a_s + b_s) / 2
    n_min, lauf = max(1, int(STILLE_S / 0.01)), 0
    for i, v in enumerate(e):
        lauf = lauf + 1 if v <= schwelle else 0
        if lauf >= n_min:
            return (a0 + (i - lauf + 1 + lauf / 2) * fr) / sr
    return (a0 + int(np.argmin(e)) * fr + fr // 2) / sr


# Klangende/-anfang wie s520.klang() (21.11.2026, Auslaute): ab Whisper-Wortgrenze nach aussen, solange Klang
# (> p95 - 40 dB) folgt; Luecken bis 80 ms (Plosiv-Verschluss) gehoeren zum Wort. Dazu der Konsonanten-Nachlauf aus
# schnitt_lib (Plosiv 70 ms, Frikativ 120 ms, CK am Ohr bestaetigt) und der Schnitt im Energietal (_find_valley).
KLANG_LUECKE_S = 0.08
KLANG_NACH_S = 0.35         # nach hinten hoechstens so weit, wenn das letzte Wort erkannt ist
KLANG_VOR_S = 0.20          # nach vorn (stimmlose Anlaute), Atmer bleiben draussen
NEXT_GUARD_S = 0.03


def _klang_rms(x, sr=SR):
    fr = max(1, int(0.005 * sr))
    n = len(x) // fr
    if n == 0:
        return None, 0.0
    rms = np.sqrt((np.asarray(x[:n * fr], dtype=np.float32).reshape(n, fr) ** 2).mean(1))
    return rms, max(float(np.percentile(rms, 95)) * 10 ** (-40 / 20), 1e-5)


def _klang_ende(rms, thr, e, grenze):
    """Letzter Klangpunkt ab e (s), Luecken <= 80 ms zaehlen mit, nicht ueber grenze."""
    if rms is None:
        return e
    i0, i1 = int(e / 0.005), min(len(rms), int(grenze / 0.005))
    ende, still, luecke = e, 0, int(KLANG_LUECKE_S / 0.005)
    for i in range(max(0, i0), i1):
        if rms[i] > thr:
            ende, still = (i + 1) * 0.005, 0
        else:
            still += 1
            if still > luecke:
                break
    return ende


def _klang_anfang(rms, thr, s, grenze):
    """Erster Klangpunkt vor s (s), Luecken <= 80 ms zaehlen mit, hoechstens KLANG_VOR_S, nicht vor grenze."""
    if rms is None:
        return s
    i0, i1 = int(s / 0.005), max(int(grenze / 0.005), int((s - KLANG_VOR_S) / 0.005), 0)
    anf, still, luecke = s, 0, int(KLANG_LUECKE_S / 0.005)
    for i in range(min(i0, len(rms)) - 1, i1 - 1, -1):
        if rms[i] > thr:
            anf, still = i * 0.005, 0
        else:
            still += 1
            if still > luecke:
                break
    return anf


PAUSE_DB = -30.0            # 05.12.2026: CK-Korrekturen (36 Kanten) liegen im Mittel 10 ms neben der Mitte der Pause
AUSLAUT_S = 0.8             # so weit hinter einem zu frueh gemeldeten Wortende wird die Pause gesucht
PAUSE_MIN_S = 0.12          # kuerzere Stille = Plosiv-Verschluss/Wortluecke, keine Satzpause


def _pegel(x, sr=SR):
    """10-ms-Pegel in dB relativ zum 95-%-Pegel des Blocks."""
    fr = max(1, int(0.01 * sr))
    n = len(x) // fr
    if n == 0:
        return None
    r = np.sqrt((np.asarray(x[:n * fr], dtype=np.float32).reshape(n, fr) ** 2).mean(1))
    return 20 * np.log10(r / (float(np.percentile(r, 95)) + 1e-12) + 1e-9)


def _pausenmitte(pegel, lo, hi, nach=None, erste=False):
    """Mitte der laengsten Stille (< PAUSE_DB, >= PAUSE_MIN_S), die in [lo, hi] liegt oder hineinreicht; die Stille
    wird voll ausgedehnt (Whisper-Zeiten sind unscharf und schneiden Pausen sonst ab). None, wenn keine."""
    if pegel is None or hi <= lo:
        return None
    n = len(pegel)
    i0, i1 = max(0, int(lo / 0.01)), min(n, int(hi / 0.01) + 1)
    best, i = None, i0
    while i < i1:
        if pegel[i] >= PAUSE_DB:
            i += 1
            continue
        a = i
        while a > 0 and pegel[a - 1] < PAUSE_DB:
            a -= 1
        b = i
        while b < n and pegel[b] < PAUSE_DB:
            b += 1
        if nach is not None and a * 0.01 <= nach:          # Pause der vorigen Kante (Ausruf dazwischen) -> naechste
            i = b
            continue
        if (b - a) * 0.01 >= PAUSE_MIN_S and erste:      # naechster Beitrag ohne Whisper-Treffer: erste Pause
            best = (a, b)
            break
        if best is None or b - a > best[1] - best[0]:
            best = (a, b)
        i = b
    if best is None or (best[1] - best[0]) * 0.01 < PAUSE_MIN_S:
        return None
    return (best[0] + best[1]) / 2 * 0.01


def _grenze(x, e, s, text_vor, letztes_erkannt, rms, thr, sr=SR, pegel=None, vor=None, erste=False):
    """Schnitt zwischen Beitrag k (Ende e) und k+1 (Anfang s): Klangende von k (bei nicht erkanntem letzten Wort bis
    zur naechsten echten Pause, z. B. Namen/Zahlen am Satzende), Konsonanten-Nachlauf, Klanganfang von k+1,
    dazwischen das Energietal."""
    from pipeline import schnitt_lib as SL
    # 05.12.2026: Schnitt in die Mitte der Satzpause (wie CK am Ohr); Whisper-Zeiten sind unscharf -> Spielraum,
    # auch wenn Whisper Ende und Anfang auf denselben Zeitpunkt legt; nie in die Pause der vorigen Kante
    m_ = _pausenmitte(pegel, min(e, s) - 0.15, max(s, e + 0.3) + 0.15, vor, erste)
    if m_ is not None:
        return m_
    if s <= e + 0.02:                                    # 13.12.2026: Whisper-Wortende zu frueh = Anfang des naechsten
        m_ = _pausenmitte(pegel, e, e + AUSLAUT_S, vor, True)         # Worts -> naechste Pause hinter dem Auslaut
        if m_ is not None:
            return m_
    if s <= e:
        return (e + s) / 2
    e2 = _klang_ende(rms, thr, e, s if not letztes_erkannt else min(s, e + KLANG_NACH_S))
    e2 = min(max(e2, e + SL._end_consonant_ms(text_vor) / 1000.0), s)
    s2 = max(_klang_anfang(rms, thr, s, e2), e2)
    lo, hi = e2, s2 - NEXT_GUARD_S
    if x is None or hi - lo < 0.02:
        return (e2 + s2) / 2
    return SL._find_valley(x, sr, lo, hi)


def _echo(zu, soll, wem, K, weg=()):
    """Echo (05.12.2026): Satz k endet mit Woertern, die Satz k+1 woertlich wiederholt ("Mein Name ist Cecily Cardew." /
    "Cecily Cardew?"). Fish laesst die Wiederholung oft aus; der Abgleich ordnet das einmal Gehoerte dann dem Echo
    zu. Sind die Endwoerter von k ungehoert und k+1 voll gehoert, gehoeren die Treffer zu k -> k+1 'nicht gehoert'
    (Nachvertonung). Aendert zu."""
    idx = [[] for _ in range(K)]
    for i, k in enumerate(wem):
        idx[k].append(i)
    for k in range(K - 1):
        k2 = k + 2 if k + 1 in weg and k + 2 < K else k + 1   # Echo-Fuellung dazwischen ueberspringen
        a, b = idx[k], idx[k2]
        n = len(b)
        if not n or len(a) < n or not all(i in zu for i in b):
            continue
        tail = a[-n:]
        if any(i in zu for i in tail) or [soll[i] for i in tail] != [soll[i] for i in b]:
            continue
        for t_, e_ in zip(tail, b):
            zu[t_] = zu.pop(e_)


def schnitt_whisper(beitraege, whisper, x=None, sr=SR, lg=None):
    """-> (grenzen [k-1] | None, je {beitrag_id: {treffer, n}}, treffer_block). None = Whisper nicht nutzbar."""
    soll, wem = [], []
    for k, b in enumerate(beitraege):
        for w in _klartext(b["text"]).split():
            n = _wort(w)
            if n:
                soll.append(n)
                wem.append(k)
    ist = [(_wort(w["w"]), float(w["a"]), float(w["b"])) for w in _ziffern_als_woerter(whisper, lg)]
    ist = [w for w in ist if w[0]]
    if len(soll) < ANKER_WOERTER_MIN or not ist:
        return None, {}, None
    zu = _abgleich(soll, [w[0] for w in ist])
    K = len(beitraege)
    _echo(zu, soll, wem, K, {k for k, b in enumerate(beitraege) if str(b.get("tid", "")).endswith(s430.FUELL)})
    anf, end, tr, nw = [None] * K, [None] * K, [0] * K, [0] * K
    for i, k in enumerate(wem):
        nw[k] += 1
        if i in zu:
            w = ist[zu[i]]
            tr[k] += 1
            anf[k] = w[1] if anf[k] is None else anf[k]
            end[k] = w[2]
    schwelle = 0.0
    if x is not None and len(x):
        fr = max(1, int(0.01 * sr))
        en = np.array([float(np.mean(x[j:j + fr] ** 2)) for j in range(0, len(x) - fr + 1, fr)] or [0.0])
        schwelle = 0.02 * float(np.percentile(en, 95))
    ende_ges = float(len(x) / sr) if x is not None else max(w[2] for w in ist)
    # Ausrufe ohne Treffer ("Oh!", "Hm!", "Ahem!"): Lautblock in der Luecke zwischen den Nachbarn suchen.
    # Verbrauchsregel (05.12.2026, CK): Audio des vorigen Beitrags ist verbraucht bis zur naechsten echten Pause;
    # der Lautblock muss danach liegen. Nur echte Laute (LAUTE), normale Woerter ("Darling!") brauchen einen
    # Whisper-Treffer -> sonst 'nicht gehoert' (Nachvertonung).
    pegel = _pegel(x, sr) if x is not None else None
    laut = [False] * K
    ist_laut = [_ist_laut(b["text"]) for b in beitraege]
    k = 0
    while k < K:
        if tr[k] or not ist_laut[k]:
            k += 1
            continue
        j = k
        while j + 1 < K and not tr[j + 1] and ist_laut[j + 1]:
            j += 1
        e = max([end[i] for i in range(k) if end[i] is not None] or [0.0])
        s = min([anf[i] for i in range(j + 1, K) if anf[i] is not None] or [ende_ges])
        start = 0.0 if e == 0.0 else _pause_nach(pegel, e, s)
        isl = _inseln(x, start, s - 0.05, schwelle, sr) if start is not None and s - start > 0.1 else []
        for n_, i in enumerate(range(k, j + 1)):     # je Laut ein eigener Lautblock, der Reihe nach
            if n_ < len(isl):
                anf[i], end[i] = isl[n_]
                laut[i] = True
        k = j + 1
    fuell = [str(b.get("tid", "")).endswith(s430.FUELL) for b in beitraege]
    letzt = {}
    for i, k_ in enumerate(wem):
        letzt[k_] = i
    rms, thr = _klang_rms(x, sr) if x is not None else (None, 0.0)
    grenzen = []
    for k in range(K - 1):
        e = max([end[j] for j in range(k + 1) if end[j] is not None] or [0.0])
        s = min([anf[j] for j in range(k + 1, K) if anf[j] is not None] or [ende_ges])
        erkannt = laut[k] or (k in letzt and letzt[k] in zu) or nw[k] == 0
        g = _grenze(x, e, s, _klartext(beitraege[k]["text"]), erkannt, rms, thr, sr, pegel,
                    grenzen[-1] if grenzen else None, erste=anf[k + 1] is None)
        grenzen.append(round(max(g, grenzen[-1] if grenzen else 0.0), 3))
    je = {b["id"]: {"treffer": 1.0 if laut[k] or fuell[k] else (round(tr[k] / nw[k], 3) if nw[k] else 1.0), "n": nw[k],
                    "a": anf[k], "b": end[k], "laut": laut[k]} for k, b in enumerate(beitraege)}
    return grenzen, je, round(len(zu) / len(soll), 3)


def nicht_gehoert(j):
    """Beitrag gilt als nicht gesprochen: ab 4 Woertern < NICHT_GEHOERT Treffer, kuerzer gar kein Treffer."""
    return j["n"] > 0 and (j["treffer"] < NICHT_GEHOERT if j["n"] >= 4 else j["treffer"] == 0)


def whisper_holen(werk, lg, erg):
    """erg {key: (wav, woerter, info)} -> info['whisper'] = [{w,a,b}] (Modal, Whisper large-v3). Fehler -> ohne Anker."""
    if not erg or not WHISPER_ANKER or mock.aktiv():
        return
    from pipeline import s520_audio_pruefung as s520
    from pipeline import spuren as SP
    t0 = time.time()
    try:
        from gpu_sprache.sprache_modal import app, woerter
        arbeit = [{"key": k, "wav": s520._wav16(v[0]), "lg": lg} for k, v in erg.items()]
        res = {}
        with app.run():
            for r in SP.modal_map(woerter, SP.modal_stuecke(arbeit)):
                res.update(r)
    except Exception as e:
        print(f"[503] {lg}: Whisper-Anker nicht moeglich ({type(e).__name__}: {str(e)[:120]}) - nur MMS_FA", flush=True)
        return
    n = 0
    for k, (p, _w, inf) in erg.items():
        r = res.get(k)
        if isinstance(r, list):
            inf["whisper"] = r
            n += 1
            try:
                with open(p[:-4] + ".json", encoding="utf-8") as f:
                    o = json.load(f)
                o["whisper"] = r
                with open(p[:-4] + ".json", "w", encoding="utf-8") as f:
                    json.dump(o, f, ensure_ascii=False)
            except OSError:
                pass
    print(f"[503] {lg}: Whisper-Anker fuer {n}/{len(erg)} Bloecke ({time.time() - t0:.0f} s)", flush=True)
    usage_log.log_gpu(werk, "500", time.time() - t0, extra={"sprache": lg, "teil": "whisper-anker"})


def zerlegen(beitraege, x, grenzen):
    """-> {beitrags_id: (a_sample, b_sample)} im Block."""
    n = len(x)
    pk = [0] + [int(g * SR) for g in grenzen] + [n]
    return {b["id"]: (min(pk[i], n), min(max(pk[i + 1], pk[i]), n)) for i, b in enumerate(beitraege)}


# ============================================================ Planung
def stimme_fish(c, lg):
    """-> (stufe, erzaehler-info, fehler). Erzaehler der Fish-Besetzung."""
    for st, bs in sorted((((c or {}).get("rollen") or {}).get(lg) or {}).items()):
        if bs.get("engine") == "fish":
            erz = bs.get("erzaehler") or {}
            if not erz.get("stimme"):
                return st, None, f"kein Erzaehler in rollen[{lg}][{st}]"
            return st, {"stimme": erz["stimme"], "fish_id": erz.get("fish_id"), "referenz": erz.get("referenz"),
                        "modell": f"fish-{fish_motor.MODELL}", "gemini_id": None, "adapter": None}, None
    return None, None, f"keine Fish-Besetzung in rollen[{lg}] (410 mit audio_motor fish neu laufen lassen)"


def beitraege_fuer(werk, data, lg, regie):
    """430 (Hoerspiel) oder Hoerbuch-Bloecke ohne Anweisungen. -> (beitraege, bloecke, quelle)."""
    v = ((regie or {}).get("sprachen") or {}).get(lg)
    if v:
        return v["beitraege"], v["bloecke"], "430"
    bts, _ = s430.beitraege_bauen(data, lg)
    rg = s430._regler({})
    bl = s430.bloecke_bilden(bts, rg["block_min"], rg["block_max"])
    return bts, bl, "hoerbuch"


def planen(werk, lg, data, regie, info, lex, m, saetze=(), kapitel=(), neu=False, probe=None):
    bts, bl, quelle = beitraege_fuer(werk, data, lg, regie)
    nach_id = {b["id"]: b for b in bts}
    for b_ in bl:
        b_["beitraege"] = [nach_id[i] for i in b_["ids"]]
        b_["key"] = f"{lg}/_fish/{b_['ids'][0]}"
        b_["text"] = lex(s430.block_text(b_["beitraege"]))
        b_["soll"] = manifest.hash_obj({"t": b_["text"], "id": info.get("fish_id") or info["stimme"],
                                        "m": fish_motor.MODELL, "v": VERSION})
        b_["tids"] = list(dict.fromkeys(x["tid"] for x in b_["beitraege"]))
    offen = []
    for b_ in bl:
        e = m.get(b_["key"]) or {}
        mock_alt = e.get("q") == "mock" and not mock.aktiv()
        wav = os.path.join(block_dir(werk, lg), f"{b_['ids'][0]}.wav")
        if neu or mock_alt or m.braucht_neu(b_["key"], b_["soll"]) or not os.path.exists(wav) \
                or set(b_["tids"]) & set(saetze):
            if kapitel and b_["kap"] not in kapitel and not set(b_["tids"]) & set(saetze):
                continue
            offen.append(b_)
    if probe:
        offen = offen[:int(probe)]
    zeichen = sum(len(b_["text"]) for b_ in offen)
    gesprochen = sum(len(_klartext(b_["text"])) for b_ in offen)     # ohne Anweisungen/Markup (Modal-Schaetzung)
    usd = round(sum(fish_motor.kosten_usd(b_["text"]) for b_ in offen) * 1.15, 4)   # Puffer Wiederholungen
    return {"bloecke": bl, "beitraege": bts, "quelle": quelle, "offen": offen, "zeichen": zeichen,
            "gesprochen": gesprochen, "usd": usd, "lex": lex}


# ============================================================ Vertonen
def _vertonen_block(werk, lg, b_, fish_id):
    """Ein Block -> (wav_pfad, woerter, info). Mock: Stille + gleichmaessige Wortzeiten."""
    d = block_dir(werk, lg)
    os.makedirs(d, exist_ok=True)
    p = os.path.join(d, f"{b_['ids'][0]}.wav")
    if mock.aktiv():
        woerter, t = [], 0.0
        for bt in b_["beitraege"]:
            for w in re.sub(r"<[^>]+>", " ", bt["text"]).split():
                woerter.append({"w": w, "a": round(t, 3), "b": round(t + 0.3, 3)})
                t += 0.4
        mock.wav(p, frames=int((t + 0.3) * SR))
        info = {"bytes": len(b_["text"].encode("utf-8")), "mock": True}
    else:
        wav, woerter, info = fish_motor.tts_zeitmarken(b_["text"], fish_id)
        with open(p + ".tmp", "wb") as f:
            f.write(wav)
        os.replace(p + ".tmp", p)
        usage_log.log_stueck(f"fish-{fish_motor.MODELL}", anzahl=info["bytes"], book_id=werk, stage="500",
                             extra={"sprache": lg, "block": b_["ids"][0]})
    with open(p[:-4] + ".json", "w", encoding="utf-8") as f:
        json.dump({"woerter": woerter, "info": info, "text": b_["text"]}, f, ensure_ascii=False)
    return p, woerter, info


def paket_name(werk, lg):
    return f"{werk}_{lg}_500"


def paket_dir(werk, lg):
    return os.path.join(config.BASE_DIR, "gpu_fish", paket_name(werk, lg))


def modal_key(b_, runde):
    return f"{b_['soll']}_v{runde}"


def _modal_jobs(b_, runde):
    from pipeline import s535_wortbruecke as wb
    klar = re.sub(r"<[^>]+>|\[[^\]]*\]", " ", b_["text"])
    woerter = [{"w": klar[x["c0"]:x["c1"]], "l": x["w"]} for x in wb.lautwoerter(klar)]
    return {"key": modal_key(b_, runde), "text": b_["text"], "woerter": woerter, "seed": runde + 1, "id": b_["ids"][0]}


def bericht_lesen(text):
    """bericht.txt aus gpu_fish -> {gpu, wall_s, kalt_s, modell, ...}."""
    def zahl(muster):
        mm = re.search(muster, text or "")
        return float(mm.group(1)) if mm else None
    mg = re.search(r"GPU ([^\n]+)", text or "")
    gname = mg.group(1) if mg else ""
    gpu = next((g for g in ("H200", "H100", "L40S", "A100", "A10G", "L4") if g in gname), "H100")
    mm = re.search(r"MODELL (\S+)", text or "")
    return {"gpu": gpu, "gpu_name": gname.strip(), "wall_s": zahl(r"WALL ([\d.]+) s") or 0.0,
            "kalt_s": zahl(r"KALTSTART ([\d.]+) s"), "modell": mm.group(1) if mm else None,
            "rtf": zahl(r"RTF ([\d.]+)"), "audio_s": zahl(r"AUDIO ([\d.]+) s")}


def modal_stapel(werk, lg, bloecke, info, runde=0, paket=None, bdir=None, stage="500"):
    """Alle Bloecke einer Sprache in EINEM Modal-Lauf -> ({key: (wav, woerter, info)}, bericht{}).
    Modell-Pruefung: bericht MODELL != drama-3 -> ModellRueckfall. paket/bdir/stage fuer Proben (fish_probe)."""
    paket = paket or paket_name(werk, lg)
    d = os.path.join(config.BASE_DIR, "gpu_fish", paket)
    shutil.rmtree(os.path.join(d, "ref"), ignore_errors=True)
    os.makedirs(os.path.join(d, "ref"), exist_ok=True)
    clip = fish_motor.klon_clip(info["stimme"], lg)
    if not clip:
        raise RuntimeError(f"{info['stimme']}: kein klon_{lg}.wav im Archiv")
    shutil.copy2(clip, os.path.join(d, "ref", "ref.wav"))
    jobs = [_modal_jobs(b_, runde) for b_ in bloecke]
    manifest.json_atomar(os.path.join(d, "jobs.json"), {"werk": werk, "lang": lg, "stimme": info["stimme"],
                                                        "ref": {"datei": "ref.wav", "text": fish_motor.klon_text(lg)},
                                                        "jobs": jobs, "fa": not WHISPER_ANKER}, indent=1)
    cmd = [sys.executable, "-m", "modal", "run", "gpu_fish/fish_modal.py", "--paket", paket]
    print(f"[503] Modal Fish {lg}: {len(jobs)} Bloecke (Stapel, Resume im Volume)", flush=True)
    bp = os.path.join(d, "bericht.txt")
    if os.path.exists(bp):
        os.remove(bp)
    from pipeline import spuren as SP
    with SP.modal_platz():
        r = subprocess.run(cmd, cwd=config.BASE_DIR)
    roh = ""
    if os.path.exists(bp):
        with open(bp, encoding="utf-8") as f:
            roh = f.read()
    ber = bericht_lesen(roh)
    if ber["modell"] and ber["modell"] != "drama-3":
        raise fish_motor.ModellRueckfall(f"Modal-Checkpoint {ber['modell']} statt drama-3")
    if r.returncode != 0 and not os.path.isdir(os.path.join(d, "out")):
        raise RuntimeError(f"Modal-Fish {paket} Exit {r.returncode}")
    erg = {}
    bdir = bdir or block_dir(werk, lg)
    os.makedirs(bdir, exist_ok=True)
    for b_, j in zip(bloecke, jobs):
        w = os.path.join(d, "out", j["key"] + ".wav")
        js = os.path.join(d, "out", j["key"] + ".json")
        if not (os.path.exists(w) and os.path.exists(js)):
            continue
        p = os.path.join(bdir, f"{b_['ids'][0]}.wav")
        shutil.move(w, p + ".tmp")                 # verschieben: Block-WAV nur einmal auf der Platte
        os.replace(p + ".tmp", p)
        with open(js, encoding="utf-8") as f:
            o = json.load(f)
        inf = dict(o.get("info") or {}, weg="modal", gpu=ber["gpu"])
        with open(p[:-4] + ".json", "w", encoding="utf-8") as f:
            json.dump({"woerter": o["woerter"], "info": inf, "text": b_["text"]}, f, ensure_ascii=False)
        erg[b_["key"]] = (p, o["woerter"], inf)
    if not mock.aktiv() and ber["wall_s"]:
        usage_log.log_gpu(werk, stage, ber["wall_s"], gpu=ber["gpu"],
                          extra={"sprache": lg, "art": "fish-tts", "bloecke": len(erg), "kaltstart_s": ber["kalt_s"],
                                 "rtf": ber["rtf"], "audio_s": ber["audio_s"]})
    return erg, ber


# ============================================================ Handschnitt (05.12.2026, Schnitt-Monitor im Cockpit)
def hand_pfad(werk):
    return os.path.join(config.work_dir(werk), "500_schnitt_hand.json")


def hand_laden(werk):
    try:
        with open(hand_pfad(werk), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def hand_grenzen(werk, lg, b_):
    """Von Hand gesetzte Kanten fuer diesen Block, wenn sie zum aktuellen Block-Audio passen (sonst None)."""
    h = hand_laden(werk).get(f"{lg}/{b_['ids'][0]}") or {}
    g = h.get("grenzen")
    if not g or h.get("soll") != b_.get("soll") or len(g) != len(b_["beitraege"]) - 1:
        return None
    return [float(x) for x in g]


def hand_setzen(werk, lg, block, soll, grenzen, wer):
    d = hand_laden(werk)
    d[f"{lg}/{block}"] = {"soll": soll, "grenzen": [round(float(x), 3) for x in grenzen], "wer": wer,
                          "wann": status.jetzt()}
    manifest.json_atomar(hand_pfad(werk), d, indent=1)


def _schneiden(werk, lg, b_, wav, woerter, adir, whisper=None, schuetzen=()):
    """Block -> Satz-WAVs + Spannen. -> ({tid: {pfad, spannen, befund, gehoert}}, abdeckung).
    whisper: Wortzeiten -> Schnitt nach Whisper (schnitt_whisper); sonst MMS_FA."""
    whisper_alle = whisper or []
    x = _lesen(wav)
    je_w, kante_bef = {}, {}
    g_w, je_w, tr_w = schnitt_whisper(b_["beitraege"], whisper, x, lg=lg) if whisper else (None, {}, None)
    if g_w is not None:                                       # Whisper-Schnitt (Salami); MMS_FA nicht noetig
        g_w, kante_bef = kanten.pruefen_datei(wav, b_["beitraege"], whisper, x, SR, g_w, je_w, _pegel(x))   # MMS_FA bei Zweifel
        grenzen = g_w
        abd = 1.0 if tr_w >= ANKER_TREFFER_MIN else 0.0
        if tr_w < ANKER_TREFFER_MIN:
            print(f"[500] {lg}: Block {b_['ids'][0]}: Whisper findet nur {tr_w:.0%} des Textes", flush=True)
        ng = [i for i, j in je_w.items() if nicht_gehoert(j)]
        if ng:
            print(f"[500] {lg}: Block {b_['ids'][0]}: {len(ng)} Beitraege nicht gehoert {ng[:3]}", flush=True)
        whisper = None                                        # kein zweiter Anker-Lauf
    elif len(b_["beitraege"]) == 1:                           # ein Beitrag (Ueberschrift 'Szene.'): nichts zu schneiden
        grenzen, abd = [], 1.0
    else:
        grenzen, abd = schnittpunkte(b_["beitraege"], woerter, x)
        if grenzen is None:
            return {}, abd
    if whisper:
        grenzen, an = anker(b_["beitraege"], grenzen, whisper, x)
        if an["korrigiert"]:
            print(f"[500] {lg}: Block {b_['ids'][0]}: {an['korrigiert']} Grenzen per Whisper korrigiert", flush=True)
        if an["treffer"] is not None and an["treffer"] < ANKER_TREFFER_MIN:
            print(f"[500] {lg}: Block {b_['ids'][0]}: Whisper findet nur {an['treffer']:.0%} des Textes", flush=True)
            abd = 0.0
    hg = hand_grenzen(werk, lg, b_) if b_.get("soll") else None
    if hg is not None:                                        # Handschnitt gilt (Schnitt-Monitor)
        grenzen, abd, g_w, kante_bef = hg, 1.0, g_w if g_w is not None else [], {}
    ok_t, n_schnell = (True, 0) if g_w is not None else \
        tempo_ok(b_["beitraege"], grenzen, max((float(w["b"]) for w in woerter), default=0.0))
    if not ok_t:                                              # Zeitmarken unplausibel -> wie Abdeckung durchgefallen
        print(f"[500] {lg}: Block {b_['ids'][0]}: {n_schnell} Beitraege mit unmoeglichem Tempo (Zeitmarken verrutscht)", flush=True)
        abd = 0.0
    st = zerlegen(b_["beitraege"], x, grenzen)
    out = {}
    for tid in b_["tids"]:
        if tid.endswith(s430.FUELL):                          # Echo-Fuellung: vertont, aber kein Clip
            continue
        teil = [bt for bt in b_["beitraege"] if bt["tid"] == tid]
        a0, a1 = st[teil[0]["id"]][0], st[teil[-1]["id"]][1]
        pf = os.path.join(adir, f"{tid}.wav")
        if tid not in schuetzen:                              # nachvertonte Clips nie ueberschreiben (05.12.2026)
            _schreiben(pf, x[a0:a1])
        ng = any(nicht_gehoert(je_w[bt["id"]]) for bt in teil if bt["id"] in je_w)
        sp_ = [je_w[bt["id"]] for bt in teil if bt["id"] in je_w]
        sprech = round(max(j["b"] for j in sp_) - min(j["a"] for j in sp_), 3) \
            if sp_ and all(j.get("a") is not None and j.get("b") is not None for j in sp_) else None
        gehoert = None
        if g_w is not None and whisper_alle:
            ta, tb = a0 / SR, a1 / SR
            gehoert = " ".join(w["w"] for w in whisper_alle if ta - 0.05 <= float(w["a"]) < tb)
        voll = bool(sp_) and len(sp_) == len(teil) and all(j.get("laut") or j["treffer"] >= 0.8 for j in sp_)
        out[tid] = {"befund": "nicht_gehoert" if ng else None, "gehoert": gehoert, "sprech": sprech, "voll": voll,
                    "kanten": {bt["id"]: kante_bef[bt["id"]] for bt in teil if bt["id"] in kante_bef} or None,
                    "pfad": pf, "dauer": round((a1 - a0) / SR, 3), "spannen": [{"id": bt["id"], "fig": bt["fig"], "a": round((st[bt["id"]][0] - a0) / SR, 3),
                                             "b": round((st[bt["id"]][1] - a0) / SR, 3)} for bt in teil]}
    return out, abd


def vertonen(werk, lg, plan, info, m, rg, adir, units, versuche=2):
    """Offene Bloecke vertonen (api: <= 3 parallel; modal: ein Stapel-Lauf je Runde), schneiden, verbuchen.
    -> (befund {tid: grund}, n_bloecke, rueckfall)."""
    weg = (plan.get("weg") or {}).get("weg", "api")
    fid = info.get("fish_id")
    if weg == "modal":
        fid = fid or None
    elif not fid and not mock.aktiv():
        fid = fish_motor.fish_id(info["stimme"], lg, anlegen=True)
        info["fish_id"] = fid
    pause = {u["id"]: u.get("pause") for u in units}
    befund, rueckfall, n = {}, None, 0
    offen = list(plan["offen"])
    for runde in range(int(versuche) + 1):
        if not offen:
            break
        erg = {}
        if weg == "modal" and not mock.aktiv():
            try:
                erg, ber = modal_stapel(werk, lg, offen, info, runde)
                whisper_holen(werk, lg, erg)
                plan.setdefault("modal_berichte", []).append(ber)
            except fish_motor.ModellRueckfall as e:
                rueckfall = str(e)
        else:
            with cf.ThreadPoolExecutor(fish_motor.PARALLEL) as ex:
                futs = {ex.submit(_vertonen_block, werk, lg, b_, fid): b_ for b_ in offen}
                for fu in cf.as_completed(futs):
                    b_ = futs[fu]
                    try:
                        erg[b_["key"]] = fu.result()
                    except fish_motor.ModellRueckfall as e:
                        rueckfall = str(e)
                    except Exception as e:
                        print(f"[503] {lg} Block {b_['ids'][0]}: {type(e).__name__}: {str(e)[:160]}", flush=True)
        if rueckfall:
            break
        schlecht = []
        for b_ in offen:
            if b_["key"] not in erg:
                for t in b_["tids"]:
                    befund[t] = "fehlt"
                continue
            p, woerter, inf = erg[b_["key"]]
            n += 1
            saetze, abd = _schneiden(werk, lg, b_, p, woerter, adir, inf.get("whisper"))
            ok = ABDECKUNG[0] <= abd <= ABDECKUNG[1] or mock.aktiv()
            m.setzen(b_["key"], b_["soll"], datei=p, engine="fish", stimme=info["stimme"], fish_id=fid, weg=weg,
                     modell=f"fish-{fish_motor.MODELL}", q="mock" if mock.aktiv() else "neu", abdeckung=round(abd, 3),
                     bytes=inf.get("bytes"), saetze=b_["tids"], versuche=runde)
            for tid, s_ in saetze.items():
                h = manifest.hash_obj({"b": b_["soll"], "tid": tid})
                m.setzen(f"{lg}/{tid}", h, datei=s_["pfad"], engine="fish", stimme=info["stimme"],
                         modell=f"fish-{fish_motor.MODELL}", q="mock" if mock.aktiv() else "neu",
                         pruefung=s_.get("befund") or (None if ok else "zeitmarken"), versuche=runde,
                         block=b_["ids"][0], spannen=s_["spannen"], pause_ms=pause.get(tid), dauer=s_["dauer"],
                         gehoert=s_.get("gehoert"), sprech=s_.get("sprech"), voll=s_.get("voll"), kanten=s_.get("kanten"))
                befund[tid] = s_.get("befund") or (None if ok else "zeitmarken")
            if not ok:
                schlecht.append(b_)
        m.speichern()
        offen = schlecht
    if weg == "modal" and not mock.aktiv() and any(v == "nicht_gehoert" for v in befund.values()):
        nachvertonen(werk, lg, plan, info, m, adir, befund)
    return befund, n, rueckfall


# ============================================================ Nachvertonung (04.12.2026)
REPARATUR_RUNDEN = 2


def gehoert_im_clip(beitraege, whisper, lg=None):
    """Mini-Block (ein Satz): Anteil der Sollwoerter, die Whisper hoert, und Zeitspanne erstes..letztes Wort."""
    soll = [n for b in beitraege for n in (_wort(w) for w in _klartext(b["text"]).split()) if n]
    ist = [(_wort(w["w"]), float(w["a"]), float(w["b"])) for w in _ziffern_als_woerter(whisper, lg)]
    ist = [w for w in ist if w[0]]
    if not soll:
        return 1.0, None
    zu = _abgleich(soll, [w[0] for w in ist]) if ist else {}
    if not zu:
        return 0.0, None
    js = sorted(zu.values())
    return len(zu) / len(soll), (ist[js[0]][1], ist[js[-1]][2])


RAHMEN = {"de": ("{f} fragt nach:", "{f} sagt:"), "en": ("{f} asks:", "{f} says:")}


def rahmen_text(beitraege, lg):
    """Erzaehler-Rahmen vor einer Nachvertonung (05.12.2026, CK): gibt Fish Zusammenhang, damit kurze Zeilen und
    Wiederholungen gesprochen und Fragen als Fragen betont werden. Wird nach der Vertonung wieder abgeschnitten."""
    figs = [b["fig"] for b in beitraege if b.get("fig") and b["fig"] != s430.ERZ]
    if not figs or lg not in RAHMEN:
        return ""
    frage = _klartext(beitraege[-1]["text"]).rstrip().endswith("?")
    return RAHMEN[lg][0 if frage else 1].format(f=figs[0]) + "\n\n"


def _nach_api(werk, lg, mini, info):
    """Nachvertonung ueber die Fish-API (nur Somnio): je Schnipsel ein Aufruf, Wortzeiten von Fish (kein Whisper).
    -> {key: (wav, woerter, info)}; Fehler -> {} (Rueckfall Modal)."""
    try:
        fid = info.get("fish_id") or fish_motor.fish_id(info["stimme"], lg, anlegen=True)
    except Exception as e:
        print(f"[503] {lg}: Fish-API nicht nutzbar ({type(e).__name__}: {str(e)[:100]}) - Modal", flush=True)
        return {}
    erg = {}
    for mb in mini:
        try:
            p, w, inf = _vertonen_block(werk, lg, mb, fid)
            inf = dict(inf, weg="api", whisper=w)
            erg[mb["key"]] = (p, w, inf)
        except Exception as e:
            print(f"[503] {lg}: Fish-API {mb['tids'][0]}: {type(e).__name__}: {str(e)[:100]}", flush=True)
    return erg


def nachvertonen(werk, lg, plan, info, m, adir, befund):
    """Saetze mit Befund 'nicht_gehoert' einzeln (Mini-Block mit ihrer Anweisung) neu vertonen, per Whisper pruefen,
    bei Erfolg den Clip ersetzen. Alle Fehlstellen einer Sprache in EINEM Modal-Lauf je Runde. -> Anzahl repariert."""
    lex = plan.get("lex") or (lambda t: t)
    nach_tid, block_von = {}, {}
    for b in plan["beitraege"]:
        nach_tid.setdefault(b["tid"], []).append(b)
    for b_ in plan["bloecke"]:
        for t in b_.get("tids") or []:
            block_von[t] = b_
    offen = [t for t, gr in befund.items() if gr == "nicht_gehoert" and t in nach_tid and t in block_von]
    repariert = 0
    for runde in range(REPARATUR_RUNDEN):
        if not offen:
            break
        mini = []
        for t in offen:
            txt = lex(rahmen_text(nach_tid[t], lg) + s430.block_text(nach_tid[t]))
            mini.append({"key": f"{lg}/_fish/rep_{t}", "ids": [f"rep_{t}"], "tids": [t], "beitraege": nach_tid[t],
                         "text": txt, "nr": 0, "kap": t[:4],
                         "soll": manifest.hash_obj({"t": txt, "rep": runde, "m": fish_motor.MODELL, "v": VERSION})})
        api = bool(plan.get("nach_api"))
        print(f"[503] {lg}: Nachvertonung Runde {runde + 1}: {len(mini)} nicht gehoerte Saetze einzeln mit Rahmen"
              f" ({'Fish-API' if api else 'Modal'})", flush=True)
        erg = _nach_api(werk, lg, mini, info) if api else {}
        if not erg:
            try:
                erg, _ber = modal_stapel(werk, lg, mini, info, runde=10 + runde)
            except Exception as e:
                print(f"[503] {lg}: Nachvertonung nicht moeglich ({type(e).__name__}: {str(e)[:120]})", flush=True)
                break
            whisper_holen(werk, lg, erg)
        noch = []
        for mb in mini:
            t = mb["tids"][0]
            if mb["key"] not in erg:
                noch.append(t)
                continue
            p, _w, inf = erg[mb["key"]]
            q, span = gehoert_im_clip(mb["beitraege"], inf.get("whisper"), lg)
            x = _lesen(p)
            sch = kanten.satz_schneiden(x, SR, mb["beitraege"], rahmen_text(mb["beitraege"], lg), inf.get("whisper"),
                                        lg) if q >= 0.6 else None
            if sch is None and q >= 0.6 and len(mb["beitraege"]) > 1 and kanten.trennen_noetig(mb["beitraege"]):
                noch.append(t)                           # 13.12.2026: Mischsatz ohne sichere Kanten nie als Ganzes je
                continue                                 # Abschnitt verbuchen (wurde im Hoerspiel doppelt gebaut)
            if span is not None:                         # Rahmen abschneiden: Mitte der Pause vor dem Zieltext
                mp = _pausenmitte(_pegel(x), max(0.0, span[0] - 0.8), span[0] + 0.05)
                if mp is not None and mp < span[0]:
                    span = (mp + 0.15, span[1])
            if (q < 0.6 or span is None) and sum(len(_klartext(b["text"]).split()) for b in mb["beitraege"]) <= 3:
                isl = _inseln(x, 0.0, len(x) / SR, 0.02 * float(np.percentile(
                    [float(np.mean(x[j:j + 240] ** 2)) for j in range(0, max(1, len(x) - 240), 240)] or [0.0], 95)))
                if isl:                                  # Ausruf: Whisper schreibt ihn nicht, aber er ist hoerbar
                    q, span = 1.0, (isl[-1][0], isl[-1][1])   # letzter Lautblock (davor ggf. der Rahmen)
            if q < 0.6 or span is None:
                noch.append(t)
                continue
            a, b, kt = (sch[0], sch[1], sch[2]) if sch else (
                max(0.0, span[0] - 0.15), min(len(x) / SR, span[1] + 0.3), [])
            pf = os.path.join(adir, f"{t}.wav")
            a0, a1 = int(a * SR), min(len(x), int(b * SR))
            _schreiben(pf, x[a0:a1])
            b_ = block_von[t]
            dauer = round((a1 - a0) / SR, 3)
            m.setzen(f"{lg}/{t}", manifest.hash_obj({"b": b_["soll"], "tid": t}), datei=pf, engine="fish",
                     stimme=info["stimme"], modell=f"fish-{fish_motor.MODELL}", q="nachvertont", pruefung=None,
                     versuche=runde + 1, block=b_["ids"][0], dauer=dauer,
                     spannen=kanten.spannen(mb["beitraege"], a, b, kt) if len(kt) == len(mb["beitraege"]) - 1
                     else kanten.ein_abschnitt(mb["beitraege"], dauer), schnitt_weg=sch[3] if sch else None,
                     gehoert=" ".join(w["w"] for w in inf.get("whisper") or []))
            befund[t] = None
            repariert += 1
        m.speichern()
        offen = noch
    if repariert or offen:
        print(f"[503] {lg}: Nachvertonung: {repariert} repariert, {len(offen)} weiter nicht gehoert", flush=True)
    return repariert


def gate_sprache(g, m, lg, plan, units, befund, rg, trocken, probe, werk=None):
    """Pruefungen je Sprache (Muster 500). Hoerliste im Format des 500-Monitors (auffaellig/angenommen) + Bloecke."""
    from pipeline import s500_vertonung_gemini as s500
    ids = [u["id"] for u in units]
    fehlt = [t for t in ids if not m.datei_aktuell(f"{lg}/{t}")]
    ent = (s500._json(s500.entscheidungen_pfad(werk), {}) or {}) if werk else {}
    texte = {u["id"]: u["text"] for u in units}
    # 04.12.2026: Whisper-Schnitt -> Sprechzeit (erstes..letztes gehoertes Wort) statt Cliplaenge (Pause davor)
    dauern = {t: float((m.get(f"{lg}/{t}") or {}).get("sprech") or (m.get(f"{lg}/{t}") or {}).get("dauer") or 0)
              for t in ids if m.get(f"{lg}/{t}")}
    q = sorted(d / max(1, len(texte[t])) for t, d in dauern.items() if d and len(texte.get(t, "")) >= 15)
    med = q[len(q) // 2] if len(q) >= 20 else None
    auff, angen = [], []
    for t in ids:
        k = f"{lg}/{t}"
        e = m.get(k) or {}
        if not e or not m.datei_aktuell(k):
            continue
        inf = s500.wav_info(m._abs(e["datei"]))
        inf_p = dict(inf, dauer=e["sprech"]) if e.get("sprech") and not inf["leer"] else inf
        grund = befund.get(t) or e.get("pruefung") or s500._grund_lokal(inf_p, texte[t], med, rg)
        if e.get("voll") and grund in ("dauer", "zu_kurz", "zu_lang"):
            grund = None                                  # 04.12.2026: Whisper hat den ganzen Satz im Clip gehoert
        if not trocken:
            e["dauer"], e["pruefung"] = inf["dauer"], grund
            if not grund and "unsicher" in (e.get("kanten") or {}).values():
                grund = "kante_unsicher"                  # 13.12.2026: Whisper und MMS_FA uneinig, keine Pause
        if not grund or grund == "nachklang":
            continue
        z = {"id": t, "grund": grund, "block": e.get("block"), "datei": e["datei"], "dauer": inf["dauer"],
             "versuche": e.get("versuche"), "text": texte[t], "gehoert": e.get("gehoert")}
        a = ent.get(k)
        if a and a.get("datei_hash") == e.get("datei_hash"):
            angen.append(dict(z, wer=a.get("wer"), wann=a.get("wann"), grund_annahme=a.get("grund")))
        else:
            auff.append(z)
    bloecke = []
    for b_ in plan["bloecke"]:
        e = m.get(b_.get("key") or f"{lg}/_fish/{b_['ids'][0]}") or {}
        bloecke.append({"nr": b_["nr"], "kap": b_["kap"], "erste": b_["ids"][0], "saetze": len(b_.get("tids") or []),
                        "erster_satz": (b_.get("tids") or [None])[0], "zeichen": b_["zeichen"],
                        "datei": e.get("datei"), "abdeckung": e.get("abdeckung"), "versuche": e.get("versuche"),
                        "offen": any(o is b_ for o in plan["offen"])})
    out = {"auffaellig": auff, "angenommen": angen, "fehlt": fehlt, "bloecke": bloecke, "quelle": plan["quelle"],
           "engine": "fish", "stimme": (plan.get("info") or {}).get("stimme")}
    if trocken:
        g.hinweis(f"abdeckung_{lg}", not fehlt, wert=len(fehlt),
                  text=f"{lg}: {len(ids) - len(fehlt)}/{len(ids)} Saetze vorhanden; offen {len(plan['offen'])} Bloecke "
                       f"({plan['zeichen']} Z., ~{plan['usd']:.2f} $, Quelle {plan['quelle']})")
        return out
    m.speichern()
    if not probe and not plan.get("gesperrt"):
        g.pruefe(f"abdeckung_{lg}", not fehlt, wert=len(fehlt), bei_fehler="stopp", ruecksprung="500",
                 text=f"{lg}: Saetze mit aktueller Fish-WAV {len(ids) - len(fehlt)}/{len(ids)}"
                      + (f" – fehlt {fehlt[:4]}" if fehlt else ""))
    anteil = len(auff) / max(1, len(ids))
    g.pruefe(f"auffaellig_{lg}", anteil <= float(rg["auffaellig_max"]), wert=round(anteil, 4),
             bei_fehler="mensch", ruecksprung="500",
             text=f"{lg}: auffaellige Saetze {len(auff)} ({anteil:.1%}) <= {float(rg['auffaellig_max']):.0%} "
                  f"(Hoerliste work/500_pruefung.json)")
    if angen:
        g.hinweis(f"angenommen_{lg}", False, wert=len(angen),
                  text=f"{lg}: {len(angen)} auffaellige Saetze angenommen (Vermerk 500_entscheidungen.json)")
    return out


def _rep_wiederherstellen(werk, lg, tid, adir, m, beitraege=None):
    """Nachvertonten Clip aus work/_500/<lg>/fish/rep_<tid>.wav neu schneiden (lokal, 0 $): Rahmen ab, Abschnitte an den
    Wortzeiten. Ohne sichere Kanten bleibt der Clip, wie er ist. -> bool."""
    rep = os.path.join(block_dir(werk, lg), f"rep_{tid}.wav")
    js = rep[:-4] + ".json"
    e = m.get(f"{lg}/{tid}") or {}
    if not (os.path.exists(rep) and os.path.exists(js) and e):
        return False
    with open(js, encoding="utf-8") as f:
        o = json.load(f)
    x = _lesen(rep)
    w = o.get("whisper") or (o.get("woerter") if not (o.get("info") or {}).get("weg") == "modal" else None) or []
    sch = kanten.satz_schneiden(x, SR, beitraege, rahmen_text(beitraege, lg), w, lg) if beitraege else None
    if sch is None:
        if os.path.exists(os.path.join(adir, f"{tid}.wav")) or beitraege and kanten.trennen_noetig(beitraege):
            return False
        _q, span = gehoert_im_clip(beitraege, w, lg) if beitraege else (0, None)
        span = span or ((float(w[0]["a"]), float(w[-1]["b"])) if w else (0.0, len(x) / SR))
        sch = (max(0.0, span[0] - 0.15), min(len(x) / SR, span[1] + 0.3), [], None)
    a, b, kt, weg = sch
    a0, a1 = int(a * SR), min(len(x), int(b * SR))
    pf = os.path.join(adir, f"{tid}.wav")
    _schreiben(pf, x[a0:a1])
    dauer = round((a1 - a0) / SR, 3)
    felder = {k: v for k, v in e.items()
              if k not in ("eingang", "zeit", "datei", "datei_hash", "datei_sig", "dauer", "spannen", "schnitt_weg")}
    sp = kanten.spannen(beitraege, a, b, kt) if beitraege and len(kt) == len(beitraege) - 1 else \
        kanten.ein_abschnitt(beitraege, dauer) if beitraege else e.get("spannen")
    m.setzen(f"{lg}/{tid}", e.get("eingang"), datei=pf, **felder, dauer=dauer, spannen=sp, schnitt_weg=weg)
    print(f"[503] {lg}: {tid} aus Nachvertonung wiederhergestellt", flush=True)
    return True


def _aus_block(werk, lg, b_, tid, adir, m):
    """Nachvertonter Satz, dessen Aufnahme unbrauchbar ist: Satz aus der urspruenglichen Blockaufnahme schneiden. Er galt
    dort oft nur als nicht gehoert, weil Whisper ihn anders schreibt ("nichts desto weniger"). MMS_FA muss jeden
    Abschnitt sicher finden. -> bool."""
    wav = os.path.join(block_dir(werk, lg), f"{b_['ids'][0]}.wav")
    if not (os.path.exists(wav) and os.path.exists(wav[:-4] + ".json")) or m.braucht_neu(b_["key"], b_["soll"]):
        return False
    with open(wav[:-4] + ".json", encoding="utf-8") as f:
        whisper = json.load(f).get("whisper") or []
    x, bts = _lesen(wav), b_["beitraege"]
    g = schnitt_whisper(bts, whisper, x, lg=lg)[0] if whisper else None
    if g is None:
        return False
    i = [k for k, bt in enumerate(bts) if bt["tid"] == tid]
    a = g[i[0] - 1] if i[0] else 0.0
    b = g[i[-1]] if i[-1] < len(g) else len(x) / SR
    y, teil = x[int(a * SR):int(b * SR)], [bts[k] for k in i]
    sch = kanten.satz_schneiden(y, SR, teil, "", [], lg)
    if sch is None or sch[3] != "fa":
        return False
    e, pf, dauer = m.get(f"{lg}/{tid}") or {}, os.path.join(adir, f"{tid}.wav"), round(len(y) / SR, 3)
    _schreiben(pf, y)
    felder = {k: v for k, v in e.items()
              if k not in ("eingang", "zeit", "datei", "datei_hash", "datei_sig", "dauer", "spannen", "schnitt_weg")}
    m.setzen(f"{lg}/{tid}", e.get("eingang"), datei=pf, **felder, dauer=dauer, schnitt_weg="block",
             spannen=kanten.spannen(teil, 0.0, dauer, sch[2]))
    print(f"[503] {lg}: {tid} aus der Blockaufnahme geschnitten", flush=True)
    return True


def abschnitte_reparieren(werk, lg, p, m, adir, saetze=None):
    """--abschnitte-reparieren (13.12.2026): nur nachvertonte Saetze mit falschen Abschnitten oder zu kurzem Clip aus ihrer
    gespeicherten Aufnahme neu schneiden (saetze = Auswahl). Alle anderen Clips bleiben unberuehrt, 0 $. Fehlen in der
    Aufnahme Woerter, bleibt der Satz im Befund 'abschnitte'; neu gesprochen wird er nur mit --nachvertonen (Fish, kostet).
    -> (befund, n)."""
    befund, n = {}, 0
    for b_ in p["bloecke"]:
        for t in b_["tids"]:
            e = m.get(f"{lg}/{t}") or {}
            if e.get("q") != "nachvertont" or saetze and t not in saetze:
                continue
            teil = [bt for bt in b_["beitraege"] if bt["tid"] == t]
            if not kanten.spannen_fehler(e.get("spannen"), e.get("dauer")) and not kanten.zu_kurz(teil, e.get("dauer")):
                continue
            if _rep_wiederherstellen(werk, lg, t, adir, m, teil) or _aus_block(werk, lg, b_, t, adir, m):
                n += 1
            else:
                befund[t] = "abschnitte"
    m.speichern()
    print(f"[503] {lg}: {n} nachvertonte Saetze in Abschnitte geschnitten, {len(befund)} offen", flush=True)
    return befund, n


def schneiden_neu(werk, lg, p, m, adir, nur_block=None):
    """--neu-schneiden (04.12.2026): vorhandene Block-WAVs + gespeicherte Whisper-Woerter frisch schneiden, ohne Fish
    und ohne neuen Whisper-Lauf. Nur aktuelle Bloecke (Blockhash passt); bereits nachvertonte Saetze bleiben, wenn der
    Neuschnitt sie wieder nicht hoert. Danach Nachvertonung fuer 'nicht_gehoert'. -> (befund, n_bloecke)."""
    befund, n = {}, 0
    bdir = block_dir(werk, lg)
    for b_ in p["bloecke"]:
        if nur_block and b_["ids"][0] != nur_block:
            continue
        wav = os.path.join(bdir, f"{b_['ids'][0]}.wav")
        js = wav[:-4] + ".json"
        if not (os.path.exists(wav) and os.path.exists(js)) or m.braucht_neu(b_["key"], b_["soll"]):
            continue
        with open(js, encoding="utf-8") as f:
            o = json.load(f)
        schutz = {t for t in b_["tids"] if (m.get(f"{lg}/{t}") or {}).get("q") == "nachvertont"}
        saetze, abd = _schneiden(werk, lg, b_, wav, o.get("woerter") or [], adir, o.get("whisper"), schutz)
        if not saetze:
            continue
        for t in schutz:
            e = m.get(f"{lg}/{t}") or {}
            teil = [bt for bt in b_["beitraege"] if bt["tid"] == t]
            if not m.datei_aktuell(f"{lg}/{t}") or kanten.spannen_fehler(e.get("spannen"), e.get("dauer")) \
                    or kanten.zu_kurz(teil, e.get("dauer")):
                _rep_wiederherstellen(werk, lg, t, adir, m, teil)
        n += 1
        ok = ABDECKUNG[0] <= abd <= ABDECKUNG[1]
        alt_v = (m.get(b_["key"]) or {}).get("versuche") or 0
        for tid, s_ in saetze.items():
            if tid in schutz:                             # Nachvertonung bleibt; nicht trennbar -> Hoerliste
                e = m.get(f"{lg}/{tid}") or {}
                befund[tid] = "abschnitte" if kanten.spannen_fehler(e.get("spannen"), e.get("dauer")) else None
                continue
            h = manifest.hash_obj({"b": b_["soll"], "tid": tid})
            m.setzen(f"{lg}/{tid}", h, datei=s_["pfad"], engine="fish", stimme=p["info"]["stimme"],
                     modell=f"fish-{fish_motor.MODELL}", q="neu_geschnitten",
                     pruefung=s_.get("befund") or (None if ok else "zeitmarken"), versuche=alt_v,
                     block=b_["ids"][0], spannen=s_["spannen"], dauer=s_["dauer"],
                     gehoert=s_.get("gehoert"), sprech=s_.get("sprech"), voll=s_.get("voll"), kanten=s_.get("kanten"))
            befund[tid] = s_.get("befund") or (None if ok else "zeitmarken")
    m.speichern()
    print(f"[503] {lg}: neu geschnitten {n} Bloecke, nicht gehoert "
          f"{sum(1 for v in befund.values() if v == 'nicht_gehoert')}", flush=True)
    if p["weg"]["weg"] == "modal" and not mock.aktiv() and any(v == "nicht_gehoert" for v in befund.values()):
        nachvertonen(werk, lg, p, p["info"], m, adir, befund)
    return befund, n


def run(werk, g, b, rg, c, data, m, wer, saetze=None, kapitel=None, nur_lang=None, neu=False, probe=None,
        kosten_freigeben=None, trocken=False, sprachen=None, neu_schneiden=False, schnitt_hand=None,
        reparieren=False, nachvertonen_ok=False):
    """Stage 500 fuer Sprachen mit Motor fish (aus s500.run aufgerufen, Gate g dort angelegt und vorgeprueft)."""
    from pipeline import s500_vertonung_gemini as s500
    regie = s430.laden(werk) or {}
    hs = set(s430.ziele(b))
    plan, je_sprache, pruef = {}, {}, {}
    for lg in sprachen:
        if nur_lang and lg != nur_lang:
            continue
        if lg in hs:
            z = status.zustand(werk, "430")
            if trocken:
                g.hinweis(f"gate_430_{lg}", z in status.FREI, text=f"{lg}: Gate 430: {z}")
            elif not g.pflicht(f"gate_430_{lg}", z in status.FREI and lg in (regie.get("sprachen") or {}), wert=z,
                               ruecksprung="430", text=f"{lg}: Fish-Regie 430 frei + Sprache vorhanden ({z})"):
                continue
        st, info, fe = stimme_fish(c, lg)
        if not g.pflicht(f"stimme_{lg}", fe is None, ruecksprung="410",
                         text=f"{lg}: Fish-Erzaehler" + (f" – {fe}" if fe else f" ({info['stimme']}, "
                                                          f"{'Modell ' + info['fish_id'] if info.get('fish_id') else 'Fish-Modell wird angelegt'})")):
            continue
        units, _ = s500.einheiten(data, lg)
        lex, n_lex = s500._lexikon(werk, lg)
        p = planen(werk, lg, data, regie, info, lex, m, saetze or (), set(kapitel or ()), neu, probe)
        p.update(info=info, stufe=st, units=units, n_lex=n_lex, engine="fish")
        w = fish_motor.weg(b, lg, sum(len(b_["text"]) for b_ in p["bloecke"]), einzel=bool(saetze) and not neu)
        if not g.pflicht(f"weg_{lg}", w["stopp"] is None, wert=w, ruecksprung="500",
                         text=f"{lg}: Fish-Weg {w['weg']} ({w['grund']})" + (f" – {w['stopp']}" if w["stopp"] else "")):
            continue
        p["weg"] = w
        # 05.12.2026: Nachvertonungs-Schnipsel bei Somnio ueber die Fish-API (kein H100-Kaltstart); Kunden/EU: Modal
        p["nach_api"] = (getattr(b, "mandant", None) == "somnio" and not getattr(config, "EU_MODUS", False)
                         and (getattr(b, "roh", None) or {}).get("modus") != "eu")
        if w["weg"] == "modal":
            sch = fish_motor.modal_schaetzung(p.get("gesprochen", p["zeichen"]))
            p["modal"] = sch
            p["usd"] = round((sch["usd"] + sch["kaltstart_usd"]) * float(getattr(config, "FISH_MODAL_AUFSCHLAG", 1.2))
                             if p["offen"] else 0.0, 4)
        plan[lg] = p
    if schnitt_hand:                                     # Schnitt-Monitor: Kanten eines Blocks von Hand
        neu_schneiden = True
    if neu_schneiden or reparieren:                     # nur schneiden: nichts neu vertonen (Nachvertonung separat)
        for p in plan.values():
            p["offen"], p["usd"] = [], 0.0
    usd = round(sum(p["usd"] for p in plan.values()), 4)
    g.metrik("kosten_usd", usd)
    g.metrik("kosten_je_sprache", {lg: {"engine": "fish", "weg": p["weg"]["weg"], "grund": p["weg"]["grund"],
                                        "modal": p.get("modal"), "bloecke": len(p["offen"]), "zeichen": p["zeichen"],
                                        "saetze": sum(len(b_["tids"]) for b_ in p["offen"]),
                                        "bytes": sum(len(b_["text"].encode("utf-8")) for b_ in p["offen"]),
                                        "usd": p["usd"]} for lg, p in plan.items()})
    g.metrik("offen", {lg: len(p["offen"]) for lg, p in plan.items()})
    if g.fehler():
        g.entscheide(schreiben=not trocken)
        return g
    if not trocken and not mock.aktiv() and any(p["offen"] for p in plan.values()):
        kf = kosten_freigeben if isinstance(kosten_freigeben, dict) else (
            {"*": kosten_freigeben} if kosten_freigeben is not None else {})
        im_budget = b.mandant_art == "somnio" and usd <= float(rg["budget"])
        frei = set(plan) if im_budget else s500._freigabe_je_sprache(kf, plan)
        frei |= {lg for lg, p in plan.items() if p["usd"] < float(getattr(config, "KOSTEN_KLEINBETRAG_USD", 0.01))}
        mit = {lg for lg, p in plan.items() if p["offen"]}
        gesperrt = mit - frei
        for lg in sorted(gesperrt):
            p = plan[lg]
            g.pruefe(f"kosten_{lg}", False, wert=p["usd"], bei_fehler="mensch", ruecksprung="500",
                     text=f"{lg}: Kosten ~{p['usd']:.2f} $ fuer {len(p['offen'])} Bloecke (Fish {fish_motor.MODELL} "
                          f"{p['weg']['weg']}, "
                          f"{p['zeichen']} Z.) nicht freigegeben – Freigabe im Cockpit (Monitor 500) bzw. "
                          f"--kosten-freigeben {lg}={p['usd']:.2f}")
            p["offen"], p["gesperrt"] = [], True
        if mit and gesperrt == mit:
            g.entscheide(schreiben=True)
            return g
        if not im_budget:
            for lg in sorted(mit - gesperrt):
                s500._kosten_protokoll(werk, {"wann": status.jetzt(), "wer": wer, "sprache": lg, "engine": "fish",
                                              "usd": plan[lg]["usd"], "bloecke": len(plan[lg]["offen"]),
                                              "grenze": float(kf.get(lg, kf.get("*", 0)))})
    ausfall = None
    for lg, p in plan.items():
        befund, n_bl = {}, 0
        if reparieren and not trocken:
            befund, n_bl = abschnitte_reparieren(werk, lg, p, m, s500.audio_dir(werk, lg), set(saetze or ()))
            if nachvertonen_ok and befund:
                befund = {t: "nicht_gehoert" for t in befund}
                nachvertonen(werk, lg, p, p["info"], m, s500.audio_dir(werk, lg), befund)
        elif neu_schneiden and not trocken:
            usage_log.set_context(werk, "500", sprache=lg)
            nb = None
            if schnitt_hand and schnitt_hand.get("lg") == lg:
                nb = schnitt_hand["block"]
                b_ = next((x for x in p["bloecke"] if x["ids"][0] == nb), None)
                if b_ is None or len(schnitt_hand["grenzen"]) != len(b_["beitraege"]) - 1:
                    raise ValueError(f"Schnitt-Monitor: Block {nb} ({lg}) unbekannt oder Kantenzahl passt nicht")
                hand_setzen(werk, lg, nb, b_["soll"], schnitt_hand["grenzen"], wer)
                print(f"[503] {lg}: Block {nb}: {len(schnitt_hand['grenzen'])} Kanten von Hand ({wer})", flush=True)
            elif schnitt_hand:
                nb = "-"                                   # andere Sprache: nichts schneiden
            befund, n_bl = schneiden_neu(werk, lg, p, m, s500.audio_dir(werk, lg), nur_block=nb)
        elif p["offen"] and not trocken:
            usage_log.set_context(werk, "500", sprache=lg)
            adir = s500.audio_dir(werk, lg)
            print(f"[503] {lg} (Fish {fish_motor.MODELL} {p['weg']['weg']}, {p['info']['stimme']}): {len(p['offen'])} Bloecke, "
                  f"{p['zeichen']} Zeichen, ~{p['usd']:.2f} $ (Quelle {p['quelle']})", flush=True)
            try:
                befund, n_bl, rf = vertonen(werk, lg, p, p["info"], m, rg, adir, p["units"], rg["versuche"])
            except Exception as e:
                rf, ausfall = None, f"{lg}: {type(e).__name__}: {str(e)[:160]}"
            if rf:
                g.pflicht(f"modell_{lg}", False, ruecksprung="500",
                          text=f"{lg}: Fish-Modell-Rueckfall – {rf} (Header model: {fish_motor.MODELL} pruefen)")
        pruef[lg] = gate_sprache(g, m, lg, p, p["units"], befund, rg, trocken, probe, werk)
        ber = (p.get("modal_berichte") or [None])[-1]
        je_sprache[lg] = {"engine": "fish", "weg": p["weg"]["weg"], "weg_grund": p["weg"]["grund"],
                          "modal_bericht": ber, "stufe": p["stufe"], "stimme": p["info"]["stimme"],
                          "fish_id": p["info"].get("fish_id"), "modell": fish_motor.MODELL,
                          "einheiten": len(p["units"]), "bloecke": len(p["bloecke"]), "vertont_bloecke": n_bl,
                          "quelle": p["quelle"], "lexikon": p["n_lex"]}
    if ausfall:
        g.pflicht("lauf", False, ruecksprung="500", text=f"Vertonung abgebrochen – {ausfall}")
    alle = [f"{lg}/{u['id']}" for lg, p in plan.items() for u in p["units"]]
    g.mock(sum(1 for k in alle if (m.get(k) or {}).get("q") == "mock"), ruecksprung="500")
    aus_hash = manifest.hash_obj({k: (m.get(k) or {}).get("datei_hash") for k in alle})
    g.metrik("ausgabe_hash", aus_hash)
    g.metrik("je_sprache", je_sprache)
    if not probe:
        g.freigabe(aus_hash, "Audio unveraendert", ausser=("kosten",))
    if not trocken:
        # 05.12.2026: Lauf mit --lang ergaenzt, statt die andere Sprache zu loeschen (510 prueft je_sprache)
        m.meta.update({"je_sprache": dict(m.meta.get("je_sprache") or {}, **je_sprache), "ausgabe_hash": aus_hash, "regler": rg, "motor": "fish",
                       "fish_weg": dict(m.meta.get("fish_weg") or {}, **{lg: p["weg"] for lg, p in plan.items()})})
        if plan:
            m.speichern()
        pp = os.path.join(config.work_dir(werk), "500_pruefung.json")
        try:                                              # 05.12.2026: andere Sprachen nicht verlieren (--lang)
            with open(pp, encoding="utf-8") as f:
                alt_p = json.load(f)
        except (OSError, ValueError):
            alt_p = {}
        manifest.json_atomar(pp, dict(alt_p, **pruef) if isinstance(alt_p, dict) else pruef, indent=1)
    g.entscheide(mensch_immer=bool(probe), mensch_grund=f"Probe {probe} Bloecke je Sprache – anhoeren, dann Volllauf"
                 if probe else None, schreiben=not trocken)
    g.pruef = pruef
    return g
