"""Vorher/Nachher-Test AP Figuren-Lektorat (09.12.2026): neue Figurentabelle (210) + neue 420 auf einer KOPIE der
Werkdaten (Live-Status, Checkpoints und Reihen-Profil des Werks bleiben unberuehrt). Kosten landen zusaetzlich im
Kostenprotokoll des Werks (work/kosten.jsonl, Feld notiz = lektorat_test).

Aufruf:  py -3.11 tools/lektorat_test.py <werk> <kurz> [--ids c002_00142,c003_00114] [--figuren-modell M]
Ergebnis: tools/_lektorat_test/<kurz>/ (Sandbox, bericht.json, bericht.md)
"""
import argparse
import contextlib
import io
import json
import os
import shutil
import sys

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)
from config import config  # noqa: E402


def _j(p, leer=None):
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return leer


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("werk")
    ap.add_argument("kurz")
    ap.add_argument("--ids", default="")
    ap.add_argument("--figuren-modell")
    ap.add_argument("--nur-bericht", action="store_true", help="Sandbox nicht neu rechnen, nur Bericht")
    ap.add_argument("--nur-420", action="store_true", help="Figurentabelle der Sandbox behalten, nur 420 neu")
    a = ap.parse_args(argv)
    werk = a.werk
    echt_bd, echt_wd = config.book_dir(werk), config.work_dir(werk)
    ziel = os.path.join(BASE, "tools", "_lektorat_test", a.kurz)
    sbd, swd = os.path.join(ziel, "werk"), os.path.join(ziel, "werk", "work")
    alt_420 = _j(os.path.join(echt_wd, "420_sprecher.json"), {})

    kpfad = os.path.join(swd, "kosten.jsonl")
    if not a.nur_bericht and not a.nur_420:
        if os.path.isdir(sbd):
            shutil.rmtree(sbd)
        os.makedirs(swd)
        bj = _j(os.path.join(echt_bd, "book.json"))
        bj["reihe_erbe"] = False                               # Reihen-Profil nicht anfassen
        with open(os.path.join(sbd, "book.json"), "w", encoding="utf-8") as f:
            json.dump(bj, f, ensure_ascii=False, indent=1)
        for n in ("200_tagging.json", "210_profil.json", "400_regie.json", "420_korrekturen.json"):
            if os.path.exists(os.path.join(echt_wd, n)):
                shutil.copy(os.path.join(echt_wd, n), os.path.join(swd, n))
    config.book_dir = lambda b: sbd
    config.work_dir = lambda b: swd
    from pipeline import bestellung, figuren, manifest, s210_profil as P210, s420_sprecher as P420, status, usage_log

    if not a.nur_bericht:
      n_alt = sum(1 for _ in open(kpfad, encoding="utf-8")) if os.path.exists(kpfad) else 0
      if not a.nur_420:
        b = bestellung.lesen(werk)
        src = b.quellsprache or config.SOURCE_LANGUAGE
        ziele = [z for z in (b.zielsprachen or []) if z != src]
        data = _j(os.path.join(swd, "200_tagging.json"))
        prof = ((_j(os.path.join(swd, "210_profil.json")) or {}).get("meta") or {}).get("profile") or {}
        text = P210._collect_source_text(data, src)
        tab, info = P210.figurentabelle(werk, data, text, src, ziele, b, prof, manifest.Checkpoint(werk, "210"), True,
                                        a.figuren_modell, False, 0, None)
        print("Figurentabelle:", info, len((tab or {}).get("figuren") or []), "Figuren", flush=True)
        if not tab:
            return 1
        status.ergebnis(werk, "400", "auto", wer="lektorat_test")
        status.ergebnis(werk, "210", "auto", wer="lektorat_test")
      if True:
        g = P420.run(werk, wer="lektorat_test", neu=True)
        print(g.bericht(), flush=True)
        # Kosten ins echte Kostenprotokoll uebernehmen
        neu = [json.loads(z) for z in open(kpfad, encoding="utf-8").readlines()[n_alt:] if z.strip()] \
            if os.path.exists(kpfad) else []
        with open(os.path.join(echt_wd, "kosten.jsonl"), "a", encoding="utf-8") as f:
            for r in neu:
                f.write(json.dumps(dict(r, notiz="lektorat_test (Sandbox, AP Figuren-Lektorat)"), ensure_ascii=False) + "\n")

    # ---------------------------------------------------------------- Bericht
    from pipeline import redetrennung as R
    neu_420 = _j(os.path.join(swd, "420_sprecher.json"), {})
    tab = figuren.laden(werk) or {}
    kosten = [json.loads(z) for z in open(os.path.join(swd, "kosten.jsonl"), encoding="utf-8")] \
        if os.path.exists(os.path.join(swd, "kosten.jsonl")) else []
    usd = {}
    for r in kosten:
        usd[r.get("stage")] = round(usd.get(r.get("stage"), 0) + float(r.get("usd") or 0), 4)
    data = _j(os.path.join(swd, "400_regie.json"))
    content, sprech = data["content"], (data.get("production") or {}).get("sprechtext") or {}
    bericht = {"werk": werk, "kosten_usd": usd, "figuren": [{k: f.get(k) for k in ("id", "name", "aliase", "spricht", "anzeige")}
                                                            for f in tab.get("figuren") or []],
               "mehrdeutig": tab.get("mehrdeutig"), "sprachen": {}, "stellen": {}}
    for lg in sorted((neu_420.get("sprachen") or {})):
        # Begleitsatz in Figurenstimme (vorher) = Figurensegment mit Erzaehltext ausserhalb der Zeichen
        regel = {}
        kap = []
        for t in content:
            if t[:4] not in kap:
                kap.append(t[:4])
        for k in kap:
            alles = [(t, e) for t, e in content.items() if t.startswith(k)]
            txt = lambda t, e: (sprech.get(t) or {}).get(lg) if (sprech.get(t) or {}).get(lg) is not None else e.get(lg, "")
            regel.update({t: z["seg"] for t, z in R.kapitel(alles, lg, txt).items()})
        def zaehle(a420):
            fig = beg = 0
            for t, v in (a420.get("saetze") or {}).items():
                seg = (v.get(lg) or {}).get("seg") or []
                fig += sum(1 for x in seg if x["s"] != "Erzaehler")
                if t in regel:
                    beg += sum(1 for i in R.zeichen_widerspruch(seg, regel[t]) if seg[i]["s"] != "Erzaehler")
            return fig, beg
        fv, bv = zaehle(alt_420)
        fn, bn = zaehle(neu_420)
        anz = {x["figur"]: x["name"] for x in neu_420["sprachen"][lg].get("figuren") or []}
        stat_v, stat_n = {}, {}
        for a420, st in ((alt_420, stat_v), (neu_420, stat_n)):
            for v in (a420.get("saetze") or {}).values():
                for x in (v.get(lg) or {}).get("seg") or []:
                    if x["s"] != "Erzaehler":
                        st[x["s"]] = st.get(x["s"], 0) + 1
        bericht["sprachen"][lg] = {"figurensegmente_vorher": fv, "begleitsatz_in_figur_vorher": bv,
                                   "figurensegmente_nachher": fn, "begleitsatz_in_figur_nachher": bn,
                                   "segmente_vorher": dict(sorted(stat_v.items(), key=lambda x: -x[1])),
                                   "segmente_nachher": {f"{k} [{anz.get(k, k)}]": v for k, v in
                                                        sorted(stat_n.items(), key=lambda x: -x[1])}}
    ids = [x for x in a.ids.split(",") if x]
    for i in ids:
        full = next((t for t in content if t.startswith(i)), i)
        e = {}
        for lg in sorted((neu_420.get("sprachen") or {})):
            f = lambda a420: [(x["s"], x["t"]) for x in (((a420.get("saetze") or {}).get(full) or {}).get(lg) or {}).get("seg") or []]
            e[lg] = {"vorher": f(alt_420), "nachher": f(neu_420)}
        bericht["stellen"][full] = e
    with open(os.path.join(ziel, "bericht.json"), "w", encoding="utf-8") as f:
        json.dump(bericht, f, ensure_ascii=False, indent=1)
    z = [f"# Lektorat-Test {werk}", "", f"Kosten: {usd}", "", "## Figuren (spricht / Anzeige)"]
    for f_ in bericht["figuren"]:
        z.append(f"- {f_['id']}: {f_['name']} {'' if f_['spricht'] else '(nur erwaehnt) '}– Anzeige {f_.get('anzeige')} – Aliasse: {', '.join(f_['aliase'][:6])}")
    for lg, s in bericht["sprachen"].items():
        z += ["", f"## {lg}", f"Figurensegmente vorher {s['figurensegmente_vorher']}, davon Begleitsatz in Figurenstimme "
              f"{s['begleitsatz_in_figur_vorher']}; nachher {s['figurensegmente_nachher']} / {s['begleitsatz_in_figur_nachher']}",
              f"vorher: {s['segmente_vorher']}", f"nachher: {s['segmente_nachher']}"]
    z += ["", "## Stellen"]
    for t, e in bericht["stellen"].items():
        for lg, v in e.items():
            z.append(f"- {t} [{lg}] vorher {v['vorher']}")
            z.append(f"  nachher {v['nachher']}")
    with open(os.path.join(ziel, "bericht.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(z) + "\n")
    print("\n".join(z))
    return 0


if __name__ == "__main__":
    sys.exit(main())
