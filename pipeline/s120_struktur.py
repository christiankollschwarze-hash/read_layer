"""STAGE 120 — Struktur-Schritt (16.12.2026, claude/PROMPT_sammelband_kapitel.md)
Funktion:  Werkstruktur einer Text-Quelle (raw.txt) bestimmen, wenn die Kapitelerkennung allein nicht traegt:
           Titelei abschneiden, Inhaltsverzeichnis an jeder Stelle (vorn/hinten) erkennen und dessen Titel als
           Kapitelueberschriften setzen, Unterteile im Kapitel lassen, Anhang (Verlagswerbung, Anmerkungen)
           abschneiden; ohne Ueberschriften durchnummerieren (Kapitel 1, 2 … an Trennern, sonst 1 Kapitel).
Weg:       Skript sammelt Kandidatenbloecke (kurz, alleinstehend) -> Regie-Modell (config.MODELS["struktur"],
           Kimi; EU-Modus Lyceum) urteilt nur ueber Blocknummern -> Skript prueft jede Angabe gegen den Text.
Ausgabe:   work/120_struktur.json {text_hash, ergebnis, ok, pruefung, werktitel, sprache, wer, wann}
           (Cache je Text-Hash; kein LLM-Lauf, solange raw.txt gleich bleibt).
Kosten:    < 1 Cent je Werk (Probelauf Amok 5,8 K / Grimm 16 K Zeichen).
"""
import datetime
import difflib
import json
import os
import re

from config import config
from pipeline.manifest import json_atomar

HR = re.compile(r"[\*—\-\s]{3,}")
SATZENDE = re.compile(r"[.,;:!?\"'’”»«)]$")
SEITENZAHL = re.compile(r"\S\s{2,}\d{1,4}(\s|$)")
MAX_KANDIDATEN = 600

PROMPT = """Du bist der Struktur-Lektor einer Hoerbuch-Pipeline. Du bekommst die Kandidaten eines Textes: kurze, alleinstehende Bloecke mit Blocknummer "b", Text "t" und der Wortzahl bis zum naechsten Kandidaten "w". Den Fliesstext siehst du nicht. Gesamtzahl Bloecke: {n}. Werk laut Katalog: "{titel}" von {autor}.

Bestimme die Werkstruktur nach diesen Regeln:
1. Titelei (Titelblatt, Verlag, Widmung, Motto, Bearbeiterhinweise, Gutenberg-Notizen) ist nie ein Kapitel. Nenne den Block, mit dem das eigentliche Werk beginnt.
2. Ein Inhaltsverzeichnis kann vorn oder am Ende stehen, auch als ein einziger Block mit mehreren Eintraegen und Seitenzahlen. Erkenne es und nenne seinen ersten Block.
3. Kapitel sind die Ueberschriften im Text. Gibt es ein Verzeichnis, gelten dessen Titel (ohne Seitenzahlen); ordne jedem Eintrag den Block der passenden Ueberschrift im Text zu, auch wenn der Text sie abweichend schreibt. Unterueberschriften innerhalb eines Kapitels (z. B. "FIRST STORY", nummerierte Teile) sind keine eigenen Kapitel; liste sie unter "unterteile".
4. Trennzeichen (* * *), Liedzeilen, Verse und Dialogfetzen sind keine Ueberschriften.
5. Alles nach dem letzten Kapitel, das nicht zum Werk gehoert (Verzeichnis am Ende, Verlagswerbung, Anmerkungen zur Transkription), ist Anhang; nenne den ersten Anhangsblock.
6. Gibt es keine Ueberschriften, setze "kapitel": [] und "durchnummerieren": true.
7. Sammelband = mehrere eigenstaendige Werke (Novellen, Maerchen, Erzaehlungen) in einem Text.

Antworte NUR mit JSON in genau diesem Format:
{{"sammelband": true|false, "werk_beginnt_bei_block": N, "verzeichnis_block": N|null, "anhang_ab_block": N|null, "durchnummerieren": false, "kapitel": [{{"titel": "...", "block": N, "titel_quelle": "verzeichnis|text"}}], "unterteile": [{{"titel": "...", "block": N}}], "hinweise": ["..."]}}

Kandidaten:
{kand}"""


def datei(werk):
    return os.path.join(config.work_dir(werk), "120_struktur.json")


def _norm(s):
    return re.sub(r"[^\w]", "", (s or "").lower())


def kandidaten(bl):
    """Kurze, alleinstehende Bloecke (moegliche Ueberschriften, Verzeichnis, Titelei) + Wortzahl bis zum naechsten."""
    out = []
    for i, x in enumerate(bl):
        s = " ".join(x.split())
        if not s:
            continue
        toc = len(s) <= 2000 and len(SEITENZAHL.findall(x)) >= 3
        kurz = len(s) <= 80 and not s[0].islower() and (not SATZENDE.search(s) or len(s) <= 25 or HR.fullmatch(s))
        if toc or kurz:
            out.append({"b": i, "t": s[:300]})
    for j, k in enumerate(out):
        nb = out[j + 1]["b"] if j + 1 < len(out) else len(bl)
        k["w"] = sum(len(bl[i].split()) for i in range(k["b"] + 1, nb))
    return out[:MAX_KANDIDATEN]


def lesen(werk, text_hash):
    p = datei(werk)
    if not os.path.exists(p):
        return None
    try:
        with open(p, encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        return None
    return d if d.get("text_hash") == text_hash else None


def _json(r):
    a, e = r.find("{"), r.rfind("}")
    return json.loads(r[a:e + 1])


def pruefen(bl, erg):
    """Jede Blockangabe gegen den Text pruefen. -> Liste der Befunde (leer = stimmig)."""
    n, bef = len(bl), []
    def ok_b(b):
        return isinstance(b, int) and 0 <= b < n
    for f in ("werk_beginnt_bei_block", "verzeichnis_block", "anhang_ab_block"):
        if erg.get(f) is not None and not ok_b(erg[f]):
            bef.append(f"{f} {erg[f]!r} ausserhalb des Textes")
    vor = -1
    for k in erg.get("kapitel") or []:
        b, t = k.get("block"), (k.get("titel") or "").strip()
        if not ok_b(b) or not t:
            bef.append(f"Kapitel {t!r}: Block {b!r} ungueltig")
            continue
        if b <= vor:
            bef.append(f"Kapitel {t!r}: Reihenfolge")
        vor = b
        x, y = _norm(bl[b]), _norm(t)
        if not (x == y or (y and y in x) or (x and x in y) or difflib.SequenceMatcher(None, x, y).ratio() >= 0.6):
            bef.append(f"Kapitel {t!r} passt nicht zu Block {b} ({bl[b][:40]!r})")
    if not erg.get("kapitel") and not erg.get("durchnummerieren"):
        bef.append("weder Kapitel noch durchnummerieren")
    return bef


def ermitteln(werk, bl, text_hash, werktitel, autor, sprache, wer=None):
    """LLM-Lauf + Pruefung, Ergebnis in work/120_struktur.json. -> dict (wie lesen)."""
    from pipeline import api_layer
    kand = kandidaten(bl)
    prompt = PROMPT.format(n=len(bl), titel=werktitel or "", autor=autor or "unbekannt",
                           kand=json.dumps(kand, ensure_ascii=False))
    roh = api_layer.call_model("struktur", prompt, temperature=0.1)
    try:
        erg = _json(roh)
        bef = pruefen(bl, erg)
    except (ValueError, TypeError) as e:
        erg, bef = None, [f"Antwort nicht lesbar: {type(e).__name__}"]
    d = {"text_hash": text_hash, "ergebnis": erg, "ok": not bef, "pruefung": bef, "werktitel": werktitel,
         "sprache": sprache, "kandidaten": len(kand), "wer": wer,
         "wann": datetime.datetime.now().isoformat(timespec="seconds")}
    json_atomar(datei(werk), d, indent=2)
    return d


def kapitel(bl, d, block_absatz):
    """Struktur -> ([(titel, absaetze)], ref [titel] | None). ref nur, wenn ein Verzeichnis die Titel traegt."""
    erg = (d or {}).get("ergebnis") or {}
    if not d or not d.get("ok") or not erg:
        return None, None
    start = erg.get("werk_beginnt_bei_block") or 0
    kaps = sorted([k for k in erg.get("kapitel") or []], key=lambda k: k["block"])
    grenzen = [g for g in (erg.get("anhang_ab_block"), erg.get("verzeichnis_block")) if isinstance(g, int)]
    ende = len(bl)
    letzter = kaps[-1]["block"] if kaps else start
    for g in grenzen:
        if g > letzter:
            ende = min(ende, g)
    out = []
    if kaps:
        for j, k in enumerate(kaps):
            bis = (kaps[j + 1]["block"] if j + 1 < len(kaps) else ende) - 1
            ps = [block_absatz(x) for x in bl[k["block"] + 1:bis + 1]]
            if ps:
                out.append((" ".join(k["titel"].split()), ps))
        hat_ref = erg.get("verzeichnis_block") is not None and all(k.get("titel_quelle") == "verzeichnis" for k in kaps)
        return out or None, ([t for t, _p in out] if hat_ref and out else None)
    # ohne Ueberschriften: an Trennern durchnummerieren, sonst ein Kapitel mit dem Werktitel
    wort = "Kapitel" if (d.get("sprache") or "de") == "de" else "Chapter"
    teil = []
    teile = []
    for x in bl[start:ende]:
        if HR.fullmatch(" ".join(x.split())):
            if teil:
                teile.append(teil)
            teil = []
        else:
            teil.append(block_absatz(x))
    if teil:
        teile.append(teil)
    if len(teile) <= 1:
        return ([(d.get("werktitel") or "Text", teile[0])] if teile else None), None
    return [(f"{wort} {i}", p) for i, p in enumerate(teile, 1)], None
