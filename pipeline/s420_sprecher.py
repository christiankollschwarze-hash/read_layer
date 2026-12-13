"""STAGE 420 — Sprecher / Figuren-Lektorat (Umbau 09.12.2026, AP Figuren-Lektorat; vorher GATE_KATALOG.md Zeile 420)
Funktion:     Zerlegt jeden Satz mit woertlicher Rede je Hoerspiel-Sprache REGELBASIERT an den Anfuehrungszeichen
              (pipeline/redetrennung: innen = Figur, aussen = Erzaehler, Rede ueber mehrere Saetze mit Zustand je
              Kapitel) und laesst das Modell nur noch entscheiden, WER ein Redestueck spricht – Auswahl nur aus der
              Figurentabelle 210 (Aliasse aufgeloest auf die id). Danach Lektorat-Tor (Mensch) vor dem Casting 410.
Wirkungsweise: Je Kapitel x Hoerspiel-Sprache: Saetze mit Rede + Nachbarn als Kontext, Gemini 3.8 Flash (Rolle caster,
              Regler --modell) in Teilen a --teil Redesaetzen; Ausgangssprache als Referenzzeile. Kaputte/fehlende
              Antworten oder unbekannte Figur -> 1x einzeln neu (mit Kontext), danach Rueckfall Erzaehler (gezaehlt).
              Checkpoint work/ckpt/420/<kap>__<lg>.json mit Hash je Satz: geaenderter Satz -> neu zugeordnet.
              Drama-Modus (meta.modus drama bzw. --drama an): Sprecher steht am Knoten, kein LLM.
Eingang:      work/400_regie.json (content + production.sprechtext; Gate 400 frei), work/210_figuren.json +
              210_figuren_fest.json (Figurentabelle, pipeline/figuren), book.json (Bestellung, sprecher_regler),
              work/420_korrekturen.json (Lektorat; Neulauf ueberschreibt nicht).
Ausgabe:      work/420_sprecher.json {schema 2, sprachen {lg: stufe, figuren, besetzung, text}, saetze {tid: {lg:
              {seg [{t, s (kanonischer Name | Erzaehler), f (Figur-id), u?, b? (Begleitsatz), p? (pruefen)}],
              h, q, rf?, pruefen?}}}, meta}; work/420_pruefung.json; Altsicht work/sprecher.json.
Gate:         je Hoerspiel-Sprache: Abdeckung 100 %, Rekonstruktion, Sprecher in Figurentabelle, Aktualitaet,
              Figurentabelle vorhanden, Gate 400 frei, Sprecher mit spricht:false -> Stopp; Figurensegment mit
              Erzaehltext ausserhalb der Zeichen / Erzaehlersegment mit Anfuehrungszeichen, Figur ohne Anzeigename,
              Rueckfaelle > 1 %, unsicher > 5 %, Konsistenz zwischen Hoerspiel-Sprachen < 98 % -> Mensch;
              Hoerspiel bestellt -> Lektorat immer Mensch (Freigabe gilt bei gleichem ausgabe_hash).
Kosten:       usage_log Stage 420 mit Sprache.
Regler:       --modell, --teil 40, --drama an|aus|auto, --rueckfall-max, --unsicher-max, --konsistenz-min
              (book.json sprecher_regler); --kapitel c001,c002 / --satz ID (neu zuordnen), --neu (alles),
              --sprecher ID:IDX=FIGUR, --segmente ID=JSON, --korrektur-weg ID (je --lang), --trocken.
              Figuren (210_figuren_fest): --anzeige ID:LG=NAME, --zusammen WEG=ZIEL, --nur-erwaehnt ID, --spricht ID.
Aufruf:       py -3.11 -m pipeline.s420_sprecher <werk> [Regler] [--wer CK]
Exit: 0 auto, 2 Stopp, 3 Mensch, 1 Fehler.
"""
import argparse
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from config import config
from pipeline import api_layer, bestellung, gate, manifest, mock, status, usage_log
from pipeline import figuren as F
from pipeline import redegrenzen as RG
from pipeline import redetrennung as R
from pipeline import spuren as SP

STAGE = "420"
SCHEMA = 2
PROMPT_V = 3
ERZ = "Erzaehler"
TYPEN = {"s", "dl", "qt", "vs"}
REGLER_STD = {"modell": None, "teil": 40, "vorfilter": True, "drama": None,
              "rueckfall_max": 0.01, "unsicher_max": 0.05, "konsistenz_min": 0.98}
LANG_NAME = {"en": "English", "de": "German", "fr": "French", "es": "Spanish", "it": "Italian"}
ERZ_NAMEN = {"erzaehler", "erzähler", "narrator", "narration", "narrateur", "narratore", "narrador", "erz"}
KONTEXT_DAVOR = 3

# Rede-Spur (Cockpit, Altabnehmer): einfache Zeichen bewusst NICHT – ’ ist meist Apostroph
OEFFNEN, SCHLIESSEN, BEIDES = set("“„»"), set("”«"), set('"')
ZEICHEN = OEFFNEN | SCHLIESSEN | BEIDES
_ZITAT = re.compile(r'(“[^”]*”|„[^“]*“|"[^"]*"|»[^«]*«|«[^»]*»)')


# ============================================================ Ablage
def pfad(werk):
    return config.work_path(werk, "420_sprecher")


def alt_pfad(werk):
    return os.path.join(config.work_dir(werk), "sprecher.json")


def korr_pfad(werk):
    return os.path.join(config.work_dir(werk), "420_korrekturen.json")


def _json(p, leer=None):
    if not os.path.exists(p):
        return leer
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def laden(werk):
    return _json(pfad(werk))


def segmente(werk, tid, lg):
    """Segmente eines Satzes (nur Saetze mit Rede), sonst None (= ganz Erzaehler)."""
    a = laden(werk) or {}
    return (((a.get("saetze") or {}).get(tid) or {}).get(lg) or {}).get("seg")


# ============================================================ Besetzung (Altsicht, Cockpit) / Pruefung
def _ziele(b):
    """{lg: stufe} je bestelltem Hoerspiel."""
    z = {}
    for p in b.produkte_fuer(inhalt="hoerspiel"):
        z.setdefault(p["sprache"], p.get("stufe"))
    return z


def besetzung(c, lg, stufe):
    """Besetzung aus casting.json (nur noch Anzeige im Cockpit; 420 waehlt aus der Figurentabelle)."""
    bs = (((c or {}).get("rollen") or {}).get(lg) or {}).get(stufe)
    if bs is None:
        return None
    out = []
    for rolle, liste in (("ensemble", bs.get("ensemble")), ("statist", bs.get("statisten"))):
        for e in liste or []:
            if e.get("figur") and e["figur"] not in [x["figur"] for x in out]:
                out.append({"figur": e["figur"], "name": e.get("name_lg") or e.get(f"name_{lg}") or e["figur"],
                            "rolle": rolle})
    return out


def figurenliste(tab, lg):
    """Figuren der Tabelle als Besetzungs-Sicht {figur (kanonischer Name), name (Anzeige), id, rolle, spricht}."""
    return [{"figur": f["name"], "name": F.anzeige(f, lg), "id": f["id"], "rolle": "figur",
             "spricht": bool(f.get("spricht"))} for f in (tab or {}).get("figuren") or []]


def _norm(t):
    return re.sub(r"\s+", "", t or "")


def rekonstruiert(seg, original):
    return (isinstance(seg, list) and bool(seg) and all(isinstance(x, dict) and isinstance(x.get("t"), str) for x in seg)
            and _norm("".join(x["t"] for x in seg)) == _norm(original))


def _figuren(seg):
    return {x["s"] for x in seg or [] if x["s"] != ERZ}


def ist_erz(s):
    return str(s or "").strip().casefold() in ERZ_NAMEN


def aufloesen(s, idx):
    """Sprecherangabe (id, Name, Alias, Anzeige, Erzaehler) -> (s kanonisch | ERZ | None, id | None)."""
    if ist_erz(s):
        return ERZ, None
    f = idx.figur(s)
    if not f:
        return None, None
    return f["name"], f["id"]


def _segs_korrektur(seg, original, idx):
    """Korrektur-Segmente (s = id/Name/Alias/Erzaehler) -> (segmente, fehler)."""
    if not rekonstruiert(seg, original):
        return None, "rekonstruktion"
    out = []
    for x in seg:
        if not x["t"].strip():
            continue
        s, fid = aufloesen(x.get("s"), idx)
        if s is None:
            return None, "sprecher_unbekannt"
        y = {"t": x["t"], "s": s}
        if fid:
            y["f"] = fid
        for k in ("b", "p"):
            if x.get(k):
                y[k] = x[k]
        out.append(y)
    _begleit(out)
    return out, None


def _begleit(seg):
    """Erzaehlerstuecke in Saetzen mit Figurenrede = Begleitsatz (b:1, grau im Monitor)."""
    hat = any(x["s"] != ERZ for x in seg)
    for x in seg:
        if x["s"] == ERZ and hat:
            x["b"] = 1
        else:
            x.pop("b", None)
    return seg


# ============================================================ LLM: WER spricht
def _markiert(segs):
    """Redestuecke als ⟦n⟧…⟦/n⟧ markieren -> (text, anzahl)."""
    out, n = [], 0
    for x in segs:
        if x["rede"]:
            n += 1
            out.append(f"⟦{n}⟧{x['t']}⟦/{n}⟧")
        else:
            out.append(x["t"])
    return "".join(out), n


def _figurenblock(tab, lg):
    spr, stumm = [], []
    for f in (tab or {}).get("figuren") or []:
        auch = [a for a in f.get("aliase") or []][:14]
        z = f"- {f['id']} — {f['name']}" + (f"; also called: {', '.join(auch)}" if auch else "")
        if f.get("rolle"):
            z += f" ({f['rolle'][:60]})"
        (spr if f.get("spricht") else stumm).append(z)
    mehr = []
    for m in (tab or {}).get("mehrdeutig") or []:
        mehr.append(f"- \"{m['alias']}\": {' / '.join(m.get('kandidaten') or [])} – {m.get('regel', '')[:200]}")
    return "\n".join(spr) or "- (none)", "\n".join(stumm), "\n".join(mehr)


def _prompt(zeilen, tab, lg, src, kontext=None):
    """zeilen: [{"id", "text" (markiert)|None, "ref", "ctx"?}] in Lesereihenfolge."""
    spr, stumm, mehr = _figurenblock(tab, lg)
    out = []
    for z in zeilen:
        if z.get("id"):
            j = {"id": z["id"], "text": z["text"]}
            if z.get("ref"):
                j["ref"] = z["ref"]
        else:
            j = {"ctx": z["text"]}
        out.append(json.dumps(j, ensure_ascii=False))
    ctx = ("\nEARLIER LINES (context only):\n" + "\n".join(kontext) + "\n") if kontext else ""
    return f"""You assign speakers in a multi-voice audio drama ({LANG_NAME.get(lg, lg)}). Every quoted passage is
already marked as ⟦n⟧…⟦/n⟧. For EVERY marked passage of every line with an "id", say which FIGURE speaks it.
Do not change or split the text. Lines with "ctx" are narration for context only.

FIGURES (answer with the id before the dash):
{spr}
{('ONLY MENTIONED, NEVER SPEAK (never choose them):' + chr(10) + stumm + chr(10)) if stumm else ''}{('AMBIGUOUS NAMES:' + chr(10) + mehr + chr(10)) if mehr else ''}
Rules:
- Use the attribution in the narration ("whispered Bird-of-Evil" -> the figure that has this name or alias),
  forms of address, and the previous lines. Nicknames, titles and forms of address are listed as "also called".
- A narrator attribution like "said X" names the SPEAKER X, not the person addressed.
- Quoted thoughts -> the thinking figure. A quoted passage nobody speaks (a title, a sign, a single quoted word inside
  narration) -> "narrator".
- If you are not sure, still give your best guess and add "?" after the id (e.g. "zobeid?"). Mark real doubt.
- "ref" is the same line in the original ({LANG_NAME.get(src, src)}); use it to recognise names.

Return ONLY JSON: {{"<line id>": {{"1": "<figure id>", "2": "<figure id>"}}}}
{ctx}
LINES (in reading order):
{chr(10).join(out)}"""


def _llm(prompt, modell=None):
    p = api_layer.parse_json(api_layer.call_model("caster", prompt, temperature=0.1, max_tokens=8000,
                                                  modell=modell or None))
    if not isinstance(p, dict):
        raise ValueError("Antwort ist kein JSON-Objekt")
    return p


def _antwort(a, segs, idx):
    """Antwort eines Satzes ({n: id}) + Redesegmente -> (seg | None, fehler, unbekannt[])."""
    n_rede = sum(1 for x in segs if x["rede"])
    if not isinstance(a, dict):
        return None, "keine_antwort", []
    out, k, unbekannt, fehler = [], 0, [], None
    for x in segs:
        if not x["rede"]:
            y = {"t": x["t"], "s": ERZ}
            out.append(y)
            continue
        k += 1
        v = a.get(str(k), a.get(k))
        u = False
        if isinstance(v, dict):
            u = bool(v.get("u"))
            v = v.get("f") or v.get("id") or v.get("s")
        v = str(v or "").strip()
        if v.endswith("?"):
            u, v = True, v[:-1].strip()
        y = {"t": x["t"]}
        if ist_erz(v):
            y.update(s=ERZ, p="zitat_erzaehler")
        else:
            f = idx.figur(v)
            if f is None:
                if v:
                    unbekannt.append(v)
                fehler = "sprecher_unbekannt" if v else "keine_antwort"
                y.update(s=ERZ, p="sprecher_unbekannt")
            else:
                y.update(s=f["name"], f=f["id"])
        if u:
            y["u"] = 1
        if x.get("p"):
            y["p"] = x["p"]
        if x.get("art"):
            y["art"] = x["art"]
        out.append(y)
    if k != n_rede:
        fehler = "zaehlung"
    return _begleit(out), fehler, unbekannt


def zuordnen(items, tab, lg, src, rg, kontext_fn):
    """items [{"id", "segs", "ref", "vor": [ctx-zeilen]}] -> ({tid: rec}, llm_aufrufe).
    Fehlt tid im Ergebnis -> keine Antwort (Abdeckung)."""
    idx = F.Index.aus(tab)
    out, offen, n = {}, [], 0
    teil = max(1, int(rg["teil"]))

    def zeilen_fuer(t):
        z = []
        for it in t:
            for c in it.get("vor") or []:
                z.append({"text": c})
            z.append({"id": it["id"], "text": _markiert(it["segs"])[0], "ref": it.get("ref")})
        return z

    def eins(a):
        i, t = a
        try:
            return i, t, _llm(_prompt(zeilen_fuer(t), tab, lg, src, kontext_fn(t[0]["id"])), rg.get("modell")), None
        except EnvironmentError:
            raise
        except Exception as ex:
            return i, t, None, ex
    teile = [(i, items[i:i + teil]) for i in range(0, len(items), teil)]
    erg, _info = SP.parallel(None, STAGE, teile, eins, SP.anzahl(stage=STAGE), fortschritt_an=False, text=False)
    for i, t, p, ex in erg:
        n += 1
        if ex is not None:
            print(f"    [{lg}] Teil {i // teil + 1}: Antwort unbrauchbar ({str(ex)[:80]}) -> einzeln neu")
            offen += t
            continue
        for it in t:
            seg, fe, unb = _antwort(p.get(it["id"]), it["segs"], idx)
            if fe:
                offen.append(it)
            else:
                out[it["id"]] = {"seg": seg, "q": "llm"}
    for it in offen:                                   # 1x einzeln neu (mit Kontext)
        n += 1
        try:
            p = _llm(_prompt(zeilen_fuer([it]), tab, lg, src, kontext_fn(it["id"])), rg.get("modell"))
        except EnvironmentError:
            raise
        except Exception:
            continue                                   # bleibt ohne Antwort -> Abdeckung
        seg, fe, unb = _antwort(p.get(it["id"]), it["segs"], idx)
        if seg is None:
            continue
        rec = {"seg": seg, "q": "llm"}
        if fe:                                         # unbekannte Figur bleibt beim Erzaehler -> Rueckfall
            rec.update(q="rueckfall", rf=fe)
            if unb:
                rec["unbekannt"] = sorted(set(unb))
        out[it["id"]] = rec
    return out, n


def mock_seg(text, figur):
    teile = [t for t in _ZITAT.split(text or "") if t and t.strip()]
    if not any(_ZITAT.fullmatch(t.strip()) for t in teile):
        return None
    return [{"t": t, "s": figur if (figur and _ZITAT.fullmatch(t.strip())) else ERZ} for t in teile]


def kosten_schaetzen(zeichen, saetze, sprachen=1, modell=None, teil=None):
    """Schaetzung Neu-Zuordnen in $ (Peak-Preis, ohne Cache): je Teil ~4.000 Zeichen Prompt (Figurentabelle);
    Ziel + Referenz + Kontext ~3x Ziel im Eingang; Antwort klein (nur ids). Token ~ Zeichen/4."""
    p = getattr(config, "PREISE", {}).get(modell or config.MODELS.get("caster")) or {}
    teile = max(1, -(-int(saetze) // int(teil or REGLER_STD["teil"])))
    ein = (3 * zeichen + 4000 * teile) / 4
    aus = 12 * saetze
    return sprachen * (ein * p.get("in", 0) + aus * p.get("out", 0)) / 1e6


# ============================================================ Regler / Korrekturen
def _regler(roh):
    r = dict(REGLER_STD)
    r.update({k: v for k, v in (roh.get("sprecher_regler") or {}).items() if k in REGLER_STD})
    return r


def regler_anwenden(rg, aend):
    rg = dict(rg)
    for k in REGLER_STD:
        if aend.get(k) is not None:
            rg[k] = None if aend[k] == "auto" else aend[k]
    return rg


def _regler_gueltig(rg):
    try:
        return (1 <= int(rg["teil"]) <= 200 and 0 <= float(rg["rueckfall_max"]) <= 1
                and 0 <= float(rg["unsicher_max"]) <= 1 and 0 <= float(rg["konsistenz_min"]) <= 1
                and rg["drama"] in (None, True, False) and rg["vorfilter"] in (True, False))
    except Exception:
        return False


def korrektur_setzen(werk, lg, tid, seg=None, idx=None, name=None, weg=False, wer=None):
    """Lektorat: Segmente eines Satzes fest setzen (420_korrekturen.json; Neulauf ueberschreibt nicht)."""
    k = _json(korr_pfad(werk), {}) or {}
    je = k.setdefault(lg, {})
    if weg:
        je.pop(tid, None)
    else:
        if seg is None:
            seg = [dict(x) for x in (segmente(werk, tid, lg) or [])]
            if not seg or not (0 <= idx < len(seg)):
                raise ValueError(f"{tid} [{lg}]: kein Segment {idx}")
            seg[idx]["s"] = name
            seg[idx].pop("f", None)
        for x in seg:
            x.pop("u", None)
            x["k"] = 2                    # Lektorat ab 09.12.2026: Grenzen gelten wie gesetzt
            if x.get("p") in ("sprecher_unbekannt", "zitat_erzaehler"):
                x.pop("p", None)
        je[tid] = seg
    k.setdefault("_protokoll", []).append({"wann": status.jetzt(), "wer": wer or "pipeline", "lg": lg, "id": tid,
                                           "aktion": "weg" if weg else "setzen"})
    manifest.json_atomar(korr_pfad(werk), k, indent=1)
    return k


# ============================================================ Lauf
def run(werk, wer=None, kapitel=None, neu=False, saetze=None, regler=None, trocken=False, spuren=None):
    wer = wer or "pipeline"
    g = gate.Gate(werk, STAGE, ruecksprung="420", wer=wer)
    b = bestellung.lesen(werk)
    rg = _regler(dict(b.roh))
    if regler and any(v is not None for v in regler.values()):
        rg = regler_anwenden(rg, regler)
        if not trocken:
            b = bestellung.feld_setzen(werk, sprecher_regler=rg)
    src = b.quellsprache or config.SOURCE_LANGUAGE
    ziele = _ziele(b)
    g.metrik("ziele", ziele)
    g.metrik("regler", {k: rg[k] for k in REGLER_STD})
    ip = config.work_path(werk, "400_regie")
    ok = g.pflicht("eingang", os.path.exists(ip), ruecksprung="400", text="400_regie.json vorhanden")
    ok = g.pflicht("hoerspiel", bool(ziele), ruecksprung="095", text="Hoerspiel bestellt") and ok
    ok = g.pflicht("regler", _regler_gueltig(rg), wert={k: rg[k] for k in REGLER_STD}, text="Regler im Bereich") and ok
    z = status.zustand(werk, "400")
    if trocken:
        g.hinweis("gate_400", z in status.FREI, text=f"Gate 400: {z}")
    else:
        ok = g.pflicht("gate_400", z in status.FREI, wert=z, ruecksprung="400", text=f"Gate 400 frei ({z})") and ok
    tab = F.laden(werk)
    ok = g.pflicht("figurentabelle", bool(tab and tab.get("figuren")), ruecksprung="210",
                   text="Figurentabelle 210 (work/210_figuren.json) vorhanden"
                        + ("" if tab and tab.get("figuren") else " – 210 neu laufen lassen")) and ok
    if not ok:
        g.entscheide(schreiben=not trocken)
        return g
    idx = F.Index.aus(tab)
    g.metrik("figuren", len(tab["figuren"]))
    g.metrik("figuren_sprechen", sum(1 for f in tab["figuren"] if f.get("spricht")))

    with open(ip, encoding="utf-8") as f:
        data = json.load(f)
    content = data.get("content") or {}
    sprech = (data.get("production") or {}).get("sprechtext") or {}
    drama = rg["drama"] if rg["drama"] is not None else (data.get("meta") or {}).get("modus") == "drama"
    korr = _json(korr_pfad(werk), {}) or {}
    ck = manifest.Checkpoint(werk, STAGE)
    kap_alle = []
    for tid in content:
        if tid[:4] not in kap_alle:
            kap_alle.append(tid[:4])
    kap_neu = set(kapitel or [])
    saetze = set(saetze or [])
    ausgabe = {"schema": SCHEMA, "werk": werk, "datum": status.jetzt(), "quelle": "work/400_regie.json",
               "sprachen": {}, "saetze": {}}
    pruef, je_sprache, ck_soll, n_llm = {}, {}, [], 0
    grenz_ablage = RG.laden(werk)
    tab_h = manifest.hash_obj([(f["id"], f["name"], f.get("aliase"), f.get("spricht")) for f in tab["figuren"]]
                              + [tab.get("mehrdeutig")])

    for lg, stufe in sorted(ziele.items()):
        mit_sp = sum(1 for t in content if (sprech.get(t) or {}).get(lg) is not None)

        def text(tid, e, lg=lg):
            v = (sprech.get(tid) or {}).get(lg)
            return v if v is not None else e.get(lg, "")
        ref_lg = src if src != lg else None
        eingang_h = manifest.hash_obj({"tab": tab_h, "v": PROMPT_V, "drama": drama, "modell": rg["modell"]})
        usage_log.set_context(werk, STAGE, sprache=lg)
        recs_lg, texte, n_kand, offen_trocken, drama_fremd = {}, {}, 0, 0, []
        pruef_satz, llm_jobs, kap_fertig, regel_lg = {}, [], [], {}
        grenz_n = grenz_ok = grenz_offen = 0
        for kap in kap_alle:
            ck_soll.append((kap, lg))
            alles = [(t, e) for t, e in content.items() if t.startswith(kap) and isinstance(e, dict)]
            if drama:
                zerlegt = {t: {"seg": [{"t": text(t, e), "rede": True}], "pruefen": []}
                           for t, e in alles if e.get("type") == "dl" and e.get("sprecher")}
            else:
                zerlegt = R.kapitel(alles, lg, text)
                # 13.12.2026: unklare Grenzen (Einschub, fehlende Zeichen) -> gespeicherter bzw. neuer Modellvorschlag
                alles_g = dict(alles)

                def text_g(t, alles_g=alles_g):
                    return text(t, alles_g[t])
                unklar = RG.anwenden(zerlegt, lg, text_g, grenz_ablage)
                if unklar and not trocken and not mock.aktiv():
                    usage_log.set_context(werk, STAGE, sprache=lg)
                    a_, o_ = RG.vorschlagen(unklar, zerlegt, [t for t, e in alles if e.get("type") in TYPEN], text_g,
                                            LANG_NAME.get(lg, lg), lg, lambda p: _llm(p, rg.get("modell")), grenz_ablage)
                    n_llm += a_
                    grenz_n, grenz_ok = grenz_n + len(unklar), grenz_ok + o_
                    manifest.json_atomar(RG.pfad(werk), grenz_ablage, indent=1)
                    unklar = RG.anwenden(zerlegt, lg, text_g, grenz_ablage)
                grenz_offen += len(unklar)
            kand = [(t, e) for t, e in alles if t in zerlegt]
            regel_lg.update({t: z["seg"] for t, z in zerlegt.items()})
            n_kand += sum(1 for t, _ in kand if any(x["rede"] for x in zerlegt[t]["seg"]))
            h = {}
            for t, e in kand:
                texte[t] = text(t, e)
                pruef_satz[t] = list(zerlegt[t]["pruefen"])
                h[t] = manifest.hash_text(texte[t] + "\x1f" + ((e.get(ref_lg) or "") if ref_lg else ""))
            alt_ck = (None if (neu or kap in kap_neu) else ck.lesen(kap, lg, eingang_h)) or {}
            a_recs, a_h = alt_ck.get("recs") or {}, alt_ck.get("h") or {}
            recs = {t: a_recs[t] for t, _ in kand if t in a_recs and a_h.get(t) == h[t] and t not in saetze
                    and (drama or a_recs[t].get("q") == "mock" or RG.passt(a_recs[t], zerlegt[t]["seg"], ERZ))}
            for t, _e in kand:                         # Saetze nur mit Pruefkennung, ohne Rede: ganz Erzaehler
                if t not in recs and not any(x["rede"] for x in zerlegt[t]["seg"]):
                    recs[t] = {"seg": [{"t": texte[t], "s": ERZ}], "q": "regel"}
            offen = [(t, e) for t, e in kand if t not in recs]
            if offen:
                if drama:
                    for t, e in offen:
                        s, fid = aufloesen(e.get("sprecher"), idx)
                        if s is None:
                            drama_fremd.append(f"{t}: {e.get('sprecher')}")
                            s = ERZ
                        recs[t] = {"seg": [dict({"t": texte[t], "s": s}, **({"f": fid} if fid else {}))], "q": "drama"}
                elif mock.aktiv():
                    fig = next((f for f in idx.sprechende()), None)
                    for t, e in offen:
                        seg = [dict({"t": x["t"], "s": fig["name"], "f": fig["id"]} if (x["rede"] and fig)
                                    else {"t": x["t"], "s": ERZ}) for x in zerlegt[t]["seg"]]
                        recs[t] = {"seg": _begleit(seg), "q": "mock"}
                elif trocken:
                    offen_trocken += len(offen)
                else:
                    ids = [t for t, e in alles if e.get("type") in TYPEN]
                    pos = {t: i for i, t in enumerate(ids)}
                    alles_d = dict(alles)

                    def kontext(tid, ids=ids, pos=pos, alles_d=alles_d):
                        i = pos[tid]
                        return [text(x, alles_d[x]) for x in ids[max(0, i - KONTEXT_DAVOR):i]]
                    items, vorher = [], None
                    offen_ids = {t for t, _ in offen}
                    for t in ids:                       # Nachbarsaetze ohne Rede als Kontext (max. 2 davor)
                        if t in offen_ids:
                            i = pos[t]
                            vor = [x for x in ids[max(0, i - 2):i] if x not in zerlegt and (vorher is None or pos[x] > vorher)]
                            items.append({"id": t, "segs": zerlegt[t]["seg"],
                                          "ref": (alles_d[t].get(ref_lg) or "") if ref_lg else "",
                                          "vor": [text(x, alles_d[x]) for x in vor]})
                            vorher = i
                    print(f"[420] {kap} [{lg}]: {len(items)} Redesaetze -> LLM")
                    llm_jobs.append({"kap": kap, "items": items, "kontext": lambda it, k=kontext: k(it),
                                     "recs": recs})
            kap_fertig.append((kap, recs, h, len(kand)))

        def kap_sichern(kap, recs, h, n_kand_k):
            for t in recs:
                if recs[t] is not None:
                    recs[t]["h"] = h[t]
            if not trocken:
                ck.schreiben(kap, lg, eingang_h, {"recs": recs, "h": {t: h[t] for t in recs}}, kandidaten=n_kand_k)

        info_k = {k[0]: k for k in kap_fertig}

        def llm_job(j):
            usage_log.set_context(werk, STAGE, sprache=lg)
            neu_r, n = zuordnen(j["items"], tab, lg, src, rg, j["kontext"])
            j["recs"].update(neu_r)
            kap_sichern(*info_k[j["kap"]])
            j["gesichert"] = True
            return n
        erg, sp_info = SP.parallel(werk, STAGE, llm_jobs, llm_job, SP.anzahl(b.roh, "sprecher_spuren", spuren, STAGE),
                                   einheit="Kapitel", gewicht=[sum(len(texte.get(x["id"], "")) for x in j["items"])
                                                               for j in llm_jobs])
        n_llm += sum(erg)
        if llm_jobs:
            SP.metriken(g, sp_info, praefix=f"{lg}_")
        gesichert = {j["kap"] for j in llm_jobs if j.get("gesichert")}
        for kap, recs, h, n_kand_k in kap_fertig:
            if kap not in gesichert:
                kap_sichern(kap, recs, h, n_kand_k)
            recs_lg.update(recs)
        # Aliasse aus Checkpoint neu aufloesen (Zusammenlegen im Lektorat aendert kanonische Namen)
        for r in recs_lg.values():
            for x in (r or {}).get("seg") or []:
                if x.get("f"):
                    fz = idx.figur(x["f"])
                    if fz:
                        x["s"], x["f"] = fz["name"], fz["id"]
        # Lektorat-Korrekturen
        veraltet, alt_projiziert = [], []
        for tid, seg in ((korr.get(lg) or {}).items()):
            e = content.get(tid)
            if not isinstance(e, dict):
                veraltet.append(tid)
                continue
            texte.setdefault(tid, text(tid, e))
            s, fe = _segs_korrektur(seg, texte[tid], idx)
            if s is None:
                veraltet.append(tid)
                continue
            if not any(x.get("k") for x in seg) and tid in regel_lg and R.zeichen_widerspruch(s, regel_lg[tid], ERZ):
                # Korrektur aus der Zeit vor der Redetrennung (ganzer Satz einer Figur): nur WER uebernehmen
                pj = R.projizieren(s, regel_lg[tid], ERZ)
                if pj:
                    _begleit(pj)
                    s = pj
                    alt_projiziert.append(tid)
            if tid not in recs_lg:
                n_kand += 1
            recs_lg[tid] = {"seg": s, "q": "manuell",
                            "h": manifest.hash_text(texte[tid] + "\x1f" + ((e.get(ref_lg) or "") if ref_lg else ""))}
        for t, r in recs_lg.items():
            if r is not None and pruef_satz.get(t):
                r["pruefen"] = pruef_satz[t]

        # ---- Gate je Sprache
        mit = {t: r for t, r in recs_lg.items() if r is not None}
        rede_ids = {t for t, r in mit.items() if r.get("q") != "regel"}
        fehlt = sum(1 for t, z in pruef_satz.items() if t not in recs_lg)
        abd = 1 - fehlt / n_kand if n_kand else 1.0
        if trocken and offen_trocken:
            g.hinweis(f"abdeckung_{lg}", False, wert=offen_trocken,
                      text=f"{lg}: {offen_trocken} Saetze wuerden neu zugeordnet (Probe, kein LLM)")
        else:
            g.pflicht(f"abdeckung_{lg}", fehlt == 0, wert=round(abd, 4), ruecksprung="420",
                      text=f"{lg}: Abdeckung Redesaetze {n_kand - fehlt}/{n_kand}"
                           + (f" – {fehlt} ohne Antwort nach Wiederholung" if fehlt else ""))
        rek = [t for t, r in mit.items() if not rekonstruiert(r["seg"], texte.get(t, ""))]
        g.pflicht(f"rekonstruktion_{lg}", not rek, wert=len(rek), text=f"{lg}: Rekonstruktion Segmente = Satz"
                  + (f" – verletzt: {', '.join(rek[:3])}" if rek else ""))
        unb = sorted({x["s"] for r in mit.values() for x in r["seg"] if x["s"] != ERZ and not idx.figur(x.get("f") or x["s"])})
        g.pflicht(f"sprecher_{lg}", not unb, wert=unb[:5], ruecksprung="210",
                  text=f"{lg}: Sprecher in Figurentabelle" + (f" – unbekannt: {', '.join(unb[:5])}" if unb else ""))
        stumm_spr = {}
        for t, r in mit.items():
            for x in r["seg"]:
                fz = idx.figur(x.get("f") or x["s"]) if x["s"] != ERZ else None
                if fz and not fz.get("spricht"):
                    stumm_spr.setdefault(fz["id"], []).append(t)
        g.pflicht(f"nur_erwaehnt_{lg}", not stumm_spr, wert={k: v[:5] for k, v in stumm_spr.items()}, ruecksprung="420",
                  text=f"{lg}: keine Rede bei Figuren 'nur erwaehnt'" + (
                      " – " + "; ".join(f"{k} ({len(v)}x, z. B. {v[0]})" for k, v in stumm_spr.items())
                      + " -> im Lektorat Sprecher aendern oder Figur auf 'spricht' setzen" if stumm_spr else ""))
        alt_h = [t for t, r in mit.items() if t in texte and r.get("q") != "manuell"
                 and r.get("h") != manifest.hash_text(texte[t] + "\x1f" + ((content[t].get(ref_lg) or "") if ref_lg else ""))]
        g.pflicht(f"aktualitaet_{lg}", not alt_h, wert=len(alt_h), text=f"{lg}: Aktualitaet (Hash = 400)")
        widerspruch = [t for t, r in mit.items() if r.get("q") not in ("manuell", "drama") and t in regel_lg
                       and R.zeichen_widerspruch(r["seg"], regel_lg[t], ERZ)]
        g.pruefe(f"zeichen_{lg}", not widerspruch, wert=len(widerspruch), bei_fehler="mensch", ruecksprung="420",
                 text=f"{lg}: Segmente passen zu den Anfuehrungszeichen" + (
                     f" – {len(widerspruch)} Saetze (Figur mit Erzaehltext oder Erzaehler mit Zeichen), z. B. "
                     f"{', '.join(widerspruch[:3])}" if widerspruch else ""))
        rf = [t for t, r in mit.items() if r.get("rf")]
        q_rf = len(rf) / n_kand if n_kand else 0.0
        g.max(f"rueckfaelle_{lg}", round(q_rf, 4), float(rg["rueckfall_max"]), ruecksprung="420")
        fig_s = [t for t, r in mit.items() if _figuren(r["seg"])]
        uns = [t for t in fig_s if any(x.get("u") for x in mit[t]["seg"])]
        q_u = len(uns) / len(fig_s) if fig_s else 0.0
        g.max(f"unsicher_{lg}", round(q_u, 4), float(rg["unsicher_max"]), ruecksprung="420")
        if drama:
            g.pruefe(f"drama_{lg}", not drama_fremd, wert=drama_fremd[:5], bei_fehler="mensch", ruecksprung="210",
                     text=f"{lg}: Drama-Rollennamen in Figurentabelle"
                          + (f" – fremd: {'; '.join(drama_fremd[:3])}" if drama_fremd else ""))
        gehoert = {}
        for r in mit.values():
            for x in r["seg"]:
                if x.get("f"):
                    gehoert[x["f"]] = gehoert.get(x["f"], 0) + len(x["t"])
        ohne_anz = F.ohne_anzeige(tab, [lg], set(gehoert))
        g.pruefe(f"anzeige_{lg}", not ohne_anz, wert=[i for i, _ in ohne_anz][:10], bei_fehler="mensch",
                 ruecksprung="420", text=f"{lg}: sprechende Figuren mit Anzeigename" + (
                     f" – ohne: {', '.join(i for i, _ in ohne_anz[:6])} (Monitor 420: Anzeigename waehlen)"
                     if ohne_anz else ""))
        fremd = {}
        for r in mit.values():
            for n in r.get("unbekannt") or []:
                fremd[n] = fremd.get(n, 0) + 1
        g.hinweis(f"unbekannt_{lg}", not fremd, wert=dict(sorted(fremd.items(), key=lambda x: -x[1])[:20]),
                  text=f"{lg}: genannte Sprecher nicht in der Figurentabelle (Rueckfall Erzaehler): "
                       + ", ".join(f"{n} ({k}x)" for n, k in sorted(fremd.items(), key=lambda x: -x[1])[:8])
                       + " -> im Lektorat Figur aufteilen/ergaenzen")
        if grenz_n or grenz_offen:
            g.hinweis(f"grenzen_{lg}", grenz_offen == 0, wert={"gefragt": grenz_n, "uebernommen": grenz_ok,
                                                               "offen": grenz_offen},
                      text=f"{lg}: unklare Redegrenzen – Modell gefragt {grenz_n}, uebernommen {grenz_ok}, "
                           f"nach Regel belassen {grenz_offen} (Kennung 'grenze_unklar' im Lektorat pruefen)")
        pr_n = {}
        for t, r in mit.items():
            for p in (r.get("pruefen") or []) + [x["p"] for x in r["seg"] if x.get("p")]:
                pr_n[p] = pr_n.get(p, 0) + 1
        g.hinweis(f"pruefen_{lg}", not pr_n, wert=pr_n,
                  text=f"{lg}: Saetze mit Kennung 'pruefen': " + ", ".join(f"{k} {v}" for k, v in sorted(pr_n.items())))
        g.hinweis(f"korrektur_alt_{lg}", not alt_projiziert, wert=alt_projiziert[:5],
                  text=f"{lg}: {len(alt_projiziert)} Lektorat-Korrektur(en) von vor der Redetrennung: Sprecher "
                       "uebernommen, Grenzen nach Anfuehrungszeichen (Begleitsatz Erzaehler)")
        g.hinweis(f"korrektur_{lg}", not veraltet, wert=veraltet[:5],
                  text=f"{lg}: Korrekturen veraltet/ungueltig: {', '.join(veraltet[:5])}")
        if mit_sp == 0 and content:
            g.hinweis(f"sprechtext_{lg}", False, text=f"{lg}: 400 ohne Sprechtext (Altfassung) – Lesetext segmentiert")
        stat = {}
        for r in mit.values():
            for x in r["seg"]:
                stat[x["s"]] = stat.get(x["s"], 0) + 1
        ges = sum(gehoert.values()) or 1
        je_sprache[lg] = {"stufe": stufe, "kandidaten": n_kand, "mit_rede": len(rede_ids), "rueckfaelle": len(rf),
                          "unsicher": len(uns), "widerspruch": len(widerspruch), "pruefen": pr_n,
                          "segmente": dict(sorted(stat.items(), key=lambda x: -x[1])),
                          "anteil": {k: round(100 * v / ges, 2) for k, v in sorted(gehoert.items(), key=lambda x: -x[1])}}
        figs = figurenliste(tab, lg)
        ausgabe["sprachen"][lg] = {"stufe": stufe, "figuren": figs,
                                   "besetzung": [x for x in figs if x["id"] in gehoert],
                                   "text": "sprechtext" if mit_sp else "lesetext"}
        for t, r in mit.items():
            r["seg"] = RG.abschnitte(t, [dict(x) for x in r["seg"]], texte.get(t, ""))
            ausgabe["saetze"].setdefault(t, {})[lg] = {k: v for k, v in r.items()
                                                       if k in ("seg", "h", "q", "rf", "unbekannt", "pruefen")}

        def zeile(t):
            return {"id": t, "text": texte.get(t, "")[:300],
                    "seg": [f"[{x['s']}{' ?' if x.get('u') else ''}] {x['t']}" for x in (mit.get(t) or {}).get("seg", [])]}
        pruef[lg] = {"unsicher": [zeile(t) for t in uns],
                     "rueckfall": [dict(zeile(t), grund=mit[t]["rf"], unbekannt=mit[t].get("unbekannt") or []) for t in rf],
                     "unbekannt": fremd, "widerspruch": [zeile(t) for t in widerspruch],
                     "nur_erwaehnt": stumm_spr, "ohne_anzeige": [i for i, _ in ohne_anz],
                     "drama_fremd": drama_fremd}

    # Konsistenz zwischen Hoerspiel-Sprachen (gleicher Satz, gleiche Figuren)
    if len(ziele) >= 2:
        l0, l1 = sorted(ziele)[:2]
        vergl = [t for t, v in ausgabe["saetze"].items() if l0 in v and l1 in v
                 and not v[l0].get("rf") and not v[l1].get("rf")]
        inkon = [t for t in vergl if _figuren(ausgabe["saetze"][t][l0]["seg"]) != _figuren(ausgabe["saetze"][t][l1]["seg"])]
        kons = 1 - len(inkon) / len(vergl) if vergl else 1.0
        g.min("konsistenz", round(kons, 4), float(rg["konsistenz_min"]), ruecksprung="420")
        pruef["inkonsistent"] = [{"id": t, l0: sorted(_figuren(ausgabe["saetze"][t][l0]["seg"])),
                                  l1: sorted(_figuren(ausgabe["saetze"][t][l1]["seg"]))} for t in inkon]

    g.metrik("llm_aufrufe", n_llm)
    g.metrik("je_sprache", je_sprache)
    g.mock(0 if mock.aktiv() else sum(1 for v in ausgabe["saetze"].values() for r in v.values() if r.get("q") == "mock"),
           ruecksprung="420")
    ausgabe["saetze"] = dict(sorted(ausgabe["saetze"].items()))
    aus_hash = manifest.hash_obj({"s": {t: {lg: RG.ohne_kennung(r["seg"]) for lg, r in v.items()} for t, v in ausgabe["saetze"].items()},
                                  "a": {lg: [(x["id"], x["name"]) for x in v["besetzung"]]
                                        for lg, v in ausgabe["sprachen"].items()}})
    g.metrik("ausgabe_hash", aus_hash)
    ausgabe["meta"] = {"prompt_v": PROMPT_V, "modell": rg["modell"] or config.MODELS.get("caster"), "drama": drama,
                       "regler": {k: rg[k] for k in REGLER_STD}, "je_sprache": je_sprache, "ausgabe_hash": aus_hash,
                       "figurentabelle": tab_h}
    freigegeben = g.freigabe(aus_hash, "Zuordnung unveraendert")
    if not trocken:
        manifest.json_atomar(pfad(werk), ausgabe, indent=1)
        manifest.json_atomar(os.path.join(config.work_dir(werk), "420_pruefung.json"), pruef, indent=1)
        _altsicht(werk, ausgabe, src, ziele)
        if not kapitel and not saetze:
            ck.aufraeumen(ck_soll)
    g.entscheide(mensch_immer=bool(ziele) and not freigegeben,
                 mensch_grund="Hoerspiel bestellt: Figuren-Lektorat (Sprecher je Segment, Anzeigenamen) pruefen",
                 schreiben=not trocken)
    g.ausgabe, g.pruef = ausgabe, pruef
    return g


def _altsicht(werk, ausgabe, src, ziele):
    """work/sprecher.json im Altformat fuer tools (bis zu deren Umbau)."""
    p = alt_pfad(werk)
    alt = _json(p)
    bak = os.path.join(config.work_dir(werk), "sprecher_v1.json")
    if alt and not os.path.exists(bak):
        manifest.json_atomar(bak, alt, indent=1)
    out = {}
    for t, v in ausgabe["saetze"].items():
        e = {}
        for lg, r in v.items():
            e[lg] = [{"t": x["t"], "s": x["s"]} for x in r["seg"]]
            if any(x.get("u") for x in r["seg"]):
                e["pruefen"] = True
        out[t] = e
    manifest.json_atomar(p, out, indent=1)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Stage 420 Sprecher / Figuren-Lektorat")
    ap.add_argument("werk")
    ap.add_argument("--wer")
    ap.add_argument("--modell")
    ap.add_argument("--teil", type=int)
    ap.add_argument("--vorfilter", choices=("an", "aus"), help="ohne Wirkung (Redetrennung nach Zeichen)")
    ap.add_argument("--drama", choices=("an", "aus", "auto"))
    ap.add_argument("--rueckfall-max", type=float)
    ap.add_argument("--unsicher-max", type=float)
    ap.add_argument("--konsistenz-min", type=float)
    ap.add_argument("--kapitel", help="c001,c002: neu zuordnen")
    ap.add_argument("--satz", action="append", help="Satz-ID neu zuordnen")
    ap.add_argument("--neu", action="store_true", help="alles neu zuordnen (ohne Checkpoint)")
    ap.add_argument("--sprecher", action="append", metavar="ID:IDX=FIGUR")
    ap.add_argument("--segmente", action="append", metavar="ID=JSON")
    ap.add_argument("--korrektur-weg", action="append", metavar="ID")
    ap.add_argument("--anzeige", action="append", metavar="FIGUR:LG=NAME", help="Anzeigename hart setzen ('' = Vorschlag)")
    ap.add_argument("--zusammen", action="append", metavar="WEG=ZIEL", help="Figuren zusammenlegen")
    ap.add_argument("--aufteilen", action="append", metavar="FIGUR=NAME:ALIAS|ALIAS",
                    help="neue Figur NAME aus FIGUR, Aliasse wandern mit")
    ap.add_argument("--nur-erwaehnt", action="append", metavar="FIGUR")
    ap.add_argument("--spricht", action="append", metavar="FIGUR")
    ap.add_argument("--lang")
    ap.add_argument("--trocken", action="store_true")
    ap.add_argument("--spuren", type=int, help="gleichzeitige Kapitel")
    a = ap.parse_args(argv)
    wer = a.wer or "pipeline"
    an = {"an": True, "aus": False}
    regler = {"modell": a.modell, "teil": a.teil, "drama": "auto" if a.drama == "auto" else an.get(a.drama),
              "rueckfall_max": a.rueckfall_max, "unsicher_max": a.unsicher_max, "konsistenz_min": a.konsistenz_min}
    try:
        korr = a.sprecher or a.segmente or a.korrektur_weg
        fig = a.anzeige or a.zusammen or a.aufteilen or a.nur_erwaehnt or a.spricht
        if (korr or fig or any(v is not None for v in regler.values())) and not a.trocken:
            from pipeline import s080_mandant
            s080_mandant.darf(a.werk, "entscheiden", wer)
        for x in a.anzeige or []:
            k, v = x.split("=", 1)
            fid, lg = k.rsplit(":", 1)
            F.anzeige_setzen(a.werk, fid, lg, v, wer)
        for x in a.zusammen or []:
            weg, ziel = x.split("=", 1)
            F.zusammenlegen(a.werk, weg.strip(), ziel.strip(), wer)
        for x in a.aufteilen or []:
            fid, rest = x.split("=", 1)
            name, _, al = rest.partition(":")
            print("neue Figur:", F.aufteilen(a.werk, fid.strip(), [s for s in al.split("|") if s.strip()], name, wer))
        for x in a.nur_erwaehnt or []:
            F.spricht_setzen(a.werk, x, False, wer)
        for x in a.spricht or []:
            F.spricht_setzen(a.werk, x, True, wer)
        if korr:
            lg = a.lang
            if not lg:
                z = sorted(_ziele(bestellung.lesen(a.werk)))
                if len(z) != 1:
                    raise ValueError(f"--lang noetig (Hoerspiel-Sprachen: {', '.join(z) or 'keine'})")
                lg = z[0]
            for x in a.sprecher or []:
                tid_i, name = x.split("=", 1)
                tid, i = tid_i.rsplit(":", 1)
                korrektur_setzen(a.werk, lg, tid, idx=int(i), name=name, wer=wer)
            for x in a.segmente or []:
                tid, js = x.split("=", 1)
                korrektur_setzen(a.werk, lg, tid, seg=json.loads(js), wer=wer)
            for tid in a.korrektur_weg or []:
                korrektur_setzen(a.werk, lg, tid, weg=True, wer=wer)
        g = run(a.werk, wer, kapitel=a.kapitel.split(",") if a.kapitel else None, neu=a.neu, saetze=a.satz,
                regler=regler, trocken=a.trocken, spuren=a.spuren)
    except gate.GateHalt as e:
        print(e)
        return e.exit_code
    except (ValueError, PermissionError, RuntimeError) as e:
        print(f"[420] Fehler: {e}")
        return 1
    print(g.bericht())
    return gate.EXIT[g.ergebnis["ergebnis"]]


if __name__ == "__main__":
    sys.exit(main())
