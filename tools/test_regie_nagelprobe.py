"""Regie-Nagelprobe (12.12.2026, claude/PROMPT_regie_nagelprobe.md).
Vergleicht Regie-Modelle am Dieb von Bagdad, OHNE Werkdateien zu schreiben (Kosten/Datenfluss werden abgefangen).
  A  Figurentabelle (210, ganzes Buch) je Modell
  B  Sprecherzuordnung (420) je Modell mit GEMEINSAMER Figurentabelle, 2 Kapitel EN
Aufruf: python tools/test_regie_nagelprobe.py A|B [KUERZEL ...]
"""
import json, os, sys, time, threading
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from config import config
from pipeline import usage_log, datenfluss
from pipeline import figuren as F, redetrennung as R, s420_sprecher as S, s210_profil as P

WERK = "the-thief-of-bagdad"
OUT = os.path.join(ROOT, "Claude outputs", "regie_nagelprobe")
MODELLE = {"GEM": "gemini-3.8-flash", "DS": "deepseek-flash",
           "GLM": "or/z-ai/glm-5.3", "KIMI": "or/moonshotai/kimi-k3.1-pro"}
DECKEL_USD = 3.0
config.OPENROUTER_MAX_OUT = 64000   # Kimi schnitt bei 32k ab (Denk- + Ausgabetoken)
_lock = threading.Lock()
KOSTEN = []

def _abfangen(book, row):
    with _lock:
        KOSTEN.append(row)
usage_log._schreiben = _abfangen
datenfluss.vermerken = lambda *a, **k: None

from pipeline import api_layer as _api
_call = _api.call_model
def _call_glm(task, prompt, **kw):              # GLM-5.3: Denken ist Pflicht (OpenRouter 400 bei enabled:false)
    if str(kw.get("modell") or "").startswith("or/z-ai/") and "reasoning" not in kw:
        kw["reasoning"] = {"effort": "low"}
    return _call(task, prompt, **kw)
_api.call_model = _call_glm

def _usd():
    return sum(float(r.get("usd") or 0) for r in KOSTEN)

def kostenstand():
    p = os.path.join(OUT, "kosten_gesamt.json")
    alt = json.load(open(p)) if os.path.exists(p) else {}
    return float(alt.get("usd", 0))

def kosten_sichern(phase, k):
    p = os.path.join(OUT, "kosten_gesamt.json")
    alt = json.load(open(p)) if os.path.exists(p) else {"usd": 0, "laeufe": []}
    alt["usd"] = round(alt["usd"] + _usd(), 5)
    alt["laeufe"].append({"phase": phase, "modell": k, "usd": round(_usd(), 5),
                          "in": sum(int(r.get("in") or 0) for r in KOSTEN),
                          "out": sum(int(r.get("out") or 0) for r in KOSTEN)})
    json.dump(alt, open(p, "w"), indent=1)

def schreibe(name, obj):
    json.dump(obj, open(os.path.join(OUT, name), "w", encoding="utf-8"), ensure_ascii=False, indent=1)

def phase_a(k):
    data = json.load(open(config.work_path(WERK, "200_tagging"), encoding="utf-8"))
    data.get("meta", {}).pop("profile", None)
    text = P._collect_source_text(data, "en")
    usage_log.set_context(WERK, "210")
    t0 = time.time()
    roh, info = F.llm(text, ["de", "en"], WERK, MODELLE[k], data.get("meta", {}).get("title", ""),
                      data.get("meta", {}).get("author", ""))
    tab = F.normalisieren(roh, [])
    schreibe(f"A_figuren_{k}.json", {"modell": MODELLE[k], "sek": round(time.time() - t0, 1),
                                     "usd": round(_usd(), 5), "info": info, "tabelle": tab, "roh": roh})
    print(k, "Figuren:", len(tab["figuren"]), "sprechend:", sum(1 for f in tab["figuren"] if f["spricht"]),
          "usd", round(_usd(), 4), "sek", round(time.time() - t0))

def _content():
    d = json.load(open(config.work_path(WERK, "400_regie"), encoding="utf-8"))
    return d.get("content") or {}, (d.get("production") or {}).get("sprechtext") or {}

def kapitel_wahl():
    content, sprech = _content()
    alt = json.load(open(config.work_path(WERK, "420_sprecher"), encoding="utf-8"))
    kaps = {}
    for t, e in content.items():
        kaps.setdefault(t[:4], []).append((t, e))
    zahl = []
    for kap, alles in kaps.items():
        z = R.kapitel(alles, "en", lambda t, e: (sprech.get(t) or {}).get("en") or e.get("en", ""))
        n = sum(1 for v in z.values() for x in v["seg"] if x["rede"])
        spr = set()
        for t in z:
            r = (alt.get("saetze") or {}).get(t, {}).get("en") or {}
            for x in r.get("seg") or []:
                if x.get("s") and x["s"] != "Erzaehler":
                    spr.add(x["s"])
        zahl.append((kap, n, len(spr)))
    rang_n = sorted(zahl, key=lambda x: -x[1])
    rang_s = sorted(zahl, key=lambda x: -x[2])
    punkte = {k: rang_n.index(next(y for y in rang_n if y[0] == k)) + rang_s.index(next(y for y in rang_s if y[0] == k))
              for k, _, _ in zahl}
    wahl = sorted(zahl, key=lambda x: punkte[x[0]])[:2]
    schreibe("B_kapitelwahl.json", {"alle": zahl, "gewaehlt": wahl})
    return [w[0] for w in wahl]

def phase_b(k, tab_k="GEM"):
    tab = json.load(open(os.path.join(OUT, f"A_figuren_{tab_k}.json"), encoding="utf-8"))["tabelle"]
    content, sprech = _content()
    p = os.path.join(OUT, "B_kapitelwahl.json")
    kaps = json.load(open(p))["gewaehlt"] if os.path.exists(p) else None
    kaps = [x[0] for x in kaps] if kaps else kapitel_wahl()
    usage_log.set_context(WERK, "420", sprache="en")
    rg = {"teil": 40, "modell": MODELLE[k]}
    text = lambda t, e: (sprech.get(t) or {}).get("en") or e.get("en", "")
    erg, t0 = {}, time.time()
    for kap in kaps:
        alles = [(t, e) for t, e in content.items() if t.startswith(kap) and isinstance(e, dict)]
        zerlegt = R.kapitel(alles, "en", text)
        ids = [t for t, e in alles if e.get("type") in S.TYPEN]
        pos = {t: i for i, t in enumerate(ids)}
        d = dict(alles)
        items, vorher = [], None
        for t in ids:
            if t in zerlegt and any(x["rede"] for x in zerlegt[t]["seg"]):
                i = pos[t]
                vor = [x for x in ids[max(0, i - 2):i] if x not in zerlegt and (vorher is None or pos[x] > vorher)]
                items.append({"id": t, "segs": zerlegt[t]["seg"], "ref": "", "vor": [text(x, d[x]) for x in vor]})
                vorher = i
        kontext = lambda tid: [text(x, d[x]) for x in ids[max(0, pos[tid] - S.KONTEXT_DAVOR):pos[tid]]]
        recs, n = S.zuordnen(items, tab, "en", "en", rg, kontext)
        erg[kap] = {"items": len(items), "llm_aufrufe": n, "recs": recs}
        print(k, kap, "Redesaetze", len(items), "beantwortet", len(recs), "usd", round(_usd(), 4))
    schreibe(f"B_sprecher_{k}.json", {"modell": MODELLE[k], "tabelle_von": tab_k, "sek": round(time.time() - t0, 1),
                                      "usd": round(_usd(), 5), "kapitel": erg})

if __name__ == "__main__":
    ph, ks = (sys.argv[1:2] or ["A"])[0].upper(), sys.argv[2:] or list(MODELLE)
    if ph not in ("A", "B") or any(k not in MODELLE for k in ks):
        sys.exit("Aufruf: test_regie_nagelprobe.py A|B [GEM DS GLM KIMI]")
    class _Tee:
        def __init__(s, f): s.f, s.o = f, sys.__stdout__
        def write(s, x): s.o.write(x); s.f.write(x); s.f.flush()
        def flush(s): s.o.flush()
    sys.stdout = _Tee(open(os.path.join(OUT, f"protokoll_{ph}_{'_'.join(ks)}.txt"), "a", encoding="utf-8"))
    for k in ks:
        if kostenstand() >= DECKEL_USD:
            print("Kostendeckel erreicht", kostenstand()); break
        KOSTEN.clear()
        try:
            (phase_a if ph == "A" else phase_b)(k)
        except Exception as ex:
            print(k, "FEHLER", type(ex).__name__, str(ex)[:300])
            schreibe(f"{ph}_fehler_{k}.json", {"fehler": f"{type(ex).__name__}: {ex}"[:2000], "usd": _usd()})
        kosten_sichern(ph, k)
