"""Saetze der neuen Stage 500 (Etappe 3, 14.12.2026): Satzschnitt -> Satzpruefung -> Lautheit je Kapitel.

  schneiden(e, m, rg, korr)     Saetze aus den geprueften Bloecken schneiden (nur Bloecke, an denen sich etwas aenderte)
  hoeren(e, m, hoerer)          Whisper je Satz: Sprache und Text (nur Saetze, die noch niemand gehoert hat)
  bewerten(e, m, rg, korr)      Messwerte + Regler -> Befund je Satz, 'satzbefund' je Block (Regler aendern kostet nichts)
  aufnahme_waehlen(m)           von zwei Aufnahmen eines Blocks bleibt die mit weniger schlechten Saetzen
  lautheit(e, m, rg)            Endfassungen: je Kapitel auf Ziel-LUFS, Spitze begrenzt (nur geaenderte Kapitel)
  hoerliste_schreiben(...)      Saetze mit Befund; Annahmen stehen in 500_korrekturen.json

Satzschnitt. Der Block hat schon das Endtempo, die Wortzeiten (MMS_FA) gelten fuer genau diesen Klang. Darum ist
Clipzeit = Blockzeit - Schnittanfang, ohne jede Umrechnung.
- MMS_FA setzt Wortgrenzen gern vor leise Auslaute (-s, -t, -sch): Klanganfang und -ende werden um das Wort herum
  gesucht wie in der alten 520 (-40 dB, Luecken bis 80 ms). Von dort aus kommen die Raender 'vor' und 'nach' dazu.
- Geschnitten wird in der ersten Stille nach dem Satz (Regel aus 503). Was danach kommt, gehoert zum naechsten Satz:
  Ein Atmer oder Lacher davor bleibt ganz erhalten, der Rand zaehlt ab seinem Anfang. Er wird nie angeschnitten.
- Ohne Stille wird am leisesten Punkt geschnitten; ist es dort noch laut, steht 'kante_unsicher' am Satz.

Satzpruefung. RUECKGABE-Befunde schicken den Block intern zurueck zur Synthese (Regler 'versuche'); was uebrig bleibt,
hoert ein Mensch. 'verdacht' und 'kante_unsicher' loesen keine neue Aufnahme aus, sie zaehlen gegen die Schwellen.
"""
import concurrent.futures as cf
import difflib
import json
import os

import numpy as np

from pipeline import manifest, mock, produktion_vertrag as V
from pipeline import produktion_fliessband as F
from pipeline import produktion_motoren as M

FR = 0.005                       # s je Pegelwert
KLANG_DB = -40.0                 # Klang = Pegel ueber Blockpegel (p95) -40 dB                       } wie s520.klang
LUECKE_S = 0.08                  # so lange Stille (Plosiv-Verschluss) gehoert noch zum Wort         }
NACH_MAX_S, VOR_MAX_S = 0.35, 0.20   # so weit wird neben der FA-Grenze nach Klang gesucht           }
STILLE_S = 0.08                  # Mindestlaenge einer Stille als Schnittstelle (wie 503)
ATEM_DB, BODEN_DB = -55.0, 6.0   # hoerbar = ueber p95 -55 dB und 6 dB ueber dem Grundrauschen des Blocks
ATEM_MIN_S = 0.06                # kuerzer = Knacks
ATEM_LUECKE_S = 0.6              # so nah muss ein Atmer/Lacher am Satz (bzw. am naechsten Laut davor) liegen
ATEM_MAX_S = 1.5                 # laenger = kein Atmer, bleibt draussen
KANTE_DB = -25.0                 # lauter an der Schnittstelle = mitten im Klang geschnitten
BLENDE_S = 0.01
CLIP_MAX = 0.001                 # Anteil uebersteuerter Samples (wie 500)
KURZ_WOERTER = 4                 # darunter entscheidet allein Whisper, ob ein Satz fehlt (wie s503.schnitt_whisper)
NICHT_GEHOERT = 0.5              # Anteil sicher gehoerter Buchstaben (MMS_FA)
NICHT_GEHOERT_CER = 0.75         # Whisper hoert etwas ganz anderes
BEIDE_CER = 0.6                  # kurze Saetze: fehlt, wenn MMS_FA ihn nicht findet UND Whisper so weit daneben liegt
KURZ_S = 1.0                     # wie 520 kurz_s: kurze Clips kippen die Spracherkennung
GAIN_MAX = 20.0

RUECKGABE = {"leer", "clipping", "ohne_zeiten", "lautwoerter", "dauer", "nicht_gehoert", "gekippt"}
HART = RUECKGABE | {"monoton", "rand", "fehler"}        # muss ein Mensch annehmen; neu sprechen hilft nur bei RUECKGABE


# ============================================================ Korrekturen
def korrekturen(werk):
    d = {"schema": 1, "wortzeiten": {}, "schnitt": {}, "annahmen": {}}
    p = V.korrekturen_pfad(werk)
    if os.path.exists(p):
        with open(p, encoding="utf-8") as f:
            d = json.load(f)
        if fe := V.form_fehler("korrekturen", d):
            raise ValueError(f"500_korrekturen.json: {fe[0]}")
    return d


def _gilt(k, x):
    """Korrektur oder Annahme gilt fuer genau diesen Clip; der Pegel (Endfassung) darf sich geaendert haben."""
    return bool(k) and k["datei_hash"] in (x.get("datei_hash"), (x.get("roh") or {}).get("datei_hash"))


def angenommen(korr, lg, spur, tid, x):
    return _gilt(korr["annahmen"].get(f"{lg}/{spur}/{tid}"), x)


# ============================================================ Schnitt
def _pegel(x, sr):
    """Pegel je 5 ms in dB zum p95 des Blocks, dazu die Hoerschwelle (Atmer)."""
    n, fr = len(x) // int(FR * sr), int(FR * sr)
    if not n:
        return np.zeros(0), ATEM_DB
    r = np.sqrt((x[:n * fr].reshape(n, fr) ** 2).mean(1))
    db = 20 * np.log10(r / (float(np.percentile(r, 95)) + 1e-9) + 1e-6)
    return db, min(max(ATEM_DB, float(np.percentile(db, 5)) + BODEN_DB), KLANG_DB - 3)


def _f(t):
    return int(round(t / FR))


def _klang(db, t0, t1, lo, hi):
    """Klanganfang/-ende um ein Wortfenster, hoechstens bis lo/hi. Ragt das Fenster in Stille, wird es enger."""
    laut, luecke = db > KLANG_DB, _f(LUECKE_S)

    def suche(start, schritt, ende, innen):
        fund, still = None, 0
        for i in range(start, ende, schritt):
            if laut[i]:
                fund, still = i, 0
            else:
                still += 1
                if still > luecke:
                    break
        if fund is None:                                       # aussen kein Klang: von der FA-Grenze nach innen
            fund = next((i for i in range(start - schritt, innen, -schritt) if 0 <= i < len(db) and laut[i]), None)
        return fund
    n = len(db)
    i0, i1 = min(max(_f(t0), 0), n), min(max(_f(t1), 0), n)
    b = suche(i1, 1, min(n, _f(hi), i1 + _f(NACH_MAX_S)), i0)
    a = suche(i0 - 1, -1, max(-1, _f(lo) - 1, i0 - 1 - _f(VOR_MAX_S)), i1)
    return (max(lo, a * FR) if a is not None else t0), (min(hi, (b + 1) * FR) if b is not None else t1)


def _laeufe(maske, i0, i1):
    """[(a, b)] zusammenhaengende wahre Stuecke in [i0, i1)."""
    out, a = [], None
    for i in range(i0, i1 + 1):
        w = i < i1 and maske[i]
        if w and a is None:
            a = i
        elif not w and a is not None:
            out.append((a, i))
            a = None
    return out


def _atem(inseln, start):
    """Anfang des Lauts, der zum Satz bei 'start' gehoert: Atmer/Lacher davor, hoechstens ATEM_MAX_S."""
    a = start
    for p, q in reversed(inseln):
        if a - q > _f(ATEM_LUECKE_S) or start - p > _f(ATEM_MAX_S):
            break
        a = p
    return a


def _leise(db, lo, hi):
    """Leisester Punkt (25 ms geglaettet) in [lo, hi)."""
    lo, hi = max(0, lo), min(len(db), max(hi, lo + 1))
    w = np.convolve(10 ** (db[max(0, lo - 2):hi + 2] / 10), np.ones(5) / 5, "same")
    k = lo - max(0, lo - 2)
    return lo + int(np.argmin(w[k:k + hi - lo])) if hi > lo else lo


def _ohne_worte(db, hoer, fenster, n):
    """Fenster fuer Saetze ohne Lautwort (nur Ziffern/Zeichen): der Klang zwischen den Nachbarn."""
    k = 0
    while k < len(fenster):
        if fenster[k]:
            k += 1
            continue
        j = k
        while j < len(fenster) and not fenster[j]:
            j += 1
        lo = _f(fenster[k - 1][1]) if k else 0
        hi = _f(fenster[j][0]) if j < len(fenster) else n
        ins = [x for x in _laeufe(db > KLANG_DB, lo, hi) if x[1] - x[0] >= _f(ATEM_MIN_S)]
        # an den laengsten Pausen in so viele Teile, wie Saetze fehlen
        schnitte = sorted(sorted(range(1, len(ins)), key=lambda i: ins[i - 1][1] - ins[i][0])[:j - k - 1])
        teile = [ins[a:b] for a, b in zip([0] + schnitte, schnitte + [len(ins)])] if ins else []
        for i in range(k, j):
            t = teile[i - k] if i - k < len(teile) else None
            if t:
                fenster[i] = (t[0][0] * FR, t[-1][1] * FR)
        k = j
    return fenster


def lagen(x, sr, fenster, vor, nach, grenzen=None):
    """Schnittlagen der Saetze eines Blocks. fenster [(t0, t1) | None] je Satz in Sprechreihenfolge (s);
    grenzen: Schnittstellen von Hand (je Satzpaar). -> [{a, b, rand, kante}] (s; kante = Pegel vorn/hinten, dB)."""
    db, hoer = _pegel(x, sr)
    n, dauer = len(db), len(x) / sr
    fenster = _ohne_worte(db, hoer, list(fenster), n)
    K = len(fenster)
    for k in range(K):                                         # gar kein Klang: Stelle zwischen den Nachbarn
        if not fenster[k]:
            lo = fenster[k - 1][1] if k else 0.0
            hi = next((f[0] for f in fenster[k + 1:] if f), dauer)
            fenster[k] = (lo, max(hi, lo))
    kl = []
    for k, (t0, t1) in enumerate(fenster):
        lo = max(fenster[k - 1][1], kl[k - 1][1]) if k else 0.0
        hi = fenster[k + 1][0] if k + 1 < K else dauer
        a, b = _klang(db, t0, t1, min(lo, t0), max(hi, t1))
        kl.append((a, max(a, b)))
    hoerbar = db > hoer
    out = [{"a": 0.0, "b": dauer, "kante": [None, None]} for _ in range(K)]

    def anfang(k, ab):
        """Schnitt vor Satz k, Laut ab Pegelwert 'ab' steht ihm zu."""
        s = max(_f(kl[k][0]), ab)
        ins = [i for i in _laeufe(hoerbar, ab, s) if i[1] - i[0] >= _f(ATEM_MIN_S) and i[0] > ab]
        laut = _atem(ins, s)
        fremd = max([q for _, q in ins if q <= laut], default=ab)
        out[k]["a"] = max(laut * FR - vor, fremd * FR, 0.0)
        out[k]["laut"] = laut * FR
    anfang(0, 0)
    for k in range(K - 1):
        e, s = _f(kl[k][1]), _f(kl[k + 1][0])
        stille = next((l for l in _laeufe(~hoerbar, e, s) if l[1] - l[0] >= _f(STILLE_S)), None)
        hand = grenzen[k] if grenzen and k < len(grenzen) else None
        if hand is not None:
            g = _f(min(max(hand, 0.0), dauer))
        elif stille:
            g = (stille[0] + stille[1]) // 2
        else:
            g = _leise(db, e, s) if s - e > _f(0.02) else _leise(db, e - _f(0.03), s + _f(0.03))
            stelle = db[max(0, g - 1):g + 2]
            out[k]["kante"][1] = out[k + 1]["kante"][0] = round(float(stelle.max()), 1) if len(stelle) else None
        kl[k] = (kl[k][0], min(kl[k][1], g * FR))
        out[k]["b"] = min(kl[k][1] + nach, g * FR)
        anfang(k + 1, g)
    out[-1]["b"] = min(kl[-1][1] + nach, dauer)
    for k, o in enumerate(out):
        o["b"] = max(o["b"], min(o["a"] + 0.05, dauer))
        o["a"] = min(o["a"], o["b"])
        o["rand"] = (round(max(0.0, o.pop("laut") - o["a"]), 3), round(max(0.0, o["b"] - kl[k][1]), 3))
        o["klang"] = kl[k]
    return out


def _clip(x, sr, a, b):
    y = x[int(round(a * sr)):int(round(b * sr))].astype(np.float32).copy()
    n = min(int(BLENDE_S * sr), len(y) // 2)
    if n:
        y[:n] *= np.linspace(0, 1, n, dtype=np.float32)
        y[len(y) - n:] *= np.linspace(1, 0, n, dtype=np.float32)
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


def _block_schneiden(e, m, b, x, saetze, hand, rg, ersatz):
    """Rechnet und schreibt die Clips eines Blocks. -> {tid: Felder}"""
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
    lage = dict(zip(reihe, lagen(snd, sr, fenster, rg["vor"], rg["nach"], hand)))
    out, ziel = {}, V.roh_dir(e["werk"], e["sprache"], "hoerbuch")
    os.makedirs(ziel, exist_ok=True)
    for s in saetze:
        o, w = lage[s["id"]], worte[s["id"]]
        y = _clip(snd, sr, o["a"], o["b"])
        pfad = os.path.join(ziel, s["id"] + ".wav")
        M.schreiben(pfad, y, sr)
        zeit = [v for v in w if v[1] is not None]
        buchst = sum(len(v[0]) for v in w)
        sicher = sum(len(v[0]) for v in zeit if v[3] is None or v[3] >= F.GUETE_MIN)
        token, n = _auf_lesetext(s, w, ersatz, o)
        sprech = (zeit[-1][2] - zeit[0][1]) if zeit else 0.0
        out[s["id"]] = {
            "roh": {"datei": m._rel(pfad), "datei_hash": manifest.hash_datei(pfad), "datei_sig": manifest._sig(pfad),
                    "a": round(o["a"], 3), "b": round(o["b"], 3)},
            "rand": list(o["rand"]) if w and zeit or not w else None, "dauer": round(len(y) / sr, 3), "woerter": token,
            "messung": {"woerter": n, "mit_zeit": min(n, len(zeit)), "gehoert": round(sicher / buchst, 3) if buchst else None,
                        "buchstaben": buchst, "sprech_s": round(sprech, 3), "kante": o["kante"],
                        "unplausibel": sum(1 for v in zeit if not rg["wortdauer_min"] <= v[2] - v[1] <= rg["wortdauer_max"]),
                        "clip": round(float(np.mean(np.abs(y) > 0.999)), 5) if len(y) else 0.0,
                        "pegel_db": round(float(10 * np.log10(np.mean(y ** 2) + 1e-12)) if len(y) else -120.0, 1)}}
    return out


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
        k = korr["schnitt"].get(f"{lg}/{b['id']}")
        hand = k["grenzen"] if k and k["eingang"] == x["zeiten"]["eingang"] else None
        auf = _aufnahme(x, hand)
        soll = {s["id"]: V.satz_hash(e, s, "hoerbuch", auf, x["tempo"], rg, korr["wortzeiten"].get(f"{lg}/hoerbuch/{s['id']}"))
                for s in saetze}
        ist = {t: m.get(f"hoerbuch/{t}") or {} for t in soll}
        if any(ist[t].get("eingang") != h or not _roh_aktuell(m, ist[t]) for t, h in soll.items()):
            arbeit.append((b, x, saetze, hand, auf, soll, ist))

    def einer(a):
        return _block_schneiden(e, m, a[0], a[1], a[2], a[3], rg, ersatz)
    n = 0
    with cf.ThreadPoolExecutor(max(1, min(4, (os.cpu_count() or 2) - 1))) as ex:
        for (b, x, saetze, hand, auf, soll, ist), erg in zip(arbeit, ex.map(einer, arbeit)):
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


def _entfallen(e, m):
    """Saetze, die es im Text nicht mehr gibt: Eintrag und eigene Dateien weg."""
    da = {s["id"] for s in e["saetze"]}
    weg = [k for k in m.eintraege if k.startswith("hoerbuch/") and k.split("/", 1)[1] not in da]
    for k in weg:
        x = m.entfernen(k)
        for p in (x.get("datei"), (x.get("roh") or {}).get("datei")):
            if p and os.path.exists(m._abs(p)):
                os.remove(m._abs(p))
    if weg:
        m.speichern()


# ============================================================ Hoeren und bewerten
def _offen(e, m):
    """[(satz, eintrag)] ohne Whisper-Urteil zur aktuellen Aufnahme; Fremdsprachsaetze bleiben aussen vor."""
    out = []
    for s in e["saetze"]:
        x = m.get(f"hoerbuch/{s['id']}")
        if x and not s.get("fremdsprache") and (not x.get("sprache") or x["sprache"].get("fehler")):
            out.append((s, x))
    return out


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
        r = res.get(s["id"]) or {"fehler": "kein Ergebnis"}
        x["sprache"] = {"stufe": "verdacht", "cer": None, "top": r.get("top"), "p": r.get("p"), "text": r.get("text"),
                        "dauer": r.get("dauer", x["dauer"]), **({"fehler": str(r["fehler"])[:200]} if r.get("fehler") else {})}
        if not r.get("fehler"):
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
    if any(k is not None and k > KANTE_DB for k in me["kante"]):
        out.append("kante_unsicher")
    if me["unplausibel"] >= 2 and me["unplausibel"] > 0.2 * n:
        out.append("unplausibel")
    return out


def bewerten(e, m, rg, korr):
    """Befund je Satz und 'satzbefund' je Block ({tid: [Befund]}, nur was eine neue Aufnahme beheben kann und niemand
    angenommen hat) aus den gespeicherten Messwerten. Kostet nichts; laeuft auch vor der Planung."""
    lg, je_block = e["sprache"], {}
    for s in e["saetze"]:
        x = m.get(f"hoerbuch/{s['id']}")
        if not x or not x.get("messung"):
            continue
        k = korr["wortzeiten"].get(f"{lg}/hoerbuch/{s['id']}")
        if _gilt(k, x):
            hand = {int(i): z for i, z in k["woerter"].items()}
            x["woerter"] = sorted([w for w in x["woerter"] if w["i"] not in hand]
                                  + [{"i": i, "t0": z[0], "t1": z[1], "manuell": True} for i, z in hand.items()],
                                  key=lambda w: w["i"])
        if x.get("sprache"):
            if x["sprache"].get("fehler"):
                x["sprache"].update(stufe="verdacht", cer=None)
            else:
                st, c = _urteil(s, x, lg, rg)
                x["sprache"].update(stufe=st, cer=c)
        x["befund"] = befund(s, {**x, "pfad": m._abs(x["roh"]["datei"])}, rg)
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
    for s in e["saetze"]:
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
            [(s["id"], m.get(f"{spur}/{s['id']}")["datei_hash"]) for s in e["saetze"]])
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
    for s in e["saetze"]:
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
    lg, ids = e["sprache"], [s["id"] for s in e["saetze"]]
    ein = {t: m.get(f"{spur}/{t}") for t in ids if (m.get(f"{spur}/{t}") or {}).get("messung")}
    offen = {t: x for t, x in ein.items() if not angenommen(korr, lg, spur, t, x)}
    n = len(ids) or 1
    anteil = lambda b: round(sum(1 for x in offen.values() if b in x["befund"]) / n, 4)
    gehoert = [x for x in ein.values() if x.get("sprache") and not x["sprache"].get("fehler")]
    me = [x["messung"] for x in ein.values()]
    ww = sum(x["woerter"] for x in me) or 1
    return {"saetze": len(ids), "geschnitten": len(ein), "gehoert": len(gehoert),
            "zu_hoeren": sum(1 for s in e["saetze"] if not s.get("fremdsprache")),
            "lautwoerter": round(sum(x["mit_zeit"] for x in me) / ww, 4),
            "unplausibel": round(sum(x["unplausibel"] for x in me) / ww, 4),
            "ohne_fa": round(sum(1 for x in offen.values() if not x["rand"]) / n, 4),
            "verdacht": anteil("verdacht"), "kante_unsicher": anteil("kante_unsicher"),
            "rand": round(max([max(x["rand"]) for x in offen.values() if x["rand"]] or [0.0]), 3),
            "befunde": {b: c for b in sorted(HART | {"verdacht", "kante_unsicher", "unplausibel"})
                        if (c := sum(1 for x in offen.values() if b in x["befund"]))}}
