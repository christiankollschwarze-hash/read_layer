"""Schnittkern: wo ein Satz aufhoert, der naechste anfaengt und wie ein Clip zugeschnitten wird (14.12.2026).

Wortgleich aus s503 (_leise bis _grenze), kanten (_schnitt) und s520 (klang, schneiden) hierher gezogen, damit alte und neue Stage 500 mit
denselben, am Ohr geeichten Regeln schneiden und sie den Umbau ueberleben. 503, 520 und kanten fuehren die Namen weiter.

  _grenze(...)        Schnittstelle zwischen zwei Saetzen: Pausenmitte (CK-Korrekturen: im Mittel 10 ms daneben), sonst
                      Klangende + Konsonanten-Nachlauf (schnitt_lib: Plosiv 70, Frikativ 120 ms) und Energietal
  _schnitt(...)       dasselbe fuer Wortzeiten aus MMS_FA (aus kanten, Redetrennung): Pausenmitte, sonst leisester Punkt
                      zwischen den Woertern. _grenze ist auf unscharfe Whisper-Zeiten gebaut und sucht bei zu frueh
                      gemeldetem Wortende bis 0,8 s weiter; mit MMS_FA-Zeiten kann sie so einen kurzen Satz ueberspringen
  schneiden(...)      Clip auf Klang zuschneiden, Raender ab Klanganfang/-ende, 10 ms Blenden
"""
import numpy as np

SR = 24000


# ============================================================ Grenze zwischen zwei Saetzen (aus 503)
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


def _schnitt(x, sr, pegel, ende, anf):
    """Schnitt zwischen Wortende und naechstem Wortanfang aus MMS_FA (s): Pausenmitte, sonst leisester Punkt dazwischen."""
    m = _pausenmitte(pegel, ende - 0.02, anf + 0.02)
    if m is not None and ende - 0.1 <= m <= anf + 0.1:
        return m
    return _leise(x, ende, anf, sr) if anf > ende else (ende + anf) / 2


# ============================================================ Clip zuschneiden (aus 520)
KLANG_DB = -40.0                 # Klang = Frame ueber Satzpegel (p95) -40 dB
KLANG_LUECKE = 0.08              # Luecke im Klang (Plosiv-Verschluss) bis 80 ms gehoert noch zum Wort
KLANG_NACH_MAX = 0.35            # Suche hinter dem FA-Wortende hoechstens 350 ms (kein Atmer)
KLANG_VOR_MAX = 0.20             # Suche vor dem FA-Wortanfang hoechstens 200 ms
EIN, AUS = 0.01, 0.01            # Ein-/Ausblendung an den Raendern (s); Ende 10 ms (vorher 30, Auslaut)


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

