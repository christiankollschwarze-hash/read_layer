"""STAGE 500 NEU — Audio-Produktion (Umbau 500/510/520/530 zu einer Stage, CK 14.12.2026) – ETAPPE 1: GERUEST

Stand:        Vertrag, Regler, Vorpruefung, Gate je Sprache x Spur. Es wird NICHTS vertont: Fuer jeden Schritt, der noch
              fehlt, haelt das Gate mit "noch nicht gebaut (Etappe N)" an. Werke laufen nur mit book.json
              audio_produktion "neu" hier durch; alle anderen nehmen bis Etappe 6 die Altkette 500 510 520 530.
Funktion:     Sprechtext + Stimmen rein -> geschnittenes, geprueftes Audio mit Wortzeiten raus, je Audiosprache einzeln
              lauffaehig (--sprache).
Ablauf:       SCHRITTE (Reihenfolge = Ablauf). Etappe 2 bis 5 tragen ihre Schritte in GEBAUT ein.
Eingang:      work/400_regie.json, casting.json (410, freigegeben), 420_sprecher.json, 430_fish_regie.json (Fish),
              340_wortalignment.json (Wortbruecke), book.json (Bestellung, produktion_regler).
Ausgabe:      siehe pipeline/produktion_vertrag.py (Schema config/schema/500_audio_produktion.schema.json):
              work/500_produktion_<lg>.json, 500_hoerliste.json, 500_korrekturen.json, 500_wortbruecke.json;
              fassungen/<lg>/audio|hoerspiel (roh), audio_final|hoerspiel_final (Endfassung).
Gate:         Scope <lg>:<spur>. Vorgaenger nicht frei, Casting nicht freigegeben, Vertrag verletzt, Regler ungueltig,
              Werkzeug fehlt, Schritt nicht gebaut -> Stopp. Schwellen stehen schon in REGLER_STD, ausgewertet werden sie
              mit dem jeweiligen Schritt.
Regler:       book.json produktion_regler (REGLER_STD).
Aufruf:       py -3.11 -m pipeline.s500_produktion <werk> [--sprache de] [--trocken] [--wer CK]
Exit: 0 auto, 2 Stopp, 3 Mensch, 1 Fehler.
"""
import argparse
import os
import shutil
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from config import config
from pipeline import bestellung, gate, kette, produktion_vertrag as V, status

STAGE = "500"

# (Name, Etappe, nur Hoerspiel?, Klartext) in Ablaufreihenfolge
SCHRITTE = (
    ("bloecke", 2, False, "Bloecke bilden (alle Motoren)"),
    ("kosten", 2, False, "Kostenschaetzung und Freigabe"),
    ("synthese", 2, False, "Synthese"),
    ("tempo", 2, False, "Tempo je Block"),
    ("fa", 2, False, "Wortzeiten je Block (MMS_FA)"),
    ("blockpruefung", 2, False, "Blockpruefung und Rueckgabe"),
    ("satzschnitt", 3, False, "Satzschnitt"),
    ("vc", 4, True, "Figurenstimmen (VC) und Nach-FA"),
    ("satzpruefung", 3, False, "Satzpruefung"),
    ("lautheit", 3, False, "Lautheit je Kapitel"),
    ("wortbruecke", 5, False, "Wortbruecke"),
)
GEBAUT = set()                   # Namen fertiger Schritte; erst wenn alle gebaut sind, kann das Gate frei werden

# Standardwerte = bisherige Werte aus 430, 500, 503, 520, 530 (Test vergleicht sie, solange die Altmodule da sind)
REGLER_STD = {
    "motor": {},                 # {lg: gemini|chatterbox}, nur ohne audio_motor fish
    "block_min": 2000, "block_max": 2500, "versuche": 2,
    "ex": 0.5, "cfg": 0.5, "parallel": 8,
    "tempo": {},                 # {motor|stimme: faktor}
    "fa": "modal",
    "abdeckung_min": 0.85, "abdeckung_max": 1.15,
    "vor": 0.05, "nach": 0.12, "rand_max": 0.15,
    "lufs": -18.0, "lufs_tol": 1.0, "peak_max": -1.0,
    "sprache": "modal", "cer_verdacht": 0.35, "p_min": 0.5,
    "verdacht_max": 0.02, "ohne_fa_max": 0.01, "auffaellig_max": 0.01,
    "lautwoerter_min": 0.98, "anker_min": 0.95,
    "wortdauer_min": 0.03, "wortdauer_max": 2.0, "unplausibel_max": 0.01,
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
               "unplausibel_max": (0, 1), "budget": (0, float("inf"))}
    out = [f"{k} = {rg[k]!r} (erlaubt {lo}–{hi})" for k, (lo, hi) in grenzen.items() if not zahl(k, lo, hi)]
    if not out:
        if rg["block_min"] > rg["block_max"]:
            out.append("block_min > block_max")
        if max(rg["vor"], rg["nach"]) > rg["rand_max"]:
            out.append("vor/nach > rand_max")
        if rg["wortdauer_min"] >= rg["wortdauer_max"]:
            out.append("wortdauer_min >= wortdauer_max")
    if rg["fa"] not in ("modal", "cpu"):
        out.append(f"fa = {rg['fa']!r} (modal|cpu)")
    if rg["sprache"] not in ("modal", "cpu", "aus"):
        out.append(f"sprache = {rg['sprache']!r} (modal|cpu|aus)")
    if not isinstance(rg["motor"], dict) or any(v not in ("gemini", "chatterbox") for v in rg["motor"].values()):
        out.append(f"motor = {rg['motor']!r} ({{lg: gemini|chatterbox}})")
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


def fehlende_schritte(spur):
    return [x for x in SCHRITTE if x[0] not in GEBAUT and (spur == "hoerspiel" or not x[2])]


# ============================================================ Lauf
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


def run(werk, wer=None, sprachen=None, trocken=False):
    """-> [Gate]. Sprachen ausserhalb der Auswahl behalten ihren Stand; nie gelaufene bleiben 'offen'."""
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

    gates, eingaenge = [], {}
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
            try:
                e = V.eingang(werk, b, lg, rg["motor"].get(lg))
                eingaenge[lg] = (e, V.eingang_fehler(e), "400" if not e["saetze"] else
                                 ("430" if e["motor"]["engine"] == "fish" else "420"))
            except V.VertragsFehler as x:
                eingaenge[lg] = (None, [str(x)], x.ruecksprung)
        e, fe, rs = eingaenge[lg]
        g.pflicht("eingang", not fe, ruecksprung=rs,
                  text="Eingang erfuellt den Vertrag" + (" – " + "; ".join(fe) if fe else ""))
        if e and not fe:
            g.metrik("eingang", {"motor": e["motor"], "saetze": len(e["saetze"]), "bloecke": len(e["bloecke"]),
                                 "bloecke_quelle": e["bloecke_quelle"], "hoerspiel_saetze": len(V.hoerspiel_saetze(e)),
                                 "zeichen": sum(len(s["gesprochen"]) for s in e["saetze"])})
            fehlt = fehlende_schritte(spur)
            g.pflicht("gebaut", not fehlt, text="Neue Audio-Produktion vollstaendig" + (
                " – noch nicht gebaut: " + ", ".join(f"{t} (Etappe {n})" for _, n, _, t in fehlt) if fehlt else ""))
        g.entscheide(schreiben=not trocken)
        gates.append(g)
    return gates


def main(argv=None):
    ap = argparse.ArgumentParser(description="Stage 500 Audio-Produktion (neu, Geruest)")
    ap.add_argument("werk")
    ap.add_argument("--sprache", action="append", metavar="LG", help="nur diese Audiosprache(n)")
    ap.add_argument("--trocken", action="store_true", help="nur pruefen, nichts schreiben")
    ap.add_argument("--wer")
    a = ap.parse_args(argv)
    try:
        gates = run(a.werk, a.wer, a.sprache, a.trocken)
    except (OSError, ValueError, RuntimeError) as e:
        print(f"[500] Fehler: {e}")
        return 1
    for g in gates:
        print(g.bericht())
    return gate.EXIT[gate.gesamt([g.ergebnis["ergebnis"] for g in gates])]


if __name__ == "__main__":
    sys.exit(main())
