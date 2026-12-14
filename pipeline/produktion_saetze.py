"""Saetze der neuen Stage 500 (Etappe 3, 14.12.2026): Satzschnitt -> Satzpruefung -> Lautheit je Kapitel.

  schneiden(e, m, rg, korr)     Saetze aus den geprueften Bloecken schneiden (nur Bloecke, an denen sich etwas aenderte)
  hoeren(e, m, hoerer)          Whisper je Satz: Sprache und Text (nur Saetze, die noch niemand gehoert hat)
  bewerten(e, m, rg, korr)      Messwerte + Regler -> Befund je Satz, 'satzbefund' je Block (Regler aendern kostet nichts)
  aufnahme_waehlen(m)           von zwei Aufnahmen eines Blocks bleibt die mit weniger schlechten Saetzen
  lautheit(e, m, rg)            Endfassungen: je Kapitel auf Ziel-LUFS, Spitze begrenzt (nur geaenderte Kapitel)
  (spur="hoerspiel": dieselben Regeln fuer Saetze mit Figurenstimme, Ablauf in produktion_hoerspiel.py)
  hoerliste_schreiben(...)      Saetze mit Befund; Annahmen stehen in 500_korrekturen.json

Satzschnitt. Der Block hat schon das Endtempo, die Wortzeiten (MMS_FA) gelten fuer genau diesen Klang. Darum ist
Clipzeit = Blockzeit - Schnittanfang, ohne jede Umrechnung.
- Geschnitten wird mit der bewaehrten Mechanik aus 503, kanten und 520 (pipeline/schnittkern.py): Schnittstelle in der
  Pausenmitte, sonst am leisesten Punkt zwischen den Woertern; danach Raender 'vor'/'nach' ab Klanganfang und Klangende.
- Einzige Abweichung (CK 14.12.: "Atmer bleiben"): Ein Atmer oder Lacher vor dem Satz bleibt ganz erhalten, der Rand zaehlt
  ab seinem Anfang. 520 schnitt ihn weg.
- Liegt die Schnittstelle im Klang (lauter als PAUSE_DB), steht 'kante_unsicher' am Satz.

Satzpruefung. RUECKGABE-Befunde schicken den Block intern zurueck zur Synthese (Regler 'versuche'); was uebrig bleibt,
hoert ein Mensch. 'verdacht' und 'kante_unsicher' loesen keine neue Aufnahme aus, sie zaehlen gegen die Schwellen.
"""
import concurrent.futures as cf
import difflib
import json
import os
import re

import numpy as np

from pipeline import manifest, mock, produktion_vertrag as V, schnittkern as K
from pipeline import produktion_fliessband as F
from pipeline import produktion_motoren as M

FR = 0.005                       # s je Pegelwert (nur Atmersuche)
ATEM_DB, BODEN_DB = -55.0, 6.0   # hoerbar = ueber p95 -55 dB und 6 dB ueber dem Grundrauschen des Blocks
STILLE_S = 0.08                  # so lange Ruhe trennt den Nachhall des vorigen Satzes vom Atmer
ATEM_MIN_S = 0.06                # kuerzer = Knacks
ATEM_LUECKE_S = 0.6              # so nah muss ein Atmer/Lacher am Satz (bzw. am naechsten Laut davor) liegen
ATEM_MAX_S = 1.5                 # laenger = kein Atmer, bleibt draussen
CLIP_MAX = 0.001                 # Anteil uebersteuerter Samples (wie 500)
KURZ_WOERTER = 4                 # darunter entscheidet allein Whisper, ob ein Satz fehlt (wie s503.schnitt_whisper)
NICHT_GEHOERT = 0.5              # Anteil sicher gehoerter Buchstaben (MMS_FA)
NICHT_GEHOERT_CER = 0.75         # Whisper hoert etwas ganz anderes
BEIDE_CER = 0.6                  # kurze Saetze: fehlt, wenn MMS_FA ihn nicht findet UND Whisper so weit daneben liegt
KURZ_S = 1.0                     # wie 520 kurz_s: kurze Clips kippen die Spracherkennung
GAIN_MAX = 20.0

RUECKGABE = {"leer", "clipping", "ohne_zeiten", "lautwoerter", "dauer", "nicht_gehoert", "gekippt"}
HART = RUECKGABE | {"monoton", "rand", "fehler", "vc_fehlt", "wort_in_falscher_stimme"}        # muss ein Mensch annehmen; neu sprechen hilft nur bei RUECKGABE


# ============================================================ Korrekturen
def korrekturen(werk):
    d = {"schema": 1, "wortzeiten": {}, "schnitt": {}, "annahmen": {}, "abschnitte": {}}
    p = V.korrekturen_pfad(werk)
    if os.path.exists(p):
        with open(p, encoding="utf-8") as f:
            d.update(json.load(f))
        if fe := V.form_fehler("korrekturen", d):
            raise ValueError(f"500_korrekturen.json: {fe[0]}")
    return d


def saetze_von(e, spur):
    """Saetze mit eigener Fassung in dieser Spur (Hoerspiel: nur solche mit Figurenanteil)."""
    if spur == "hoerbuch":
        return e["saetze"]
    ids = set(V.hoerspiel_saetze(e))
    return [s for s in e["saetze"] if s["id"] in ids]


def _gilt(k, x):
    """Korrektur oder Annahme gilt fuer genau diesen Clip; der Pegel (Endfassung) darf sich geaendert haben."""
    return bool(k) and k["datei_hash"] in (x.get("datei_hash"), (x.get("roh") or {}).get("datei_hash"))


def angenommen(korr, lg, spur, tid, x):
    """spur 'block': Annahme eines ganzen Blocks (tid = Block-id)."""
    return _gilt(korr["annahmen"].get(f"{lg}/{spur}/{tid}"), x)


def bloecke_angenommen(e, m, korr):
    return {b["id"] for b in e["bloecke"] if angenommen(korr, e["sprache"], "block", b["id"], m.get(f"block/{b['id']}") or {})}


# ============================================================ Schnitt
def _hoerbar(x):
    """Je 5 ms: ist etwas zu hoeren? Empfindlicher als der Schnittkern, denn Atmer liegen bei -30 bis -50 dB."""
    fr = int(FR * K.SR)
    n = len(x) // fr
    if not n:
        return np.zeros(0, bool)
    r = np.sqrt((x[:n * fr].reshape(n, fr) ** 2).mean(1))
    db = 20 * np.log10(r / (float(np.percentile(r, 95)) + 1e-9) + 1e-6)
    return db > min(max(ATEM_DB, float(np.percentile(db, 5)) + BODEN_DB), K.KLANG_DB - 3)


def _atmer(hoerbar, von, bis, nach_satz):
    """Anfang des Atmers/Lachers, der unmittelbar vor dem Klang bei 'bis' liegt, und das Ende dessen, was davor draussen
    bleibt (s). Ohne Atmer: (bis, von). nach_satz: bei 'von' klingt der vorige Satz aus; erst nach STILLE_S Ruhe kann ein
    Atmer kommen, sonst ist es Nachhall."""
    i0, i1, laeufe, a = int(np.ceil(von / FR)), int(bis / FR), [], None
    if nach_satz:
        still, noetig = 0, int(round(STILLE_S / FR))
        while i0 < i1 and still < noetig:
            still = 0 if hoerbar[i0] else still + 1
            i0 += 1
    for i in range(i0, i1 + 1):
        if i < i1 and hoerbar[i]:
            a = i if a is None else a
        elif a is not None:
            laeufe.append((a * FR, i * FR))
            a = None
    laeufe = [l for l in laeufe if l[1] - l[0] >= ATEM_MIN_S]
    start, rest = bis, list(laeufe)
    while rest and start - rest[-1][1] <= ATEM_LUECKE_S and bis - rest[-1][0] <= ATEM_MAX_S:
        start = rest.pop()[0]
    return start, (rest[-1][1] if rest else von)


def _ohne_worte(x, fenster):
    """Fenster fuer Saetze ohne Lautwort (nur Ziffern/Zeichen): die Lautbloecke zwischen den Nachbarn, an den laengsten
    Pausen verteilt. Gar kein Laut: die Luecke selbst."""
    dauer, n = len(x) / K.SR, int(0.01 * K.SR)
    en = (x[:len(x) // n * n].reshape(-1, n) ** 2).mean(1) if len(x) >= n else np.zeros(1)
    schwelle, k = 0.02 * float(np.percentile(en, 95)), 0
    while k < len(fenster):
        j = k
        while j < len(fenster) and not fenster[j]:
            j += 1
        if j > k:
            lo, hi = fenster[k - 1][1] if k else 0.0, fenster[j][0] if j < len(fenster) else dauer
            ins = K._inseln(x, lo, hi, schwelle)
            g = sorted(sorted(range(1, len(ins)), key=lambda i: ins[i - 1][1] - ins[i][0])[:j - k - 1])
            teile = [ins[a:b] for a, b in zip([0] + g, g + [len(ins)])] if ins else []
            for i in range(k, j):
                t = teile[i - k] if i - k < len(teile) else None
                fenster[i] = (t[0][0], t[-1][1]) if t else (fenster[i - 1][1] if i else lo, hi)
        k = j + 1
    return fenster


def _im_klang(pegel, m):
    """Pegel an der Schnittstelle (dB), wenn es dort und 10 ms daneben laut ist, sonst None."""
    i = int(m / 0.01)
    p = float(min(pegel[max(0, i - 1):i + 2], default=-99.0)) if pegel is not None else -99.0
    return round(p, 1) if p > K.PAUSE_DB else None


def mit_wort(a):
    """Redeabschnitt mit etwas zu sprechen? 420 liefert auch Abschnitte, die nur aus einem Komma bestehen."""
    return bool(re.search(r"\w", a["text"]))


def abschnitte(snd, sr, pegel, lage, spannen, fenster, hand=None):
    """Redeabschnitte eines Satzes im Clip, geschnitten wie in der Redetrennung (kanten: Pausenmitte zwischen den Woertern).
    fenster [(t0, t1) | None] je Abschnitt im Block (s); hand: Grenzen im Block (s). Reine Satzzeichen bekommen Laenge 0.
    -> ([{id, fig, a, b}], [Pegel | None])"""
    from pipeline import kanten
    dauer, a0, n = lage["b"] - lage["a"], lage["a"], len(spannen)
    da = [i for i, s in enumerate(spannen) if mit_wort(s)] or [0]
    g, laut = [0.0] * da[0] + [dauer] * (n - 1 - da[0]), [None] * (n - 1)
    if len(da) > 1:
        rel = [(max(fenster[i][0] - a0, 0.0), min(fenster[i][1] - a0, dauer)) if fenster[i] else None for i in da]
        rel = _ohne_worte(snd[int(round(a0 * sr)):int(round(lage["b"] * sr))], rel)
        for k, (i, j) in enumerate(zip(da, da[1:])):
            g[i:j] = [K._schnitt(snd, sr, pegel, a0 + rel[k][1], a0 + rel[k + 1][0]) - a0] * (j - i)
    if hand and len(hand) == n - 1:
        g = [h - a0 for h in hand]
    for k in range(n - 1):
        g[k] = min(max(g[k], g[k - 1] if k else 0.0, 0.0), dauer)
    for i, j in zip(da, da[1:]):
        if spannen[i]["fig"] != spannen[j]["fig"]:
            laut[i] = _im_klang(pegel, a0 + g[i])
    return kanten.spannen(spannen, 0.0, round(dauer, 3), g), laut


def schnittstellen(x, sr, pegel, fenster, hand=None):
    """[s] zwischen je zwei Nachbarn (Fenster lueckenlos gefuellt); hand: von Hand gesetzte, soweit vorhanden."""
    dauer, g = len(x) / sr, [0.0]
    for k in range(len(fenster) - 1):
        if hand and k < len(hand):
            m = min(max(hand[k], 0.0), dauer)
        else:
            m = K._schnitt(x, sr, pegel, fenster[k][1], fenster[k + 1][0])
        g.append(max(m, g[-1]))
    return g[1:]


def lagen(x, sr, fenster, vor, nach, hand=None):
    """Schnittlagen der Saetze eines Blocks. fenster [(t0, t1) | None] je Satz in Sprechreihenfolge (s);
    hand: Schnittstellen von Hand (je Satzpaar). -> [{a, b, rand, klang, kante}] (s; kante = Pegel vorn/hinten in dB, wenn
    die Schnittstelle im Klang liegt)."""
    if sr != K.SR:
        raise ValueError(f"Block mit {sr} Hz statt {K.SR}")
    fenster = _ohne_worte(x, list(fenster))
    von_hand = lambda k: bool(hand) and k < len(hand)
    pegel, n, dauer, out = K._pegel(x), len(fenster), len(x) / sr, []
    g = [0.0] + schnittstellen(x, sr, pegel, fenster, hand)
    laut = [None] + [_im_klang(pegel, m) for m in g[1:]] + [None]
    g.append(dauer)
    hoerbar = _hoerbar(x)
    for k, (t0, t1) in enumerate(fenster):
        i, j = int(g[k] * sr), int(g[k + 1] * sr) if k + 1 < n else len(x)
        w = (max(0.0, t0 - i / sr), min(t1 - i / sr, (j - i) / sr))
        y, rand, start = K.schneiden(x[i:j], w if w[1] > w[0] else None, vor, nach, 1.0, mit_start=True)
        a = (i + round(start * sr)) / sr
        b = a + len(y) / sr
        rand = [max(0.0, r) for r in rand] if rand else [0.0, 0.0]
        klang = (a + rand[0], b - rand[1])
        if out:
            von = max(out[-1]["klang"][1], g[k] if von_hand(k - 1) else 0.0)
            atem, fremd = _atmer(hoerbar, von, klang[0], not von_hand(k - 1))
            fremd = max(fremd, out[-1]["b"])
        else:
            atem, fremd = _atmer(hoerbar, 0.0, klang[0], False)
        if atem < a:
            a = max(atem - vor, fremd)
            rand[0] = atem - a
        out.append({"a": a, "b": b, "rand": (round(rand[0], 3), round(rand[1], 3)), "klang": klang,
                    "kante": [laut[k], laut[k + 1]]})
    return out


def _clip(x, sr, a, b):
    """Ausschnitt mit den Blenden aus schnittkern.schneiden."""
    y = x[int(round(a * sr)):int(round(b * sr))].astype(np.float32).copy()
    e, f = min(int(K.EIN * sr), len(y)), min(int(K.AUS * sr), len(y))
    y[:e] *= np.linspace(0, 1, e, dtype=np.float32)
    y[len(y) - f:] *= np.linspace(1, 0, f, dtype=np.float32)
    return y


def _auf_lesetext(satz, worte, ersatz, lage):
    """Wortzeiten im Clip je Token des Lesetexts. worte [(Lautwort, t0, t1)] im Block. -> (woerter, Anzahl Lautwoerter)"""
    from pipeline import s530_wortzeiten as s530
    _, laut = s530.vorbereiten(satz["lesetext"], satz["sprechtext"], satz["abbildung"], ersatz)
    dauer = lage["b"] - lage["a"]
    clip = lambda t: min(max(t - lage["a"], 0.0), dauer)
    if not laut:                                               # nur Ziffern/Zeichen: Klang nach Laenge verteilen
        tok = satz["lesetext"].split()
        t, ges, out = clip(lage["klang"][0]), sum(map(len, tok)) or 1, []
        for i, w in enumerate(tok):
            d = (clip(lage["klang"][1]) - clip(lage["klang"][0])) * len(w) / ges
            out.append({"i": i, "t0": t, "t1": t + d})
            t += d
    else:
        ist = [w[0] for w in worte]
        zeit = [None] * len(laut)
        for a, b, n in difflib.SequenceMatcher(None, [x["w"] for x in laut], ist, autojunk=False).get_matching_blocks():
            for i in range(n):
                if worte[b + i][1] is not None:
                    zeit[a + i] = (clip(worte[b + i][1]), clip(worte[b + i][2]))
        out = s530.binden(laut, zeit, satz["lesetext"])
    letzte, gut = 0.0, []
    for w in out:                                              # Nachbarn duerfen sich nach dem Runden beruehren
        t0, t1 = round(max(w["t0"], letzte), 3), round(min(w["t1"], dauer), 3)
        if t1 - t0 < 0.005:
            t0, t1 = round(w["t0"], 3), round(max(w["t1"], w["t0"] + 0.005), 3)
        gut.append({"i": w["i"], "t0": t0, "t1": t1})
        letzte = max(letzte, t1)
    return gut, len(laut)


def _roh_aktuell(m, x):
    r = x.get("roh") or {}
    p = m._abs(r["datei"]) if r.get("datei") else None
    if not p or not os.path.exists(p):
        return False
    return manifest._sig(p) == r.get("datei_sig") or manifest.hash_datei(p) == r["datei_hash"]


def _aufnahme(x, hand):
    """Was der Schnitt eines Blocks voraussetzt: Aufnahme, Wortzeiten, Grenzen von Hand."""
    return manifest.hash_obj({"b": x["eingang"], "z": x["zeiten"]["eingang"], "g": hand})


def _block_lesen(m, b, x, saetze):
    """-> (Samples, Rate, Wortliste des Blocks, reihe [tid], worte {tid: [(Lautwort, t0, t1, guete)]}, fenster je tid)"""
    zu = {s["id"]: t["id"] for t in saetze for s in t["spannen"]}
    with open(m._abs(x["zeiten"]["datei"]), encoding="utf-8") as f:
        ww = json.load(f)["woerter"]
    reihe, worte = [], {}
    for a in b["abschnitte"]:                                  # Echo-Fuellung: eigener Nachbar, aber kein Clip
        t = zu.get(a["id"]) or "~" + a["id"]
        if t not in worte:
            reihe.append(t)
            worte[t] = []
    for lw, w in zip(F.lautwoerter(b), ww):
        worte[zu.get(w["id"]) or "~" + w["id"]].append((lw[2], w["t0"], w["t1"], w.get("g")))
    fenster = []
    for t in reihe:
        z = [w for w in worte[t] if w[1] is not None]
        fenster.append((z[0][1], max(w[2] for w in z)) if z else None)
    snd, sr = M.lesen(m._abs(x["klang"] or x["datei"]))
    return snd, sr, ww, reihe, worte, fenster


def _abschnitt_fenster(s, ww):
    """Zeitspanne (t0, t1) | None je Redeabschnitt eines Satzes, aus den Wortzeiten des Blocks."""
    f = []
    for sp in s["spannen"]:
        z = [(v["t0"], v["t1"]) for v in ww if v["id"] == sp["id"] and v["t0"] is not None]
        f.append((z[0][0], max(q[1] for q in z)) if z else None)
    return f


def _hand(korr, lg, b, x, saetze):
    """(Satzgrenzen | None, {tid: Abschnittsgrenzen}) von Hand, soweit sie fuer genau diese Aufnahme gelten."""
    ein = x["zeiten"]["eingang"]
    k = korr["schnitt"].get(f"{lg}/{b['id']}")
    return (k["grenzen"] if k and k["eingang"] == ein else None,
            {s["id"]: k["grenzen"] for s in saetze if (k := korr["abschnitte"].get(f"{lg}/{s['id']}")) and k["eingang"] == ein})


def grenzen_zeigen(e, m, block, korr):
    """Schnitt-Monitor: alle Grenzen eines Blocks in Sprechreihenfolge (Satzgrenzen und Redeabschnitte im Satz), Sekunden
    im Block. -> {"stuecke": [{id, tid, fig, text}], "auto": [s], "grenzen": [s], "woerter": [{w, a, b}], "datei",
    "eingang", "hand": {"schnitt": bool, "abschnitte": [tid]}}"""
    b = next((b for b in e["bloecke"] if b["id"] == block), None)
    x = m.get(f"block/{block}") if b else None
    if not x or not x.get("zeiten"):
        raise ValueError(f"Block {block} ({e['sprache']}) ist noch nicht ausgerichtet")
    ids = set(b["ids"])
    saetze = [s for s in e["saetze"] if s["spannen"][0]["id"] in ids]
    snd, sr, ww, reihe, _, fenster = _block_lesen(m, b, x, saetze)
    hand, hand_satz = _hand(korr, e["sprache"], b, x, saetze)
    pegel, je, fenster = K._pegel(snd), {s["id"]: s for s in saetze}, _ohne_worte(snd, fenster)
    voll = {"a": 0.0, "b": len(snd) / sr}

    def linie(hs, ha):
        aussen, out = schnittstellen(snd, sr, pegel, fenster, hs), []
        for k, t in enumerate(reihe):
            if t in je and len(je[t]["spannen"]) > 1:
                o = {"a": aussen[k - 1] if k else 0.0, "b": aussen[k] if k < len(aussen) else voll["b"]}
                sp, _ = abschnitte(snd, sr, pegel, o, je[t]["spannen"], _abschnitt_fenster(je[t], ww), ha.get(t))
                out += [o["a"] + y["b"] for y in sp[:-1]]
            out += aussen[k:k + 1]
        return [round(v, 3) for v in out]
    text, stuecke = {a["id"]: a["text"] for a in b["abschnitte"]}, []
    for t in reihe:
        for y in je[t]["spannen"] if t in je else [{"id": t[1:], "fig": V.ERZ}]:
            stuecke.append({"id": y["id"], "tid": t, "fig": y["fig"], "text": text.get(y["id"], "")})
    return {"stuecke": stuecke, "auto": linie(None, {}), "grenzen": linie(hand, hand_satz), "datei": x["klang"] or x["datei"],
            "woerter": [{"w": w["w"], "a": w["t0"], "b": w["t1"]} for w in ww if w["t0"] is not None],
            "eingang": x["zeiten"]["eingang"], "hand": {"schnitt": hand is not None, "abschnitte": sorted(hand_satz)}}


def _block_schneiden(e, m, b, x, saetze, hand, rg, ersatz, hand_satz):
    """Rechnet und schreibt die Clips eines Blocks. -> {tid: Felder}"""
    snd, sr, ww, reihe, worte, fenster = _block_lesen(m, b, x, saetze)
    lage = dict(zip(reihe, lagen(snd, sr, fenster, rg["vor"], rg["nach"], hand)))
    out, ziel = {}, V.roh_dir(e["werk"], e["sprache"], "hoerbuch")
    os.makedirs(ziel, exist_ok=True)
    pegel = K._pegel(snd)
    for s in saetze:
        o, w = lage[s["id"]], worte[s["id"]]
        sp, laut = abschnitte(snd, sr, pegel, o, s["spannen"], _abschnitt_fenster(s, ww), hand_satz.get(s["id"]))
        felder = satz_felder(s, w, o, snd, sr, os.path.join(ziel, s["id"] + ".wav"), ersatz, rg, m)
        felder["messung"]["kante_innen"] = laut
        out[s["id"]] = {**felder, "spannen": sp}
    return out


def satz_felder(s, w, o, snd, sr, pfad, ersatz, rg, m):
    """Clip an der Lage o schreiben und messen. w [(Lautwort, t0, t1, guete)] auf der Zeitachse von snd. -> Felder"""
    y = _clip(snd, sr, o["a"], o["b"])
    M.schreiben(pfad, y, sr)
    zeit = [v for v in w if v[1] is not None]
    buchst = sum(len(v[0]) for v in w)
    sicher = sum(len(v[0]) for v in zeit if v[3] is None or v[3] >= F.GUETE_MIN)
    token, n = _auf_lesetext(s, w, ersatz, o)
    sprech = (zeit[-1][2] - zeit[0][1]) if zeit else 0.0
    return {
        "roh": {"datei": m._rel(pfad), "datei_hash": manifest.hash_datei(pfad), "datei_sig": manifest._sig(pfad),
                "a": round(o["a"], 3), "b": round(o["b"], 3)},
        "rand": list(o["rand"]) if w and zeit or not w else None, "dauer": round(len(y) / sr, 3), "woerter": token,
        "messung": {"woerter": n, "mit_zeit": min(n, len(zeit)), "gehoert": round(sicher / buchst, 3) if buchst else None,
                    "buchstaben": buchst, "sprech_s": round(sprech, 3), "kante": o["kante"],
                    "unplausibel": sum(1 for v in zeit if not rg["wortdauer_min"] <= v[2] - v[1] <= rg["wortdauer_max"]),
                    "clip": round(float(np.mean(np.abs(y) > 0.999)), 5) if len(y) else 0.0,
                    "pegel_db": round(float(10 * np.log10(np.mean(y ** 2) + 1e-12)) if len(y) else -120.0, 1)}}


def schneiden(e, m, rg, korr):
    """Saetze der Hoerbuchspur aus allen ausgerichteten Bloecken. -> {"bloecke", "saetze"} neu geschnitten.
    Saetze ohne brauchbaren Block verlieren ihren Eintrag; entfallene Saetze auch ihre Dateien."""
    from pipeline import s530_wortzeiten as s530
    lg, ersatz = e["sprache"], s530._ersatz(e["werk"], e["sprache"])
    je_block, block_von = {}, {i: b["id"] for b in e["bloecke"] for i in b["ids"]}
    for s in e["saetze"]:
        je_block.setdefault(block_von[s["spannen"][0]["id"]], []).append(s)
    arbeit = []
    for b in e["bloecke"]:
        x, saetze = m.get(f"block/{b['id']}"), je_block.get(b["id"]) or []
        if not x or not x.get("zeiten") or not os.path.exists(m._abs(x["klang"] or x["datei"])):
            for s in saetze:
                m.entfernen(f"hoerbuch/{s['id']}")
            continue
        hand, hand_satz = _hand(korr, lg, b, x, saetze)
        auf = _aufnahme(x, hand)
        soll = {s["id"]: manifest.hash_obj([V.satz_hash(e, s, "hoerbuch", auf, x["tempo"], rg), hand_satz.get(s["id"])])
                for s in saetze}
        ist = {t: m.get(f"hoerbuch/{t}") or {} for t in soll}
        if any(ist[t].get("eingang") != h or not _roh_aktuell(m, ist[t]) for t, h in soll.items()):
            arbeit.append((b, x, saetze, hand, auf, soll, ist, hand_satz))

    def einer(a):
        return _block_schneiden(e, m, a[0], a[1], a[2], a[3], rg, ersatz, a[7])
    n = 0
    with cf.ThreadPoolExecutor(max(1, min(4, (os.cpu_count() or 2) - 1))) as ex:
        for (b, x, saetze, hand, auf, soll, ist, _), erg in zip(arbeit, ex.map(einer, arbeit)):
            for s in saetze:
                t, neu, alt = s["id"], erg[s["id"]], ist[s["id"]]
                halten = {}
                if (alt.get("roh") or {}).get("datei_hash") == neu["roh"]["datei_hash"]:
                    halten = {k: alt[k] for k in ("datei", "datei_hash", "datei_sig") if k in alt}
                spr = alt.get("sprache")
                m.setzen(f"hoerbuch/{t}", soll[t], kapitel=s["kapitel"], block=b["id"], q=x["q"], versuche=x["versuche"],
                         tempo=x["tempo"], aufnahme=auf, befund=[],
                         sprache=spr if spr and alt.get("aufnahme") == auf else None, **neu).update(halten)
                n += 1
            m.speichern()
    _entfallen(e, m)
    return {"bloecke": len(arbeit), "saetze": n}


def _entfallen(e, m, spur="hoerbuch"):
    """Saetze, die es im Text (bzw. in dieser Spur) nicht mehr gibt: Eintrag und eigene Dateien weg."""
    da = {s["id"] for s in saetze_von(e, spur)}
    weg = [k for k in m.eintraege if k.startswith(spur + "/") and k.split("/", 1)[1] not in da]
    for k in weg:
        x = m.entfernen(k)
        for p in (x.get("datei"), (x.get("roh") or {}).get("datei")):
            if p and os.path.exists(m._abs(p)):
                os.remove(m._abs(p))
    if weg:
        m.speichern()


# ============================================================ Hoeren und bewerten
def _offen(e, m, spur="hoerbuch"):
    """[(satz, eintrag)] ohne Whisper-Urteil zur aktuellen Aufnahme; Fremdsprachsaetze bleiben aussen vor."""
    out = []
    for s in saetze_von(e, spur):
        x = m.get(f"{spur}/{s['id']}")
        if x and not s.get("fremdsprache") and (not x.get("sprache") or x["sprache"].get("fehler")):
            out.append((s, x))
    return out


def gehoertes(r, x):
    """Whisper-Antwort -> Feld 'sprache' (Stufe und CER setzt bewerten)."""
    r = r or {"fehler": "kein Ergebnis"}
    return {"stufe": "verdacht", "cer": None, "top": r.get("top"), "p": r.get("p"), "text": r.get("text"),
            "dauer": r.get("dauer", x["dauer"]), **({"fehler": str(r["fehler"])[:200]} if r.get("fehler") else {})}


def hoeren(e, m, hoerer, gehoert):
    """Whisper fuer alle noch ungehoerten Saetze in einem Buendel. gehoert: Gedaechtnis des Laufs {(aufnahme, tid): urteil},
    falls eine fruehere Aufnahme zurueckkommt. -> Anzahl neu gehoert"""
    if hoerer is None:
        return 0
    jobs = []
    for s, x in _offen(e, m):
        if r := gehoert.get((x["aufnahme"], s["id"])):
            x["sprache"] = dict(r)
        else:
            jobs.append((s, x))
    res = hoerer.hoeren([(s["id"], m._abs(x["roh"]["datei"]), s["sprechtext"]) for s, x in jobs])
    for s, x in jobs:
        x["sprache"] = gehoertes(res.get(s["id"]), x)
        if not x["sprache"].get("fehler"):
            gehoert[(x["aufnahme"], s["id"])] = x["sprache"]
    m.speichern()
    return len(jobs)


def _urteil(satz, x, lg, rg):
    """Sprachstufe nach aktuellen Reglern; Whisper schreibt Zahlen mal als Wort, mal als Ziffer -> besserer Vergleich zaehlt."""
    from pipeline import s520_audio_pruefung as s520
    r = {k: x["sprache"].get(k) for k in ("text", "top", "p", "dauer", "fehler")}
    g = {"kurz_s": KURZ_S, "p_min": rg["p_min"], "cer_verdacht": rg["cer_verdacht"]}
    rang = {"ok": 0, "verdacht": 1, "gekippt": 2}
    return min((s520.urteil(r, t, lg, g) for t in (satz["sprechtext"], satz["lesetext"])),
               key=lambda u: (rang[u[0]], u[1] if u[1] is not None else 1))


def befund(satz, x, rg):
    """Messwerte und Sprachurteil eines Satzes -> Befund (Schema befund_satz); [] = in Ordnung."""
    me, sp, out = x["messung"], x.get("sprache") or {}, []
    if not mock.ist_datei(x["pfad"]) and (me["pegel_db"] < F.LEER_DB or x["dauer"] < 0.1):
        return ["leer"]
    if me["clip"] > CLIP_MAX:
        out.append("clipping")
    n, z = me["woerter"], me["mit_zeit"]
    if n and not z:
        out.append("ohne_zeiten")
    elif n and z / n < rg["lautwoerter_min"] and (n - z > 1 or z * 2 < n):
        out.append("lautwoerter")
    if me["buchstaben"] >= 20 and me["sprech_s"] and me["buchstaben"] / me["sprech_s"] / x["tempo"] > F.TEMPO_MAX:
        out.append("dauer")
    stufe, cer = sp.get("stufe"), sp.get("cer")
    anders = cer is not None and cer >= NICHT_GEHOERT_CER and n >= KURZ_WOERTER
    beide = cer is not None and cer >= BEIDE_CER and me["gehoert"] is not None and me["gehoert"] < F.SATZ_FEHLT
    fa_taub = me["gehoert"] is not None and me["gehoert"] < NICHT_GEHOERT and n >= KURZ_WOERTER
    if stufe == "gekippt":
        out.append("gekippt")
    elif anders or beide or (fa_taub and stufe != "ok"):                # Whisper hat den Satz gehoert -> FA war nur unsicher
        out.append("nicht_gehoert")
    elif stufe == "verdacht":
        out.append("verdacht")
    if x["woerter"] and V.wortzeiten_fehler(x["woerter"], x["dauer"]):
        out.append("monoton")
    if x["rand"] and max(x["rand"]) > rg["rand_max"] + 1e-6:
        out.append("rand")
    if any(k is not None for k in me["kante"]):
        out.append("kante_unsicher")
    if me["unplausibel"] >= 2 and me["unplausibel"] > 0.2 * n:
        out.append("unplausibel")
    return out


def satz_bewerten(s, x, lg, spur, rg, korr, m):
    """Wortzeiten von Hand, Sprachstufe und Befund eines Satzes aus seinen Messwerten. Die gemessenen Zeiten bleiben in
    'woerter_fa' stehen; faellt die Korrektur weg, gelten sie wieder."""
    x["woerter"] = x.pop("woerter_fa", x["woerter"])
    k = korr["wortzeiten"].get(f"{lg}/{spur}/{s['id']}")
    if _gilt(k, x):
        hand = {int(i): z for i, z in k["woerter"].items()}
        x["woerter_fa"] = x["woerter"]
        x["woerter"] = sorted([w for w in x["woerter_fa"] if w["i"] not in hand]
                              + [{"i": i, "t0": z[0], "t1": z[1], "manuell": True} for i, z in hand.items()],
                              key=lambda w: w["i"])
    if x.get("sprache"):
        if x["sprache"].get("fehler"):
            x["sprache"].update(stufe="verdacht", cer=None)
        else:
            st, c = _urteil(s, x, lg, rg)
            x["sprache"].update(stufe=st, cer=c)
    x["befund"] = befund(s, {**x, "pfad": m._abs(x["roh"]["datei"])}, rg)


def bewerten(e, m, rg, korr):
    """Befund je Satz und 'satzbefund' je Block ({tid: [Befund]}, nur was eine neue Aufnahme beheben kann und niemand
    angenommen hat) aus den gespeicherten Messwerten. Kostet nichts; laeuft auch vor der Planung."""
    lg, je_block = e["sprache"], {}
    for s in e["saetze"]:
        x = m.get(f"hoerbuch/{s['id']}")
        if not x or not x.get("messung"):
            continue
        satz_bewerten(s, x, lg, "hoerbuch", rg, korr, m)
        hart = [b for b in x["befund"] if b in RUECKGABE]
        if hart and not angenommen(korr, lg, "hoerbuch", s["id"], x):
            je_block.setdefault(x["block"], {})[s["id"]] = hart
    for k, x in m.eintraege.items():
        if k.startswith("block/"):
            x.pop("satzbefund", None)
            if b := je_block.get(k[6:]):
                x["satzbefund"] = b
    m.speichern()
    return je_block


def aufnahme_waehlen(m):
    """Nach einer Rueckgabe wegen einzelner Saetze stehen zwei Aufnahmen nebeneinander ('ersatz' = die fruehere). Die mit
    weniger schlechten Saetzen bleibt, bei Gleichstand die fruehere (schon geprueft). -> Bloecke, die zurueckwechseln"""
    zurueck = []
    for k, x in m.eintraege.items():
        if not k.startswith("block/") or not x.get("ersatz"):
            continue
        alt = x.pop("ersatz")
        if len(alt.get("satzbefund") or {}) <= len(x.get("satzbefund") or {}) and os.path.exists(m._abs(alt["datei"])):
            zurueck.append((k, {**alt, "versuche": x["versuche"]}))
    for k, alt in zurueck:
        m.eintraege[k] = alt
    m.speichern()
    return [k[6:] for k, _ in zurueck]


# ============================================================ Lautheit je Kapitel
def pegeln(roh, rg):
    """Kapitel auf Ziel-LUFS, Spitze hoechstens peak_max. -> (Samples, {lufs_vor, gain_db, begrenzt, lufs, peak})"""
    from pipeline import lautheit as L
    from pipeline import s520_audio_pruefung as s520
    ziel, grenze = float(rg["lufs"]), float(rg["peak_max"])
    lu, pk = s520.lautheit(roh)
    gain = max(-GAIN_MAX, min(GAIN_MAX, ziel - lu))
    y = roh * np.float32(10 ** (gain / 20))
    begrenzt = pk + gain > grenze
    lu2, pk2 = lu + gain, pk + gain
    if begrenzt:
        y = s520.begrenzen(y, grenze - 1.0)
        lu2, pk2 = s520.lautheit(y)
    g = grenze
    for i in range(3):                                         # True Peak sicher unter die Grenze, ohne unnoetig leiser
        if pk2 <= grenze:
            break
        begrenzt = True
        g -= 0.1 if i == 0 else (pk2 - grenze) + 0.1
        y = L.tp_begrenzen(y, g)
        lu2, pk2 = s520.lautheit(y)
    return y, {"lufs_vor": round(lu, 2), "gain_db": round(gain, 2), "begrenzt": bool(begrenzt), "lufs": round(lu2, 2),
               "peak": round(pk2, 2)}


def lautheit(e, m, rg, spur="hoerbuch"):
    """Endfassungen aller Kapitel, deren Saetze oder Lautheits-Regler sich geaendert haben.
    -> {"kapitel", "gebaut": [kap], "fehlt": [tid]}; ein Kapitel mit fehlendem Satz bleibt ungebaut."""
    kap = {}
    for s in saetze_von(e, spur):
        kap.setdefault(s["kapitel"], []).append(s["id"])
    stand, ziel, fehlt, arbeit = m.meta.setdefault("kapitel", {}), V.final_dir(e["werk"], e["sprache"], spur), [], []
    for k, ids in kap.items():
        ein = [m.get(f"{spur}/{t}") for t in ids]
        if ohne := [t for t, x in zip(ids, ein) if not x or not x.get("roh")]:
            fehlt += ohne
            stand.pop(f"{spur}/{k}", None)
            continue
        h = V.kapitel_hash([x["eingang"] for x in ein], rg)
        if (stand.get(f"{spur}/{k}") or {}).get("hash") != h or not all(m.datei_aktuell(f"{spur}/{t}") for t in ids):
            arbeit.append((k, ids, h))
    os.makedirs(ziel, exist_ok=True)
    for k, ids, h in arbeit:                                   # nacheinander: ein Kapitel braucht bis zu 1 GB
        teile = [M.lesen(m._abs(m.get(f"{spur}/{t}")["roh"]["datei"]))[0] for t in ids]
        y, info = pegeln(np.concatenate(teile), rg)
        pos = 0
        for t, x in zip(ids, teile):
            p = os.path.join(ziel, t + ".wav")
            M.schreiben(p, y[pos:pos + len(x)])
            pos += len(x)
            m.get(f"{spur}/{t}").update(datei=m._rel(p), datei_hash=manifest.hash_datei(p), datei_sig=manifest._sig(p))
        stand[f"{spur}/{k}"] = {"hash": h, **info, "saetze": len(ids)}
        m.speichern()
    for k in [k for k in stand if k.startswith(spur + "/") and k.split("/", 1)[1] not in kap]:
        del stand[k]
    if fehlt:
        m.meta.get("ausgabe_hash", {}).pop(spur, None)
    else:
        m.meta.setdefault("ausgabe_hash", {})[spur] = manifest.hash_obj(
            [(s["id"], m.get(f"{spur}/{s['id']}")["datei_hash"]) for s in saetze_von(e, spur)])
    m.speichern()
    return {"kapitel": len(kap), "gebaut": [k for k, _, _ in arbeit], "fehlt": fehlt}


# ============================================================ Ergebnis
def hoerliste_schreiben(werk, e, m, korr, spur="hoerbuch"):
    """Satzeintraege dieser Sprache x Spur ersetzen. -> offene Eintraege mit hartem Befund"""
    pfad, lg = V.hoerliste_pfad(werk), e["sprache"]
    d = {"schema": 1, "werk": werk, "eintraege": []}
    if os.path.exists(pfad):
        with open(pfad, encoding="utf-8") as f:
            d = json.load(f)
    unser = lambda x: x["art"] == "satz" and x["sprache"] == lg and x["spur"] == spur
    neu = []
    for s in saetze_von(e, spur):
        x = m.get(f"{spur}/{s['id']}")
        if not x or not x["befund"]:
            continue
        sp = x.get("sprache") or {}
        neu.append({"art": "satz", "sprache": lg, "spur": spur, "id": s["id"], "block": x["block"], "befund": x["befund"],
                    "text": s["sprechtext"], "roh": x["roh"]["datei"], "endfassung": x.get("datei"),
                    "datei_hash": x["roh"]["datei_hash"], "erkannt": sp.get("top"), "cer": sp.get("cer"),
                    "gehoert": sp.get("text"), "versuche": x["versuche"],
                    "stand": "angenommen" if angenommen(korr, lg, spur, s["id"], x) else "offen"})
    if neu or any(unser(x) for x in d["eintraege"]):
        d["eintraege"] = [x for x in d["eintraege"] if not unser(x)] + neu
        d["stand"] = manifest.jetzt()
        manifest.json_atomar(pfad, d)
    return [x for x in neu if x["stand"] == "offen" and set(x["befund"]) & HART]


def kennzahlen(e, m, rg, korr, spur="hoerbuch"):
    """Messwerte fuer das Gate (angenommene Saetze zaehlen nicht als auffaellig)."""
    lg, ids = e["sprache"], [s["id"] for s in saetze_von(e, spur)]
    ein = {t: m.get(f"{spur}/{t}") for t in ids if (m.get(f"{spur}/{t}") or {}).get("messung")}
    offen = {t: x for t, x in ein.items() if not angenommen(korr, lg, spur, t, x)}
    n = len(ids) or 1
    anteil = lambda b: round(sum(1 for x in offen.values() if b in x["befund"]) / n, 4)
    gehoert = [x for x in ein.values() if x.get("sprache") and not x["sprache"].get("fehler")]
    me = [x["messung"] for x in ein.values()]
    ww = sum(x["woerter"] for x in me) or 1
    return {"saetze": len(ids), "geschnitten": len(ein), "gehoert": len(gehoert),
            "zu_hoeren": sum(1 for s in saetze_von(e, spur) if not s.get("fremdsprache")),
            "lautwoerter": round(sum(x["mit_zeit"] for x in me) / ww, 4),
            "unplausibel": round(sum(x["unplausibel"] for x in me) / ww, 4),
            "ohne_fa": round(sum(1 for x in offen.values() if not x["rand"]) / n, 4),
            "verdacht": anteil("verdacht"), "kante_unsicher": anteil("kante_unsicher"),
            "rand": round(max([max(x["rand"]) for x in offen.values() if x["rand"]] or [0.0]), 3),
            "befunde": {b: c for b in sorted(HART | {"verdacht", "kante_unsicher", "unplausibel", "naht", "abschnitt_woerter"})
                        if (c := sum(1 for x in offen.values() if b in x["befund"]))}}
