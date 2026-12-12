"""Figurentabelle mit Aliassen und Anzeigenamen (AP Figuren-Lektorat, 09.12.2026).

Anlass: Namensvarianten fuehrten zu falschen Stimmen (Thief of Bagdad: "Bird-of-Evil" = Hassan el-Toork;
"der Kalif" = Shirzad; Haroun el-Rashid nur erwaehnt; Monte Cristo 1-1: Vater Dantes fehlte). 210 erstellt die
Tabelle jetzt ueber das GANZE Buch in einem Aufruf; 420 waehlt Sprecher nur noch daraus (per id).

Ablage
  work/210_figuren.json       Rohtabelle aus 210 (LLM, normalisiert, stabile ids) – Neulauf ueberschreibt
  work/210_figuren_fest.json  Eingriffe des Menschen (Lektorat-Monitor, CLI) – Neulauf ueberschreibt NIE
                              {anzeige {id {lg {name, wer, wann}}}, zusammen {id_weg: id_ziel},
                               neu [{id, name, aliase, geschlecht, spricht}], aliase {id {plus, minus}},
                               spricht {id: bool}, protokoll [...]}
  reihen/<reihe>/reihe_profil.json  "figuren_tabelle": wirksame Tabelle (Folgeteile erben ids, Aliasse, Anzeige)

Figur: {id, name, aliase[], geschlecht m|w|n, rolle, beziehungen[], spricht, verwechslung[], beleg,
        anzeige_vorschlag {lg}, anzeige {lg: name} (wirksam), anzeige_quelle {lg: fest|vorschlag|name}}
Anzeige: hart gesetzt (fest) > Vorschlag des Modells > kanonischer Name. Export/App nutzen nur `anzeige`.
"""
import copy
import json
import os
import re
import unicodedata

from config import config
from pipeline import manifest

SCHEMA = 1
PROMPT_V = 1
ERZ = "Erzaehler"
MODELL = getattr(config, "FIGUREN_MODELL", "gemini-3.8-flash")            # Regler 210 --figuren-modell
MODELL_EU = getattr(config, "FIGUREN_MODELL_EU", "lyc/moonshotai/kimi-k3.1-pro")   # EU-Modus (12.12.2026: Kimi bei Lyceum)
DENK_BUDGET = 12000
MAX_AUS = 48000


# ============================================================ Ablage
def pfad(werk):
    return os.path.join(config.work_dir(werk), "210_figuren.json")


def fest_pfad(werk):
    return os.path.join(config.work_dir(werk), "210_figuren_fest.json")


def _json(p, leer=None):
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return leer


def roh_laden(werk):
    return _json(pfad(werk))


def fest_laden(werk):
    f = _json(fest_pfad(werk), {}) or {}
    for k, leer in (("anzeige", {}), ("zusammen", {}), ("neu", []), ("aliase", {}), ("spricht", {}),
                    ("protokoll", [])):
        f.setdefault(k, leer)
    return f


def fest_speichern(werk, f):
    manifest.json_atomar(fest_pfad(werk), f, indent=1)


def laden(werk):
    """Wirksame Tabelle (Rohtabelle + Eingriffe) oder None, wenn 210 noch keine Tabelle hat."""
    roh = roh_laden(werk)
    if not roh:
        return None
    return anwenden(roh, fest_laden(werk))


# ============================================================ Prompt / LLM
def prompt(text, sprachen, titel="", autor=""):
    anz = ", ".join(f'"{l}": "<Anzeigename fuer {l}>"' for l in sprachen) if sprachen else ""
    return f"""Du bist Dramaturg fuer ein Hoerspiel. Lies das GANZE Buch unten und erstelle die Figurentabelle.
Ziel: Jede sprechende Person genau EINMAL, mit allen Namen, unter denen der Text sie nennt oder anredet.
Regeln:
- "name": kanonischer Name der Person, so geschrieben wie im Text (Sprache des Buchs, nicht uebersetzen).
- Spitznamen, Beinamen, Titel und Anreden ("der Kalif", "der Prinz", "der Alte", "Vater") als Aliasse der Person, die im jeweiligen Kontext gemeint ist. Aliasse so geschrieben wie im Text.
- Gleiche Vornamen verschiedener Personen ausdruecklich trennen und im Feld "verwechslung" nennen.
- Personen, die nur erwaehnt werden und nie selbst sprechen (z. B. historische Namen in einer Anekdote), mit "spricht": false.
- Keine Person doppelt anlegen. Wenn ein Alias mehrdeutig ist, im Feld "mehrdeutig" vermerken, wer jeweils gemeint sein kann.
- Namenlose Figuren, die sprechen (z. B. "der Reeder", "der Vater"), mit ihrer Rollenbezeichnung als Name anlegen.
- "anzeige": Vorschlag fuer den Sprechernamen, den Hoerer neben der Rede lesen ({', '.join(sprachen) or 'Sprache des Buchs'}).
  Serioes und kurz: der eigentliche Name statt Spott- oder Spitzname (z. B. "Hassan" statt "Bird-of-Evil"),
  in der Form, die die jeweilige Sprache verwendet.
Antworte NUR mit JSON:
{{"figuren":[{{"name":"kanonischer Name","aliase":["..."],"geschlecht":"m|w|n","rolle":"kurz","beziehungen":["Vater von X"],
"spricht":true,"verwechslung":["..."],"beleg":"kurzes Zitat, das den Alias stuetzt","anzeige":{{{anz}}}}}],
"mehrdeutig":[{{"alias":"...","kandidaten":["kanonischer Name"],"regel":"woran man es erkennt"}}]}}

WERK: {titel} — {autor}

BUCH:
{text}"""


def modell_waehlen(werk=None, modell=None):
    """-> (modell, eu). Regler > EU-Modus (DeepSeek V4 Pro mit Denk-Budget) > Standard Gemini 3.8 Flash."""
    from pipeline import eu_modus
    eu = eu_modus.aktiv(werk)
    if modell:
        return modell, eu
    return (MODELL_EU if eu else MODELL), eu


def llm(text, sprachen, werk=None, modell=None, titel="", autor=""):
    """-> (roh dict, info {modell, gerettet})."""
    from pipeline import api_layer
    m, eu = modell_waehlen(werk, modell)
    kw = {"temperature": 0.2, "max_tokens": MAX_AUS, "modell": m, "json": True}
    if m.startswith("deepseek"):
        kw["thinking"] = {"type": "enabled"}             # Denk-Budget ueber max_tokens (DeepSeek kennt kein Budget-Feld)
    elif m.startswith(("or/", "lyc/")):
        kw["reasoning"] = {"max_tokens": DENK_BUDGET}
    elif m.startswith("gemini"):
        kw["denk_budget"] = DENK_BUDGET
    raw = api_layer.call_model("profiler", prompt(text, sprachen, titel, autor), **kw)
    gerettet = False
    try:
        d = api_layer.parse_json(raw)
    except ValueError:
        from pipeline.s210_profil import _abgeschnitten_retten
        d, gerettet = _abgeschnitten_retten(raw), True
    if not isinstance(d, dict):
        raise ValueError("Figurentabelle: Antwort ist kein JSON-Objekt")
    return d, {"modell": m, "eu": eu, "gerettet": gerettet}


# ============================================================ Normalisieren / ids
def slug(name):
    s = unicodedata.normalize("NFKD", name or "").encode("ascii", "ignore").decode().lower()
    s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")
    return s[:48] or "figur"


def schluessel(n):
    """Vergleichsform eines Namens/Alias: Apostrophe, Gross/klein, Artikel und Satzzeichen egal."""
    s = unicodedata.normalize("NFKC", n or "").replace("’", "'").replace("‘", "'").casefold().strip()
    s = re.sub(r"^(the|der|die|das|le|la|les|l')\s*", "", s)
    return re.sub(r"[\s\-_.,;:!?\"“”„»«]+", " ", s).strip()


def _liste(x):
    if isinstance(x, str):
        return [x] if x.strip() else []
    return [str(v).strip() for v in (x or []) if str(v or "").strip()]


def _geschlecht(g):
    g = str(g or "").strip().lower()[:1]
    return {"f": "w"}.get(g, g) if g in ("m", "w", "f", "n") else "n"


def _namen(f):
    return [f.get("name") or ""] + list(f.get("aliase") or [])


def normalisieren(roh, bekannte=None):
    """LLM-Antwort -> {figuren, mehrdeutig}. ids stabil: passt eine Figur (Name oder Alias) zu einer bekannten
    Figur (Vorlauf, Reihe), erbt sie deren id und Aliasse; sonst id = slug(Name), eindeutig gemacht.
    Doppelt angelegte Figuren (gleicher Name) werden zusammengefuehrt."""
    bekannte = [b for b in (bekannte or []) if isinstance(b, dict) and b.get("id")]
    figs, nach_name = [], {}
    for x in (roh or {}).get("figuren") or []:
        if not isinstance(x, dict) or not str(x.get("name") or "").strip():
            continue
        name = str(x["name"]).strip()
        k = schluessel(name)
        aliase = [a for a in _liste(x.get("aliase")) if schluessel(a) != k]
        anz = x.get("anzeige") if isinstance(x.get("anzeige"), dict) else {}
        f = {"name": name, "aliase": aliase, "geschlecht": _geschlecht(x.get("geschlecht")),
             "rolle": str(x.get("rolle") or ""), "beziehungen": _liste(x.get("beziehungen")),
             "spricht": x.get("spricht") is not False, "verwechslung": _liste(x.get("verwechslung")),
             "beleg": str(x.get("beleg") or ""),
             "anzeige_vorschlag": {str(l): str(v).strip() for l, v in anz.items() if str(v or "").strip()}}
        if k in nach_name:                                     # doppelt -> zusammenfuehren
            z = nach_name[k]
            z["aliase"] = list(dict.fromkeys(z["aliase"] + f["aliase"]))
            z["spricht"] = z["spricht"] or f["spricht"]
            continue
        nach_name[k] = f
        figs.append(f)
    belegt = set()
    for f in figs:
        meine = {schluessel(n) for n in _namen(f)}
        treffer = None
        for b in bekannte:                                     # erst kanonischer Name, dann Aliasse
            if b["id"] in belegt:
                continue
            if schluessel(b.get("name")) == schluessel(f["name"]):
                treffer = b
                break
        if treffer is None:
            for b in bekannte:
                if b["id"] not in belegt and meine & {schluessel(n) for n in _namen(b)}:
                    treffer = b
                    break
        if treffer:
            f["id"] = treffer["id"]
            f["aliase"] = list(dict.fromkeys(f["aliase"] + [a for a in _namen(treffer)
                                                             if schluessel(a) != schluessel(f["name"])]))
        else:
            basis, i = slug(f["name"]), 2
            f["id"] = basis
            while f["id"] in belegt or any(b["id"] == f["id"] for b in bekannte if b["id"] not in belegt
                                           and schluessel(b.get("name")) != schluessel(f["name"])):
                f["id"] = f"{basis}-{i}"
                i += 1
        belegt.add(f["id"])
    idx = Index(figs)
    mehr = []
    for m in (roh or {}).get("mehrdeutig") or []:
        if not isinstance(m, dict) or not str(m.get("alias") or "").strip():
            continue
        kand = [idx.id(k) or k for k in _liste(m.get("kandidaten"))]
        mehr.append({"alias": str(m["alias"]).strip(), "kandidaten": kand, "regel": str(m.get("regel") or "")})
    return {"figuren": figs, "mehrdeutig": mehr}


# ============================================================ Eingriffe anwenden
def anwenden(tab, fest):
    """Rohtabelle + Eingriffe -> wirksame Tabelle (Kopie). Reihenfolge: neu, aliase, zusammen, spricht, anzeige."""
    t = copy.deepcopy(tab or {})
    figs = t.setdefault("figuren", [])
    fest = fest or {}
    ids = {f["id"] for f in figs}
    for n in fest.get("neu") or []:
        if n.get("id") and n["id"] not in ids:
            figs.append({"id": n["id"], "name": n.get("name") or n["id"], "aliase": list(n.get("aliase") or []),
                         "geschlecht": _geschlecht(n.get("geschlecht")), "rolle": n.get("rolle") or "",
                         "beziehungen": [], "spricht": n.get("spricht", True) is not False, "verwechslung": [],
                         "beleg": "", "anzeige_vorschlag": {}, "herkunft": "lektorat"})
            ids.add(n["id"])
    nach_id = {f["id"]: f for f in figs}
    for fid, a in (fest.get("aliase") or {}).items():
        f = nach_id.get(fid)
        if not f:
            continue
        minus = {schluessel(x) for x in a.get("minus") or []}
        f["aliase"] = [x for x in f["aliase"] if schluessel(x) not in minus]
        f["aliase"] = list(dict.fromkeys(f["aliase"] + [x for x in a.get("plus") or []
                                                         if schluessel(x) != schluessel(f["name"])]))
    zus = dict(fest.get("zusammen") or {})
    for weg, ziel in zus.items():
        while ziel in zus and zus[ziel] != weg:              # Ketten a->b->c aufloesen
            ziel = zus[ziel]
        a, z = nach_id.get(weg), nach_id.get(ziel)
        if not a or not z or a is z:
            continue
        z["aliase"] = list(dict.fromkeys(z["aliase"] + [n for n in _namen(a) if schluessel(n) != schluessel(z["name"])]))
        z["spricht"] = z["spricht"] or a["spricht"]
        z.setdefault("zusammengelegt", []).append(weg)
        figs.remove(a)
        nach_id[weg] = z
    for fid, v in (fest.get("spricht") or {}).items():
        f = nach_id.get(fid)
        if f:
            f["spricht"] = bool(v)
            f["spricht_fest"] = True
    for f in figs:
        f["anzeige"], f["anzeige_quelle"] = {}, {}
        hart = (fest.get("anzeige") or {}).get(f["id"]) or {}
        for lg in set(hart) | set(f.get("anzeige_vorschlag") or {}):
            n, q = anzeige_von(f, lg, hart)
            f["anzeige"][lg], f["anzeige_quelle"][lg] = n, q
    for m in t.get("mehrdeutig") or []:
        m["kandidaten"] = list(dict.fromkeys((nach_id.get(k) or {}).get("id", k) for k in m.get("kandidaten") or []))
    t["umleitung"] = {k: v["id"] for k, v in nach_id.items() if k != v["id"]}
    return t


def anzeige_von(f, lg, hart=None):
    """-> (anzeigename, quelle fest|vorschlag|name)."""
    h = (hart or {}).get(lg) if hart is not None else None
    if isinstance(h, dict) and (h.get("name") or "").strip():
        return h["name"].strip(), "fest"
    v = (f.get("anzeige_vorschlag") or {}).get(lg)
    if v:
        return v, "vorschlag"
    return f.get("name") or f.get("id"), "name"


def anzeige(f, lg):
    """Wirksamer Anzeigename einer Figur (aus wirksamer Tabelle)."""
    return (f.get("anzeige") or {}).get(lg) or anzeige_von(f, lg)[0]


# ============================================================ Aufloesen
class Index:
    """Name/Alias/id -> id. Mehrdeutige Aliasse (mehrere Figuren) liefern None ueber id(), alle ueber kandidaten()."""

    def __init__(self, figuren, umleitung=None):
        self.figuren = {f["id"]: f for f in figuren if f.get("id")}
        self.umleitung = dict(umleitung or {})
        self._k = {}
        for f in figuren:
            if not f.get("id"):
                continue
            for n in [f["id"]] + _namen(f) + list((f.get("anzeige") or {}).values()):
                k = schluessel(n)
                if k:
                    self._k.setdefault(k, [])
                    if f["id"] not in self._k[k]:
                        self._k[k].append(f["id"])

    @classmethod
    def aus(cls, tab):
        return cls((tab or {}).get("figuren") or [], (tab or {}).get("umleitung"))

    def kandidaten(self, n):
        n = str(n or "").strip()
        if n in self.figuren:
            return [n]
        if n in self.umleitung:
            return [self.umleitung[n]]
        return list(self._k.get(schluessel(n), []))

    def id(self, n):
        k = self.kandidaten(n)
        return k[0] if len(k) == 1 else None

    def figur(self, n):
        i = self.id(n)
        return self.figuren.get(i) if i else None

    def sprechende(self):
        return [f for f in self.figuren.values() if f.get("spricht")]


# ============================================================ Eingriffe (Lektorat / CLI)
def _proto(f, wer, aktion, **kw):
    f["protokoll"].append({"wann": _jetzt(), "wer": wer or "pipeline", "aktion": aktion, **kw})


def _jetzt():
    from pipeline import status
    return status.jetzt()


def _pruef_id(werk, fid):
    t = laden(werk) or {}
    i = Index.aus(t)
    if fid not in i.figuren and fid not in i.umleitung:
        raise ValueError(f"Figur {fid!r} nicht in der Figurentabelle")
    return i.umleitung.get(fid, fid), t


def anzeige_setzen(werk, fid, lg, name, wer):
    """Anzeigename hart setzen (name leer -> zurueck auf Vorschlag). Uebersteht jeden Neulauf."""
    fid, _t = _pruef_id(werk, fid)
    f = fest_laden(werk)
    je = f["anzeige"].setdefault(fid, {})
    name = (name or "").strip()
    if name:
        je[lg] = {"name": name, "wer": wer or "pipeline", "wann": _jetzt()}
    else:
        je.pop(lg, None)
    _proto(f, wer, "anzeige", id=fid, lg=lg, name=name or None)
    fest_speichern(werk, f)
    reihe_aktualisieren(werk)
    return f


def zusammenlegen(werk, weg, ziel, wer):
    """Figur <weg> ist dieselbe Person wie <ziel>: Name und Aliasse von <weg> werden Aliasse von <ziel>."""
    weg, _t = _pruef_id(werk, weg)
    ziel, _t = _pruef_id(werk, ziel)
    if weg == ziel:
        raise ValueError("Zusammenlegen: gleiche Figur")
    f = fest_laden(werk)
    f["zusammen"][weg] = ziel
    _proto(f, wer, "zusammen", weg=weg, ziel=ziel)
    fest_speichern(werk, f)
    reihe_aktualisieren(werk)
    return f


def aufteilen(werk, fid, aliase, name, wer, geschlecht=None, spricht=True):
    """Aus <fid> eine eigene Figur <name> machen; die genannten Aliasse wandern zur neuen Figur. -> neue id."""
    fid, t = _pruef_id(werk, fid)
    name = (name or "").strip()
    if not name:
        raise ValueError("Aufteilen: Name der neuen Figur fehlt")
    f = fest_laden(werk)
    belegt = {x["id"] for x in t.get("figuren") or []} | set((t.get("umleitung") or {}))
    nid, i = slug(name), 2
    while nid in belegt:
        nid, i = f"{slug(name)}-{i}", i + 1
    alt = Index.aus(t).figuren[fid]
    f["neu"].append({"id": nid, "name": name, "aliase": list(aliase or []),
                     "geschlecht": geschlecht or alt.get("geschlecht"), "spricht": spricht})
    a = f["aliase"].setdefault(fid, {"plus": [], "minus": []})
    a["minus"] = list(dict.fromkeys((a.get("minus") or []) + list(aliase or [])))
    f["zusammen"] = {k: v for k, v in f["zusammen"].items() if k != nid}
    _proto(f, wer, "aufteilen", von=fid, neu=nid, aliase=list(aliase or []))
    fest_speichern(werk, f)
    reihe_aktualisieren(werk)
    return nid


def spricht_setzen(werk, fid, wert, wer):
    """'nur erwaehnt' (wert False) bzw. spricht wieder (True)."""
    fid, _t = _pruef_id(werk, fid)
    f = fest_laden(werk)
    f["spricht"][fid] = bool(wert)
    _proto(f, wer, "spricht", id=fid, wert=bool(wert))
    fest_speichern(werk, f)
    reihe_aktualisieren(werk)
    return f


def alias_setzen(werk, fid, plus=None, minus=None, wer=None):
    fid, _t = _pruef_id(werk, fid)
    f = fest_laden(werk)
    a = f["aliase"].setdefault(fid, {"plus": [], "minus": []})
    a["plus"] = [x for x in dict.fromkeys((a.get("plus") or []) + list(plus or [])) if x not in (minus or [])]
    a["minus"] = [x for x in dict.fromkeys((a.get("minus") or []) + list(minus or [])) if x not in (plus or [])]
    _proto(f, wer, "alias", id=fid, plus=list(plus or []), minus=list(minus or []))
    fest_speichern(werk, f)
    reihe_aktualisieren(werk)
    return f


# ============================================================ Reihe
def reihe_aktualisieren(werk):
    """Wirksame Tabelle ins Reihen-Profil (Folgeteile erben ids, Aliasse, harte Anzeigenamen)."""
    from pipeline import bestellung, s210_profil
    try:
        b = bestellung.lesen(werk)
    except Exception:
        return False
    reihe = (b.roh or {}).get("reihe")
    if not reihe or (b.roh or {}).get("reihe_erbe", True) is False:
        return False
    t = laden(werk)
    if not t:
        return False
    rp = s210_profil.reihe_lesen(reihe) or {"reihe": reihe, "teile": [], "characters": {}, "untranslated": {},
                                            "glossary": {}, "style": {}}
    alt = {f["id"]: f for f in rp.get("figuren_tabelle") or []}
    fest = fest_laden(werk)
    for f in t["figuren"]:
        e = {k: f.get(k) for k in ("id", "name", "aliase", "geschlecht", "spricht")}
        hart = (fest.get("anzeige") or {}).get(f["id"]) or {}
        e["anzeige_fest"] = {lg: v["name"] for lg, v in hart.items() if isinstance(v, dict) and v.get("name")}
        if f["id"] in alt:
            a = alt[f["id"]]
            e["aliase"] = list(dict.fromkeys((a.get("aliase") or []) + (e["aliase"] or [])))
            e["anzeige_fest"] = dict(a.get("anzeige_fest") or {}, **e["anzeige_fest"])
        alt[f["id"]] = e
    for weg in (t.get("umleitung") or {}):
        alt.pop(weg, None)
    rp["figuren_tabelle"] = list(alt.values())
    os.makedirs(os.path.dirname(s210_profil.reihen_pfad(reihe)), exist_ok=True)
    manifest.json_atomar(s210_profil.reihen_pfad(reihe), rp, indent=1)
    return True


def reihe_figuren(reihe):
    from pipeline import s210_profil
    return ((s210_profil.reihe_lesen(reihe) or {}).get("figuren_tabelle")) or []


# ============================================================ Pruefungen
def ohne_anzeige(tab, sprachen, ids=None):
    """Figuren (ggf. nur ids) ohne Anzeigename je Sprache -> [(id, lg)]. 'name' als Quelle zaehlt nicht,
    wenn der Name leer ist; Vorschlag oder harte Setzung reichen."""
    out = []
    for f in (tab or {}).get("figuren") or []:
        if ids is not None and f["id"] not in ids:
            continue
        for lg in sprachen:
            n, q = anzeige_von(f, lg, None)
            if (f.get("anzeige") or {}).get(lg):
                continue
            if q == "name" or not n:
                out.append((f["id"], lg))
    return out
