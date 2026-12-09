"""Test 09.12.2026: Figuren-Identitaet ueber das ganze Buch (Aliasse, Titel, Gast-Figuren).
Aufruf: python3 tools/figuren_identitaet_test.py <werk_pfad> <kurz> <modell> [<modell> ...]
Modelle als OpenRouter-IDs. Ergebnis: tools/_identitaet_test/<kurz>__<modell>.json"""
import json, os, sys, time, urllib.request, concurrent.futures as cf
BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
def key():
    for z in open(os.path.join(BASE, ".env"), encoding="utf-8"):
        if z.strip().startswith(("OPEN_ROUTER_API_KEY=", "OPENROUTER_API_KEY=")):
            return z.split("=", 1)[1].strip().strip('"')
PROMPT = """Du bist Dramaturg fuer ein Hoerspiel. Lies das GANZE Buch unten und erstelle die Figurentabelle.
Ziel: Jede sprechende Person genau EINMAL, mit allen Namen, unter denen der Text sie nennt oder anredet.
Regeln:
- Spitznamen, Beinamen, Titel und Anreden ("der Kalif", "der Prinz", "der Alte", "Vater") als Aliasse der Person, die im jeweiligen Kontext gemeint ist.
- Gleiche Vornamen verschiedener Personen ausdruecklich trennen und im Feld "verwechslung" nennen.
- Personen, die nur erwaehnt werden und nie selbst sprechen (z. B. historische Namen in einer Anekdote), mit "spricht": false.
- Keine Person doppelt anlegen. Wenn ein Alias mehrdeutig ist, im Feld "mehrdeutig" vermerken, wer jeweils gemeint sein kann.
Antworte NUR mit JSON:
{"figuren":[{"name":"kanonischer Name","aliase":["..."],"geschlecht":"m|w|n","rolle":"kurz","beziehungen":["Vater von X"],
"spricht":true,"verwechslung":["..."],"beleg":"kurzes Zitat, das den Alias stuetzt"}],
"mehrdeutig":[{"alias":"...","kandidaten":["..."],"regel":"woran man es erkennt"}]}

BUCH:
"""
def lauf(text, modell, ziel):
    body = {"model": modell, "messages": [{"role": "user", "content": PROMPT + text}],
            "response_format": {"type": "json_object"}, "max_tokens": 48000, "temperature": 0.2, "reasoning": {"max_tokens": 12000}}
    rq = urllib.request.Request("https://openrouter.ai/api/v1/chat/completions", data=json.dumps(body).encode(),
                                headers={"Authorization": "Bearer " + key(), "Content-Type": "application/json"})
    t0 = time.time()
    try:
        r = json.load(urllib.request.urlopen(rq, timeout=900))
        out = r["choices"][0]["message"]["content"]
        try:
            daten = json.loads(out[out.find("{"):out.rfind("}") + 1])
        except Exception:
            daten = {"_roh": out}
        u = r.get("usage", {})
        res = {"modell": modell, "sekunden": round(time.time() - t0), "usage": u, "kosten_usd": u.get("cost"), "daten": daten}
    except Exception as e:
        res = {"modell": modell, "fehler": repr(e)[:500], "sekunden": round(time.time() - t0)}
    json.dump(res, open(ziel, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("fertig", ziel, res.get("sekunden"), res.get("fehler", ""), flush=True)
if __name__ == "__main__":
    werk, kurz, modelle = sys.argv[1], sys.argv[2], sys.argv[3:]
    p = os.path.join(werk, "raw_modernized.txt")
    if not os.path.exists(p): p = os.path.join(werk, "raw.txt")
    text = open(p, encoding="utf-8").read()
    with cf.ThreadPoolExecutor(len(modelle)) as ex:
        for m in modelle:
            ex.submit(lauf, text, m, os.path.join(BASE, "tools", "_identitaet_test", f"{kurz}__{m.replace('/', '_')}.json"))
