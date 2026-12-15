"""STAGE 500 NEU — Audio-Produktion (Umbau 500/510/520/530 zu einer Stage, CK 14.12.2026)

Funktion:     Sprechtext + Stimmen rein -> geschnittenes, geprueftes Audio mit Wortzeiten raus, je Audiosprache einzeln
              lauffaehig (--sprache). Ein Gate, ein Monitor, ein Kostenlog.
              Werke laufen nur mit book.json audio_produktion "neu" hier durch; alle anderen nehmen bis Etappe 6 die
              Altkette 500 510 520 530.
Ablauf:       Bloecke bilden -> Kosten schaetzen und freigeben -> Synthese -> Tempo -> Wortzeiten (MMS_FA) -> Blockpruefung
              (produktion_fliessband.py, produktion_motoren.py) -> Satzschnitt -> Satzpruefung -> Lautheit je Kapitel
              (produktion_saetze.py) -> Hoerspiel: Figurenstimmen (VC), nur diese Saetze erneut Wortzeiten, Pruefung,
              Lautheit (produktion_hoerspiel.py) -> Wortbruecke 340 <-> Wortzeiten (produktion_abschluss.py).
              Schlechte Bloecke und Bloecke mit schlechten Saetzen gehen intern zurueck zur Synthese.
Eingang:      work/400_regie.json, casting.json (410, freigegeben), 420_sprecher.json, 430_fish_regie.json (Fish),
              340_wortalignment.json (Wortbruecke), book.json (Bestellung, produktion_regler),
              work/500_korrekturen.json (Mensch: Annahmen, Wortzeiten, Schnittgrenzen; produktion_korrektur.py).
Kosten:       Schaetzung (Synthese, Wortzeiten, VC, Whisper, je x PUFFER) vor dem ersten Aufruf; Freigabe wie bisher (Budget
              Somnio, --kosten-freigeben, config.KOSTEN_KLEINBETRAG_USD), sonst Stopp. Der Betrag gilt auch fuer interne
              Wiederholungen. Kostenlog Stage 500, Teile synthese, fa, vc, pruefung (usage_log.teile).
Ausgabe:      siehe pipeline/produktion_vertrag.py (Schema config/schema/500_audio_produktion.schema.json):
              work/500_produktion_<lg>.json, 500_hoerliste.json, 500_korrekturen.json, 500_wortbruecke.json;
              fassungen/<lg>/audio|hoerspiel (roh), audio_final|hoerspiel_final (Endfassung).
Gate:         Scope <lg>:<spur>. Vorgaenger nicht frei, Casting nicht freigegeben, Vertrag verletzt, Regler ungueltig,
              Werkzeug fehlt, Kosten nicht freigegeben, Fish antwortet mit anderem Modell, Mock im Live-Lauf, Satz ohne
              Endfassung, Lauf nur --bis -> Stopp. Schwellen (REGLER_STD) verfehlt oder Rest auf der Hoerliste -> Mensch.
              Hoerspiel und Verlagswerke gibt immer ein Mensch frei. Die Freigabe gilt bei gleichem ausgabe_hash.
Regler:       book.json produktion_regler (REGLER_STD).
Aufruf:       py -3.11 -m pipeline.s500_produktion <werk> [--sprache de] [--trocken] [--wer CK]
              [--bis blockpruefung|satzpruefung|vc|lautheit] [--kosten-freigeben de=1.20] [--neu de:<block- oder satz-id>]
              Monitor (schreibt, dann Lauf): [--annehmen de:hoerbuch|hoerspiel|block:ID --grund TEXT]
              [--zeit de:hoerbuch:ID:WORT=T0,T1] [--grenzen de:BLOCK=T,T,...] [--regler NAME=WERT|standard] [--fish-weg de=api]
Exit: 0 auto, 2 Stopp, 3 Mensch, 1 Fehler.
"""
import argparse
import os
import shutil
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from config import config
from pipeline import bestellung, fortschritt, gate, kette, mock, produktion_vertrag as V, status, usage_log
from pipeline import produktion_abschluss as A, produktion_fliessband as F, produktion_hoerspiel as H
from pipeline import produktion_motoren as M, produktion_saetze as S

STAGE = "500"

TEILE = ("synthese", "fa", "vc", "pruefung")     # Kostenlog

# Standardwerte = bisherige Werte aus 430, 500, 503, 520, 530 (Test vergleicht sie, solange die Altmodule da sind)
REGLER_STD = {
    "motor": {},                 # {lg: gemini|chatterbox|qwen}, nur ohne audio_motor fish
    "block_min": 2000, "block_max": 2500, "versuche": 2,
    "ex": 0.5, "cfg": 0.5, "parallel": 8,
    "tempo": {},                 # {stimme|motor: faktor}; ohne Eintrag Chatterbox Adapter-Tempo, sonst 1,0
    "fa": "modal",
    "abdeckung_min": 0.85, "abdeckung_max": 1.15,
    "vor": 0.05, "nach": 0.12, "rand_max": 0.15,
    "lufs": -18.0, "lufs_tol": 1.0, "peak_max": -1.0,
    "sprache": "modal", "cer_verdacht": 0.35, "p_min": 0.5,
    "verdacht_max": 0.02, "ohne_fa_max": 0.01, "auffaellig_max": 0.01,
    "lautwoerter_min": 0.98, "anker_min": 0.95,
    "wortdauer_min": 0.015, "wortdauer_max": 2.0, "unplausibel_max": 0.01,   # min unter einem FA-Rahmen (20 ms)
    "ueberblend_ms": 12, "figur_pegel": True, "naht_db": 3.0, "vc_dauer_min": 0.7, "vc_dauer_max": 1.5,     # Hoerspiel
    "budget": getattr(config, "BUDGET_500_USD", 0.0),
}


# ============================================================ Regler
def regler(roh):
    r = {k: dict(v) if isinstance(v, dict) else v for k, v in REGLER_STD.items()}
    r.update({k: v for k, v in (roh.get("produktion_regler") or {}).items() if k in REGLER_STD and v is not None})
    return r


def regler_fehler(rg):
    """[Text], leer = gueltig."""
    def zahl(k, lo, hi):
        v = rg[k]
        return isinstance(v, (int, float)) and not isinstance(v, bool) and lo <= v <= hi
    grenzen = {"block_min": (500, 5000), "block_max": (500, 5000), "versuche": (0, 3), "ex": (0, 1), "cfg": (0, 1),
               "parallel": (1, 16), "abdeckung_min": (0, 1), "abdeckung_max": (1, 3), "vor": (0, 0.5), "nach": (0, 0.5),
               "rand_max": (0, 0.5), "lufs": (-30, -10), "lufs_tol": (0.1, 3), "peak_max": (-6, 0), "cer_verdacht": (0, 1),
               "p_min": (0, 1), "verdacht_max": (0, 1), "ohne_fa_max": (0, 1), "auffaellig_max": (0, 1),
               "lautwoerter_min": (0, 1), "anker_min": (0, 1), "wortdauer_min": (0, 1), "wortdauer_max": (0.1, 10),
               "unplausibel_max": (0, 1), "ueberblend_ms": (0, 100), "naht_db": (0, 20), "vc_dauer_min": (0.1, 1),
               "vc_dauer_max": (1, 5), "budget": (0, float("inf"))}
    out = [f"{k} = {rg[k]!r} (erlaubt {lo}–{hi})" for k, (lo, hi) in grenzen.items() if not zahl(k, lo, hi)]
    if not out:
        if rg["block_min"] > rg["block_max"]:
            out.append("block_min > block_max")
        if max(rg["vor"], rg["nach"]) > rg["rand_max"]:
            out.append("vor/nach > rand_max")
        if rg["wortdauer_min"] >= rg["wortdauer_max"]:
            out.append("wortdauer_min >= wortdauer_max")
    if not isinstance(rg["figur_pegel"], bool):
        out.append(f"figur_pegel = {rg['figur_pegel']!r} (true|false)")
    if rg["fa"] not in ("modal", "cpu"):
        out.append(f"fa = {rg['fa']!r} (modal|cpu)")
    if rg["sprache"] not in ("modal", "cpu", "aus"):
        out.append(f"sprache = {rg['sprache']!r} (modal|cpu|aus)")
    if not isinstance(rg["motor"], dict) or any(v not in ("gemini", "chatterbox", "qwen") for v in rg["motor"].values()):
        out.append(f"motor = {rg['motor']!r} ({{lg: gemini|chatterbox|qwen}})")
    if not isinstance(rg["tempo"], dict) or any(not isinstance(v, (int, float)) or not 0.5 <= v <= 2
                                                for v in rg["tempo"].values()):
        out.append(f"tempo = {rg['tempo']!r} ({{motor|stimme: 0.5–2}})")
    return out


# ============================================================ Scopes
def scopes(b):
    """[(lg, spur)] laut Bestellung."""
    hs = b.audiosprachen("hoerspiel")
    return [(lg, sp) for lg in b.audiosprachen() for sp in V.SPUREN if sp == "hoerbuch" or lg in hs]


def scope(lg, spur):
    return f"{lg}:{spur}"


# ============================================================ Bloecke vertonen
PUFFER = 1.15                    # Wiederholungen, wie 500/503
BIS = ("blockpruefung", "satzpruefung", "vc", "lautheit")


def _zu_hoeren(e, m, plan):
    """(Saetze, Zeichen), die Whisper in diesem Lauf hoeren muss: neu ausgerichtete Bloecke und noch Ungehoertes."""
    neu = {i for b in e["bloecke"] if plan[b["id"]][0] in ("synthese", "zeiten") for i in b["ids"]}
    offen = [s for s in e["saetze"] if not s.get("fremdsprache") and (
        s["spannen"][0]["id"] in neu or not (m.get(f"hoerbuch/{s['id']}") or {}).get("sprache"))]
    return len(offen), sum(len(s["sprechtext"]) for s in offen)


def schaetzen(e, m, rg, motor, aligner, plan, hoerer=None, hs=None, tempo=1.0):
    """Kosten dieses Laufs vor dem ersten Aufruf -> {bloecke, zeichen, synthese, fa, vc, pruefung, hoerspiel, usd}.
    hs: H.bedarf; 'hoerspiel' ist der Anteil dieser Spur an fa, vc und pruefung."""
    je = {b["id"]: b for b in e["bloecke"]}
    syn = [je[i] for i, (w, _) in plan.items() if w == "synthese"]
    za = sum(len(b["text"]) for b in syn)
    zeit = za + sum(len(je[i]["text"]) for i, (w, _) in plan.items() if w == "zeiten")
    s = round(motor.kosten(syn) * PUFFER, 4)
    f = round(aligner.kosten(zeit) * PUFFER, 4)
    h = round(hoerer.kosten(*_zu_hoeren(e, m, plan)) * PUFFER, 4) if hoerer else 0.0
    if hoerer and syn and getattr(motor, "liefert", False) is True and hasattr(hoerer, "warm_kosten"):        # warme Whisper-Container, solange Fish spricht
        n_h = _zu_hoeren(e, m, plan)[0]
        sek = M.WARM_VORLAUF_S if M.warm_spaet(n_h) else motor.dauer_s(syn)
        h = round(h + hoerer.warm_kosten(sek, M.warm_zahl(n_h)) * PUFFER, 4)
    x = {k: round(v * PUFFER, 4) for k, v in H.kosten(hs, aligner, hoerer, tempo).items()} if hs else \
        {"vc": 0.0, "fa": 0.0, "pruefung": 0.0}
    f, h, v = round(f + x["fa"], 4), round(h + x["pruefung"], 4), x["vc"]
    return {"bloecke": len(syn), "nur_zeiten": sum(1 for w, _ in plan.values() if w == "zeiten"), "zeichen": za,
            "synthese": s, "fa": f, "vc": v, "pruefung": h, "hoerspiel": round(sum(x.values()), 4),
            "figurenabschnitte": hs["vc_n"] if hs else 0, "usd": round(s + f + v + h, 4)}


def freigegeben(b, lg, ks, rg, kf):
    """(frei?, Grenze in USD oder None, Text). Gleiche Regel wie die Altkette (s500/s503)."""
    kf = kf if isinstance(kf, dict) else ({"*": kf} if kf is not None else {})
    betrag = kf.get(lg, kf.get("*"))
    if not ks["usd"] or mock.aktiv():
        return True, None, "nichts zu bezahlen"
    if betrag is not None:                             # ein genannter Betrag gilt auch als Obergrenze der Wiederholungen
        return ks["usd"] <= float(betrag), float(betrag), f"Freigabe {float(betrag):.2f} $"
    if b.mandant_art == "somnio" and ks["usd"] <= float(rg["budget"]):
        return True, float(rg["budget"]), f"im Budget {float(rg['budget']):.2f} $"
    klein = float(getattr(config, "KOSTEN_KLEINBETRAG_USD", 0.01))
    return ks["usd"] < klein, None, "ohne Freigabe erlaubt (config.KOSTEN_KLEINBETRAG_USD)"


def _summe(a, b):
    """Zaehler zweier Runden des Fliessbands; Stand und Hoerliste gelten aus der letzten."""
    return {**b, **{k: round(a[k] + b[k], 4) for k in ("synthesen", "zurueck", "usd_geschaetzt")},
            "gebremst": a["gebremst"] or b["gebremst"]}


def _saetze(werk, e, m, rg, motor, al, hoerer, tempo, grenze, lauf, korr, usd, melden, ist=None, spaeter=0.0):
    """Schneiden, hoeren, bewerten; Bloecke mit schlechten Saetzen gehen zurueck ins Fliessband, bis alles gut ist, die
    Versuche verbraucht sind oder der freigegebene Betrag nicht mehr reicht. usd: schon ausgegeben (geschaetzt);
    ist(): in diesem Lauf wirklich gebucht, zaehlt, wenn es mehr ist. spaeter: fuer die Hoerspielspur zurueckgelegt.
    Whisper laeuft je Runde einmal fuer alle neuen Saetze (ein Kaltstart statt eines je Block). -> lauf"""
    gehoert, bl, max_n = {}, {b["id"]: b for b in e["bloecke"]}, 1 + int(rg["versuche"])
    erste = True

    def pruefen():
        S.schneiden(e, m, rg, korr)
        S.hoeren(e, m, hoerer, gehoert)
        S.bewerten(e, m, rg, korr)
    while True:
        pruefen()
        if S.aufnahme_waehlen(m):
            pruefen()
        block = {i: m.get(f"block/{i}") or {} for i in bl}
        faellig = [i for i, x in block.items() if x.get("satzbefund") and x["versuche"] < max_n and not x["befund"]]
        if erste and len(bl) >= F.BREMSE_AB and len(faellig) > F.BREMSE_ANTEIL * len(bl) and not lauf["gebremst"]:
            lauf["gebremst"] = f"{len(faellig)} von {len(bl)} Bloecken mit schlechten Saetzen – Ursache suchen, keine Wiederholungen"
        erste = False
        if not faellig or lauf["gebremst"]:
            break
        if grenze is not None:
            passt, usd = [], max(usd, (ist() if ist else 0.0) + spaeter)
            for i in faellig:
                z = len(bl[i]["text"])
                usd += (k := motor.kosten([bl[i]]) + al.kosten(z) + (hoerer.kosten(len(bl[i]["ids"]), z) if hoerer else 0.0))
                if usd > grenze + 1e-6:
                    usd -= k
                    lauf["gebremst"] = f"freigegebener Betrag {grenze:.2f} $ erreicht"
                    break
                passt.append(i)
            if not (faellig := passt):
                break
        plan = {i: ("synthese", block[i]["versuche"]) if i in faellig else
                ("hoerliste" if i in lauf["hoerliste"] else "fertig", block[i].get("versuche", 0)) for i in bl}
        fehler = {i: g for i, g in lauf["hoerliste"].items() if not block[i].get("messung")}
        for i in fehler:
            plan[i] = ("fertig", 0)                            # nie gesprochen: bleibt, wie die erste Runde ihn liess
        neu = F.Fliessband(e, m, rg, motor, al, tempo, plan, grenze=None if grenze is None else grenze - usd
                           + sum(motor.kosten([bl[i]]) for i in faellig), melden=melden).laufen()
        usd += neu["usd_geschaetzt"] - sum(motor.kosten([bl[i]]) for i in faellig)
        neu["zurueck"] += len(faellig)
        neu["hoerliste"].update(fehler)
        neu["offen"] = [i for i in neu["offen"] if i not in fehler]
        lauf = _summe(lauf, neu)
        if lauf["abbruch"]:
            break
    F.aufraeumen(m, e)
    lauf["ausgegeben"] = round(max(usd, (ist() if ist else 0.0) + spaeter), 4)
    return lauf


def bloecke_vertonen(werk, b, e, rg, wer, kf=None, trocken=False, neu=(), bis=None):
    """Alle Bloecke einer Sprache durch das Fliessband, danach Saetze und Lautheit (bis: vorher aufhoeren).
    -> {"stopp": Text|None, "kosten", "plan", "lauf", "offen", "saetze": Kennzahlen|None, "satz_offen", "kapitel",
    "hoerspiel": None | {"stopp", "lauf", "saetze", "satz_offen", "kapitel"}, "kosten_ist": usage_log.teile, "manifest",
    "motor", "je_block": F.planen}"""
    lg, m = e["sprache"], V.manifest_laden(werk, e["sprache"])
    tempo, mit_saetzen = F.tempo_fuer(e, rg), bis != "blockpruefung"
    mit_hs = "hoerspiel" in e["spuren"] and bis not in ("blockpruefung", "satzpruefung")
    block_von = {s["id"]: x["id"] for x in e["bloecke"] for s in e["saetze"] if s["spannen"][0]["id"] in x["ids"]}
    neu = [block_von.get(i, i) for i in neu]                   # auch ein Satz laesst sich neu bestellen: sein Block
    korr = S.korrekturen(werk)
    if mit_saetzen and not trocken:
        S.bewerten(e, m, rg, korr)                             # Annahmen und Regler gelten schon fuer den Plan
        H.bewerten(e, m, rg, korr)
    gut = S.bloecke_angenommen(e, m, korr)
    plan = F.planen(e, m, rg, tempo, neu, gut)
    motor = M.motor_fuer(e, b, rg)
    zu_tun = [i for i, (w, _) in plan.items() if w in ("synthese", "zeiten")]
    hs = H.bedarf(e, m, rg, korr, set(zu_tun)) if mit_hs else None
    gross = len(zu_tun) + (hs["fa_zeichen"] / rg["block_min"] if hs else 0)        # Hoerspielsaetze in Bloecken gerechnet
    art = "cpu" if rg["fa"] == "cpu" or gross <= M.FA_LOKAL_BLOECKE else "modal"
    al = M.Ausrichter(werk, lg, art)
    hoerer = M.Hoerer(werk, lg, rg["sprache"]) if mit_saetzen and rg["sprache"] != "aus" else None
    ks = schaetzen(e, m, rg, motor, al, plan, hoerer, hs, tempo)
    r = {"stopp": None, "kosten": ks, "lauf": None, "offen": [], "saetze": None, "satz_offen": [], "kapitel": None,
         "hoerspiel": None, "manifest": m, "motor": motor, "je_block": plan, "kosten_ist": usage_log.teile(werk, STAGE, lg, TEILE),
         "plan": {w: sum(1 for x, _ in plan.values() if x == w) for w in ("synthese", "zeiten", "fertig", "hoerliste")}}
    if fremd := sorted(set(neu) - set(plan)):
        return {**r, "stopp": "Block unbekannt: " + ", ".join(fremd)}
    fe = ((motor.pruefen() if ks["bloecke"] else None) or al.pruefen()) if zu_tun else None
    if not fe and hs and hs["fa_zeichen"]:
        fe = H.pruefen(e, hs) or (None if zu_tun else al.pruefen())
    if not fe and hoerer and _zu_hoeren(e, m, plan)[0]:
        fe = hoerer.pruefen()
    if fe:
        return {**r, "stopp": f"Werkzeug fehlt: {fe}"}
    frei, grenze, text = freigegeben(b, lg, ks, rg, kf)
    r["freigabe"] = text
    if not frei and not trocken:
        return {**r, "stopp": f"Kosten ~{ks['usd']:.2f} $ fuer {ks['bloecke']} Bloecke ({e['motor']['engine']}) nicht "
                              f"freigegeben – --kosten-freigeben {lg}={ks['usd']:.2f}"}
    if trocken:
        return r
    if ks["usd"] and grenze is not None and not mock.aktiv():
        from pipeline import s500_vertonung_gemini as s500
        s500._kosten_protokoll(werk, {"wann": status.jetzt(), "wer": wer, "sprache": lg, "engine": e["motor"]["engine"],
                                      "usd": ks["usd"], "bloecke": ks["bloecke"], "grenze": grenze})
    m.meta.update(regler=rg, motor=e["motor"])
    fs = fortschritt.Fortschritt(werk, STAGE, "Bloecke", len(zu_tun), gewicht=sum(
        len(x["text"]) for x in e["bloecke"] if x["id"] in set(zu_tun)) or None, schreiben=bool(zu_tun),
        art=e["motor"]["engine"])
    ok, vor_lauf = False, r["kosten_ist"]["usd"]
    ist = lambda: usage_log.teile(werk, STAGE, lg, TEILE)["usd"] - vor_lauf      # gebucht seit Beginn dieses Laufs
    syn_vorher = r["kosten_ist"]["synthese"]["usd"]
    ist_syn = lambda: usage_log.teile(werk, STAGE, lg, TEILE)["synthese"]["usd"] - syn_vorher
    rest = None if grenze is None else grenze - ks["fa"] - ks["vc"] - ks["pruefung"]      # fuer die erste Runde zurueckgelegt
    melden = lambda x: fs.plus(1, len(x["text"]))
    if hoerer and ks["bloecke"] and getattr(motor, "liefert", False) is True and hasattr(hoerer, "vorwaermen"):
        n_h = _zu_hoeren(e, m, plan)[0]                        # Whisper warm, waehrend Fish spricht (15.12.2026); viele Saetze:
        n_w = M.warm_zahl(n_h)                                 # mehr Container, und erst gegen Ende (weniger Leerlauf)
        if not M.warm_spaet(n_h):
            hoerer.vorwaermen(n_w)
        else:
            ab, fertig = max(1, int(len(zu_tun) * M.WARM_AB_ANTEIL)), [0]

            def melden(x, _m=melden):
                _m(x)
                fertig[0] += 1
                if fertig[0] == ab:
                    hoerer.vorwaermen(n_w)
    try:
        r["lauf"] = F.Fliessband(e, m, rg, motor, al, tempo, plan, grenze=rest, melden=melden, ist=ist_syn).laufen()
        if mit_saetzen and not r["lauf"]["abbruch"]:
            usage_log.set_context(werk, STAGE, sprache=lg, teil="pruefung")
            r["lauf"] = _saetze(werk, e, m, rg, motor, al, hoerer, tempo, grenze, r["lauf"], korr,
                                r["lauf"]["usd_geschaetzt"] + ks["fa"] + ks["vc"] + ks["pruefung"], lambda x: None,
                                ist, ks["hoerspiel"])
        ok = not r["lauf"]["abbruch"]
    finally:
        try:
            if hoerer and hasattr(hoerer, "schliessen"):
                hoerer.schliessen()                            # warme Container frei, bevor das Hoerspiel beginnt
        finally:
            if zu_tun:
                fs.ende(ok=ok)
    r["offen"] = F.hoerliste_schreiben(werk, e, m, r["lauf"]["hoerliste"], gut)
    if r["lauf"]["abbruch"]:
        r["stopp"] = f"Abbruch, Fertiges ist gesichert: {r['lauf']['abbruch']}"
    elif mit_saetzen:
        mit_pegel = bis not in ("satzpruefung", "vc")
        if mit_pegel:
            r["kapitel"] = _pegel(e, m, rg, "hoerbuch")
            S.bewerten(e, m, rg, korr)                         # Korrekturen gelten auch fuer den Hash der Endfassung
        r["saetze"] = S.kennzahlen(e, m, rg, korr)
        r["satz_offen"] = S.hoerliste_schreiben(werk, e, m, korr)
        if mit_hs:
            frei_hs = None if grenze is None else grenze - r["lauf"]["ausgegeben"] + ks["hoerspiel"]
            r["hoerspiel"] = _hoerspiel(werk, e, m, rg, korr, al, hoerer, frei_hs, tempo, mit_pegel, ist)
    vorher, r["kosten_ist"] = r["kosten_ist"]["usd"], usage_log.teile(werk, STAGE, lg, TEILE)
    r["kosten_ist"]["lauf"] = round(r["kosten_ist"]["usd"] - vorher, 4)
    return r


def _pegel(e, m, rg, spur):
    return {**S.lautheit(e, m, rg, spur), "pegel": {k.split("/", 1)[1]: v for k, v in m.meta["kapitel"].items()
                                                    if k.startswith(spur + "/")}}


def _hoerspiel(werk, e, m, rg, korr, al, hoerer, rest, tempo, mit_pegel, ist=None):
    """Figurenstimmen, Wortzeiten, Pruefung, Lautheit. Ein Fehler hier laesst die Hoerbuchspur unberuehrt."""
    h = {"stopp": None, "lauf": H.laufen(e, m, rg, korr, al, hoerer, rest, tempo, ist), "kapitel": None}
    if h["lauf"]["abbruch"]:
        h["stopp"] = h["lauf"]["abbruch"]
    elif mit_pegel:
        h["kapitel"] = _pegel(e, m, rg, "hoerspiel")
        H.bewerten(e, m, rg, korr)
    h["saetze"] = S.kennzahlen(e, m, rg, korr, "hoerspiel")
    h["satz_offen"] = S.hoerliste_schreiben(werk, e, m, korr, "hoerspiel")
    return h


def _block_gate(g, r):
    """Ergebnis von bloecke_vertonen in das Gate einer Spur schreiben (beide Spuren teilen die Bloecke)."""
    l = r["lauf"]
    g.metrik("kosten", r["kosten"])
    g.metrik("kosten_ist", r["kosten_ist"])
    g.metrik("bloecke", {**r["plan"], **({k: v for k, v in l.items() if k != "hoerliste"} if l else {})})
    g.pflicht("bloecke", not r["stopp"], ruecksprung=STAGE, text="Bloecke vertont" + (f" – {r['stopp']}" if r["stopp"] else ""))
    if l and not r["stopp"]:
        n = len(r["offen"])
        g.pruefe("blockpruefung", not n, wert=n, bei_fehler="mensch", ruecksprung=STAGE,
                 text=f"{l['fertig']} von {l['bloecke']} Bloecken fehlerfrei" + (
                     f", {n} auf der Hoerliste: " + ", ".join(x["id"] for x in r["offen"][:5]) if n else "")
                 + (f" – gebremst: {l['gebremst']}" if l["gebremst"] else ""))


def _hoerspiel_gate(g, h, rg):
    """Figurenstimmen ins Gate der Hoerspielspur, danach dieselben Pruefungen wie beim Hoerbuch."""
    g.metrik("vc", h["lauf"])
    if not g.pflicht("vc", not h["stopp"], ruecksprung=STAGE,
                     text="Figurenstimmen eingebaut" + (f" – {h['stopp']}" if h["stopp"] else "")):
        return
    k = h["saetze"]
    n = k["befunde"].get("vc_fehlt", 0)
    g.pflicht("vc_fehlt", not n, wert=n, ruecksprung=STAGE,
              text=f"{n} Saetze, in denen eine Figur mit Erzaehlerstimme spricht" if n else "Jede Figur mit eigener Stimme")
    auf = (k["befunde"].get("naht", 0) + k["befunde"].get("abschnitt_woerter", 0)) / (k["saetze"] or 1)
    g.max("figur_auffaellig", round(auf, 4), rg["auffaellig_max"], ruecksprung=STAGE)
    if h["lauf"]["gebremst"]:
        g.hinweis("vc_gebremst", False, text=f"VC-Wiederholungen gebremst: {h['lauf']['gebremst']}")
    _satz_gate(g, h, rg)


def _satz_gate(g, r, rg):
    """Satzpruefung und Lautheit einer Spur ins Gate. Harte Befunde nach allen Versuchen hoert ein Mensch."""
    k, n = r["saetze"], len(r["satz_offen"])
    g.metrik("saetze", k)
    g.pflicht("satzschnitt", k["geschnitten"] == k["saetze"], wert=k["geschnitten"], ruecksprung=STAGE,
              text=f"{k['geschnitten']} von {k['saetze']} Saetzen geschnitten")
    g.pruefe("satzpruefung", not n, wert=n, bei_fehler="mensch", ruecksprung=STAGE,
             text="Saetze ohne harten Befund" + (f" – {n} auf der Hoerliste: " + ", ".join(
                 f"{x['id']} ({', '.join(x['befund'])})" for x in r["satz_offen"][:5]) if n else ""))
    g.min("lautwoerter", k["lautwoerter"], rg["lautwoerter_min"], ruecksprung=STAGE)
    g.max("ohne_fa", k["ohne_fa"], rg["ohne_fa_max"], ruecksprung=STAGE)
    g.max("rand", k["rand"], rg["rand_max"], ruecksprung=STAGE)
    g.max("unplausibel", k["unplausibel"], rg["unplausibel_max"], ruecksprung=STAGE)
    g.max("kante_unsicher", k["kante_unsicher"], rg["auffaellig_max"], ruecksprung=STAGE)
    if rg["sprache"] == "aus":
        g.hinweis("sprache", False, text="Sprachpruefung (Whisper) ist aus")
    else:
        g.pruefe("gehoert", k["gehoert"] == k["zu_hoeren"], wert=k["gehoert"], bei_fehler="mensch", ruecksprung=STAGE,
                 text=f"Whisper hat {k['gehoert']} von {k['zu_hoeren']} Saetzen gehoert")
        g.max("verdacht", k["verdacht"], rg["verdacht_max"], ruecksprung=STAGE)
    if r["kapitel"]:
        p = r["kapitel"]["pegel"]
        g.metrik("kapitel", p)
        g.pflicht("endfassung", not r["kapitel"]["fehlt"], wert=len(r["kapitel"]["fehlt"]), ruecksprung=STAGE,
                  text=f"{len(p)} von {r['kapitel']['kapitel']} Kapiteln mit Endfassung")
        leise = [f"{i} {v['lufs']}" for i, v in p.items() if abs(v["lufs"] - rg["lufs"]) > rg["lufs_tol"] + 1e-6]
        g.pruefe("lufs", not leise or mock.aktiv(), wert=len(leise), bei_fehler="mensch", ruecksprung=STAGE,
                 text=f"Lautheit je Kapitel {rg['lufs']} ± {rg['lufs_tol']} LUFS" + (" – " + ", ".join(leise[:5]) if leise else ""))
        hoch = [f"{i} {v['peak']}" for i, v in p.items() if v["peak"] > rg["peak_max"] + 0.05]
        g.pruefe("spitze", not hoch, wert=len(hoch), bei_fehler="mensch", ruecksprung=STAGE,
                 text=f"Spitze je Kapitel ≤ {rg['peak_max']} dBTP" + (" – " + ", ".join(hoch[:5]) if hoch else ""))


def _abschluss_gate(g, b, e, r, br, rg, spur):
    """Wortbruecke, Mock, Ausgabe-Hash und Freigaberegel einer fertigen Spur. -> (Mensch immer?, Grund)"""
    zu_wenig = []
    if spur == "hoerbuch":                                     # die Anker sind beiden Spuren gemeinsam: einmal fragen
        for z, q in A.anker(br, e["sprache"]):
            if not g.min(f"anker_zeit_{z}", q, rg["anker_min"], ruecksprung="340"):
                zu_wenig.append([z, q])
        if not br["je_ziel"]:
            g.hinweis("wortbruecke", True, text="Wortbruecke entfaellt (keine Anker aus 340)")
    platzhalter = A.mock_saetze(e, r["manifest"], spur)
    g.mock(len(platzhalter), platzhalter[:3])
    h = A.ausgabe_hash(e, r["manifest"], spur, zu_wenig)
    g.metrik("ausgabe_hash", h)
    g.pflicht("ausgabe", bool(h), ruecksprung=STAGE, text="Endfassung vollstaendig")
    if g.freigabe(h):
        return False, None
    if b.mandant_art == "verlag":
        return True, "Verlagswerk: Freigabe immer durch einen Menschen"
    return spur == "hoerspiel", "Hoerspiel: Figurenstimmen anhoeren und freigeben (Monitor 500)"


# ============================================================ Lauf
def eingang(werk, b, lg, rg, d340=None):
    """-> (Eingang | None, [Fehler], Ruecksprung)"""
    try:
        e = V.eingang(werk, b, lg, rg["motor"].get(lg), rg["block_min"], rg["block_max"])
    except V.VertragsFehler as x:
        return None, [str(x)], x.ruecksprung
    fe, rs = V.eingang_fehler(e), "400" if not e["saetze"] else "430" if e["motor"]["engine"] == "fish" else "420"
    if not fe and (ab := A.text_340(A.anker_340(werk) if d340 is None else d340, e)):
        fe, rs = [f"Lesetext 400 weicht in {len(ab)} Saetzen von 340 ab: " + ", ".join(ab[:3])], "400"
    return e, fe, rs


def _vorpruefung(g, werk, b, rg, trocken):
    """Was fuer alle Sprachen gilt. -> bool"""
    from pipeline import s410_casting as s410
    g.pflicht("weg", kette.ist_neu(b.roh), ruecksprung="095", text="book.json audio_produktion = neu")
    g.pflicht("audio", bool(scopes(b)), ruecksprung="095", text="Audio (Hoerbuch/Hoerspiel) bestellt")
    fe = regler_fehler(rg)
    g.pflicht("regler", not fe, text="Regler im Bereich" + (" – " + "; ".join(fe) if fe else ""))
    d = status.laden(werk)
    for v in kette.wirksame_vorgaenger(STAGE, kette.bedarf(b), status.STAGES):
        z = status.wirksam(werk, v, d=d)["stand"]
        text = f"Gate {v} frei ({z})"
        if trocken:
            g.hinweis(f"gate_{v}", z in status.WIRKSAM_FREI, text=text)
        else:
            g.pflicht(f"gate_{v}", z in status.WIRKSAM_FREI, wert=z, ruecksprung=v, text=text)
    frei = s410.freigegeben(s410.laden(werk))
    if trocken:
        g.hinweis("casting", frei, text="casting.json (Schema 2) freigegeben")
    else:
        g.pflicht("casting", frei, ruecksprung="410", text="casting.json (Schema 2) freigegeben")
    g.pflicht("ffmpeg", bool(shutil.which("ffmpeg")), text="ffmpeg vorhanden")
    return not g.fehler()


def run(werk, wer=None, sprachen=None, trocken=False, bis=None, kosten_freigeben=None, neu=()):
    """-> [Gate]. Sprachen ausserhalb der Auswahl behalten ihren Stand; nie gelaufene bleiben 'offen'.
    bis: nach diesem Schritt aufhoeren (Gate bleibt Stopp)."""
    if bis not in (None, *BIS):
        raise ValueError(f"--bis {bis}: moeglich sind {', '.join(BIS)}")
    wer = wer or "pipeline"
    b = bestellung.lesen(werk)
    rg = regler(b.roh)
    if not trocken:
        status.start(werk, STAGE, wer=wer)
    g = gate.Gate(werk, STAGE, ruecksprung=STAGE, wer=wer)
    alle = scopes(b)
    unbekannt = sorted(set(sprachen or ()) - {lg for lg, _ in alle})
    g.pflicht("sprache", not unbekannt, ruecksprung="095", text="Sprache mit Audio bestellt"
              + (f" – nicht bestellt: {', '.join(unbekannt)}" if unbekannt else ""))
    if not _vorpruefung(g, werk, b, rg, trocken):
        g.entscheide(schreiben=not trocken)
        return [g]

    gates, eingaenge, bloecke, bruecken, d340 = [], {}, {}, {}, A.anker_340(werk)
    teile = {} if trocken else (status.laden(werk)["stages"].get(STAGE) or {}).get("teile") or {}
    for lg, spur in alle:
        sc = scope(lg, spur)
        if sprachen and lg not in sprachen:
            if not trocken and sc not in teile:            # sonst gaelte die Stage ohne diese Sprache als fertig
                status.warten(werk, STAGE, "noch nicht gelaufen (Lauf nur fuer " + ", ".join(sorted(sprachen)) + ")",
                              wer=wer, scope=sc)
            continue
        g = gate.Gate(werk, STAGE, scope=sc, ruecksprung=STAGE, wer=wer)
        if lg not in eingaenge:
            eingaenge[lg] = eingang(werk, b, lg, rg, d340)
        e, fe, rs = eingaenge[lg]
        g.pflicht("eingang", not fe, ruecksprung=rs,
                  text="Eingang erfuellt den Vertrag" + (" – " + "; ".join(fe) if fe else ""))
        immer, grund, g.lauf = False, None, None
        if e and not fe:
            g.metrik("eingang", {"motor": e["motor"], "saetze": len(e["saetze"]), "bloecke": len(e["bloecke"]),
                                 "bloecke_quelle": e["bloecke_quelle"], "hoerspiel_saetze": len(V.hoerspiel_saetze(e)),
                                 "zeichen": sum(len(s["gesprochen"]) for s in e["saetze"])})
            if lg not in bloecke:
                bloecke[lg] = bloecke_vertonen(werk, b, e, rg, wer, kosten_freigeben, trocken,
                                               [x.split(":", 1)[1] for x in neu if x.startswith(lg + ":")], bis)
            r = bloecke[lg]
            g.lauf = (e, r)                                    # fuer den Monitor
            _block_gate(g, r)
            if spur == "hoerbuch" and r["saetze"]:
                _satz_gate(g, r, rg)
            if spur == "hoerspiel" and r["hoerspiel"]:
                _hoerspiel_gate(g, r["hoerspiel"], rg)
            g.pflicht("vollstaendig", not bis, text="Lauf bis zum Ende" + (f" – nur bis {bis} (--bis)" if bis else ""))
            if not trocken and not any(p["bei_fehler"] == "stopp" for p in g.fehler()):
                if lg not in bruecken:
                    bruecken[lg] = A.wortbruecke(werk, b, rg, d340)
                immer, grund = _abschluss_gate(g, b, e, r, bruecken[lg], rg, spur)
        g.entscheide(mensch_immer=immer, mensch_grund=grund, schreiben=not trocken)
        gates.append(g)
    return gates


def _nach(x, schalter, teile):
    """'a:b:c=WERT' -> ([a, b, c], 'WERT'); der letzte Teil darf ':' enthalten."""
    links, gl, rechts = x.partition("=")
    t = links.split(":", teile - 1)
    if not gl or len(t) != teile or not all(t):
        raise ValueError(f"{schalter} {x!r}: Form stimmt nicht")
    return t, rechts


def _wert(name, text):
    if text == "standard":
        return None
    if text in ("true", "false"):
        return text == "true"
    try:
        return int(text) if text.lstrip("-").isdigit() else float(text)
    except ValueError:
        return text


def eingreifen(werk, a, wer):
    """Schreibt, was Monitor oder CLI mitgeben (Regler, Annahmen, Wortzeiten, Grenzen). -> etwas geschrieben?"""
    from pipeline import produktion_korrektur as KO, s080_mandant
    schreibt = bool(a.regler or a.fish_weg or a.annehmen or a.zeit or a.grenzen)
    if (schreibt or a.kosten_freigeben) and not a.trocken:
        s080_mandant.darf(werk, "entscheiden", wer)
    if not schreibt:
        return False
    if a.trocken:
        raise ValueError("Korrekturen und Regler werden sofort geschrieben – nicht mit --trocken")
    if a.regler:
        KO.regler(werk, {k: _wert(k, v) for (k,), v in (_nach(x, "--regler", 1) for x in a.regler)})
    if a.fish_weg:
        from pipeline import s500_vertonung_gemini as s500
        s500.fish_weg_setzen(werk, a.fish_weg, wer)
    je = {}
    for x in a.annehmen:
        t = x.split(":", 2)
        if len(t) != 3 or t[1] not in (*V.SPUREN, "block"):
            raise ValueError(f"--annehmen {x!r}: Form LG:hoerbuch|hoerspiel|block:ID")
        je.setdefault((t[0], t[1]), []).append(t[2])
    for (lg, spur), ids in je.items():
        KO.annehmen(werk, lg, spur, ids, wer, a.grund)
    zeiten = {}
    for (lg, spur, tid, i), v in (_nach(x, "--zeit", 4) for x in a.zeit):
        t0, t1 = v.split(",")
        zeiten.setdefault((lg, spur, tid), {})[int(i)] = (float(t0), float(t1))
    for (lg, spur, tid), z in zeiten.items():
        KO.wortzeiten(werk, lg, spur, tid, z, wer)
    if a.grenzen:
        b = bestellung.lesen(werk)
        for (lg, block), v in (_nach(x, "--grenzen", 2) for x in a.grenzen):
            e, fe, _ = eingang(werk, b, lg, regler(b.roh))
            if fe:
                raise ValueError(f"{lg}: {fe[0]}")
            KO.grenzen(werk, e, block, v.split(","), wer)
    return True


def main(argv=None):
    ap = argparse.ArgumentParser(description="Stage 500 Audio-Produktion (neu)")
    ap.add_argument("werk")
    ap.add_argument("--sprache", action="append", metavar="LG", help="nur diese Audiosprache(n)")
    ap.add_argument("--trocken", action="store_true", help="nur pruefen und Kosten schaetzen, nichts schreiben")
    ap.add_argument("--bis", choices=BIS, help="nach diesem Schritt aufhoeren (KOSTET, Gate bleibt Stopp)")
    ap.add_argument("--kosten-freigeben", action="append", metavar="[LG=]USD", help="Freigabe und Obergrenze je Sprache")
    ap.add_argument("--neu", action="append", default=[], metavar="LG:ID", help="diesen Block (oder den Block dieses Satzes) neu vertonen")
    ap.add_argument("--annehmen", action="append", default=[], metavar="LG:SPUR:ID", help="Befund annehmen (SPUR auch 'block')")
    ap.add_argument("--grund", help="Pflicht bei --annehmen")
    ap.add_argument("--zeit", action="append", default=[], metavar="LG:SPUR:ID:WORT=T0,T1", help="Wortzeit von Hand")
    ap.add_argument("--grenzen", action="append", default=[], metavar="LG:BLOCK=T,T,...", help="alle Schnittgrenzen des Blocks")
    ap.add_argument("--regler", action="append", default=[], metavar="NAME=WERT", help="Regler in book.json ('standard' = zuruecksetzen)")
    ap.add_argument("--fish-weg", action="append", metavar="[LG=]api|modal|auto")
    ap.add_argument("--wer")
    a = ap.parse_args(argv)
    try:
        kf = {}
        for x in a.kosten_freigeben or ():
            k, _, v = x.rpartition("=")
            kf[k or "*"] = float(v.replace(",", "."))
        eingreifen(a.werk, a, a.wer or "pipeline")
        gates = run(a.werk, a.wer, a.sprache, a.trocken, a.bis, kf or None, a.neu)
    except (OSError, ValueError, RuntimeError) as e:        # PermissionError ist ein OSError
        print(f"[500] Fehler: {e}")
        return 1
    for g in gates:
        print(g.bericht())
    return gate.EXIT[gate.gesamt([g.ergebnis["ergebnis"] for g in gates])]


if __name__ == "__main__":
    sys.exit(main())
