"""Charakterprofil je Figur (CK 13.12.2026): Figuren unterscheiden sich nicht nur in der Tonhoehe.

  farbe        bis zu 2 Klangfarben -> Teil der Stimme, geht in den Qwen-Entwurf (410 Stimmen-Lauf)
  sprechweise  1 Wert               -> Fish-Grundhaltung (410 -> 430), ohne neuen Entwurf aenderbar
  auftreten    1 Wert               -> Fish-Grundhaltung

Quelle: Steckbrief (casting.json steckbriefe.figuren[].charakter, LLM aus dem Buch), von Hand je Figur und Feld
ueberschreibbar (book.json casting_regler.charakter). Ohne Profil bleibt alles wie vorher: freigegebene Castings behalten
ihre Grundhaltung und damit ihren Freigabe-Hash.
"""
import json
import os
import re

from config import config
from pipeline import manifest
from pipeline import voice_registry as vr

FELDER = ("farbe", "sprechweise", "auftreten")
FARBE = {k: v for k, v in vr._EN_KLANG.items() if k != "piepsig"}          # piepsig: Regel CK 13.12.2026
FARBE_DE = {"kuehl": "kalt", "verraucht": "rauchig", "bruechig": "brüchig", "kraeftig": "kräftig", "duenn": "dünn"}
SPRECHWEISE = {                     # key: (deutsch, Grundhaltung EN, sagt schon etwas ueber das Tempo)
    "fliessend": ("fließend", "smooth flowing speech", False),
    "staccato": ("abgehackt, staccato", "clipped staccato speech", False),
    "stockend": ("stockend", "halting speech with small pauses", False),
    "getragen": ("getragen", "measured stately speech", True),
    "beilaeufig": ("beiläufig", "casual offhand speech", False),
    "hastig": ("hastig", "rushed breathless speech", True),
    "stotternd": ("stotternd (sparsam)", "an occasional slight stammer", False)}
AUFTRETEN = {
    "herrisch": ("herrisch", "domineering"), "schuechtern": ("schüchtern", "shy"),
    "selbstsicher": ("selbstsicher", "self-assured"), "unterwuerfig": ("unterwürfig", "fawning"),
    "herablassend": ("herablassend", "condescending"), "warmherzig": ("warmherzig", "warm-hearted"),
    "abweisend": ("abweisend", "cold and dismissive"), "verschlagen": ("verschlagen", "sly"),
    "feierlich": ("feierlich", "solemn"), "unbekuemmert": ("unbekümmert", "carefree"),
    "nervoes": ("nervös", "high-strung"), "muerrisch": ("mürrisch", "grumpy")}


def werte():
    """Auswahl fuer den Monitor: {feld: [[key, deutsch]]}."""
    return {"farbe": [[k, FARBE_DE.get(k, k)] for k in FARBE],
            "sprechweise": [[k, v[0]] for k, v in SPRECHWEISE.items()],
            "auftreten": [[k, v[0]] for k, v in AUFTRETEN.items()]}


def normalisieren(c):
    """Nur bekannte Werte, nur gesetzte Felder."""
    c = c if isinstance(c, dict) else {}
    f = c.get("farbe")
    out = {"farbe": vr._norm_liste([f] if isinstance(f, str) else f, FARBE)[:2],
           "sprechweise": vr._norm_wert(str(c.get("sprechweise") or ""), SPRECHWEISE, ""),
           "auftreten": vr._norm_wert(str(c.get("auftreten") or ""), AUFTRETEN, "")}
    return {k: v for k, v in out.items() if v}


def lesen(text):
    """CLI/Monitor 'farbe:rau,kuehl|sprechweise:staccato|auftreten:herrisch' -> Vorgabe; '' = automatisch."""
    out = {}
    for teil in filter(None, (t.strip() for t in str(text or "").split("|"))):
        k, _, w = teil.partition(":")
        if k not in FELDER:
            raise ValueError(f"Charakterprofil: Feld {k!r} unbekannt ({', '.join(FELDER)})")
        out[k] = [x for x in w.split(",") if x] if k == "farbe" else w
    gut = normalisieren(out)
    for k, w in out.items():
        if gut.get(k) != w:
            raise ValueError(f"Charakterprofil: {k} = {w!r} ungueltig" + (" (hoechstens 2 Farben)" if k == "farbe" else ""))
    return gut


def von(crg, figur, steckbrief):
    """Wirksames Profil: Vorgabe von Hand je Feld vor Steckbrief. 'hand' nennt die Felder von Hand. {} = keins."""
    hand = normalisieren(((crg or {}).get("charakter") or {}).get(figur))
    c = {**normalisieren((steckbrief or {}).get("charakter")), **hand}
    return dict(c, hand=sorted(hand)) if c else {}


_FARBWORT = "|".join(sorted({re.escape(w) for w in list(FARBE.values()) + ["raspy", "gravelly", "harsh", "cold", "soft",
                                                                         "hard", "husky", "scratchy", "grating", "rich"]},
                            key=len, reverse=True))
_FARBE_WEG = re.compile(rf"\b(?:(?:very|slightly|somewhat|rather|gently)\s+)?(?:{_FARBWORT})"
                        rf"(?=(?:,\s*|\s+)(?:and\s+)?(?:[\w-]+(?:,\s*|\s+)(?:and\s+)?){{0,5}}(?:voice|timbre|tone|edge))\b,?\s*", re.I)


def ohne_farbe(text):
    """Klangwoerter aus der Beschreibung nehmen, wenn die Farbe von Hand gesetzt ist (sonst widerspricht sich der Prompt)."""
    t = re.sub(r"\b([Aa]n?) and ", r"\1 ", _FARBE_WEG.sub("", text or ""))
    t = re.sub(r"\b([Aa])n (?=[b-df-hj-np-tv-z])", r"\1 ", t)
    return " ".join(re.sub(r"\b([Aa]) (?=[aeiou])", r"\1n ", t).split())


def farb_satz(c):
    f = [FARBE[k] for k in (c or {}).get("farbe") or []]
    return f"Defining timbre, clearly audible in every sentence but never exaggerated: {' and '.join(f)}." if f else ""


def haltung(c, merkmale, temperament, tempo, alter):
    """Teile der Fish-Grundhaltung: Auftreten, Sprechweise, dann Steckbrief. Keine Tonhoehe und kein 'childlike' –
    beides steckt in der Stimme und zieht Fish sonst ins Piepsige. None = kein Profil dafuer."""
    if not c or not (c.get("auftreten") or c.get("sprechweise")):
        return None
    m, sw = merkmale or {}, SPRECHWEISE.get(c.get("sprechweise"))
    out = [AUFTRETEN[c["auftreten"]][1]] if c.get("auftreten") else []
    out += [sw[1]] if sw else []
    if "auftreten" not in (c.get("hand") or []):                # von Hand: Temperament koennte widersprechen
        n = [temperament[k] for k in vr._norm_liste(m.get("temperament"), temperament)]
        out += [x for x in n if x not in out][:2 if c.get("auftreten") else 3]
    if not (sw and sw[2]) and tempo.get(m.get("tempo")):
        out.append(tempo[m["tempo"]])
    if m.get("alter") != "kind" and alter.get(m.get("alter")):
        out.append(alter[m["alter"]])
    return out


def unterschiede(a, b):
    """In wie vielen der drei Eigenschaften unterscheiden sich zwei Profile?"""
    return (not set(a.get("farbe") or []) & set(b.get("farbe") or [])) \
        + sum(a.get(k) != b.get(k) for k in ("sprechweise", "auftreten"))


def aehnlich(profile, kapitel):
    """{figur: [figuren]}: gemeinsames Kapitel und weniger als zwei Unterschiede. Nur Hinweis, nie Sperre."""
    out = {}
    fs = [f for f, c in profile.items() if c]
    for i, f in enumerate(fs):
        for g in fs[i + 1:]:
            if set(kapitel.get(f) or []) & set(kapitel.get(g) or []) and unterschiede(profile[f], profile[g]) < 2:
                out.setdefault(f, []).append(g)
                out.setdefault(g, []).append(f)
    return out


SCHEMA_PROMPT = """{
  "farbe": [1-2 of: %s],
  "sprechweise": "one of: %s",
  "auftreten": "one of: %s"
}""" % (" | ".join(FARBE), " | ".join(SPRECHWEISE), " | ".join(AUFTRETEN))
REGELN_PROMPT = """- charakter: timbre (farbe), manner of speaking (sprechweise) and bearing (auftreten) that define the character through the
  whole book, not one scene. Base it on how the text lets the character speak and how it describes the voice.
- Characters who appear in the same chapter must differ in at least two of the three charakter fields.
- "stotternd" ONLY if the text itself shows the character stammering. Avoid caricature."""


def vorschlagen(werk, figuren, steckbriefe, kapitel, modell=None):
    """LLM: Profile fuer Figuren mit Steckbrief, aber ohne Profil. -> {figur: charakter} (Cent-Betrag)."""
    from pipeline import api_layer, usage_log
    p = config.work_path(werk, "400_regie")
    inhalt = {}
    if os.path.exists(p):
        with open(p, encoding="utf-8") as f:
            inhalt = json.load(f).get("content") or {}
    liste = []
    for n in figuren:
        s = steckbriefe[n]
        zitate = [str(next((e[k] for k in ("en", "de") if e.get(k)), ""))[:300]
                  for e in (inhalt.get(t) or {} for t in s.get("beispiel_tag_ids") or [])]
        liste.append({"name": n, "chapters": list(kapitel.get(n) or [])[:40], "traits": s.get("merkmale"),
                      "quirks": s.get("auffaelligkeiten"), "attitude": s.get("haltung"),
                      "voice": s.get("stimm_beschreibung_en"), "lines": [z for z in zitate if z]})
    prompt = f"""You are the casting director for a multi-voice audiobook. Give every character a short voice character profile.
Return ONLY this JSON: {{"figuren": {{"<exact name>": <charakter>}}}}

<charakter> = {SCHEMA_PROMPT}

Rules:
- Use ONLY the listed values (German words as given). Cover every character of the list, use the names exactly.
{REGELN_PROMPT}

CHARACTERS:
{json.dumps(liste, ensure_ascii=False, indent=1)}"""
    alt = config.MODELS.get("caster")
    if modell:
        config.MODELS["caster"] = modell
    usage_log.set_context(werk, "410")
    try:
        roh = api_layer.parse_json(api_layer.call_model("caster", prompt, temperature=0.2, max_tokens=4000))
    finally:
        config.MODELS["caster"] = alt
    je = roh.get("figuren") if isinstance(roh, dict) else None
    if not isinstance(je, dict):
        raise ValueError("Antwort ohne Profile")
    return {n: c for n in figuren if len(c := normalisieren(je.get(n))) == len(FELDER)}


def ergaenzen(werk, neu, figuren):
    """Profile in casting.json eintragen (nur Steckbriefe, Besetzung unveraendert). neu {figur: charakter}; figuren = alle
    Figuren des Werks, damit die Zuordnung dieselbe ist wie im Casting."""
    from pipeline import s410_casting as s410
    c = s410.laden(werk)
    je, _fremd, _ohne = s410._abgleich(c["steckbriefe"], list(figuren))
    for e in c["steckbriefe"].get("figuren") or []:
        for n, p in neu.items():
            if dict(e, name=n) == je.get(n):
                e["charakter"] = p
                break
    manifest.json_atomar(s410.casting_pfad(werk), c, indent=1)
