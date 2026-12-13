"""Wortpruefung je Abschnitt nach der VC (13.12.2026, Redetrennung Punkt 3).
Funktion:     Gemischte Saetze (Rede + Begleitsatz): hoert Whisper je Abschnitt genau die Woerter, die dorthin gehoeren?
Wirkungsweise: Figurenabschnitt = VC-Ergebnis, Erzaehlerabschnitt = Stueck aus der 500-WAV. Alle gehoerten Woerter eines
              Satzes werden der Reihe nach gegen den Solltext des ganzen Satzes abgeglichen; jedes Wort traegt den
              Abschnitt, in dem es gehoert wurde. Daraus: falsche Seite, fehlt, zu viel (doppelter Satz).
              Ergebnis work/_510/<lg>/wortpruefung.json (Schluessel = Hash von Text und Audio, Wiederholung 0 $).
Aufrufer:     pipeline/s511_vc_fish.run -> Hoerliste 510 und Schnitt-Monitor.
"""
import difflib
import os
import re

from config import config
from pipeline import manifest, mock

VERSION = 1
AEHNLICH_MIN = 0.5           # Buchstabenfolge eines Abschnitts gegen das Gehoerte
GRUND = {"wort_seite": "Wort in der falschen Stimme", "wort_fehlt": "Wörter fehlen", "wort_zuviel": "Wörter zu viel/doppelt"}


def _woerter(text, lg):
    from pipeline import s503_vertonung_fish as s503
    roh = [{"w": w, "a": 0.0, "b": 0.0} for w in re.sub(r"(?<=\w)[-‐‑](?=\w)", " ", s503._klartext(text)).split()]
    return [n for n in (s503._wort(w["w"]) for w in s503._ziffern_als_woerter(roh, lg)) if n]


def _klingt_gleich(soll, ist):
    """Abschnitt als Buchstabenfolge aehnlich und nicht laenger: Whisper schreibt Namen und kurze Woerter oft anders
    ("sagte Scrooge" -> "sagt es Krutsch"), das ist kein Fehler im Schnitt."""
    a, b = "".join(soll), "".join(ist)
    return bool(a and b) and len(b) <= 1.4 * len(a) + 1 and \
        difflib.SequenceMatcher(None, a, b, autojunk=False).ratio() >= AEHNLICH_MIN


def urteil(teile, lg):
    """teile [(id, solltext, gehoert)] eines Satzes -> {grund|None, seite: [(wort, soll_id, ist_id)], fehlt, zuviel, n}."""
    from pipeline import s503_vertonung_fish as s503
    soll, ist = [], []
    for i, (_id, s, h) in enumerate(teile):
        soll += [(w, i) for w in _woerter(s, lg)]
        ist += [(w, i) for w in _woerter(h, lg)]
    if not soll:
        return {"grund": None, "seite": [], "fehlt": [], "zuviel": 0, "n": 0}
    zu = s503._abgleich([w for w, _ in soll], [w for w, _ in ist]) if ist else {}
    seite = [(soll[a][0], teile[soll[a][1]][0], teile[ist[b][1]][0]) for a, b in sorted(zu.items())
             if soll[a][1] != ist[b][1]]
    fehlt, zuviel = [], 0
    for i, t in enumerate(teile):
        n = [a for a, (_w, q) in enumerate(soll) if q == i]
        tr = sum(1 for a in n if a in zu)
        if i not in {soll[a][1] for a, b in zu.items() if soll[a][1] != ist[b][1]} \
                and _klingt_gleich([w for w, q in soll if q == i], [w for w, q in ist if q == i]):
            continue
        laut = s503._ist_laut(t[1])                        # "Hm!", "Ahem!": Whisper schreibt Laute oft nicht auf
        if n and not laut and (tr / len(n) < s503.NICHT_GEHOERT if len(n) >= 4 else tr == 0):
            fehlt.append(t[0])
        rest = sum(1 for b, (_w, q) in enumerate(ist) if q == i and b not in set(zu.values()))
        if rest >= 3 and rest > 0.6 * max(1, len(n)):
            zuviel += rest
    grund = "wort_zuviel" if zuviel else "wort_seite" if seite else "wort_fehlt" if fehlt else None
    return {"grund": grund, "seite": seite, "fehlt": fehlt, "zuviel": zuviel, "n": len(soll)}


def pfad(werk, lg):
    return os.path.join(config.work_dir(werk), "_510", lg, "wortpruefung.json")


def texte(werk, lg):
    """{beitrags_id: Sprechtext} aus der Fish-Regie 430."""
    from pipeline import s430_fish_regie as s430
    v = ((s430.laden(werk) or {}).get("sprachen") or {}).get(lg) or {}
    return {b["id"]: b["text"] for b in v.get("beitraege") or []}


def gemischt(spannen, ens):
    return len({s["fig"] if s["fig"] in ens else None for s in spannen}) > 1


def anzahl_offen(werk, lg, sel, ens, offen, teillauf=False):
    """Abschnitte, die der naechste Lauf abhoert: neu gebaute Saetze und alle noch nie geprueften (fuer die Kosten).
    teillauf (--probe): nur die neu gebauten, mehr hoert der Lauf nicht ab."""
    from pipeline import s511_vc_fish as s511
    alt, offen = s511._json(pfad(werk, lg), {}) or {}, set(offen)
    return sum(len(e["spannen"]) for t, e in sel.items() if gemischt(e["spannen"], ens) and (t in offen or (t not in alt and not teillauf)))


def lauf(werk, lg, sel, tids, ens, m500, vdir, modal_ok, hoeren=None):
    """Offene gemischte Saetze pruefen. modal_ok=False: nur lokale Kleinlaeufe (kein ungefragter Modal-Lauf).
    hoeren(jobs) -> {key: {text}} (Test). -> (ergebnisse {tid: urteil + ist}, offen [tid])."""
    from pipeline import s510_hoerspiel_hybrid as s510, s511_vc_fish as s511, s520_audio_pruefung as s520
    from pipeline import spuren as SP
    alt = s511._json(pfad(werk, lg), {}) or {}
    tx, erg, jobs, neu = texte(werk, lg), {}, [], {}
    pdir = os.path.join(config.work_dir(werk), "_510", lg, "pruef")
    for tid in tids:
        sp = sel[tid]["spannen"]
        if not gemischt(sp, ens) or any(s["id"] not in tx for s in sp):
            continue
        teile = []
        for s in sp:
            q = os.path.join(vdir, f"{s['id']}.wav")
            teile.append((s, q if s["fig"] in ens and os.path.exists(q) else None))
        h = manifest.hash_obj({"v": VERSION, "d": sel[tid].get("datei_hash"), "sp": sp, "t": [tx[s["id"]] for s in sp],
                               "vc": [manifest.hash_datei(q) if q else None for _, q in teile]})
        if (alt.get(tid) or {}).get("hash") == h:
            erg[tid] = alt[tid]
            continue
        neu[tid] = (h, teile)
    n = sum(len(t) for _, t in neu.values())
    if not n or mock.aktiv():
        return erg, []
    if hoeren is None and not SP.lokal(n) and not modal_ok:
        return erg, sorted(neu)
    os.makedirs(pdir, exist_ok=True)
    for tid, (_h, teile) in neu.items():
        x = None
        for s, q in teile:
            if q is None:
                x = s510.lesen(m500._abs(sel[tid]["datei"])) if x is None else x
                q = os.path.join(pdir, f"{s['id']}.wav")
                s510.schreiben(q, x[int(s["a"] * s511.SR):int(s["b"] * s511.SR)])
            jobs.append((s["id"], q))
    try:
        res = hoeren(jobs) if hoeren else s520.sprache(jobs, werk, lg, "modal" if modal_ok else "cpu", stage="510",
                                                       teil="wortpruefung")
    except Exception as e:
        print(f"[511] {lg}: Wortpruefung nicht moeglich ({type(e).__name__}: {str(e)[:120]})", flush=True)
        return erg, sorted(neu)
    offen = []
    for tid, (h, teile) in neu.items():
        r = [res.get(s["id"]) or {"fehler": "fehlt"} for s, _ in teile]
        if any(y.get("fehler") for y in r):
            offen.append(tid)
            continue
        u = urteil([(s["id"], tx[s["id"]], y.get("text") or "") for (s, _), y in zip(teile, r)], lg)
        erg[tid] = alt[tid] = dict(u, hash=h, ist={s["id"]: y.get("text") for (s, _), y in zip(teile, r)})
    manifest.json_atomar(pfad(werk, lg), alt, indent=1)
    return erg, offen


def kosten_usd(n):
    """Schaetzung Whisper auf Modal fuer n Abschnitte (0 bei lokalem Kleinlauf)."""
    from pipeline import spuren as SP
    if not n or SP.lokal(n):
        return 0.0
    return round((n * SP.MODAL_S_JE_SATZ["whisper"] + 60) / 3600 * float(getattr(config, "MODAL_A10G_USD_H", 1.10)), 4)
