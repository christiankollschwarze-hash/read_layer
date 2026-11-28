"""Stage 115 – Pruefung „Modernisierung sinnvoll?“ (28.11.2026, CK: Pruefung mit LLM-Probe).

Zwei Teile, Ergebnis in work/115_pruefung.json:
  1. Zaehlung (0 $): altertuemliche Formen je 1000 Woerter (Sprachliste MARKER, en/de/fr), mittlere Satzlaenge,
     Todesjahr des Autors. Daraus Kennwert und Vorschlag modernisieren | original | unsicher.
     Belegstellen = Absaetze mit den meisten Funden (je Drittel des Textes einer), sonst Absaetze aus der Mitte.
  2. LLM-Probe (Cent-Bereich, Task "fassungspruefer"): die Belegstellen gehen an das Modell, Antwort JSON
     {empfehlung, sicherheit, begruendung, beispiele [{alt, neu}]}. Kosten auf Stage 115 (usage_log).
     Wiederverwendet, solange raw.txt gleich bleibt (Hash) und nicht neu angefordert wird; Mock-Lauf -> Platzhalter.
Empfehlung = LLM (wenn da), sonst Zaehlung; „unsicher“ ohne LLM -> keine Empfehlung.
"""
import hashlib
import json
import os
import re

from config import config
from pipeline import api_layer, mock, usage_log
from pipeline.manifest import json_atomar, jetzt

TASK = "fassungspruefer"
NAME = "115_pruefung"
PROBE_ZEICHEN = 700          # je Belegstelle an das LLM
PROBEN = 3
# Schwellen aus Eichung 28.11.2026 (Bestand en/de/fr, Treffer je 1000 Woerter)
RATE_HOCH = 1.0              # ab hier: modernisieren
RATE_NIEDRIG = 0.25          # darunter (und Saetze kurz, nach 1850): original
SATZ_LANG = 32               # mittlere Woerter je Satz
JAHR_ALT = 1850
MIN_WOERTER = 1500           # darunter keine Aussage der Zaehlung (zu wenig Text)

MARKER = {
    "en": [
        ("Anrede thou/thee/ye", r"\b(?:thou|thee|thy|thine|ye)\b"),
        ("alte Verbformen (hath, doth …)", r"\b(?:hath|doth|dost|hast|shalt|wilt|canst|wouldst|couldst|shouldst|saith)\b"),
        ("to-day/to-morrow", r"\bto-(?:day|morrow|night)\b"),
        ("alte Schreibung (shew, connexion …)", r"\b(?:shew|shewn|shewed|shewing|connexion|chuse|untill|phrenzy|ancle|"
                                                r"cotemporary|surprize|compleat|antient|chace|croud|teaze)\b"),
        ("Verkuerzung -'d (lov'd)", r"\b(?!(?:i|you|he|she|it|we|they|who|that|there|what|where|how|why|which|this|"
                                    r"nobody|somebody|everybody)['’]d\b)[a-z]+['’]d\b"),   # nicht: I'd, you'd …
        ("altes Wort (whilst, ere, hither …)", r"\b(?:anon|ere|nay|methinks|perchance|wherefore|hither|thither|whither|"
                                               r"forsooth|betwixt|twixt|oft|['’]tis|['’]twas)\b"),
        ("Ligatur/langes s", "(?-i:[æœſ])"),
    ],
    "de": [
        ("th-Schreibung (Thür, Theil …)", r"\b(?:Th(?:eil|ür|ier|on|al|räne|at|aler|un)\w*|th(?:eil|un|at)\w*)"),
        ("ey-Schreibung (seyn, bey …)", r"\b(?:sey|seyn|seyd|bey|frey|zwey|drey|beyde|beym)\w*\b"),
        ("-niß", r"\b\w+niß\b"),
        ("altes Wort (dieweil, itzt …)", r"\b(?:dieweil|alsbald|itzt|jetzo|sintemal|anitzt|allda|derohalben|selbiger|"
                                         r"selbige|ohnlängst|alldieweil)\b"),
        ("alte Schreibung (giebt, Muth …)", r"\b(?:Classe|Cabinet|Comptoir|Casse|Cultur|Capitel|Medicin|Hülfe|giebt|"
                                            r"gieng|hieng|Brod|Muth|Gemüth|Noth|Rath|Werth|Wirth|blos|bischen|Hülfs\w*)\b"),
        ("langes s", "(?-i:ſ)"),
    ],
    "fr": [
        ("Imparfait -oit (avoit, étoit …)", r"\b(?:avoit|avoient|étoit|étoient|faisoit|disoit|pouvoit|vouloit|alloit|"
                                            r"seroit|auroit|seroient|auroient|savoit|devoit|connoissoit)\b"),
        ("alte Schreibung (connoître, foible …)", r"\b(?:connoître|paroître|foible|françois|anglois|tems|enfans|"
                                                  r"parens|sçavoir)\b"),
        ("altes Wort (icelui, moult …)", r"\b(?:icelui|icelle|moult|oncques|céans|nonobstant)\b"),
        ("langes s", "(?-i:ſ)"),
    ],
}
SPRACHNAME = {"en": "Englisch", "de": "Deutsch", "fr": "Französisch"}


def pfad(werk):
    return config.work_path(werk, NAME)


def lesen(werk):
    try:
        with open(pfad(werk), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _text(ordner):
    p = os.path.join(ordner, "raw.txt")
    if not os.path.exists(p):
        return None, None
    with open(p, "rb") as f:
        roh = f.read()
    t = roh.decode("utf-8", errors="replace").replace("\r\r\n", "\n").replace("\r\n", "\n").replace("\r", "\n")
    return t, hashlib.md5(roh).hexdigest()[:20]


def _absaetze(t):
    a = [" ".join(x.split()) for x in t.split("\n\n") if len(x.strip()) > 120]
    if len(a) >= 6:
        return a
    zl = [x.strip() for x in t.split("\n") if x.strip()]            # Leerzeile nach jeder Zeile: Bloecke zu 8 Zeilen
    return [" ".join(zl[i:i + 8]) for i in range(0, len(zl), 8)]


def zaehlen(t, lg, todesjahr=None):
    """Zaehlung ohne LLM -> dict (rate, funde je Merkmal, satzlaenge, vorschlag, grund, belege)."""
    regeln = MARKER.get(lg) or []
    fl = 0 if lg == "de" else re.I
    woerter = len(t.split())
    funde, gesamt = [], 0
    for name, rx in regeln:
        treffer = re.findall(rx, t, fl)
        if treffer:
            beisp = []
            for x in treffer:
                if x not in beisp:
                    beisp.append(x)
            funde.append({"merkmal": name, "anzahl": len(treffer), "beispiele": beisp[:5]})
            gesamt += len(treffer)
    saetze = [x for x in re.split(r"(?<=[.!?])\s+", t) if len(x.split()) > 2]
    satz = round(woerter / max(1, len(saetze)), 1)
    rate = round(gesamt / max(1, woerter) * 1000, 2)
    alt = bool(todesjahr) and todesjahr < JAHR_ALT
    if not regeln:
        vorschlag, grund = "unsicher", f"keine Merkmalliste für {lg}"
    elif woerter < MIN_WOERTER:
        vorschlag, grund = "unsicher", f"zu wenig Text für die Zählung ({woerter} Wörter)"
    elif rate >= RATE_HOCH:
        vorschlag, grund = "modernisieren", f"{rate} altertümliche Formen je 1000 Wörter (ab {RATE_HOCH} empfohlen)"
    elif rate < RATE_NIEDRIG and satz < SATZ_LANG and not alt:
        vorschlag, grund = "original", f"kaum altertümliche Formen ({rate} je 1000 Wörter), Sätze im Mittel {satz} Wörter"
    else:
        vorschlag = "unsicher"
        grund = (f"{rate} altertümliche Formen je 1000 Wörter, Sätze im Mittel {satz} Wörter"
                 + (f", Autor gest. {todesjahr}" if todesjahr else ""))
    # Belegstellen: je Drittel der Absatz mit den meisten Funden
    abs_ = _absaetze(t)
    rx_all = re.compile("|".join(f"(?:{r})" for _n, r in regeln), fl) if regeln else None
    belege = []
    if abs_:
        n = len(abs_)
        for d in range(PROBEN):
            teil = list(range(d * n // PROBEN, max(d * n // PROBEN + 1, (d + 1) * n // PROBEN)))
            teil = [i for i in teil if i < n]
            if not teil:
                continue
            bester = max(teil, key=lambda i: (len(rx_all.findall(abs_[i])) if rx_all else 0, -abs(i - teil[len(teil) // 2])))
            belege.append({"absatz": bester + 1, "text": abs_[bester][:PROBE_ZEICHEN],
                           "funde": len(rx_all.findall(abs_[bester])) if rx_all else 0})
    return {"woerter": woerter, "rate": rate, "satzlaenge": satz, "todesjahr": todesjahr, "funde": funde,
            "vorschlag": vorschlag, "grund": grund, "belege": belege}


def _prompt(lg, belege):
    proben = "\n\n".join(f"[{i}] {b['text']}" for i, b in enumerate(belege, 1))
    return (f"You assess whether a public-domain {SPRACHNAME.get(lg, lg)} text should get a GENTLE modernisation for "
            f"today's readers (outdated spelling, words and grammar only; content, style, tone and names stay). "
            f"Recommend 'modernisieren' only if a typical modern reader would stumble noticeably; otherwise 'original'.\n\n"
            f"Samples:\n{proben}\n\n"
            "Answer ONLY with JSON: {\"empfehlung\": \"modernisieren\" | \"original\", \"sicherheit\": 0-100, "
            "\"begruendung\": \"1-2 sentences in GERMAN for an editor\", "
            "\"beispiele\": [{\"alt\": \"word or phrase from the samples\", \"neu\": \"modern form\"}] (max 3, empty if original)}")


def llm_probe(werk, lg, belege):
    """-> dict (empfehlung, sicherheit, begruendung, beispiele, modus) oder {'fehler': ...}."""
    if not belege:
        return {"fehler": "keine Textprobe (raw.txt fehlt oder ist leer)"}
    if mock.aktiv():
        return {"empfehlung": None, "sicherheit": 0, "begruendung": "[MOCK:115] keine echte Probe im Mock-Lauf",
                "beispiele": [], "modus": "mock"}
    config.MODELS.setdefault(TASK, config.MODELS.get("modernizer") or config.MODELS.get("translator", "deepseek-flash"))
    usage_log.set_context(werk, "115")
    try:
        raw = api_layer.call_model(TASK, _prompt(lg, belege), temperature=0.1, max_tokens=600)
        d = api_layer.parse_json(raw)
    except Exception as e:                                       # Probe darf 115 nie abbrechen
        return {"fehler": f"LLM-Probe fehlgeschlagen: {type(e).__name__}: {e}"}
    emp = d.get("empfehlung")
    if emp not in ("modernisieren", "original"):
        return {"fehler": f"LLM-Probe: unerwartete Antwort {str(raw)[:200]!r}"}
    try:
        sich = max(0, min(100, int(d.get("sicherheit") or 0)))
    except (TypeError, ValueError):
        sich = 0
    bsp = [{"alt": str(x.get("alt", ""))[:80], "neu": str(x.get("neu", ""))[:80]}
           for x in (d.get("beispiele") or []) if isinstance(x, dict) and x.get("alt")][:3]
    return {"empfehlung": emp, "sicherheit": sich, "begruendung": str(d.get("begruendung") or "")[:400],
            "beispiele": bsp, "modus": "live", "modell": config.MODELS.get(TASK)}


def _todesjahr(werk, b):
    for k in ("todesjahr", "autor_todesjahr"):
        v = b.roh.get(k)
        if isinstance(v, int):
            return v
    try:
        a = config.author_of(werk)
        if a and not a.startswith("user:"):
            with open(os.path.join(config.author_dir(a), "author.json"), encoding="utf-8") as f:
                v = json.load(f).get("todesjahr")
            return v if isinstance(v, int) else None
    except Exception:
        pass
    return None


def pruefen(werk, b, probe=True, neu=False):
    """Pruefung ausfuehren/wiederverwenden, speichern -> Ergebnis-dict (oder None ohne raw.txt)."""
    ordner = bestellung_ordner(werk)
    t, h = _text(ordner)
    if t is None:
        return None
    lg = b.quellsprache
    z = zaehlen(t, lg, _todesjahr(werk, b))
    alt = lesen(werk)
    llm = None
    if probe:
        frisch = alt.get("raw_hash") == h and isinstance(alt.get("llm"), dict) and not alt["llm"].get("fehler")
        if frisch and not neu and (alt["llm"].get("modus") == "live" or mock.aktiv()):
            llm = alt["llm"]
        else:
            llm = llm_probe(werk, lg, z["belege"])
            llm["wann"] = jetzt()
    elif isinstance(alt.get("llm"), dict) and alt.get("raw_hash") == h:
        llm = alt["llm"]
    if llm and llm.get("empfehlung"):
        emp, quelle = llm["empfehlung"], "llm"
    elif z["vorschlag"] in ("modernisieren", "original"):
        emp, quelle = z["vorschlag"], "zaehlung"
    else:
        emp, quelle = None, None
    e = {"raw_hash": h, "sprache": lg, "zaehlung": z, "llm": llm, "empfehlung": emp, "quelle": quelle, "wann": jetzt()}
    json_atomar(pfad(werk), e, indent=1)
    return e


def bestellung_ordner(werk):
    from pipeline import bestellung
    return bestellung.werkordner(werk)
