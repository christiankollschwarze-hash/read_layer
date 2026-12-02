"""STAGE 115 — Modernisierungs-Weiche (neu; GATE_KATALOG.md Zeile 115, 01.11.2026)
Funktion:     Legt `fassung: modernisiert | original` in book.json fest (beide Wege: Gutenberg und ePub).
              120 modernisiert nur bei `modernisiert`; 615 setzt daraus den Vermerk "Sanft modernisierte Fassung".
Eingang:      book.json (Mandant 080, Quelle/Rechte 090, Quellsprache).
Default:      Gutenberg/Somnio -> modernisiert; User-ePub -> original; Verlag -> laut Auftrag (sonst original).
Gate:         modernisiert ohne Bearbeitungsrecht (rechte.bearbeitung) -> Stopp, Ruecksprung 090.
              Kein Modernisierungs-Prompt fuer die Quellsprache -> original erzwungen (Hinweis).
              Somnio/Gutenberg -> auto; User + modernisiert (Opt-in) -> Mensch mit Kostenangebot;
              Verlag -> immer Mensch.
Pruefung:     (28.11.2026, pipeline/s115_pruefung.py) Zaehlung altertuemlicher Formen + LLM-Probe (3 Belegstellen)
              -> Empfehlung modernisieren | original, gespeichert in work/115_pruefung.json (NICHT in den
              Gate-Metriken: ein Neulauf ohne Aenderung macht 120 ff. nicht veraltet). Weicht die Empfehlung
              von einer noch nicht entschiedenen Default-Fassung ab -> Mensch (Bearbeitende entscheiden).
Kosten:       LLM-Probe im Cent-Bereich (Stage 115, usage_log); wiederverwendet, solange raw.txt gleich bleibt.
Regler:       --modernisieren ja|nein   (Opt-in/-out; braucht 080 `bestellen`)
              --stufe original|sanft|mittel|progressiv  (28.11.2026, Regler Monitor 120 "Original/Sanft/Medium/
                                         Progressiv"): original = --modernisieren nein; sonst modernisiert + book.json
                                         modernisierung_stufe. Metrik `stufe` nur abseits des Standards (sanft), damit
                                         Altwerke nicht veralten; eine Aenderung macht 120 ff. veraltet.
              --mod-modell M|standard   (28.11.2026) Text-LLM der Modernisierung je Werk (MOD_MODELLE, book.json
                                         modernisierung_modell); Gemini im EU-Modus -> Stopp. Metrik nur wenn gesetzt.
              --pruefen neu|aus          (LLM-Probe neu anfordern | ohne LLM-Probe)
              --werkart prosa|drama      (02.12.2026) Werkart bewusst waehlen (book.json werkart). Auto-Vorschlag aus der
                                         Buehnenform; fehlt die Wahl und der Vorschlag ist Drama -> Mensch (115) bzw.
                                         Stopp in 120. Drama schaltet Regie-Umschreibung (120), Sprecherkoepfe (200) und
                                         Sprecher aus dem Knoten (420). Metrik `werkart` nur bei drama.
Aufruf:
  python -m pipeline.s115_fassung <werk> [--modernisieren ja|nein] [--stufe S] [--pruefen neu|aus] [--wer CK]
Exit: 0 auto, 2 Stopp, 3 Mensch.
"""
import argparse
import os
import sys

from config import config
from pipeline import bestellung, gate, s080_mandant, s095_produktwahl, s115_pruefung

STAGE = "115"
MODERN_SPRACHEN = ("en", "de", "fr")    # Sprachen mit Modernisierungs-Prompt in 120 (de 22.11., fr 25.11.2026)
STUFEN = ("original",) + bestellung.MOD_STUFEN    # Regler-Stufen (Monitor 120)
STUFE_NAME = {"original": "Original", "sanft": "Sanft", "mittel": "Medium", "progressiv": "Progressiv"}
MOD_MODELLE = {"deepseek-flash": "DeepSeek V4.1 Flash", "gemini-3.8-flash": "Gemini 3.8 Flash"}
VERMERK = {"modernisiert": "Sanft modernisierte Fassung", "original": None}
EMPFEHLUNG_FASSUNG = {"modernisieren": "modernisiert", "original": "original"}


def default(b):
    """Default-Fassung aus Quelle/Mandant -> (fassung, herkunft)."""
    if b.mandant_art == "verlag":
        return "original", "default_verlag"
    if (b.roh.get("quelle") or "") == "user_epub" or b.mandant_art == "user":
        return "original", "default_user"
    return "modernisiert", "default_somnio"


def _modernisiert_vorhanden(werk):
    o = bestellung.werkordner(werk)
    return os.path.exists(os.path.join(o, "raw_modernized.txt"))


WERKARTEN = ("prosa", "drama")


def run(werk, wer=None, modernisieren=None, pruefen=None, stufe=None, mod_modell=None, werkart=None):
    """Gate 115. modernisieren: True/False (Regler) oder None; pruefen: None | "neu" | "aus";
    stufe: None | original | sanft | mittel | progressiv (setzt modernisieren mit). Rueckgabe auto | mensch | stopp."""
    wer = s080_mandant.nutzer(wer)
    if stufe is not None:
        if stufe not in STUFEN:
            raise ValueError(f"Stufe {stufe!r}: {' | '.join(STUFEN)}")
        modernisieren = stufe != "original"
    b = bestellung.lesen(werk)
    mod_stufe = stufe if stufe in bestellung.MOD_STUFEN else b.mod_stufe
    if mod_modell is not None:
        if mod_modell != "standard" and mod_modell not in MOD_MODELLE:
            raise ValueError(f"Modell {mod_modell!r}: standard | {' | '.join(MOD_MODELLE)}")
        s080_mandant.darf(werk, "bestellen", wer)
    neu_modell = b.mod_modell if mod_modell is None else (None if mod_modell == "standard" else mod_modell)
    g = gate.Gate(werk, STAGE, ruecksprung="115", wer=wer)
    if modernisieren is not None:
        s080_mandant.darf(werk, "bestellen", wer)
        fassung, herkunft = ("modernisiert" if modernisieren else "original"), "regler"
    elif b.fassung and "fassung" not in b.abgeleitet:
        fassung, herkunft = b.fassung, "book.json"
    else:
        fassung, herkunft = default(b)
    g.metrik("herkunft", herkunft)
    g.metrik("mandant", b.mandant)
    g.metrik("quelle", b.roh.get("quelle"))

    erzwungen = fassung == "modernisiert" and b.quellsprache not in MODERN_SPRACHEN
    if erzwungen:
        fassung = "original"
    g.hinweis("prompt_quellsprache", not erzwungen, wert=b.quellsprache,
              text=(f"kein Modernisierungs-Prompt fuer {b.quellsprache} -> fassung original erzwungen" if erzwungen
                    else f"Quellsprache {b.quellsprache}"))
    g.metrik("fassung", fassung)
    g.metrik("vermerk", VERMERK[fassung])
    if fassung == "modernisiert" and mod_stufe != bestellung.MOD_STUFE_STANDARD:
        g.metrik("stufe", mod_stufe)               # nur abseits des Standards: Altwerke behalten ihre Signatur
    if fassung == "modernisiert" and neu_modell:
        g.metrik("mod_modell", neu_modell)        # nur gesetzt: Altwerke behalten ihre Signatur
        from pipeline import eu_modus
        eu = eu_modus.aktiv(werk, b)
        g.pflicht("mod_modell_eu", not (eu and neu_modell.startswith("gemini")), wert=neu_modell, ruecksprung="115",
                  text=(f"{neu_modell} im EU-Modus gesperrt -> --mod-modell standard" if eu and
                        neu_modell.startswith("gemini") else f"Modell Modernisierung {neu_modell}"))
    if fassung == "modernisiert" and neu_modell != b.mod_modell:
        g.hinweis("modell_wechsel", False, wert=f"{b.mod_modell or 'standard'}->{neu_modell or 'standard'}",
                  text=f"Modell Modernisierung {b.mod_modell or 'Standard'} -> {neu_modell or 'Standard'}"
                       + (": modernisierter Text veraltet - 120 neu modernisieren (Kosten), danach 195 ff. neu"
                          if _modernisiert_vorhanden(werk) else ""))
    if fassung == "modernisiert" and mod_stufe != b.mod_stufe:
        g.hinweis("stufe_wechsel", False, wert=f"{b.mod_stufe}->{mod_stufe}",
                  text=f"Modernisierungsstufe {STUFE_NAME[b.mod_stufe]} -> {STUFE_NAME[mod_stufe]}"
                       + (": modernisierter Text veraltet - 120 neu modernisieren (Kosten), danach 195 ff. neu"
                          if _modernisiert_vorhanden(werk) else ""))

    if fassung == "modernisiert":
        g.pflicht("bearbeitungsrecht", b.rechte.get("bearbeitung") is True, wert=b.rechte.get("bearbeitung"),
                  ruecksprung="090",
                  text=("Bearbeitungsrecht vorhanden" if b.rechte.get("bearbeitung") is True else
                        "modernisiert braucht Bearbeitungsrecht (090 --bearbeitung ja) oder --modernisieren nein"))
    if b.fassung and b.fassung != fassung and "fassung" not in b.abgeleitet:
        g.hinweis("wechsel", False, wert=f"{b.fassung}->{fassung}",
                  text=f"Fassung gewechselt {b.fassung} -> {fassung}"
                       + (": 120 neu laufen lassen (--force)" if _modernisiert_vorhanden(werk) else ""))

    ang = None
    if fassung == "modernisiert":
        z = s095_produktwahl.zeichen(werk)
        if z:
            ang = round(getattr(config, "ANGEBOT_USD_100K", {}).get("modernisierung", 0) * z / 100000, 2)
        g.metrik("zeichen", z)
        g.metrik("angebot_usd", ang)

    pr = None
    if b.quellsprache in MODERN_SPRACHEN:
        try:
            pr = s115_pruefung.pruefen(werk, b, probe=pruefen != "aus", neu=pruefen == "neu")
        except Exception as ex:                       # Pruefung ist Beratung, nie Abbruchgrund
            print(f"[115] Pruefung nicht moeglich: {type(ex).__name__}: {ex}")
    emp = EMPFEHLUNG_FASSUNG.get((pr or {}).get("empfehlung"))
    if pr and (pr.get("llm") or {}).get("fehler"):
        print(f"[115] {pr['llm']['fehler']}")

    # Werkart (02.12.2026): Prosa | Drama wird bewusst gewaehlt; Auto-Erkennung nur als Vorschlag.
    if werkart is not None:
        if werkart not in WERKARTEN:
            raise ValueError(f"Werkart {werkart!r}: {' | '.join(WERKARTEN)}")
        s080_mandant.darf(werk, "bestellen", wer)
    from pipeline import s120_regie
    vor = s120_regie.vorschlag(werk)
    wa = werkart or b.werkart
    if wa == "drama":
        g.metrik("werkart", "drama")                # nur Drama: Prosa-Werke behalten ihre Signatur
    g.hinweis("werkart_vorschlag", True, wert=vor, text="Auto-Vorschlag Werkart: " + (
        "Drama (Buehnenform)" if vor else "Prosa" if vor is False else "kein Text"))
    mensch, grund = False, None
    if wa is None and vor:
        mensch, grund = True, "Werkart entscheiden: Auto-Vorschlag Drama (Buehnenform) - Monitor 115 / --werkart prosa|drama"
    if emp and emp != fassung and herkunft.startswith("default"):
        mensch = True
        q = "LLM-Probe" if pr.get("quelle") == "llm" else "Zaehlung"
        grund = f"Pruefung ({q}) empfiehlt {emp}, Default ist {fassung}: Fassung entscheiden"
    if b.mandant_art == "verlag":
        mensch, grund = True, f"Verlag {b.mandant}: Fassung {fassung} laut Auftrag bestaetigen"
    elif b.mandant_art == "user" and fassung == "modernisiert" and not mensch:
        mensch = True
        grund = (f"User-Opt-in Modernisierung: Kostenangebot ~{ang:.2f} $ freigeben" if ang is not None
                 else "User-Opt-in Modernisierung freigeben (Zeichenzahl unbekannt)")

    if not g.fehler() and werkart is not None and werkart != b.werkart:
        bestellung.schreiben(werk, werkart=werkart)
        if _modernisiert_vorhanden(werk):
            g.hinweis("werkart_wechsel", False, wert=f"{b.werkart}->{werkart}",
                      text=f"Werkart {b.werkart or 'offen'} -> {werkart}: 120 ff. neu laufen lassen")
    if not g.fehler() and (b.fassung != fassung or "fassung" in b.abgeleitet):
        bestellung.schreiben(werk, fassung=fassung)
    if not g.fehler() and fassung == "modernisiert" and stufe in bestellung.MOD_STUFEN             and b.roh.get("modernisierung_stufe") != stufe:
        bestellung.schreiben(werk, modernisierung_stufe=stufe)
    if not g.fehler() and mod_modell is not None and neu_modell != b.mod_modell:
        bestellung.schreiben(werk, modernisierung_modell=neu_modell)
    e = g.entscheide(mensch_immer=mensch, mensch_grund=grund)
    print(g.bericht())
    return e


def main(argv=None):
    ap = argparse.ArgumentParser(description="Stage 115 Modernisierungs-Weiche")
    ap.add_argument("werk")
    ap.add_argument("--wer")
    ap.add_argument("--modernisieren", choices=("ja", "nein"))
    ap.add_argument("--stufe", choices=STUFEN, help="Modernisierungsstufe (original = --modernisieren nein)")
    ap.add_argument("--mod-modell", help="Modell der Modernisierung: standard | " + " | ".join(MOD_MODELLE))
    ap.add_argument("--pruefen", choices=("neu", "aus"), help="LLM-Probe neu anfordern | ohne LLM-Probe")
    ap.add_argument("--werkart", choices=WERKARTEN, help="Werkart bewusst waehlen (Drama: Regie, Sprecherkoepfe, 420)")
    a = ap.parse_args(argv)
    m = None if a.modernisieren is None else a.modernisieren == "ja"
    return gate.EXIT[run(a.werk, a.wer, m, a.pruefen, a.stufe, a.mod_modell, a.werkart)]


if __name__ == "__main__":
    sys.exit(main())
