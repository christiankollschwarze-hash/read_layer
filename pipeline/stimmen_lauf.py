"""410: Stimmen automatisch erzeugen (CK 13.12.2026) – Kommando in Stage 410, kein eigenes Gate.

Reihenfolge: 420 (Figuren-Lektorat) laeuft seit 09.12.2026 VOR 410 (kette.VORGAENGER["410"] = 400, 420), die
Sprecherzuordnung liegt also schon vor. 410 muss deshalb nicht geteilt werden: 410 liefert Steckbriefe und Erzaehler,
dieser Lauf schlaegt je Figur eine gepruefte Stimme vor, die Freigabe besetzt sie ueber s410_casting. 430/500 warten
wie bisher auf Gate 410.

Ablauf je Figur (Sprachen = alle bestellten Audiosprachen aus book.json):
  1. Sprechzeit = Zeichen der Figur in 420 / Sprechtempo je Sprache (Regler; Start aus 530-Wortzeiten).
  2. Schranke eigene_stimme_ab (laengste Sprechzeit ueber die Sprachen). Darunter: passende Katalogstimme, sonst
     Erzaehler. --erzwingen / --keine je Figur.
  3. Katalog zuerst: passt eine Archivstimme, haelt Abstand und besteht die Sprachpruefung -> kein Design.
  4. Qwen VoiceDesign (pipeline/qwen_design, EIN Modal-Lauf je Runde fuer alle Figuren): Kandidaten = Seeds, ein
     Design in der Ankersprache, Referenzclip je weiterer Sprache per Klon.
  5. Pruefung je Kandidat x Sprache: ECAPA-Abstand >= Regel ecapa.clip zum Werk-Erzaehler und zu allen Figuren mit
     gemeinsamem Kapitel (schon gewaehlte zaehlen mit); Whisper wie 520 (Zielsprache, Abschrift). Durchgefallen ->
     naechste Runde mit dem Verstoss als Hinweis im Prompt; nach `runden` Runden entscheidet der Mensch.
     Abstand ist nie eine Sperre (CK 12.12.2026): Der Mensch darf auch nahe Stimmen freigeben.
  6. Probe: laengste zusammenhaengende Passage der Figur (<= probe_max_s), dazu eine kurze Stelle mit Regieanweisung
     aus 430, falls vorhanden. Gesprochen von Qwen Base aus der Referenz der Figur; Cache work/_probe/stimmen.

Stimmenherkunft (Regler `herkunft`, 13.12.2026): "eigen" = kein Katalog, auch der Erzaehler wird entworfen, jede Stimme
haelt Abstand zum ganzen Archiv (archiv_abstand) und ist danach fuer dieses Werk (bzw. seine Reihe) reserviert;
"katalog" = Katalog zuerst. Ohne Wahl: Kundenwerk eigen, sonst katalog. Fehlt der Erzaehler, schlaegt der Lauf ihn mit vor.
Casting automatisch (Regler `auto`, Standard aus): Der Lauf startet mit Stage 410 in der Kette, besetzt alles ohne Befund
und bei reiner Naehe den besten Kandidaten; Sprache, Tonhoehe, Archiv-Aehnlichkeit oder fehlende Messung -> Mensch.

Ablage: work/410_stimmen.json. casting.json aendert nur die Freigabe (ueber s410_casting, mit Protokoll); Figuren mit
freigegebener oder von Hand gesetzter Stimme fasst der Lauf nicht an (H-6).

CLI: py -3.11 -m pipeline.stimmen_lauf <werk> lauf [--figur F]... [--trocken] [--kosten-freigeben USD] [Regler]
     ... freigeben [FIGUR]...          ohne Figur: alle Vorschlaege, die alle Pruefungen bestanden haben
     ... waehlen FIGUR --kandidat ID   anderer Kandidat
     ... neu FIGUR [--notiz TEXT]      verwerfen und neu entwerfen (Notiz mit Vorrang im Prompt)
     ... katalog FIGUR --stimme NAME   Katalogstimme statt Design
     ... erzaehler FIGUR               Erzaehler spricht die Figur
Regler (book.json stimmen_regler): --eigene-stimme-ab M:SS  --kandidaten N  --runden N  --probe-max-s S
     --tempo LG=Z/S  --herkunft eigen|katalog|standard  --auto an|aus  --archiv-abstand D  --katalog-auto an|aus  --erzwingen FIGUR  --keine FIGUR  --automatik FIGUR (Override weg)
Exit: 0 fertig, 2 Stopp, 3 Mensch, 1 Fehler.
"""
import argparse
import hashlib
import importlib.util
import json
import os
import re
import shutil
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from config import config
from pipeline import bestellung, charakter, gate, manifest, mock, status, trennung
from pipeline import qwen_design as QD
from pipeline import s410_casting as s410
from pipeline import voice_registry as vr

STAGE = "410"
SCHEMA = 1
# Sprechtempo Zeichen/s inkl. Satzpausen: Hoerspielspuren 530 aller Werke, Stand 13.12.2026 (de 633 min, en 243 min)
TEMPO_STD = {"de": 13.3, "en": 13.7}
TEMPO_SONST = 13.5
REGLER_STD = {"eigene_stimme_ab": 30.0, "kandidaten": 3, "runden": 2, "probe_max_s": 30.0, "tempo": {},
              "katalog_auto": False, "katalog_schwelle": 70, "erzwingen": [], "keine": [],
              "herkunft": None, "auto": False, "archiv_abstand": 0.30}
ERZ = QD.ERZAEHLER                                     # Erzaehler als Rolle im Lauf (Name wie in 420)
# Grundton-Bereich je Steckbrief (Hz). Archiv 13.12.2026: Maenner 87-198, Frauen 176-338, Kinder 153-333
TONHOEHE = {"m": (65, 200, "Maennerstimme"), "w": (150, 340, "Frauenstimme"), "kind": (150, 235, "Kinderstimme")}
# Kind: CK (13.12.2026) hat Alice (279/338 Hz) und alle bisherigen Kinderstimmen k_* verworfen, "Frequenzbereich meiden":
# k_03-k_06 liegen bei 240-338 Hz -> Grenze darunter. (k_01/k_02 mit 153-214 Hz sind nur als Stimme gesperrt.)
# archiv_abstand: Startwert. Dieselbe Stimme de/en liegt im Median bei 0,23, die naechste fremde Archivstimme bei 0,30;
# noch nicht am Gehoer geeicht.
SPRACHE_P_MIN = 0.90        # saubere Archivclips: p 0,957-0,995 und CER <= 0,02 (Stichprobe 24 Clips, 13.12.2026)
SPRACHE_CER_MAX = 0.15
KATALOG_VERSUCHE = 3        # so viele passende Katalogstimmen gehen hoechstens in die Sprachpruefung
BEGLEITSATZ_MAX = 60        # kurzer Einschub des Erzaehlers ("sagte er") unterbricht eine Passage nicht
# Kosten aus tools/qwen_stimmen/kosten_log.jsonl (26.11.2026, L40S): Anlauf, s je Design-, Klon- und Probenclip
S_ANLAUF, S_DESIGN, S_KLON, S_PROBE = 90.0, 8.4, 5.6, 9.0
OFFEN = ("vorschlag", "mensch")


# ============================================================ Ablage, Regler
def pfad(werk):
    return config.work_path(werk, "410_stimmen")


def _json(p, leer=None):
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return leer


def laden(werk):
    return _json(pfad(werk))


def _schreiben(werk, d):
    d["datum"] = status.jetzt()
    manifest.json_atomar(pfad(werk), d, indent=1)


def offene(werk):
    """Figuren mit Vorschlag, ueber den noch niemand entschieden hat (Gate 410)."""
    return sorted(f for f, x in ((laden(werk) or {}).get("figuren") or {}).items() if x.get("status") in OFFEN)


def regler(roh):
    r = json.loads(json.dumps(REGLER_STD))
    r.update({k: v for k, v in (roh.get("stimmen_regler") or {}).items() if k in REGLER_STD and v is not None})
    return r


def sekunden(t):
    """'0:30' | '1:05' | '45' -> Sekunden."""
    t = str(t).strip().replace(",", ".")
    if ":" in t:
        m, s = t.split(":", 1)
        return int(m) * 60 + float(s)
    return float(t)


def regler_anwenden(rg, a):
    rg = json.loads(json.dumps(rg))
    for k in ("eigene_stimme_ab", "kandidaten", "runden", "probe_max_s", "katalog_auto", "katalog_schwelle", "auto",
              "archiv_abstand"):
        if a.get(k) is not None:
            rg[k] = a[k]
    if a.get("herkunft"):
        if a["herkunft"] not in ("eigen", "katalog", "standard"):
            raise ValueError("Stimmenherkunft: eigen | katalog | standard")
        rg["herkunft"] = None if a["herkunft"] == "standard" else a["herkunft"]
    if ERZ in (a.get("erzwingen") or []) + (a.get("keine") or []):
        raise ValueError("Der Erzaehler hat keine Schranke")
    for lg, v in (a.get("tempo") or {}).items():
        rg["tempo"][lg] = float(v)
    for k, gegen in (("erzwingen", "keine"), ("keine", "erzwingen")):
        for f in a.get(k) or []:
            rg[gegen] = [x for x in rg[gegen] if x != f]
            if f not in rg[k]:
                rg[k].append(f)
    for f in a.get("automatik") or []:
        rg["erzwingen"], rg["keine"] = ([x for x in rg[k] if x != f] for k in ("erzwingen", "keine"))
    if not (0 <= float(rg["eigene_stimme_ab"]) <= 3600 and 1 <= int(rg["kandidaten"]) <= 6
            and 1 <= int(rg["runden"]) <= 4 and 5 <= float(rg["probe_max_s"]) <= 60
            and 0 <= float(rg["katalog_schwelle"]) <= 100 and 0 <= float(rg["archiv_abstand"]) <= 0.6 and all(5 <= float(v) <= 30 for v in rg["tempo"].values())):
        raise ValueError("Regler: eigene_stimme_ab 0–60 min, Kandidaten 1–6, Runden 1–4, Probe 5–60 s, "
                         "Tempo 5–30 Zeichen/s, Archiv-Abstand 0–0,6")
    return rg


def tempo(rg, lg):
    return float((rg.get("tempo") or {}).get(lg) or TEMPO_STD.get(lg) or TEMPO_SONST)


# ============================================================ 420: Sprechzeit, Kapitel, Passage
def figuren_420(a420, sprachen, rg):
    """-> {figur: {sprechzeit {lg: s}, kapitel [..]}}, laengste Sprechzeit zuerst."""
    from pipeline import s420_sprecher as s420
    out = {}
    for tid, je in (a420.get("saetze") or {}).items():
        for lg in sprachen:
            for x in (je.get(lg) or {}).get("seg") or []:
                f = x.get("s")
                if f and f != s420.ERZ:
                    e = out.setdefault(f, {"sprechzeit": {l: 0.0 for l in sprachen}, "kapitel": set()})
                    e["sprechzeit"][lg] += len(x.get("t") or "") / tempo(rg, lg)
                    e["kapitel"].add(tid[:4])
    for e in out.values():
        e["sprechzeit"] = {lg: round(s, 1) for lg, s in e["sprechzeit"].items()}
        e["kapitel"] = sorted(e["kapitel"])
    return dict(sorted(out.items(), key=lambda x: (-max(x[1]["sprechzeit"].values()), x[0])))


def _deckeln(t, n):
    """Text auf n Zeichen, moeglichst am Satzende, sonst am Wortende."""
    t = " ".join(t.split())
    if len(t) <= n:
        return t
    kurz = t[:n]
    enden = [m.end() for m in re.finditer(r"[.!?…][\"“”«»’']*(?=\s|$)", kurz)]
    if enden and enden[-1] >= n * 0.4:
        return kurz[:enden[-1]]
    return kurz.rsplit(" ", 1)[0]


def passage(a420, figur, lg, max_zeichen):
    """Laengste zusammenhaengende Rede der Figur (ein Kapitel; kurze Begleitsaetze unterbrechen nicht)."""
    from pipeline import s420_sprecher as s420
    best, akt, kap = [], [], None

    def ab():
        nonlocal best, akt
        if sum(map(len, akt)) > sum(map(len, best)):
            best = akt
        akt = []
    for tid, je in (a420.get("saetze") or {}).items():
        if tid[:4] != kap:
            ab()
            kap = tid[:4]
        for x in (je.get(lg) or {}).get("seg") or []:
            t = (x.get("t") or "").strip()
            if x.get("s") == figur:
                akt.append(t)
            elif t and not (x.get("s") == s420.ERZ and len(t) <= BEGLEITSATZ_MAX):
                ab()
    ab()
    return _deckeln(" ".join(best), int(max_zeichen))


def moment(werk, figur, lg, ausser):
    """Kurze Stelle mit Regieanweisung aus 430 (falls 430 schon lief), nicht Teil der Passage."""
    r = _json(config.work_path(werk, "430_fish_regie")) or {}
    bt = [x for x in ((r.get("sprachen") or {}).get(lg) or {}).get("beitraege") or []
          if x.get("fig") == figur and x.get("anweisung") and 20 <= len(x.get("text") or "") <= 160
          and x["text"] not in ausser]
    bt.sort(key=lambda x: (not re.search(r"[!?]", x["text"]), -len(x["text"])))
    return bt[0]["text"] if bt else None


# ============================================================ Design-Prompt
_ERLAUBT = {"British", "English", "German", "Scottish", "Irish", "American", "Cockney", "French", "Received",
            "Pronunciation", "Standard", "High", "Victorian", "Oxford", "I"}
_WIE = re.compile(r"(?:,\s*)?\b(?i:sounds?\s+like|like|similar\s+to|reminiscent\s+of|in\s+the\s+(?:style|manner|vein)\s+of|"
                  r"à\s+la|a\s+la|imitating|as\s+(?:played|voiced|spoken)\s+by|modell?ed\s+on|inspired\s+by)\s+"
                  r"(?:the\s+(?:actor|actress|voice\s+of|singer)\s+)?[A-Z][^,.;!?]*")
_NAME = re.compile(r"\b[A-Z][\w’'-]+(?:\s+(?:(?:de|von|van|der|el|al|Mc|O')\s+)?[A-Z][\w’'.-]+)+")


def namensfilter(text):
    """Vergleiche mit Personen und Eigennamen aus der Beschreibung nehmen. -> (text, entfernt [..]).
    Auch Figurennamen fallen weg: Das Modell braucht sie nicht, und manche sind zugleich historische Personen."""
    weg = []

    def wie(m):
        weg.append(m.group(0).strip(" ,"))
        return ""

    def name(m):
        vorn, t = "", m.group(0)
        if not m.string[:m.start()].strip() or m.string[:m.start()].rstrip()[-1] in ".!?:":
            vorn, t = t.split(" ", 1)                       # Satzanfang ist gross, aber kein Name ("Warm British ...")
            vorn += " "
        if " " not in t or all(w in _ERLAUBT for w in re.findall(r"[\w’'-]+", t)):
            return m.group(0)
        weg.append(t)
        return vorn + "the character"
    t = _NAME.sub(name, _WIE.sub(wie, text or ""))
    t = re.sub(r"\b(the) the\b", r"\1", " ".join(t.split()), flags=re.I)
    return re.sub(r"[,;]+(?=[.;])", "", re.sub(r"\s+([,.;])", r"\1", t)), weg


def _merkmal_text(m):
    """Englische Beschreibung nur aus den Steckbrief-Merkmalen."""
    g = {"w": "female", "m": "male"}.get(m["geschlecht"], "androgynous")
    wer = {"kind": {"w": "A girl of about ten, a real child's voice", "m": "A boy of about ten, a real child's voice"}
           .get(m["geschlecht"], "A child of about ten, a real child's voice")}.get(m["alter"]) \
        or f"{vr._EN_ALTER[m['alter']]}, {g}"
    t = [wer[0].upper() + wer[1:] + ".", f"{vr._EN_TON[m['tonlage']].capitalize()} voice"
         + (f", {', '.join(vr._EN_KLANG.get(k, k) for k in m['klangfarbe'])} timbre" if m["klangfarbe"] else "") + "."]
    if m["temperament"]:
        t.append(f"Temperament: {', '.join(vr._EN_TEMP.get(x, x) for x in m['temperament'])}.")
    t.append(f"{vr._EN_TEMPO[m['tempo']].capitalize()} delivery.")
    return " ".join(t)


def beschreibung_de(m, kurz=""):
    m = vr.normalisieren(m)
    t = [{"w": "weiblich", "m": "männlich"}.get(m["geschlecht"], "neutral"), f"Alter {m['alter']}",
         f"Tonlage {m['tonlage']}"] + m["klangfarbe"] + m["temperament"]
    return ", ".join(t) + (f" – {kurz}" if kurz else "")


_HOEHE = re.compile(r"\b(?:(?:very|slightly|somewhat|rather)\s+)?(?:(?:high|low)(?:er)?[- ]pitched|shrill|squeaky|piping|"
                    r"(?:high|low|deep)(?=(?:,\s*|\s+)(?:and\s+)?(?:[\w-]+(?:,\s*|\s+)(?:and\s+)?){0,4}voice))\b,?\s*", re.I)


def ohne_hoehe(text):
    """Hoehenangaben aus der Beschreibung nehmen: Nach einem Tonhoehen-Verstoss widersprechen sie dem Hinweis."""
    t = _HOEHE.sub("", text)
    t = re.sub(r"\b(A|a) (?=[aeiou])", r"\1n ", re.sub(r"\b([Aa]) and ", r"\1 ", t))
    return " ".join(t.split())


def prompt_bauen(sb, notiz="", hinweise=(), vorgabe=None, profil=None):
    """-> (prompt_en, entfernte Namen). Notiz steht vorn und hat Vorrang."""
    m = vr.normalisieren(sb.get("merkmale"))
    basis, weg = namensfilter(vorgabe or sb.get("stimm_beschreibung_en") or "")
    if len(basis) < 20:
        basis = _merkmal_text(m)
    elif m["geschlecht"] in "wm":
        basis = f"{'Female' if m['geschlecht'] == 'w' else 'Male'} voice. {basis}"
    if m["alter"] == "kind" or any(h.startswith("Unmistakably") for h in hinweise):
        basis = ohne_hoehe(basis)
    if "farbe" in ((profil or {}).get("hand") or []):
        basis = charakter.ohne_farbe(basis)
    if m["alter"] == "kind":
        basis += " A real child's natural, medium speaking pitch around 200 Hz, never high, squeaky or shrill."
    teile = []
    if notiz:
        n, w2 = namensfilter(notiz)
        weg += w2
        teile.append(f"DIRECTOR'S NOTE (highest priority, previous attempt was rejected): {n[:300]}.")
    farbe = charakter.farb_satz(profil)
    if farbe:                                          # Klangfarbe gibt das Profil vor, nicht der Nachbar
        hinweise = [h.replace(" and brighter", "").replace(" and darker", "") for h in hinweise]
    teile += [basis[:780]] + ([farbe] if farbe else []) + sorted(hinweise, key=lambda h: not h.startswith("Unmistakably"))[:4]
    return QD.prompt_voll(" ".join(teile)), weg


def hinweise_aus(kandidaten):
    """Verstoesse der besten Kandidaten einer Runde -> englische Hinweise fuer die naechste."""
    out = []
    for k in kandidaten:
        ton = next((v for v in k.get("verstoesse") or [] if v["art"] == "tonhoehe"), None)
        for v in k.get("verstoesse") or []:
            if v["art"] == "tonhoehe":
                h = {"m": "Unmistakably an adult man: clearly lower pitch, around 120 Hz, masculine resonance.",
                     "w": f"Unmistakably an adult woman: clearly {'higher' if v['zu_tief'] else 'lower'} pitch, around 210 Hz.",
                     "kind": "Unmistakably a real child with a natural, relaxed speaking voice around 200 Hz"
                             + ("." if v["zu_tief"] else ": clearly lower than before, never squeaky or shrill.")}[v["soll"]]
            elif v["art"] == "archiv":
                h = "A highly individual, distinctive voice with an unusual timbre, unlike a typical audiobook narrator."
            elif v["art"] == "abstand" and ton:            # Richtung gibt die Tonhoehe vor, nicht der Nachbar
                h = "It must have a clearly different timbre than the other voices in this book."
            elif v["art"] == "abstand":
                hoch = (v.get("f0") or 0) >= (v.get("f0_andere") or 0)
                h = (f"It must be clearly {'higher and brighter' if hoch else 'lower and darker'} than "
                     f"{'another' if v['zu'] != 'Erzaehler' else 'the narrator'} voice"
                     + (f" at about {v['f0_andere']:.0f} Hz" if v.get("f0_andere") else "") + ", with a different timbre.")
            elif v["art"] == "sprache":
                h = (f"Speaks clear, native, accent-free {QD.SPRACHEN.get(v['lg'], v['lg'])} "
                     "with precise articulation.")
            else:
                continue
            if h not in out:
                out.append(h)
    return out


# ============================================================ Kontext, Messung
def _modul_da(name):
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


def _abstand(a, b):
    c = QD._cos(a, b)
    return None if c is None else round(1 - c, 3)


def _archiv_emb(name):
    if not name:
        return {}
    e = (_json(os.path.join(vr.STIMMEN_DIR, name, "steckbrief.json")) or {}).get("speaker_embedding") or {}
    return {lg: v for lg, v in e.items() if isinstance(v, list)}


class Ctx:
    """Alles, was Plan und Lauf gemeinsam lesen (kostet nichts, schreibt nichts)."""

    def __init__(self, werk, rg=None):
        from pipeline import fish_motor
        from pipeline import s420_sprecher as s420
        self.werk, self.b = werk, bestellung.lesen(werk)
        self.roh = self.b.roh
        self.rg = rg or regler(self.roh)
        self.sprachen = sorted(self.b.audiosprachen())
        self.anker = QD.ANKER if QD.ANKER in self.sprachen else (self.sprachen[0] if self.sprachen else QD.ANKER)
        self.casting = s410.laden(werk) or {}
        self.casting_frei = s410.freigegeben(self.casting)
        self.crg = s410._regler(self.roh)
        self.a420 = s420.laden(werk) or {}
        self.reg, self.std = vr.laden(), s410._standard()
        ziele, _u = s410._ziele(self.b)
        self.hoerspiel = {lg: st for lg, je in ziele.items() for st, inh in je.items() if "hoerspiel" in inh}
        self.audio = {lg: self.hoerspiel.get(lg) or sorted(je)[0] for lg, je in ziele.items() if je}
        self.engine = {lg: fish_motor.engine(self.roh, lg, st) for lg, st in self.audio.items()}
        self.herkunft = self.rg.get("herkunft") or ("eigen" if fish_motor.ist_kundenwerk(self.b) else "katalog")
        self.erz = {}
        for lg in self.sprachen:
            je = (self.casting.get("rollen") or {}).get(lg) or {}
            bs = je.get(self.hoerspiel.get(lg)) or (je[sorted(je)[0]] if je else {})
            self.erz[lg] = (bs.get("erzaehler") or {}).get("stimme")
        self.figuren = figuren_420(self.a420, self.sprachen, self.rg) if self.hoerspiel else {}
        sb = self.casting.get("steckbriefe") or {}
        self.sb, _f, _o = s410._abgleich(sb, list(self.figuren))
        ich = (sb.get("erzaehler") or {})
        ich = str(ich.get("ich_figur") or "").casefold() if ich.get("erzaehlform") == "ich" else ""
        self.figuren = {f: x for f, x in self.figuren.items() if f.casefold() != ich}     # Ich-Figur = Erzaehler (410)
        if self.audio:                                 # Erzaehler zuerst: alle anderen halten Abstand zu ihm
            if not self.hoerspiel:                     # Hoerbuch: kein 420, der Erzaehler spricht alles
                data = _json(config.work_path(werk, "400_regie")) or {}
                self.a420 = {"saetze": {t: {lg: {"seg": [{"t": x[lg], "s": ERZ}]} for lg in self.sprachen if x.get(lg)}
                                        for t, x in (data.get("content") or {}).items()}}
            z, kap = {lg: 0.0 for lg in self.sprachen}, set()
            for tid, je in (self.a420.get("saetze") or {}).items():
                kap.add(tid[:4])
                for lg in self.sprachen:
                    z[lg] += sum(len(s.get("t") or "") for s in (je.get(lg) or {}).get("seg") or []
                                 if s.get("s") == ERZ) / tempo(self.rg, lg)
            self.figuren = {ERZ: {"sprechzeit": {lg: round(s, 1) for lg, s in z.items()}, "kapitel": sorted(kap)},
                            **self.figuren}
            self.sb[ERZ] = dict(sb.get("erzaehler") or {}, name=ERZ)
        self.profil = {f: charakter.von(self.crg, f, self.sb.get(f)) for f in self.figuren}
        for f, c in self.profil.items():               # Farbe von Hand gilt auch fuer Katalogsuche und Beschreibung
            if "farbe" in (c.get("hand") or []) and (self.sb.get(f) or {}).get("merkmale"):
                self.sb[f] = dict(self.sb[f], merkmale=dict(self.sb[f]["merkmale"], klangfarbe=c["farbe"]))
        self.schwelle = float(trennung.regel()["ecapa"]["clip"]["schwelle_cosdist"])
        self._emb = {}

    def sichtbar(self, s):
        return vr.sichtbar_fuer(s, self.b.mandant, self.werk, self.roh.get("reihe"))

    def emb(self, name):
        if name not in self._emb:
            self._emb[name] = _archiv_emb(name)
        return self._emb[name]

    def f0(self, name):
        return (self.reg.get(name) or self.std.get(name) or {}).get("grundton_hz")

    def f0_lg(self, name):
        s = self.reg.get(name) or {}
        return {"de": s.get("grundton_hz"), "en": s.get("grundton_en_hz")}

    def bestand(self, f):
        """Stimme, die dieser Lauf nicht anfasst: Vorgabe von Hand bzw. freigegebenes Casting (H-6)."""
        if f == ERZ:
            return self.erz.get(self.anker) if all(self.erz.get(lg) for lg in self.sprachen) else None
        v = (self.crg.get("figuren") or {}).get(f)
        if v and v != s410.NEU:
            return v
        if self.casting_frei:
            for je in (self.casting.get("rollen") or {}).values():
                for bs in je.values():
                    for e in bs.get("ensemble") or []:
                        if e.get("figur") == f and e.get("stimme"):
                            return e["stimme"]
        return None

    def statist(self, f, x):
        """Entschiedener Statist: von Hand bzw. im freigegebenen Casting. Nur die Schranke dieses Laufs -> bleibt offen."""
        if self.casting_frei:
            return any(s.get("figur") == f for je in (self.casting.get("rollen") or {}).values() for bs in je.values()
                       for s in bs.get("statisten") or [])
        return f in self.crg["statisten"] and not x.get("statist_lauf")

    def ueber(self, f):
        if f == ERZ or f in self.rg["erzwingen"]:
            return True
        return f not in self.rg["keine"] and \
            max(self.figuren[f]["sprechzeit"].values()) >= float(self.rg["eigene_stimme_ab"])

    def eingang(self, f, notiz=""):
        sb = self.sb.get(f) or {}
        farbe = self.profil.get(f, {}).get("farbe")    # Sprechweise/Auftreten wirken erst in Fish -> kein neuer Entwurf
        return manifest.hash_obj({**({"h": "eigen"} if self.herkunft == "eigen" else {}), **({"c": farbe} if farbe else {}),
                                  "m": sb.get("merkmale"), "b": sb.get("stimm_beschreibung_en"), "n": notiz,
                                  "s": self.sprachen, "e": None if f == ERZ else self.erz, "u": self.ueber(f), "k": f in self.rg["keine"],
                                  "r": [self.rg[k] for k in ("kandidaten", "runden", "katalog_schwelle")],
                                  "d": (self.crg.get("design_prompt") or {}).get(f), "ecapa": self.schwelle})


def tonhoehe(ctx, f, f0_lg):
    """Grundton je Sprache gegen Geschlecht/Alter des Steckbriefs. Neutral oder unbekannt -> keine Pruefung."""
    roh = (ctx.sb.get(f) or {}).get("merkmale")
    if not roh:
        return []
    m = vr.normalisieren(roh)
    soll = "kind" if m["alter"] == "kind" else m["geschlecht"]
    if soll not in TONHOEHE:
        return []
    u, o, name = TONHOEHE[soll]
    return [{"art": "tonhoehe", "lg": lg, "wert": hz, "soll": soll, "zu_tief": hz < u,
             "text": f"{lg}: Tonhoehe {hz:.0f} Hz passt nicht zu einer {name} ({u}–{o} Hz)"}
            for lg, hz in (f0_lg or {}).items() if hz and lg in ctx.sprachen and not u <= hz <= o]


def archiv_naechste(ctx, embs, ohne=()):
    """Aehnlichste Archivstimme, mit der ein Entwurf verwechselbar waere. Eigens entworfene Stimmen gegen das ganze
    Archiv, sonst nur gegen Stimmen, die anderen exklusiv gehoeren. -> Verstoesse."""
    out = []
    for lg in ctx.sprachen:
        best = None
        for n, s in ctx.reg.items():
            if n in ohne or s.get("status") == "abgelehnt":
                continue
            offen = ctx.sichtbar(s)
            if ctx.herkunft != "eigen" and offen:
                continue
            d = _abstand(embs.get(lg), ctx.emb(n).get(lg))
            if d is not None and (best is None or d < best[0]):
                best = (d, n if offen else "Exklusivstimme eines anderen Werks")
        if best and best[0] < float(ctx.rg["archiv_abstand"]):
            out.append({"art": "archiv", "lg": lg, "zu": best[1], "wert": best[0],
                        "text": f"{lg}: aehnelt einer Archivstimme ({best[1]}, {best[0]:.2f} < "
                                f"{float(ctx.rg['archiv_abstand']):.2f})"})
    return out


def messen(ctx, f, embs, f0, gewaehlt, sprache, f0_lg=None):
    """Pruefung einer Stimme fuer Figur f. gewaehlt {figur: {embs, f0}}; sprache {lg: ergebnis}.
    -> (messwerte {lg: ..}, verstoesse [..], unklar [..])."""
    mw, verst, unklar = {}, tonhoehe(ctx, f, f0_lg), []
    erz = gewaehlt.get(ERZ)                            # vorgeschlagener Erzaehler, sonst der besetzte
    kap = set(ctx.figuren[f]["kapitel"])
    for lg in ctx.sprachen:
        e_erz = None if f == ERZ else _abstand(embs.get(lg), (erz["embs"] if erz else ctx.emb(ctx.erz.get(lg))).get(lg))
        nah = None
        for g, x in gewaehlt.items():
            if g in (f, ERZ) or not kap & set((ctx.figuren.get(g) or {}).get("kapitel") or []):
                continue
            d = _abstand(embs.get(lg), x["embs"].get(lg))
            if d is None:
                unklar.append(f"{lg}: Abstand zu {g} nicht messbar")
            elif nah is None or d < nah["d"]:
                nah = {"figur": g, "d": d, "f0": x.get("f0")}
        if e_erz is None and f != ERZ and (erz or ctx.erz.get(lg)):   # noch offener Erzaehler: misst sich selbst daran
            unklar.append(f"{lg}: Abstand zum Erzaehler nicht messbar (kein Stimmabdruck)")
        for d, zu, fa in ((e_erz, "Erzaehler", erz["f0"] if erz else ctx.f0(ctx.erz.get(lg))),
                          ((nah or {}).get("d"), (nah or {}).get("figur"), (nah or {}).get("f0"))):
            if d is not None and d < ctx.schwelle:
                verst.append({"art": "abstand", "lg": lg, "zu": zu, "wert": d, "f0": f0, "f0_andere": fa,
                              "text": f"{lg}: zu nah an {zu} ({d:.2f} < {ctx.schwelle:.2f})"})
        sp = sprache.get(lg)
        if not sp or sp.get("fehler"):
            unklar.append(f"{lg}: Sprachpruefung ohne Ergebnis")
        elif not sp["ok"]:
            verst.append({"art": "sprache", "lg": lg, "wert": sp.get("p"),
                          "text": f"{lg}: Sprache unsicher (erkannt {sp.get('top')}, p {sp.get('p')}, "
                                  f"Textabweichung {sp.get('cer')})"})
        mw[lg] = {"erzaehler": e_erz, "naechste": nah and {"figur": nah["figur"], "d": nah["d"]}, "sprache": sp}
        d_p = _abstand(embs.get(lg), embs.get(ctx.anker)) if lg != ctx.anker else None
        if d_p is not None and d_p >= ctx.schwelle:
            unklar.append(f"{lg}: Referenz klingt nicht wie dieselbe Person wie {ctx.anker} ({d_p:.2f})")
    return mw, verst, unklar


def sprache_pruefen(werk, jobs):
    """jobs {lg: [(key, wav, soll)]} -> {key: {top, p, cer, ok}}. Whisper wie 520 (unter 20 Clips lokal, 0 $)."""
    from pipeline import s520_audio_pruefung as s520
    out = {}
    for lg, js in jobs.items():
        if mock.aktiv():
            out.update({k: {"top": lg, "p": 1.0, "cer": 0.0, "ok": True, "mock": True} for k, _w, _s in js})
            continue
        erg = s520.sprache([(k, w) for k, w, _s in js], werk, lg, "modal", STAGE, "messung") if js else {}
        for k, _w, soll in js:
            r = erg.get(k) or {"fehler": "kein Ergebnis"}
            if r.get("fehler"):
                out[k] = {"fehler": r["fehler"], "ok": False}
                continue
            c = s520.cer(soll, r.get("text"))
            out[k] = {"top": r.get("top"), "p": r.get("p"), "cer": c,
                      "ok": r.get("top") == lg and float(r.get("p") or 0) >= SPRACHE_P_MIN and c < SPRACHE_CER_MAX}
    return out


def _datei_hash(p):
    with open(p, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()[:20]


def sprache_katalog(werk, name, clips, reg):
    """Sprachpruefung einer Archivstimme; Ergebnis je Datei-Hash im Archiv gemerkt (gilt fuer alle Werke)."""
    p = os.path.join(vr.STIMMEN_DIR, "_sprachpruefung.json")
    cache = _json(p) or {}
    refs = (reg.get(name) or {}).get("referenzen") or {}
    qs = QD._qs()
    keys = {lg: f"{name}/{lg}/{_datei_hash(os.path.join(config.BASE_DIR, w))}" for lg, w in clips.items()}
    jobs = {lg: [(keys[lg], os.path.join(config.BASE_DIR, w), (refs.get(lg) or {}).get("text") or qs.ref_text(lg))]
            for lg, w in clips.items() if keys[lg] not in cache}
    if jobs:
        neu = sprache_pruefen(werk, jobs)
        cache.update(neu)
        if not mock.aktiv():
            manifest.json_atomar(p, {k: v for k, v in cache.items() if not v.get("fehler")}, indent=1)
    return {lg: cache[k] for lg, k in keys.items()}


# ============================================================ Katalog
def _matrix():
    d = _json(os.path.join(config.BASE_DIR, "tools", "qwen_stimmen", "matrix.json")) or {}
    return {s["id"]: s.get("merkmale") or {} for s in d.get("stimmen") or []}


def katalog_passung(figur_m, s, matrix, neutral_ok=False):
    """0–100 nur ueber Merkmale, die die Stimme kennt. Geschlecht und Kind/Erwachsen sind hart. Alter und Charakter
    stammen bei Qwen-Stimmen aus der Entwurfs-Matrix (Absicht, nicht gehoert) – deshalb entscheidet die Probe."""
    f = vr.normalisieren(figur_m)
    roh = {**(matrix.get(str(s.get("herkunft_matrix") or "").split("__")[0]) or {}),
           **(s.get("entwurf_merkmale") or {}), **(s.get("merkmale") or {})}
    if not roh.get("alter"):
        return 0                                       # Alter unbekannt: Tonlage allein belegt keine Passung
    v = vr.normalisieren(roh)
    if neutral_ok and f["geschlecht"] == "neutral":    # Erzaehler: Geschlecht offen
        f["geschlecht"] = v["geschlecht"]
    if f["geschlecht"] == "neutral" or f["geschlecht"] != v["geschlecht"] \
            or (f["alter"] == "kind") != (v["alter"] == "kind"):
        return 0
    teile = []
    teile.append((30, vr._ordinal(f["alter"], v["alter"], vr.ALTER)))
    if roh.get("tonlage"):
        teile.append((25, vr._ordinal(f["tonlage"], v["tonlage"], vr.TONLAGE)))
    for k, g in (("temperament", 25), ("klangfarbe", 20)):
        if f[k] and v[k]:
            teile.append((g, min(1.0, 2 * vr._jaccard(f[k], v[k]))))      # ein gemeinsames Merkmal zaehlt schon viel
    ges = sum(g for g, _w in teile)
    return round(100 * sum(g * w for g, w in teile) / ges) if ges else 0


def katalog_clips(ctx, name):
    """Referenz je Sprache; None, wenn eine Sprache fehlt oder der Motor die Stimme nicht nutzen darf."""
    out = {}
    for lg in ctx.sprachen:
        ok, info, _g = s410.nutzbar(name, lg, ctx.engine.get(lg) or "chatterbox", ctx.reg, ctx.std)
        if not ok or not info.get("referenz"):
            return None
        out[lg] = info["referenz"]
    return out


def katalog_suchen(ctx, f, gewaehlt, belegt, pruefen=True):
    """Beste passende Archivstimme mit Abstand und bestandener Sprachpruefung -> Auswahl-dict oder None."""
    m = (ctx.sb.get(f) or {}).get("merkmale")
    if not m or ctx.herkunft == "eigen":
        return None
    matrix, treffer = _matrix(), []
    for n, s in ctx.reg.items():
        if n in belegt or not vr.vorschlagbar(s) or not ctx.sichtbar(s):
            continue
        p = katalog_passung(m, s, matrix, f == ERZ)
        if p >= float(ctx.rg["katalog_schwelle"]):
            treffer.append((-p, n))
    versuche = 0
    for p, n in sorted(treffer):
        clips = katalog_clips(ctx, n)
        if not clips:
            continue
        ok_sp = {lg: {"ok": True} for lg in ctx.sprachen}
        _m, verst, unklar = messen(ctx, f, ctx.emb(n), ctx.f0(n), gewaehlt, ok_sp, ctx.f0_lg(n))
        if verst or unklar:                             # "haelt Abstand" heisst gemessen, nicht vermutet
            continue
        x = {"stimme": n, "passung": -p, "clips": clips}
        if not pruefen:
            return x
        if versuche >= KATALOG_VERSUCHE:
            return None
        versuche += 1
        sp = sprache_katalog(ctx.werk, n, clips, ctx.reg)
        if all(v.get("ok") for v in sp.values()):
            return dict(x, sprache=sp)
    return None


# ============================================================ Design (Modal)
def _slug(f):
    return f"{QD.slug(f)[:24]}_{hashlib.sha1(f.encode('utf-8')).hexdigest()[:4]}"


def schaetzen(n_design, n_klon, n_probe, laeufe):
    """Schaetzung $ (L40S-Listenpreis; Clip-Sekunden aus dem Kostenlog 26.11.2026)."""
    s = laeufe * S_ANLAUF + n_design * S_DESIGN + n_klon * S_KLON + n_probe * S_PROBE
    return round(s / 3600 * float(getattr(config, "MODAL_L40S_USD_H", 1.95)), 3)


def kosten_plan(ctx, n_figuren, n_proben_figuren):
    k, L = int(ctx.rg["kandidaten"]), len(ctx.sprachen)
    je = (n_figuren * k, n_figuren * k * (L - 1))
    p = n_proben_figuren * L
    r = int(ctx.rg["runden"])
    return {"usd": schaetzen(*je, p, bool(n_figuren) + bool(p)),
            "usd_max": schaetzen(r * je[0], r * je[1], p, r * bool(n_figuren) + bool(p))}


def _modal(werk, art, jobs):
    """Ein Lauf; Paket heisst nach dem Inhalt -> Wiederholung holt fertige Clips, ohne neu zu rechnen."""
    n = jobs.get("design", []) + jobs.get("klon", [])
    paket = f"w410_{QD.slug(werk)[:30]}_{art}_{manifest.hash_obj(jobs)[:8]}"
    out = os.path.join(config.BASE_DIR, "gpu_qwen", paket, "out")
    fertig = all(os.path.exists(os.path.join(out, j["key"] + e)) for j in n
                 for e in ((".wav", ".emb.json") if jobs.get("embed") else (".wav",)))
    if not fertig:
        out = QD._modal(werk, paket, jobs)
    return paket, out


def entwerfen(ctx, auftraege, runde):
    """auftraege {figur: {prompt, versuch}} -> {figur: [kandidat ..]} (Clips, Grundton; noch ungeprueft)."""
    qs = QD._qs()
    jobs = {"design": [], "klon": [], "embed": True}
    seeds = {}
    for f, a in auftraege.items():
        seeds[f] = [11 * (i + 1) + 100 * int(a.get("versuch") or 0) for i in range(int(ctx.rg["kandidaten"]))]
        for s in seeds[f]:
            k = f"{_slug(f)}__r{runde}_s{s}"
            jobs["design"].append({"key": f"{k}_{ctx.anker}", "instruct": a["prompt"], "text": qs.ref_text(ctx.anker),
                                   "language": QD.SPRACHEN[ctx.anker], "seed": s})
            for lg in ctx.sprachen:
                if lg != ctx.anker:
                    jobs["klon"].append({"key": f"{k}_{lg}", "ref": f"{k}_{ctx.anker}", "ref_text": qs.ref_text(ctx.anker),
                                         "text": qs.ref_text(lg), "language": QD.SPRACHEN[lg], "seed": s})
    paket, out = _modal(ctx.werk, f"r{runde}", jobs)
    erg, sp_jobs = {}, {lg: [] for lg in ctx.sprachen}
    for f, a in auftraege.items():
        for s in seeds[f]:
            k = f"{_slug(f)}__r{runde}_s{s}"
            clips = {lg: os.path.join(out, f"{k}_{lg}.wav") for lg in ctx.sprachen}
            fehlt = [lg for lg, p in clips.items() if not os.path.exists(p)]
            clips = {lg: QD._rel(p) for lg, p in clips.items() if lg not in fehlt}
            f0_lg = {lg: round(vr.grundton(os.path.join(config.BASE_DIR, p)), 1) or None for lg, p in clips.items()}
            erg.setdefault(f, []).append({"id": f"r{runde}_s{s}", "runde": runde, "seed": s, "paket": paket, "key": k,
                                          "prompt": a["prompt"], "clips": clips, "fehlt": fehlt,
                                          "f0": f0_lg.get(ctx.anker), "f0_lg": f0_lg})
            for lg, p in clips.items():
                sp_jobs[lg].append((f"{k}_{lg}", os.path.join(config.BASE_DIR, p), qs.ref_text(lg)))
    sp = sprache_pruefen(ctx.werk, sp_jobs)
    for ks in erg.values():
        for k in ks:
            k["sprache"] = {lg: sp.get(f"{k['key']}_{lg}") for lg in ctx.sprachen}
    return erg


def kand_embs(k):
    out = os.path.join(config.BASE_DIR, "gpu_qwen", k["paket"], "out")
    return {lg: e for lg in k["clips"] if (e := QD._emb(out, f"{k['key']}_{lg}"))}


def kandidat_messen(ctx, f, k, gewaehlt):
    k["messwerte"], k["verstoesse"], k["unklar"] = messen(ctx, f, kand_embs(k), k["f0"], gewaehlt, k.get("sprache") or {},
                                                            k.get("f0_lg") or {ctx.anker: k["f0"]})
    eigene = [n for n, s in ctx.reg.items() if s.get("seed") == k["seed"]
              and (s.get("herkunft_410") or {}).get("paket") == k["paket"]           # schon archiviert: nicht gegen sich
              or ((s.get("herkunft_410") or {}).get("werk"), (s.get("herkunft_410") or {}).get("figur")) == (ctx.werk, f)]
    k["verstoesse"] += archiv_naechste(ctx, kand_embs(k), eigene)
    if k["fehlt"]:
        k["verstoesse"].append({"art": "clip", "text": f"Clip fehlt: {', '.join(k['fehlt'])}"})
    k["bestanden"] = not k["verstoesse"]
    ds = [d for v in k["messwerte"].values() for d in (v["erzaehler"], (v["naechste"] or {}).get("d")) if d is not None]
    k["reserve"] = round(min(ds) - ctx.schwelle, 3) if ds else None
    return k


def _rang(k):
    """Bester zuerst: bestanden, vollstaendig, Sprache ok, groesster kleinster Abstand."""
    return (not k["bestanden"], len(k["fehlt"]), sum(v["art"] != "abstand" for v in k["verstoesse"]),
            -(k["reserve"] if k["reserve"] is not None else -9))


# ============================================================ Probe
def proben_bauen(ctx, d, figuren):
    """Proben fuer die gewaehlten Stimmen in EINEM Modal-Lauf; Cache je Text x Referenz (Wiederholung 0 $)."""
    qs = QD._qs()
    ordner = os.path.join(config.work_dir(ctx.werk), "_probe", "stimmen")
    os.makedirs(ordner, exist_ok=True)
    offen, jobs, dateien = [], [], {}
    for f in figuren:
        x = d["figuren"][f]
        clips = aktuelle_clips(x)
        x["probe"] = {}
        for lg in ctx.sprachen:
            if lg not in clips or not ctx.figuren[f]["sprechzeit"].get(lg):
                continue
            text = passage(ctx.a420, f, lg, float(ctx.rg["probe_max_s"]) * tempo(ctx.rg, lg))
            quelle = os.path.join(config.BASE_DIR, clips[lg])
            h_ref = _datei_hash(quelle)
            ref_text = (((ctx.reg.get(x.get("stimme")) or {}).get("referenzen") or {}).get(lg) or {}).get("text") \
                if x["entscheidung"] == "katalog" else None
            x["probe"][lg] = {}
            for art, t in (("passage", text), ("moment", moment(ctx.werk, f, lg, text))):
                if not t:
                    continue
                key = hashlib.sha256(f"{h_ref}|{lg}|{t}".encode("utf-8")).hexdigest()[:20]
                ziel = os.path.join(ordner, key + ".wav")
                x["probe"][lg][art] = {"datei": QD._rel(ziel), "text": t}
                if not os.path.exists(ziel):
                    ref = f"ref_{h_ref}.wav"
                    dateien[ref] = quelle
                    jobs.append({"key": key, "ref": ref, "ref_text": ref_text or qs.ref_text(lg), "text": t,
                                 "language": QD.SPRACHEN[lg], "seed": 11})
                    offen.append((key, ziel))
    if not jobs:
        return
    jobs = list({j["key"]: j for j in jobs}.values())
    paket = f"w410_{QD.slug(ctx.werk)[:30]}_probe_{manifest.hash_obj(jobs)[:8]}"
    pd = os.path.join(config.BASE_DIR, "gpu_qwen", paket)
    os.makedirs(pd, exist_ok=True)
    for n, q in dateien.items():
        shutil.copyfile(q, os.path.join(pd, n))
    out = QD._modal(ctx.werk, paket, {"design": [], "klon": jobs, "embed": False})
    for key, ziel in offen:
        q = os.path.join(out, key + ".wav")
        if os.path.exists(q):
            shutil.copyfile(q, ziel)
    for f in figuren:                                  # fehlende Probe nicht als vorhanden zeigen
        for je in d["figuren"][f]["probe"].values():
            for p in je.values():
                p["fehlt"] = not os.path.exists(os.path.join(config.BASE_DIR, p["datei"]))


def gewaehlter(x):
    return next((k for k in x.get("kandidaten") or [] if k["id"] == x.get("gewaehlt")), None)


def aktuelle_clips(x):
    return (x.get("clips") or {}) if x.get("entscheidung") == "katalog" else (gewaehlter(x) or {}).get("clips") or {}


def _belegung(ctx, d):
    """Schon gewaehlte Stimmen (Bestand + Vorschlaege) -> ({figur: {embs, f0, stimme}}, {Stimmen})."""
    g = {}
    for f in ctx.figuren:
        x = (d["figuren"].get(f) or {})
        n = ctx.bestand(f) if x.get("status") not in OFFEN else None
        if n or (x.get("entscheidung") == "katalog" and x.get("status") in OFFEN):
            n = n or x["stimme"]
            embs = {lg: ctx.emb(ctx.erz[lg]).get(lg) for lg in ctx.sprachen} \
                if f == ERZ and x.get("status") not in OFFEN else ctx.emb(n)         # Erzaehler je Sprache
            g[f] = {"embs": embs, "f0": ctx.f0(n), "stimme": n}
        elif x.get("status") in OFFEN and gewaehlter(x):
            k = gewaehlter(x)
            g[f] = {"embs": kand_embs(k), "f0": k["f0"], "stimme": None}
    return g, {v["stimme"] for v in g.values() if v["stimme"]} | {n for n in ctx.erz.values() if n}


def _ausgabe_hash(x):
    k = gewaehlter(x)
    return manifest.hash_obj({"e": x.get("entscheidung"), "s": x.get("stimme"),
                              "k": k and [k["paket"], k["key"], k["clips"]]})


# ============================================================ Voraussetzungen
def vorpruefen(ctx, alt=None):
    """Stopps des Stimmen-Laufs als Gate-Pruefungen. Schreibt status.json nicht: Ein falsch gestarteter Lauf soll ein
    schon freigegebenes 410 nicht anhalten; das Ergebnis steht in 410_stimmen.json und im Monitor."""
    g = gate.Gate(ctx.werk, STAGE, ruecksprung="410")
    g.pflicht("audiosprachen", bool(ctx.sprachen), ruecksprung="095", text="Bestellung nennt mind. eine Audiosprache")
    if not ctx.audio:
        return g
    if ctx.hoerspiel:
        z = status.zustand(ctx.werk, "420")
        g.pflicht("gate_420", z in status.FREI, wert=z, ruecksprung="420", text=f"Gate 420 frei – Sprecherzuordnung ({z})")
        g.pflicht("figuren_420", len(ctx.figuren) > 1, ruecksprung="420", text="420 nennt sprechende Figuren")
    g.pflicht("steckbriefe", bool((ctx.casting.get("steckbriefe") or {}).get("figuren" if ctx.hoerspiel else "erzaehler")),
              text="Steckbriefe vorhanden – sonst 410 einmal normal laufen lassen")
    ohne = [lg for lg in ctx.sprachen if not ctx.erz.get(lg)]
    alle = len(ohne) == len(ctx.sprachen)              # ganz offen -> der Lauf schlaegt ihn vor
    g.pflicht("erzaehler", not ohne or (alle and bool(ctx.sb.get(ERZ, {}).get("merkmale"))), wert=ohne,
              text="Erzaehler je Sprache besetzt" if not ohne else
              "Erzaehler offen – der Lauf schlaegt ihn vor" + ("" if ctx.sb.get(ERZ, {}).get("merkmale") else " (Steckbrief fehlt)")
              if alle else f"Erzaehler je Sprache besetzt – fehlt: {', '.join(ohne)} (in der Besetzung waehlen)")
    motor = sorted(lg for lg, e in ctx.engine.items() if e not in ("fish", "chatterbox"))
    g.pflicht("motor", not motor, wert=motor, ruecksprung="095",
              text="Motor Fish oder Chatterbox (Qwen-Referenz nutzbar)" + (f" – nicht: {', '.join(motor)}" if motor else ""))
    kein_text = [lg for lg in ctx.sprachen if lg not in QD.SPRACHEN]
    g.pflicht("referenztext", not kein_text, wert=kein_text,
              text="Referenztext je Sprache" + (f" – fehlt: {', '.join(kein_text)}" if kein_text else ""))
    if not mock.aktiv():
        fehlt = [m for m in ("modal", "faster_whisper") if not _modul_da(m)]
        g.pflicht("werkzeug", not fehlt, wert=fehlt, text="Modal und Whisper vorhanden" + (f" – fehlt: {', '.join(fehlt)}" if fehlt else ""))
        from pipeline import eu_modus
        try:
            eu_modus.modal_pruefen(ctx.werk)
        except eu_modus.EUModusSperre as e:
            g.pflicht("eu_modus", False, text=str(e))
    st = status.laden(ctx.werk)["stages"]
    n = sum(((st.get(s) or {}).get("metriken") or {}).get("modus") == "mock" for s in ("400", "420")) \
        + bool((alt or {}).get("mock")) + bool((ctx.casting.get("steckbriefe") or {}).get("_mock"))
    g.mock(n)
    return g


def _leer(ctx, alt):
    d = alt if alt and alt.get("schema") == SCHEMA else {"schema": SCHEMA, "werk": ctx.werk, "figuren": {}}
    d.update(sprachen=ctx.sprachen, regler=ctx.rg, schwelle_ecapa=ctx.schwelle, mock=mock.aktiv())
    return d


def sortieren(ctx, d, nur=()):
    """Sprechzeit und Entscheidung je Figur eintragen. -> Figuren, die (neu) eine Stimme brauchen."""
    offen = []
    d["figuren"] = {f: d["figuren"].get(f) or {} for f in ctx.figuren}      # nur, was 420 noch kennt
    for f, i in ctx.figuren.items():
        x = d["figuren"][f]
        x.update(sprechzeit=i["sprechzeit"], kapitel=i["kapitel"], ueber=ctx.ueber(f),
                 override="erzwingen" if f in ctx.rg["erzwingen"] else "keine" if f in ctx.rg["keine"] else None)
        best = ctx.bestand(f)
        if best and not x.get("ersetzt_bestand"):          # gesetzt nur durch "neu": Mensch will andere Stimme
            if x.get("status") != "freigegeben" or x.get("stimme") != best:
                x.update(status="bestand", entscheidung="bestand", stimme=best)
            continue
        if x.get("status") == "freigegeben" and x.get("stimme") and aktuelle_clips(x):
            x["status"] = "vorschlag"                  # freigegeben, aber nicht (mehr) besetzt -> erneut entscheiden
            continue
        if x.get("status") == "bestand" and not best:
            x["status"] = None
        if f in ctx.rg["keine"] or (ctx.statist(f, x) and f not in ctx.rg["erzwingen"] and not x.get("nur_design")
                                    and x.get("status") not in OFFEN):
            x.update(status="erzaehler", entscheidung="erzaehler", stimme=None, eingang=ctx.eingang(f))
            continue
        if nur and f not in nur:
            continue
        if x.get("eingang") == ctx.eingang(f, x.get("notiz") or "") and x.get("status") in OFFEN + ("erzaehler",) \
                and not x.get("unfertig"):
            continue                                                       # Eingang unveraendert -> nichts neu
        offen.append(f)
    return offen


def plan(werk):
    """Sprechzeit, Entscheidung und Kostenschaetzung ohne Lauf (0 $, schreibt nichts) – fuer Monitor und --trocken."""
    ctx = Ctx(werk)
    alt = laden(werk)
    g = vorpruefen(ctx, alt)
    d = json.loads(json.dumps(_leer(ctx, alt)))
    katalog, design = {}, []
    if ctx.audio:
        for f in _ohne_abbruch(ctx, d, sortieren(ctx, d)):
            gew, belegt = _belegung(ctx, d)
            x = d["figuren"][f]
            t = None if x.get("notiz") or x.get("nur_design") else \
                katalog_suchen(ctx, f, {k: v for k, v in gew.items() if k != f}, belegt, pruefen=False)
            if t:
                katalog[f] = t["stimme"]
                x.update(status="vorschlag", entscheidung="katalog", stimme=t["stimme"])
            elif x["ueber"] or x.get("nur_design"):
                x.update(status=None, entscheidung="design")
                design.append(f)
            else:
                x.update(status="erzaehler", entscheidung="erzaehler")
    return {"ctx": ctx, "daten": d, "katalog": katalog, "design": design, "gate": g,
            "kosten": kosten_plan(ctx, len(design), len(design) + len(katalog))}


def _ohne_abbruch(ctx, d, offen):
    for f in offen:                                    # alte Vorschlaege dieser Figuren zaehlen nicht mehr
        d["figuren"][f]["status"] = None
    return offen


def ohne_profil(ctx):
    """Figuren mit Steckbrief, aber ohne Charakterprofil. Freigegebenes Casting bleibt, wie es ist."""
    if ctx.casting_frei or mock.aktiv() or not ctx.hoerspiel:
        return []
    return [f for f in ctx.figuren if f != ERZ and (ctx.sb.get(f) or {}).get("merkmale")
            and "charakter" not in ctx.sb[f] and f not in ctx.rg["keine"]]


def profile_ergaenzen(ctx, d=None):
    """Fehlende Profile per LLM aus dem Buch (Cent-Betrag). Offene Vorschlaege bleiben gueltig. -> neuer Ctx."""
    figs = ohne_profil(ctx)
    if not figs:
        return ctx
    try:
        neu_p = charakter.vorschlagen(ctx.werk, figs, ctx.sb, {f: ctx.figuren[f]["kapitel"] for f in figs}, ctx.crg.get("modell"))
    except Exception as ex:                            # Profil ist Zugabe: ohne geht der Lauf weiter wie bisher
        print(f"[stimmen] Charakterprofile nicht erzeugt: {type(ex).__name__}: {str(ex)[:160]}", flush=True)
        return ctx
    gleich = [f for f, x in ((d or {}).get("figuren") or {}).items()
              if f in ctx.figuren and x.get("eingang") == ctx.eingang(f, x.get("notiz") or "")]
    charakter.ergaenzen(ctx.werk, {f: neu_p.get(f) or {} for f in figs},       # {} = gefragt, keine Antwort: nicht erneut
                         [f for f in figuren_420(ctx.a420, ctx.sprachen, ctx.rg)])
    c2 = Ctx(ctx.werk, ctx.rg)
    for f in gleich:
        d["figuren"][f]["eingang"] = c2.eingang(f, d["figuren"][f].get("notiz") or "")
    if gleich:
        _schreiben(ctx.werk, d)
    print(f"[stimmen] Charakterprofile aus dem Buch: {len(neu_p)}/{len(figs)}", flush=True)
    for f, p in neu_p.items():
        print(f"  {f}: {', '.join(p['farbe'])} / {p['sprechweise']} / {p['auftreten']}", flush=True)
    return c2


def profile(werk, wer=None):
    """Nur Profile vorschlagen, keine Stimmen; Grundhaltungen im Casting nachziehen."""
    from pipeline import s080_mandant
    s080_mandant.darf(werk, "lauf", wer or "pipeline")
    ctx = Ctx(werk)
    if not ohne_profil(ctx):
        raise ValueError("Keine Figur ohne Profil" + (" – Casting ist freigegeben" if ctx.casting_frei else ""))
    c2 = profile_ergaenzen(ctx, laden(werk))
    if c2 is ctx:
        raise ValueError("Charakterprofile nicht erzeugt")
    return s410.main([werk, "--wer", wer or "pipeline"])


def profil_setzen(werk, figur, text, wer=None):
    """Profil einer Figur von Hand ('' = automatisch). Kein neuer Entwurf; die Grundhaltung zieht 410 sofort nach."""
    ctx = Ctx(werk)
    if figur not in ctx.figuren:
        raise ValueError(f"{figur}: nicht in 420")
    if ctx.casting_frei:
        raise ValueError("Casting ist freigegeben – Grundhaltung dort mit Grund aendern")
    c = charakter.lesen(text)
    if figur == ERZ and set(c) - {"farbe"}:
        raise ValueError("Der Erzaehler hat nur eine Klangfarbe, keine Grundhaltung")
    return s410.main([werk, "--wer", wer or "pipeline", f"--charakter={figur}={text or ''}"])


# ============================================================ Lauf
def lauf(werk, wer=None, figuren=(), trocken=False, kosten_freigeben=None, aend=None):
    """-> (exit, daten)."""
    from pipeline import s080_mandant
    wer = wer or "pipeline"
    rg = regler(bestellung.lesen(werk).roh)
    if aend:
        rg = regler_anwenden(rg, aend)
        if not trocken:
            s080_mandant.darf(werk, "entscheiden", wer)
            bestellung.feld_setzen(werk, stimmen_regler=rg)
    if not trocken:
        s080_mandant.darf(werk, "lauf", wer)
    ctx = Ctx(werk, rg)
    fremd = [f for f in list(figuren) + rg["erzwingen"] + rg["keine"] if ctx.figuren and f not in ctx.figuren]
    if fremd:
        raise ValueError(f"Figur nicht in 420: {', '.join(fremd)}")
    alt = laden(werk)
    g = vorpruefen(ctx, alt)
    e = g.entscheide(schreiben=False)
    print(g.bericht(), flush=True)
    if e == "stopp" or not ctx.audio:
        if not trocken and alt:
            alt["gate"] = {"ergebnis": e, "gruende": g.ergebnis["gruende"], "wann": status.jetzt()}
            _schreiben(werk, alt)
        return gate.EXIT[e], alt
    if not trocken and ohne_profil(ctx):
        ctx, alt = profile_ergaenzen(ctx, alt), laden(werk)
    d = _leer(ctx, alt)
    offen = _ohne_abbruch(ctx, d, sortieren(ctx, d, figuren))
    design = []
    # --- Katalog zuerst, laengste Sprechzeit zuerst
    for f in offen:
        x = d["figuren"][f]
        gew, belegt = _belegung(ctx, d)
        t = katalog_suchen(ctx, f, {k: v for k, v in gew.items() if k != f}, belegt, pruefen=not trocken) \
            if not x.get("notiz") and not x.get("nur_design") else None
        for k in ("kandidaten", "gewaehlt", "messwerte", "verstoesse", "unklar", "probe", "clips", "passung", "freigabe"):
            x.pop(k, None)
        x.update(runde=0, eingang=ctx.eingang(f, x.get("notiz") or ""), stimme=None, unfertig=True)
        eigene = x["ueber"] or x.get("nur_design")
        if t:
            mw, v, u = messen(ctx, f, ctx.emb(t["stimme"]), ctx.f0(t["stimme"]), gew,
                              t.get("sprache") or {lg: {"ok": True} for lg in ctx.sprachen}, ctx.f0_lg(t["stimme"]))
            x.update(entscheidung="katalog", stimme=t["stimme"], passung=t["passung"], clips=t["clips"],
                     messwerte=mw, verstoesse=v, unklar=u, status="vorschlag")
        elif eigene and ctx.sb.get(f, {}).get("merkmale"):
            design.append(f)
            x.update(entscheidung="design")
        elif eigene:
            x.update(entscheidung="design", status="mensch", verstoesse=[
                {"art": "steckbrief", "text": "kein Steckbrief (410 Steckbriefe neu) – Entwurf braucht Merkmale"}])
        else:
            x.update(entscheidung="erzaehler", status="erzaehler")
    neu_katalog = [f for f in offen if d["figuren"][f]["entscheidung"] == "katalog"]
    ko = kosten_plan(ctx, len(design), len(design) + len(neu_katalog))
    d["kosten"] = dict(ko, figuren=len(design))
    print(f"[stimmen] Herkunft: {'eigens entworfen' if ctx.herkunft == 'eigen' else 'Katalog zuerst'}"
          f"{', Casting automatisch' if rg['auto'] else ''}")
    print(f"[stimmen] Katalog {len(neu_katalog)}, Entwurf {len(design)} ({', '.join(design) or '–'}), "
          f"Sprachen {', '.join(ctx.sprachen)}: ~{ko['usd']:.2f} $, hoechstens ~{ko['usd_max']:.2f} $", flush=True)
    if trocken:
        return 0, d
    frei_bis = float(getattr(config, "KOSTEN_KLEINBETRAG_USD", 0.01))
    if not mock.aktiv() and ko["usd_max"] >= frei_bis and (kosten_freigeben is None or kosten_freigeben < ko["usd_max"]):
        print(f"[stimmen] Kosten nicht freigegeben – --kosten-freigeben {ko['usd_max']:.2f}")
        return gate.EXIT["mensch"], d
    # --- Design-Runden
    hinw = {f: [] for f in design}
    for runde in range(1, int(rg["runden"]) + 1):
        if not design:
            break
        auf = {}
        for f in design:
            x = d["figuren"][f]
            p, weg = prompt_bauen(ctx.sb[f], x.get("notiz") or "", hinw[f], (ctx.crg.get("design_prompt") or {}).get(f),
                                  ctx.profil.get(f))
            x.update(prompt_en=p, prompt_de=beschreibung_de(ctx.sb[f].get("merkmale"), ctx.sb[f].get("kurz") or ""),
                     namen_entfernt=weg, runde=runde)
            auf[f] = {"prompt": p, "versuch": x.get("versuch") or 0}
        print(f"[stimmen] Runde {runde}: {len(auf)} Figur(en) x {rg['kandidaten']} Kandidaten", flush=True)
        erg = entwerfen(ctx, auf, runde)
        weiter = []
        for f in design:                               # laengste Sprechzeit waehlt zuerst
            x = d["figuren"][f]
            x.setdefault("kandidaten", []).extend(erg[f])
            gew, _b = _belegung(ctx, d)
            gew.pop(f, None)
            for k in x["kandidaten"]:
                kandidat_messen(ctx, f, k, gew)
            x["kandidaten"].sort(key=_rang)
            best = x["kandidaten"][0]
            x.update(gewaehlt=best["id"], status="vorschlag" if best["bestanden"] and not best["unklar"] else "mensch")
            if not best["bestanden"]:
                weiter.append(f)
                hinw[f] = hinweise_aus([k for k in x["kandidaten"] if k["runde"] == runde])
        design = weiter
        _schreiben(werk, d)                            # Zwischenstand: Abbruch verliert keine fertige Runde
    _neu_messen(ctx, d)                                # zuerst gewaehlte Figuren kennen die spaeteren noch nicht
    _nachwaehlen(ctx, d, offen)
    proben_bauen(ctx, d, [f for f in offen if d["figuren"][f]["status"] in OFFEN and aktuelle_clips(d["figuren"][f])])
    for f in offen:
        x = d["figuren"][f]
        x.update(ausgabe_hash=_ausgabe_hash(x))
        x.pop("nur_design", None)
        x.pop("unfertig", None)
    n_m = [f for f in ctx.figuren if d["figuren"][f].get("status") in OFFEN]
    d["gate"] = {"ergebnis": "mensch" if n_m else "auto", "gruende": [f"{len(n_m)} Stimme(n) anhoeren und freigeben"] * bool(n_m),
                 "wann": status.jetzt()}
    _schreiben(werk, d)
    # --- Auto-Freigabe nur fuer vollstaendig bestandene Katalogstimmen von Somnio, Regler (Standard aus)
    auto = []
    if rg["auto"] and not mock.aktiv() and not ctx.casting_frei:
        auto = [f for f in ctx.figuren if d["figuren"][f].get("status") in OFFEN and auto_ok(d["figuren"][f])]
        if d["figuren"][ERZ].get("status") in OFFEN and ERZ not in auto:
            auto = []                                  # ohne Erzaehler traegt keine Abstandsmessung -> alles zum Menschen
    auto = auto or [f for f in neu_katalog if rg["katalog_auto"] and not mock.aktiv() and ctx.b.mandant_art == "somnio"
            and d["figuren"][f]["status"] == "vorschlag" and not d["figuren"][f]["unklar"]]
    if auto and not ctx.casting_frei:
        freigeben(werk, auto, wer, auto=True)
        d = laden(werk)
    elif not ctx.casting_frei:                         # Gate 410 mit den offenen Vorschlaegen neu (freigegebenes nie)
        s410.run(werk, wer)
    for f, x in d["figuren"].items():
        print(f"  {f}: {' '.join(f'{lg} {int(s // 60)}:{int(s % 60):02d}' for lg, s in x['sprechzeit'].items())} "
              f"-> {x.get('entscheidung')} {x.get('stimme') or x.get('gewaehlt') or ''} [{x.get('status')}]")
    if rg["auto"] and not offene(werk):
        return gate.EXIT["auto" if status.zustand(werk, STAGE) in status.FREI else "mensch"], d
    return gate.EXIT["mensch" if offene(werk) else "auto"], d


def auto_ok(x):
    """Casting automatisch: hoechstens Naehe als Befund (nie gesperrt, CK 12.12.2026), alles gemessen, Clips da."""
    q = gewaehlter(x) or x
    return bool(aktuelle_clips(x)) and not q.get("unklar") and all(v["art"] == "abstand" for v in q.get("verstoesse") or [])


def auto_frei(werk, rollen):
    """Darf Gate 410 ohne Mensch auf frei? Nur mit Regler `auto`, ohne offene Vorschlaege, und wenn jede besetzte Stimme
    aus diesem Lauf oder aus einer Vorgabe von Hand stammt."""
    rg, d = regler(bestellung.lesen(werk).roh), laden(werk) or {}
    fig = d.get("figuren") or {}
    if not rg["auto"] or mock.aktiv() or d.get("mock") or offene(werk) \
            or not any((x.get("freigabe") or {}).get("auto") for x in fig.values()):
        return False
    crg = s410._regler(bestellung.lesen(werk).roh)
    hand = set((crg.get("figuren") or {}).values()) | set((crg.get("erzaehler") or {}).values())
    return all(not e.get("stimme") or e["stimme"] in hand or (fig.get(e.get("figur")) or {}).get("stimme") == e["stimme"]
               for je in (rollen or {}).values() for bs in je.values()
               for e in [bs.get("erzaehler") or {}] + list(bs.get("ensemble") or []))


def kette(werk, wer=None):
    """Stage 410 in der Kette: Casting wie bisher, bei `auto` und offenem Casting danach der Stimmen-Lauf."""
    from pipeline import s080_mandant
    g = s410.run(werk, wer=wer)
    if regler(bestellung.lesen(werk).roh)["auto"] and not mock.aktiv() and not s410.freigegeben(s410.laden(werk)) \
            and status.zustand(werk, "400") in status.FREI:
        lauf(werk, s080_mandant.nutzer(wer))
    return g


# ============================================================ Entscheidungen
def _fuer_entscheidung(werk, figur, wer):
    QD._darf(werk, wer)
    ctx, d = Ctx(werk), laden(werk)
    if figur not in ctx.figuren:
        raise ValueError(f"{figur}: keine Figur aus 420")
    if not d or figur not in d["figuren"]:             # besetztes Werk ohne bisherigen Stimmen-Lauf
        d = _leer(ctx, d)
        sortieren(ctx, d)
    return ctx, d, d["figuren"][figur]


def waehlen(werk, figur, kandidat, wer=None):
    """Anderer Kandidat; Abstaende aller offenen Vorschlaege neu gerechnet. Probe nur, falls schon im Cache."""
    ctx, d, x = _fuer_entscheidung(werk, figur, wer)
    if x.get("status") not in OFFEN or not any(k["id"] == kandidat for k in x.get("kandidaten") or []):
        raise ValueError(f"{figur}: Kandidat {kandidat} nicht offen")
    x.update(gewaehlt=kandidat, probe={})
    _neu_messen(ctx, d)
    x["ausgabe_hash"] = _ausgabe_hash(x)
    proben_bauen(ctx, d, [figur])
    _schreiben(werk, d)


def _neu_messen(ctx, d):
    for f, x in d["figuren"].items():
        if x.get("status") not in OFFEN:
            continue
        gew, _b = _belegung(ctx, d)
        gew.pop(f, None)
        for k in x.get("kandidaten") or []:
            kandidat_messen(ctx, f, k, gew)
        k = gewaehlter(x)
        if k:
            x["status"] = "vorschlag" if k["bestanden"] and not k["unklar"] else "mensch"
        elif x.get("entscheidung") == "katalog":
            sp = {lg: v.get("sprache") for lg, v in (x.get("messwerte") or {}).items()}
            x["messwerte"], x["verstoesse"], x["unklar"] = messen(ctx, f, ctx.emb(x["stimme"]), ctx.f0(x["stimme"]), gew, sp,
                                                                     ctx.f0_lg(x["stimme"]))
            x["status"] = "mensch" if x["verstoesse"] or x["unklar"] else "vorschlag"


def _nachwaehlen(ctx, d, figuren):
    """Gewaehlter Kandidat hat durch spaeter besetzte Figuren einen Befund, ein anderer keinen -> diesen nehmen."""
    for f in figuren:
        x = d["figuren"][f]
        k = gewaehlter(x)
        if x.get("status") == "mensch" and k and not k["bestanden"]:
            gut = sorted((q for q in x["kandidaten"] if q["bestanden"] and not q["unklar"]), key=_rang)
            if gut:
                x["gewaehlt"] = gut[0]["id"]
                _neu_messen(ctx, d)


def katalog_setzen(werk, figur, stimme, wer=None):
    ctx, d, x = _fuer_entscheidung(werk, figur, wer)
    s = ctx.reg.get(stimme)
    if not s or s.get("status") == "abgelehnt" or not ctx.sichtbar(s):
        raise ValueError(f"Stimme {stimme!r} nicht im Katalog dieses Mandanten")
    clips = katalog_clips(ctx, stimme)
    if not clips:
        raise ValueError(f"{stimme}: keine Referenz in allen Sprachen ({', '.join(ctx.sprachen)})")
    sp = sprache_katalog(werk, stimme, clips, ctx.reg)
    x.update(entscheidung="katalog", stimme=stimme, clips=clips, status="vorschlag", gewaehlt=None, kandidaten=[],
             messwerte={lg: {"sprache": v} for lg, v in sp.items()},
             ersetzt_bestand=bool(ctx.bestand(figur)), eingang=ctx.eingang(figur, x.get("notiz") or ""),
             passung=katalog_passung((ctx.sb.get(figur) or {}).get("merkmale"), s, _matrix(), figur == ERZ))
    _neu_messen(ctx, d)
    x["ausgabe_hash"] = _ausgabe_hash(x)
    proben_bauen(ctx, d, [figur])
    _schreiben(werk, d)


def neu(werk, figur, notiz="", wer=None):
    """Vorschlag verwerfen; der folgende Lauf entwirft nur diese Figur neu (andere Seeds, Notiz vorn im Prompt)."""
    ctx, d, x = _fuer_entscheidung(werk, figur, wer)
    for k in x.get("kandidaten") or []:
        x.setdefault("verworfen", []).append({q: k.get(q) for q in ("id", "seed", "paket", "key", "clips", "prompt")})
    x.update(status="neu", notiz=" ".join(str(notiz or "").split())[:300], versuch=int(x.get("versuch") or 0) + 1,
             eingang=None, kandidaten=[], gewaehlt=None, nur_design=True, ersetzt_bestand=bool(ctx.bestand(figur)),
             abgelehnt={"wer": wer, "wann": status.jetzt()})
    rg = ctx.rg
    if figur in rg["keine"]:
        bestellung.feld_setzen(werk, stimmen_regler=regler_anwenden(rg, {"automatik": [figur]}))
    _schreiben(werk, d)


def freigeben(werk, figuren=(), wer=None, auto=False):
    """Vorschlaege uebernehmen: Entwurf -> Archiv, Figur -> casting.json ueber s410 (Protokoll). Ohne Figuren: alle, die
    jede Pruefung bestanden haben. Einzeln benannte Figuren duerfen auch mit Befund freigegeben werden.
    -> Exit des anschliessenden 410-Laufs."""
    QD._darf(werk, wer)
    ctx, d = Ctx(werk), laden(werk)
    if not d:
        raise ValueError("noch kein Stimmen-Lauf")
    if d.get("mock") and not mock.aktiv():
        raise ValueError("Stimmen stammen aus einem Mock-Lauf – work/410_stimmen.json loeschen und neu laufen lassen")
    wahl = list(figuren) or [f for f, x in d["figuren"].items() if x.get("status") == "vorschlag"]
    for f in wahl:
        x = d["figuren"].get(f) or {}
        if x.get("status") not in OFFEN or not aktuelle_clips(x):
            raise ValueError(f"{f}: kein offener Vorschlag")
        if x.get("ausgabe_hash") != _ausgabe_hash(x):
            raise ValueError(f"{f}: Vorschlag seit der Anzeige geaendert – Lauf wiederholen")
    gleich = [f for f, x in d["figuren"].items() if f in ctx.figuren and x.get("eingang") == ctx.eingang(f, x.get("notiz") or "")]
    argv = [werk, "--wer", wer or "pipeline"]
    for f in wahl:
        x = d["figuren"][f]
        k = gewaehlter(x)
        if x["entscheidung"] == "design" and not x.get("stimme"):
            if set(k["clips"]) != set(ctx.sprachen):
                raise ValueError(f"{f}: Referenz fehlt fuer {', '.join(k['fehlt'])}")
            proben = {lg: p["passage"]["datei"] for lg, p in (x.get("probe") or {}).items()
                      if p.get("passage") and os.path.exists(os.path.join(config.BASE_DIR, p["passage"]["datei"]))}
            x["stimme"] = QD.archivieren(werk, f, k["seed"], k["clips"], kand_embs(k), k["prompt"], k["paket"], wer,
                                         anker=ctx.anker, beschreibung=x.get("prompt_de"), proben=proben,
                                         merkmale=dict((ctx.sb.get(f) or {}).get("merkmale") or {},
                                                       **({"klangfarbe": ctx.profil[f]["farbe"]}
                                                          if ctx.profil.get(f, {}).get("farbe") else {})),
                                         **exklusiv(ctx))
        x["freigabe"] = {"wer": wer, "wann": status.jetzt(), "hash": x["ausgabe_hash"], "auto": auto,
                         "trotz": [v["text"] for v in (k or x).get("verstoesse") or []]}
        x["status"] = "freigegeben"
        x.pop("ersetzt_bestand", None)
        _schreiben(werk, d)                            # je Figur: ein Abbruch legt keine Stimme doppelt an
        argv.append(f"--erzaehler={x['stimme']}" if f == ERZ else f"--figur={f}={x['stimme']}")
    statist = [f for f, x in d["figuren"].items() if x.get("status") == "erzaehler" and not ctx.bestand(f)
               and f not in ctx.crg["statisten"]]
    argv += [f"--statist={f}" for f in statist]
    for f in statist:
        d["figuren"][f]["statist_lauf"] = True         # nur Schranke, keine Entscheidung von Hand
    _schreiben(werk, d)
    if len(argv) == 3:
        raise ValueError("nichts freizugeben")
    argv.append("--grund=Stimmen-Lauf freigegeben: " + ", ".join(f"{f}={d['figuren'][f]['stimme']}" for f in wahl))
    rc = s410.main(argv)
    if rc == 1:                                        # 410 hat nicht besetzt -> Vorschlaege bleiben offen
        for f in wahl:
            d["figuren"][f]["status"] = "vorschlag"
            d["figuren"][f].pop("freigabe", None)
        _schreiben(werk, d)
    elif ERZ in wahl:                                  # neuer Erzaehler ist der vorgeschlagene: nichts neu entwerfen
        c2 = Ctx(werk)
        for f in gleich:
            if f in c2.figuren:
                d["figuren"][f]["eingang"] = c2.eingang(f, d["figuren"][f].get("notiz") or "")
        _schreiben(werk, d)
    return rc


def exklusiv(ctx):
    """Ablage eines Entwurfs: eigens entworfen -> nur dieses Werk und seine Reihe; Kundenwerk -> nur dieser Mandant."""
    from pipeline import fish_motor
    if ctx.herkunft == "eigen":
        return {"mandant": ctx.b.mandant, "nur_werk": ctx.werk, "nur_reihe": ctx.roh.get("reihe")}
    return {"mandant": ctx.b.mandant} if fish_motor.ist_kundenwerk(ctx.b) else {}


def erzaehler(werk, figur, wer=None):
    """Erzaehler spricht die Figur (Override 'keine'); wirkt sofort im Casting."""
    if figur == ERZ:
        raise ValueError("Das ist der Erzaehler selbst")
    ctx, d, x = _fuer_entscheidung(werk, figur, wer)
    bestellung.feld_setzen(werk, stimmen_regler=regler_anwenden(ctx.rg, {"keine": [figur]}))
    x.update(status="erzaehler", entscheidung="erzaehler", stimme=None, gewaehlt=None, override="keine")
    _neu_messen(ctx, d)
    _schreiben(werk, d)
    return s410.main([werk, "--wer", wer or "pipeline", f"--statist={figur}", "--grund=Stimmen-Lauf: Erzaehler spricht die Figur"])


def main(argv=None):
    ap = argparse.ArgumentParser(description="410: Stimmen automatisch erzeugen")
    ap.add_argument("werk")
    ap.add_argument("art", choices=("lauf", "freigeben", "waehlen", "neu", "katalog", "erzaehler", "profil", "profile"))
    ap.add_argument("--profil", default="", help="farbe:rau,kuehl|sprechweise:staccato|auftreten:herrisch; leer = automatisch")
    ap.add_argument("figuren", nargs="*")
    ap.add_argument("--figur", action="append", default=[])
    ap.add_argument("--kandidat")
    ap.add_argument("--stimme")
    ap.add_argument("--notiz", default="")
    ap.add_argument("--wer")
    ap.add_argument("--trocken", action="store_true")
    ap.add_argument("--kosten-freigeben", type=float)
    ap.add_argument("--eigene-stimme-ab", type=sekunden)
    ap.add_argument("--kandidaten", type=int)
    ap.add_argument("--runden", type=int)
    ap.add_argument("--probe-max-s", type=float)
    ap.add_argument("--katalog-schwelle", type=float)
    ap.add_argument("--tempo", action="append", default=[], metavar="LG=ZEICHEN_JE_S")
    ap.add_argument("--katalog-auto", choices=("an", "aus"))
    ap.add_argument("--herkunft", choices=("eigen", "katalog", "standard"))
    ap.add_argument("--auto", choices=("an", "aus"))
    ap.add_argument("--archiv-abstand", type=float)
    for k in ("erzwingen", "keine", "automatik"):
        ap.add_argument(f"--{k}", action="append", metavar="FIGUR")
    a = ap.parse_args(argv)
    figs = a.figuren + a.figur
    try:
        if a.art == "profile":
            return profile(a.werk, a.wer)
        if a.art not in ("lauf", "freigeben") and len(figs) != 1:
            raise ValueError("genau eine Figur angeben")
        if a.art == "freigeben":
            return freigeben(a.werk, figs, a.wer)
        if a.art == "waehlen":
            waehlen(a.werk, figs[0], a.kandidat, a.wer)
            return 3
        if a.art == "katalog":
            katalog_setzen(a.werk, figs[0], a.stimme, a.wer)
            return 3
        if a.art == "profil":
            return profil_setzen(a.werk, figs[0], a.profil, a.wer)
        if a.art == "erzaehler":
            return erzaehler(a.werk, figs[0], a.wer)
        aend = None
        if a.art == "neu":
            neu(a.werk, figs[0], a.notiz, a.wer)
        else:
            aend = {k: getattr(a, k) for k in ("eigene_stimme_ab", "kandidaten", "runden", "probe_max_s",
                                               "katalog_schwelle", "erzwingen", "keine", "automatik", "herkunft",
                                               "archiv_abstand")}
            aend["auto"] = None if a.auto is None else a.auto == "an"
            aend["tempo"] = {x.split("=", 1)[0]: float(x.split("=", 1)[1]) for x in a.tempo}
            aend["katalog_auto"] = None if a.katalog_auto is None else a.katalog_auto == "an"
            aend = aend if any(v not in (None, [], {}) for v in aend.values()) else None
        return lauf(a.werk, a.wer, figs, a.trocken, a.kosten_freigeben, aend)[0]
    except gate.GateHalt as e:
        print(e)
        return e.exit_code
    except (ValueError, PermissionError, RuntimeError, OSError) as e:
        print(f"[stimmen] Fehler: {e}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
