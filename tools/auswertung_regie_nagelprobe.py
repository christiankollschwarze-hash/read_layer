"""Auswertung Phase B der Regie-Nagelprobe -> strittig.md (CK entscheidet) + B_vergleich.json."""
import json, os, sys, random, itertools
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from config import config
OUT = os.path.join(ROOT, "Claude outputs", "regie_nagelprobe")
WERK = "the-thief-of-bagdad"
ks = [k for k in ["GEM", "DS", "GLM", "KIMI"] if os.path.exists(os.path.join(OUT, f"B_sprecher_{k}.json"))]
tab = json.load(open(os.path.join(OUT, "A_figuren_GEM.json"), encoding="utf-8"))["tabelle"]
name = {f["id"]: f["name"] for f in tab["figuren"]}
name["ERZ"] = "Erzähler"
reg = json.load(open(config.work_path(WERK, "400_regie"), encoding="utf-8"))
content, sprech = reg.get("content") or {}, (reg.get("production") or {}).get("sprechtext") or {}
txt = lambda t: (sprech.get(t) or {}).get("en") or (content.get(t) or {}).get("en", "")
ids = list(content)
pos = {t: i for i, t in enumerate(ids)}
D, META = {}, {}
for k in ks:
    d = json.load(open(os.path.join(OUT, f"B_sprecher_{k}.json"), encoding="utf-8"))
    META[k] = {"usd": d["usd"], "sek": d["sek"]}
    D[k] = {}
    for v in d["kapitel"].values():
        for t, r in v["recs"].items():
            segs = [x for x in r["seg"] if not (x["s"] == "Erzaehler" and "p" not in x)]
            for j, x in enumerate(segs):
                D[k][(t, j)] = {"f": x.get("f") or "ERZ", "t": x["t"], "u": bool(x.get("u")), "q": r.get("q")}
keys = sorted(set.intersection(*[set(D[k]) for k in ks]), key=lambda x: (pos.get(x[0], 0), x[1]))
strittig = [x for x in keys if len({D[k][x]["f"] for k in ks}) > 1]
einig = [x for x in keys if x not in strittig]
random.seed(12)
probe = random.sample(einig, min(20, len(einig)))

def block(x, nr, art):
    t, j = x
    vor = [v for v in (txt(ids[i]) for i in range(max(0, pos[t] - 6), pos[t])) if v.strip()][-5:]
    seg = D[ks[0]][x]["t"]
    z = [f"### {nr}. {t} · Rede {j + 1} ({art})", ""]
    for v in vor:
        z.append(f"> {v[:400]}")
    z.append(f"> **{txt(t)[:600]}**")
    z += ["", f"Rede: „{seg.strip()[:300]}“", ""]
    opts = {}
    for k in ks:
        opts.setdefault(D[k][x]["f"], []).append(k + ("?" if D[k][x]["u"] else ""))
    buchst = "ABCDEFGH"
    for i, (f, wer) in enumerate(opts.items()):
        z.append(f"- [ ] {buchst[i]}: {name.get(f, f)}")
    z.append("- [ ] keiner davon: ____________")
    z.append("")
    return z, {buchst[i]: {"figur": f, "modelle": w} for i, (f, w) in enumerate(opts.items())}

md = ["# Regie-Nagelprobe – strittige Sprecher (Dieb von Bagdad, Kap. 8+9, EN)", "",
      f"Modelle: {', '.join(ks)} · Redesegmente gesamt: {len(keys)} · strittig: {len(strittig)} · Stichprobe „einig“: {len(probe)}",
      "", "Bitte je Fall den richtigen Sprecher ankreuzen ([x]). Modellnamen stehen bewusst nicht dabei.", ""]
schluessel = {}
for n, x in enumerate(strittig, 1):
    z, s = block(x, n, "strittig"); md += z; schluessel[f"{x[0]}#{x[1]}"] = s
md += ["---", "## Stichprobe: alle Modelle einig (bitte kurz prüfen)", ""]
for n, x in enumerate(probe, 1):
    z, s = block(x, n, "einig"); md += z; schluessel[f"{x[0]}#{x[1]}"] = s
open(os.path.join(OUT, "strittig.md"), "w", encoding="utf-8").write("\n".join(md))
json.dump({"modelle": ks, "meta": META, "schluessel": schluessel,
           "paarweise": {f"{a}-{b}": round(sum(1 for x in keys if D[a][x]["f"] == D[b][x]["f"]) / len(keys), 4)
                         for a, b in itertools.combinations(ks, 2)},
           "unsicher": {k: sum(1 for x in keys if D[k][x]["u"]) for k in ks}},
          open(os.path.join(OUT, "B_vergleich.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
print(len(keys), "Segmente,", len(strittig), "strittig")
