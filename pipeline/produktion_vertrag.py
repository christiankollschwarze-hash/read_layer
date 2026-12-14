"""Vertrag der Stage 500 Audio-Produktion (Etappe 1, 14.12.2026): Ein- und Ausgabe, Hashes, Ablage.

"Sprechtext + Stimmen rein -> geschnittenes, geprueftes Audio mit Wortzeiten raus", je Audiosprache.
Form: config/schema/500_audio_produktion.schema.json. Hier die Regeln, die ein Schema nicht ausdruecken kann.

  eingang(werk, b, lg)        Eingang einer Sprache aus 400, 410 (casting), 420, 430 (VertragsFehler, wenn unmoeglich)
  eingang_fehler(e)           [Text] – Schema, doppelte ids, Spannen decken Sprechtext, Figuren besetzt, Bloecke
  manifest_laden(werk, lg)    work/500_produktion_<lg>.json als manifest.Manifest (Kopf des Vertrags gesetzt)
  manifest_fehler(d, e=None)  [Text] – Schema, Wortzeiten monoton und in der Dauer, Block vorhanden; mit e: Abdeckung
  form_fehler(art, d)         nur Schema (eingang | produktion | hoerliste | korrekturen | wortbruecke)

Schluessel im Manifest: block/<block-id>, hoerbuch/<tid>, hoerspiel/<tid> (Hoerspiel nur Saetze mit Figurenanteil,
alle anderen = Hoerbuch-Satz, wie bisher 520). 'datei' ist beim Satz die Endfassung, 'roh' die Rohfassung.

Hashes: was ein Regler ausloest, steht hier und nur hier:
  block_hash   Text, Motor, Modell, Stimme, Synthese-Regler      -> neue Aufnahme (kostet)
  zeiten_hash  Aufnahme, gesprochener Text, Tempo                -> Block neu ausrichten (MMS_FA)
  satz_hash    Aufnahme, Wortzeiten, Text/Abbildung, Tempo, Raender, Figurenstimme, Korrektur -> neu schneiden/VC/FA,
               keine neue Aufnahme
  kapitel_hash satz_hash der Saetze, Lautheits-Regler              -> nur Pegel neu
"""
import functools
import json
import os
import re

from config import config
from pipeline import manifest

VERTRAG = 1
VERSION = 1                      # Rechenweg; hochzaehlen = alles neu schneiden (nicht neu vertonen)
SYNTHESE_VERSION = 1             # hochzaehlen = alles neu vertonen
ZEITEN_VERSION = 1               # hochzaehlen = alle Bloecke neu ausrichten (MMS_FA)
EINHEIT = "sekunden_clip_relativ_endfassung_500"
ERZ = "Erzaehler"
SPUREN = ("hoerbuch", "hoerspiel")
ROH = {"hoerbuch": "audio", "hoerspiel": "hoerspiel"}
FINAL = {"hoerbuch": "audio_final", "hoerspiel": "hoerspiel_final"}
SCHEMA_PFAD = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "config", "schema",
                           "500_audio_produktion.schema.json")
QWEN_MODELL = "Qwen3-TTS-12Hz-1.7B-Base"
WEGE = {"chatterbox": ("modal", "Chatterbox laeuft auf Modal"), "qwen": ("modal", "Qwen laeuft auf Modal"),
        "gemini": ("api", "Gemini-TTS")}
TOLERANZ_S = 0.05                # Wortzeit darf so weit hinter dem Clipende liegen (wie 530 toleranz_s)
SYNTHESE_REGLER = ("ex", "cfg")  # nur Chatterbox
SCHNITT_REGLER = ("vor", "nach")
VC_REGLER = ("ueberblend_ms", "figur_pegel")      # nur Hoerspiel: Einbau der Figurenstimme
LAUTHEIT_REGLER = ("lufs", "peak_max")


class VertragsFehler(ValueError):
    """Eingang laesst sich nicht bilden. .ruecksprung = Stage, die es beheben muss."""
    def __init__(self, text, ruecksprung):
        super().__init__(text)
        self.ruecksprung = ruecksprung


# ============================================================ Ablage
def produktion_pfad(werk, lg):
    return config.work_path(werk, f"500_produktion_{lg}")


def hoerliste_pfad(werk):
    return config.work_path(werk, "500_hoerliste")


def korrekturen_pfad(werk):
    return config.work_path(werk, "500_korrekturen")


def wortbruecke_pfad(werk):
    return config.work_path(werk, "500_wortbruecke")


def roh_dir(werk, lg, spur):
    return os.path.join(config.book_dir(werk), "fassungen", lg, ROH[spur])


def block_dir(werk, lg):
    """Aufnahmen der Bloecke (beide Spuren), je Versuch n: <id>.<hash>.v<n>.wav roh, ….tempo.wav, ….json (Wortzeiten,
    Vorgabe des Motors)."""
    return os.path.join(roh_dir(werk, lg, "hoerbuch"), "_bloecke")


def final_dir(werk, lg, spur):
    return os.path.join(config.book_dir(werk), "fassungen", lg, FINAL[spur])


def kap_von(tid):
    return str(tid).split("_")[0]


def _json(p):
    if not os.path.exists(p):
        return None
    with open(p, encoding="utf-8") as f:
        return json.load(f)


# ============================================================ Schema
@functools.lru_cache(maxsize=None)
def _pruefer(art):
    import jsonschema
    with open(SCHEMA_PFAD, encoding="utf-8") as f:
        s = json.load(f)
    if art not in s["$defs"]:
        raise ValueError(f"unbekannte Form {art!r}")
    return jsonschema.Draft202012Validator({"$schema": s["$schema"], "$defs": s["$defs"], "$ref": f"#/$defs/{art}"})


def form_fehler(art, d, hoechstens=20):
    """Verstoesse gegen das Schema als '<Pfad>: <Text>'."""
    out = []
    for f in _pruefer(art).iter_errors(d):
        out.append(f"{'/'.join(str(x) for x in f.absolute_path) or art}: {f.message[:200]}")
        if len(out) >= hoechstens:
            break
    return out


# ============================================================ Hashes
def _auswahl(rg, felder):
    return {k: rg.get(k) for k in felder}


def block_hash(e, block, rg):
    """Aufnahme eines Blocks. Tempo, Raender und Lautheit zaehlen nicht: sie aendern die Aufnahme nicht. Auch die
    Fish-Kennung nicht: 410 traegt sie erst nach, wenn das Modell der Stimme angelegt ist – sonst waere alles neu zu bezahlen."""
    erz, mo = e["stimmen"]["erzaehler"], e["motor"]
    return manifest.hash_obj({"v": SYNTHESE_VERSION, "t": block["text"], "e": mo["engine"], "m": mo["modell"],
                              "s": {k: erz.get(k) for k in ("stimme", "gemini_id", "referenz", "adapter")},
                              "d": block.get("stil") or None,
                              "r": _auswahl(rg, SYNTHESE_REGLER) if mo["engine"] == "chatterbox" else None})


def zeiten_hash(aufnahme_hash, block, tempo):
    """Wortzeiten eines Blocks: gleiche Aufnahme, gleicher gesprochener Text, gleiches Tempo -> keine neue Ausrichtung."""
    return manifest.hash_obj({"v": ZEITEN_VERSION, "d": aufnahme_hash, "t": block["abschnitte"], "tempo": tempo})


def satz_hash(e, satz, spur, aufnahme, tempo, rg):
    """Endfassung eines Satzes vor der Lautheit. aufnahme: Hash aus Blockaufnahme und ihren Wortzeiten (eine Wiederholung
    hat denselben block_hash, aber anderen Klang). Figurenstimmen zaehlen nur in der Hoerspielspur. Wortzeiten von Hand
    zaehlen nicht: sie aendern den Klang nicht (produktion_saetze.satz_bewerten setzt sie ein)."""
    figuren = {}
    if spur == "hoerspiel":
        figuren = {s["fig"]: e["stimmen"]["figuren"].get(s["fig"]) for s in satz["spannen"] if s["fig"] != ERZ}
    return manifest.hash_obj({"v": VERSION, "b": aufnahme, "l": satz["lesetext"], "g": satz["gesprochen"],
                              "a": satz["abbildung"], "sp": satz["spannen"], "tempo": tempo, "f": figuren,
                              "r": _auswahl(rg, SCHNITT_REGLER + (VC_REGLER if spur == "hoerspiel" else ()))})


def kapitel_hash(satz_hashes, rg):
    """satz_hashes: satz_hash je Satz in Hoerreihenfolge."""
    return manifest.hash_obj({"v": VERSION, "s": list(satz_hashes), "r": _auswahl(rg, LAUTHEIT_REGLER)})


# ============================================================ Eingang
def _motor(b, lg, stufen, vorgabe, c):
    """-> (engine, stufe, erzaehler-info)."""
    from pipeline import fish_motor
    from pipeline import s500_vertonung_gemini as s500
    from pipeline import s503_vertonung_fish as s503
    if any(fish_motor.engine(b.roh, lg, s) == "fish" for s in stufen):
        engine = "fish"
        stufe, info, fe = s503.stimme_fish(c, lg)
    else:
        engine, stufe, fe = s500.engine_waehlen(stufen, vorgabe)
        if fe:
            raise VertragsFehler(f"{lg}: {fe}", "095")
        info, fe = s500.stimme(c, lg, stufe, engine)
        if not fe and engine == "chatterbox":
            fe = s500.adapter_pruefen((info or {}).get("adapter"))
        if not fe and engine == "qwen":
            info["modell"] = QWEN_MODELL
            if not fish_motor.klon_clip(info["stimme"], lg):
                fe = f"{info['stimme']} ohne Klon-Clip klon_{lg}.wav (Qwen spricht nur nach Referenz)"
        if engine == "gemini":
            from pipeline import eu_modus
            if eu_modus.aktiv(b=b):
                raise VertragsFehler(f"{lg}: Gemini-TTS im EU-Modus gesperrt – Motor Fish waehlen", "095")
    if fe:
        raise VertragsFehler(f"{lg}: Erzaehlerstimme – {fe}", "410")
    return engine, stufe, {k: info.get(k) for k in ("stimme", "fish_id", "gemini_id", "referenz", "modell", "adapter")}


def _ensemble(c, lg, stufe):
    """({figur: ensemble-eintrag}, {statisten}) der Hoerspiel-Besetzung."""
    bs = ((c.get("rollen") or {}).get(lg) or {}).get(stufe) or {}
    return ({x["figur"]: x for x in bs.get("ensemble") or [] if x.get("figur")},
            {x["figur"] for x in bs.get("statisten") or [] if x.get("figur")})


def eingang(werk, b, lg, vorgabe=None, block_min=2000, block_max=2500):
    """Eingang einer Audiosprache. vorgabe: Motor von Hand (Regler 'motor'), nur ohne audio_motor fish.
    Bloecke: Fish aus 430 (Groesse dort geregelt), alle anderen Motoren hier nach derselben Regel gebildet
    (s430.bloecke_bilden: ab block_min am Absatz, ab block_max am Satz, Kapitelwechsel immer neu)."""
    from pipeline import fish_motor
    from pipeline import s410_casting as s410
    from pipeline import s420_sprecher as s420
    from pipeline import s430_fish_regie as s430
    from pipeline import s500_vertonung_gemini as s500
    from pipeline import s530_wortzeiten as s530
    pf = {"400": config.work_path(werk, "400_regie"), "410": s410.casting_pfad(werk), "420": s420.pfad(werk),
          "430": s430.pfad(werk), "340": config.work_path(werk, "340_wortalignment")}
    data, c = _json(pf["400"]), _json(pf["410"])
    if not data:
        raise VertragsFehler("400_regie.json fehlt", "400")
    if not c:
        raise VertragsFehler("casting.json fehlt", "410")
    stufen = s500._stufen(b).get(lg)
    if not stufen:
        raise VertragsFehler(f"{lg}: kein Audio bestellt", "095")
    engine, stufe, erz = _motor(b, lg, stufen, vorgabe, c)
    hs_stufe = s420._ziele(b).get(lg)
    ens, stat = _ensemble(c, lg, hs_stufe) if hs_stufe else ({}, set())
    lex, _ = s500._lexikon(werk, lg)

    regie = None
    if engine == "fish":
        regie = ((_json(pf["430"]) or {}).get("sprachen") or {}).get(lg)
        if not regie:
            raise VertragsFehler(f"{lg}: Fish-Regie 430 fehlt", "430")
        if ab := s430.sprechtext_abweichung({"sprachen": {lg: regie}}, data, lg):
            raise VertragsFehler(f"{lg}: Fish-Regie 430 ist aelter als der Sprechtext aus 400: " + _liste(ab), "430")
        bts, bloecke = regie["beitraege"], regie["bloecke"]
    else:
        segs = (_json(pf["420"]) or {}).get("saetze") or {}
        if hs_stufe and not segs:
            raise VertragsFehler(f"{lg}: 420_sprecher.json fehlt", "420")
        segs_fn = (lambda t: ((segs.get(t) or {}).get(lg) or {}).get("seg")) if hs_stufe else None
        bts, _ = s430.beitraege_bauen(data, lg, segs_fn, {**ens, "_statisten": stat})
        bloecke = s430.bloecke_bilden(bts, int(block_min), int(block_max))
    je_satz, nach_id = {}, {x["id"]: x for x in bts}
    for x in bts:                                          # Echo-Fuellung (tid ...~f) wird gesprochen, gehoert zu keinem Satz
        je_satz.setdefault(x["tid"], []).append({k: x[k] for k in ("id", "fig", "text", "c") if x.get(k) is not None})

    texte = s530.saetze_text(data, lg)
    saetze = []
    for u in s500.einheiten(data, lg)[0]:
        lese, _, abb = texte.get(u["id"]) or (u["text"], None, [])
        saetze.append({"id": u["id"], "kapitel": "ansage" if u["typ"] == "ansage" else kap_von(u["id"]), "typ": u["typ"],
                       "lesetext": lese, "sprechtext": u["text"], "gesprochen": lex(u["text"]), "abbildung": abb,
                       "stil": u["style"], "pause_ms": u["pause"], "fremdsprache": u.get("sprache"),
                       "spannen": je_satz.get(u["id"]) or []})
    stil = {s["id"]: s["stil"] for s in saetze}
    blk = []
    for x in bloecke:
        teil = [nach_id[i] for i in x["ids"]]
        blk.append({"id": x["ids"][0], "kapitel": x["kap"], "ids": list(x["ids"]), "text": lex(s430.block_text(teil)),
                    "abschnitte": [{"id": y["id"], "text": lex(s430.klammern_weg(y["text"]))} for y in teil]})
        if engine == "gemini":
            blk[-1]["stil"] = s500.block_style([stil.get(t) or "" for t in dict.fromkeys(y["tid"] for y in teil)])
    if engine == "fish":
        w = fish_motor.weg(b, lg, sum(len(x["text"]) for x in blk))
        if w["stopp"]:
            raise VertragsFehler(f"{lg}: {w['stopp']}", "500")
        weg, grund = w["weg"], w["grund"]
    else:
        weg, grund = WEGE[engine]
    return {"vertrag": VERTRAG, "werk": werk, "sprache": lg, "spuren": ["hoerbuch"] + (["hoerspiel"] if hs_stufe else []),
            "motor": {"engine": engine, "stufe": stufe, "modell": erz.get("modell"), "weg": weg, "weg_grund": grund},
            "stimmen": {"erzaehler": erz, "figuren": {f: {"stimme": x.get("stimme") or "", "vc_ziel": x.get("vc_ziel"),
                                                          "korrektur": x.get("korrektur")} for f, x in ens.items()}},
            "saetze": saetze, "bloecke": blk, "bloecke_quelle": "430" if regie else "500",
            "quellen": {**{k: manifest.hash_datei(p) if os.path.exists(p) else None for k, p in pf.items()},
                        "lexikon": manifest.hash_obj([s["gesprochen"] for s in saetze])}}


def _nur_buchstaben(t):
    return re.sub(r"[\W_]+", "", t or "")


def _liste(ids):
    ids = list(ids)
    return ", ".join(ids[:5]) + (f" … ({len(ids)})" if len(ids) > 5 else "")


def _doppelt(ids):
    gesehen, out = set(), []
    for x in ids:
        if x in gesehen:
            out.append(x)
        gesehen.add(x)
    return out


def eingang_fehler(e):
    """Verstoesse im Klartext, leer = Eingang gilt."""
    from pipeline.s430_fish_regie import FUELL
    out = form_fehler("eingang", e)
    if out:
        return out
    if d := _doppelt(s["id"] for s in e["saetze"]):
        out.append("Satz-id doppelt: " + _liste(d))
    spannen = [x for s in e["saetze"] for x in s["spannen"]]
    pids = [x["id"] for x in spannen]
    if d := _doppelt(pids):
        out.append("Abschnitt-id doppelt: " + _liste(d))
    schief = [s["id"] for s in e["saetze"]
              if _nur_buchstaben("".join(x["text"] for x in s["spannen"])) != _nur_buchstaben(s["sprechtext"])]
    if schief:
        out.append("Redeabschnitte decken den Sprechtext nicht (420/430 veraltet): " + _liste(schief))
    if "hoerspiel" in e["spuren"]:
        figuren = {x["fig"] for x in spannen} - {ERZ}
        if ohne := sorted(figuren - set(e["stimmen"]["figuren"])):
            out.append("Figur ohne Stimme: " + _liste(ohne))
        if ziel := sorted(f for f in figuren & set(e["stimmen"]["figuren"]) if not e["stimmen"]["figuren"][f]["vc_ziel"]):
            out.append("Figur ohne VC-Zielstimme: " + _liste(ziel))
    in_bl = [i for x in e["bloecke"] for i in x["ids"] if FUELL not in i]
    if in_bl != pids:
        fehlt, fremd = sorted(set(pids) - set(in_bl)), sorted(set(in_bl) - set(pids))
        teile = ([f"fehlt {_liste(fehlt)}"] if fehlt else []) + ([f"unbekannt {_liste(fremd)}"] if fremd else [])
        out.append("Bloecke passen nicht zu den Saetzen: " + ("; ".join(teile) or "Reihenfolge oder Abschnitt doppelt"))
    kap = {x["id"]: s["kapitel"] for s in e["saetze"] for x in s["spannen"]}
    if quer := [x["id"] for x in e["bloecke"] if len({kap[i] for i in x["ids"] if i in kap}) > 1]:
        out.append("Block ueber Kapitelgrenze: " + _liste(quer))
    heim = {i: x["id"] for x in e["bloecke"] for i in x["ids"]}
    if geteilt := [s["id"] for s in e["saetze"] if len({heim[x["id"]] for x in s["spannen"] if x["id"] in heim}) > 1]:
        out.append("Satz in zwei Bloecken: " + _liste(geteilt))
    if schief := [x["id"] for x in e["bloecke"] if [y["id"] for y in x["abschnitte"]] != x["ids"]]:
        out.append("Block-Abschnitte passen nicht zu den ids: " + _liste(schief))
    return out


# ============================================================ Ausgabe
def manifest_laden(werk, lg):
    m = manifest.Manifest(werk, f"500_produktion_{lg}", stage="500")
    m.d.update(vertrag=VERTRAG, werk=werk, sprache=lg, einheit=EINHEIT)
    return m


def hoerspiel_saetze(e):
    """ids der Saetze mit Figurenanteil (nur sie haben eine eigene Hoerspiel-Endfassung)."""
    if "hoerspiel" not in e["spuren"]:
        return []
    return [s["id"] for s in e["saetze"] if any(x["fig"] != ERZ for x in s["spannen"])]


def wortzeiten_fehler(woerter, dauer, tol=TOLERANZ_S):
    """Zeiten relativ zum Clipanfang, monoton, innerhalb der Dauer. None = in Ordnung."""
    if not woerter:
        return "keine Wortzeiten"
    letzte_i, letzte_t = -1, 0.0
    for w in woerter:
        if w["i"] <= letzte_i:
            return f"Wort {w['i']}: Reihenfolge"
        if w["t1"] <= w["t0"]:
            return f"Wort {w['i']}: Ende nicht nach Anfang"
        if w["t0"] < letzte_t:
            return f"Wort {w['i']}: ueberlappt das vorige"
        if w["t1"] > dauer + tol:
            return f"Wort {w['i']}: endet nach dem Clip"
        letzte_i, letzte_t = w["i"], w["t1"]
    return None


def manifest_fehler(d, e=None):
    """Verstoesse im Klartext. e (Eingang): zusaetzlich fehlende und ueberzaehlige Saetze."""
    out = form_fehler("produktion", d)
    if out:
        return out
    ein = d["eintraege"]
    for k, x in ein.items():
        if k.startswith("block/"):
            continue
        if f"block/{x['block']}" not in ein:
            out.append(f"{k}: Block {x['block']} fehlt im Manifest")
        # nur Saetze mit passendem Befund (Hoerliste) duerfen schiefe oder keine Zeiten tragen
        if not set(x["befund"]) & {"monoton", "dauer", "ohne_zeiten", "fehler"}:
            if f := wortzeiten_fehler(x["woerter"], x["dauer"]):
                out.append(f"{k}: {f}")
    if e is not None:
        soll = {f"hoerbuch/{s['id']}" for s in e["saetze"]} | {f"hoerspiel/{t}" for t in hoerspiel_saetze(e)}
        ist = {k for k in ein if not k.startswith("block/")}
        if soll - ist:
            out.append("Saetze fehlen: " + _liste(sorted(soll - ist)))
        if ist - soll:
            out.append("Saetze nicht mehr im Text: " + _liste(sorted(ist - soll)))
    return out
