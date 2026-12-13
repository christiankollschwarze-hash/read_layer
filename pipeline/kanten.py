"""Schnittkanten (13.12.2026, Redetrennung Punkt 1+2): Wortende aus Whisper UND MMS_FA, Schnitt in der Pause danach.
Funktion:     Zweitmeinung fuer auffaellige Kanten des Whisper-Schnitts (503) und Schnitt nachvertonter Saetze.
Wirkungsweise: Whisper setzt das Wortende oft zu frueh und gleich dem Anfang des naechsten Worts; die Kante landet dann im
              Auslaut. MMS_FA richtet ein kurzes Fenster um die Kante aus (lokal, CPU, 0 $). Verschoben wird nur, wenn
              dort wirklich eine Pause liegt; sonst bleibt die Kante und gilt als unsicher (Schnitt-Monitor).
Aufrufer:     pipeline/s503_vertonung_fish (_schneiden, nachvertonen, _rep_wiederherstellen).
Abschalten:   READLAYER_KANTEN_FA=aus.
"""
import json
import os
import re
import tempfile

from pipeline import manifest, mock

AN = os.environ.get("READLAYER_KANTEN_FA", "an") != "aus"
GUETE_MIN = 0.5             # MMS_FA-Trefferguete: gesprochener Text 0.59-1.0, fehlender 0.0-0.33 (42 Aufnahmen)
LACHEN_MIN_S = 0.2          # so viel Klang muss ein Lacher ("Ha, ha!") mindestens haben
REST_MAX_S = 0.6            # so viel Klang darf neben dem Satz uebrig bleiben (sonst doppelt gesprochen)
TEMPO_CLIP = 22.0           # Buchstaben/s der Sprechzeit
RAND_CLIP_S = 0.45          # Raender eines nachvertonten Clips (0.15 + 0.3)
TOL_S = 0.03                # FA-Raster 20 ms
NACHKLANG_S = 0.35          # so viel Klang darf nach Whispers Wortende noch folgen
VORKLANG_S = 0.12           # so viel Klang vor Whispers naechstem Wortanfang
VOR_W, NACH_W = 7, 6        # Woerter links/rechts der Kante im Fenster
_AL = None


def verfuegbar():
    return AN and not mock.aktiv()


def ausrichten(x, sr, woerter):
    """MMS_FA: Audio x + Lautwoerter -> [(a, b, guete) | None] in s; None = nicht nutzbar (Werkzeug fehlt, Text passt nicht)."""
    global _AL, AN
    if not verfuegbar() or not woerter:
        return None
    from pipeline import s503_vertonung_fish as s503
    try:
        if _AL is None:
            from pipeline.fa_mms import Aligner
            _AL = Aligner()
    except Exception as e:
        print(f"[kanten] MMS_FA nicht nutzbar ({type(e).__name__}: {str(e)[:100]}) - nur Whisper", flush=True)
        AN = False
        return None
    fd, p = tempfile.mkstemp(suffix=".wav")
    os.close(fd)
    try:
        s503._schreiben(p, x)
        return _AL.ausrichten(p, woerter, mit_guete=True)
    except Exception as e:
        print(f"[kanten] Fenster nicht ausgerichtet ({type(e).__name__}: {str(e)[:100]})", flush=True)
        return None
    finally:
        if os.path.exists(p):
            os.remove(p)


def lautwoerter(text):
    from pipeline import s503_vertonung_fish as s503
    from pipeline import s535_wortbruecke as wb
    return [w["w"] for w in wb.lautwoerter(s503._klartext(text))]


def auffaellig(g, e, s, pegel):
    """Kante g (s) zweifelhaft? Whisper-Zeiten sind unscharf, darum zaehlt, was zwischen Wortende e, Kante und naechstem
    Wortanfang s zu hoeren ist: Kante im Klang, weitere Pause oder langer Klang dazwischen."""
    from pipeline import s503_vertonung_fish as s503
    if e is None or s is None or pegel is None or not len(pegel):
        return True
    n = len(pegel)
    i = min(int(g / 0.01), n - 1)
    if pegel[i] > s503.PAUSE_DB:
        return True
    a = b = i
    while a > 0 and pegel[a - 1] < s503.PAUSE_DB:
        a -= 1
    while b < n - 1 and pegel[b + 1] < s503.PAUSE_DB:
        b += 1
    if a * 0.01 - e > NACHKLANG_S or s - (b + 1) * 0.01 > VORKLANG_S:
        return True
    # e deutlich hinter der Pause bzw. s deutlich davor: Wort auf der falschen Seite
    return e > (b + 1) * 0.01 + 0.05 or s < a * 0.01 - NACHKLANG_S


def _merk(wav):
    return wav[:-4] + ".kanten"                          # eigene Endung: *.json im Blockordner sind Bloecke


def gespeichert(wav, grenzen):
    """Nachgemessene Kanten zu diesen Whisper-Kanten, sonst die Whisper-Kanten selbst."""
    o = _laden(wav, grenzen)
    return o["neu"] if o else grenzen


def _laden(wav, grenzen):
    try:
        with open(_merk(wav), encoding="utf-8") as f:
            o = json.load(f)
        return o if o.get("alt") == grenzen and len(o["neu"]) == len(grenzen) else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def pruefen_datei(wav, beitraege, whisper, x, sr, grenzen, je, pegel):
    """pruefen() mit Merkdatei neben dem Block-WAV."""
    if not verfuegbar() or not grenzen:
        return grenzen, {}
    o = _laden(wav, grenzen)
    if o and o.get("audio") == len(x):
        return o["neu"], o.get("befund") or {}
    neu, bef = pruefen(beitraege, whisper, x, sr, grenzen, je, pegel)
    if AN:                                                # Werkzeug war da (sonst spaeter nachholen)
        manifest.json_atomar(_merk(wav), {"alt": grenzen, "neu": neu, "befund": bef, "audio": len(x)})
    return neu, bef


def pruefen(beitraege, whisper, x, sr, grenzen, je, pegel, nur=None):
    """Auffaellige Kanten mit Stimmwechsel mit MMS_FA nachmessen (nur = Auswahl von Kanten-Nummern). -> (grenzen, {beitrag_id links: 'verschoben'|'unsicher'})."""
    if not verfuegbar() or x is None or not grenzen:
        return grenzen, {}
    from pipeline import s503_vertonung_fish as s503
    neu, bef = list(grenzen), {}
    ges = len(x) / sr
    for k, g in enumerate(grenzen):
        l, r = beitraege[k], beitraege[k + 1]
        if l.get("fig") == r.get("fig") or nur is not None and k not in nur:
            continue
        jl, jr = je.get(l["id"]) or {}, je.get(r["id"]) or {}
        if jl.get("laut") or jr.get("laut") or jl.get("treffer") == 0 or jr.get("treffer") == 0:
            continue                                      # Ausruf/nicht gehoert: FA wuerde ihn nur irgendwo unterbringen
        if not auffaellig(g, jl.get("b"), jr.get("a"), pegel):
            continue
        fenster = _fenster(beitraege, k, whisper, g, ges)
        if not fenster:
            continue
        a, b, lw, rw = fenster
        z = ausrichten(x[int(a * sr):int(b * sr)], sr, lw + rw)
        if not z or not z[len(lw) - 1] or not z[len(lw)]:
            continue
        ende, anf = z[len(lw) - 1][1] + a, z[len(lw)][0] + a
        if ende - TOL_S <= g <= anf + TOL_S:
            continue
        vor = neu[k - 1] if k else 0.0
        nach = grenzen[k + 1] if k + 1 < len(grenzen) else ges
        m = s503._pausenmitte(pegel, max(vor, ende - 0.05), min(nach, anf + 0.05))
        if m is not None and vor < m < nach and ende - 0.1 <= m <= anf + 0.1:
            neu[k] = round(m, 3)
            bef[l["id"]] = "verschoben"
        else:
            bef[l["id"]] = "unsicher"
    return neu, bef


def _fenster(beitraege, k, whisper, g, ges):
    """Kurzes Fenster um Kante k, beidseitig an einem von Whisper gehoerten Wort verankert. -> (a, b, links, rechts)."""
    from pipeline import s503_vertonung_fish as s503
    tok, wem = [], []
    for q, b in enumerate(beitraege):
        if abs(q - k) > 12:
            continue
        for t in s503._klartext(b["text"]).split():
            n = s503._wort(t)
            if n:
                tok.append((t, n))
                wem.append(q)
    ist = [(s503._wort(w["w"]), float(w["a"]), float(w["b"])) for w in whisper or []]
    ist = [w for w in ist if w[0] and g - 60 <= w[1] <= g + 60]
    if not tok or not ist:
        return None
    zu = s503._abgleich([n for _, n in tok], [w[0] for w in ist])
    m = next((i for i, q in enumerate(wem) if q > k), None)
    if not m:
        return None
    lo = max(m - VOR_W, 0)
    while lo > 0 and lo not in zu:
        lo -= 1
    hi = min(m + NACH_W, len(tok)) - 1
    while hi < len(tok) - 1 and hi not in zu:
        hi += 1
    if lo not in zu or hi not in zu:
        return None
    a = max(0.0, min(ist[zu[lo]][1] - 0.15, g - 0.5))
    b = min(ges, max(ist[zu[hi]][2] + 0.4, g + 0.8))
    if not 0.3 < b - a < 40:
        return None
    lw = lautwoerter(" ".join(t for t, _ in tok[lo:m]))
    rw = lautwoerter(" ".join(t for t, _ in tok[m:hi + 1]))
    return (a, b, lw, rw) if lw and rw else None


# ============================================================ Nachvertonter Satz (Rahmen + Abschnitte)
def _guete(z):
    """Mittlere Trefferguete (Zeiten ohne Guete, z. B. Whisper: 1.0; nichts gefunden: 0.0)."""
    q = [w[2] if len(w) > 2 else 1.0 for w in z if w]
    return sum(q) / len(z) if z and q else 0.0


def _lachen(woerter):
    return bool(woerter) and all(re.fullmatch(r"(h+[aeiou]+h*)+", w) for w in woerter)


def _klang_s(pegel, a, b):
    from pipeline import s503_vertonung_fish as s503
    return 0.01 * sum(1 for p in pegel[max(0, int(a / 0.01)):max(0, int(b / 0.01))] if p >= s503.PAUSE_DB)


def satz_schneiden(x, sr, beitraege, rahmen, whisper, lg=None):
    """Audio eines einzeln nachvertonten Satzes -> (a_s, b_s, [kanten_s], weg) oder None (nicht sicher trennbar).
    Text ist bekannt: MMS_FA ueber den ganzen Schnipsel; ohne MMS_FA die Whisper-Zeiten, wenn sie brauchbar sind."""
    from pipeline import s503_vertonung_fish as s503
    if not len(x):
        return None
    teile = [lautwoerter(b["text"]) for b in beitraege]
    rw = lautwoerter(rahmen)
    ges = len(x) / sr
    if not all(teile):
        return None
    alle = [w for t in teile for w in t]
    z = ausrichten(x, sr, rw + alle)
    weg = "fa"
    if z and rw and _guete(z[:len(rw)]) < GUETE_MIN:          # Fish hat den Rahmen nicht gesprochen -> ohne ihn messen
        z, rw = ausrichten(x, sr, alle), []
    if not z:
        z, weg = _whisper_zeiten(rw, teile, whisper), "whisper"
    if not z:
        return None
    pegel, pos = s503._pegel(x, sr), len(rw)
    raender = []
    for t in teile:
        w = [q for q in z[pos:pos + len(t)] if q]
        if _lachen(t) and _guete(z[pos:pos + len(t)]) < GUETE_MIN:
            pos += len(t)
            raender.append(None)                          # Lachen kennt MMS_FA nicht: Klang neben dem Nachbarn
            continue
        pos += len(t)
        laut = s503._ist_laut(beitraege[len(raender)]["text"]) and _klang_s(pegel, w[0][0], w[-1][1]) >= 0.1 if w else False
        if not w or not laut and _guete(z[pos - len(t):pos]) < GUETE_MIN:
            return None                                   # Woerter fehlen in der Aufnahme
        raender.append((w[0][0], w[-1][1]))
    r_ende = max([q[1] for q in z[:len(rw)] if q] or [0.0])
    for i, r in enumerate(raender):
        if r is None:
            li = raender[i - 1][1] if i else r_ende
            re_ = raender[i + 1] if i + 1 < len(raender) else (ges, ges)
            if re_ is None:
                return None                               # zwei Lacher hintereinander: nicht trennbar
            k = [q for q in range(int(li / 0.01), min(len(pegel), int(re_[0] / 0.01))) if pegel[q] >= s503.PAUSE_DB]
            if len(k) * 0.01 < LACHEN_MIN_S:
                return None
            raender[i] = (k[0] * 0.01, (k[-1] + 1) * 0.01)
    if weg == "fa" and (_klang_s(pegel, raender[-1][1] + 0.3, ges) > REST_MAX_S
                        or not rw and _klang_s(pegel, 0.0, raender[0][0] - 0.1) > REST_MAX_S):
        return None                                       # Satz doppelt oder etwas anderes gesprochen
    if rw:
        a = _schnitt(x, sr, pegel, r_ende, raender[0][0])
        a = max(a, raender[0][0] - 0.15)
    else:
        a = max(0.0, raender[0][0] - 0.15)
    rms, thr = s503._klang_rms(x, sr)
    b = min(ges, max(s503._klang_ende(rms, thr, raender[-1][1], ges), raender[-1][1]) + 0.3)
    kanten = [_schnitt(x, sr, pegel, raender[i][1], raender[i + 1][0]) for i in range(len(teile) - 1)]
    g = [a] + kanten + [b]
    for i, t in enumerate(teile):
        n = sum(len(w) for w in t)
        if g[i + 1] - g[i] < 0.08 or n >= 8 and n / (g[i + 1] - g[i]) > s503.TEMPO_MAX:
            return None                                   # zu kurz fuer den Text: Zeiten verrutscht oder verschluckt
    return round(a, 3), round(b, 3), [round(k, 3) for k in kanten], weg


def _schnitt(x, sr, pegel, ende, anf):
    from pipeline import s503_vertonung_fish as s503
    m = s503._pausenmitte(pegel, ende - 0.02, anf + 0.02)
    if m is not None and ende - 0.1 <= m <= anf + 0.1:
        return m
    return s503._leise(x, ende, anf, sr) if anf > ende else (ende + anf) / 2


def _whisper_zeiten(rw, teile, whisper):
    """Wortzeiten ohne MMS_FA: nur wenn jedes Randwort der Abschnitte eine echte Dauer hat (Fish liefert oft 0 s)."""
    from pipeline import s503_vertonung_fish as s503
    soll = rw + [w for t in teile for w in t]
    ist = [(s503._wort(w["w"]), float(w["a"]), float(w["b"])) for w in whisper or []]
    ist = [w for w in ist if w[0]]
    if not ist:
        return None
    zu = s503._abgleich([s503._wort(w) or w for w in soll], [w[0] for w in ist])
    pos = len(rw)
    for t in teile:
        for i in (pos, pos + len(t) - 1):
            if i not in zu or ist[zu[i]][2] - ist[zu[i]][1] < 0.03:
                return None
        pos += len(t)
    return [(ist[zu[i]][1], ist[zu[i]][2]) if i in zu else None for i in range(len(soll))]


def spannen(beitraege, a, b, kanten):
    g = [a] + list(kanten) + [b]
    return [{"id": bt["id"], "fig": bt["fig"], "a": round(g[i] - a, 3), "b": round(g[i + 1] - a, 3)}
            for i, bt in enumerate(beitraege)]


def trennen_noetig(beitraege):
    return len({b.get("fig") for b in beitraege}) > 1


def ein_abschnitt(beitraege, dauer):
    """Ohne Kanten (alle Beitraege dieselbe Stimme): ein Abschnitt traegt den ganzen Clip."""
    return [{"id": beitraege[0]["id"], "fig": beitraege[0]["fig"], "a": 0.0, "b": dauer}]


def zu_kurz(beitraege, dauer):
    """Clip kuerzer, als der Text gesprochen werden kann (abgeschnittene Nachvertonung)?"""
    from pipeline import s503_vertonung_fish as s503
    n = sum(len(s503._buchst(b["text"])) for b in beitraege)
    return n >= 8 and bool(dauer) and n / max(0.1, float(dauer) - RAND_CLIP_S) > TEMPO_CLIP


def spannen_fehler(sp, dauer, tol=0.06):
    """Abschnitte eines Satzes muessen luecken- und ueberlappungsfrei den Clip fuellen. -> Fehlertext | None."""
    if not sp:
        return None
    pos = 0.0
    for s in sp:
        a, b = float(s["a"]), float(s["b"])
        if abs(a - pos) > tol or b < a - 1e-6:
            return f"{s['id']}: {a:.2f}-{b:.2f} s schliesst nicht an {pos:.2f} s an"
        pos = b
    if dauer and abs(pos - float(dauer)) > max(tol, 0.02 * float(dauer)):
        return f"Abschnitte {pos:.2f} s, Clip {float(dauer):.2f} s"
    return None
