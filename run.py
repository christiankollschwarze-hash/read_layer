"""
READ LAYER — Orchestrator (Phase 2, Fundament 6, 01.11.2026)
============================================================
Eine Kette fuer jedes Werk, Reihenfolge laut Gate-Katalog (pipeline.status.STAGES):
  080 090 095 100 110 150 115 120 190 195 200 210 300 310 320 330 340 400 410 420 430
  500 510 520 530 540 600 610 615 650 620 630 640 700 710
- Welche Stages laufen bzw. entfallen, kommt aus der Bestellung in book.json (095, pipeline.kette.bedarf
  -> status.bedarf_setzen). Linien (--line epub/audio) gibt es nicht mehr.
- Jede Stage startet nur bei freiem Vorgaenger-Gate (gate.vorgaenger_frei, Katalog-Eingaenge aus
  pipeline.kette.VORGAENGER). Gate-Zustaende stehen in work/status.json.
- Vor 615 haelt jeder Stopp und jede offene Entscheidung die Kette an. Ab 615 (kette.JE_TEIL) laeuft sie weiter:
  nur die Folgeteile des betroffenen Teils warten ('offen' mit Hinweis), alle anderen Kanaele werden fertig.
- Exit-Code wie gate.beenden: 0 alles frei, 2 Stopp, 3 Mensch/wartet, 1 Fehler (Ausnahme in einer Stage).
  Freigabe: python -m pipeline.status <werk> --entscheiden <stage> frei --wer CK --grund "..."
            (Stopp nur per Admin-Override: --override <stage> --wer CK --rolle admin --grund "...": traegt eine
            Ausnahme je Befund ein, die Stage baut beim naechsten Lauf; s. pipeline/status.py).

Uebergang bis zum Umbau der Stages (Phase 2, je Stage):
- Stages ohne Modul laufen nicht in der Kette (seit 650 keine mehr); ihre Vorgaenger
  treten an ihre Stelle (kette.wirksame_vorgaenger).
- Altstages schreiben noch kein eigenes Gate. run.py bewertet sie mit ihrer bisherigen Ausgabepruefung
  (Altpruefung): Ausgabe vorhanden -> auto, 410 Casting-Tor nicht freigegeben -> mensch, Ausgabe fehlt
  nach Lauf -> stopp. Laeuft eine Altstage ausserhalb von run.py (Bat, Cockpit), gleicht run.py ihren
  Zustand vor der Vorgaengerpruefung ab. Umgebaute Stages (UMGEBAUT) schreiben ihr Gate selbst.

Aufruf:
  python run.py <werk>                    ganze Kette laut Bestellung
  python run.py <werk> --from 600         ab Stage 600
  python run.py <werk> --to 400           bis einschliesslich 400
  python run.py <werk> --only 630         nur eine Stage
                                          (--only/--from nehmen Nachbar-Stages mit: 310 -> 300, 330 -> 320,
                                          095 -> 090; ohne --force fuer die Mitlaeufer, s. kette.NACHBAR)
  python run.py <werk> --lang de          nur de – wirkt allein auf die neue Stage 500 (book.json
                                          audio_produktion "neu"); alle anderen Stages rechnen alle Sprachen
  python run.py <werk> --force            frei/Ausgabe vorhanden ignorieren, neu ausfuehren
  python run.py <werk> --live             RUN_MODE=live fuer diesen Lauf
  python run.py <werk> --plan             nur zeigen: Stage, laeuft/entfaellt, Zustand, Vorgaenger
  python run.py <werk> --wer anna         Nutzer des Laufs (sonst READLAYER_NUTZER bzw. config/rollen.json)

080 Mandant & Rechte ist Querschicht: laeuft bei jedem Aufruf zuerst (auch mit --from/--only);
ohne Berechtigung fuer "lauf" -> Stopp, Exit 2.
"""
import argparse
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from config import config

# Stages, die ihr Gate selbst ueber gate.py/status.py schreiben (waechst mit jedem Stage-Umbau).
UMGEBAUT = {"080", "090", "095", "100", "110", "115", "120", "150", "190", "195", "200", "210", "300", "310", "320", "330", "340", "400", "410", "420", "430", "500", "510", "520", "530", "540", "600", "610", "615", "620", "630", "640", "650", "700", "710"}



def _gruende(book_id, s, ersatz=None):
    """Gruende des Stage-Gates; leer -> Gruende der Teile (Scopes) als '<scope>: <grund>'."""
    from pipeline import status
    st = status.laden(book_id)["stages"].get(s) or {}
    g = list((st.get("gate") or {}).get("gruende") or [])
    if not g:
        for sc, x in sorted((st.get("teile") or {}).items()):
            if x.get("zustand") in ("mensch", "stopp"):
                g += [f"{sc}: {r}" for r in ((x.get("gate") or {}).get("gruende") or [x.get("zustand")])]
    return g or list(ersatz or [])


def _ruecksprung(book_id, s):
    """Ruecksprung(e) des Stage-Gates bzw. der nicht freien Teile: [(ziel, scope|None)]."""
    from pipeline import status
    st = status.laden(book_id)["stages"].get(s) or {}
    out = []
    r = (st.get("gate") or {}).get("ruecksprung")
    if r:
        out.append((r, None))
    for sc, x in sorted((st.get("teile") or {}).items()):
        r = (x.get("gate") or {}).get("ruecksprung")
        if x.get("zustand") in ("mensch", "stopp") and r and (r, None) not in out:
            out.append((r, sc))
    return out


def _melden(book_id, s, art, ersatz=None):
    """Stopp/Mensch melden: Befunde, Ruecksprung und naechster Befehl – fuer jede Stage gleich."""
    from pipeline import status
    tag = art.upper()
    g = _gruende(book_id, s, ersatz or ["Entscheidung offen" if art == "mensch" else "ohne Begruendung"])
    print(f"\n[{tag}] Stage {s}: {len(g)} Befund(e)")
    for x in g:
        print(f"  - {x}")
    rs = _ruecksprung(book_id, s)
    if rs:
        print(f"[{tag}] Ruecksprung -> " + ", ".join(r + (f" ({sc})" if sc else "") for r, sc in rs))
    if art == "mensch":
        st = status.laden(book_id)["stages"].get(s) or {}
        offen = [sc for sc, x in sorted((st.get("teile") or {}).items()) if x.get("zustand") == "mensch"]
        for sc in offen or [None]:
            print(f"[MENSCH] python -m pipeline.status {book_id} --entscheiden {s} frei"
                  f"{' --scope ' + sc if sc else ''} --wer CK --grund \"...\"")
    else:
        ziel = rs[0][0] if rs else s
        print(f"[STOPP] Nach Fix: python run.py {book_id} --from {ziel}   (Status: python -m pipeline.status {book_id})")


def _neu(modul, **kw):
    """Kettenaufruf einer umgebauten Stage: run(book_id, wer=...) -> auto/mensch/stopp."""
    def f(book_id, b, force, wer):
        import importlib
        return importlib.import_module(modul).run(book_id, wer=wer, **kw)
    return f


def _casting(book_id, b, force, wer):
    """410: Casting, bei Regler „Casting automatisch“ danach der Stimmen-Lauf."""
    from pipeline import stimmen_lauf
    return stimmen_lauf.kette(book_id, wer)


def _produktion(book_id, only_lang, wer):
    """500 neu (book.json audio_produktion "neu"): einzige Stage, die --lang selbst auswertet."""
    from pipeline import s500_produktion
    return s500_produktion.run(book_id, wer=wer, sprachen=[only_lang] if only_lang else None)


# Umgebaute Stages mit eigenem Gate (080 laeuft als Querschicht vorab)
NEU = {"090": _neu("pipeline.s090_eingang"),
       "095": _neu("pipeline.s095_produktwahl"),
       "100": _neu("tools.s100_anlegen"),
       "110": _neu("pipeline.s110_wikidata"),
       "115": _neu("pipeline.s115_fassung"),
       "120": _neu("pipeline.s120_modernisierung"),
       "190": _neu("pipeline.s190_vertrag"),
       "195": _neu("pipeline.s195_teilung"),
       "200": _neu("pipeline.s200_tagging"),
       "210": _neu("pipeline.s210_profil"),
       "300": _neu("pipeline.s300_voruebersetzung"),
       "310": _neu("pipeline.s310_uebersetzung"),
       "320": _neu("pipeline.s320_integritaet"),
       "330": _neu("pipeline.s330_rueckuebersetzung"),
       "340": _neu("pipeline.s340_wortalignment"),
       "400": _neu("pipeline.s400_regie"),
       "410": _casting,
       "420": _neu("pipeline.s420_sprecher"),
       "430": _neu("pipeline.s430_fish_regie"),
       "500": _neu("pipeline.s500_vertonung_gemini"),
       "510": _neu("pipeline.s510_hoerspiel_hybrid"),
       "520": _neu("pipeline.s520_audio_pruefung"),
       "530": _neu("pipeline.s530_wortzeiten"),
       "540": _neu("pipeline.s540_trennung"),
       "600": _neu("pipeline.s600_klappentext"),
       "610": _neu("pipeline.s610_cover"),
       "615": _neu("pipeline.s615_cover_final"),
       "620": _neu("pipeline.s620_epub_original"),
       "630": _neu("pipeline.s630_epub_zielsprache"),
       "640": _neu("pipeline.s640_teaser"),
       "650": _neu("pipeline.s650_hoerbuch"),
       "700": _neu("pipeline.s700_guard"),
       "710": _neu("pipeline.s710_cloud_export"),
       "150": _neu("pipeline.s150_epub_import")}        # --force der Kette laedt raw.txt nicht neu (nur Stage-CLI)


# ---- Soll-Teile laut Bestellung (Aufraeumpaket 4) ----------------------------
# Stages mit Teil-Gates je Variante/Produkt: Fehlt bei freiem Stage-Gate ein laut Bestellung
# gebrauchter Teil (Bestellung nach Freigabe geaendert), laeuft die Stage erneut statt "[skip] frei".
def _soll_500(b):
    """Nur Audio-Produktion neu: <lg>:<spur>. Die Altstage 500 hat ein Gate je Werk."""
    from pipeline import kette, s500_produktion as m
    return [m.scope(lg, sp) for lg, sp in m.scopes(b)] if kette.ist_neu(b.roh) else []


def _soll_615(b):
    from pipeline import s615_cover_final as m
    return [f"{lg}:{v}" for lg, v in m.varianten(b)]


def _soll_700(b):
    from pipeline import s700_guard as m
    return [sc for sc, _, _ in m.scopes(b)]


def _soll_710(b):
    """Scopes wie s710.run: <lg>:taella je TAELLA-Sprache, <lg>:epub / <lg>:extern je bestelltem Kanal."""
    from pipeline import s710_cloud_export as m
    out = [f"{lg}:taella" for lg in m.taella_sprachen(b)]
    for lg in b.sprachen:
        out += [f"{lg}:{k}" for k in ("epub", "extern") if b.hat(sprache=lg, kanal=k)]
    return out


SOLL_SCOPES = {"500": _soll_500, "615": _soll_615, "700": _soll_700, "710": _soll_710}


def fehlende_teile(book_id, s, b, d=None):
    """Laut Bestellung gebrauchte Teile der Stage, die nicht frei/entfaellt sind (fehlen oder offen)."""
    from pipeline import status
    fn = SOLL_SCOPES.get(s)
    if fn is None:
        return []
    try:
        soll = fn(b)
    except Exception as e:                              # Bestellung unlesbar -> Stage entscheidet selbst
        print(f"  Hinweis: Soll-Teile {s} nicht bestimmbar ({e})")
        return []
    teile = ((d or status.laden(book_id))["stages"].get(s) or {}).get("teile") or {}
    return [sc for sc in soll if (teile.get(sc) or {}).get("zustand") not in status.FREI]


# ---- Frische-Kaskade (Aufraeumpaket 7) -----------------------------------
# Hat sich das Ergebnis eines Vorgaengers nach dem letzten Lauf einer freien Stage geaendert
# (status.stand > status.gelaufen), laeuft die Stage erneut statt "[skip] frei". Gleiches Ergebnis
# beim Neulauf aendert 'stand' nicht -> die Kaskade endet dort. 080 (Querschicht) zaehlt nicht.
def veraltet(book_id, s, laeuft, d=None):
    """[(vorgaenger, stand)] mit juengerem Ergebnis als der letzte Lauf von s."""
    from pipeline import kette, status
    d = d or status.laden(book_id)
    eigen = status.gelaufen(book_id, s, d=d)
    if eigen is None:
        return []
    out = []
    for v in kette.wirksame_vorgaenger(s, laeuft, IN_KETTE):
        if v == "080" or status.zustand(book_id, v, d=d) == "entfaellt":
            continue
        t = status.stand(book_id, v, d=d)
        inhalt = kette.INHALT[(s, v)](book_id) if (s, v) in kette.INHALT else None
        if inhalt is not None:                          # Inhalt verglichen: die Zeit entscheidet nicht mehr
            if inhalt:
                out.append((v, t or eigen))
        elif t and t > eigen:
            out.append((v, t))
    return out


# ---- Altpruefung (Ausgabe vorhanden) ------------------------------------
def _modernized(book_id, lang=None):
    d = os.path.join(config.work_dir(book_id), "modernized")
    mod = os.path.join(config.book_dir(book_id), "raw_modernized.txt")
    return (os.path.exists(mod) and os.path.isdir(d)
            and any(f.startswith("chapter-") for f in os.listdir(d)))


def _work_json(suffix):
    return lambda book_id, lang=None: os.path.exists(config.work_path(book_id, suffix))


def _casting_done(book_id, lang=None):
    from pipeline import s410_casting
    if not s410_casting.aktiv(book_id):
        return True
    return os.path.exists(s410_casting.casting_pfad(book_id))


def _casting_tor(book_id):
    """None = frei (Casting inaktiv oder freigegeben), sonst Tor-Zustand."""
    from pipeline import s410_casting
    if not s410_casting.aktiv(book_id):
        return None
    pfad = s410_casting.casting_pfad(book_id)
    tor = json.load(open(pfad, encoding="utf-8")).get("tor") if os.path.exists(pfad) else "fehlt"
    return None if tor == "freigegeben" else str(tor)


# ---- Altstage-Aufrufe ---------------------------------------------------
def _mod(name):
    import importlib
    return importlib.import_module(name)


# key -> (aufruf(book_id, lang, b, force), fertig(book_id, lang) | None)
ALT = {}                    # seit 710 (AP 710a, 03.11.2026) alle Stages umgebaut
IMMER = {"700"}             # Vertrag vor jeder Auslieferung: laeuft auch bei freiem Gate
MANUELL = set()             # Vorbedingungen ausserhalb der Kette (seit 150 keine mehr)
IN_KETTE = set(ALT) | UMGEBAUT


def _fertig(stage, book_id, lang, b):
    fn = ALT[stage][1]
    if fn is None:
        return False
    try:
        return bool(fn(book_id, lang))
    except Exception:
        return False


# ---- Status der Altstages -----------------------------------------------
def _alt_bewerten(book_id, stage, b, scope=None, wer="run.py"):
    """Altpruefung -> status.json. Rueckgabe Zustand (frei/mensch) oder None (Ausgabe fehlt)."""
    from pipeline import mock, status
    if not _fertig(stage, book_id, scope, b):
        return None
    met = {"modus": mock.modus(), "altpruefung": True}
    if stage == "410":
        tor = _casting_tor(book_id)
        if tor:
            return status.ergebnis(book_id, stage, "mensch", metriken=met, ruecksprung="410", wer=wer,
                                   gruende=[f"Casting-Tor {tor} – Hoerprobe, dann "
                                            f"python -m pipeline.s410_casting {book_id} --freigeben"])
    return status.ergebnis(book_id, stage, "auto", metriken=met, scope=scope, wer=wer,
                           hinweise=["Altpruefung: Ausgabe vorhanden (Stage noch ohne eigenes Gate)"])


def _alt_abgleichen(book_id, stages, b):
    """Altstages, die ausserhalb von run.py gelaufen sind (Bat/Cockpit/CLI), in status.json nachziehen."""
    from pipeline import kette, status
    d = status.laden(book_id)
    for s in stages:
        if s not in ALT or s in UMGEBAUT:
            continue
        st = d["stages"].get(s) or {}
        z = st.get("zustand", "offen")
        if z in ("frei", "entfaellt"):
            continue
        if z == "mensch" and not (s == "410" and (st.get("metriken") or {}).get("altpruefung")):
            continue                                   # echte Mensch-Entscheidung bleibt offen
        langs = kette.sprachen(s, b)
        if langs is None:
            _alt_bewerten(book_id, s, b)
        else:
            for lg in langs:
                if status.zustand(book_id, s, scope=lg) not in status.FREI:
                    _alt_bewerten(book_id, s, b, scope=lg)


# ---- Kette --------------------------------------------------------------
def _stage_ausfuehren(book_id, stage, b, force, only_lang, wer=None):
    """Eine Stage. Rueckgabe Zustand nach dem Lauf: frei | mensch | stopp."""
    from pipeline import kette, mock, status, usage_log
    if stage in NEU:
        usage_log.set_context(book_id, stage)
        if stage == "500" and kette.ist_neu(b.roh):
            _produktion(book_id, only_lang, wer)
        else:
            NEU[stage](book_id, b, force, wer)
        return status.zustand(book_id, stage)
    if stage in UMGEBAUT:
        raise NotImplementedError(f"Stage {stage}: Kettenaufruf fehlt in NEU")
    aufruf = ALT[stage][0]
    langs = kette.sprachen(stage, b)
    met = {"modus": mock.modus(), "altpruefung": True}
    if langs is None:
        if force or not _fertig(stage, book_id, None, b):
            usage_log.set_context(book_id, stage)
            aufruf(book_id, None, b, force)
        z = _alt_bewerten(book_id, stage, b)
        if z is None and ALT[stage][1] is None:          # Altpruefung ohne Datei
            z = status.ergebnis(book_id, stage, "auto", metriken=met, wer="run.py")
        if z is None:
            z = status.ergebnis(book_id, stage, "stopp", metriken=met, ruecksprung=stage, wer="run.py",
                                gruende=["Altpruefung: Ausgabe fehlt nach Lauf"])
        return z
    for lg in langs:
        if only_lang and lg != only_lang:
            if not _fertig(stage, book_id, lg, b) and status.zustand(book_id, stage, scope=lg) != "offen":
                status.zuruecksetzen(book_id, stage, wer="run.py", grund="Sprache nicht in --lang, Ausgabe fehlt",
                                     scope=lg)
            elif _fertig(stage, book_id, lg, b):
                _alt_bewerten(book_id, stage, b, scope=lg)
            continue
        if force or not _fertig(stage, book_id, lg, b):
            print(f"  -> Stage {stage} [{lg}]")
            usage_log.set_context(book_id, stage, sprache=lg)
            aufruf(book_id, lg, b, force)
        else:
            print(f"[skip] Stage {stage} [{lg}] — Ausgabe vorhanden")
        if _alt_bewerten(book_id, stage, b, scope=lg) is None:
            status.ergebnis(book_id, stage, "stopp", metriken=met, ruecksprung=stage, scope=lg, wer="run.py",
                            gruende=[f"Altpruefung: Ausgabe {lg} fehlt nach Lauf"])
    if not langs:
        return status.ergebnis(book_id, stage, "auto", metriken=met, wer="run.py",
                               hinweise=["keine Sprache laut Bestellung"])
    return status.zustand(book_id, stage)


def plan(book_id):
    from pipeline import kette, status
    b, laeuft, fehler = kette.bedarf_setzen(book_id)
    if fehler:
        print("[STOPP] Bestellung ungueltig: " + "; ".join(fehler))
        return 2
    d = status.laden(book_id)
    print(f"Werk {book_id}  Quelle {b.quellsprache}  Ziele {b.zielsprachen}  Audio {b.audiosprachen()}")
    for s in status.STAGES:
        art = ("laeuft" if s in laeuft else "entfaellt")
        weg = "Kette" if s in IN_KETTE else ("manuell" if s in MANUELL else "nicht gebaut")
        v = kette.wirksame_vorgaenger(s, laeuft, IN_KETTE) if s in laeuft else []
        langs = kette.sprachen(s, b) if s in laeuft else None
        frei = s in laeuft and status.ist_frei(book_id, s, d=d)
        fehlt = fehlende_teile(book_id, s, b, d=d) if frei else []
        alt = [v for v, _ in veraltet(book_id, s, laeuft, d=d)] if frei else []
        print(f"  {s}  {art:<9} {weg:<12} {status.zustand(book_id, s, d=d):<9}"
              f"{' ' + ','.join(langs) if langs else ''}{'  <- ' + ' '.join(v) if v else ''}"
              f"{'  [neu: Teile offen ' + ','.join(fehlt) + ']' if fehlt else ''}"
              f"{'  [neu: veraltet nach ' + ','.join(alt) + ']' if alt else ''}")
    return 0


def run_pipeline(book_id, start_from=None, stop_to=None, only=None, force=False, only_lang=None, line=None,
                 wer=None):
    """Kette ausfuehren. Rueckgabe Exit-Code (0 frei, 2 Stopp, 3 Mensch, 1 Fehler)."""
    from pipeline import gate, kette, status, s080_mandant, werk_archiv
    if werk_archiv.sperre(book_id):
        print(f"[STOPP] {werk_archiv.sperre(book_id)}")
        return gate.EXIT["stopp"]
    config.werk_sprachen(book_id)          # Altschnittstelle config-Globals fuer Altstages
    b, laeuft, fehler = kette.bedarf_setzen(book_id)
    print("=" * 60)
    print(f"READ LAYER — Kette  {book_id}  (Modus {config.RUN_MODE})")
    if fehler:
        print("[STOPP] Bestellung (095) ungueltig: " + "; ".join(fehler))
        status.ergebnis(book_id, "095", "stopp", gruende=fehler, ruecksprung="095", wer="run.py")
        print(f"[STOPP] Bestellung korrigieren: python -m pipeline.s095_produktwahl {book_id} --produkt ...")
        return gate.EXIT["stopp"]
    print(f"  Quelle {b.quellsprache} -> Ziele {b.zielsprachen}  Audio {b.audiosprachen()}"
          f"{'  (--lang ' + only_lang + ')' if only_lang else ''}")
    if b.abgeleitet:
        print(f"  Bestellung abgeleitet (book.json ohne {', '.join(b.abgeleitet)})")
    if line:
        print(f"  Hinweis: --line {line} ist abgeschafft; Stages kommen aus der Bestellung (095).")
    print("=" * 60)

    # 080 Querschicht: jeder Lauf prueft den Nutzer (Gate schreibt Wer/Wann in status.json)
    wer = s080_mandant.nutzer(wer)
    if "080" in laeuft:
        print(f"--- Stage 080 (Nutzer {wer}) ---")
        if s080_mandant.run(book_id, wer=wer) != "auto":
            print(f"\n[STOPP] Stage 080: {wer} darf {book_id} nicht bearbeiten")
            return gate.EXIT["stopp"]

    for n, s in (("--from", start_from), ("--to", stop_to), ("--only", only)):
        if s is not None and status._norm(s) not in status.STAGES:
            print(f"[FEHLER] {n} {s}: unbekannte Stage")
            return 1
    start_from, stop_to, only = [status._norm(x) if x else None for x in (start_from, stop_to, only)]
    idx = status.STAGES.index
    ziel = only or start_from
    mit = set(kette.mitlaeufer(ziel)) if ziel else set()       # Nachbar-Stages laufen mit (21.11.2026)
    if mit:
        print(f"  mit {ziel} laufen: {', '.join(sorted(mit, key=idx))}")
    t_start = time.time()
    ergebnisse = []                                    # je gelaufener Stage: auto | mensch | stopp | wartet
    absturz = False

    for s in status.STAGES:
        if only and s != only and s not in mit:
            continue
        if start_from and idx(s) < idx(start_from) and s not in mit:
            continue
        if stop_to and idx(s) > idx(stop_to):
            break
        if s == "080":
            continue                                   # oben geprueft
        if s not in laeuft:
            print(f"[entfaellt] Stage {s}")
            continue
        if s not in IN_KETTE:
            print(f"[--] Stage {s}: {'manuelle Vorbedingung' if s in MANUELL else 'noch nicht gebaut'} – uebergangen")
            continue
        if s == "095" and status.ist_frei(book_id, s):
            from pipeline import s095_produktwahl
            if s095_produktwahl.veraltet(book_id):
                status.zuruecksetzen(book_id, s, wer=wer, grund="Bestellung seit Freigabe geaendert")
        # Zielstage von --only/--from laeuft immer (09.11.2026: Cockpit "neu pruefen"/"Ruecksprung" auf eine
        # freie Stage wurde sonst nur uebersprungen); Folgestages wie bisher nur bei offen/veraltet/fehlenden Teilen
        force_s = force and s not in mit                      # Mitlaeufer nur bei offen/veraltet
        if not force_s and s not in IMMER and s != ziel and status.ist_frei(book_id, s):
            fehlt = fehlende_teile(book_id, s, b)
            alt = veraltet(book_id, s, laeuft)
            if not fehlt and not alt:
                print(f"[skip] Stage {s} — frei")
                continue
            if fehlt:
                print(f"[neu] Stage {s} — frei, aber Teile laut Bestellung offen: {', '.join(fehlt)}")
            if alt:
                print(f"[neu] Stage {s} — veraltet: juengeres Ergebnis von "
                      + ", ".join(f"{v} ({t.isoformat(timespec='seconds')})" for v, t in alt))

        # 700 prueft die Gates je Produkt selbst (Zurueckhalten einzelner Produkte statt Kettenstopp)
        vorg = [] if s == "700" else kette.wirksame_vorgaenger(s, laeuft, IN_KETTE)
        _alt_abgleichen(book_id, vorg, b)
        try:
            gate.vorgaenger_frei(book_id, s, vorg, wer=wer, teilweise=kette.TEILWEISE.get(s, ()))
        except gate.GateHalt as e:
            _melden(book_id, s, "stopp", e.gruende)
            if s in kette.JE_TEIL and ergebnisse:
                ergebnisse.append("stopp")
                continue
            return e.exit_code

        print(f"\n--- Stage {s} ---")
        t0 = time.time()
        try:
            z = _stage_ausfuehren(book_id, s, b, force_s, only_lang, wer=wer)
        except gate.GateHalt as e:
            art = e.ergebnis if e.ergebnis in ("mensch", "stopp") else "stopp"
            _melden(book_id, s, art, e.gruende)
            if s in kette.JE_TEIL:
                ergebnisse.append(art)
                continue
            return e.exit_code
        except Exception as e:
            status.ergebnis(book_id, s, "stopp", gruende=[f"Fehler: {e}"], ruecksprung=s, wer="run.py",
                            pruefungen=[{"name": "absturz", "text": f"Fehler: {e}", "fp": "", "ausnehmbar": False,
                                         "bei_fehler": "stopp"}])
            print(f"\n[FEHLER] Stage {s} abgebrochen: {e}")
            print(f"[FEHLER] Nach Fix mit --from {s} fortsetzen.")
            if s in kette.JE_TEIL:
                absturz = True
                continue
            return 1
        print(f"--- Stage {s}: {z} ({time.time()-t0:.1f}s) ---")
        if s == "095":
            b, laeuft, _ = kette.bedarf_setzen(book_id, wer=wer)    # neue Bestellung -> Stage-Liste
        if z in ("mensch", "stopp"):
            _melden(book_id, s, z)
            ergebnisse.append(z)
            if s not in kette.JE_TEIL:
                break
            continue
        wartend = {sc: t for sc, t in ((status.laden(book_id)["stages"].get(s) or {}).get("teile") or {}).items()
                   if t.get("zustand") == "offen"} if z == "offen" else {}
        for sc, t in sorted(wartend.items()):
            print(f"[wartet] Stage {s} {sc}: {'; '.join(t.get('hinweise') or []) or 'offen'}")
        ergebnisse.append("wartet" if z == "offen" else "auto")

    ergebnis = gate.gesamt(ergebnisse)
    print("\n" + "=" * 60)
    if ergebnis != "auto":
        d = status.laden(book_id)
        print("Entscheidung oder Stopp offen in: "
              + (", ".join(s for s in status.STAGES if status.zustand(book_id, s, d=d) in ("mensch", "stopp")) or "–"))
    print(f"Kette beendet: {'fehler' if absturz else ergebnis} ({time.time()-t_start:.1f}s)")
    print("=" * 60)
    return 1 if absturz else gate.EXIT[ergebnis]


def main(argv=None):
    ap = argparse.ArgumentParser(description="READ LAYER – Kette laut Bestellung (095) und Gate-Katalog")
    ap.add_argument("book_id")
    ap.add_argument("--from", dest="start_from")
    ap.add_argument("--to", dest="stop_to")
    ap.add_argument("--only")
    ap.add_argument("--lang")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--live", action="store_true")
    ap.add_argument("--plan", action="store_true")
    ap.add_argument("--wer")
    ap.add_argument("--line", help=argparse.SUPPRESS)        # abgeschafft, nur Hinweis
    a = ap.parse_args(argv)
    if config.archiv_eintrag(a.book_id):            # Werk-Archiv (28.11.2026): archivierte Werke laufen nicht
        print(f"[STOPP] {a.book_id} ist archiviert – erst wiederherstellen: "
              f"python -m pipeline.werk_archiv wiederherstellen {a.book_id} --grund TEXT")
        sys.exit(2)
    if a.live:
        config.RUN_MODE = "live"
    if a.plan:
        sys.exit(plan(a.book_id))
    sys.exit(run_pipeline(a.book_id, start_from=a.start_from, stop_to=a.stop_to, only=a.only,
                          force=a.force, only_lang=a.lang, line=a.line, wer=a.wer))


if __name__ == "__main__":
    main()
