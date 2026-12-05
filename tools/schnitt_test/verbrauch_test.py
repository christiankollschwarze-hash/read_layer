"""Offline-Test (05.12.2026, CK): Verbrauchsregel beim Whisper-Schnitt.

Vergleicht je Block die heutige Regel (s503.schnitt_whisper) mit der Verbrauchsregel:
  1. Zugeordnetes Audio ist verbraucht bis zur naechsten echten Pause (nicht nur bis zur Whisper-Wortgrenze).
  2. Ein Satz ohne Whisper-Treffer darf nur Audio nach dieser Pause nehmen (eigenes Schallereignis).
  3. Lautblock-Ersatz nur fuer echte Laute (Hm, Oh, Ah, Ahem, Aeh); normale Woerter brauchen einen Whisper-Treffer.
  4. Kein Audio gefunden -> 'nicht gehoert' (-> Nachvertonung).
Nur lesen, keine Kosten, Pipeline unveraendert.

Aufruf (im Ordner read_layer):  python tools/schnitt_test/verbrauch_test.py [werk_ordner] [block_id]
"""
import json
import os
import sys

import numpy as np

sys.path.insert(0, os.getcwd())
from pipeline import s503_vertonung_fish as F  # noqa: E402
from pipeline import s430_fish_regie as s430  # noqa: E402

LAUTE = set(F._AUSRUF.values())


def _ist_laut(text):
    w = [F._wort(t) for t in F._klartext(text).split()]
    w = [t for t in w if t]
    return bool(w) and all(t in LAUTE for t in w)


def _pause_nach(pegel, e, s):
    """Ende der ersten echten Pause (< PAUSE_DB, >= PAUSE_MIN_S) ab e (vor s) -> Zeit in s, sonst None."""
    if pegel is None:
        return e
    n = len(pegel)
    i, i1 = max(0, int(e / 0.01)), min(n, int(s / 0.01) + 1)
    while i < i1:
        if pegel[i] >= F.PAUSE_DB:
            i += 1
            continue
        b = i
        while b < n and pegel[b] < F.PAUSE_DB:
            b += 1
        if (b - i) * 0.01 >= F.PAUSE_MIN_S:
            return b * 0.01
        i = b
    return None


def schnitt_neu(beitraege, whisper, x, sr=F.SR, lg=None):
    """Wie F.schnitt_whisper, Lautblock-Teil mit Verbrauchsregel."""
    soll, wem = [], []
    for k, b in enumerate(beitraege):
        for w in F._klartext(b["text"]).split():
            n = F._wort(w)
            if n:
                soll.append(n)
                wem.append(k)
    ist = [(F._wort(w["w"]), float(w["a"]), float(w["b"])) for w in F._ziffern_als_woerter(whisper, lg)]
    ist = [w for w in ist if w[0]]
    if len(soll) < F.ANKER_WOERTER_MIN or not ist:
        return None, {}, None
    zu = F._abgleich(soll, [w[0] for w in ist])
    K = len(beitraege)
    F._echo(zu, soll, wem, K, {k for k, b in enumerate(beitraege) if str(b.get("tid", "")).endswith(s430.FUELL)})
    anf, end, tr, nw = [None] * K, [None] * K, [0] * K, [0] * K
    for i, k in enumerate(wem):
        nw[k] += 1
        if i in zu:
            w = ist[zu[i]]
            tr[k] += 1
            anf[k] = w[1] if anf[k] is None else anf[k]
            end[k] = w[2]
    fr = max(1, int(0.01 * sr))
    en = np.array([float(np.mean(x[j:j + fr] ** 2)) for j in range(0, len(x) - fr + 1, fr)] or [0.0])
    schwelle = 0.02 * float(np.percentile(en, 95))
    ende_ges = float(len(x) / sr)
    pegel = F._pegel(x, sr)
    laut = [False] * K
    k = 0
    while k < K:
        if tr[k] or not _ist_laut(beitraege[k]["text"]):          # Regel 3: nur echte Laute
            k += 1
            continue
        j = k
        while j + 1 < K and not tr[j + 1] and _ist_laut(beitraege[j + 1]["text"]):
            j += 1
        e = max([end[i] for i in range(k) if end[i] is not None] or [0.0])
        s = min([anf[i] for i in range(j + 1, K) if anf[i] is not None] or [ende_ges])
        start = 0.0 if e == 0.0 else _pause_nach(pegel, e, s)       # Regel 1/2: erst nach der Pause
        isl = _inseln(x, start, s - 0.05, schwelle, sr) if start is not None and s - start > 0.1 else []
        for n_, i in enumerate(range(k, j + 1)):                   # der Reihe nach, je Laut ein eigener Block
            if n_ < len(isl):
                anf[i], end[i] = isl[n_]
                laut[i] = True
        k = j + 1
    letzt = {}
    for i, k_ in enumerate(wem):
        letzt[k_] = i
    rms, thr = F._klang_rms(x, sr)
    grenzen = []
    for k in range(K - 1):
        e = max([end[j] for j in range(k + 1) if end[j] is not None] or [0.0])
        s = min([anf[j] for j in range(k + 1, K) if anf[j] is not None] or [ende_ges])
        erkannt = laut[k] or (k in letzt and letzt[k] in zu) or nw[k] == 0
        g = F._grenze(x, e, s, F._klartext(beitraege[k]["text"]), erkannt, rms, thr, sr, pegel,
                      grenzen[-1] if grenzen else None, erste=anf[k + 1] is None)
        grenzen.append(round(max(g, grenzen[-1] if grenzen else 0.0), 3))
    je = {b["id"]: {"treffer": 1.0 if laut[k] else (round(tr[k] / nw[k], 3) if nw[k] else 1.0), "n": nw[k],
                    "a": anf[k], "b": end[k], "laut": laut[k]} for k, b in enumerate(beitraege)}
    return grenzen, je, round(len(zu) / len(soll), 3)


_inseln = F._inseln


def befund(je, bid):
    j = je.get(bid)
    if j is None:
        return "-"
    if F.nicht_gehoert(j):
        return "NICHT GEHOERT"
    return "Laut" if j.get("laut") else "ok"


def bloecke(werk, lg):
    d = json.load(open(os.path.join(werk, "work", "430_fish_regie.json"), encoding="utf-8"))["sprachen"][lg]
    nach_id = {b["id"]: b for b in d["beitraege"]}
    for b in d["bloecke"]:
        yield b["ids"][0], [nach_id[i] for i in b["ids"] if i in nach_id]


def main():
    werk = sys.argv[1] if len(sys.argv) > 1 else \
        "authors/wilde-o/books/the-importance-of-being-earnest-a-trivial-comedy-for-serious-people"
    fokus = sys.argv[2] if len(sys.argv) > 2 else "c003_00139_dl_00"
    for lg in ("en", "de"):
        fdir = os.path.join(werk, "work", "_500", lg, "fish")
        n_bl, diffs, kanten = 0, [], 0
        for bid, bts in bloecke(werk, lg):
            pj, pw = os.path.join(fdir, f"{bid}.json"), os.path.join(fdir, f"{bid}.wav")
            if not (os.path.exists(pj) and os.path.exists(pw)) or len(bts) < 2:
                continue
            wh = json.load(open(pj, encoding="utf-8")).get("whisper")
            if not wh:
                continue
            x = F._lesen(pw)
            ga, ja, _ = F.schnitt_whisper(bts, wh, x, lg=lg)
            gn, jn, _ = schnitt_neu(bts, wh, x, lg=lg)
            if ga is None:
                continue
            n_bl += 1
            kanten += sum(1 for a, b in zip(ga, gn) if abs(a - b) > 0.05)
            for k, bt in enumerate(bts):
                ba, bn = befund(ja, bt["id"]), befund(jn, bt["id"])
                if ba != bn:
                    diffs.append((bid, bt["id"], bt["fig"], bt["text"][:50], ba, bn))
            if bid == fokus:
                print(f"\n== {lg} Block {bid}: je Satz alt -> neu ==")
                print(f"{'Nr':>3} {'Figur':<14} {'Text':<52} {'alt':<14} {'neu':<14} Kante alt/neu")
                for k, bt in enumerate(bts):
                    ka = f"{ga[k]:.2f}/{gn[k]:.2f}" if k < len(ga) else ""
                    print(f"{k:>3} {bt['fig']:<14} {bt['text'][:50]:<52} {befund(ja, bt['id']):<14} "
                          f"{befund(jn, bt['id']):<14} {ka}")
        print(f"\n== {lg}: {n_bl} Bloecke, {len(diffs)} Saetze mit anderem Befund, {kanten} Kanten > 50 ms verschoben ==")
        for d in diffs:
            print("  ", " | ".join(d))


if __name__ == "__main__":
    main()
