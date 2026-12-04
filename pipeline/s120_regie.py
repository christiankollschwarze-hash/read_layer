"""STAGE 120 — Schritt "Regieanweisungen" (30.11.2026, Entscheidung CK; Nachschritt nach Fremdsprache/Abkuerzungen)
Funktion:     Nur Dramen (Buehnenform laut hoerspiel_eignung oder book.json modus=drama), jede Fassung.
              Regieanweisungen in eckigen Klammern ("[Sitting down.]", "Yes, sir. [Lane goes out.]") werden zu
              einfachen Erzaehlsaetzen umgeschrieben (Gegenwart, ein Satz, werktreu, ohne Klammern) und als EIGENE
              Absaetze vor/nach der Replik herausgeloest (Anfang des Absatzes -> davor, sonst danach; Anweisung am
              Sprecherkopf "ALGERNON [Taking it]." -> vor dem Sprecherkopf). Prosawerke bleiben unveraendert.
              Ganz in runden Klammern stehende Absaetze zaehlen ebenfalls als Regieanweisung.
Typ:          Der Knoten bleibt s + rolle "regie" (Konvention des Drama-Tors, nie dl): 200 markiert die Saetze
              ueber work/120_regie.json (markieren()). Spaeterer Regler "Regieanweisungen lesen/weglassen" filtert rolle.
Datei:        work/120_regie.json {version, modell, stellen {schluessel: {text, herkunft llm|fallback|mock}},
              kapitel {"N": [Regiesaetze]}}; version = REGIE_PROMPT_V (Hochzaehlen -> Zwischenspeicher verworfen).
"""
import hashlib
import json
import os
import re

from config import config
from pipeline import mock

REGIE_PROMPT_V = 1
DICHTE_MIN = 2.5          # Sprecherzeilen je 1000 Zeichen (Buehnenform), sonst Prosa -> nicht anfassen
DATEI = "120_regie.json"
HR = "——HR——"
_BR = re.compile(r"\[([^\[\]]+)\]")
_RUND_GANZ = re.compile(r"\(([^()]+)\)")
_KOPF = re.compile(r"[A-Z][A-Z .,'’&-]{0,40}\.")
_FALSCH = re.compile(r"[\[\]()_*]")
SPRACHE = {"en": "English", "de": "German", "fr": "French"}


def pfad(werk):
    return os.path.join(config.work_dir(werk), DATEI)


def _lesen(werk):
    try:
        with open(pfad(werk), encoding="utf-8") as f:
            d = json.load(f)
        return d if d.get("version") == REGIE_PROMPT_V else {}
    except (OSError, ValueError):
        return {}


def texte_laden(werk):
    """-> {kapitelnummer: [Regiesaetze]} (leer, wenn kein Drama oder Datei fehlt)."""
    return {int(k): v for k, v in (_lesen(werk).get("kapitel") or {}).items()}


def _norm(s):
    return re.sub(r"[^a-z0-9äöüßéèêàç]", "", (s or "").lower())


def ist_kopf(p):
    p = p.strip()
    return bool(_KOPF.fullmatch(p)) and p.upper() == p


def ist_drama(b, kap=None):
    """Werkart Drama: bewusst in 115 gewaehlt (book.json werkart; Altfeld modus=drama zaehlt). Ohne Wahl = Prosa
    (nie anfassen); die Heuristik vorschlag_text() liefert nur den Vorschlag fuer 115/Gate 120."""
    return getattr(b, "werkart", None) == "drama"


def vorschlag_text(text):
    """Auto-Vorschlag Werkart aus dem Text -> True (Buehnenform), sonst False."""
    from pipeline import hoerspiel_eignung
    r = hoerspiel_eignung.bewerten(text)
    # Dichte-Schwelle (30.11.2026): Bestand 259 Werke - Prosa wie Marco Polo/Ovid/Leonardo hat Sprecherzeilen-Dichte
    # <= 0,7 je 1000 Zeichen, echte Dramen >= 3,2 (Pygmalion); The Tempest (0,4) faellt durch -> modus=drama setzen.
    dichte = r.get("werte", {}).get("buehne_zeilen", 0) / max(1, len(text) / 1000)
    return r.get("stufe") == "drama" and dichte >= DICHTE_MIN


def vorschlag_kap(kap):
    return vorschlag_text("\n\n".join(p for _t, ps in kap for p in ps if p != HR))


def vorschlag(werk):
    """Auto-Vorschlag aus raw_modernized.txt bzw. raw.txt -> True/False/None (kein Text)."""
    d = os.path.join(config.book_dir(werk))
    for f in ("raw_modernized.txt", "raw.txt"):
        p = os.path.join(d, f)
        if os.path.exists(p):
            with open(p, encoding="utf-8", errors="ignore") as fh:
                return vorschlag_text(fh.read())
    return None


def _sauber(t):
    t = re.sub(r"[_*]", "", t)
    return re.sub(r"\s+", " ", t).strip()


def zerlegen(p):
    """Absatz -> (vor [Anweisungen], rede, nach [Anweisungen]). Anweisungen am Absatzanfang -> vor, sonst nach."""
    s = p.strip()
    m = _RUND_GANZ.fullmatch(s)
    if m and not _BR.search(s):
        return [_sauber(m.group(1))], "", []
    if not _BR.search(s):
        return [], p, []
    vor, nach, pos = [], [], 0
    for m in _BR.finditer(s):
        if not s[pos:m.start()].strip():
            vor.append(_sauber(m.group(1)))
        else:
            nach.append(_sauber(m.group(1)))
        pos = m.end()
    rede = re.sub(r"\s+", " ", _BR.sub(" ", s))
    rede = re.sub(r"\s+([.,;:!?])", r"\1", rede).strip()
    return vor, rede, nach


def _fallback(t):
    t = _FALSCH.sub("", t).strip()
    t = t[:1].upper() + t[1:] if t else t
    return t if t[-1:] in ".!?" else t + "."


def _gueltig(t):
    return bool(t) and "\n" not in t and not _FALSCH.search(t)


def _prompt(items, sprache):
    kopf = (f"You rewrite the stage directions of a play as plain narrator sentences for an audiobook (language of the "
            f"text: {SPRACHE.get(sprache, 'English')}).\n"
            "For every numbered item write exactly ONE short sentence in the PRESENT tense, third person, without any "
            "brackets, parentheses or italics markers.\n"
            "- Stay faithful to the direction: add nothing, drop nothing (no new actions, feelings or reasons).\n"
            "- Each item gives the SPEAKER of the nearby line and a CONTEXT snippet. If the direction has no subject "
            "(\"Sitting down.\", \"Languidly.\", \"Taking it.\"), use a pronoun (he/she, judged from the name and "
            "context); use the speaker's NAME instead if a pronoun would be unclear.\n"
            "- If the direction names its subject, keep it: \"Lane goes out.\" -> \"Lane goes out.\"; "
            "\"Enter Jack.\" -> \"Jack enters.\"; \"Exit Lane.\" -> \"Lane leaves.\"; "
            "\"Goes out, looking back at Jack.\" (speaker Algernon) -> \"He goes out, looking back at Jack.\"\n"
            "- Keep names exactly as written. Do not translate.\n"
            "Answer with one line per item, exactly: <number>) <sentence>. Nothing else.\n\nITEMS:\n")
    zeilen = [f"{n}) SPEAKER: {s or '-'} | CONTEXT: {c or '-'} | DIRECTION: {d}" for n, s, c, d in items]
    return kopf + "\n".join(zeilen)


def _llm(items, sprache, modell=None):
    from pipeline import api_layer
    if "modernizer" not in config.MODELS:
        config.MODELS["modernizer"] = config.MODELS.get("translator", "deepseek-flash")
    raw = api_layer.call_model("modernizer", _prompt(items, sprache), temperature=0.2, modell=modell or None)
    out = {}
    for m in re.finditer(r"^\s*(\d+)\)\s*(.+?)\s*$", raw or "", re.M):
        out[int(m.group(1))] = m.group(2).strip()
    return out


def umschreiben(items, sprache, modell=None, stueck=40):
    """items [(n, sprecher, kontext, anweisung)] -> {n: (text, herkunft)}. Ungueltige Antworten: 1x einzeln nachfordern,
    danach Rueckfall (Klammern entfernt, Satz gross/Punkt)."""
    erg = {}
    if mock.aktiv():
        return {n: (_fallback(d), "mock") for n, _s, _c, d in items}
    for i in range(0, len(items), stueck):
        grp = items[i:i + stueck]
        roh = _llm(grp, sprache, modell)
        for n, *_r in grp:
            if _gueltig(roh.get(n, "")):
                erg[n] = (roh[n] if roh[n][-1:] in ".!?" else roh[n] + ".", "llm")
    for it in items:
        n = it[0]
        if n in erg:
            continue
        one = _llm([it], sprache, modell).get(n, "")
        erg[n] = (one if one[-1:] in ".!?" else one + ".", "llm") if _gueltig(one) else (_fallback(it[3]), "fallback")
    return erg


def _schluessel(sprecher, kontext, anw, sprache, modell):
    return hashlib.sha1("|".join([str(REGIE_PROMPT_V), sprache or "", modell or "", sprecher or "", kontext or "", anw])
                        .encode("utf-8")).hexdigest()[:16]


def schritt(g, werk, b, kap, modell=None):
    """kap [(titel, absaetze)] -> kap mit herausgeloesten Regie-Absaetzen (Drama) bzw. unveraendert."""
    if not ist_drama(b, kap):
        g.metrik("regie", None)
        return kap
    sprache = b.quellsprache or "en"
    alt = _lesen(werk)
    cache = dict(alt.get("stellen") or {}) if alt.get("modell") == (modell or "") else {}
    plan, items = [], []                     # plan: je Kapitel [(art, text|[schluessel])]
    for _t, ps in kap:
        zeilen, sprecher, vorher = [], None, ""
        for i, p in enumerate(ps):
            if p == HR or not p.strip():
                zeilen.append(("p", p))
                continue
            vor, rede, nach = zerlegen(p)
            if not vor and not nach:
                if ist_kopf(p):
                    sprecher = p.strip().rstrip(".").title()
                zeilen.append(("p", p))
                vorher = p
                continue
            kopf = ist_kopf(rede)
            if kopf:                                  # Anweisung am Sprecherkopf: vor dem Kopf
                vor, nach = vor + nach, []
            kontext = (rede or vorher)[:160]
            sp = sprecher if not (kopf and not sprecher) else None
            if kopf:
                sprecher = rede.strip().rstrip(".").title()
                sp = sprecher
            ks_vor, ks_nach = [], []
            for liste, ks in ((vor, ks_vor), (nach, ks_nach)):
                for a in liste:
                    k = _schluessel(sp, kontext, a, sprache, modell)
                    ks.append(k)
                    if k not in cache and all(k != x[0] for x in items):
                        items.append((k, sp, kontext, a))
            zeilen.append(("r", ks_vor, rede, ks_nach))
            if rede:
                vorher = rede
        plan.append(zeilen)
    if items:
        nummer = {k: n for n, (k, *_r) in enumerate(items, 1)}
        erg = umschreiben([(nummer[k], s, c, a) for k, s, c, a in items], sprache, modell)
        for k, s, c, a in items:
            cache[k] = {"text": erg[nummer[k]][0], "herkunft": erg[nummer[k]][1]}
    kap_neu, regie_kap, n_stellen, n_fb, n_neu_abs = [], {}, 0, 0, 0
    for ki, ((titel, ps), zeilen) in enumerate(zip(kap, plan), 1):
        out, regie = [], []
        for z in zeilen:
            if z[0] == "p":
                out.append(z[1])
                continue
            _a, ks_vor, rede, ks_nach = z
            for k in ks_vor:
                if rede and out and ist_kopf(out[-1]) and not ist_kopf(rede):
                    out.insert(len(out) - 1, cache[k]["text"])   # vor den Sprecherkopf, sonst liest 200 sie als Rede
                else:
                    out.append(cache[k]["text"])
                regie.append(cache[k]["text"])
            if rede:
                out.append(rede)
            for k in ks_nach:
                out.append(cache[k]["text"]); regie.append(cache[k]["text"])
            n_stellen += len(ks_vor) + len(ks_nach)
            n_fb += sum(1 for k in ks_vor + ks_nach if cache[k]["herkunft"] == "fallback")
            n_neu_abs += len(ks_vor) + len(ks_nach) - (0 if rede else 1)
        kap_neu.append((titel, out))
        regie_kap[str(ki)] = regie
    os.makedirs(os.path.dirname(pfad(werk)), exist_ok=True)
    tmp = pfad(werk) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"version": REGIE_PROMPT_V, "modell": modell or "", "stellen": cache, "kapitel": regie_kap},
                  f, ensure_ascii=False, indent=1)
    os.replace(tmp, pfad(werk))
    rest = sum(1 for _t, ps in kap_neu for p in ps if _BR.search(p))
    g.metrik("regie", {"stellen": n_stellen, "rueckfall": n_fb, "neue_absaetze": n_neu_abs, "version": REGIE_PROMPT_V})
    g.pruefe("regie_klammern", rest == 0, wert=rest, bei_fehler="mensch", ruecksprung="120",
             text=f"Regieanweisungen umgeschrieben: {n_stellen}, Rueckfall {n_fb}; Absaetze mit eckigen Klammern: {rest}")
    g.hinweis("regie_rueckfall", n_fb == 0, wert=n_fb,
              text=f"{n_fb} Regieanweisungen ohne gueltige LLM-Antwort (nur Klammern entfernt)")
    return kap_neu


_KEIN_KOPF = ("ACT", "SCENE", "PROLOGUE", "EPILOGUE", "INDUCTION", "CHORUS", "FINIS", "THE END")


def drama_struktur(content, src):
    """200, nur Werkart Drama (02.12.2026): Sprecherkoepfe ("ALGERNON.") -> type skip + rolle sprecherkopf (kein Audio,
    keine Uebersetzung, bleiben als Kontext fuer 420); Replik-Saetze -> type dl + Feld sprecher/replik (Konvention
    Drama-Tor); Saetze ohne Sprecher (Szenenbeschreibung) und Regie -> s + rolle regie (Erzaehler).
    content: {id: {...}} in Textreihenfolge, VOR dem Neunummerieren; -> {sprecher: Anzahl Repliken}."""
    sprecher, replik, figuren = None, 0, {}
    for e in content.values():
        typ, text = e.get("type"), (e.get(src) or "").strip()
        if typ == "h":
            sprecher = None
            continue
        if typ not in ("s", "dl") or e.get("rolle") == "regie":
            continue
        if text.upper().startswith(_KEIN_KOPF) and ist_kopf(text):   # "THIRD ACT", "ACT DROP": Struktur, kein Sprecher
            sprecher = None
            e["type"], e["rolle"] = "s", "regie"
        elif ist_kopf(text):
            sprecher = text.rstrip(".").strip().title()
            replik += 1
            figuren[sprecher] = figuren.get(sprecher, 0) + 1
            e["type"], e["rolle"], e["sprecher"] = "skip", "sprecherkopf", sprecher
        elif sprecher:
            e["type"], e["sprecher"], e["replik"] = "dl", sprecher, replik
        else:
            e["type"], e["rolle"] = "s", "regie"
    return figuren


# Vortragsanweisungen (04.12.2026): "He speaks languidly." / "Sie spricht suesslich." liest Fish als Anweisung an sich
# selbst und spricht sie nicht -> verrutschte Schnitte. Sie werden nicht vertont, sondern in die Anweisung der
# folgenden Replik uebernommen ("speaking languidly"); im Lesetext bleiben sie.
# 04.12.2026: auch andere Sprechverben ("Sie ruft." -> Fish liess danach Miss Prisms Repliken aus)
_V_EN = ("speaks|says|calls|calls out|cries|cries out|exclaims|whispers|murmurs|mutters|shouts|stammers|"
         "replies|answers|reads|reads aloud|sighs|laughs|groans|sobs")
_V_DE = "spricht|sagt|ruft|flüstert|murmelt|schreit|stammelt|antwortet|liest|seufzt|lacht|stöhnt|schluchzt"
# Subjekt: 1-3 grossgeschriebene Woerter (He, She, Lady Bracknell, Miss Prism); danach hoechstens 4 Woerter ohne
# "and/und" -> nur reine Vortragsangaben, keine Handlungen ("She takes the card and reads it" bleibt gesprochen).
_SUBJ = r"^[A-ZÄÖÜ][\w'.]*(?: [A-ZÄÖÜ][\w'.]*){0,2},? "
_REST = r"(?: (?P<w>[^.!?]{1,60}?))?[.!]?$"


def _nur_art(w, src):
    """Rest nach dem Verb ist reine Vortragsart (slowly and seriously, in a clear, cold voice), keine zweite Handlung
    (and rises / und erhebt sich, who now enters)."""
    if not w:
        return True
    ws = w.replace(",", " ").split()
    if len(ws) > 8 or any(x in ("who", "while", "as", "der", "die", "während", "als") for x in ws):
        return False
    for konj in ("and", "und"):
        if konj in ws:
            nach = ws[ws.index(konj) + 1:]
            if src == "en" and any(x.endswith("s") and not x.endswith("ly") for x in nach):
                return False
            if src == "de" and any(x.endswith("t") and x.islower() for x in nach):
                return False
    return True
_VORTRAG = {"en": re.compile(_SUBJ + r"(?P<v>" + _V_EN + r")" + _REST),
            "de": re.compile(_SUBJ + r"(?P<v>" + _V_DE + r")" + _REST)}


def vortraege(content, src):
    """Drama: {regie_tid: {"ziel": naechste Replik (dl), "w": "speaking <Art>" (EN, fuer die Fish-Anweisung)}}.
    Nur wenn die naechste Audio-Zeile eine Replik ist (dazwischen hoechstens Sprecherkopf/skip)."""
    rx = _VORTRAG.get(src)
    if rx is None:
        return {}
    ids = [t for t, e in content.items() if isinstance(e, dict)]
    out = {}
    for i, t in enumerate(ids):
        e = content[t]
        if e.get("rolle") != "regie" or e.get("type") != "s":
            continue
        m = rx.match((e.get(src) or "").strip())
        if not m or not _nur_art((m.group("w") or "").strip(), src):
            continue
        ziel = None
        for u in ids[i + 1:]:
            typ = content[u].get("type")
            if typ in ("skip", "p", "tt"):
                continue
            ziel = u if typ == "dl" else None
            break
        if ziel:
            w, v = (m.group("w") or "").strip(), m.group("v")
            if src != "en":                      # Anweisung bleibt EN; deutsche Art ohne Uebersetzung weglassen
                out[t] = {"ziel": ziel, "w": ""}
                continue
            if v == "speaks":
                out[t] = {"ziel": ziel, "w": ("speaking " + w) if w else ""}
            else:                                # "calls", "whispers aside", "reads the letter"
                out[t] = {"ziel": ziel, "w": (v + (" " + w if w else ""))[:60]}
    return out


def markieren(content, regie_texte, src):
    """200: Knoten, deren Text einer umgeschriebenen Regieanweisung entspricht -> type s + rolle regie (nie dl).
    content: {id: {type, <src>: text}} VOR dem Neunummerieren; -> Anzahl markierter Knoten."""
    soll = {_norm(t) for t in regie_texte or [] if t}
    n = 0
    for e in content.values():
        if e.get("type") in ("s", "dl") and _norm(e.get(src)) in soll and _norm(e.get(src)):
            e["type"], e["rolle"] = "s", "regie"
            n += 1
    return n
