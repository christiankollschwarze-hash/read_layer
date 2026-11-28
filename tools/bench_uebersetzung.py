"""Benchmark Uebersetzung (28.11.2026): gleiches Kapitel, gleicher Prompt, gleiche Stueckelung, mehrere Modelle.
Misst Token (inkl. Denk-Token), Kosten (config.PREISE), Dauer, Vollstaendigkeit (Zeilen 1:1) und schreibt eine
Gegenueberstellung (Markdown) nach Claude outputs/bench_uebersetzung/. Schreibt NICHT in work/ (kein Pipeline-Lauf).

Aufruf: py -3.11 tools/bench_uebersetzung.py [MODELL[:effort] ...] [--buch PFAD] [--kapitel c002] [--stueck 20]
  Standard: deepseek-flash  mistral-large-4:low   (effort nur fuer Mistral-Denkmodelle: low|medium|high)
  "mistral/<id>" = Fremdmodell ueber die Mistral-API, z. B. mistral/deepseek-v4-1-flash-1017
"""
import argparse
import json
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from config import config  # noqa: E402

PARALLEL = {"mistral": 3, "deepseek": 8}       # Mistral-Konto: niedriges Ratenlimit (26.11.: 15 Anfragen/min)


def lade(buch, kap):
    d = json.loads((buch / "work/310_uebersetzung.json").read_text(encoding="utf-8"))
    c, prof = d["content"], d["meta"].get("profile", {}).get("style", {})
    ids = [k for k, v in c.items() if k.startswith(kap) and v.get("type") != "p" and v.get("en", "").strip()]
    return c, prof, ids


def system(prof):
    return ("You are a literary translator (English to German) for a published audiobook edition. "
            f"Tone: {prof.get('tone', '')}. Register: {prof.get('register', '')}. Setting: {prof.get('setting', '')}. "
            "Translate faithfully and idiomatically into modern, elegant German; keep names. Use German quotation marks „…“. "
            "Input lines look like [n] English sentence. Translate each line separately so the numbers stay aligned 1:1, "
            "and keep everything belonging to that line (including speech tags). "
            "Reply ONLY with the lines in the form [n] German sentence, nothing else.")


def aufruf(modell, effort, prompt, n_zeilen):
    t0 = time.time()
    mx = 300 * n_zeilen + 4000
    ueber_mistral = modell.startswith(("mistral-", "mistral/"))   # "mistral/<id>": Fremdmodell bei Mistral (EU)
    if ueber_mistral:
        body = {"model": modell.split("/", 1)[-1], "messages": [{"role": "user", "content": prompt}], "temperature": 0.3, "max_tokens": mx}
        if effort:
            body["reasoning_effort"] = effort
        url, key = "https://api.mistral.ai/v1/chat/completions", config.MISTRAL_API_KEY
    else:
        body = {"model": modell, "messages": [{"role": "user", "content": prompt}], "temperature": 0.3, "max_tokens": mx,
                "thinking": {"type": "disabled"}}
        url, key = "https://api.deepseek.com/v1/chat/completions", config.DEEPSEEK_API_KEY
    for versuch in range(6):
        r = requests.post(url, headers={"Authorization": f"Bearer {key}"}, json=body, timeout=600)
        if r.status_code == 429 or r.status_code >= 500:
            time.sleep(5 * (versuch + 1))
            continue
        r.raise_for_status()
        break
    js = r.json()
    c = js["choices"][0]["message"]["content"]
    if isinstance(c, list):
        c = "".join(b.get("text", "") for b in c if isinstance(b, dict) and b.get("type") == "text")
    u = js.get("usage") or {}
    denk = (u.get("completion_tokens_details") or {}).get("reasoning_tokens", 0) or 0
    cache = (u.get("prompt_tokens_details") or {}).get("cached_tokens", 0) or u.get("prompt_cache_hit_tokens", 0) or 0
    return c or "", {"in": u.get("prompt_tokens", 0), "cache": cache, "out": u.get("completion_tokens", 0),
                     "denk": denk, "s": time.time() - t0, "ende": js["choices"][0].get("finish_reason")}


def kosten(modell, t):
    p = config.PREISE.get(modell) or config.PREISE.get(modell.split("/", 1)[-1]) or {}
    return ((t["in"] - t["cache"]) * p.get("in", 0) + t["cache"] * p.get("cache", p.get("in", 0))
            + t["out"] * p.get("out", 0)) / 1e6


def lauf(modell, effort, c, prof, ids, stueck):
    gruppen = [ids[i:i + stueck] for i in range(0, len(ids), stueck)]
    sysp = system(prof)

    def job(g):
        prompt = sysp + "\n\n" + "\n".join(f"[{j}] {c[k]['en']}" for j, k in enumerate(g, 1))
        txt, t = aufruf(modell, effort, prompt, len(g))
        aus = {int(m.group(1)): m.group(2).strip() for m in re.finditer(r"^\[(\d+)\]\s*(.+)$", txt, re.M)}
        return {k: aus.get(j) for j, k in enumerate(g, 1)}, t
    t0 = time.time()
    with ThreadPoolExecutor(PARALLEL["mistral" if modell.startswith(("mistral-", "mistral/")) else "deepseek"]) as ex:
        erg = list(ex.map(job, gruppen))
    de, sum_t = {}, {"in": 0, "cache": 0, "out": 0, "denk": 0}
    enden = []
    for d, t in erg:
        de.update(d)
        for k in sum_t:
            sum_t[k] += t[k]
        enden.append(t["ende"])
    return de, sum_t, time.time() - t0, enden


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("modelle", nargs="*", default=["deepseek-flash", "mistral-large-4:low"])
    ap.add_argument("--buch", default=str(ROOT / "authors/doyle-ac/books/the-hound-of-the-baskervilles"))
    ap.add_argument("--kapitel", default="c002")
    ap.add_argument("--stueck", type=int, default=20)
    a = ap.parse_args()
    buch = Path(a.buch)
    c, prof, ids = lade(buch, a.kapitel)
    woerter = sum(len(c[k]["en"].split()) for k in ids)
    ergebnisse = []
    for m in a.modelle:
        modell, _, effort = m.partition(":")
        de, t, dauer, enden = lauf(modell, effort or None, c, prof, ids, a.stueck)
        fehlt = [k for k in ids if not de.get(k)]
        usd = kosten(modell, t)
        ergebnisse.append({"modell": m, "de": de, "t": t, "usd": usd, "dauer": dauer, "fehlt": fehlt, "enden": enden})
        print(f"{m:24} Saetze {len(ids) - len(fehlt)}/{len(ids)}  in {t['in']}  out {t['out']} (davon Denken {t['denk']})"
              f"  {usd:.4f} $  je 10.000 Woerter {usd / woerter * 10000:.4f} $  {dauer:.0f} s  Abbruch {enden.count('length')}")
    out = ROOT / "Claude outputs" / "bench_uebersetzung"
    out.mkdir(parents=True, exist_ok=True)
    name = f"{buch.name}_{a.kapitel}_{time.strftime('%Y%m%d_%H%M')}"
    md = [f"# Benchmark Übersetzung – {buch.name} {a.kapitel} ({len(ids)} Sätze, {woerter} Wörter)\n",
          "| Modell | Sätze | Token in | Token out | davon Denken | Kosten $ | je 10.000 Wörter $ | Dauer s |",
          "|---|---|---|---|---|---|---|---|"]
    for e in ergebnisse:
        t = e["t"]
        md.append(f"| {e['modell']} | {len(ids) - len(e['fehlt'])}/{len(ids)} | {t['in']} | {t['out']} | {t['denk']} | "
                  f"{e['usd']:.4f} | {e['usd'] / woerter * 10000:.4f} | {e['dauer']:.0f} |")
    md += ["", "| ID | EN | " + " | ".join(e["modell"] for e in ergebnisse) + " |", "|---" * (2 + len(ergebnisse)) + "|"]
    for k in ids:
        md.append(f"| {k} | {c[k]['en']} | " + " | ".join((e["de"].get(k) or "–").replace("|", "/") for e in ergebnisse) + " |")
    (out / f"{name}.md").write_text("\n".join(md), encoding="utf-8")
    print("Bericht:", (out / f"{name}.md").relative_to(ROOT))


if __name__ == "__main__":
    main()
