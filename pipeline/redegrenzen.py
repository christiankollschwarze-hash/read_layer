"""Grenzvorschlag des Modells fuer unklare Redesaetze (13.12.2026, Punkt 4).
Funktion:     Saetze mit Kennung "grenze_unklar" (pipeline/einschub, redetrennung): das Modell teilt den Satz in Rede und
              Erzaehltext. Uebernommen wird nur ein Vorschlag, der den Text zeichengenau ergibt; sonst gilt die Regel.
              Die Kennung bleibt immer am Satz ("pruefen" im Figuren-Lektorat).
Ablage:       work/420_redegrenzen.json {"<lg>/<tid>": {h, seg}} – h = Hash des Texts; gleicher Text = kein Aufruf.
Aufrufer:     pipeline/s420_sprecher.run.
"""
import json
import os

from config import config
from pipeline import manifest
from pipeline import redetrennung as R

TEIL = 30


def pfad(werk):
    return os.path.join(config.work_dir(werk), "420_redegrenzen.json")


def laden(werk):
    try:
        with open(pfad(werk), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def prompt(zeilen, sprache):
    return f"""You split sentences of a novel ({sprache}) into spoken dialogue and narration for an audio drama.
For every line with an "id" return the sentence cut into consecutive pieces: "R" = words a character says aloud (or
quoted thoughts), "E" = narration, including attributions inside the speech ("said Dantès, who saw the impatience of the
shipowner,") with all clauses that belong to them.
Rules:
- Copy the text EXACTLY, character by character, including quotation marks, dashes and spaces. Never add, drop or change
  anything; the pieces joined together must be identical to the input.
- Quotation marks and dashes belong to the speech piece they open or close.
- "rule" is the guess of a simple rule (⟦…⟧ = speech); correct it where it is wrong. Closing quotation marks may be missing:
  pure narration after a forgotten closing mark is "E".
- Lines with "ctx" are context only.

Return ONLY JSON: {{"<id>": [["R", "…"], ["E", "…"]]}}

LINES (in reading order):
{chr(10).join(json.dumps(z, ensure_ascii=False) for z in zeilen)}"""


def uebernehmen(antwort, text):
    """Antwort [["R"|"E", stueck]] -> [{t, rede}] mit exakt dem Originaltext oder None. Nur Leerraum darf abweichen."""
    if not isinstance(antwort, list) or not antwort:
        return None
    pos, out = 0, []
    for x in antwort:
        if not (isinstance(x, (list, tuple)) and len(x) == 2 and x[0] in ("R", "E") and isinstance(x[1], str)):
            return None
        a = pos
        for c in x[1]:
            if c.isspace():
                continue
            while pos < len(text) and text[pos].isspace():
                pos += 1
            if pos >= len(text) or text[pos] != c:
                return None
            pos += 1
        if pos == a:
            continue
        if out and out[-1]["rede"] == (x[0] == "R"):
            out[-1]["t"] += text[a:pos]
        else:
            out.append({"t": text[a:pos], "rede": x[0] == "R"})
    if text[pos:].strip():
        return None
    if out:
        out[-1]["t"] += text[pos:]
    return out if "".join(s["t"] for s in out) == text else None


def anwenden(zerlegt, lg, text_fn, ablage):
    """Gespeicherte Vorschlaege in die Zerlegung einsetzen. -> offene Satz-IDs (unklar, noch kein Vorschlag)."""
    offen = []
    for tid, z in zerlegt.items():
        if "grenze_unklar" not in z["pruefen"]:
            continue
        e = ablage.get(f"{lg}/{tid}") or {}
        if e.get("h") != manifest.hash_text(text_fn(tid)):
            offen.append(tid)
        elif e.get("seg"):
            alt = next((s.get("art") for s in z["seg"] if s.get("art")), None)
            z["seg"] = [dict(s, **({"art": alt} if alt and s["rede"] else {})) for s in e["seg"]]
    return offen


def vorschlagen(offen, zerlegt, ids, text_fn, sprache, lg, llm, ablage):
    """Modell fragen und Antworten ablegen. -> (aufrufe, uebernommen)."""
    pos = {t: i for i, t in enumerate(ids)}
    n = ok = 0
    for i in range(0, len(offen), TEIL):
        teil, zeilen, letzt = offen[i:i + TEIL], [], -1
        for t in teil:
            for c in ids[max(0, pos[t] - 2):pos[t]]:
                if c not in teil and pos[c] > letzt:
                    zeilen.append({"ctx": text_fn(c)})
            letzt = pos[t]
            zeilen.append({"id": t, "text": text_fn(t),
                           "rule": "".join(f"⟦{s['t']}⟧" if s["rede"] else s["t"] for s in zerlegt[t]["seg"])})
        n += 1
        try:
            a = llm(prompt(zeilen, sprache))
        except EnvironmentError:
            raise
        except Exception as e:
            print(f"    [{lg}] Grenzvorschlag unbrauchbar ({str(e)[:80]}) -> Regel gilt", flush=True)
            continue
        for t in teil:
            seg = uebernehmen(a.get(t), text_fn(t))
            ok += seg is not None
            if t in a:
                ablage[f"{lg}/{t}"] = {"h": manifest.hash_text(text_fn(t)), "seg": seg}
    return n, ok


def passt(rec, regel, erz):
    """Gespeicherte Zuordnung passt noch zu den (neuen) Grenzen?"""
    return not R.zeichen_widerspruch(rec.get("seg"), regel, erz)


# ============================================================ Feste Abschnitte (Punkt 5)
def abschnitte(tid, seg, text):
    """Jedem Segment eine feste Kennung <tid>_<nn> und die Zeichenposition c = [von, bis) im Sprechtext geben.
    430, 500/503, 510/511 und 520 fuehren dieselbe Kennung; aendert seg an Ort und Stelle."""
    pos = 0
    for k, x in enumerate(seg):
        t = x.get("t") or ""
        a = pos
        for c in t:
            if c.isspace():
                continue
            while pos < len(text) and text[pos].isspace():
                pos += 1
            pos += 1
        roh = text[a:pos]
        x["id"] = f"{tid}_{k:02d}"
        x["c"] = [a + len(roh) - len(roh.lstrip()), pos]
    return seg


def ohne_kennung(seg):
    return [{k: v for k, v in x.items() if k not in ("id", "c")} for x in seg]
