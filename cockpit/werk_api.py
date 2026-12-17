"""Phase 3, P3-1: Monitor und Werk-Ansicht – Lese-API und Aktionen fuer EIN Werk (Book-ID).

Eine Wahrheit: liest/schreibt nur work/status.json ueber pipeline.status (Sperrdatei + atomar).
  - Lesen (werk) veraendert status.json nicht (kein bedarf_setzen, kein run.py --plan).
  - Entscheiden/Zuruecksetzen/Override wie CLI `python -m pipeline.status` inkl. Rechtepruefung 080.
  - Laeufe nur als Unterprozess run.py, Regler nur als Unterprozess `python -m pipeline.sNNN_*`.
Exit-Codes: 0 frei, 1 Fehler, 2 Stopp, 3 Mensch (3 ist kein Fehler).
"""
import datetime as dt
import glob
import os
import re
import shutil
import subprocess
import sys
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
BASE = os.path.dirname(HERE)
if BASE not in sys.path:
    sys.path.insert(0, BASE)

from config import config                                            # noqa: E402
from pipeline import bestellung, kette, status, s080_mandant, usage_log, werk_archiv  # noqa: E402
import run as RUN                                                    # noqa: E402

PY = sys.executable
LOGDIR = os.path.join(HERE, "logs")
EXIT_DEUTUNG = {0: "frei", 1: "fehler", 2: "stopp", 3: "mensch"}
NAMEN = {"080": "Mandant & Rechte", "090": "Eingang", "095": "Produktwahl", "100": "Anlegen"}

# Regler je Stage = CLI-Parameter des Stage-Moduls (Whitelist). typ: schalter|text|zahl|ganz|wahl|liste
REGLER = {
    "095": {"modul": "pipeline.s095_produktwahl", "aktion": "bestellen", "felder": [
        {"flag": "--produkt", "typ": "liste",
         "hilfe": "je Zeile SPRACHE:INHALT[:STUFE]:KANAL[,KANAL][:+ZUSATZ] – ersetzt die Bestellung"},
        {"flag": "--default", "typ": "schalter", "hilfe": "Bestellung aus Wunsch (090) neu ableiten"}]},
    "410": {"modul": "pipeline.s410_casting", "aktion": "lauf", "felder": [
        {"flag": "--freigeben", "typ": "schalter", "hilfe": "Casting freigeben (nach Hoerprobe)"},
        {"flag": "--grund", "typ": "text"},
        {"flag": "--schwelle", "typ": "zahl"},
        {"flag": "--f0-abstand", "typ": "zahl"},
        {"flag": "--max-ensemble", "typ": "ganz"},
        {"flag": "--min-anteil", "typ": "zahl"},
        {"flag": "--max-text", "typ": "ganz"},
        {"flag": "--trocken", "typ": "schalter", "hilfe": "nur pruefen"}]},
    "615": {"modul": "pipeline.s615_cover_final", "aktion": "lauf", "felder": [
        {"flag": "--titel", "typ": "liste", "hilfe": "je Zeile LG=TEXT"},
        {"flag": "--umbruch", "typ": "liste", "hilfe": "je Zeile LG=A|B ('LG=' = auto)"},
        {"flag": "--schrift", "typ": "ganz", "hilfe": "Titel-Schriftgroesse pt"},
        {"flag": "--position", "typ": "wahl", "werte": ["oben", "unten"]},
        {"flag": "--transparenz", "typ": "zahl", "hilfe": "0..1"},
        {"flag": "--sprecher", "typ": "wahl", "werte": ["an", "aus"]},
        {"flag": "--neu", "typ": "schalter", "hilfe": "Varianten neu schreiben"},
        {"flag": "--freigeben", "typ": "schalter", "hilfe": "Sichtfreigabe"},
        {"flag": "--trocken", "typ": "schalter", "hilfe": "nur pruefen"}]},
    "710": {"modul": "pipeline.s710_cloud_export", "aktion": "lauf", "felder": [
        {"flag": "--bitrate", "typ": "text", "hilfe": "z. B. 96k (wird gemerkt)"},
        {"flag": "--nur-manifest", "typ": "schalter"},
        {"flag": "--freigeben", "typ": "schalter", "hilfe": "Freischalten im Katalog"},
        {"flag": "--grund", "typ": "text"},
        {"flag": "--dry", "typ": "schalter", "hilfe": "Probelauf ohne Upload und Status"}]},
}


# ------------------------------------------------------------------ Hilfen
def _modul(s):
    """Stage-Modul (Dateiname) fuer Namen; 100 liegt in tools/."""
    treffer = sorted(glob.glob(os.path.join(BASE, "pipeline", f"s{s}_*.py")))
    return os.path.splitext(os.path.basename(treffer[0]))[0] if treffer else None


_HILFE_NAMEN = {}


def name(s):
    if s in NAMEN:
        return NAMEN[s]
    if not _HILFE_NAMEN:
        _HILFE_NAMEN.update({k: v.get("name") for k, v in hilfe().items() if isinstance(v, dict)} or {"_": None})
    if _HILFE_NAMEN.get(s):
        return _HILFE_NAMEN[s]
    m = _modul(s)
    return m.split("_", 1)[1].replace("_", " ").capitalize() if m else s


def _auszug(m, n=40):
    """Metriken kurz: Skalare direkt, kurze Skalarlisten verbunden, Rest als Groessenangabe."""
    out = {}
    for k, v in list((m or {}).items())[:n]:
        if isinstance(v, str):
            out[k] = v if len(v) <= 200 else v[:200] + "…"
        elif isinstance(v, (int, float, bool)) or v is None:
            out[k] = v
        elif isinstance(v, list) and len(v) <= 8 and all(isinstance(x, (str, int, float)) for x in v):
            out[k] = ", ".join(str(x) for x in v)
        elif isinstance(v, dict) and len(v) <= 8 and all(isinstance(x, (str, int, float, bool)) or x is None
                                                          for x in v.values()):
            out[k] = ", ".join(f"{a}={b}" for a, b in v.items())
        elif isinstance(v, (list, dict)):
            out[k] = f"[{len(v)}]" if isinstance(v, list) else "{" + ", ".join(list(v)[:6]) + ("…" if len(v) > 6 else "") + "}"
        else:
            out[k] = str(v)[:200]
    return out


def _eintrag(t):
    g = t.get("gate") or {}
    return {"zustand": t.get("zustand", "offen"), "gate": g.get("ergebnis"), "gruende": list(g.get("gruende") or []),
            "ruecksprung": g.get("ruecksprung"), "gate_wann": g.get("wann"), "hinweise": list(t.get("hinweise") or []),
            "metriken": _auszug(t.get("metriken")), "versuche": t.get("versuche", 0), "wer": t.get("wer"),
            "wann": t.get("wann"), "override": t.get("override"), "stand": t.get("stand")}


KOSTEN_STAGES = ("500", "510")
_KOSTEN = re.compile(r"Kosten.*(nicht freigegeben|Kostenfreigabe je Sprache noetig)")


def nur_kosten(stage, st):
    """500/510: Mensch-Halt allein wegen fehlender Kostenfreigabe (Stage oder Teil). Dann gibt der allgemeine
    Knopf 'Freigeben' nichts frei (19.11.2026: 500 wurde so frei, ohne dass ein Satz vertont war); die Freigabe
    laeuft ueber die Kostenfreigabe je Sprache im Monitor."""
    if status._norm(stage) not in KOSTEN_STAGES or not st or st.get("zustand") != "mensch":
        return False
    gr = list((st.get("gate") or {}).get("gruende") or [])
    if not gr:
        gr = [x for t in (st.get("teile") or {}).values() if t.get("zustand") == "mensch"
              for x in ((t.get("gate") or {}).get("gruende") or ["?"])]
    return bool(gr) and all(_KOSTEN.search(g) for g in gr)


def befunde(st):
    """Offene Befunde (mensch/stopp) der Stage bzw. ihrer Teile + Ruecksprungziele [(ziel, scope)]."""
    if not st:
        return [], []
    g = st.get("gate") or {}
    gr = list(g.get("gruende") or []) if st.get("zustand") in ("mensch", "stopp") else []
    rs = [(g["ruecksprung"], None)] if g.get("ruecksprung") and st.get("zustand") in ("mensch", "stopp") else []
    for sc, t in sorted((st.get("teile") or {}).items()):
        if t.get("zustand") in ("mensch", "stopp"):
            tg = t.get("gate") or {}
            gr += [f"{sc}: {x}" for x in (tg.get("gruende") or [t["zustand"]])]
            if tg.get("ruecksprung") and tg["ruecksprung"] not in [r for r, _ in rs]:
                rs.append((tg["ruecksprung"], sc))
    return gr, rs


def _manifeste(book_id, s):
    try:
        w = config.work_dir(book_id)
    except Exception:
        return []
    out = []
    for p in sorted(glob.glob(os.path.join(w, f"{s}_*.json"))):
        out.append({"datei": os.path.relpath(p, BASE).replace("\\", "/"),
                    "wann": dt.datetime.fromtimestamp(os.path.getmtime(p)).isoformat(timespec="seconds")})
    return out


# ------------------------------------------------------------------ Lesen
def werke(archiv=False):
    """Book-IDs aus daten/index.json (fuer Titelwechsel). Archivierte nur mit archiv=True."""
    try:
        idx = config._load_index()
    except Exception:
        return []
    arch = idx.get("archiviert") or {}
    return sorted(b for b in idx.get("books", {}) if archiv or b not in arch)


# ------------------------------------------------------------------ Werk archivieren (28.11.2026, pipeline.werk_archiv)
def _job_laeuft(book_id):
    j = LAEUFE.state(book_id, zeilen=0)
    return [f"Cockpit-Lauf laeuft: {j['art']}"] if j and j["laeuft"] else []


def archiv_stand(book_id, wer=None):
    try:
        return werk_archiv.pruefen(book_id, wer, _job_laeuft(book_id))
    except Exception as e:
        return {"ok": False, "gruende": [str(e)], "archiviert": None}


def archivieren(book_id, wer, grund, bestaetigt=False):
    try:
        r = werk_archiv.archivieren(book_id, grund, wer, bool(bestaetigt), _job_laeuft(book_id))
        _LISTE["daten"] = None
        return r
    except werk_archiv.Bestaetigung as e:
        return {"ok": False, "bestaetigen": True, "fehler": str(e)}
    except (werk_archiv.Stopp, ValueError, PermissionError, RuntimeError, OSError, TimeoutError) as e:
        return {"ok": False, "fehler": str(e)}


def wiederherstellen(book_id, wer, grund):
    try:
        r = werk_archiv.wiederherstellen(book_id, grund, wer)
        _LISTE["daten"] = None
        return r
    except (werk_archiv.Stopp, ValueError, PermissionError, RuntimeError, OSError, TimeoutError) as e:
        return {"ok": False, "fehler": str(e)}


def nutzer_liste():
    reg = s080_mandant.register()
    return {"standard": s080_mandant.nutzer(), "sprachen": list(bestellung.sprachliste()), "nutzer": [
        {"id": k, "rolle": v.get("rolle"), "name": v.get("name", k)} for k, v in (reg.get("nutzer") or {}).items()]}


# Mitlaufende Stages (CK 28.11.2026): rein automatische Stages ohne Entscheidung des Menschen verschwinden fuer
# Kurator und Verlag aus Stage-Leiste, Monitor-Listen und Werk-Ansicht. Ihre Funktion (stage_hilfe.json „mitlauf“)
# und ihr Pruefergebnis zeigt der Monitor der Zielstage im Abschnitt „Laeuft automatisch mit“, ein Stopp dort mit
# Grund. NUR ANZEIGE – Ablauf (kette.NACHBAR, run.py, Gates, Protokoll) bleibt unveraendert. Ziel = erste bestellte
# Stage der Liste (190: 150 bei ePub-Eingang ohne 120); ist keine bestellt, bleibt die Stage sichtbar.
MITLAUFEND = {"080": ("095",), "090": ("095",), "190": ("120", "150"), "300": ("310",), "320": ("310",),
              "700": ("710",)}
MITLAUF_DATEN = ("700",)     # Mitlaeufer, deren Monitor-Daten die Zielstage mitbringt (Vertragsbericht je Produkt in 710)


def mitlaufend_in(stage, laeuft):
    """Zielstage, in deren Monitor <stage> angezeigt wird (None = eigene, sichtbare Stage)."""
    s = status._norm(stage)
    if s not in laeuft:
        return None
    return next((z for z in MITLAUFEND.get(s, ()) if z in laeuft), None)


def werk(book_id, wer=None):
    """Alles fuer die Werk-Ansicht (Monitor, Eintrag „Werk“). Schreibt nichts."""
    d = status.laden(book_id)
    try:
        b = bestellung.lesen(book_id)
        bfehler = b.fehler()
    except Exception as e:
        b, bfehler = None, [f"Bestellung nicht lesbar: {e}"]
    if b is not None and not bfehler:
        laeuft = kette.bedarf(b)
    else:
        laeuft = {s for s, st in d["stages"].items() if st.get("zustand") != "entfaellt"}
    try:
        kosten = usage_log.summe(book_id)
    except Exception:
        kosten = {"gesamt": {}, "stages": {}}

    stages, naechster = [], None
    for s in status.STAGES:
        st = d["stages"].get(s) or {}
        bestellt = s in laeuft
        z = st.get("zustand", "offen") if st else ("offen" if bestellt else "entfaellt")
        frei = bestellt and z in status.FREI
        fehlt = alt = []
        if frei and b is not None:
            try:
                fehlt = RUN.fehlende_teile(book_id, s, b, d=d)
                alt = [(v, t.isoformat(timespec="seconds")) for v, t in RUN.veraltet(book_id, s, laeuft, d=d)]
            except Exception:
                pass
        gr, rs = befunde(st)
        try:
            sprachen = kette.sprachen(s, b) if (b is not None and bestellt) else None
        except Exception:
            sprachen = None
        e = _eintrag(st) if st else _eintrag({"zustand": z})
        e.update(stage=s, name=name(s), bestellt=bestellt, zustand=z,
                 bedarf_abweichung=bool(st) and ((z == "entfaellt") == bestellt),
                 befunde=gr, ruecksprung_ziele=[{"ziel": r, "scope": sc} for r, sc in rs],
                 teile={sc: _eintrag(t) for sc, t in sorted((st.get("teile") or {}).items())},
                 vorgaenger=kette.wirksame_vorgaenger(s, laeuft, RUN.IN_KETTE) if bestellt else [],
                 sprachen=sprachen, fehlende_teile=fehlt, veraltet=alt,
                 nachbar=kette.nachbar(s), mitlaeufer=kette.mitlaeufer(s), nur_kosten=nur_kosten(s, st),
                 mitlaufend_in=mitlaufend_in(s, laeuft),
                 mitlaufend=[m for m in MITLAUFEND if mitlaufend_in(m, laeuft) == s],
                 kosten=(kosten.get("stages") or {}).get(s), regler=REGLER.get(s),
                 manifeste=_manifeste(book_id, s))
        stages.append(e)
        if naechster is None and bestellt and (z not in status.FREI or fehlt or alt):
            naechster = {"stage": s, "monitor": mitlaufend_in(s, laeuft) or kette.nachbar(s) or s, "zustand": z,
                         "ruecksprung": rs[0][0] if rs else None,
                         "grund": "Teile offen" if fehlt else ("veraltet" if alt else z)}

    wer = s080_mandant.nutzer(wer)
    rechte = {}
    for a in ("lauf", "bestellen", "entscheiden", "zuruecksetzen", "override"):
        try:
            ok, grund = s080_mandant.pruefen(book_id, a, wer, b=b)
        except Exception as ex:
            ok, grund = False, str(ex)
        rechte[a] = {"ok": ok, "grund": grund}
    archiv = archiv_stand(book_id, wer)
    if archiv.get("archiviert"):
        rechte = {a: {"ok": False, "grund": "Werk ist archiviert – erst wiederherstellen"} for a in rechte}
    return {"book_id": book_id, "aktualisiert": d.get("aktualisiert"), "status_vorhanden": os.path.exists(status.pfad(book_id)),
            "bestellung": b.als_dict() if b is not None else None, "bestellung_fehler": bfehler,
            "kosten_gesamt": kosten.get("gesamt"), "stages": stages, "naechster": naechster,
            "protokoll": list(reversed(d.get("protokoll") or []))[:80],
            "ampel": _ampel_aus(d, os.path.dirname(status.pfad(book_id)), LAEUFE.state(book_id, zeilen=0)),
            "run_mode": config.RUN_MODE, "wer": wer, "rolle": s080_mandant.rolle(wer), "rechte": rechte, "lauf": LAEUFE.letzter(book_id),
            "titel": _titel(book_id), "archiv": archiv, "modus": _modus_kurz(book_id)}


# ------------------------------------------------------------------ Entscheidungen (wie status-CLI)
def aktion(book_id, art, stage, wer, grund, scope=None, nach=None):
    """art: entscheiden (nach frei|stopp|offen) | zuruecksetzen | override (nach, nur admin)."""
    try:
        if not (grund or "").strip():
            raise ValueError("Grund ist Pflicht")
        wer = s080_mandant.nutzer(wer)
        if art not in ("entscheiden", "zuruecksetzen", "override"):
            raise ValueError(f"Aktion {art!r} unbekannt")
        if config.archiv_eintrag(book_id):
            raise PermissionError(f"{book_id} ist archiviert – erst wiederherstellen")
        rolle = s080_mandant.darf(book_id, art, wer)
        scope = scope or None
        teile = []
        hinweis = None
        if art == "entscheiden":
            st = status.laden(book_id)["stages"].get(status._norm(stage)) or {}
            tl = st.get("teile") or {}
            # 21.11.2026: Freigabe der Stage gibt alle Teile im Zustand mensch mit frei (650 stoppte sonst an
            # "615 en:quadrat (mensch)", obwohl 615 freigegeben war); je Teil ein Protokolleintrag
            teile = sorted(sc for sc, x in tl.items() if x.get("zustand") == "mensch") if scope is None else []
            for z in ([tl.get(scope)] if scope else [st] + [tl[sc] for sc in teile]):
                if nach == "frei" and nur_kosten(stage, z):
                    raise ValueError(f"Reiner Kostenbefund: Freigeben gibt nichts frei – Kostenfreigabe je Sprache "
                                     f"im Monitor {status._norm(stage)} (Admin: Override)")
        if art == "entscheiden":
            for sc in teile:
                status.entscheiden(book_id, stage, nach, wer, grund, sc, rolle)
            if not teile or status.zustand(book_id, stage) == "mensch":
                status.entscheiden(book_id, stage, nach, wer, grund, scope, rolle)
        elif art == "override":
            if status.override(book_id, stage, wer, rolle, grund, nach or "frei", scope) == "offen" \
                    and (nach or "frei") == "frei":
                hinweis = ("Ausnahme eingetragen. Sie gilt genau fuer diese Befunde. Kette fortsetzen – die Stage baut "
                           "ihre Ausgabe dann normal.")
        else:
            status.zuruecksetzen(book_id, stage, wer, grund, scope)
        r = {"ok": True, "zustand": status.zustand(book_id, stage, scope)}
        if teile:
            r["teile"] = teile
        if hinweis:
            r["hinweis"] = hinweis
        return r
    except (ValueError, PermissionError, RuntimeError, TimeoutError) as e:
        return {"ok": False, "fehler": str(e)}


# ------------------------------------------------------------------ Unterprozesse
def lauf_argv(book_id, modus, wer, von=None, live=False):
    """modus fortsetzen (Kette ab Anfang, freie Stages werden uebersprungen) | ab (--from von) | nur (--only von)."""
    argv = [PY, "run.py", book_id]
    if modus in ("ab", "nur"):
        von = status._norm(von or "")
        argv += ["--from" if modus == "ab" else "--only", von]
    elif modus != "fortsetzen":
        raise ValueError(f"Modus {modus!r} unbekannt")
    if live:
        argv.append("--live")
    return argv + ["--wer", s080_mandant.nutzer(wer)]


def regler_argv(book_id, stage, werte, wer):
    """Whitelist-Aufbau; Werte immer als --flag=wert (kein Einschleusen weiterer Optionen)."""
    r = REGLER.get(status._norm(stage))
    if not r:
        raise ValueError(f"Stage {stage}: keine Regler")
    felder = {f["flag"]: f for f in r["felder"]}
    argv = [PY, "-m", r["modul"], book_id, "--wer", s080_mandant.nutzer(wer)]
    for flag, v in (werte or {}).items():
        f = felder.get(flag)
        if f is None:
            raise ValueError(f"Regler {flag} fuer {stage} nicht erlaubt")
        t = f["typ"]
        if t == "schalter":
            if v:
                argv.append(flag)
            continue
        if v is None or v == "" or v == []:
            continue
        if t == "liste":
            zeilen = v if isinstance(v, list) else str(v).splitlines()
            argv += [f"{flag}={z.strip()}" for z in zeilen if z.strip()]
        elif t == "zahl":
            argv.append(f"{flag}={float(str(v).replace(',', '.'))}")
        elif t == "ganz":
            argv.append(f"{flag}={int(v)}")
        elif t == "wahl":
            if v not in f["werte"]:
                raise ValueError(f"{flag}: {v!r} nicht in {f['werte']}")
            argv.append(f"{flag}={v}")
        else:
            argv.append(f"{flag}={str(v).strip()}")
    return argv, r["aktion"]


class WeiterBeiMensch(list):
    """Aufruf in einer Folge, nach dem die Folge auch bei Exit 3 (Gate mensch) weiterlaeuft (28.11.2026: 520-Sprechtext
    400 -> 500 -> 520; 500 endete wegen alter auffaelliger Saetze mit mensch, 520 lief nie). Exit 2 (stopp) bricht ab."""
    ok = (0, 3)


class Laeufe:
    """Ein Unterprozess je Werk (Lauf oder Regler), Log in cockpit/logs/werk_<id>_<zeit>.log."""

    def __init__(self):
        self.lock = threading.Lock()
        self.jobs = {}

    def start(self, book_id, argv, art):
        """argv: ein Aufruf oder Liste von Aufrufen (nacheinander, Abbruch beim ersten Exit != 0)."""
        folge = argv if argv and isinstance(argv[0], (list, tuple)) else [argv]
        with self.lock:
            j = self.jobs.get(book_id)
            if j and j["exit"] is None:
                raise RuntimeError(f"Fuer {book_id} laeuft bereits: {j['art']}")
            os.makedirs(LOGDIR, exist_ok=True)
            log = os.path.join(LOGDIR, f"werk_{book_id}_{dt.datetime.now():%Y%m%d_%H%M%S}.log")
            env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1")
            fh = open(log, "w", encoding="utf-8")
            fh.write("$ " + " ".join(folge[0][1:]) + "\n")
            fh.flush()
            p = subprocess.Popen(folge[0], cwd=BASE, stdout=fh, stderr=subprocess.STDOUT, env=env)
            j = {"art": art, "cmd": " && ".join(" ".join(a[1:]) for a in folge), "log": log,
                 "start": dt.datetime.now().isoformat(timespec="seconds"), "ende": None, "exit": None, "proc": p,
                 "gestoppt": False}
            self.jobs[book_id] = j

        def warten():
            rc = p.wait()
            vorher = folge[0]
            for a in folge[1:]:
                if rc not in getattr(vorher, "ok", (0,)) or j["gestoppt"]:
                    break
                if rc != 0:
                    fh.write(f"[cockpit] Exit {rc} (mensch) - Folge laeuft weiter\n")
                vorher = a
                fh.write("$ " + " ".join(a[1:]) + "\n")
                fh.flush()
                j["proc"] = subprocess.Popen(a, cwd=BASE, stdout=fh, stderr=subprocess.STDOUT, env=env)
                rc = j["proc"].wait()
            fh.write(f"[cockpit] Ende: Exit {rc}\n")       # 12.12.2026: Ergebnis auch nach Neustart lesbar (letzter)
            fh.close()
            j.update(exit=rc, ende=dt.datetime.now().isoformat(timespec="seconds"))
        threading.Thread(target=warten, daemon=True).start()
        return self.state(book_id)

    def stop(self, book_id):
        j = self.jobs.get(book_id)
        if j and j["exit"] is None:
            j["gestoppt"] = True
            j["proc"].terminate()
            return True
        return False

    def state(self, book_id, zeilen=200):
        j = self.jobs.get(book_id)
        if not j:
            return None
        tail = []
        if zeilen:
            try:
                with open(j["log"], encoding="utf-8", errors="replace") as f:
                    tail = f.read().splitlines()[-zeilen:]
            except OSError:
                pass
        rc = j["exit"]
        return {"art": j["art"], "cmd": j["cmd"], "start": j["start"], "ende": j["ende"], "laeuft": rc is None,
                "gestoppt": j["gestoppt"], "exit": rc, "deutung": None if rc is None else EXIT_DEUTUNG.get(rc, "fehler"),
                "log": "\n".join(tail), "logdatei": os.path.relpath(j["log"], BASE).replace("\\", "/")}

    def letzter(self, book_id, zeilen=200):
        """Wie _letzter, dazu ueberholt: Stopp/Entscheidung des Laufs ist inzwischen erledigt (CK 13.12.2026)."""
        st = self._letzter(book_id, zeilen)
        if st:
            st["ueberholt"] = _lauf_ueberholt(book_id, st)
        return st

    def _letzter(self, book_id, zeilen=200):
        """Log-Fenster (12.12.2026): laufender oder letzter Lauf dieser Sitzung, sonst juengste Logdatei des Werks
        (nach Cockpit-Neustart). Aeltere Logs ohne Ende-Zeile: exit/deutung None. None = nie gelaufen."""
        st = self.state(book_id, zeilen)
        if st:
            return st
        muster = re.compile(rf"werk_{re.escape(book_id)}_(\d{{8}}_\d{{6}})\.log")
        try:
            treffer = sorted((m.group(1), f) for f in os.listdir(LOGDIR) if (m := muster.fullmatch(f)))
            zeit, datei = treffer[-1]
            p = os.path.join(LOGDIR, datei)
            with open(p, encoding="utf-8", errors="replace") as f:
                alle = f.read().splitlines()
            ende = dt.datetime.fromtimestamp(os.path.getmtime(p)).isoformat(timespec="seconds")
        except (OSError, IndexError):
            return None
        m = re.fullmatch(r"\[cockpit\] Ende: Exit (-?\d+)", alle[-1]) if alle else None
        rc = int(m.group(1)) if m else None
        return {"art": None, "cmd": " && ".join(z[2:] for z in alle if z.startswith("$ ")),
                "start": dt.datetime.strptime(zeit, "%Y%m%d_%H%M%S").isoformat(timespec="seconds"), "ende": ende,
                "laeuft": False, "exit": rc, "deutung": None if rc is None else EXIT_DEUTUNG.get(rc, "fehler"),
                "log": "\n".join(alle[-zeilen:]), "logdatei": os.path.relpath(p, BASE).replace("\\", "/")}


def _lauf_ueberholt(book_id, st):
    """True, wenn der Lauf mit stopp/mensch endete, alle Gates, die ihn anhielten, heute aber frei/entfallen sind.
    Ohne Gate-Zeile im Log (oder bei technischem Fehler) bleibt die Anzeige unveraendert."""
    if st.get("laeuft") or st.get("deutung") not in ("stopp", "mensch"):
        return False
    halt = {(m.group(1), m.group(2)) for m in
            re.finditer(r"^Gate (\d{3})(?: (.+?))?: (?:STOPP|MENSCH)\s*$", st.get("log") or "", re.M)}
    if not halt:
        return False
    try:
        d = status.laden(book_id)
        return all(status.wirksam(book_id, s, sc, d=d)["stand"] in status.WIRKSAM_FREI for s, sc in halt)
    except Exception:
        return False


LAEUFE = Laeufe()


def _recht(book_id, akt, wer):
    if config.archiv_eintrag(book_id):
        raise PermissionError(f"{book_id} ist archiviert – erst wiederherstellen")
    ok, grund = s080_mandant.pruefen(book_id, akt, s080_mandant.nutzer(wer))
    if not ok:
        raise PermissionError(f"080: {grund}")


def lauf(book_id, modus, wer, von=None, live=False):
    try:
        _recht(book_id, "lauf", wer)
        argv = lauf_argv(book_id, modus, wer, von, live)
        return {"ok": True, "lauf": LAEUFE.start(book_id, argv, f"run.py {modus}{' ' + von if von else ''}")}
    except (ValueError, PermissionError, RuntimeError) as e:
        return {"ok": False, "fehler": str(e)}


def regler(book_id, stage, werte, wer, nur_vorschau=False):
    try:
        argv, akt = regler_argv(book_id, stage, werte, wer)
        if nur_vorschau:
            return {"ok": True, "cmd": " ".join(argv[1:])}
        _recht(book_id, akt, wer)
        return {"ok": True, "lauf": LAEUFE.start(book_id, argv, f"Regler {stage}")}
    except (ValueError, PermissionError, RuntimeError) as e:
        return {"ok": False, "fehler": str(e)}


# ------------------------------------------------------------------ Produktions-Ampel
# Quellen: Cockpit-Unterprozess (sicher), Stage-Zustand 'laeuft' in status.json (auch CLI/Bat-Laeufe),
# letzte Aktivitaet = juengste Aenderung im Werk-work-Ordner (status.json, kosten.jsonl, Ordner + Unterordner;
# atomares Schreiben aendert die Ordnerzeit). 'laeuft' ohne Aktivitaet > STILL_MIN -> evtl. abgebrochen.
STILL_MIN = 15
AMPEL_FARBEN = ("fehler", "angehalten", "handlung", "stockt", "produktion", "ruhe")   # Rang fuer Gesamtliste


def _aktivitaet(work):
    """Sekunden seit der letzten Aenderung im work-Ordner (eine Ebene tief), None = kein Ordner."""
    if not os.path.isdir(work):
        return None
    t = os.path.getmtime(work)
    with os.scandir(work) as it:
        for e in it:
            try:
                if e.is_dir() or e.name in ("status.json", "kosten.jsonl"):
                    t = max(t, e.stat().st_mtime)
            except OSError:
                pass
    import time as _t
    return max(0, int(_t.time() - t))


def _fehler(st):
    """Unerwarteter Fehler: Stopp mit 'Fehler: …' (Ausnahme in einer Stage, von run.py geschrieben)."""
    for t in [st] + list((st.get("teile") or {}).values()):
        if t.get("zustand") == "stopp" and any(str(g).startswith("Fehler:") for g in (t.get("gate") or {}).get("gruende") or []):
            return True
    return False


def _ampel_aus(d, work, job, naechster=None):
    """Ampel (CK 03.11.2026): produktion gruen · stockt gruen blinkend · handlung orange blinkend ·
    angehalten rot · fehler rot blinkend · ruhe grau (nichts laeuft, nichts offen)."""
    laufend, mensch, stopp, fehler = [], [], [], []
    entscheidung = []                               # auch Teile auf 'mensch' in einer angehaltenen Stage (12.12.2026)
    for s in status.STAGES:
        st = d["stages"].get(s) or {}
        z = st.get("zustand")
        teile_l = [sc for sc, t in (st.get("teile") or {}).items() if t.get("zustand") == "laeuft"]
        if z == "mensch" or any(t.get("zustand") == "mensch" for t in (st.get("teile") or {}).values()):
            entscheidung.append(s)
        if z == "laeuft" or teile_l:
            fs = None                            # Fortschritt der Stage (TODO 22.11. Punkt 7), work/_fortschritt/<s>.json
            try:
                import json as _j
                with open(os.path.join(work, "_fortschritt", f"{s}.json"), encoding="utf-8") as f:
                    fs = _j.load(f)
                if fs.get("zustand") != "laeuft":
                    fs = None
            except (OSError, ValueError):
                fs = None
            laufend.append({"stage": s, "seit": st.get("wann"), "teile": teile_l, "fortschritt": fs})
        elif _fehler(st):
            fehler.append(s)
        elif z == "stopp":
            stopp.append(s)
        elif z == "mensch":
            mensch.append(s)
    still = _aktivitaet(work)
    job_laeuft = bool(job and job.get("laeuft"))
    if job and job.get("exit") == 1 and not job_laeuft and not laufend:
        fehler = fehler or ["Lauf"]
    auch = f" · Entscheidung offen: {', '.join(entscheidung)}" if entscheidung else ""
    out = {"laufend": laufend, "mensch": mensch, "stopp": stopp, "fehler": fehler, "still_s": still,
           "entscheidung": entscheidung,
           "cockpit_lauf": job_laeuft, "cockpit_art": job.get("art") if job else None}
    st_txt = ", ".join(x["stage"] for x in laufend) or "Start"
    ruhig = [x for x in (still, _log_alter(job) if job_laeuft else None) if x is not None]
    if (laufend or job_laeuft) and ruhig and min(ruhig) >= STILL_MIN * 60:
        still = min(ruhig)
        out.update(farbe="stockt", blink=True, text=f"Produktion stockt: Stage {st_txt}, keine Aktivitaet seit "
                                                     f"{still // 60} min")
    elif job_laeuft or laufend:
        out.update(farbe="produktion", blink=False, text=f"Produktion laeuft: Stage {st_txt}")
    elif fehler:
        out.update(farbe="fehler", blink=True, text=f"Unerwarteter Fehler: {', '.join(fehler)}{auch}")
    elif stopp:
        out.update(farbe="angehalten", blink=False, text=f"Produktion angehalten: Stopp {', '.join(stopp)}{auch}")
    elif mensch:
        out.update(farbe="handlung", blink=True, text=f"Handlungsbedarf: Entscheidung {', '.join(mensch)}")
    else:
        out.update(farbe="ruhe", blink=False, text="Nichts laeuft, nichts offen")
    return out


def _log_alter(job):
    """Sekunden seit der letzten Zeile im Log des Cockpit-Laufs (None = unbekannt)."""
    import time as _t
    try:
        return int(_t.time() - os.path.getmtime(os.path.join(BASE, job["logdatei"])))
    except (OSError, KeyError, TypeError):
        return None


def ampel(book_id):
    d = status.laden(book_id)
    return _ampel_aus(d, os.path.dirname(status.pfad(book_id)), LAEUFE.state(book_id, zeilen=0))


def _status_dateien():
    muster = (os.path.join(BASE, "authors", "*", "books", "*", "work", "status.json"),
              os.path.join(BASE, "users", "*", "works", "*", "work", "status.json"))
    for m in muster:
        for p in glob.glob(m):
            yield os.path.basename(os.path.dirname(os.path.dirname(p))), p


def ampel_alle():
    """Alle Werke mit status.json: wo wird produziert, wo wartet etwas? (ohne Index, ohne Anlegen)."""
    import json as _j
    werke = []
    for bid, p in _status_dateien():
        try:
            with open(p, encoding="utf-8") as f:
                d = _j.load(f)
        except (OSError, ValueError):
            continue
        a = _ampel_aus(d, os.path.dirname(p), LAEUFE.state(bid, zeilen=0))
        if a["farbe"] != "ruhe":
            werke.append({"book_id": bid, "farbe": a["farbe"], "text": a["text"]})
    for bid in LAEUFE.jobs:                      # Cockpit-Lauf fuer Werk ohne status.json
        if LAEUFE.jobs[bid]["exit"] is None and bid not in [w["book_id"] for w in werke]:
            werke.append({"book_id": bid, "farbe": "produktion", "text": f"Produktion laeuft ({LAEUFE.jobs[bid]['art']})"})
    rang = {f: i for i, f in enumerate(AMPEL_FARBEN)}
    werke.sort(key=lambda w: (rang[w["farbe"]], w["book_id"]))
    n = {f: sum(1 for w in werke if w["farbe"] == f) for f in AMPEL_FARBEN[:5]}
    return {"werke": werke, "anzahl": n}


# ------------------------------------------------------------------ Start: Werkliste + Upload (Schritt 1/2)
_LISTE = {"t": 0, "daten": None}


def werke_liste(archiv=False):
    """Alle Werke aus daten/index.json mit Autor + Titel (book.json/author.json) und Ampelfarbe. Cache 30 s.
    Archivierte Werke nur mit archiv=True (dann mit Feld archiviert)."""
    import time as _t
    if _LISTE["daten"] is None or _t.time() - _LISTE["t"] >= 30:
        _LISTE.update(daten=_werke_liste_bauen(), t=_t.time())
    return [w for w in _LISTE["daten"] if archiv or not w.get("archiviert")]


def _werke_liste_bauen():
    import json as _j
    try:
        idx = config._load_index()
    except Exception:
        idx = {}
    books, arch = idx.get("books", {}), idx.get("archiviert") or {}
    autoren, out = {}, []
    for bid, a in sorted(books.items()):
        ae = arch.get(bid)
        if ae and ae.get("ordner"):
            ordner = os.path.join(BASE, *ae["ordner"].split("/"))
            adir = os.path.join(ordner, "_autor", a) if ae.get("autor_ordner_mit") else os.path.join(BASE, "authors", a)
        else:
            ordner = (os.path.join(BASE, "users", a[5:], "works", bid) if a.startswith("user:")
                      else os.path.join(BASE, "authors", a, "books", bid))
            adir = os.path.join(BASE, "authors", a)
        try:
            with open(os.path.join(ordner, "book.json"), encoding="utf-8") as f:
                bj = _j.load(f)
        except (OSError, ValueError):
            bj = {}
        autor = bj.get("autor_name")
        if not autor and a and not a.startswith("user:"):
            if a not in autoren:
                try:
                    with open(os.path.join(adir, "author.json"), encoding="utf-8") as f:
                        autoren[a] = _j.load(f).get("name_display") or a
                except (OSError, ValueError):
                    autoren[a] = a
            autor = autoren[a]
        farbe = None
        sp = os.path.join(ordner, "work", "status.json")
        if os.path.exists(sp):
            try:
                with open(sp, encoding="utf-8") as f:
                    farbe = _ampel_aus(_j.load(f), os.path.dirname(sp), LAEUFE.state(bid, zeilen=0))["farbe"]
            except (OSError, ValueError):
                pass
        w = {"book_id": bid, "autor": autor or "", "titel": bj.get("titel_original") or bid,
             "privat": a.startswith("user:"), "ampel": farbe}
        if ae:
            w["archiviert"] = {k: ae.get(k) for k in ("datum", "wer", "grund")}
        out.append(w)
    return out


UPLOAD_DIR = os.path.join(BASE, "daten", "uploads")


def upload(art, dateiname, inhalt, wer, meta=None):
    """Upload speichern und Neuanlage als Unterprozess starten.
    epub -> Stage 150 (Neuanlage) · txt -> Stage 100 --txt (Eingangsart user_txt; meta: titel, autor, sprache, todesjahr)."""
    import re as _re
    meta = meta or {}
    try:
        wer = s080_mandant.nutzer(wer)
        if art not in ("epub", "txt", "cover"):
            raise ValueError(f"Art {art!r} unbekannt")
        name = _re.sub(r"[^A-Za-z0-9._-]+", "_", os.path.basename(dateiname or f"upload.{art}"))[:80]
        if art == "cover":                                 # Monitor 610: Bild ablegen, Lauf startet der Monitor
            if not name.lower().endswith((".png", ".jpg", ".jpeg")):
                raise ValueError("Cover-Bild: .png oder .jpg")
            if len(inhalt) > 40 * 1024 * 1024:
                raise ValueError("Cover-Bild > 40 MB")
            os.makedirs(UPLOAD_DIR, exist_ok=True)
            pfad = os.path.join(UPLOAD_DIR, f"{dt.datetime.now():%Y%m%d_%H%M%S}_cover_{name}")
            with open(pfad, "wb") as f:
                f.write(inhalt)
            return {"ok": True, "pfad": os.path.relpath(pfad, BASE).replace("\\", "/")}
        if not name.lower().endswith("." + art):
            raise ValueError(f"Datei ist kein .{art}")
        if art == "txt":
            if not (meta.get("titel") or "").strip():
                raise ValueError("Titel fehlt")
            if (meta.get("sprache") or "") not in bestellung.sprachliste():
                raise ValueError(f"Sprache fehlt/ungueltig (erlaubt {', '.join(bestellung.sprachliste())})")
            try:
                inhalt.decode("utf-8")
            except UnicodeDecodeError:
                raise ValueError("TXT ist nicht UTF-8")
        os.makedirs(UPLOAD_DIR, exist_ok=True)
        pfad = os.path.join(UPLOAD_DIR, f"{dt.datetime.now():%Y%m%d_%H%M%S}_{name}")
        with open(pfad, "wb") as f:
            f.write(inhalt)
        vorher = set(werke())
        if art == "epub":
            argv = [PY, "-m", "pipeline.s150_epub_import", pfad, "--user", wer.lower(), "--wer", wer]
            r_ = (meta.get("rechte") or "").strip()
            if r_:                                   # Rechte-/PD-Feld (CK 08.12.2026) -> 090 Versicherung
                if r_ not in bestellung.RECHTE_ARTEN:
                    raise ValueError(f"Rechteart {r_!r} ungueltig")
                argv.append(f"--rechte={r_}")
        else:
            argv = [PY, os.path.join("tools", "s100_anlegen.py"), "--txt", pfad, f"--titel={meta['titel'].strip()}",
                    f"--autor={(meta.get('autor') or '').strip()}", f"--sprache={meta['sprache']}", "--wer", wer]
            if str(meta.get("todesjahr") or "").strip():
                argv.append(f"--todesjahr={int(meta['todesjahr'])}")
        st = LAEUFE.start("_upload", argv, f"{art.upper()}-Upload {name}")
        LAEUFE.jobs["_upload"]["vorher"] = vorher
        return {"ok": True, "lauf": st}
    except (ValueError, RuntimeError, OSError) as e:
        return {"ok": False, "fehler": str(e)}


def upload_stand():
    """Stand des Uploads; nach Ende: neu angelegte Book-ID(s)."""
    st = LAEUFE.state("_upload", zeilen=40)
    if st and not st["laeuft"]:
        st["neu"] = sorted(set(werke()) - LAEUFE.jobs["_upload"].get("vorher", set()))
        _LISTE["daten"] = None
    return st


# ------------------------------------------------------------------ Gate-Monitore (Phase 3, Bau ab 04.11.2026)
# Rahmen: je Stage eine Ansicht (/monitor#<id>/<stage>), Schema 1 Anzeigen · 2 Bearbeiten · 3 Speichern ·
# 4 Freigeben · 5 Ruecksprung (claude/GATE_MONITORE.md). Speichern nur ueber das Stage-Modul (Unterprozess),
# dessen Lauf die Stage zugleich neu prueft. Stages ohne eigenen Monitor zeigen Befunde/Metriken/Manifeste.
MONITOR_DATEN = {}       # stage -> f(book_id) -> dict
MONITOR_SPEICHERN = {}   # stage -> f(book_id, eingabe, wer) -> argv (Stage-Modul)


def monitor(book_id, stage, wer=None):
    stage = status._norm(stage)
    w = werk(book_id, wer)
    st = next((s for s in w["stages"] if s["stage"] == stage), None)
    if st is None:
        return {"fehler": f"Stage {stage} unbekannt"}
    daten = dfehler = None
    f = MONITOR_DATEN.get(stage)
    if f:
        try:
            daten = f(book_id)
        except Exception as e:
            dfehler = f"{type(e).__name__}: {e}"
    kette_kurz = [{"stage": s["stage"], "name": s["name"], "zustand": s["zustand"], "nachbar": s["nachbar"],
                   "mitlaufend_in": s["mitlaufend_in"], "veraltet": bool(s.get("veraltet") or s.get("fehlende_teile"))}
                  for s in w["stages"] if s["bestellt"]]
    # Abschnitt „Laeuft automatisch mit“: Anzeige-Zuordnung MITLAUFEND, sonst Ablauf-Nachbarn aus kette.py
    mit = [s for s in w["stages"] if s["bestellt"] and (s["mitlaufend_in"] == stage
                                                        or (s["nachbar"] == stage and not s["mitlaufend_in"]))]
    for i, m in enumerate(mit):
        if m["stage"] in MITLAUF_DATEN and MONITOR_DATEN.get(m["stage"]):
            try:
                mit[i] = dict(m, daten=MONITOR_DATEN[m["stage"]](book_id))
            except Exception as e:
                mit[i] = dict(m, daten_fehler=f"{type(e).__name__}: {e}")
    return {"book_id": book_id, "wer": w["wer"], "rolle": w["rolle"], "rechte": w["rechte"], "ampel": w["ampel"],
            "run_mode": w["run_mode"], "lauf": w["lauf"], "naechster": w["naechster"], "kette": kette_kurz,
            "titel": _titel(book_id),
            "stage": st, "monitor": stage in MONITOR_DATEN, "daten": daten, "daten_fehler": dfehler,
            "mitlaeufer": mit}


MONITOR_TEIL = {}        # stage -> f(book_id, query) -> dict (nachgeladene Teile, z. B. ein Kapitel)


def monitor_teil(book_id, stage, q):
    try:
        f = MONITOR_TEIL.get(status._norm(stage))
        if not f:
            raise ValueError(f"Stage {stage}: kein Teil-Abruf")
        return f(book_id, q)
    except (ValueError, OSError, RuntimeError) as e:
        return {"fehler": str(e)}


def _titel(book_id):
    try:
        return bestellung.lesen(book_id).roh.get("titel_original") or book_id
    except Exception:
        return book_id


def mitlauf_argv(book_id, stage, wer):
    """run.py-Aufrufe fuer Nachbar-Stages von <stage>, die offen, angehalten oder veraltet sind (21.11.2026)."""
    out = []
    try:
        b = bestellung.lesen(book_id)
        laeuft = kette.bedarf(b)
    except Exception:
        return out
    d = status.laden(book_id)
    for m in kette.mitlaeufer(stage):
        if m == "080" or m not in laeuft:
            continue
        frei = (d["stages"].get(m) or {}).get("zustand") in status.FREI
        try:
            alt = bool(RUN.veraltet(book_id, m, laeuft, d=d)) if frei else False
        except Exception:
            alt = False
        if not frei or alt:
            out.append([PY, "run.py", book_id, "--only", m, "--wer", s080_mandant.nutzer(wer)])
    return out


def monitor_speichern(book_id, stage, eingabe, wer):
    """'Uebernehmen und neu pruefen': Stage-Modul als Unterprozess mit den Monitor-Werten."""
    try:
        stage = status._norm(stage)
        f = MONITOR_SPEICHERN.get(stage)
        if not f:
            raise ValueError(f"Stage {stage}: kein Monitor zum Speichern")
        _recht(book_id, "bestellen", wer)
        argv = f(book_id, eingabe or {}, s080_mandant.nutzer(wer))
        folge = mitlauf_argv(book_id, stage, wer) + (argv if argv and isinstance(argv[0], list) else [argv])
        if eingabe.get("nur_vorschau"):
            return {"ok": True, "cmd": " && ".join(" ".join(a[1:]) for a in folge)}
        return {"ok": True, "lauf": LAEUFE.start(book_id, folge, f"Monitor {stage}: übernehmen und neu prüfen")}
    except (ValueError, PermissionError, RuntimeError, OSError) as e:
        return {"ok": False, "fehler": str(e)}


# ---- 100 Anlegen
def _m100_daten(book_id):
    import datetime as _d
    import json as _j
    from tools import s100_anlegen as S
    b = bestellung.lesen(book_id)
    roh = b.roh
    ordner = bestellung.werkordner(book_id)
    jahr = _d.date.today().year
    ap = S._author_pfad(roh, ordner)
    aj = {}
    if os.path.exists(ap):
        with open(ap, encoding="utf-8") as f:
            aj = _j.load(f)

    def pd(person, name_, tj, quelle=None):
        nw = [n for n in S.nachweise(roh) if person in (n.get("deckt") or [])]
        grenze = int(tj) + S.PD_JAHRE if tj not in (None, "") else None
        ok = bool(nw) or (grenze is not None and grenze < jahr)
        return {"person": person, "name": name_, "todesjahr": tj, "todesjahr_quelle": quelle, "grenze": grenze,
                "ok": ok, "per_nachweis": bool(nw) and not (grenze is not None and grenze < jahr),
                "nachweise": [S.nachweis_text(n) for n in nw]}
    personen = [pd("autor", aj.get("name_display") or "", aj.get("todesjahr"),
                   (aj.get("todesjahr_quelle") or {}).get("art") if isinstance(aj.get("todesjahr_quelle"), dict) else None)]
    if (roh.get("quell_uebersetzer") or "").strip():
        personen.append(pd("uebersetzer", roh["quell_uebersetzer"], roh.get("quell_uebersetzer_todesjahr")))
    raw = os.path.join(ordner, "raw.txt")
    rt = {"vorhanden": os.path.exists(raw)}
    if rt["vorhanden"]:
        with open(raw, encoding="utf-8", errors="replace") as f:
            text = f.read()
        s, e, kern = S.text_rahmen(text)
        ms, me = S.START.search(text), S.ENDE.search(text)
        rt.update(zeichen=len(text), zeilen=text.count("\n") + 1, kern=len(kern.strip()), min=S.MIN_ZEICHEN,
                  start=text.count("\n", 0, ms.start()) + 1 if ms else None,
                  ende=text.count("\n", 0, me.start()) + 1 if me else None)
    tq = roh.get("textquelle") or {}
    gid = roh.get("gutenberg_id") or ""
    return {"titel": roh.get("titel_original") or book_id, "quelle": roh.get("quelle") or ("gutenberg" if gid else ""),
            "gutenberg_id": gid, "gutenberg_link": f"https://www.gutenberg.org/ebooks/{gid}" if gid else None,
            "textquelle": tq, "personen": personen, "jahr": jahr, "pd_jahre": S.PD_JAHRE,
            "nachweise": [dict(n, text=S.nachweis_text(n)) for n in S.nachweise(roh)],
            "rechte_art": b.rechte.get("art"), "quellsprache": b.quellsprache,
            "sprachliste": list(bestellung.sprachliste()), "sprache_ok": b.quellsprache in bestellung.sprachliste(),
            "rohtext": rt, "rohtext_url": f"/api/werk/{book_id}/rohtext"}


def _nachweis_argv(n):
    """Baustein PD-/Rechte-Nachweis (100 + 110) -> CLI-Flags des Stage-Moduls."""
    argv = []
    n = n or {}
    if n.get("art"):
        deckt = [p for p in (n.get("deckt") or []) if p in ("autor", "uebersetzer")]
        if not deckt:
            raise ValueError("Nachweis: deckt Autor und/oder Übersetzer wählen")
        if n["art"] == "url":
            argv.append(f"--pd-url={(n.get('url') or '').strip()}")
        elif n["art"] == "rechteinhaber":
            ra = n.get("rechte_art") or "eigene"
            if ra not in ("eigene", "lizenz"):
                raise ValueError("Rechteinhaber: eigene|lizenz")
            argv.append(f"--rechteinhaber={ra}")
        elif n["art"] == "andere_quelle":
            argv.append(f"--pd-quelle={(n.get('quelle') or '').strip()}")
            if (n.get("url") or "").strip():
                argv.append(f"--pd-url={n['url'].strip()}")
        else:
            raise ValueError(f"Nachweis-Art {n['art']!r} unbekannt")
        argv.append(f"--deckt={','.join(deckt)}")
    return argv


def _m100_argv(book_id, e, wer):
    import re as _re
    argv = [PY, os.path.join("tools", "s100_anlegen.py"), book_id, "--wer", wer]
    grund = (e.get("grund") or "").strip()
    for k, flag in (("todesjahr", "--todesjahr"), ("uebersetzer_todesjahr", "--uebersetzer-todesjahr")):
        if str(e.get(k) or "").strip():
            argv.append(f"{flag}={int(e[k])}")
    if e.get("quellsprache"):
        if e["quellsprache"] not in bestellung.sprachliste():
            raise ValueError("Quellsprache nicht in Sprachliste")
        argv.append(f"--quellsprache={e['quellsprache']}")
    argv += _nachweis_argv(e.get("nachweis"))
    url = (e.get("textquelle_url") or "").strip()
    if url:
        if not _re.match(r"^https?://", url):
            raise ValueError("andere Quelle: nur http(s)-URL (Datei über 'Datei laden' in den Editor)")
        argv.append(f"--textquelle={url}")
    if e.get("rohtext") is not None:
        if url:
            raise ValueError("Editor-Text und andere Quelle schließen sich aus")
        if not grund:
            raise ValueError("Grund ist Pflicht (Rohtext geändert)")
        ed = os.path.join(config.work_dir(book_id), "_editor")     # nicht work/100_* (kein Stage-Ergebnis)
        os.makedirs(ed, exist_ok=True)
        p = os.path.join(ed, "100_rohtext.txt")
        with open(p, "w", encoding="utf-8", newline="") as f:
            f.write(e["rohtext"])
        argv += [f"--rohtext-aus={p}", f"--grund={grund}"]
    if e.get("neu_laden"):
        argv.append("--force")
    return argv


def rohtext(book_id):
    p = os.path.join(bestellung.werkordner(book_id), "raw.txt")
    with open(p, "rb") as f:
        return f.read()


MONITOR_DATEN["100"] = _m100_daten
MONITOR_SPEICHERN["100"] = _m100_argv


# ---- 110 Wikidata
def _m110_daten(book_id):
    import datetime as _d
    import json as _j
    from tools import s100_anlegen as S
    b = bestellung.lesen(book_id)
    roh = b.roh
    ordner = bestellung.werkordner(book_id)
    jahr = _d.date.today().year
    ap = S._author_pfad(roh, ordner)
    aj = {}
    if os.path.exists(ap):
        with open(ap, encoding="utf-8") as f:
            aj = _j.load(f)
    kp = os.path.join(config.work_dir(book_id), "110_kandidaten.json")
    kand = {}
    if os.path.exists(kp):
        with open(kp, encoding="utf-8") as f:
            kand = _j.load(f)
    tj = aj.get("todesjahr")
    nw = [n for n in S.nachweise(roh) if "autor" in (n.get("deckt") or [])]
    grenze = int(tj) + S.PD_JAHRE if tj not in (None, "") else None
    fass = {f.get("sprache"): f for f in roh.get("fassungen", []) if isinstance(f, dict)}
    titel = [{"sprache": lg, "titel": (fass.get(lg) or {}).get("titel") or "",
              "quelle": (fass.get(lg) or {}).get("titel_quelle") if (fass.get(lg) or {}).get("titel") else None,
              "ok": ((fass.get(lg) or {}).get("titel_quelle") in ("original", "wikidata", "manuell"))
                    and bool((fass.get(lg) or {}).get("titel"))} for lg in b.sprachen]
    titelei = []
    raw = os.path.join(ordner, "raw.txt")
    if os.path.exists(raw):
        with open(raw, encoding="utf-8", errors="replace") as f:
            for i, z in enumerate(f):
                if i >= 60:
                    break
                titelei.append(z.rstrip("\r\n"))
    gid = roh.get("gutenberg_id") or ""
    return {"autor": {"name": aj.get("name_display") or "", "geburtsjahr": aj.get("geburtsjahr"), "todesjahr": tj,
                      "qid": aj.get("wikidata_id") or "", "verified": bool(aj.get("verified")),
                      "todesjahr_quelle": aj.get("todesjahr_quelle"), "wikipedia": aj.get("quelle_weich") or "",
                      "geburtsort": aj.get("geburtsort") or ""},
            "autor_kandidaten": kand.get("autor") or [], "autor_kandidaten_wann": kand.get("autor_wann"),
            "werk_kandidaten": kand.get("werk") or [], "werk_kandidaten_wann": kand.get("werk_wann"),
            "pd": {"jahr": jahr, "pd_jahre": S.PD_JAHRE, "grenze": grenze, "ok": bool(nw) or (grenze is not None and grenze < jahr),
                   "per_nachweis": bool(nw) and not (grenze is not None and grenze < jahr),
                   "nachweise": [S.nachweis_text(n) for n in nw]},
            "werk": {"qid": roh.get("work_wikidata_id") or "", "titel_original": roh.get("titel_original") or "",
                     "erscheinungsjahr": roh.get("erscheinungsjahr")},
            "titel": titel, "quellsprache": b.quellsprache, "uebersetzer": roh.get("quell_uebersetzer") or "",
            "gutenberg_id": gid, "gutenberg_link": f"https://www.gutenberg.org/ebooks/{gid}" if gid else None,
            "titelei": titelei, "eigenes_werk": config.eigene_rechte(book_id)}


def _m110_argv(book_id, e, wer):
    import re as _re
    argv = [PY, "-m", "pipeline.s110_wikidata", book_id, "--wer", wer]
    for k, flag in (("autor_qid", "--autor-qid"), ("werk_qid", "--werk-qid")):
        v = (e.get(k) or "").strip().upper()
        if v:
            if not _re.fullmatch(r"Q\d+", v):
                raise ValueError(f"{flag}: {v!r} ist keine Q-ID")
            argv.append(f"{flag}={v}")
    for lg, t in (e.get("titel") or {}).items():
        if lg not in bestellung.sprachliste():
            raise ValueError(f"Titel: Sprache {lg!r} unbekannt")
        if (t or "").strip():
            argv.append(f"--titel={lg}={t.strip()}")
    argv += _nachweis_argv(e.get("nachweis"))
    if e.get("neu"):
        argv.append("--neu")
    return argv


MONITOR_DATEN["110"] = _m110_daten
MONITOR_SPEICHERN["110"] = _m110_argv


# ---- 115 Fassungsweiche
def _werkart_vorschlag(book_id):
    try:
        from pipeline import s120_regie
        return s120_regie.vorschlag(book_id)
    except Exception:
        return None


def _m115_daten(book_id):
    """Monitor 115 (28.11.2026 verschlankt): Pruefung -> Empfehlung -> Entscheidung."""
    from pipeline import s115_fassung as S, s115_pruefung as PR, s095_produktwahl as P
    b = bestellung.lesen(book_id)
    df, dh = S.default(b)
    z = P.zeichen(book_id)
    satz = getattr(config, "ANGEBOT_USD_100K", {}).get("modernisierung", 0)
    pr = PR.lesen(book_id)
    return {"fassung": b.fassung if "fassung" not in b.abgeleitet else None,
            "default": df, "default_herkunft": dh,
            "mandant": b.mandant, "mandant_art": b.mandant_art, "quelle": b.roh.get("quelle"),
            "quellsprache": b.quellsprache, "modern_sprachen": list(S.MODERN_SPRACHEN),
            "bearbeitung": b.rechte.get("bearbeitung"), "zeichen": z,
            "angebot_usd": round(satz * z / 100000, 2) if z else None,
            "vermerk": S.VERMERK, "modernisiert_vorhanden": S._modernisiert_vorhanden(book_id),
            "werkart": b.werkart, "werkart_vorschlag": _werkart_vorschlag(book_id),
            "pruefung": pr, "empfehlung_fassung": S.EMPFEHLUNG_FASSUNG.get(pr.get("empfehlung")),
            "schwellen": {"hoch": PR.RATE_HOCH, "niedrig": PR.RATE_NIEDRIG, "satz": PR.SATZ_LANG}}


def _m115_argv(book_id, e, wer):
    from pipeline import s115_fassung as S
    f, p, st, mm = e.get("fassung"), e.get("pruefen"), e.get("stufe"), e.get("mod_modell")
    wa = e.get("werkart")
    if wa is not None:                                  # Werkart bewusst waehlen (02.12.2026)
        if wa not in S.WERKARTEN:
            raise ValueError("Werkart: " + " | ".join(S.WERKARTEN))
        argv = [PY, "-m", "pipeline.s115_fassung", book_id, "--wer", wer, "--werkart", wa]
        if f:
            argv += ["--modernisieren", "ja" if f == "modernisiert" else "nein"]
        return argv
    if st is not None or mm is not None:                # Regler Monitor 120 (28.11.2026): Stufe/Modell je Werk
        argv = [PY, "-m", "pipeline.s115_fassung", book_id, "--wer", wer]
        if st is not None:
            if st not in S.STUFEN:
                raise ValueError("Stufe: " + " | ".join(S.STUFE_NAME[x] for x in S.STUFEN))
            argv += ["--stufe", st]
        if mm is not None:
            if mm != "standard" and mm not in S.MOD_MODELLE:
                raise ValueError("Modell: standard | " + " | ".join(S.MOD_MODELLE))
            argv += ["--mod-modell", mm]
        return argv
    if f is None and p is None:
        raise ValueError("Fassung: modernisiert oder original wählen")
    if f is not None and f not in ("modernisiert", "original"):
        raise ValueError("Fassung: modernisiert oder original wählen")
    if p is not None and p not in ("neu", "aus"):
        raise ValueError("Prüfung: neu oder aus")
    argv = [PY, "-m", "pipeline.s115_fassung", book_id, "--wer", wer]
    if f:
        argv += ["--modernisieren", "ja" if f == "modernisiert" else "nein"]
    if p:
        argv += ["--pruefen", p]
    return argv


MONITOR_DATEN["115"] = _m115_daten
MONITOR_SPEICHERN["115"] = _m115_argv


# ---- 120 Modernisierung
def _m120_kap(book_id):
    """-> (b, S, kap_orig [(titel, absaetze)], ref, herkunft, fehler). Quelle wie Stage 120 (ohne LLM)."""
    from pipeline import s120_modernisierung as S
    b = bestellung.lesen(book_id)
    try:
        kap, ref, herkunft = S.original_kapitel(book_id, b)
        return b, S, kap, ref, herkunft, None
    except (FileNotFoundError, RuntimeError, ValueError) as e:
        return b, S, [], None, None, str(e)


def _m120_text(book_id, b):
    """Text-Quelle (raw.txt): s120.text_kapitel, sonst None (ePub)."""
    from pipeline import s120_modernisierung as S, s090_eingang
    if s090_eingang.eingangsart(b.roh)[0] not in bestellung.TEXT_EINGANG:
        return None
    try:
        return S.text_kapitel(book_id)
    except (FileNotFoundError, RuntimeError, ValueError):
        return None


def _m120_passt(S, a, b_):
    """Verzeichniseintrag a passt zu erkanntem Kapiteltitel b_ (wie Kapitel-Gate, ohne Nummernzwang)."""
    import difflib
    na, nb = S._norm(a), S._norm(b_)
    if not na or not nb:
        return False
    if na == nb or (len(na) >= 4 and len(nb) >= 4 and (na in nb or nb in na)):
        return True
    ka, kb = S.kapitel_schluessel(a), S.kapitel_schluessel(b_)
    if ka and kb and ka[:2] == kb[:2]:
        return True
    return difflib.SequenceMatcher(None, na, nb).ratio() >= S.TITEL_AEHNLICH


def _m120_zuordnung(S, titel, ref_voll, gruppen):
    """Zeilen je Verzeichniseintrag mit dem erkannten Kapitel in derselben Zeile (Reihenfolge erhalten):
    {art: gruppe|paar|fehlt|extra, ref, k}. Ohne Verzeichnis: nur Kapitelzeilen."""
    gset = set(gruppen or [])
    if not ref_voll:
        return [{"art": "extra", "ref": None, "k": i} for i in range(1, len(titel) + 1)]
    R = [(j, t) for j, t in enumerate(ref_voll) if t not in gset and S._norm(t)]
    n, m = len(R), len(titel)
    dp = [[0] * (m + 1) for _ in range(n + 1)]                 # laengste gemeinsame Zuordnung
    for i in range(n - 1, -1, -1):
        for k in range(m - 1, -1, -1):
            dp[i][k] = max(dp[i + 1][k], dp[i][k + 1],
                           dp[i + 1][k + 1] + 1 if _m120_passt(S, R[i][1], titel[k]) else 0)
    paare, i, k = [], 0, 0
    while i < n and k < m:
        if _m120_passt(S, R[i][1], titel[k]) and dp[i][k] == dp[i + 1][k + 1] + 1:
            paare.append(("paar", i, k)); i += 1; k += 1
        elif dp[i + 1][k] >= dp[i][k + 1]:
            paare.append(("fehlt", i, None)); i += 1
        else:
            paare.append(("extra", None, k)); k += 1
    paare += [("fehlt", x, None) for x in range(i, n)] + [("extra", None, x) for x in range(k, m)]
    zeilen, gruppe_bei = [], {}
    for j, t in enumerate(ref_voll):
        if t in gset:
            nxt = next((x for x, (jj, _t) in enumerate(R) if jj > j), n)
            gruppe_bei.setdefault(nxt, []).append(t)
    for art, i, k in paare:
        if i is not None:
            for g in gruppe_bei.pop(i, []):
                zeilen.append({"art": "gruppe", "ref": g, "k": None})
        zeilen.append({"art": art, "ref": R[i][1] if i is not None else None, "k": k + 1 if k is not None else None})
    for g in sum(gruppe_bei.values(), []):
        zeilen.append({"art": "gruppe", "ref": g, "k": None})
    return zeilen


def _m120_struktur(S, tk, kap, ref_voll, gruppen):
    """Kapitelansicht: Zuordnung, Zaehler, Positionen (zum Bearbeiten)."""
    titel = [t for t, _p in kap]
    zl = _m120_zuordnung(S, titel, ref_voll, gruppen)
    n_ref = sum(1 for z in zl if z["art"] in ("paar", "fehlt"))
    fehlt = sum(1 for z in zl if z["art"] == "fehlt")
    extra = sum(1 for z in zl if z["art"] == "extra")
    return {"zeilen": zl, "n_ref": n_ref if ref_voll else None, "n_kap": len(kap), "fehlt": fehlt,
            "extra": extra if ref_voll else 0, "passt": bool(ref_voll) and not fehlt and not extra,
            "positionen": S.positionen(tk["bloecke"], kap) if tk else None}


def _m120_neu(S, book_id, k):
    p = os.path.join(S.mod_dir(book_id), f"chapter-{k}.json")
    return S._lesen(p) if os.path.exists(p) else None


def _m120_daten(book_id):
    from pipeline import s115_fassung as F
    b, S, kap, ref, herkunft, fehler = _m120_kap(book_id)
    fassung = b.fassung or "original"
    if fassung == "modernisiert" and b.quellsprache not in F.MODERN_SPRACHEN:
        fassung = "original"
    liste, param, z_ges, w_roh, w_neu = [], None, 0, 0, 0
    for k, (t, po) in enumerate(kap, 1):
        n = _m120_neu(S, book_id, k) or {}
        pn = n.get("paragraphs") or []
        zo, zn = S._zeichen(po), S._zeichen(pn) if pn else 0
        z_ges += zo
        aus = 0
        for a, c in zip(po, pn):
            if a != S.HR and len(a) >= S.AUSREISSER_MIN_ZEICHEN and not S.AUSREISSER[0] <= len(c) / len(a) <= S.AUSREISSER[1]:
                aus += 1
        param = param or n.get("param")
        wo, wn = S._woerter(po), (S._woerter(pn) if pn else None)
        w_roh += wo
        w_neu += wn if wn is not None else wo
        liste.append({"k": k, "titel": t, "absaetze": len(po), "woerter": wo, "woerter_neu": wn,
                      "vorhanden": bool(pn), "aktuell": S.kapitel_aktuell(n, t, po),
                      "fassung": n.get("fassung"), "laenge": round(zn / zo, 2) if pn and zo else None,
                      "ausreisser": aus, "fehlend": len(n.get("fehlend") or []), "manuell": len(n.get("manuell") or [])})
    standard = S._param(b.mod_stufe, b.mod_modell, None, None)
    tk = _m120_text(book_id, b) if not fehler else None
    ref_voll = (tk or {}).get("ref_voll") or ref
    gruppen = (tk or {}).get("gruppen") or []
    struktur = _m120_struktur(S, tk, kap, ref_voll, gruppen) if kap else None
    vorschlag = None
    if tk and tk.get("vorschlag") and [t for t, _p in tk["vorschlag"]] != [t for t, _p in kap]:
        vk = tk["vorschlag"]
        vorschlag = {"kapitel": [{"titel": t, "absaetze": len(p), "woerter": S._woerter(p)} for t, p in vk],
                     "positionen": S.positionen(tk["bloecke"], vk)}
    hand = (tk or {}).get("hand")
    sk = (tk or {}).get("struktur")                     # Struktur-Schritt (16.12.2026)
    ske = (sk or {}).get("ergebnis") or {}
    struktur_ki = ({"ok": sk.get("ok"), "pruefung": sk.get("pruefung") or [], "wann": sk.get("wann"),
                    "sammelband": ske.get("sammelband"), "verzeichnis": ske.get("verzeichnis_block") is not None,
                    "durchnummeriert": bool(ske.get("durchnummerieren")),
                    "unterteile": [u.get("titel") for u in ske.get("unterteile") or []][:20],
                    "hinweise": (ske.get("hinweise") or [])[:8]} if sk else None)
    return {"fassung": fassung, "struktur_ki": struktur_ki, "fassung_aus_115": "fassung" not in b.abgeleitet, "fehler": fehler,
            "quelle_art": "text" if tk else "epub", "struktur": struktur, "vorschlag": vorschlag,
            "gruppen": gruppen, "bloecke_n": len(tk["bloecke"]) if tk else None,
            "hand": ({k: hand.get(k) for k in ("wer", "wann", "grund")} if hand else None),
            "hand_veraltet": bool((tk or {}).get("hand_veraltet")),
            "herkunft": herkunft, "referenz": ref, "kapitel": liste,
            "woerter": {"roh": w_roh, "neu": w_neu, "fertig": all(x["vorhanden"] for x in liste) if liste else False},
            "bestaetigt": S.kapitel_bestaetigt(book_id, kap) if kap else False,
            "kapitel_gate_ok": bool(kap) and (S.kapitel_bestaetigt(book_id, kap) or bool(
                ref and len(S.ohne_struktur(ref)) == len(S.ohne_struktur([t for t, _p in kap]))
                and S.titel_treffer(kap, ref) >= S.TITEL_TREFFER_MIN)),
            "titel_treffer": round(S.titel_treffer(kap, ref), 3) if ref else None,
            "param": param if isinstance(param, dict) and "staerke" in param else None,
            "standard": standard, "staerken": list(S.SYS), "kosten_usd": round(S._kosten(z_ges, standard["modell"]), 2),
            "stufe": _m120_stufe(S, F, book_id, b, fassung, len(kap)),
            "grenzen": {"laenge": S.LAENGE, "ausreisser": S.AUSREISSER, "min_zeichen": S.AUSREISSER_MIN_ZEICHEN},
            "kurz_woerter": S.KURZ_WOERTER, "fremd": _m120_fremd(book_id, b, standard["modell"]),
            "abk": _m120_abk(book_id, b, fassung)}


def _m120_stufe(S, F, book_id, b, fassung, n_kap):
    """Regler Modernisierungsstufe (28.11.2026): aktuelle Stufe, veraltete Kapitel, Probe zum Vergleich."""
    from pipeline import eu_modus
    akt = b.mod_stufe if fassung == "modernisiert" else "original"
    modell = S._param(b.mod_stufe, b.mod_modell, None, None)["modell"]
    alt = S.stufe_veraltet(book_id, n_kap, b.mod_stufe, modell) if fassung == "modernisiert" else {}
    pr = S.probe_lesen(book_id)
    probe = None
    if pr.get("stufen"):
        probe = {"k": pr.get("k"), "titel": pr.get("titel"), "original": pr.get("original") or [],
                 "stufen": {k: {"paragraphs": v.get("paragraphs") or [], "wann": v.get("wann"),
                                "kosten_usd": v.get("kosten_usd"),
                                "modell": (v.get("param") or {}).get("modell")} for k, v in pr["stufen"].items()}}
    return {"aktuell": akt, "stufen": list(F.STUFEN), "namen": F.STUFE_NAME,
            "prompt": b.quellsprache in F.MODERN_SPRACHEN, "bearbeitung": b.rechte.get("bearbeitung") is True,
            "veraltet": len(alt), "veraltet_von": sorted(set(alt.values())), "probe": probe,
            "modell": modell, "modell_gesetzt": b.mod_modell, "modelle": F.MOD_MODELLE,
            "kosten_faktor": S.KOSTEN_FAKTOR, "eu": bool(eu_modus.aktiv(book_id, b))}


def _m120_abk(book_id, b, fassung):
    """Schritt Abkuerzungen (Teil A2): ausgeschriebene Stellen, Befunde, Entscheidungen, Tabelle der Werksprache."""
    from pipeline import s120_abk as A
    from pipeline import sprechtext as st
    d = A.lesen(book_id)
    lg = b.quellsprache or "en"
    werk = (b.roh.get("abk_sprech") or {})
    werk = werk.get(lg) if isinstance(werk, dict) and lg in werk else ([] if isinstance(werk, dict) and set(werk) <= set(st.SPRACHEN) else werk)
    return {"aktiv": A.aktiv(b.roh, fassung), "abgeschaltet": b.roh.get("abk_lesetext") is False,
            "gelaufen": os.path.exists(A.pfad(book_id)), "grund": d.get("grund"), "sprache": lg,
            "stellen": d.get("stellen") or [], "befunde": d.get("befunde") or [],
            "entscheidungen": d.get("entscheidungen") or {}, "verwaist": d.get("verwaist") or [],
            "herkunft": A.zusammenfassung(d), "werk": st._abk_norm(werk),
            "standard": st._abk_norm(st.abk_eintraege_lesen(lg))}


def _m120_fremd(book_id, b, modell):
    """Schritt Fremdsprache: Zitate mit Entscheidung, Regler, Kosten je Uebertragung."""
    from pipeline import s120_fremd as F
    d = F.lesen(book_id)
    try:
        rg = F.regler(b.roh)
    except ValueError:
        rg = F.regler({})
    zs = []
    for z in d.get("zitate") or []:
        zs.append({k: z.get(k) for k in ("id", "sprache", "p", "kapitel", "entscheidung", "uebertragung", "herkunft",
                                          "angenommen", "wer", "wann", "fehler")}
                  | {"saetze": [s["text"] for s in z["stellen"]], "kosten_usd": F.kosten_schaetzen([z], modell)})
    return {"zitate": zs, "regler": rg, "verfahren": d.get("verfahren") or F.verfahren(), "vorgaben": list(F.VORGABEN),
            "sprachnamen": F.NAME, "offen": F.offen(d) if d.get("zitate") else {}}


def _m120_teil(book_id, q):
    if q.get("art") in ("bloecke", "vorschau"):
        return _m120_kapitel_teil(book_id, q)
    b, S, kap, _r, _h, fehler = _m120_kap(book_id)
    if fehler:
        raise ValueError(fehler)
    k = int(q.get("k") or 1)
    if not 1 <= k <= len(kap):
        raise ValueError(f"Kapitel {k} gibt es nicht")
    t, po = kap[k - 1]
    n = _m120_neu(S, book_id, k) or {}
    pn = n.get("paragraphs") or []
    fehl, man = set(n.get("fehlend") or []), set(n.get("manuell") or [])
    paare = []
    for i, a in enumerate(po):
        c = pn[i] if i < len(pn) else None
        q_ = round(len(c) / len(a), 2) if c is not None and a and a != S.HR else None
        paare.append({"n": i + 1, "original": a, "neu": c, "q": q_, "hr": a == S.HR,
                      "seg": _m120_segmente(a, c) if c is not None and c != a and a != S.HR else None,
                      "ausreisser": bool(q_ is not None and len(a) >= S.AUSREISSER_MIN_ZEICHEN
                                         and not S.AUSREISSER[0] <= q_ <= S.AUSREISSER[1]),
                      "gleich": c == a, "fehlend": i in fehl, "manuell": i in man})
    return {"k": k, "titel": t, "paare": paare, "fassung": n.get("fassung"),
            "woerter": {"roh": S._woerter(po), "neu": S._woerter(pn) if pn else None}}


def _m120_kapitel_teil(book_id, q):
    """art=bloecke: Absaetze des entfaserten Texts (von/bis oder suche) zum Setzen eines Kapitelanfangs.
    art=vorschau: Kapitelliste aus Positionen (JSON in q['pos']) pruefen -> Zuordnung + Zaehler, ohne Speichern."""
    import json as _j
    b = bestellung.lesen(book_id)
    tk = _m120_text(book_id, b)
    if not tk:
        raise ValueError("Kapitelgrenzen von Hand nur bei Text-Quelle (raw.txt)")
    from pipeline import s120_modernisierung as S
    bl = tk["bloecke"]
    if q.get("art") == "bloecke":
        such = (q.get("suche") or "").strip().lower()
        if such:
            idx = [i for i, x in enumerate(bl) if such in x.lower()][:80]
        else:
            von = max(0, int(q.get("von") or 0))
            bis = min(len(bl), max(von + 1, int(q.get("bis") or von + 150)), von + 400)
            idx = list(range(von, bis))
        return {"n": len(bl), "bloecke": [{"i": i, "text": " ".join(bl[i].split())[:260], "kurz": len(bl[i]) <= 120}
                                          for i in idx]}
    pos = _j.loads(q.get("pos") or "[]")
    kap = S.kap_aus_positionen(bl, pos)                        # wirft ValueError mit Laien-tauglichem Text
    st = _m120_struktur(S, tk, kap, tk.get("ref_voll"), _j.loads(q.get("gruppen") or "null") or tk["gruppen"])
    st["kapitel"] = [{"titel": t, "absaetze": len(p), "woerter": S._woerter(p)} for t, p in kap]
    return st


_TOKEN = re.compile(r"\s+|[^\s]+")


def _m120_segmente(alt, neu):
    """Wortgenauer Vergleich Rohtext -> modernisiert: [[text_neu, text_alt|None], ...] (None = unveraendert).
    Loeschungen haengen am Nachbarwort (Markierung bleibt sichtbar); nur durch Leerraum getrennte Aenderungen
    werden zu einer Passage zusammengefasst."""
    import difflib
    ta, tb = _TOKEN.findall(alt), _TOKEN.findall(neu)
    ops = [[tag, ta[i1:i2], tb[j1:j2]] for tag, i1, i2, j1, j2 in
           difflib.SequenceMatcher(None, ta, tb, autojunk=False).get_opcodes()]
    for i, o in enumerate(ops):                                 # reine Loeschung -> an Nachbarwort haengen
        if o[0] != "delete":
            continue
        nach = ops[i + 1] if i + 1 < len(ops) and ops[i + 1][0] == "equal" else None
        vor = ops[i - 1] if i > 0 and ops[i - 1][0] == "equal" else None
        if nach and any(x.strip() for x in nach[1]):
            k = next(j for j, x in enumerate(nach[1]) if x.strip()) + 1
            o[1], o[2], nach[1], nach[2] = o[1] + nach[1][:k], nach[2][:k], nach[1][k:], nach[2][k:]
        elif vor and any(x.strip() for x in vor[1]):
            k = max(j for j, x in enumerate(vor[1]) if x.strip())
            o[1], o[2], vor[1], vor[2] = vor[1][k:] + o[1], vor[2][k:], vor[1][:k], vor[2][:k]
        o[0] = "replace"
    zus = []
    for o in ops:
        if not o[1] and not o[2]:
            continue
        if o[0] == "equal" and zus and zus[-1][0] != "equal" and not "".join(o[1]).strip() and o is not ops[-1]:
            zus[-1][1] += o[1]                                  # Leerraum zwischen zwei Aenderungen
            zus[-1][2] += o[2]
            continue
        if zus and zus[-1][0] != "equal" and o[0] != "equal":
            zus[-1][1] += o[1]
            zus[-1][2] += o[2]
            continue
        if zus and zus[-1][0] == "equal" and o[0] == "equal":
            zus[-1][1] += o[1]
            zus[-1][2] += o[2]
            continue
        zus.append([o[0], list(o[1]), list(o[2])])
    out = []
    for i, (tag, a, b) in enumerate(zus):
        if tag == "equal":
            out.append(["".join(b), None])
            continue
        tb_, ta_ = "".join(b), "".join(a)
        vor = len(tb_) - len(tb_.lstrip())                      # Leerraum am Rand nicht markieren
        nach = len(tb_) - len(tb_.rstrip())
        if vor:
            out.append([tb_[:vor], None])
        out.append([tb_.strip() if tb_.strip() else tb_, ta_.strip()])
        if nach and tb_.strip():
            out.append([tb_[len(tb_) - nach:], None])
    return out


def _m120_argv(book_id, e, wer):
    import re as _re
    import json
    argv = [PY, "-m", "pipeline.s120_modernisierung", book_id, "--wer", wer]
    if e.get("quelle"):                                 # fremd geaenderte raw_modernized.txt: Fassung aus 120 uebernehmen
        grund = " ".join((e.get("grund") or "").split())
        if e["quelle"] != "neu" or not grund:
            raise ValueError("Neue Fassung uebernehmen braucht einen Grund")
        return argv + ["--quelle=neu", f"--grund={grund}"]
    if e.get("kapitel_ok"):
        argv.append("--kapitel-ok")
    kh = e.get("kapitel_hand")
    if kh is not None:                                  # Kapitelgrenzen von Hand (Kapitelansicht 28.11.2026)
        grund = " ".join((kh.get("grund") or "").split()) or "Kapitelgrenzen im Monitor 120 gesetzt"
        pos = kh.get("kapitel") or []
        if not pos:
            raise ValueError("keine Kapitel")
        b_ = bestellung.lesen(book_id)
        tk = _m120_text(book_id, b_)
        if not tk:
            raise ValueError("Kapitelgrenzen von Hand nur bei Text-Quelle (raw.txt)")
        from pipeline import s120_modernisierung as S_
        S_.kap_aus_positionen(tk["bloecke"], pos)        # vorab pruefen
        pd_ = os.path.join(config.work_dir(book_id), "_editor")
        os.makedirs(pd_, exist_ok=True)
        pf = os.path.join(pd_, "120_kapitel_hand.json")
        with open(pf, "w", encoding="utf-8") as f:
            json.dump({"kapitel": [{k: c[k] for k in ("titel", "kopf", "ab", "bis")} for c in pos],
                       "gruppen": kh.get("gruppen") or tk["gruppen"]}, f, ensure_ascii=False, indent=1)
        argv += [f"--kapitel-datei={pf}", f"--grund={grund}"]
    if e.get("kapitel_auto"):
        argv.append("--kapitel-auto")
    if e.get("struktur_neu"):
        argv.append("--struktur-neu")
    if e.get("probe") not in (None, ""):               # Stufenvergleich an einem Kapitel (28.11.2026)
        from pipeline import s120_modernisierung as S_
        argv.append(f"--probe={int(e['probe'])}")
        if e.get("probe_modell"):
            from pipeline import s115_fassung as F_
            if e["probe_modell"] not in F_.MOD_MODELLE:
                raise ValueError(f"Probe-Modell {e['probe_modell']!r}")
            argv.append(f"--modell={e['probe_modell']}")
        for st in e.get("probe_stufen") or []:
            if st not in S_.SYS:
                raise ValueError(f"Probe-Stufe {st!r}")
            argv.append(f"--probe-stufe={st}")
        return argv
    if e.get("staerke"):
        argv.append(f"--staerke={e['staerke']}")
    if e.get("temperatur") not in (None, ""):
        t = float(e["temperatur"])
        if not 0 <= t <= 1.5:
            raise ValueError("Temperatur 0-1,5")
        argv.append(f"--temperatur={t}")
    if e.get("stueck") not in (None, ""):
        argv.append(f"--stueck={int(e['stueck'])}")
    for k in e.get("kapitel") or []:
        argv.append(f"--kapitel={int(k)}")
    for s in e.get("absatz") or []:
        if not _re.fullmatch(r"\d+:\d+", s):
            raise ValueError(f"Absatz {s!r}: Form K:N")
        argv.append(f"--absatz={s}")
    for s, txt in (e.get("absatz_text") or {}).items():
        if not _re.fullmatch(r"\d+:\d+", s):
            raise ValueError(f"Absatz {s!r}: Form K:N")
        txt = " ".join((txt or "").split())
        if not txt:
            raise ValueError(f"Absatz {s}: Text leer")
        argv.append(f"--absatz-text={s}={txt}")
    ed = e.get("editor")
    if ed is not None:                                  # Text-Editor (28.11.2026): geaenderte Absaetze als Datei
        grund = " ".join((ed.get("grund") or "").split())
        if not grund:
            raise ValueError("Grund ist Pflicht (Text geändert)")
        texte = {}
        for s, txt in (ed.get("texte") or {}).items():
            if not _re.fullmatch(r"\d+:\d+", s):
                raise ValueError(f"Absatz {s!r}: Form K:N")
            txt = " ".join((txt or "").split())
            if not txt:
                raise ValueError(f"Absatz {s}: Text leer (Absätze nicht löschen)")
            texte[s] = txt
        if not texte:
            raise ValueError("Text unverändert – nichts zu speichern")
        pd_ = os.path.join(config.work_dir(book_id), "_editor")    # nicht work/120_* (kein Stage-Ergebnis)
        os.makedirs(pd_, exist_ok=True)
        pf = os.path.join(pd_, "120_absaetze.json")
        with open(pf, "w", encoding="utf-8") as f:
            json.dump(texte, f, ensure_ascii=False, indent=1)
        argv += [f"--absatz-datei={pf}", f"--grund={grund}"]
    elif (e.get("grund") or "").strip() and e.get("absatz_text"):
        argv.append(f"--grund={' '.join(e['grund'].split())}")
    if e.get("force"):
        argv.append("--force")
    from pipeline import s120_fremd as F
    ids = {z["id"] for z in F.lesen(book_id).get("zitate") or []}

    def zid(i):
        if i not in ids:
            raise ValueError(f"Zitat {i!r} unbekannt (120 neu pruefen)")
        return i
    for i, ent in (e.get("fremd") or {}).items():
        if ent not in F.ENTSCHEIDUNGEN:
            raise ValueError(f"Entscheidung {ent!r} unbekannt")
        argv.append(f"--fremd={zid(i)}={ent}")
    for i, txt in (e.get("fremd_text") or {}).items():
        txt = " ".join((txt or "").split())
        if not txt:
            raise ValueError(f"Uebertragung {i}: leer")
        argv.append(f"--fremd-text={zid(i)}={txt}")
    for i in e.get("fremd_annehmen") or []:
        argv.append(f"--fremd-annehmen={i if i == 'alle' else zid(i)}")
    for i in e.get("fremd_neu") or []:
        argv.append(f"--fremd-neu={zid(i)}")
    r = e.get("fremd_regler") or {}
    if r.get("schwelle") not in (None, ""):
        x = float(r["schwelle"])
        if not 0 < x < 1:
            raise ValueError("Schwelle 0–1")
        argv.append(f"--fremd-schwelle={x:g}")
    if r.get("min_woerter") not in (None, ""):
        argv.append(f"--fremd-min={max(1, int(r['min_woerter']))}")
    if r.get("vorgabe"):
        if r["vorgabe"] not in F.VORGABEN:
            raise ValueError("Vorgabe unbekannt")
        argv.append(f"--fremd-vorgabe={r['vorgabe']}")
    from pipeline import s120_abk as A
    da = A.lesen(book_id)
    abk_ids = {x["id"] for x in (da.get("stellen") or []) + (da.get("befunde") or [])} | set(da.get("entscheidungen") or {})
    for i, w in (e.get("abk") or {}).items():
        if i not in abk_ids:
            raise ValueError(f"Abkuerzungs-Stelle {i!r} unbekannt (120 neu pruefen)")
        argv.append(f"--abk={i}={' '.join((w or '').split())}")
    for x in e.get("abk_werk") or []:
        if not _re.fullmatch(r"[a-z]{2}:[^=]+=.*", x or ""):
            raise ValueError(f"Werktabelle {x!r}: Form LG:ABK=WORT")
        argv.append(f"--abk-werk={x}")
    if e.get("abk_lesetext") in ("an", "aus"):
        argv.append(f"--abk-lesetext={e['abk_lesetext']}")
    return argv


MONITOR_DATEN["120"] = _m120_daten
MONITOR_SPEICHERN["120"] = _m120_argv
MONITOR_TEIL["120"] = _m120_teil


# ---- 150 ePub-Import
def _m150_epub(book_id):
    from pipeline import s150_epub_import as E
    b = bestellung.lesen(book_id)
    ordner = bestellung.werkordner(book_id)
    return b, E, ordner, E.epub_finden(ordner, b.roh)


def _rel(p):
    return os.path.relpath(p, BASE).replace(os.sep, "/") if p else None


def _m150_daten(book_id):
    import json as _j
    b, E, ordner, ep = _m150_epub(book_id)
    bp = os.path.join(ordner, "work", "ingest_bericht.json")
    ber = {}
    if os.path.exists(bp):
        with open(bp, encoding="utf-8") as f:
            ber = _j.load(f)
    opt = dict(E.OPT_STANDARD, **(b.roh.get("epub_import") or {}))
    zwang = opt.get("seiten") or {}
    seiten = []
    for art, liste in (("inhalt", ber.get("inhalt")), ("notizen", ber.get("notizseiten")), ("weg", ber.get("entfernt"))):
        for x in liste or []:
            seiten.append({"datei": x["datei"], "art": art, "grund": x.get("grund"), "zeichen": x.get("zeichen"),
                           "zwang": zwang.get(x["datei"]) or zwang.get(os.path.basename(x["datei"]))})
    if ep:                                            # Spine-Reihenfolge aus der Quelle
        try:
            z, opf_path = E.oeffnen(ep)
            opf = E.opf_lesen(z, opf_path)
            ordnung = [opf["items"][i]["href"] for i in opf["spine"] if i in opf["items"]]
            seiten.sort(key=lambda x: ordnung.index(x["datei"]) if x["datei"] in ordnung else 9999)
        except Exception:
            pass
    um = ber.get("umfang") or b.roh.get("umfang") or {}
    cov = os.path.join(ordner, b.roh.get("cover")) if b.roh.get("cover") else None
    kt = b.roh.get("klappentext") or {}
    vorschlag = None
    if not ep and ber.get("datei"):                   # Altwerke: Quelle liegt noch im Eingangsordner
        v = os.path.join(BASE, "_epub_import", ber["datei"])
        vorschlag = _rel(v) if os.path.exists(v) else None
    return {"datei": ber.get("datei"), "zeit": ber.get("zeit"), "epub": _rel(ep), "epub_vorschlag": vorschlag,
            "bericht": bool(ber),
            "titel": ber.get("titel") or b.roh.get("titel_original") or "", "titel_kandidaten": ber.get("titel_kandidaten") or [],
            "autor": ber.get("autor") or "", "sprache": b.quellsprache, "opf_sprache": ber.get("opf_sprache", ber.get("sprache")),
            "sprachliste": list(bestellung.sprachliste()), "seiten": seiten, "kapitel": ber.get("kapitel") or [],
            "umfang": um, "warnungen": ber.get("warnungen") or [], "opt": {k: opt.get(k) for k in ("bilder", "fussnoten", "cover")},
            "cover": _rel(cov) if cov and os.path.exists(cov) else None, "cover_info": ber.get("cover") or {},
            "klappentext": kt if isinstance(kt, dict) else {}, "mandant_art": b.mandant_art,
            "grenzen": {"zeichen": E.MIN_ZEICHEN, "inhaltsanteil": E.MIN_INHALTSANTEIL}}


def _m150_teil(book_id, q):
    b, E, ordner, ep = _m150_epub(book_id)
    if not ep:
        v = _m150_daten(book_id).get("epub_vorschlag")
        ep = os.path.join(BASE, v) if v else None
    if not ep:
        raise ValueError("Quell-ePub nicht im Werkordner (quelle/)")
    z, opf_path = E.oeffnen(ep)
    opf = E.opf_lesen(z, opf_path)
    d = q.get("datei") or ""
    it = next((i for i in opf["items"].values() if i.get("href") == d), None)
    if not it:
        raise ValueError(f"Seite {d!r} nicht im ePub")
    s = z.read(it["path"]).decode("utf-8", "ignore")
    body = s[s.find("<body"):] if "<body" in s else s
    import re as _re
    body = _re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", body, flags=_re.S)
    body = _re.sub(r"</(p|h\d|div|li|section)>", "\n", body)
    t = "\n".join(" ".join(x.split()) for x in _re.sub(r"<[^>]+>", " ", body).split("\n") if x.strip())
    import html as _h
    t = _h.unescape(t)
    return {"datei": d, "zeichen": len(t), "text": t[:4000]}


def _m150_argv(book_id, e, wer):
    b, E, ordner, ep = _m150_epub(book_id)
    argv = [PY, "-m", "pipeline.s150_epub_import", book_id, "--wer", wer]
    for k in ("titel", "autor"):
        v = " ".join((e.get(k) or "").split())
        if v:
            argv.append(f"--{k}={v}")
    if e.get("sprache"):
        if e["sprache"] not in bestellung.sprachliste():
            raise ValueError(f"Sprache {e['sprache']!r} nicht in der Sprachliste")
        argv.append(f"--sprache={e['sprache']}")
    bekannt = {x["datei"] for x in _m150_daten(book_id)["seiten"]}
    for art in ("behalten", "entfernen"):
        for d in e.get(art) or []:
            if d not in bekannt:
                raise ValueError(f"Seite {d!r} unbekannt")
            argv.append(f"--{art}={d}")
    for k in ("bilder", "fussnoten"):
        if e.get(k) in ("ja", "nein"):
            argv.append(f"--{k}={e[k]}")
    if e.get("cover") in ("epub", "neu"):
        argv.append(f"--cover={e['cover']}")
    if e.get("force"):
        argv.append("--force")
    if e.get("epub"):
        q = os.path.normpath(os.path.join(BASE, e["epub"]))
        if not q.startswith(BASE) or not q.lower().endswith(".epub") or not os.path.isfile(q):
            raise ValueError(f"ePub {e['epub']!r} nicht gefunden")
        argv.append(f"--epub={q}")
        ep = q
    if len(argv) > 6 and not ep:
        raise ValueError("Quell-ePub fehlt im Werkordner (quelle/) – Regler brauchen die Quelldatei")
    return argv


MONITOR_DATEN["150"] = _m150_daten
MONITOR_SPEICHERN["150"] = _m150_argv
MONITOR_TEIL["150"] = _m150_teil


# ---- 190 Eingangsvertrag (keine Regler: Vertragsliste als Trockenlauf)
def _m190_daten(book_id):
    import contextlib as _c, io as _io
    from pipeline import s190_vertrag as V
    with _c.redirect_stdout(_io.StringIO()):
        g = V.run(book_id, trocken=True)
    return {"ergebnis": (g.ergebnis or {}).get("ergebnis"), "ruecksprung": (g.ergebnis or {}).get("ruecksprung"),
            "pruefungen": [{"name": p["name"], "ok": bool(p["ok"]), "text": p["text"], "art": p["bei_fehler"],
                            "wert": p["wert"] if isinstance(p["wert"], (int, float, str, bool, type(None))) else str(p["wert"]),
                            "ruecksprung": p["ruecksprung"]} for p in g.pruefungen],
            "metriken": {k: g.metriken.get(k) for k in ("quelle", "fassung", "zielsprachen", "mandant", "kapitel",
                                                         "woerter", "zeichen") if k in g.metriken},
            "max": V.TEXT_MAX, "stellen": _m190_stellen(book_id, V)}


def _m190_stellen(book_id, V):
    """12.12.2026: abweichende Stellen raw_modernized.txt <-> Kapitel im Wortlaut (fuer die Mensch-Entscheidung)."""
    rp = os.path.join(config.book_dir(book_id), "raw_modernized.txt")
    if not os.path.exists(rp):
        return []
    with open(rp, encoding="utf-8") as f:
        marken = V.marken_lesen(f.read())[2]
    return V.stellen(marken, V.checkpoints(book_id)[0])


MONITOR_DATEN["190"] = _m190_daten


# ---- 195 Teilung
HOER_ZPH = 55_000   # Zeichen je Hoerstunde (Schaetzung)


def _m195_grenze(book_id, roh=None):
    import json as _j
    from pipeline import s195_teilung as T
    p = os.path.join(config.work_dir(book_id), "195_teilung.json")
    alt = {}
    if os.path.exists(p):
        with open(p, encoding="utf-8") as f:
            alt = _j.load(f)
    return alt, alt.get("grenze") or T.GRENZE


def _m195_daten(book_id):
    from pipeline import s195_teilung as T
    roh = bestellung.lesen(book_id).roh
    alt, grenze = _m195_grenze(book_id)
    kap = T.kapitel(book_id)
    aktuell = bool(alt) and alt.get("quelle_hash") == T._quelle_hash(book_id)
    if aktuell:
        teile, herkunft = alt.get("teile") or [], alt.get("herkunft")
    elif kap:
        starts, herkunft = T.vorschlag(kap, grenze, alt.get("teile_soll") if aktuell else None)
        teile = T._teile_liste(book_id, kap, starts or [0], {int(k): v for k, v in (alt.get("namen") or {}).items()})
    else:
        teile, herkunft = [], None
    geteilt = []
    for sl in roh.get("geteilt_in") or []:
        try:
            z = status.zustand(sl, "190")
        except Exception:
            z = "fehlt"
        geteilt.append({"slug": sl, "zustand_190": z})
    return {"grenze": grenze, "standard": T.GRENZE, "zph": HOER_ZPH,
            "zeichen": sum(z for _n, _t, z, _s in kap),
            "kapitel": [{"n": n, "titel": t, "zeichen": z, "gliederung": s} for n, t, z, s in kap],
            "teile": teile, "herkunft": herkunft, "aktuell": aktuell,
            "vorhanden": bool(alt), "entscheidung": alt.get("entscheidung") if aktuell else None,
            "wer": alt.get("wer") if aktuell else None, "wann": alt.get("wann") if aktuell else None,
            "teile_soll": alt.get("teile_soll") if aktuell else None, "geteilt_in": geteilt}


def _m195_teil(book_id, q):
    """Vorschlag fuer Grenze/Teilezahl berechnen, ohne zu schreiben -> Schnitte (Kapitelnummern)."""
    from pipeline import s195_teilung as T
    def z(k):
        v = (q.get(k) or [""])[0] if isinstance(q.get(k), list) else q.get(k)
        return int(v) if str(v or "").strip().isdigit() else None
    _alt, g0 = _m195_grenze(book_id)
    grenze, teile = z("grenze") or g0, z("teile")
    if grenze < 10_000:
        raise ValueError("Grenze mindestens 10.000 Zeichen")
    kap = T.kapitel(book_id)
    if not kap:
        raise ValueError("keine Kapitel (190/120 fehlt)")
    starts, herkunft = T.vorschlag(kap, grenze, teile)
    if not starts:
        raise ValueError(f"{teile} Teile bei {len(kap)} Kapiteln nicht moeglich")
    return {"schnitte": [kap[s][0] for s in starts if s > 0], "herkunft": herkunft}


def _m195_argv(book_id, e, wer):
    from pipeline import s195_teilung as T
    a = [PY, "-m", "pipeline.s195_teilung", book_id, "--wer", wer]
    n = len(T.kapitel(book_id))
    if e.get("grenze") not in (None, ""):
        g = int(e["grenze"])
        if g < 10_000:
            raise ValueError("Grenze mindestens 10.000 Zeichen")
        a.append(f"--grenze={g}")
    if e.get("schnitte") is not None:
        s = sorted({int(x) for x in e["schnitte"]})
        if any(x < 2 or x > n for x in s):
            raise ValueError(f"Schnitte nur an Kapitel 2…{n}")
        if not s and e.get("entscheidung") == "annehmen":
            raise ValueError("Annehmen ohne Schnitt: 1 Teil = keine Teilung (Ablehnen)")
        a.append(f"--schnitte={','.join(map(str, s))}" if s else "--teile=1")
    elif e.get("teile") not in (None, ""):
        a.append(f"--teile={int(e['teile'])}")
    for k, v in (e.get("namen") or {}).items():
        v = " ".join(str(v).split())
        if v:
            a.append(f"--name={int(k)}={v}")
    ent = e.get("entscheidung")
    if ent == "annehmen":
        a.append("--annehmen")
    elif ent == "ablehnen":
        a.append("--ablehnen")
    elif ent:
        raise ValueError(f"Entscheidung {ent!r}")
    return a


MONITOR_DATEN["195"] = _m195_daten
MONITOR_SPEICHERN["195"] = _m195_argv
MONITOR_TEIL["195"] = _m195_teil


# ---- 200 Tagging (Steckbrief GATE_MONITORE 200: Knotentext nicht editierbar, nur teilen/zusammen/Typ/Neu-Taggen)
def _m200_lesen(book_id, name):
    import json as _j
    p = os.path.join(config.work_dir(book_id), name)
    if not os.path.exists(p):
        return None
    with open(p, encoding="utf-8") as f:
        return _j.load(f)


def _m200_kap(book_id):
    """Kapitel aus raw_modernized.txt wie Stage 200 -> [(titel, text)]."""
    from pipeline import s190_vertrag
    p = os.path.join(config.book_dir(book_id), "raw_modernized.txt")
    if not os.path.exists(p):
        raise FileNotFoundError("raw_modernized.txt fehlt (120 nicht gelaufen)")
    with open(p, encoding="utf-8") as f:
        _t, _a, kap = s190_vertrag.marken_lesen(f.read())
    return [(t, k.strip()) for t, k in kap]


def _m200_daten(book_id):
    from pipeline import s200_tagging as T
    b = bestellung.lesen(book_id)
    src = b.quellsprache or config.SOURCE_LANGUAGE
    pr = _m200_lesen(book_id, "200_pruefung.json") or {}
    tg = _m200_lesen(book_id, "200_tagging.json") or {}
    standard = config.MODELS.get("tagger")
    modell = ((tg.get("meta") or {}).get("tagging") or {}).get("modell") or standard
    kap = _m200_kap(book_id)
    pk = {k["kapitel"]: k for k in pr.get("kapitel") or []}
    liste = []
    for n, (t, txt) in enumerate(kap, 1):
        k = pk.get(n) or {}
        liste.append({"n": n, "titel": t, "zeichen": len(txt), "treue": k.get("treue"), "herkunft": k.get("herkunft"),
                      "knoten": k.get("knoten"), "abweichungen": k.get("abweichungen") or [],
                      "kosten": round(T.kosten_schaetzen(len(txt), modell), 4)})
    werk_abk = sorted(str(a) for a in b.roh.get("abkuerzungen") or [])
    korr = T.korrekturen_lesen(book_id)
    return {"sprache": src, "vorhanden": bool(pr), "kapitel": liste,
            "mehrsatz": pr.get("mehrsatz") or [], "ueberlang": pr.get("ueberlang") or [],
            "korrekturen": korr, "verworfen": pr.get("korrekturen_verworfen") or [],
            "abk_werk": werk_abk,
            "abk_sprache": sorted(set(T.abk_liste(book_id, b, src)) - {a.lower().rstrip(".") for a in werk_abk}),
            "modell": modell, "standard_modell": standard,
            "modelle": [m for m in getattr(config, "PREISE", {}) if m.startswith("deepseek")],
            "typen": [t for t in config.TAG_TYPES if t != "h"], "treue_min": T.TREUE_MIN, "lang_max": T.LANG_MAX,
            "kosten_alle": round(sum(k["kosten"] for k in liste), 4)}


def _m200_segmente(text, marken):
    """text + markierte Zeichenspannen -> [{t, aus}]; Spannen mit nur Leer-/Satzzeichen dazwischen zusammengefasst."""
    import re as _re
    zus = []
    for a, e in marken:
        if zus and not _re.search(r"\w", text[zus[-1][1]:a]):
            zus[-1][1] = e
        else:
            zus.append([a, e])
    out, pos = [], 0
    for a, e in zus:
        if a > pos:
            out.append({"t": text[pos:a], "aus": False})
        out.append({"t": text[a:e], "aus": True})
        pos = e
    if pos < len(text):
        out.append({"t": text[pos:], "aus": False})
    return out


def _m200_teil(book_id, q):
    """Kapitel k: Original | Knoten, Wortabweichungen (wie Treue in Stage 200) markiert."""
    import difflib
    from pipeline import s200_tagging as T
    v = q.get("k")
    k = int((v[0] if isinstance(v, list) else v) or 1)
    kap = _m200_kap(book_id)
    if not 1 <= k <= len(kap):
        raise ValueError(f"Kapitel {k} gibt es nicht")
    titel, txt = kap[k - 1]
    src = bestellung.lesen(book_id).quellsprache or config.SOURCE_LANGUAGE
    tg = _m200_lesen(book_id, "200_tagging.json") or {}
    pre = f"c{k:0{config.CHAPTER_DIGITS}d}_"
    knoten = [(tid, e) for tid, e in (tg.get("content") or {}).items() if tid.startswith(pre)]

    def tok(s):
        s2 = (s or "").replace(config.VERS_MARKE, " " * len(config.VERS_MARKE))
        for m in T._W.finditer(s2):
            w = m.group().lower().replace("’", "'").strip("'")
            if w:
                yield m.start(), m.end(), w
    ta = list(tok(txt))
    tb = [(i, a, e, w) for i, (_tid, n) in enumerate(knoten) if n.get("type") != "h" for a, e, w in tok(n.get(src))]
    sm = difflib.SequenceMatcher(None, [x[2] for x in ta], [x[3] for x in tb], autojunk=False)
    aus_a, aus_b = set(), set()
    for op, i1, i2, j1, j2 in sm.get_opcodes():
        if op != "equal":
            aus_a.update(range(i1, i2))
            aus_b.update(range(j1, j2))
    mb = {}
    for j in sorted(aus_b):
        i, a, e, _w = tb[j]
        mb.setdefault(i, []).append((a, e))
    mehr = {m["id"]: m for m in ((_m200_lesen(book_id, "200_pruefung.json") or {}).get("mehrsatz") or [])}
    return {"k": k, "titel": titel,
            "original": _m200_segmente(txt, [ta[i][:2] for i in sorted(aus_a)]),
            "fehlend": len(aus_a), "zusaetzlich": len(aus_b),
            "knoten": [{"id": tid, "typ": n.get("type"), "text": n.get(src) or "",
                        "seg": _m200_segmente(n.get(src) or "", mb.get(i, [])), "aus": i in mb,
                        "mehrsatz": tid in mehr, "vorschlag": (mehr.get(tid) or {}).get("vorschlag")}
                       for i, (tid, n) in enumerate(knoten)]}


def _m200_argv(book_id, e, wer):
    import re as _re
    a = [PY, "-m", "pipeline.s200_tagging", book_id, "--wer", wer]
    ID = _re.compile(r"c\d+_\d+_[a-z]+")
    n_kap = len(_m200_kap(book_id))
    if e.get("modell"):
        if e["modell"] not in getattr(config, "PREISE", {}):
            raise ValueError(f"Modell {e['modell']!r} unbekannt")
        a.append(f"--modell={e['modell']}")
    kap = e.get("kapitel") or []
    if "alle" in [str(x) for x in kap]:
        a.append("--kapitel=alle")
    else:
        for k in sorted({int(x) for x in kap}):
            if not 1 <= k <= n_kap:
                raise ValueError(f"Kapitel {k} gibt es nicht")
            a.append(f"--kapitel={k}")
    ids = []
    for i, stelle in e.get("teilen") or []:
        if not ID.fullmatch(i) or not str(stelle).strip():
            raise ValueError(f"Teilen {i!r}: Knoten-ID und Stelle noetig")
        ids.append(i)
        a.append(f"--teilen={i}@{stelle}")
    for i in e.get("zusammen") or []:
        if not ID.fullmatch(i):
            raise ValueError(f"Zusammenfuehren {i!r}: Knoten-ID")
        ids.append(i)
        a.append(f"--zusammen={i}")
    for i, t in (e.get("typ") or {}).items():
        if not ID.fullmatch(i) or t not in config.TAG_TYPES or t == "h":
            raise ValueError(f"Typ {i!r}={t!r} ungueltig")
        ids.append(i)
        a.append(f"--typ={i}={t}")
    if len(ids) != len(set(ids)):
        raise ValueError("je Knoten nur eine Korrektur pro Lauf")
    for art in ("abk", "abk_weg"):
        for w in e.get(art) or []:
            w = str(w).strip().rstrip(".")
            if not w or " " in w:
                raise ValueError(f"Abkuerzung {w!r}: ein Wort ohne Punkt")
            a.append(f"--{art.replace('_', '-')}={w}")
    if e.get("lang") not in (None, ""):
        n = int(e["lang"])
        if n < 50:
            raise ValueError("Grenze ueberlang mindestens 50 Zeichen")
        a.append(f"--lang={n}")
    if e.get("trocken"):
        a.append("--trocken")
    return a


MONITOR_DATEN["200"] = _m200_daten
MONITOR_SPEICHERN["200"] = _m200_argv
MONITOR_TEIL["200"] = _m200_teil


# ---- 210 Profil (Steckbrief GATE_MONITORE 210)
def _m210_text(book_id):
    from pipeline import s210_profil as P
    tg = _m200_lesen(book_id, "200_tagging.json")
    if not tg:
        raise FileNotFoundError("200_tagging.json fehlt (200 nicht gelaufen)")
    src = bestellung.lesen(book_id).quellsprache or config.SOURCE_LANGUAGE
    return P._collect_source_text(tg, src)


def _m210_daten(book_id):
    from pipeline import s210_profil as P
    b = bestellung.lesen(book_id)
    src = b.quellsprache or config.SOURCE_LANGUAGE
    ziele = [z for z in (b.zielsprachen or []) if z != src]
    d = _m200_lesen(book_id, "210_profil.json") or {}
    prof = (d.get("meta") or {}).get("profile") or {}
    info = (d.get("meta") or {}).get("profil_info") or {}
    pr = _m200_lesen(book_id, "210_pruefung.json") or {}
    roh = b.roh
    text = _m210_text(book_id)
    reihe, teil = roh.get("reihe"), int(roh.get("teil") or 0)
    rp = (P.reihe_lesen(reihe) or {}) if reihe else {}
    grenzen = {**P.GRENZEN, **{k: int(v) for k, v in (roh.get("profil_grenzen") or {}).items()}}
    ff, gf = roh.get("figuren_fest") or {}, roh.get("glossar_fest") or {}

    def herkunft(name, fest, bereich):
        return "fest" if fest.get(name) else "reihe" if name in (rp.get(bereich) or {}) and teil >= 2 else "llm"
    figuren = [{"name": n, "werte": v if isinstance(v, dict) else {}, "treffer": P.figur_treffer(n, text),
                "herkunft": herkunft(n, ff, "characters")} for n, v in (prof.get("characters") or {}).items()]
    glossar = [{"begriff": k, "werte": v if isinstance(v, dict) else {}, "herkunft": herkunft(k, gf, "glossary"),
                "luecke": not isinstance(v, dict) or any(not (v.get(z) or "").strip() for z in ziele)}
               for k, v in (prof.get("glossary") or {}).items()]
    modell = info.get("modell") or config.MODELS.get("profiler")
    return {"sprache": src, "ziele": ziele, "vorhanden": bool(prof), "herkunft_profil": info.get("herkunft"),
            "modell": modell, "standard_modell": config.MODELS.get("profiler"),
            "modelle": [m for m in getattr(config, "PREISE", {}) if m.startswith(("deepseek", "gemini")) and "tts" not in m and "image" not in m],
            "zeichen": len(text), "kosten_neu": round(P.kosten_schaetzen(len(text), modell), 3),
            "style": prof.get("style") or {}, "voice_note_fest": roh.get("voice_note_fest"),
            "figuren": figuren, "figur_min": P.FIGUR_MIN, "glossar": glossar,
            "untranslated": prof.get("untranslated") or {}, "idioms": prof.get("idioms") or {},
            "untranslated_herkunft": {k: herkunft(k, roh.get("unuebersetzt_fest") or {}, "untranslated")
                                      for k in (prof.get("untranslated") or {})},
            "grenzen": grenzen, "standard_grenzen": P.GRENZEN,
            "anzahl": {k: len(prof.get(k) or {}) for k in P.GRENZEN}, "voll": pr.get("voll") or {},
            "fest_entfernt": {"figuren": [k for k, v in ff.items() if v is None],
                              "glossar": [k for k, v in gf.items() if v is None],
                              "unuebersetzt": [k for k, v in (roh.get("unuebersetzt_fest") or {}).items() if v is None]},
            "reihe": reihe, "teil": teil, "reihe_erbe": roh.get("reihe_erbe", True) is not False,
            "varianten": pr.get("varianten") or [], "neue_figuren": pr.get("neue_figuren") or [],
            "hoerspiel": bool(b.produkte_fuer(inhalt="hoerspiel"))}


def _m210_teil(book_id, q):
    from pipeline import s210_profil as P
    v = q.get("name")
    name = (v[0] if isinstance(v, list) else v) or ""
    if not name.strip():
        raise ValueError("Name fehlt")
    text = _m210_text(book_id)
    return {"name": name, "treffer": P.figur_treffer(name, text), "stellen": P.fundstellen(name, text, n=12)}


def _m210_argv(book_id, e, wer):
    from pipeline import s210_profil as P
    a = [PY, "-m", "pipeline.s210_profil", book_id, "--wer", wer]

    def sauber(x, was):
        x = " ".join(str(x or "").split())
        if not x:
            raise ValueError(f"{was} leer")
        return x
    if e.get("modell"):
        if e["modell"] not in getattr(config, "PREISE", {}):
            raise ValueError(f"Modell {e['modell']!r} unbekannt")
        a.append(f"--modell={e['modell']}")
    for art, opt in (("figur", "--figur"), ("glossar", "--glossar")):
        for name, felder in (e.get(art) or {}).items():
            name = sauber(name, "Name")
            if ":" in name:
                raise ValueError(f"{name!r}: Doppelpunkt im Namen nicht moeglich")
            for f, w in (felder or {}).items():
                if not __import__("re").fullmatch(r"[A-Za-z_][\w-]*", f):
                    raise ValueError(f"Feld {f!r} ungueltig")
                a.append(f"{opt}={name}:{f}={sauber(w, name + ' ' + f)}")
    for art, opt in (("figur_weg", "--figur-weg"), ("glossar_weg", "--glossar-weg"),
                     ("unuebersetzt_weg", "--unuebersetzt-weg")):
        for name in e.get(art) or []:
            a.append(f"{opt}={sauber(name, 'Name')}")
    if e.get("voice_note") is not None:
        a.append(f"--voice-note={' '.join(str(e['voice_note']).split())}")
    for k, n in (e.get("grenze") or {}).items():
        if k not in P.GRENZEN or not 5 <= int(n) <= 500:
            raise ValueError(f"Grenze {k}={n}: Bereich {list(P.GRENZEN)}, 5–500")
        a.append(f"--grenze={k}={int(n)}")
    if e.get("reihe") == "mit":
        a.append("--mit-reihe")
    elif e.get("reihe") == "ohne":
        a.append("--ohne-reihe")
    if e.get("neu"):
        a.append("--neu")
    if e.get("trocken"):
        a.append("--trocken")
    return a


MONITOR_DATEN["210"] = _m210_daten
MONITOR_SPEICHERN["210"] = _m210_argv
MONITOR_TEIL["210"] = _m210_teil


# ---- 310 Uebersetzung (Steckbrief GATE_MONITORE 310: nur Befundliste je Zielsprache)
def _m310_daten(book_id):
    from pipeline import s310_uebersetzung as P
    b = bestellung.lesen(book_id)
    roh = b.roh
    src = b.quellsprache or config.SOURCE_LANGUAGE
    ziele = [z for z in (b.zielsprachen or []) if z != src]
    vu = _m200_lesen(book_id, "300_voruebersetzung.json") or {}
    kap = P.saetze(vu, src) if vu else {}
    ids = [t for l in kap.values() for t, _q, _y in l]
    zeichen = sum(len(q) for l in kap.values() for _t, q, _y in l)
    ue = (_m200_lesen(book_id, "310_uebersetzung.json") or {})
    inh = ue.get("content") or {}
    meta = ue.get("meta") or {}
    pr = _m200_lesen(book_id, "310_pruefung.json") or {}
    korr = P.korrekturen_lesen(book_id)
    standard = config.MODELS.get("translator")
    modell = roh.get("uebersetzung_modell") or (meta.get("uebersetzung") or {}).get("modell") or standard
    laenge = list(roh.get("uebersetzung_laenge") or P.LAENGE)
    batch = int(roh.get("uebersetzung_batch") or getattr(config, "TRANSLATE_BATCH_SIZE", P.BATCH))
    n = max(1, len(ids))
    arten = ("sprache", "kopie", "verschmelzung", "schema", "laenge", "glossar")
    fass = {f.get("sprache"): f for f in roh.get("fassungen") or [] if isinstance(f, dict)}
    ohne = ((vu.get("meta") or {}).get("voruebersetzung") or {}).get("ohne_anker") or {}
    sprachen = {}
    for lg in ziele:
        bf = [dict(x, kapitel=x["id"].split("_")[0], arten=sorted({y.split(":")[0] for y in x.get("befund") or []}))
              for x in pr.get(lg) or []]
        zaehl = {a: sum(1 for x in bf if a in x["arten"]) for a in arten}
        fehlt = [t for t in ids if not ((inh.get(t) or {}).get(lg) or "").strip()]
        pruef = []
        for a in arten:
            if a == "laenge":
                pruef.append({"art": a, "wert": zaehl[a], "anteil": round(zaehl[a] / n, 4), "schwelle": f"≤ {P.AUSREISSER_MAX:.0%}",
                              "ok": zaehl[a] / n <= P.AUSREISSER_MAX})
            elif a == "glossar":
                q = 1 - zaehl[a] / n
                pruef.append({"art": a, "wert": zaehl[a], "anteil": round(q, 4), "schwelle": f"≥ {P.GLOSSAR_MIN:.0%} eingehalten",
                              "ok": q >= P.GLOSSAR_MIN, "ruecksprung": "210"})
            else:
                pruef.append({"art": a, "wert": zaehl[a], "schwelle": "0", "ok": zaehl[a] == 0})
        k = korr.get(lg) or {}
        sprachen[lg] = {"befunde": bf, "pruef": pruef, "abdeckung": round(1 - len(fehlt) / n, 4) if ids else None, "luecken": fehlt[:50],
                        "n_luecken": len(fehlt), "titel": (fass.get(lg) or {}).get("titel"),
                        "titel_pruefen": bool((fass.get(lg) or {}).get("titel_pruefen")),
                        "ohne_anker": len(ohne.get(lg) or []),
                        "manuell": sum(1 for v in k.values() if v.get("text")),
                        "angenommen": sum(1 for v in k.values() if v.get("angenommen"))}
    return {"sprache": src, "ziele": ziele, "vorhanden": bool(inh), "vu_fehlt": not vu, "saetze": len(ids), "kapitel": sorted(kap),
            "zeichen": zeichen, "titel_original": roh.get("titel_original"), "sprachen": sprachen,
            "modell": modell, "standard_modell": standard,
            "modelle": [m for m in getattr(config, "PREISE", {}) if m.startswith("deepseek")],
            "batch": batch, "standard_batch": P.BATCH, "laenge": laenge, "standard_laenge": list(P.LAENGE),
            "anker": roh.get("uebersetzung_anker", True) is not False,
            "kosten_neu": round(P.kosten_schaetzen(zeichen, modell, len(ziele)), 3),
            "kosten_satz": round(P.kosten_schaetzen(zeichen / n, modell) + 0.0005, 4),
            "spuren": int(roh.get("uebersetzung_spuren") or getattr(config, "SPUREN_310", P.SPUREN)),
            "standard_spuren": int(getattr(config, "SPUREN_310", P.SPUREN)),
            "erwartung": P.erwartung(book_id) if vu else None}


def _m310_argv(book_id, e, wer):
    import re as _re
    from pipeline import s310_uebersetzung as P
    a = [PY, "-m", "pipeline.s310_uebersetzung", book_id, "--wer", wer]
    b = bestellung.lesen(book_id)
    src = b.quellsprache or config.SOURCE_LANGUAGE
    ziele = [z for z in (b.zielsprachen or []) if z != src]
    ID = _re.compile(r"c\d+_\d+_[a-z]+")
    lg = e.get("lang")
    satz = {k: str(v).strip() for k, v in (e.get("satz_text") or {}).items()}
    neu, ann = list(e.get("satz") or []), list(e.get("annehmen") or [])
    if satz or neu or ann:
        if lg not in ziele:
            raise ValueError(f"Zielsprache {lg!r} nicht bestellt {ziele}")
        alle = satz.keys() | set(neu) | set(ann)
        if len(alle) != len(satz) + len(neu) + len(ann):
            raise ValueError("je Satz nur eine Aktion pro Lauf")
        for i in alle:
            if not ID.fullmatch(i):
                raise ValueError(f"Satz-ID {i!r} ungueltig")
        a.append(f"--lang={lg}")
        for i, t in satz.items():
            if not t:
                raise ValueError(f"{i}: Text leer")
            a.append(f"--satz-text={i}={t}")
        a += [f"--satz={i}" for i in neu] + [f"--annehmen={i}" for i in ann]
    if e.get("modell"):
        if e["modell"] not in getattr(config, "PREISE", {}):
            raise ValueError(f"Modell {e['modell']!r} unbekannt")
        a.append(f"--modell={e['modell']}")
    if e.get("batch") not in (None, ""):
        n = int(e["batch"])
        if not 1 <= n <= 100:
            raise ValueError("Batch 1–100 Saetze")
        a.append(f"--batch={n}")
    if e.get("laenge"):
        lo, hi = (float(x) for x in e["laenge"])
        if not 0.1 <= lo < 1 < hi <= 5:
            raise ValueError("Laengengrenze: unten 0,1–1, oben 1–5")
        a.append(f"--laenge={lo}-{hi}")
    if e.get("anker") in ("an", "aus"):
        a.append(f"--anker={e['anker']}")
    if e.get("spuren") not in (None, ""):
        n = int(e["spuren"])
        if not 1 <= n <= 64:
            raise ValueError("Spuren 1–64")
        a.append(f"--spuren={n}")
    if e.get("alle"):
        a.append("--kapitel=alle")
    if e.get("trocken"):
        a.append("--trocken")
    return a


MONITOR_DATEN["310"] = _m310_daten
MONITOR_SPEICHERN["310"] = _m310_argv


# ---- 330 Rueckuebersetzung (Steckbrief GATE_MONITORE 330: nur Befundliste; Regler Schwelle/Flag-Quote/Umfang)
def _m330_daten(book_id):
    from pipeline import s330_rueckuebersetzung as P
    b = bestellung.lesen(book_id)
    roh = b.roh
    src = b.quellsprache or config.SOURCE_LANGUAGE
    ziele = [z for z in (b.zielsprachen or []) if z != src]
    ein = _m200_lesen(book_id, "320_integritaet.json") or {}
    aus = _m200_lesen(book_id, "330_rueckuebersetzung.json") or {}
    meta = aus.get("meta") or {}
    qr = meta.get("quality_report") or {}
    rm = meta.get("rueckuebersetzung") or {}
    pr = _m200_lesen(book_id, "330_pruefung.json") or {}
    korr = P.korrekturen_lesen(book_id)
    schwelle = int(roh.get("rueck_schwelle") or getattr(config, "VALIDATION_THRESHOLD", P.SCHWELLE))
    flag_max = float(roh.get("rueck_flag_max") or getattr(config, "FLAG_MAX_ANTEIL", P.FLAG_MAX))
    flag_ab = int(getattr(config, "FLAG_ANTEIL_AB_SAETZEN", P.FLAG_AB))
    flag_klein = int(getattr(config, "FLAG_MAX_KLEIN", P.FLAG_KLEIN))
    m_rueck = rm.get("modell_rueck") or config.MODELS.get("backtranslator") or config.MODELS.get("translator")
    m_bew = rm.get("modell_bewertung") or config.MODELS.get("validator")
    kap, zeichen, n_saetze = set(), {}, {}
    for lg in ziele:
        k = P.saetze(ein, src, lg) if ein else {}
        kap |= {c for c, l in k.items() if l}
        zeichen[lg] = sum(len(zt) for l in k.values() for _t, _q, zt in l)
        n_saetze[lg] = sum(len(l) for l in k.values())
    sprachen = {}
    for lg in ziele:
        js = (qr.get("je_sprache") or {}).get(lg) or {}
        bf = [dict(x, kapitel=x["id"].split("_")[0]) for x in pr.get(lg) or [] if isinstance(x, dict) and x.get("id")]
        bew = js.get("bewertet") or 0
        nfl = sum(1 for x in bf if x["befund"] == "flag")
        nns = sum(1 for x in bf if x["befund"] == "nicht_bewertbar")
        nb = max(1, bew - nns)
        if bew - nns >= flag_ab:
            fq = {"wert": nfl, "anteil": round(nfl / nb, 4), "schwelle": f"≤ {flag_max:.0%}", "ok": nfl / nb <= flag_max}
        else:
            fq = {"wert": nfl, "anteil": round(nfl / nb, 4), "schwelle": f"≤ {flag_klein} (unter {flag_ab} Sätzen)",
                  "ok": nfl <= flag_klein}
        ans = nns / max(1, bew)
        k = korr.get(lg) or {}
        sprachen[lg] = {"befunde": bf, "flag": fq,
                        "nicht_bewertbar": {"wert": nns, "anteil": round(ans, 4), "schwelle": f"≤ {P.NICHT_BEWERTBAR_MAX:.0%}",
                                            "ok": ans <= P.NICHT_BEWERTBAR_MAX},
                        "schnitt": js.get("durchschnitt"),
                        "schnitt_ok": js.get("durchschnitt") is None or js["durchschnitt"] >= P.SCHNITT_HINWEIS,
                        "bewertet": bew, "ungeprueft": js.get("ungeprueft") or 0,
                        "repariert": sum(1 for x in bf if x["befund"] == "repariert"),
                        "saetze": n_saetze[lg], "zeichen": zeichen[lg],
                        "manuell": sum(1 for v in k.values() if v.get("text")),
                        "angenommen": sum(1 for v in k.values() if v.get("angenommen")),
                        "erledigt": [{"id": t, "text": v.get("text"), "angenommen": bool(v.get("angenommen")),
                                      "wer": v.get("wer"), "wann": v.get("wann")} for t, v in sorted(k.items())]}
    z_alle = sum(zeichen.values())
    je = z_alle / max(1, sum(n_saetze.values()))
    return {"sprache": src, "ziele": ziele, "vorhanden": bool(aus), "ein_fehlt": not ein, "kapitel": sorted(kap),
            "sprachen": sprachen, "schwelle": schwelle, "flag_max": flag_max, "flag_ab": flag_ab, "flag_klein": flag_klein,
            "umfang": roh.get("rueck_umfang") or "alle", "stichprobe": float(roh.get("rueck_stichprobe") or 10),
            "schnitt_soll": P.SCHNITT_HINWEIS,
            "standard": {"schwelle": getattr(config, "VALIDATION_THRESHOLD", P.SCHWELLE),
                         "flag_max": getattr(config, "FLAG_MAX_ANTEIL", P.FLAG_MAX)},
            "modell_rueck": m_rueck, "modell_bewertung": m_bew, "geprueft": qr.get("geprueft"),
            "kosten_neu": round(P.kosten_schaetzen(z_alle, m_rueck, m_bew), 3),
            "kosten_satz": round(P.kosten_schaetzen(je, m_rueck, m_bew, reparatur=0) + P.s310.kosten_schaetzen(je)
                                 + 0.0005, 4)}


def _m330_argv(book_id, e, wer):
    import re as _re
    a = [PY, "-m", "pipeline.s330_rueckuebersetzung", book_id, "--wer", wer]
    b = bestellung.lesen(book_id)
    src = b.quellsprache or config.SOURCE_LANGUAGE
    ziele = [z for z in (b.zielsprachen or []) if z != src]
    ID = _re.compile(r"c\d+_\d+_[a-z]+")
    lg = e.get("lang")
    satz = {k: str(v).strip() for k, v in (e.get("satz_text") or {}).items()}
    neu, ann, kap = list(e.get("satz") or []), list(e.get("annehmen") or []), list(e.get("kapitel") or [])
    if satz or neu or ann or kap:
        if lg not in ziele:
            raise ValueError(f"Zielsprache {lg!r} nicht bestellt {ziele}")
        alle = satz.keys() | set(neu) | set(ann)
        if len(alle) != len(satz) + len(neu) + len(ann):
            raise ValueError("je Satz nur eine Aktion pro Lauf")
        for i in alle:
            if not ID.fullmatch(i):
                raise ValueError(f"Satz-ID {i!r} ungueltig")
        a.append(f"--lang={lg}")
        for i, t in satz.items():
            if not t:
                raise ValueError(f"{i}: Text leer")
            a.append(f"--satz-text={i}={t}")
        a += [f"--satz={i}" for i in neu] + [f"--annehmen={i}" for i in ann]
        for k in kap:
            m = _re.fullmatch(r"c?0*(\d+)", str(k).strip())
            if not m or int(m.group(1)) < 1:
                raise ValueError(f"Kapitel {k!r} ungueltig")
            a.append(f"--kapitel={int(m.group(1))}")
    if e.get("schwelle") not in (None, ""):
        n = int(e["schwelle"])
        if not 50 <= n <= 100:
            raise ValueError("Score-Schwelle 50–100")
        a.append(f"--schwelle={n}")
    if e.get("flag_max") not in (None, ""):
        x = float(e["flag_max"])
        if not 0 < x <= 0.5:
            raise ValueError("Flag-Quote 0–50 %")
        a.append(f"--flag-max={x:g}")
    if e.get("umfang"):
        if e["umfang"] not in ("alle", "ausreisser"):
            raise ValueError("Umfang alle|ausreisser")
        a.append(f"--umfang={e['umfang']}")
    if e.get("stichprobe") not in (None, ""):
        x = float(e["stichprobe"])
        if not 0 <= x <= 100:
            raise ValueError("Stichprobe 0–100 %")
        a.append(f"--stichprobe={x:g}")
    if e.get("alle"):
        a.append("--kapitel=alle")
    if e.get("trocken"):
        a.append("--trocken")
    return a


MONITOR_DATEN["330"] = _m330_daten
MONITOR_SPEICHERN["330"] = _m330_argv


# ---- 340 Wort-Alignment (Steckbrief GATE_MONITORE 340: Befundliste + Wortpaare, Anker per Klick)
def _m340_regler(roh, P):
    w = lambda k, std: roh.get(f"align_{k}") if roh.get(f"align_{k}") is not None else std
    return {"pruefaligner": w("pruefaligner", "an"), "kette": int(w("kette", P.KETTE)),
            "ankerverlust": float(w("ankerverlust", P.ANKERVERLUST)), "inhalt_min": float(w("inhalt_min", P.INHALT_MIN)),
            "unresolved_max": float(w("unresolved_max", P.UNRESOLVED_MAX)),
            "verschoben_max": float(w("verschoben_max", P.VERSCHOBEN_MAX)),
            "doppelt_max": float(w("doppelt_max", P.DOPPELT_MAX)), "aus_330": w("aus_330", "aus")}


def _m340_daten(book_id):
    from pipeline import s340_wortalignment as P
    b = bestellung.lesen(book_id)
    roh = b.roh or {}
    src = b.quellsprache or config.SOURCE_LANGUAGE
    ziele = [lg for lg in (b.zielsprachen or []) if lg != src and b.hat(sprache=lg, kanal="taella")]
    ein = _m200_lesen(book_id, "330_rueckuebersetzung.json") or {}
    aus = _m200_lesen(book_id, "340_wortalignment.json") or {}
    wa = (aus.get("meta") or {}).get("wortalignment") or {}
    pr = _m200_lesen(book_id, "340_pruefung.json") or {}
    korr = P.korrekturen_lesen(book_id)
    r = _m340_regler(roh, P)
    if roh.get("align_aus_330") is None:          # Standard: an, sobald 330 die Uebergabe geschrieben hat
        from pipeline import s330_rueckuebersetzung as R330
        r["aus_330"] = "an" if os.path.exists(R330.alignment_pfad(book_id)) else "aus"
    modell = wa.get("modell") or config.MODELS.get("aligner")
    kap, zeichen, woerter, n = set(), 0, 0, 0
    sprachen = {}
    for lg in ziele:
        k = P.saetze(ein, src, lg) if ein else {}
        kap |= {c for c, l in k.items() if l}
        for l in k.values():
            for _t, q, zt in l:
                zeichen, woerter, n = zeichen + len(q) + len(zt), woerter + len(P.tokenize_en(q)), n + 1
        js = (wa.get("je_sprache") or {}).get(lg) or {}
        bf = [{"id": x["id"], "kapitel": x["id"].split("_")[0], "befund": x.get("befund") or [],
               "n": {a: len(x.get(a) or []) for a in ("unresolved", "verschoben", "doppelt", "ohne_anker")},
               "nachlauf": (x.get("nachlauf") or {}).get("ergebnis") if isinstance(x.get("nachlauf"), dict)
               else x.get("nachlauf")} for x in pr.get(lg) or [] if isinstance(x, dict) and x.get("id")]
        pruef = []
        for art, soll, ist_ok in (("inhalt_mit_anker", r["inhalt_min"], lambda v, s: v >= s),
                                  ("unresolved", r["unresolved_max"], lambda v, s: v <= s),
                                  ("verschoben", r["verschoben_max"], lambda v, s: v <= s),
                                  ("doppelt", r["doppelt_max"], lambda v, s: v <= s)):
            v = js.get(art)
            pruef.append({"art": art, "wert": v, "schwelle": ("≥ " if art == "inhalt_mit_anker" else "≤ ") + f"{soll:.0%}",
                          "ok": v is None or ist_ok(v, soll)})
        kk = korr.get(lg) or {}
        sprachen[lg] = {"befunde": bf, "pruef": pruef, "saetze": js.get("saetze"), "woerter": js.get("woerter"),
                        "aus_330": js.get("aus_330"), "eigener_lauf": js.get("eigener_lauf"),
                        "fehlt": js.get("fehlt") or 0, "ohne_pruefung": js.get("ohne_pruefung") or 0,
                        "manuell": [{"id": t, "n": len(v.get("anker") or {}), "wer": v.get("wer"), "wann": v.get("wann")}
                                    for t, v in sorted(kk.items())]}
    n = max(1, n)
    return {"sprache": src, "ziele": ziele, "vorhanden": bool(aus), "ein_fehlt": not ein, "kapitel": sorted(kap),
            "sprachen": sprachen, "regler": r, "modell": modell, "geprueft": wa.get("geprueft"),
            "standard": {"pruefaligner": "an", "kette": P.KETTE, "ankerverlust": P.ANKERVERLUST,
                         "inhalt_min": P.INHALT_MIN, "unresolved_max": P.UNRESOLVED_MAX,
                         "verschoben_max": P.VERSCHOBEN_MAX, "doppelt_max": P.DOPPELT_MAX, "aus_330": "an"},
            "kosten_neu": round(P.kosten_schaetzen(zeichen, woerter, n, modell, r["pruefaligner"] == "an"), 3),
            "kosten_satz": round(P.kosten_schaetzen(zeichen / n, woerter / n, 1, modell, r["pruefaligner"] == "an")
                                 + 0.0003, 4)}


def _m340_teil(book_id, q):
    """?lang=LG&ids=a,b,c -> je Satz Quellwoerter, Zieltokens, Anker (Ziel-Spans), Pruefanker, Ketten, Befunde."""
    from pipeline import s340_wortalignment as P
    b = bestellung.lesen(book_id)
    src = b.quellsprache or config.SOURCE_LANGUAGE
    lg = q.get("lang") or ""
    ids = [x for x in (q.get("ids") or "").split(",") if x][:60]
    aus = _m200_lesen(book_id, "340_wortalignment.json") or {}
    inh = aus.get("content") or {}
    pr = {x["id"]: x for x in (_m200_lesen(book_id, "340_pruefung.json") or {}).get(lg) or []
          if isinstance(x, dict) and x.get("id")}
    out = []
    for t in ids:
        e = inh.get(t) or {}
        qt, zt = (e.get(src) or "").strip(), (e.get(lg) or "").strip()
        al = e.get(f"align_{lg}") or []
        x = pr.get(t) or {}
        sp = P.ziel_spans(al, zt, reparatur=True, lg=lg) if al else []
        ztok = P._ztok(zt)
        woerter = []
        for k, tok in enumerate(P.tokenize_en(qt)):
            w = al[k] if k < len(al) else {}
            spans = [list(s) for s in (sp[k][0] if k < len(sp) else [])]
            woerter.append({"i": tok["i"], "w": tok["word"], "z": sorted(P._tokset(spans, ztok)),
                            "frag": w.get(lg), "source": w.get("source"),
                            "inhalt": P.ist_inhaltswort(tok["word"], src)})
        pa = {i: sorted(P._tokset(s, ztok)) for i, s in (x.get("p") or [])}
        out.append({"id": t, "quelle": qt, "ziel": zt, "ztok": [zt[a:b_] for a, b_ in ztok],
                    "zsp": [[a, b_] for a, b_ in ztok], "woerter": woerter,
                    "p": pa, "ketten": x.get("ketten") or [], "befund": x.get("befund") or [],
                    "unresolved": x.get("unresolved") or [], "verschoben": x.get("verschoben") or [],
                    "doppelt": x.get("doppelt") or [], "ohne_anker": x.get("ohne_anker") or [],
                    "manuell": x.get("manuell") or [], "nachlauf": x.get("nachlauf")})
    return {"saetze": out}


def _m340_argv(book_id, e, wer):
    import re as _re
    a = [PY, "-m", "pipeline.s340_wortalignment", book_id, "--wer", wer]
    b = bestellung.lesen(book_id)
    src = b.quellsprache or config.SOURCE_LANGUAGE
    ziele = [lg for lg in (b.zielsprachen or []) if lg != src and b.hat(sprache=lg, kanal="taella")]
    ID = _re.compile(r"c\d+_\d+_[a-z]+")
    lg = e.get("lang")
    anker = e.get("anker") or {}
    neu, kap = list(e.get("satz") or []), list(e.get("kapitel") or [])
    if anker or neu or kap:
        if lg not in ziele:
            raise ValueError(f"Zielsprache {lg!r} nicht bestellt {ziele}")
        if set(anker) & set(neu):
            raise ValueError("je Satz nur eine Aktion pro Lauf (Anker oder neu alignen)")
        a.append(f"--lang={lg}")
        for t, m in anker.items():
            if not ID.fullmatch(t):
                raise ValueError(f"Satz-ID {t!r} ungueltig")
            for i, f in (m or {}).items():
                if not str(i).isdigit():
                    raise ValueError(f"{t}: Wortindex {i!r} ungueltig")
                f = "-" if f is None else str(f).strip()
                if not f:
                    raise ValueError(f"{t}:{i}: Fragment leer")
                a.append(f"--anker={t}:{int(i)}={f}")
        for t in neu:
            if not ID.fullmatch(t):
                raise ValueError(f"Satz-ID {t!r} ungueltig")
            a.append(f"--satz={t}")
        for k in kap:
            m = _re.fullmatch(r"c?0*(\d+)", str(k).strip())
            if not m or int(m.group(1)) < 1:
                raise ValueError(f"Kapitel {k!r} ungueltig")
            a.append(f"--kapitel={int(m.group(1))}")
    for k, flag, lo, hi in (("inhalt_min", "--inhalt-min", 0.5, 1), ("unresolved_max", "--unresolved-max", 0, 0.5),
                            ("verschoben_max", "--verschoben-max", 0, 0.5), ("doppelt_max", "--doppelt-max", 0, 0.5),
                            ("ankerverlust", "--ankerverlust", 0, 1)):
        if e.get(k) not in (None, ""):
            x = float(e[k])
            if not lo <= x <= hi:
                raise ValueError(f"{k} {lo}–{hi}")
            a.append(f"{flag}={x:g}")
    if e.get("kette") not in (None, ""):
        n = int(e["kette"])
        if not 2 <= n <= 10:
            raise ValueError("Kette 2–10")
        a.append(f"--kette={n}")
    if e.get("pruefaligner") in ("an", "aus"):
        a.append(f"--pruefaligner={e['pruefaligner']}")
    elif e.get("pruefaligner"):
        raise ValueError("Pruefaligner an|aus")
    if e.get("aus_330") in ("an", "aus"):
        a.append(f"--align-aus-330={e['aus_330']}")
    elif e.get("aus_330"):
        raise ValueError("Alignment aus 330 an|aus")
    if e.get("alle"):
        a.append("--kapitel=alle")
    if e.get("trocken"):
        a.append("--trocken")
    return a


MONITOR_DATEN["340"] = _m340_daten
MONITOR_SPEICHERN["340"] = _m340_argv
MONITOR_TEIL["340"] = _m340_teil


# ---- 095 Produktwahl (Steckbrief GATE_MONITORE 095: Bestellmatrix + Angebot live; Hoerspiel-Empfehlung 13.11.2026)
def _m095_probe(book_id, produkte):
    from pipeline import s095_produktwahl as P
    b = bestellung.lesen(book_id)
    pr = [bestellung.produkt_norm(p) for p in produkte]
    pr, erg = P.abhaengigkeiten(pr)
    probe = bestellung.Bestellung(dict(b.roh, produkte=pr), b.ordner)
    f = probe.fehler()
    return {"produkte": probe.produkte, "ergaenzt": erg, "fehler": f,
            "stages": sorted(kette.bedarf(probe)) if not f else [],
            "angebot": P.angebot(probe, P.zeichen(book_id)) if not f else None}


def _m095_daten(book_id):
    from pipeline import hoerspiel_eignung as H
    b = bestellung.lesen(book_id)
    roh = b.roh or {}
    w = werk(book_id)
    eig = H.fuer_werk(b.ordner)
    jetzt = _m095_probe(book_id, b.produkte)
    # Kopfblock Stage-Feintuning 095 (27.11.2026): Klartext fuer Werk/Quelle/Ausgangssprache/Mandant
    qn = {"gutenberg": "Gutenberg", "user_txt": "eigene Textdatei", "user_epub": "eigenes EPUB",
          "verlag_epub": "Verlags-EPUB", "fremd_audio": "fremdes Hörbuch"}
    sn = {"en": "Englisch", "de": "Deutsch", "es": "Spanisch", "fr": "Französisch", "it": "Italienisch"}
    m = b.mandant or ""
    if m == "somnio":
        mtext = "Somnio Publishing (PD Eigenproduktion)"
    elif m.startswith("verlag:"):
        imp = ((s080_mandant.register().get("mandanten") or {}).get(m) or {}).get("imprint")
        mtext = f"{imp or m[7:]} (Verlagswerk)"
    elif m.startswith("user:"):
        mtext = f"{roh.get('owner_name') or m[5:]} (Nutzerwerk)"
    else:
        mtext = m or "–"
    return {"titel": roh.get("titel_original") or roh.get("titel") or book_id,
            "quelle_text": qn.get(roh.get("quelle"), roh.get("quelle") or "–"),
            "sprachnamen": sn, "mandant_text": mtext,
            "eur_je_usd": getattr(config, "ANGEBOT_EUR_JE_USD", None),
            "quellsprache": b.quellsprache, "mandant": b.mandant, "mandant_art": b.mandant_art,
            "quelle": roh.get("quelle"), "fassung": b.fassung, "wunsch": (roh.get("wunsch") or {}).get("zielsprachen") or [],
            "abgeleitet": "produkte" in b.abgeleitet, "sprachen": list(bestellung.sprachliste()),
            "matrix": [{"inhalt": i, "stufe": s, "kanaele": list(k)} for (i, s), k in bestellung.MATRIX.items()],
            "produkte": b.produkte, "jetzt": jetzt, "eignung": eig,
            "namen": {s["stage"]: s["name"] for s in w["stages"]},
            "laeuft": [s["stage"] for s in w["stages"] if s["bestellt"]],
            "modus": _modus_daten(book_id, b)}


def _modus_daten(book_id, b=None):
    """EU-Modus je Werk (28.11.2026): Stand, Wirkung, Voraussetzungen, Datenfluss-Kurzbericht."""
    from pipeline import datenfluss, eu_modus
    b = b or bestellung.lesen(book_id)
    roh = b.roh or {}
    modal_eu = str(getattr(config, "MODAL_REGION", "") or "").lower() == "eu"
    df = datenfluss.zusammenfassen(book_id)
    return {"wert": roh.get("modus") or "standard", "aktiv": eu_modus.aktiv(book_id, b=b),
            "global": bool(getattr(config, "EU_MODUS", False)), "modal_region": getattr(config, "MODAL_REGION", None),
            "modal_eu": modal_eu, "empfohlen": b.mandant_art == "verlag",
            "datenfluss": {"nur_eu": df["nur_eu"], "anbieter": sorted({f"{g['anbieter']} ({g['region']})" for g in df["gruppen"]}),
                           "aufrufe": sum(g["aufrufe"] for g in df["gruppen"])}}


def datenfluss_bericht(book_id):
    from pipeline import datenfluss
    return {"book_id": book_id, **datenfluss.zusammenfassen(book_id), "modus": _modus_daten(book_id)}


def _modus_kurz(book_id):
    try:
        from pipeline import eu_modus
        return {"aktiv": eu_modus.aktiv(book_id)}
    except Exception:
        return {"aktiv": False}


def _m095_teil(book_id, q):
    import json as _j
    return _m095_probe(book_id, _j.loads(q.get("produkte") or "[]"))


def _m095_argv(book_id, e, wer):
    a = [PY, "-m", "pipeline.s095_produktwahl", book_id, "--wer", wer]
    if e.get("modus") is not None:                       # EU-Modus je Werk (28.11.2026)
        if e["modus"] not in ("eu", "standard"):
            raise ValueError("Modus: eu oder standard")
        a.append(f"--modus={e['modus']}")
        if not e.get("default") and e.get("produkte") is None:
            return a
    if e.get("default"):
        return a + ["--default"]
    pr = e.get("produkte")
    if pr is None:
        return a
    if not pr:
        raise ValueError("mindestens ein Produkt")
    r = _m095_probe(book_id, pr)
    if r["fehler"]:
        raise ValueError("; ".join(r["fehler"]))
    for p in pr:
        p = bestellung.produkt_norm(p)
        t = f"{p['sprache']}:{p['inhalt']}" + (f":{p['stufe']}" if p["inhalt"] not in bestellung.OHNE_STUFE else "") + ":" + ",".join(p["kanaele"])
        t += "".join(f":+{z}" for z in p["zusatz"])
        a.append(f"--produkt={t}")
    return a


MONITOR_DATEN["095"] = _m095_daten
MONITOR_SPEICHERN["095"] = _m095_argv
MONITOR_TEIL["095"] = _m095_teil


# ---- 400 Regie (Steckbrief GATE_MONITORE 400: Befundliste Text | Sprechtext; Aussprache in 210 und 400; 0 $)
def _m400_daten(book_id):
    from pipeline import s400_regie as P
    b = bestellung.lesen(book_id)
    roh = b.roh or {}
    audio = b.audiosprachen()
    hoerbuch = b.audiosprachen("hoerbuch")
    premium = [lg for lg in audio if any(p.get("stufe") in P.PREMIUM and p.get("inhalt") in ("hoerbuch", "hoerspiel")
                                         for p in b.produkte_fuer(sprache=lg))]
    from pipeline import fish_motor as _FM
    fish = _FM.fish_sprachen(roh, premium)                   # Motor Fish: keine Stilzeile (AP Fish-Regie 25.11.2026)
    ein = _m200_lesen(book_id, "330_rueckuebersetzung.json") or {}
    aus = _m200_lesen(book_id, "400_regie.json") or {}
    pr = _m200_lesen(book_id, "400_pruefung.json") or {}
    korr = P.korrekturen_lesen(book_id)
    inh = aus.get("content") or ein.get("content") or {}
    prod = aus.get("production") or {}
    rg = (aus.get("meta") or {}).get("regie") or {}
    profil = (aus.get("meta") or ein.get("meta") or {}).get("profile") or {}
    skip = [str(x) for x in roh.get("audio_pron_skip") or []]
    sk = {x.strip().lower() for x in skip}
    sprachen = {}
    for lg in audio:
        p = pr.get(lg) or {}
        byid = {}
        for art, l in (p.get("fehler") or {}).items():
            for x in l:
                e = byid.setdefault(x["id"], {"id": x["id"], "text": x["text"], "sprechtext": x["sprechtext"], "arten": []})
                if art == "style":
                    e["direction"] = x["sprechtext"]
                    e["sprechtext"] = ((prod.get("sprechtext") or {}).get(x["id"]) or {}).get(lg, e["sprechtext"]) \
                        if e["sprechtext"] == x["sprechtext"] and len(e["arten"]) == 0 else e["sprechtext"]
                e["arten"].append(art)
        for tid in p.get("manuell") or []:
            m = ((korr.get("sprechtext") or {}).get(lg) or {}).get(tid) or {}
            e = byid.setdefault(tid, {"id": tid, "text": str((inh.get(tid) or {}).get(lg) or ""),
                                      "sprechtext": m.get("text", ""), "arten": []})
            e["arten"].append("manuell")
            e["wer"], e["wann"] = m.get("wer"), m.get("wann")
        bf = sorted(byid.values(), key=lambda x: x["id"])
        for x in bf:
            x["kapitel"] = x["id"].split("_")[0] if x["id"].startswith("c") else "ansage"
            if lg in premium and lg not in fish and "direction" not in x:
                x["direction"] = ((prod.get("direction") or {}).get(x["id"]) or {}).get(lg)
        js = {art: len(l) for art, l in (p.get("fehler") or {}).items()}
        # Protokoll der Sprechtext-Anpassungen (23.11.2026): wo und wie der Audio-Text vom Lesetext abweicht
        man = set(p.get("manuell") or [])
        prot, zp = [], {}
        for tid, sv in (prod.get("sprechtext") or {}).items():
            sp_t, le_t = (sv or {}).get(lg), str((inh.get(tid) or {}).get(lg) or "")
            if not isinstance(sp_t, str) or sp_t == le_t:
                continue
            st_ = [{"art": "manuell", "lese": le_t, "sprech": sp_t}] if tid in man else \
                P.st.protokoll(le_t, sp_t, ((prod.get("abbildung") or {}).get(tid) or {}).get(lg))
            for x in st_:
                zp[x["art"]] = zp.get(x["art"], 0) + 1
            if st_:
                prot.append({"id": tid, "kapitel": tid.split("_")[0] if tid.startswith("c") else "ansage",
                             "text": le_t, "sprechtext": sp_t, "stellen": st_})
        prot.sort(key=lambda x: x["id"])
        sprachen[lg] = {"befunde": bf, "zaehler": js, "premium": lg in premium, "hoerbuch": lg in hoerbuch,
                        "fish": lg in fish,
                        "leer": len(p.get("leer") or []), "ohne_aussprache": p.get("ohne_aussprache") or {},
                        "ansagen": (aus.get("ansagen") or {}).get(lg) or [],
                        "protokoll": prot, "protokoll_zaehler": zp}
    begr = []
    for bg in P.begriffe(profil, korr.get("aussprache")):
        e = bg["e"]
        begr.append({"key": bg["key"], "quelle": bg["quelle"],
                     "namen": {lg: P._name(bg, lg) for lg in audio},
                     "aussprache_210": e.get("pronunciation") or "",
                     "tts_210": {lg: e.get(f"tts_{lg}") or "" for lg in audio},
                     "hinweis_400": (korr.get("aussprache") or {}).get(bg["key"], {}).get("hinweis") or "",
                     "skip": bg["key"].strip().lower() in sk,
                     "ohne": {lg: len((sprachen[lg]["ohne_aussprache"] or {}).get(bg["key"]) or []) for lg in audio}})
    typ_tab, _sz = P.pausen_tabellen(roh)
    return {"audio": audio, "premium": premium, "fish": fish, "hoerbuch": hoerbuch, "vorhanden": bool(aus),
            "ein_fehlt": not ein,
            "regler": P._load_reglers(book_id), "pausen": typ_tab, "pausen_werk": roh.get("audio_pausen") or {},
            "pausen_standard": dict(config.PAUSE_AFTER_MS),
            "laenge_max": float(roh.get("audio_laenge_max") or P.LAENGE_MAX),
            "style_max": int(roh.get("audio_style_max") or P.STYLE_MAX),
            "standard": {"laenge_max": P.LAENGE_MAX, "style_max": P.STYLE_MAX},
            "namensprache": rg.get("namensprache"), "tts_backend": rg.get("tts_backend") or getattr(config, "TTS_BACKEND", ""),
            "regeln_v": rg.get("regeln_v"), "arten": P.st.ARTEN, "erzeugt": rg.get("erzeugt"), "begriffe": begr, "skip": skip,
            "sprachen": sprachen,
            "regie": P.directions_from_reglers(P._load_reglers(book_id)),
            "abk": {lg: {"werk": P.st._abk_norm((roh.get("abk_sprech") or {}).get(lg)),
                         "standard": P.st._abk_norm(P.st.abk_eintraege_lesen(lg))} for lg in audio}}


def _m400_argv(book_id, e, wer):
    import re as _re
    from pipeline import s400_regie as P
    a = [PY, "-m", "pipeline.s400_regie", book_id, "--wer", wer]
    b = bestellung.lesen(book_id)
    audio = b.audiosprachen()
    sp = {k: str(v).strip() for k, v in (e.get("sprechtext") or {}).items()}
    if sp:
        lg = e.get("lang")
        if lg not in audio:
            raise ValueError(f"Audiosprache {lg!r} nicht bestellt {audio}")
        a.append(f"--lang={lg}")
        for t, x in sp.items():
            if not _re.fullmatch(r"c\d+_\d+_[a-z]+", t):
                raise ValueError(f"Knoten-ID {t!r} ungueltig (Ansagen sind nicht editierbar)")
            if not x:
                raise ValueError(f"{t}: Sprechtext leer (- = zuruecksetzen)")
            a.append(f"--sprechtext={t}={x}")
    for k in P.REGLER:
        if e.get(k) not in (None, ""):
            n = int(e[k])
            if not 1 <= n <= 10:
                raise ValueError(f"{k} 1–10")
            a.append(f"--{k}={n}")
    for typ, ms in (e.get("pausen") or {}).items():
        if typ not in config.PAUSE_AFTER_MS:
            raise ValueError(f"Pausentyp {typ!r} unbekannt")
        n = int(ms)
        if not 0 <= n <= 5000:
            raise ValueError("Pause 0–5000 ms")
        a.append(f"--pause={typ}={n}")
    for term, hin in (e.get("aussprache") or {}).items():
        term, hin = str(term).strip(), str(hin).strip()
        if not term or "=" in term:
            raise ValueError(f"Begriff {term!r} ungueltig")
        a.append(f"--aussprache={term}={hin or '-'}")
    a += [f"--pron-skip={x}" for x in e.get("skip") or []]
    a += [f"--pron-skip-weg={x}" for x in e.get("skip_weg") or []]
    for lg, je in (e.get("abk_sprech") or {}).items():
        if lg not in audio:
            raise ValueError(f"Abkuerzungen: Audiosprache {lg!r} nicht bestellt {audio}")
        for abk, wort in je.items():
            abk, wort = str(abk).strip(), str(wort).strip()
            if not abk or "=" in abk or ":" in abk:
                raise ValueError(f"Abkuerzung {abk!r} ungueltig")
            a.append(f"--abk-sprech={lg}:{abk}={wort}")
    if e.get("laenge_max") not in (None, ""):
        x = float(e["laenge_max"])
        if not 1 <= x <= 5:
            raise ValueError("Laenge 1–5")
        a.append(f"--laenge-max={x:g}")
    if e.get("style_max") not in (None, ""):
        n = int(e["style_max"])
        if not 50 <= n <= 1000:
            raise ValueError("Style 50–1000")
        a.append(f"--style-max={n}")
    if e.get("trocken"):
        a.append("--trocken")
    return a


MONITOR_DATEN["400"] = _m400_daten
MONITOR_SPEICHERN["400"] = _m400_argv


# ---- 410 Casting (Steckbrief GATE_MONITORE 410: Besetzungstabelle mit Hoerprobe; Umbesetzen Archiv + Design;
#      Statist-Schalter je Figur; Regler je Werk; Korrektur je Figur)
def _m410_probe(name, lg):
    """Hoerprobe einer Stimme fuer eine Sprache (Pfad relativ zu BASE) oder None."""
    from pipeline import s410_casting as P, voice_registry as vr
    if not name or name == P.CB_STANDARD:
        return None
    for d in (os.path.join(vr.STIMMEN_DIR, "_gemini_standard", name), os.path.join(vr.STIMMEN_DIR, name)):
        for f in (f"muster_{lg}.wav", f"klon_{lg}.wav", "hoerprobe.wav"):
            p = os.path.join(d, f)
            if os.path.isfile(p):
                q = os.path.relpath(p, BASE)
                return None if q.startswith("..") else q.replace("\\", "/")
    return None


def _m410_figuren(c, figuren210):
    """Figuren, die 410 kennt: Besetzung aus dem Lektorat 420 (Ensemble + Statisten, seit 09.12.2026), sonst Liste 210."""
    out = []
    for je in ((c or {}).get("rollen") or {}).values():
        for bs in je.values():
            out += [x.get("figur") for x in list(bs.get("ensemble") or []) + list(bs.get("statisten") or [])]
    ich = (((c or {}).get("steckbriefe") or {}).get("erzaehler") or {}).get("ich_figur")
    out = list(dict.fromkeys(x for x in out if x))
    return out + [ich] * bool(ich and ich not in out) if out else list(figuren210)


def _m410_stimmen(book_id):
    """Kasten „Stimmen automatisch erzeugen“: Stand des Laufs, sonst Plan mit Kostenschaetzung (liest nur, 0 $)."""
    from pipeline import stimmen_lauf as L
    try:
        p = L.plan(book_id)
    except Exception as ex:                                  # Kasten darf den Monitor 410 nicht mitreissen
        return {"fehler": f"{type(ex).__name__}: {str(ex)[:200]}"}
    ctx, stand = p["ctx"], L.laden(book_id) or {}
    if not ctx.audio:
        return None

    def datei(p_):
        return p_ if p_ and os.path.isfile(os.path.join(BASE, p_)) else None
    from pipeline import charakter as CH
    zeilen, (gew, _b) = [], L._belegung(ctx, p["daten"])
    nah = CH.aehnlich({f: c for f, c in ctx.profil.items() if f != L.ERZ and p["daten"]["figuren"][f].get("status") != "erzaehler"},
                      {f: i["kapitel"] for f, i in ctx.figuren.items()})
    for f, i in ctx.figuren.items():
        x = (stand.get("figuren") or {}).get(f) or {}
        if x.get("status") not in L.OFFEN + ("freigegeben", "neu"):
            x = p["daten"]["figuren"].get(f) or {}
        k = L.gewaehlter(x)
        mw = (k or x).get("messwerte") or {}
        clips = L.aktuelle_clips(x)
        if x.get("status") in ("bestand", "freigegeben") and x.get("stimme"):      # besetzt: aus dem Archiv gemessen
            n, sp = x["stimme"], {lg: v.get("sprache") for lg, v in mw.items()}
            mw = L.messen(ctx, f, ctx.emb(n), ctx.f0(n), {g: v for g, v in gew.items() if g != f}, sp)[0]
            clips = L.katalog_clips(ctx, n) or clips
        zeilen.append({
            "figur": f, "ueber": ctx.ueber(f), "override": p["daten"]["figuren"][f].get("override"),
            "entscheidung": x.get("entscheidung"), "status": x.get("status"), "stimme": x.get("stimme"),
            "profil": ctx.profil.get(f) or {}, "profil_nah": nah.get(f) or [],
            "geplant": f in p["design"] or f in p["katalog"], "passung": x.get("passung"), "runde": x.get("runde"),
            "gewaehlt": x.get("gewaehlt"), "notiz": x.get("notiz"), "prompt_de": x.get("prompt_de"),
            "prompt_en": x.get("prompt_en"), "namen_entfernt": x.get("namen_entfernt"), "freigabe": x.get("freigabe"),
            "befunde": [v["text"] for v in (k or x).get("verstoesse") or []], "unklar": (k or x).get("unklar") or [],
            "je": {lg: {"s": i["sprechzeit"].get(lg), "erz": (mw.get(lg) or {}).get("erzaehler"),
                        "nah": (mw.get(lg) or {}).get("naechste"), "sprache": (mw.get(lg) or {}).get("sprache"),
                        "referenz": datei(clips.get(lg)),
                        "probe": {a: dict(q, datei=datei(q.get("datei")))
                                  for a, q in ((x.get("probe") or {}).get(lg) or {}).items()}} for lg in ctx.sprachen},
            "kandidaten": [{"id": q["id"], "f0": q.get("f0"), "bestanden": q.get("bestanden"), "reserve": q.get("reserve"),
                            "befunde": [v["text"] for v in q.get("verstoesse") or []],
                            "clips": {lg: datei(c_) for lg, c_ in q["clips"].items()}} for q in x.get("kandidaten") or []]})
    from pipeline import voice_registry as vr
    katalog = sorted(n for n, s in ctx.reg.items() if vr.vorschlagbar(s)
                     and ctx.sichtbar(s) and L.katalog_clips(ctx, n))
    return {"sprachen": ctx.sprachen, "zeilen": zeilen, "regler": ctx.rg, "schwelle": ctx.schwelle,
            "tempo": {lg: L.tempo(ctx.rg, lg) for lg in ctx.sprachen}, "kosten": p["kosten"], "design": p["design"],
            "katalog": p["katalog"], "stopps": [x["text"] for x in p["gate"].fehler()], "gate": stand.get("gate"),
            "somnio": ctx.b.mandant_art == "somnio", "herkunft": ctx.herkunft,
            "herkunft_standard": "eigen" if ctx.b.mandant_art != "somnio" else "katalog", "stimmen": katalog, "casting_frei": ctx.casting_frei,
            "offen": L.offene(book_id), "profil_werte": CH.werte(), "ohne_profil": L.ohne_profil(ctx)}


def _m410_stimmen_argv(book_id, q, wer):
    from pipeline import stimmen_lauf as L
    ctx = L.Ctx(book_id)

    def fig(f):
        f = str(f or "").strip()
        if f not in ctx.figuren:
            raise ValueError(f"Figur {f!r} steht nicht in 420")
        return f
    art = str(q.get("art") or "")
    a = [PY, "-m", "pipeline.stimmen_lauf", book_id, art]
    if art == "lauf":
        r = q.get("regler") or {}
        for k in ("kandidaten", "runden", "probe_max_s", "archiv_abstand"):
            if r.get(k) not in (None, ""):
                a.append(f"--{k.replace('_', '-')}={float(r[k]):g}")
        if r.get("eigene_stimme_ab") not in (None, ""):
            a.append(f"--eigene-stimme-ab={L.sekunden(r['eigene_stimme_ab']):g}")
        if r.get("katalog_auto") is not None:
            a.append(f"--katalog-auto={'an' if r['katalog_auto'] else 'aus'}")
        if r.get("auto") is not None:
            a.append(f"--auto={'an' if r['auto'] else 'aus'}")
        if r.get("herkunft"):
            if r["herkunft"] not in ("eigen", "katalog", "standard"):
                raise ValueError("Stimmenherkunft: eigen | katalog | standard")
            a.append(f"--herkunft={r['herkunft']}")
        for lg, v in (r.get("tempo") or {}).items():
            if lg not in ctx.sprachen:
                raise ValueError(f"Sprache {lg!r} nicht bestellt")
            a.append(f"--tempo={lg}={float(v):g}")
        for f, o in (q.get("override") or {}).items():
            if o not in ("erzwingen", "keine", "automatik"):
                raise ValueError("Override: erzwingen | keine | automatik")
            a.append(f"--{o}={fig(f)}")
        L.regler_anwenden(ctx.rg, {k: (L.sekunden(v) if k == "eigene_stimme_ab" else v) for k, v in r.items()
                                   if v not in (None, "")})            # Grenzen schon hier melden
        if q.get("usd_max") is not None:
            a.append(f"--kosten-freigeben={float(q['usd_max']):.3f}")
    elif art == "freigeben":
        a += [fig(f) for f in q.get("figuren") or []]
    elif art == "profile":
        pass
    elif art == "profil":
        from pipeline import charakter as CH
        text = str(q.get("profil") or "")
        CH.lesen(text)                                       # unbekannte Werte schon hier melden
        a += [fig(q.get("figur")), f"--profil={text}"]
    elif art in ("waehlen", "neu", "katalog", "erzaehler"):
        a.append(fig(q.get("figur")))
        if art == "waehlen":
            if not re.fullmatch(r"r\d+_s\d+", str(q.get("kandidat") or "")):
                raise ValueError("Kandidat fehlt")
            a.append(f"--kandidat={q['kandidat']}")
        elif art == "neu":
            a.append(f"--notiz={' '.join(str(q.get('notiz') or '').split())[:300]}")
        elif art == "katalog":
            if q.get("stimme") not in ctx.reg:
                raise ValueError("Katalogstimme fehlt")
            a.append(f"--stimme={q['stimme']}")
    else:
        raise ValueError("Stimmen: lauf | freigeben | waehlen | neu | katalog | erzaehler | profil | profile")
    return a + ["--wer", wer]


def _m410_daten(book_id):
    from pipeline import s410_casting as P, voice_registry as vr, trennung as T, qwen_design as _QD, fish_motor as _FM
    b = bestellung.lesen(book_id)
    roh = b.roh or {}
    rg = P._regler(roh)
    ziele, unbekannt = P._ziele(b)
    c = P.laden(book_id)
    schema_ok = bool(c and c.get("schema") == P.SCHEMA)
    reg, std = vr.laden(), P._standard()
    data = _m200_lesen(book_id, "400_regie.json") or {}
    profil = (data.get("meta") or {}).get("profile") or {}
    if not profil.get("characters"):
        profil = ((_m200_lesen(book_id, "210_profil.json") or {}).get("meta") or {}).get("profile") or profil
    figuren210 = list((profil.get("characters") or {}).keys())
    hoerspiel = any("hoerspiel" in inh for je in ziele.values() for inh in je.values())
    sb = (c or {}).get("steckbriefe") or {}
    je_sb, fremd, fehlend = P._abgleich(sb, _m410_figuren(c if schema_ok else None, figuren210)) if (hoerspiel and sb) else ({}, [], [])
    erz_sb = sb.get("erzaehler") or {}
    profile = T._profile()
    try:
        R = T.regel()
    except Exception:
        R = {}

    def dprof(name, lg):
        return (profile.get(name) or {}).get(lg) or {}

    def kurz(name):
        if name in reg:
            s = reg[name]
            return {"art": "archiv", "quelle": vr.quelle(s), "status": s.get("status"),
                    "kurz": " · ".join(t for t in ((f"ungeeignet: {s['ungeeignet']}" if s.get("ungeeignet") else ""), s.get("kurz")) if t),
                    "rufname": s.get("rufname"), "casting": s.get("casting"),
                    "rolle_typ": s.get("rolle_typ"), "geschlecht": (s.get("merkmale") or {}).get("geschlecht"),
                    "grundton_hz": s.get("grundton_hz"), "merkmale": vr.normalisieren(s.get("merkmale"))}
        if name in std:
            return {"art": "gemini_standard", "quelle": "gemini_standard", "status": "standard",
                    "kurz": std[name].get("charakter") or "",
                    "geschlecht": std[name].get("geschlecht"), "grundton_hz": std[name].get("grundton_hz"),
                    "merkmale": vr.normalisieren({"geschlecht": std[name].get("geschlecht")})}
        if name == P.CB_STANDARD:
            return {"art": "chatterbox_standard", "quelle": "chatterbox", "status": "standard",
                    "kurz": "Chatterbox ohne Referenz"}
        return {"art": "unbekannt", "status": None, "kurz": ""}

    pool_cache = {}

    def pool(lg, engine):
        k = (lg, engine)
        if k not in pool_cache:
            namen = [n for n, s in reg.items() if s.get("status") != "abgelehnt" and vr.sichtbar_fuer(s, b.mandant, book_id, b.roh.get("reihe"))]
            namen += list(std) if engine == "gemini" else [P.CB_STANDARD]
            pool_cache[k] = {}
            for n in namen:
                ok, info, _g = P.nutzbar(n, lg, engine, reg, std)
                if ok:
                    pool_cache[k][n] = info.get("referenz")      # Chatterbox/Fish: Referenz-Clip DIESER Sprache
        return pool_cache[k]

    def kandidaten(lg, engine, merk, rolle, belegt, erz_name):
        out = []
        erz_f0 = (kurz(erz_name).get("grundton_hz") if erz_name else None)
        for n, ref in pool(lg, engine).items():
            k = kurz(n)
            x = {"name": n, "passung": vr.passung(merk, k["merkmale"]) if merk and k.get("merkmale") else None,
                 "grundton_hz": k.get("grundton_hz"), "geschlecht": k.get("geschlecht"), "kurz": k.get("kurz"),
                 "rufname": k.get("rufname"), "art": k["art"], "status": k.get("status"), "quelle": k.get("quelle"),
                 "casting": k.get("casting"), "referenz": ref,
                 "rolle_typ": k.get("rolle_typ"), "belegt": belegt.get(n), "probe": ref or _m410_probe(n, lg)}
            if rolle == "figur" and erz_name:
                if x["grundton_hz"] and erz_f0:
                    x["f0_abstand"] = round(abs(x["grundton_hz"] - erz_f0) / max(x["grundton_hz"], erz_f0), 3)
                if R:
                    t = T.abstand(dprof(n, lg), dprof(erz_name, lg), R) if dprof(n, lg) and dprof(erz_name, lg) \
                        else {"status": "unbekannt"}
                    x["d_status"], x["D"] = t.get("status"), t.get("D")
            out.append(x)
        out.sort(key=lambda x: (x["belegt"] is not None, -(x["passung"] if x["passung"] is not None else -1),
                                x["name"]))
        return out

    def befunde(e, rolle, inhalte):
        bf = []
        if not e.get("stimme"):
            bf.append("unbesetzt")
        elif not e.get("nutzbar"):
            bf.append("nicht_nutzbar")
        if e.get("quelle") == "neu":
            bf.append("neu")
        if e.get("passung") is not None and e["passung"] < float(rg["schwelle"]):
            bf.append("passung")
        if rolle == "figur":
            if e.get("grundton_ok") is False:
                bf.append("grundton")
            st = (e.get("trennung") or {}).get("status")
            if st in ("zu_nah", "knapp"):
                bf.append(st)
        return bf

    vorg_f, vorg_e, stat_fest = rg.get("figuren") or {}, rg.get("erzaehler") or {}, set(rg.get("statisten") or [])
    gruppen = []
    rollen = (c or {}).get("rollen") if schema_ok else None
    for lg in sorted(ziele):
        for st in sorted(ziele[lg]):
            bs = ((rollen or {}).get(lg) or {}).get(st)
            engine = (bs or {}).get("engine") or _FM.engine(roh, lg, st) or P.ENGINE[st]
            gr = {"lg": lg, "stufe": st, "engine": engine, "inhalte": ziele[lg][st], "vorhanden": bool(bs),
                  "adapter": (bs or {}).get("adapter"), "adapter_ok": (bs or {}).get("adapter_ok", True),
                  "adapter_grund": (bs or {}).get("adapter_grund"), "zeilen": [], "statisten": [],
                  "geschichten": (bs or {}).get("geschichten")}
            if not bs:
                gruppen.append(gr)
                continue
            erz = bs.get("erzaehler") or {}
            alle = [erz] + list(bs.get("ensemble") or [])
            fish_proben = {}
            if engine == "fish":
                from pipeline import fish_probe as _FP
                fish_proben = _FP.proben(book_id, lg)
            belegt = {}
            for e in alle:
                if e.get("stimme"):
                    belegt.setdefault(e["stimme"], e.get("figur"))
            doppelt = {s for s in belegt if sum(1 for e in alle if e.get("stimme") == s) > 1}
            for e in alle:
                rolle = e.get("rolle") or ("erzaehler" if e is erz else "figur")
                merk = (erz_sb.get("merkmale") if rolle == "erzaehler" else (je_sb.get(e.get("figur")) or {}).get("merkmale"))
                merk = vr.normalisieren(merk) if merk else None
                andere = {k: v for k, v in belegt.items() if k != e.get("stimme")}
                z = {k: e.get(k) for k in ("rolle", "figur", "stimme", "quelle", "passung", "grundton_hz", "archiv_status",
                                           "gemini_id", "referenz", "modell", "nutzbar", "grund", "gewicht", "anteil",
                                           "kurz", "name_lg", "trennung", "korrektur", "korrektur_protokoll",
                                           "grundton_ok", "grundton_grund", "design_prompt", "geschichten")}
                z["rolle"] = rolle
                z["befunde"] = befunde(e, rolle, gr["inhalte"]) + (["doppelt"] if e.get("stimme") in doppelt else [])
                z["stimme_info"] = kurz(e["stimme"]) if e.get("stimme") else None
                if z["stimme_info"]:
                    z["stimme_info"].pop("merkmale", None)
                ref = e.get("referenz") if engine in ("chatterbox", "fish") else None   # VC: genau der Referenz-Clip
                z["probe"] = ref if ref and os.path.isfile(os.path.join(BASE, ref)) else _m410_probe(e.get("stimme"), lg)
                z["merkmale"] = merk
                z["steckbrief"] = {k: (je_sb.get(e.get("figur")) or {}).get(k) for k in
                                   ("stimm_beschreibung_en", "auffaelligkeiten", "unterscheiden_von")} \
                    if rolle == "figur" else {k: erz_sb.get(k) for k in ("erzaehlform", "ich_figur", "genre_stimme",
                                                                         "stimm_beschreibung_en")}
                z["vorgabe"] = (vorg_e.get(lg) or vorg_e.get("*")) if rolle == "erzaehler" else vorg_f.get(e.get("figur"))
                z["design_prompt_werk"] = (rg.get("design_prompt") or {}).get(e.get("figur") if rolle == "figur" else "Erzaehler")
                z["kandidaten"] = kandidaten(lg, engine, merk, rolle, andere,
                                             erz.get("stimme") if rolle == "figur" else None)
                if engine in ("chatterbox", "fish"):         # Qwen-Design je Figur (CK 28.11.2026)
                    z["qwen"] = _QD.lesen(book_id, _QD.ERZAEHLER if rolle == "erzaehler" else e.get("figur"))
                if engine == "fish":                         # AP Fish-Regie 25.11.2026
                    z.update({k: e.get(k) for k in ("fish_grundhaltung", "fish_grundhaltung_quelle", "vc_ziel", "fish_id")})
                    z["grundhaltung_vorgabe"] = (rg.get("grundhaltung") or {}).get(e.get("figur")) if rolle == "figur" else None
                    pr = fish_proben.get(f"figur:{e.get('figur')}") or {}
                    z["fish_probe"] = {k: _rel_base(pr.get(k)) for k in ("fish", "vc")} if pr else None
                    z["fish_probe_text"] = pr.get("text")
                gr["zeilen"].append(z)
            for s in bs.get("statisten") or []:
                f = s.get("figur")
                merk = (je_sb.get(f) or {}).get("merkmale")
                merk = vr.normalisieren(merk) if merk else None
                gr["statisten"].append({"figur": f, "gewicht": s.get("gewicht"), "anteil": s.get("anteil"),
                                        "kurz": (je_sb.get(f) or {}).get("kurz"), "fest": f in stat_fest,
                                        "vorgabe": vorg_f.get(f), "merkmale": merk,
                                        "kandidaten": kandidaten(lg, engine, merk, "figur", belegt, erz.get("stimme"))})
            if engine == "fish":                             # Tonlagenabstand der VC-Ziele (Figur <-> Figur)
                import math as _ma
                fz = [z for z in gr["zeilen"] if z["rolle"] == "figur" and z.get("grundton_hz")]
                for z in fz:
                    best = min(((abs(12 * _ma.log2(z["grundton_hz"] / y["grundton_hz"])), y["figur"])
                                for y in fz if y is not z), default=None)
                    k = z.get("korrektur") or {}
                    z["vc_abstand"] = {"figur": best[1], "ht": round(best[0], 1)} if best else None
                    z["vc_abstand_korr_ht"] = k.get("tonhoehe_ht")
                gr["fish"] = True
            gruppen.append(gr)

    # Naehe je Stimmenpaar schon bei der Auswahl zeigen (CK 12.12.2026): dieselben Regeln wie Gate 410
    namen = sorted({n for p_ in pool_cache.values() for n in p_})
    eintrag = {n: {"name": n, "merkmale": kurz(n).get("merkmale"), "grundton_hz": kurz(n).get("grundton_hz")}
               for n in namen if n != P.CB_STANDARD}
    nahe = {}
    for i, a in enumerate(sorted(eintrag)):
        for b_ in sorted(eintrag)[i + 1:]:
            if not vr.unterscheidbar(eintrag[a], [eintrag[b_]], rg["f0_abstand"])[0]:
                nahe.setdefault(a, []).append(b_)
                nahe.setdefault(b_, []).append(a)
    trenn = {}                                      # {lg: {erzaehler: {stimme: zu_nah|knapp}}}, ok/unbekannt fehlen
    for lg in (sorted(ziele) if R and hoerspiel else []):
        for e_ in eintrag:
            for n in eintrag:
                if n != e_ and dprof(n, lg) and dprof(e_, lg):
                    s_ = T.abstand(dprof(n, lg), dprof(e_, lg), R).get("status")
                    if s_ in ("zu_nah", "knapp"):
                        trenn.setdefault(lg, {}).setdefault(e_, {})[n] = s_

    try:
        text, _n, _gek = P._text(data, b.quellsprache or config.SOURCE_LANGUAGE,
                                 int(rg["max_text"]) if hoerspiel else P.HOERBUCH_TEXT, hoerspiel) if data else ("", 0, False)
    except Exception:
        text = ""
    dp, muster = P.design_preis()
    fr = (c or {}).get("freigabe")
    fr = fr if isinstance(fr, dict) else {}                  # Altfassung: Freigabe als Text
    return {"vorhanden": bool(c), "schema_ok": schema_ok, "regie_fehlt": not data, "hoerspiel": hoerspiel,
            "ziele": ziele, "unbekannt": unbekannt, "gruppen": gruppen, "nahe": nahe, "trenn": trenn,
            "stimmen": _m410_stimmen(book_id) if schema_ok else None,
            "freigabe": {"wer": fr.get("wer"), "wann": fr.get("wann"), "gilt": P.freigegeben(c) if schema_ok else False,
                         "tor": (c or {}).get("tor")},
            "protokoll": ((c or {}).get("protokoll") or [])[-15:],
            "steckbriefe": {"vorhanden": bool(sb), "gerettet": bool(sb.get("_gerettet")), "herkunft": sb.get("_herkunft"),
                            "dialogzeilen": sb.get("_dialogzeilen"), "hinweise": sb.get("hinweise") or "",
                            "erzaehler": {k: erz_sb.get(k) for k in ("erzaehlform", "ich_figur", "genre_stimme",
                                                                     "merkmale", "stimm_beschreibung_en")},
                            "figuren": len(je_sb), "fremd": fremd, "fehlend": fehlend},
            "figuren210": figuren210,
            "regler": {k: rg[k] for k in ("schwelle", "f0_abstand", "max_ensemble", "min_anteil", "reihe_erbe",
                                          "geschichten")},
            "kapitel": P._kapitel(data),
            "standard": {k: P.REGLER_STD[k] for k in ("schwelle", "f0_abstand", "max_ensemble", "min_anteil")},
            "vorgaben": {"erzaehler": vorg_e, "figuren": vorg_f, "statisten": sorted(stat_fest),
                         "design_prompt": rg.get("design_prompt") or {}},
            "reihe": roh.get("reihe"), "teil": roh.get("teil"),
            "archiv": {"belegt": vr.belegte_plaetze(reg), "max": vr.MAX_STIMMEN},
            "grenzen": {"formant_min": T.FORMANT_MIN, "formant_max": T.FORMANT_MAX, "tonhoehe_max": T.TONHOEHE_MAX_HT},
            "trennregel": {k: R.get(k) for k in ("D_schwelle", "D_ziel", "version")} if R else {},
            "kosten": {"steckbriefe": round(P.kosten_schaetzen(len(text), rg.get("modell")), 4),
                       "design_stueck": dp, "design_muster": muster},
            "modell": rg.get("modell") or config.MODELS.get("caster"),
            "qwen_design": {"usd": _QD.SCHAETZUNG_USD, "seeds": _QD.SEEDS, "zusatz": _QD.ZUSATZ,
                            "sprachen": list(_QD.SPRACHEN), "min": _QD.PROMPT_MIN, "max": _QD.PROMPT_MAX}}


def _m410_argv(book_id, e, wer):
    from pipeline import s410_casting as P, voice_registry as vr
    b = bestellung.lesen(book_id)
    ziele, _u = P._ziele(b)
    if e.get("stimmen"):                                      # Stimmen automatisch erzeugen (CK 13.12.2026)
        return _m410_stimmen_argv(book_id, e["stimmen"], wer)
    reg, std = vr.laden(), P._standard()
    data = _m200_lesen(book_id, "400_regie.json") or {}
    profil = (data.get("meta") or {}).get("profile") or {}
    if not profil.get("characters"):
        profil = ((_m200_lesen(book_id, "210_profil.json") or {}).get("meta") or {}).get("profile") or profil
    figuren = set((profil.get("characters") or {}).keys())
    figuren |= set(_m410_figuren(P.laden(book_id), figuren))

    def stimme_ok(n, wo):
        if n == P.NEU or n in reg or n in std or n == P.CB_STANDARD:
            if n in reg and reg[n].get("status") == "abgelehnt":
                raise ValueError(f"{wo}: Stimme {n} im Archiv abgelehnt")
            if n in reg and not vr.sichtbar_fuer(reg[n], b.mandant, book_id, b.roh.get("reihe")):
                raise ValueError(f"{wo}: Stimme {n} ist fuer ein anderes Werk oder einen anderen Mandanten reserviert")
            return n
        raise ValueError(f"{wo}: Stimme {n!r} nicht im Archiv")

    def fig_ok(f):
        f = str(f).strip()
        if f not in figuren:
            raise ValueError(f"Figur {f!r} steht weder in der Besetzung 410 noch in der Figurenliste 210")
        if any(ch in f for ch in "=:"):
            raise ValueError(f"Figur {f!r}: '=' oder ':' im Namen nicht erlaubt")
        return f
    qd = e.get("qwen_design")                                 # Stimme mit Qwen designen (CK 28.11.2026)
    if qd:
        from pipeline import qwen_design as QD
        art, fig = str(qd.get("art") or ""), str(qd.get("figur") or "").strip()
        if art not in ("entwerfen", "uebernehmen", "verwerfen"):
            raise ValueError("Qwen-Design: art entwerfen | uebernehmen | verwerfen")
        fig = fig if fig == QD.ERZAEHLER else fig_ok(fig)
        a = [PY, "-m", "pipeline.qwen_design", book_id, art, fig, "--wer", wer]
        if art == "entwerfen":
            a.append(f"--prompt={QD.prompt_voll(qd.get('prompt'))}")
            seeds = [int(x) for x in (qd.get("seeds") or QD.SEEDS)]
            if not 1 <= len(seeds) <= 6:
                raise ValueError("Qwen-Design: 1–6 Seeds")
            a.append(f"--seeds={','.join(map(str, seeds))}")
        elif art == "uebernehmen":
            a.append(f"--seed={int(qd.get('seed'))}")
        return a
    fp = e.get("fish_probe")                                  # Hoerprobe Fish (+ VC) statt 410-Lauf
    if fp:
        lg_p, fig_p = str(fp.get("lg") or ""), fig_ok(fp.get("figur"))
        if lg_p not in ziele:
            raise ValueError(f"Probe: Sprache {lg_p!r} ohne Casting")
        a = [PY, "-m", "pipeline.fish_probe", book_id, "figur", lg_p, fig_p, "--wer", wer]
        if fp.get("grundhaltung"):
            a.append(f"--grundhaltung={' '.join(str(fp['grundhaltung']).split())[:120]}")
        if fp.get("text"):
            a.append(f"--text={' '.join(str(fp['text']).split())[:400]}")
        if fp.get("vc"):
            a.append("--vc")
        return a
    a = [PY, "-m", "pipeline.s410_casting", book_id, "--wer", wer]
    aend, design = False, bool(e.get("design"))
    for lg, n in (e.get("erzaehler") or {}).items():
        if lg not in ziele:
            raise ValueError(f"Sprache {lg!r} hat keinen Erzaehler {sorted(ziele)}")
        n = str(n).strip()
        a.append(f"--erzaehler={lg}={'-' if n in ('', '-') else stimme_ok(n, 'Erzaehler ' + lg)}")
        design |= n == P.NEU
        aend = True
    for f, n in (e.get("figur") or {}).items():
        f, n = fig_ok(f), str(n).strip()
        if n in ("", "-"):
            a.append(f"--figur-weg={f}")
        else:
            a.append(f"--figur={f}={stimme_ok(n, f)}")
            design |= n == P.NEU
        aend = True
    for f in e.get("statist") or []:
        a.append(f"--statist={fig_ok(f)}")
        aend = True
    for f in e.get("statist_weg") or []:
        a.append(f"--statist-weg={fig_ok(f)}")
        aend = True
    for f, t in (e.get("design_prompt") or {}).items():
        f, t = str(f).strip(), " ".join(str(t).split())
        if f != "Erzaehler":
            f = fig_ok(f)
        if not 20 <= len(t) <= 1500:
            raise ValueError(f"Design-Prompt {f}: 20–1500 Zeichen")
        a.append(f"--design-prompt={f}={t}")
        aend = True
    for k, lo, hi, typ in (("schwelle", 0, 100, float), ("f0_abstand", 0.01, 0.5, float),
                           ("max_ensemble", 0, 40, int), ("min_anteil", 0, 100, float)):
        if e.get(k) not in (None, ""):
            x = typ(e[k])
            if not lo <= x <= hi:
                raise ValueError(f"{k} {lo}–{hi}")
            a.append(f"--{k.replace('_', '-')}={x:g}")
            aend = True
    if e.get("reihe_erbe") is not None:
        a.append("--mit-reihe" if e["reihe_erbe"] else "--ohne-reihe")
        aend = True
    from pipeline import fish_motor as _FM
    for f, t in (e.get("grundhaltung") or {}).items():         # Fish-Grundhaltung je Figur ('-' ohne, '' automatisch)
        f, t = fig_ok(f), " ".join(str(t).split())
        if t not in ("", "-") and not _FM.grundhaltung_ok(t):
            raise ValueError(f"Grundhaltung {f}: <= {_FM.GRUNDHALTUNG_MAX} Zeichen, ohne [ ] ;")
        a.append(f"--grundhaltung={f}={t}")
        aend = True
    if e.get("geschichten") is not None:
        gs = str(e["geschichten"]).replace(" ", "")
        if gs not in ("aus", "") and not P.geschichten_spec_ok(gs):
            raise ValueError("Geschichten: aus | kapitel | c001-c003,c004")
        a.append(f"--geschichten={gs or 'aus'}")
        aend = True
    from pipeline import trennung as T
    for key, wert in (e.get("korrektur") or {}).items():
        fig, _, lg = str(key).rpartition(":")
        fig_ok(fig)
        if lg not in ziele:
            raise ValueError(f"Korrektur {key}: Sprache {lg!r} ohne Casting")
        w = str(wert).strip()
        if w != "-":
            teile = [t.strip() for t in w.split(",")]
            ff, ht = float(teile[0]), float(teile[1]) if len(teile) > 1 and teile[1] else 0.0
            if not T.FORMANT_MIN <= ff <= T.FORMANT_MAX:
                raise ValueError(f"Korrektur {fig}: Formant {T.FORMANT_MIN}–{T.FORMANT_MAX}")
            if abs(ht) > T.TONHOEHE_MAX_HT:
                raise ValueError(f"Korrektur {fig}: Tonhoehe ±{T.TONHOEHE_MAX_HT} HT")
            w = f"{ff:g},{ht:g}"
        a.append(f"--korrektur={fig}:{lg}={w}")
    if e.get("neu_steckbriefe"):
        a.append("--neu-steckbriefe")
    if e.get("neu"):
        a.append("--neu")
    if design:
        a.append("--design")
    grund = " ".join(str(e.get("grund") or "").split())
    c = P.laden(book_id)
    if ((aend or e.get("neu")) and P.freigegeben(c) or e.get("korrektur") or e.get("neu")) and not grund:
        raise ValueError("Grund ist Pflicht (Casting freigegeben, Korrektur oder Neubesetzung – Protokoll)")
    if grund:
        a.append(f"--grund={grund}")
    if e.get("trocken"):
        if e.get("korrektur"):
            raise ValueError("Korrektur wird sofort geschrieben – Probe ohne Korrektur")
        a.append("--trocken")
    return a


MONITOR_DATEN["410"] = _m410_daten
MONITOR_SPEICHERN["410"] = _m410_argv


# ---- 420 Figuren-Lektorat (AP 09.12.2026; vorher Drehbuch-Monitor): Lesetext je Kapitel, Segmente farbig je Figur,
#      Begleitsatz grau; Figurenleiste mit Saetzen/Anteil/Anzeigename; Eingriffe Sprecher je Segment (auch alle
#      gleichen Faelle im Kapitel), Figuren zusammenlegen/aufteilen, "nur erwaehnt", Anzeigename waehlen/hart setzen.
def _m420_basis(book_id):
    from pipeline import s420_sprecher as P
    b = bestellung.lesen(book_id)
    data = _m200_lesen(book_id, "400_regie.json") or {}
    content = data.get("content") or {}
    sprech = (data.get("production") or {}).get("sprechtext") or {}
    src = b.quellsprache or config.SOURCE_LANGUAGE
    ziele = P._ziele(b)
    return b, data, content, sprech, src, ziele


def _m420_text(content, sprech, tid, lg):
    v = (sprech.get(tid) or {}).get(lg)
    return v if v is not None else str((content.get(tid) or {}).get(lg) or "")


def _m420_figuren(book_id, lg_liste):
    from pipeline import figuren as F
    tab = F.laden(book_id) or {}
    fest = F.fest_laden(book_id) if tab else {}
    out = []
    for f in tab.get("figuren") or []:
        hart = (fest.get("anzeige") or {}).get(f["id"]) or {}
        out.append({"id": f["id"], "name": f["name"], "aliase": f.get("aliase") or [], "spricht": bool(f.get("spricht")),
                    "geschlecht": f.get("geschlecht"), "rolle": f.get("rolle") or "", "beleg": f.get("beleg") or "",
                    "verwechslung": f.get("verwechslung") or [], "zusammengelegt": f.get("zusammengelegt") or [],
                    "herkunft": f.get("herkunft") or "210",
                    "anzeige": {lg: F.anzeige(f, lg) for lg in lg_liste},
                    "anzeige_quelle": {lg: F.anzeige_von(f, lg, hart)[1] for lg in lg_liste},
                    "anzeige_fest": {lg: v for lg, v in hart.items()},
                    "vorschlag": f.get("anzeige_vorschlag") or {}})
    return tab, out, (fest.get("protokoll") or [])[-20:]


def _m420_daten(book_id):
    from pipeline import s420_sprecher as P, figuren as F
    b, data, content, sprech, src, ziele = _m420_basis(book_id)
    rg = P._regler(b.roh or {})
    aus = P.laden(book_id) or {}
    saetze = aus.get("saetze") or {}
    korr = P._json(P.korr_pfad(book_id), {}) or {}
    drama = rg["drama"] if rg["drama"] is not None else (data.get("meta") or {}).get("modus") == "drama"
    tab, figs, proto = _m420_figuren(book_id, sorted(ziele))
    idx = F.Index.aus(tab)
    mehr = [m["alias"] for m in tab.get("mehrdeutig") or []]
    mehr_re = re.compile("|".join(r"(?<!\w)" + re.escape(a) + r"(?!\w)" for a in mehr), re.I) if mehr else None
    pruef = _m200_lesen(book_id, "420_pruefung.json") or {}
    widers = {lg: {x["id"] for x in (pruef.get(lg) or {}).get("widerspruch") or []} for lg in ziele}
    sprachen = {}
    for lg, stufe in sorted(ziele.items()):
        befunde, anteil, saetze_n, zeichen, vorher = [], {}, {}, 0, None
        for t in sorted(t for t, v in saetze.items() if lg in v):
            r = saetze[t][lg]
            seg = r.get("seg") or []
            fids = [x.get("f") or (idx.id(x["s"]) if x["s"] != P.ERZ else None) for x in seg]
            spr = sorted({i for i in fids if i})
            arten = []
            if any(x.get("u") for x in seg):
                arten.append("unsicher")
            if r.get("rf"):
                arten.append("rueckfall")
            if r.get("pruefen") or any(x.get("p") for x in seg):
                arten.append("pruefen")
            if "grenze_unklar" in (r.get("pruefen") or []) and r.get("q") != "manuell":
                arten.append("grenze")
            if r.get("q") == "manuell":
                arten.append("manuell")
            if t in widers.get(lg, set()):
                arten.append("widerspruch")
            if any(i and not (idx.figuren.get(i) or {}).get("spricht", True) for i in fids):
                arten.append("nur_erwaehnt")
            text = _m420_text(content, sprech, t, lg)
            ref = str((content.get(t) or {}).get(src) or "") if src != lg else ""
            if mehr_re and spr and (mehr_re.search(text) or (ref and mehr_re.search(ref))):
                arten.append("mehrdeutig")
            begleit = any(x["s"] == P.ERZ and re.search(r"\w", x["t"]) for x in seg)
            if spr and not begleit and vorher and set(spr) != set(vorher) and t[:4] == (befunde[-1]["id"][:4] if befunde else ""):
                arten.append("wechsel")
            if spr:
                vorher = spr
            for x, i in zip(seg, fids):
                if i:
                    anteil[i] = anteil.get(i, 0) + len(x["t"])
            for i in spr:
                saetze_n[i] = saetze_n.get(i, 0) + 1
            zeichen += len(text)
            befunde.append({"id": t, "kapitel": t[:4], "arten": arten, "sprecher": spr, "q": r.get("q")})
        ges = sum(anteil.values()) or 1
        n_rede = sum(1 for x in befunde if x["sprecher"])
        sprachen[lg] = {"stufe": stufe, "referenz": src if src != lg else None, "befunde": befunde,
                        "saetze": saetze_n, "anteil": {k: round(100 * v / ges, 1) for k, v in anteil.items()},
                        "zaehler": {a: sum(1 for x in befunde if a in x["arten"]) for a in
                                    ("unsicher", "rueckfall", "pruefen", "grenze", "mehrdeutig", "wechsel", "widerspruch",
                                     "nur_erwaehnt", "manuell")},
                        "korrekturen": sorted(k for k in (korr.get(lg) or {})),
                        "kosten_neu": round(P.kosten_schaetzen(zeichen, n_rede, 1, rg["modell"], rg["teil"]), 4),
                        "kosten_satz": round(P.kosten_schaetzen(zeichen / n_rede, 1, 1, rg["modell"], 1), 5) if n_rede else 0.0}
    kap = []
    for t in content:
        if t[:4] not in kap:
            kap.append(t[:4])
    meta = aus.get("meta") or {}
    return {"vorhanden": bool(aus), "schema": aus.get("schema", 1), "regie_fehlt": not data, "ziele": ziele,
            "quelle": src, "drama": drama, "drama_regler": rg["drama"], "modell": rg["modell"] or config.MODELS.get("caster"),
            "regler": {k: rg[k] for k in ("rueckfall_max", "unsicher_max", "konsistenz_min")},
            "standard": {k: P.REGLER_STD[k] for k in ("rueckfall_max", "unsicher_max", "konsistenz_min")},
            "figurentabelle": bool(tab.get("figuren")), "figuren": figs, "mehrdeutig": tab.get("mehrdeutig") or [],
            "figuren_modell": tab.get("modell"), "protokoll": proto, "kapitel": kap,
            "je_sprache": meta.get("je_sprache") or {}, "datum": aus.get("datum"), "sprachen": sprachen}


def _m420_teil(book_id, q):
    """?lang=LG&kap=c001 (ganzes Kapitel als Lesetext) bzw. &ids=a,b -> Saetze mit Typ, Text, Segmenten, Referenz."""
    from pipeline import s420_sprecher as P, figuren as F
    b, data, content, sprech, src, ziele = _m420_basis(book_id)
    lg = q.get("lang") or ""
    if lg not in ziele:
        raise ValueError(f"Hoerspiel-Sprache {lg!r} nicht bestellt")
    saetze = (P.laden(book_id) or {}).get("saetze") or {}
    korr = (P._json(P.korr_pfad(book_id), {}) or {}).get(lg) or {}
    idx = F.Index.aus(F.laden(book_id) or {})
    kap = q.get("kap") or ""
    if kap:
        if not re.fullmatch(r"c\d{3}", kap):
            raise ValueError("Kapitel cNNN")
        ids = [t for t in content if t.startswith(kap)]
    else:
        ids = [x for x in (q.get("ids") or "").split(",") if x in content][:80]
    out = []
    for t in ids:
        e = content.get(t) or {}
        typ = e.get("type")
        if typ in ("p", "h") and kap:
            out.append({"id": t, "typ": typ, "text": str(e.get(lg) or "") if typ == "h" else ""})
            continue
        if typ not in P.TYPEN:
            continue
        r = (saetze.get(t) or {}).get(lg) or {}
        text = _m420_text(content, sprech, t, lg)
        seg = [dict(x, f=x.get("f") or (idx.id(x["s"]) if x["s"] != P.ERZ else None)) for x in r.get("seg") or []]
        out.append({"id": t, "typ": typ, "text": text, "seg": seg or None, "q": r.get("q"), "rf": r.get("rf"),
                    "pruefen": r.get("pruefen") or [], "unbekannt": r.get("unbekannt") or [],
                    "ref_text": str(e.get(src) or "") if src != lg else "", "korrektur": t in korr})
    return {"saetze": out}


def _m420_argv(book_id, e, wer):
    import json as _j
    from pipeline import s420_sprecher as P, figuren as F
    b, data, content, sprech, src, ziele = _m420_basis(book_id)
    a = [PY, "-m", "pipeline.s420_sprecher", book_id, "--wer", wer]
    idx = F.Index.aus(F.laden(book_id) or {})
    ids_ok = lambda i: i in idx.figuren or i in idx.umleitung
    # Figuren-Eingriffe (210_figuren_fest.json, gelten auch fuer Folgeteile der Reihe)
    for fid, je in (e.get("anzeige") or {}).items():
        if not ids_ok(fid):
            raise ValueError(f"Figur {fid!r} unbekannt")
        for lg, name in (je or {}).items():
            if not re.fullmatch(r"[a-z]{2}", lg) or len(str(name or "")) > 80:
                raise ValueError("Anzeigename: Sprache aa, Name <= 80 Zeichen")
            a.append(f"--anzeige={fid}:{lg}={str(name or '').strip()}")
    for weg, ziel in (e.get("zusammen") or {}).items():
        if not ids_ok(weg) or not ids_ok(ziel) or weg == ziel:
            raise ValueError(f"Zusammenlegen {weg!r} -> {ziel!r} ungueltig")
        a.append(f"--zusammen={weg}={ziel}")
    for x in e.get("aufteilen") or []:
        fid, name = x.get("id"), str(x.get("name") or "").strip()
        al = [str(s).strip() for s in x.get("aliase") or [] if str(s).strip() and "|" not in str(s)]
        if not ids_ok(fid) or not name or ":" in name:
            raise ValueError("Aufteilen: Figur und Name (ohne ':') noetig")
        a.append(f"--aufteilen={fid}={name}:{'|'.join(al)}")
    for fid, v in (e.get("spricht") or {}).items():
        if not ids_ok(fid):
            raise ValueError(f"Figur {fid!r} unbekannt")
        a.append(f"--{'spricht' if v else 'nur-erwaehnt'}={fid}")
    seg, weg = e.get("segmente") or {}, e.get("korrektur_weg") or []
    if seg or weg:
        lg = e.get("lang")
        if lg not in ziele:
            raise ValueError(f"Hoerspiel-Sprache {lg!r} nicht bestellt {sorted(ziele)}")
        a.append(f"--lang={lg}")
        for t, l in seg.items():
            if not re.fullmatch(r"c\d+_\d+_[a-z]+", t) or t not in content:
                raise ValueError(f"Satz-ID {t!r} unbekannt")
            l = [{"t": str(x.get("t") or ""), "s": str(x.get("s") or "")} for x in l or []]
            if not l or any(not x["t"].strip() for x in l):
                raise ValueError(f"{t}: leeres Segment")
            fremd = sorted({x["s"] for x in l if x["s"] != P.ERZ and not ids_ok(x["s"])})
            if fremd:
                raise ValueError(f"{t}: Sprecher nicht in der Figurentabelle: {', '.join(fremd)}")
            if not P.rekonstruiert(l, _m420_text(content, sprech, t, lg)):
                raise ValueError(f"{t}: Segmente ergeben nicht den Satz")
            a.append(f"--segmente={t}={_j.dumps(l, ensure_ascii=False)}")
        for t in weg:
            a.append(f"--korrektur-weg={t}")
    if e.get("trocken") and (seg or weg or e.get("anzeige") or e.get("zusammen") or e.get("aufteilen") or e.get("spricht")):
        raise ValueError("Korrekturen werden sofort geschrieben – Probe nur fuer Regler")
    for t in e.get("satz") or []:
        if t not in content:
            raise ValueError(f"Satz-ID {t!r} unbekannt")
        a.append(f"--satz={t}")
    kap = [k for k in e.get("kapitel") or [] if k]
    if kap:
        if any(not re.fullmatch(r"c\d{3}", k) for k in kap):
            raise ValueError("Kapitel cNNN")
        a.append("--kapitel=" + ",".join(kap))
    for k, flag in (("rueckfall_max", "--rueckfall-max"), ("unsicher_max", "--unsicher-max"),
                    ("konsistenz_min", "--konsistenz-min")):
        if e.get(k) not in (None, ""):
            x = float(e[k])
            if not 0 <= x <= 1:
                raise ValueError(f"{k} 0–1")
            a.append(f"{flag}={x:g}")
    if e.get("drama") is not None:
        if e["drama"] not in ("an", "aus", "auto"):
            raise ValueError("drama an|aus|auto")
        a.append(f"--drama={e['drama']}")
    if e.get("neu"):
        a.append("--neu")
    if e.get("trocken"):
        a.append("--trocken")
    return a


MONITOR_DATEN["420"] = _m420_daten
MONITOR_SPEICHERN["420"] = _m420_argv
MONITOR_TEIL["420"] = _m420_teil


# ---- 500 Vertonung (Steckbrief GATE_MONITORE 500/510: Kostenfreigabe je Sprache; Hoerliste abspielen/neu/annehmen;
#      Probe N Saetze; Regler Budget + Pruefschwellen je Werk; Technik nicht im Monitor)
def _m500_daten(book_id):
    import contextlib as _cl
    import io as _io
    from pipeline import s500_vertonung_gemini as P
    b = bestellung.lesen(book_id)
    if kette.ist_neu(b.roh):
        return _m500n_daten(book_id, b)
    roh = b.roh or {}
    rg = P._regler(roh)
    ordner = config.book_dir(book_id)
    plan_fehler, g = None, None
    try:
        with _cl.redirect_stdout(_io.StringIO()):
            g = P.run(book_id, wer="monitor", trocken=True)
    except Exception as e:                                   # Monitor zeigt trotzdem Manifest/Hoerliste
        plan_fehler = f"{type(e).__name__}: {e}"
    met = (g.metriken if g else {}) or {}
    pruef = (getattr(g, "pruef", None) if g else None) or _m200_lesen(book_id, "500_pruefung.json") or {}
    man = (_m200_lesen(book_id, "500_vertonung.json") or {}).get("eintraege") or {}
    ent = P._json(P.entscheidungen_pfad(book_id), {}) or {}
    data = _m200_lesen(book_id, "400_regie.json") or {}
    sprech = (data.get("production") or {}).get("sprechtext") or {}

    def rel(datei):
        if not datei:
            return None
        q = os.path.relpath(os.path.join(ordner, datei), BASE)
        return None if q.startswith("..") else q.replace("\\", "/")
    sprachen = {}
    kj = met.get("kosten_je_sprache") or {}
    for lg, st in (met.get("audiosprachen") or {}).items():
        js = (met.get("je_sprache") or {}).get(lg) or {}
        p = pruef.get(lg) or {}
        eint = {k.split("/", 1)[1]: e for k, e in man.items() if k.startswith(lg + "/")}
        q = {}
        for e in eint.values():
            q[e.get("q") or "?"] = q.get(e.get("q") or "?", 0) + 1

        def zeile(x, art):
            e = eint.get(x["id"]) or {}
            st_ = ((sprech.get(x["id"]) or {}).get(lg)) or x.get("text") or ""
            usd, blk = P.kosten(e.get("engine") or "gemini", len(st_)), None
            if e.get("engine") == "fish" and e.get("block"):  # Fish vertont den ganzen Block (26.11.2026)
                from pipeline import fish_motor
                blk = e["block"]
                by = (man.get(f"{lg}/_fish/{blk}") or {}).get("bytes") or len(st_.encode("utf-8"))
                usd = round(by / 1e6 * float(getattr(config, "FISH_USD_JE_MIO_BYTES", 15.0)), 6)
            return dict(x, art=art, audio=rel(e.get("datei") or x.get("datei")), engine=e.get("engine"),
                        sprechtext=st_, usd_neu=usd, block=blk)
        liste = ([zeile(x, "auffaellig") for x in p.get("auffaellig") or []]
                 + [zeile(x, "leer") for x in p.get("leer") or []]
                 + [zeile(x, "angenommen") for x in p.get("angenommen") or []])
        ids = {x["id"] for x in liste}
        liste += [zeile(x, "probe") for x in p.get("probe") or [] if x["id"] not in ids]
        stimme = js.get("stimme") or p.get("stimme")
        fish_bl = [dict(x, audio=rel(x.get("datei"))) for x in p.get("bloecke") or []]
        fweg = None                                            # Weiche api/modal (AP Fish-Modal 25.11.2026)
        if (js.get("engine") or p.get("engine") or (kj.get(lg) or {}).get("engine")) == "fish":
            from pipeline import fish_motor as _FM
            k_ = kj.get(lg) or {}
            stopp = next((x for x in (g.pruefungen if g else []) if x["name"] == f"weg_{lg}" and not x["ok"]), None)
            fweg = {"weg": k_.get("weg") or (js.get("weg")), "grund": k_.get("grund") or js.get("weg_grund"),
                    "wahl": _FM.weg_roh(roh, lg), "modal": k_.get("modal"), "stopp": stopp["text"] if stopp else None,
                    "modal_frei": bool(getattr(config, "FISH_MODAL_FREI", False)),
                    "schwelle": int(getattr(config, "FISH_MODAL_AB_ZEICHEN", 60000)), "kundenwerk": _FM.ist_kundenwerk(b),
                    "letzter_modal_lauf": js.get("modal_bericht")}
        sprachen[lg] = {"fish_weg": fweg, "motor": "fish" if (js.get("engine") or p.get("engine")) == "fish" else "gemini/chatterbox",
                        "bloecke": fish_bl, "fish_modell": js.get("modell"), "quelle": p.get("quelle"),
                        "stufen": st, "engine": js.get("engine") or p.get("engine") or (kj.get(lg) or {}).get("engine"),
                        "stimme": stimme, "stimme_probe": _m410_probe(stimme, lg),
                        "einheiten": js.get("einheiten"), "im_manifest": len(eint), "herkunft": q,
                        "dauer_s": round(sum(float(e.get("dauer") or 0) for e in eint.values()), 1),
                        "fehlt": len(p.get("fehlt") or []), "veraltet": len(p.get("veraltet") or []),
                        "fallback_bloecke": len(p.get("fallback_bloecke") or []),
                        "offen": kj.get(lg) or {"saetze": 0, "zeichen": 0, "usd": 0.0},
                        "hoerliste": liste,
                        "angenommen": [x for x in liste if x["art"] == "angenommen"]}
    fr = (P._json(os.path.join(config.work_dir(book_id), "500_kosten.json"), {}) or {}).get("freigaben") or []
    return {"plan_fehler": plan_fehler, "mandant": b.mandant_art, "budget": float(rg["budget"]),
            "kosten_offen": met.get("kosten_usd"), "sprachen": sprachen, "freigaben": fr[-10:],
            "regler": {k: rg[k] for k in ("budget", "auffaellig_max", "dauer_min", "dauer_max", "versuche", "parallel")},
            "standard": {k: P.REGLER_STD[k] for k in ("budget", "auffaellig_max", "dauer_min", "dauer_max", "versuche",
                                                      "parallel")},
            "gruende_probe": (g.ergebnis or {}).get("gruende", []) if g else [],
            "hinweise_probe": (g.ergebnis or {}).get("hinweise", []) if g else []}


def _m500_argv(book_id, e, wer):
    import re as _re
    from pipeline import s500_vertonung_gemini as P
    b = bestellung.lesen(book_id)
    if kette.ist_neu(b.roh):
        return _m500n_argv(book_id, b, e, wer)
    audio = list(P._stufen(b))
    data = _m200_lesen(book_id, "400_regie.json") or {}
    ids_ok = set(data.get("content") or {}) | {a.get("id") for l in (data.get("ansagen") or {}).values()
                                              for a in l if isinstance(a, dict)}
    a = [PY, "-m", "pipeline.s500_vertonung_gemini", book_id, "--wer", wer]
    lg = e.get("lang")
    if lg is not None and lg not in audio:
        raise ValueError(f"Audiosprache {lg!r} nicht bestellt {audio}")
    import json
    sh = e.get("schnitt")
    if sh:                                               # Schnitt-Monitor: Kanten eines Blocks von Hand (05.12.2026)
        if sh.get("lg") not in audio or not _re.fullmatch(r"[\w-]+", str(sh.get("block") or "")):
            raise ValueError("Schnitt: Sprache/Block ungueltig")
        g = [float(x) for x in sh.get("grenzen") or []]
        # gleiche Kanten erlaubt (stummer Satz, Laenge 0 – Thief Satz 33/34 "Zobeid repeats:", CK 08.12.2026)
        if not g or any(b_ < a_ for a_, b_ in zip(g, g[1:])) or g[0] <= 0:
            raise ValueError("Schnitt: Kanten duerfen nicht fallen")
        pd_ = os.path.join(config.work_dir(book_id), "_editor")
        os.makedirs(pd_, exist_ok=True)
        pf = os.path.join(pd_, "500_schnitt.json")
        with open(pf, "w", encoding="utf-8") as f:
            json.dump({"lg": sh["lg"], "block": sh["block"], "grenzen": g}, f)
        return [PY, "-m", "pipeline.s500_vertonung_gemini", book_id, "--wer", wer, f"--lang={sh['lg']}",
                f"--schnitt-hand={pf}"]
    if lg:
        a.append(f"--lang={lg}")

    def tid_ok(t):
        if t not in ids_ok or not _re.fullmatch(r"[\w-]+", t):
            raise ValueError(f"Satz-ID {t!r} unbekannt")
        return t
    an = e.get("annehmen") or []
    if an:
        if not lg:
            raise ValueError("Annehmen braucht die Sprache")
        grund = " ".join(str(e.get("grund") or "").split())
        if not grund:
            raise ValueError("Annehmen braucht einen Grund")
        if e.get("trocken"):
            raise ValueError("Annehmen wird sofort geschrieben – Probe ohne Annehmen")
        a += [f"--annehmen={tid_ok(t)}" for t in an] + [f"--grund={grund}"]
    a += [f"--satz={tid_ok(t)}" for t in e.get("satz") or []]
    kap = e.get("kapitel") or []                         # 04.12.2026: Auswahl Kapitel im Monitor 500
    if kap:
        if any(not _re.fullmatch(r"c\d{3}", str(k)) for k in kap):
            raise ValueError("Kapitel: c001, c002 …")
        a.append("--kapitel=" + ",".join(kap))
    for k, v in (e.get("kosten_freigeben") or {}).items():
        if k not in audio:
            raise ValueError(f"Kostenfreigabe: Sprache {k!r} nicht bestellt")
        x = float(v)
        if not 0 <= x <= 500:
            raise ValueError("Kostenfreigabe 0–500 $")
        a.append(f"--kosten-freigeben={k}={x:g}")
    if e.get("probe") not in (None, ""):
        n = int(e["probe"])
        if not 1 <= n <= 20:
            raise ValueError("Probe 1–20 Saetze")
        a.append(f"--probe={n}")
    for k, lo, hi, typ in (("budget", 0, 500, float), ("auffaellig_max", 0, 1, float), ("dauer_min", 0.1, 1, float),
                           ("dauer_max", 1, 5, float), ("versuche", 0, 3, int), ("parallel", 1, 16, int)):
        if e.get(k) not in (None, ""):
            x = typ(e[k])
            if not lo <= x <= hi:
                raise ValueError(f"{k} {lo}–{hi}")
            a.append(f"--{k.replace('_', '-')}={x:g}")
    for k, v in (e.get("fish_weg") or {}).items():          # Motor fish: Weg manuell uebersteuern (book.json)
        from pipeline import fish_motor as _FM
        if k not in audio or v not in _FM.WEGE:
            raise ValueError(f"Fish-Weg {k}={v!r}: Sprache bestellt und {_FM.WEGE}")
        a.append(f"--fish-weg={k}={v}")
    if e.get("trocken"):
        a.append("--trocken")
    return a


def _m500_teil(book_id, q):
    """Schnitt-Monitor (05.12.2026): Block-Audio, Saetze, Whisper-Woerter und Kanten (von Hand, sonst automatisch)."""
    import json
    import re as _re
    from pipeline import s430_fish_regie as R, s503_vertonung_fish as F
    b = bestellung.lesen(book_id)
    if kette.ist_neu(b.roh):
        return _m500n_teil(book_id, b, q)
    if q.get("art") != "schnitt":
        raise ValueError("Teil: art=schnitt")
    lg, block = q.get("lg") or "", q.get("block") or ""
    if not _re.fullmatch(r"[a-z]{2}", lg) or not _re.fullmatch(r"[\w-]+", block):
        raise ValueError("Sprache/Block ungueltig")
    regie = (R.laden(book_id) or {}).get("sprachen", {}).get(lg) or {}
    bts = regie.get("beitraege") or []
    nr = next((b["block"] for b in bts if b["id"] == block), None)
    if nr is None:
        raise ValueError(f"Block {block} ({lg}) nicht in 430")
    blk = [b for b in bts if b["block"] == nr]
    wav = os.path.join(F.block_dir(book_id, lg), f"{block}.wav")
    js = wav[:-4] + ".json"
    if not (os.path.exists(wav) and os.path.exists(js)):
        raise ValueError(f"Block-Audio {block} ({lg}) fehlt – erst 500 vertonen")
    with open(js, encoding="utf-8") as f:
        o = json.load(f)
    man = (_m200_lesen(book_id, "500_vertonung.json") or {}).get("eintraege") or {}
    soll = (man.get(f"{lg}/_fish/{block}") or {}).get("eingang")
    hand = F.hand_laden(book_id).get(f"{lg}/{block}") or {}
    grenzen = hand.get("grenzen") if hand.get("soll") == soll and len(hand.get("grenzen") or []) == len(blk) - 1 \
        else None
    auto = None
    if o.get("whisper"):
        auto, _je, _tr = F.schnitt_whisper(blk, o["whisper"], F._lesen(wav), lg=lg)
        auto = F.kanten.gespeichert(wav, auto)                # 13.12.2026: mit MMS_FA nachgemessene Kanten
    if auto is None:
        auto = []
    pr = {}
    for t in {b["tid"] for b in blk}:
        e = man.get(f"{lg}/{t}") or {}
        pr[t] = {"pruefung": e.get("pruefung"), "q": e.get("q"), "gehoert": e.get("gehoert")}
    return {"lg": lg, "block": block, "audio": os.path.relpath(wav, BASE).replace("\\", "/"),
            "beitraege": [{"id": b["id"], "tid": b["tid"], "fig": b["fig"], "text": F._klartext(b["text"]),
                           **pr.get(b["tid"], {})} for b in blk],
            "whisper": [{"w": w["w"], "a": w["a"], "b": w["b"]} for w in o.get("whisper") or []],
            "grenzen": grenzen or auto, "auto": auto, "hand": bool(grenzen),
            "hand_wer": hand.get("wer") if grenzen else None, "hand_wann": hand.get("wann") if grenzen else None}


# ---- 500 neu: Audio-Produktion (book.json audio_produktion "neu"; Umbau 14.12.2026, pipeline/s500_produktion.py).
#      Altwerke sehen weiter den Monitor darueber. Schreiben geht nur ueber die Schalter der Stage.
def _m500n_daten(book_id, b):
    from pipeline import fish_motor, produktion_abschluss as A, produktion_fliessband as F
    from pipeline import produktion_saetze as SZ, produktion_vertrag as V, s500_produktion as P
    rg, ordner = P.regler(b.roh), config.book_dir(book_id)
    gates, fehler = _m5x_trocken(P, book_id)
    gates = gates or []
    je = {g.scope: g for g in gates}
    liste = (V._json(V.hoerliste_pfad(book_id)) or {}).get("eintraege") or []
    try:
        korr = SZ.korrekturen(book_id)
    except ValueError as x:
        korr, fehler = {"annahmen": {}, "wortzeiten": {}}, fehler or str(x)
    je_ziel = (V._json(V.wortbruecke_pfad(book_id)) or {}).get("je_ziel") or {}
    bruecke = {lg: x.get("anker_quote") for lg, x in je_ziel.items()}
    status500 = (status.laden(book_id)["stages"].get("500") or {}).get("teile") or {}
    rel = lambda d: _m5x_rel(ordner, d)
    sprachen, spuren = {}, {}
    for lg, spur in P.scopes(b):
        g = je.get(P.scope(lg, spur))
        e, r = getattr(g, "lauf", None) or (None, None)
        if not e:
            continue
        m = r["manifest"]
        if lg not in sprachen:
            bl, erz, vertont = [], e["stimmen"]["erzaehler"], 0
            for x in e["bloecke"]:
                w, n = r["je_block"][x["id"]]
                y = m.get(f"block/{x['id']}") or {}
                da = w != "synthese" or n > 0                  # Aufnahme zum jetzigen Text liegt vor
                vertont += da
                bl.append({"id": x["id"], "kapitel": x["kapitel"], "abschnitte": len(x["ids"]), "zeichen": len(x["text"]),
                           "stand": w, "versuche": y.get("versuche") or 0, "audio": rel(y.get("klang") or y.get("datei")) if da else None,
                           "dauer": y.get("dauer"), "abdeckung": y.get("abdeckung"), "befund": y.get("befund") or [],
                           "saetze_schlecht": len(y.get("satzbefund") or {}), "grenzen": bool(y.get("zeiten")) and da,
                           "usd_neu": round(r["motor"].kosten([x]) * P.PUFFER, 4)})
            sprachen[lg] = {
                "motor": e["motor"], "stimme": erz["stimme"], "stimme_probe": _m410_probe(erz["stimme"], lg),
                "tempo": F.tempo_fuer(e, rg), "bloecke": bl, "bloecke_quelle": e["bloecke_quelle"], "saetze": len(e["saetze"]),
                "vertont": vertont, "geprueft": sum(1 for x in bl if x["stand"] in ("fertig", "hoerliste")),
                "zurueck": sum(1 for x in bl if x["versuche"] > 1),
                "kosten": r["kosten"], "kosten_ist": r["kosten_ist"], "freigabe": r.get("freigabe"), "stopp": r["stopp"],
                "fish_wahl": fish_motor.weg_roh(b.roh, lg) if e["motor"]["engine"] == "fish" else None}
        alle = SZ.saetze_von(e, spur)
        eint = {s["id"]: m.get(f"{spur}/{s['id']}") or {} for s in alle}
        zeilen = []
        for x in liste:
            if (x["sprache"], x["spur"]) != (lg, spur):
                continue
            art = "block" if x["art"] == "block" else spur
            an = korr["annahmen"].get(f"{lg}/{art}/{x['id']}") if x["stand"] == "angenommen" else None
            zeilen.append({**x, "roh": rel(x.get("roh")), "endfassung": rel(x.get("endfassung")), "annahme": an,
                           "hart": x["art"] == "block" or bool(set(x["befund"]) & SZ.HART)})
        ids = {x["id"] for x in zeilen}
        hand = sorted(k.split("/")[2] for k in korr["wortzeiten"] if k.startswith(f"{lg}/{spur}/"))
        proben, gezeigt = [], {}
        for s in sorted(alle, key=lambda s: -len(s["sprechtext"])) if spur == "hoerspiel" else ():
            for fig in {p["fig"] for p in s["spannen"]} - {V.ERZ}:      # je Figur die drei laengsten Saetze
                if eint[s["id"]].get("datei") and gezeigt.get(fig, 0) < 3 and s["id"] not in ids:
                    gezeigt[fig] = gezeigt.get(fig, 0) + 1
                    proben.append({"fig": fig, "stimme": (e["stimmen"]["figuren"].get(fig) or {}).get("stimme"), "id": s["id"],
                                   "text": s["sprechtext"], "audio": rel(eint[s["id"]]["datei"])})
        kap = [dict(v, kapitel=k.split("/", 1)[1], lufs_aus=v.get("lufs") is not None and abs(v["lufs"] - rg["lufs"]) > rg["lufs_tol"] + 1e-6,
                    spitze_aus=v.get("peak") is not None and v["peak"] > rg["peak_max"] + 0.05)
               for k, v in sorted((m.meta.get("kapitel") or {}).items()) if k.startswith(spur + "/")]
        t = status500.get(P.scope(lg, spur)) or {}
        spuren[f"{lg}/{spur}"] = {
            "sprache": lg, "spur": spur, "saetze": len(alle), "geschnitten": sum(1 for x in eint.values() if x.get("messung")),
            "endfassung": sum(1 for x in eint.values() if x.get("datei")), "stand": t.get("zustand") or "offen",
            "gruende": t.get("gruende") or [], "dauer_min": round(sum(x.get("dauer") or 0 for x in eint.values()) / 60, 1),
            "liste": zeilen, "hand": hand, "kapitel": kap, "proben": sorted(proben, key=lambda x: x["fig"]),
            "kennzahlen": SZ.kennzahlen(e, m, rg, korr, spur) if any(x.get("messung") for x in eint.values()) else None}
    fr = (_m200_lesen(book_id, "500_kosten.json") or {}).get("freigaben") or []
    return {"neu": True, "plan_fehler": fehler, "mandant": b.mandant_art, "sprachen": sprachen, "spuren": spuren, "bruecke": bruecke,
            "regler": rg, "standard": P.REGLER_STD, "freigaben": fr[-10:],
            "gruende_probe": [f"{g.scope or 'alle'}: {t}" for g in gates for t in (g.ergebnis or {}).get("gruende", [])],
            "hinweise_probe": sorted({t for g in gates for t in (g.ergebnis or {}).get("hinweise", [])})}


def _m500n_teil(book_id, b, q):
    """?art=schnitt&lg&block -> Grenzen eines Blocks; ?art=satz&lg&spur&id -> Karaoke (Lesetext, Wortzeiten, Roh, Endfassung)."""
    from pipeline import produktion_saetze as SZ, produktion_vertrag as V, s500_produktion as P
    lg, spur = q.get("lg") or "", q.get("spur") or "hoerbuch"
    if (lg, spur) not in P.scopes(b):
        raise ValueError(f"{lg}/{spur} nicht bestellt")
    e, fe, _ = P.eingang(book_id, b, lg, P.regler(b.roh))
    if fe:
        raise ValueError(fe[0])
    m, korr, ordner = V.manifest_laden(book_id, lg), SZ.korrekturen(book_id), config.book_dir(book_id)
    if q.get("art") == "schnitt":
        z = SZ.grenzen_zeigen(e, m, q.get("block"), korr)
        bef = {s["tid"]: (m.get(f"hoerbuch/{s['tid']}") or {}).get("befund") or [] for s in z["stuecke"]}
        hand = bool(z["hand"]["schnitt"] or z["hand"]["abschnitte"])
        ein = [korr["schnitt"].get(f"{lg}/{q['block']}")] + [korr["abschnitte"].get(f"{lg}/{t}") for t in z["hand"]["abschnitte"]]
        wer = max((x for x in ein if x), key=lambda x: x["wann"], default={}) if hand else {}
        return {"neu": True, "lg": lg, "block": q["block"], "audio": _m5x_rel(ordner, z["datei"]), "whisper": z["woerter"],
                "beitraege": [{**s, "pruefung": "nicht_gehoert" if "nicht_gehoert" in bef[s["tid"]] else ", ".join(bef[s["tid"]]) or None}
                              for s in z["stuecke"]],
                "grenzen": z["grenzen"], "auto": z["auto"], "hand": hand, "hand_wer": wer.get("wer"), "hand_wann": wer.get("wann")}
    if q.get("art") != "satz":
        raise ValueError("Teil: art=schnitt|satz")
    s = next((s for s in SZ.saetze_von(e, spur) if s["id"] == q.get("id")), None)
    x = m.get(f"{spur}/{q.get('id')}")
    if not s or not x:
        raise ValueError(f"Satz {q.get('id')} ({lg}, {spur}) unbekannt oder noch nicht vertont")
    sp = x.get("sprache") or {}
    return {"id": s["id"], "block": x["block"], "tokens": s["lesetext"].split(), "sprechtext": s["sprechtext"], "tags": x["woerter"],
            "audio": _m5x_rel(ordner, x.get("datei")), "roh": _m5x_rel(ordner, x["roh"]["datei"]), "dauer": x["dauer"],
            "befund": x["befund"], "manuell": [w["i"] for w in x["woerter"] if w.get("manuell")], "erkannt": sp.get("text"),
            "erkannt_sprache": sp.get("top"), "cer": sp.get("cer"),
            "spannen": [{"fig": y["fig"], "a": y["a"], "b": y["b"]} for y in x.get("spannen") or []]}


def _m500n_argv(book_id, b, e, wer):
    """e: sprache [lg], kosten_freigeben {lg: usd}, neu {lg: [id]}, annehmen {"lg/spur|block": [id]}, grund,
    zeit {"lg/spur": {tid: {wort: [t0, t1]}}}, schnitt {lg, block, grenzen}, regler {name: wert|null}, fish_weg {lg: weg}, trocken."""
    import re as _re
    from pipeline import fish_motor, produktion_korrektur as KO, s500_produktion as P
    sc = P.scopes(b)
    audio = list(dict.fromkeys(lg for lg, _ in sc))
    a = [PY, "-m", "pipeline.s500_produktion", book_id, "--wer", wer]

    def lg_ok(lg):
        if lg not in audio:
            raise ValueError(f"Audiosprache {lg!r} nicht bestellt {audio}")
        return lg

    def id_ok(t):
        if not _re.fullmatch(r"[\w-]+", str(t)):
            raise ValueError(f"ID {t!r} ungueltig")
        return t
    betroffen, wahl = set(), [lg_ok(lg) for lg in e.get("sprache") or []]
    for lg, v in (e.get("kosten_freigeben") or {}).items():
        x = float(v)
        if not 0 <= x <= 500:
            raise ValueError("Kostenfreigabe 0–500 $")
        a.append(f"--kosten-freigeben={lg_ok(lg)}={x:g}")
    for lg, ids in (e.get("neu") or {}).items():
        a += [f"--neu={lg_ok(lg)}:{id_ok(t)}" for t in ids]
        betroffen |= {lg} if ids else set()
    schreibt = []
    for k, ids in (e.get("annehmen") or {}).items():
        lg, _, art = k.partition("/")
        if art != "block" and (lg, art) not in sc or lg_ok(lg) is None:
            raise ValueError(f"{k} nicht bestellt")
        schreibt += [f"--annehmen={lg}:{art}:{id_ok(t)}" for t in ids]
        betroffen |= {lg} if ids else set()
    if schreibt:
        grund = " ".join(str(e.get("grund") or "").split())
        if not grund:
            raise ValueError("Annehmen braucht einen Grund")
        schreibt.append(f"--grund={grund}")
    for k, saetze in (e.get("zeit") or {}).items():
        lg, _, spur = k.partition("/")
        if (lg, spur) not in sc:
            raise ValueError(f"{k} nicht bestellt")
        for t, ws in saetze.items():
            for i, v in ws.items():
                t0, t1 = float(v[0]), float(v[1])
                if not str(i).isdigit() or not 0 <= t0 < t1 <= 3600:
                    raise ValueError(f"Wortzeit {t}:{i} {t0}–{t1} ungueltig")
                schreibt.append(f"--zeit={lg}:{spur}:{id_ok(t)}:{int(i)}={t0:g},{t1:g}")
                betroffen.add(lg)
    if sh := e.get("schnitt"):
        g = [float(x) for x in sh.get("grenzen") or []]
        if not g or g[0] < 0 or any(y < x for x, y in zip(g, g[1:])):
            raise ValueError("Schnitt: Kanten duerfen nicht fallen")
        schreibt.append(f"--grenzen={lg_ok(sh.get('lg'))}:{id_ok(sh.get('block'))}=" + ",".join(f"{x:.3f}" for x in g))
        betroffen.add(sh["lg"])
    if rg := e.get("regler"):
        KO.regler_neu(b.roh, rg)                                # Bereich sofort pruefen, nicht erst im Lauf
        schreibt += [f"--regler={k}=" + ("standard" if v is None else str(v).lower() if isinstance(v, bool) else str(v))
                     for k, v in rg.items()]
    for lg, v in (e.get("fish_weg") or {}).items():
        if v not in fish_motor.WEGE:
            raise ValueError(f"Fish-Weg {lg}={v!r}: {fish_motor.WEGE}")
        schreibt.append(f"--fish-weg={lg_ok(lg)}={v}")
    if schreibt and e.get("trocken"):
        raise ValueError("Annahmen, Wortzeiten, Grenzen und Regler werden sofort geschrieben – Probe ohne sie")
    if betroffen and not wahl and not e.get("regler"):          # nur die Sprachen anfassen, um die es geht
        wahl = [lg for lg in audio if lg in betroffen | set(e.get("kosten_freigeben") or {})]
    a += schreibt + [f"--sprache={lg}" for lg in wahl]
    if sum(len(x) + 3 for x in a) > 30000:                      # Windows: hoechstens 32.767 Zeichen je Aufruf
        raise ValueError("Zu viele Aenderungen auf einmal – bitte in kleineren Schritten uebernehmen")
    if e.get("trocken"):
        a.append("--trocken")
    return a


MONITOR_TEIL["500"] = _m500_teil
MONITOR_DATEN["500"] = _m500_daten
MONITOR_SPEICHERN["500"] = _m500_argv


# ---- 430 Fish-Regie (AP Fish-Regie 25.11.2026): Beitragsliste je Kapitel (Figur, Text, Anweisung), Anweisung aendern,
#      Einzelbeitrag anhoeren (Fish-API-Probe); Regler Bloecke/Anweisungslaenge
def _rel_base(p):
    if not p:
        return None
    q = os.path.relpath(p, BASE)
    return None if q.startswith("..") or not os.path.isfile(os.path.join(BASE, q)) else q.replace("\\", "/")


def _m430_daten(book_id):
    from pipeline import s430_fish_regie as P, fish_motor as FM
    b = bestellung.lesen(book_id)
    rg = P._regler(b.roh or {})
    d = P.laden(book_id) or {}
    korr = P.korrekturen(book_id)
    ziele = P.ziele(b)
    sprachen = {}
    for lg, st in sorted(ziele.items()):
        v = (d.get("sprachen") or {}).get(lg) or {}
        bts = v.get("beitraege") or []
        kap = {}
        for x in bts:
            k = x["tid"][:4] if x.get("typ") != "ansage" else "ansage"
            e = kap.setdefault(k, {"kap": k, "beitraege": 0, "figuren": 0, "manuell": 0})
            e["beitraege"] += 1
            e["figuren"] += x["fig"] != "Erzaehler"
            e["manuell"] += bool(x.get("manuell"))
        art = v.get("art") or P.art(b, lg)
        figs = {}
        for x in bts:
            if x["fig"] != "Erzaehler":
                figs[x["fig"]] = figs.get(x["fig"], 0) + 1
        sprachen[lg] = {"stufe": st, "art": art, "kapitel": list(kap.values()), "figuren": figs,
                        "mit_anweisung": sum(1 for x in bts if x.get("anweisung")),
                        "bloecke": len(v.get("bloecke") or []),
                        "zeichen": sum(x.get("zeichen", 0) for x in v.get("bloecke") or []),
                        "usd_500": round(sum(FM.kosten_usd(P.block_text([y for y in bts if y["block"] == bl["nr"]]))
                                             for bl in v.get("bloecke") or []), 2),
                        "manuell": len(korr.get(lg) or {})}
    return {"vorhanden": bool(d), "datum": d.get("datum"), "ziele": ziele, "sprachen": sprachen,
            "regler": rg, "standard": dict(P.REGLER_STD), "werk_regler": P.werk_regler(b.roh or {}),
            "vokabular": {"stimmung": P.STIMMUNG, "nonverbal": P.NONVERBAL, "vortrag": P.VORTRAG},
            "motor": {lg: FM.motor(b.roh or {}, lg) for lg in b.audiosprachen()}}


def _m430_teil(book_id, q):
    from pipeline import s430_fish_regie as P, fish_probe as FP
    lg, kap = q.get("lg"), q.get("kap")
    d = P.laden(book_id) or {}
    bts = ((d.get("sprachen") or {}).get(lg) or {}).get("beitraege") or []
    pr = FP.proben(book_id, lg) if lg else {}
    out = []
    for x in bts:
        k = x["tid"][:4] if x.get("typ") != "ansage" else "ansage"
        if k != kap:
            continue
        p = (pr.get(f"beitrag:{x['id']}") or {})
        out.append({k2: x.get(k2) for k2 in ("id", "tid", "fig", "text", "text_fish", "anweisung", "moment", "block",
                                              "manuell", "absatz")}
                   | {"probe": _rel_base(p.get("fish")), "probe_text": p.get("text")})
    return {"lg": lg, "kap": kap, "beitraege": out}


def _m430_argv(book_id, e, wer):
    import re as _re
    from pipeline import s430_fish_regie as P
    b = bestellung.lesen(book_id)
    ziele = P.ziele(b)
    pr = e.get("probe")
    if pr:                                                     # Einzelbeitrag anhoeren (Fish-API, Cent-Betrag)
        lg = pr.get("lg")
        if lg not in ziele or not _re.fullmatch(r"[\w-]+", str(pr.get("id") or "")):
            raise ValueError("Probe: Sprache/Beitrag ungueltig")
        a = [PY, "-m", "pipeline.fish_probe", book_id, "beitrag", lg, pr["id"], "--wer", wer]
        if pr.get("anweisung") is not None:
            a.append(f"--anweisung={' '.join(str(pr['anweisung']).split())}")
        return a
    a = [PY, "-m", "pipeline.s430_fish_regie", book_id, "--wer", wer]
    rg = P._regler(b.roh or {})
    for lgid, t in (e.get("anweisung") or {}).items():
        lg, _, bid = str(lgid).partition("/")
        t = " ".join(str(t).split())
        if lg not in ziele or not _re.fullmatch(r"[\w-]+", bid):
            raise ValueError(f"Anweisung {lgid!r}: Sprache/Beitrag ungueltig")
        if t != "-" and len(t) > int(rg["anweisung_max"]):
            raise ValueError(f"Anweisung {bid}: > {rg['anweisung_max']} Zeichen")
        a.append(f"--anweisung={lg}/{bid}={t or '-'}")
    for k, lo, hi in (("block_min", 500, 5000), ("block_max", 500, 5000), ("anweisung_max", 50, 400)):
        if e.get(k) not in (None, ""):
            x = int(e[k])
            if not lo <= x <= hi:
                raise ValueError(f"{k} {lo}–{hi}")
            a.append(f"--{k.replace('_', '-')}={x}")
    if e.get("kapitel"):
        a.append(f"--kapitel={','.join(str(k) for k in e['kapitel'])}")
    if e.get("neu"):
        a.append("--neu")
    if e.get("trocken"):
        if e.get("anweisung"):
            raise ValueError("Anweisungen werden sofort geschrieben – Probe ohne sie")
        a.append("--trocken")
    return a


MONITOR_DATEN["430"] = _m430_daten
MONITOR_SPEICHERN["430"] = _m430_argv
MONITOR_TEIL["430"] = _m430_teil


# ---- 510 Hoerspiel-Overlay (Steckbrief GATE_MONITORE 500/510: Kostenfreigabe je Sprache; Hoerliste abspielen /
#      neu bauen / Erzaehlerfassung behalten / Schnittgrenze verschieben; Ensemble-Stichprobe je Figur; Probe N;
#      Regler Budget, auffaellig-max, Dauer, Versuche, Naht-dB, Ueberblendung (+ FA-/Stueck-Schwelle))
M510_REGLER = (("budget", 0, 500, float), ("auffaellig_max", 0, 1, float), ("dauer_min", 0.1, 1, float),
               ("dauer_max", 1, 5, float), ("versuche", 0, 3, int), ("naht_db", 0.5, 20, float),
               ("ueberblend_ms", 0, 100, int), ("fa_min", 0.1, 1, float), ("stueck_min", 0.01, 2, float),
               ("parallel", 1, 16, int))


def _m510_daten(book_id):
    import contextlib as _cl
    import io as _io
    from pipeline import s410_casting as C, s500_vertonung_gemini as P5, s510_hoerspiel_hybrid as P
    b = bestellung.lesen(book_id)
    rg = P._regler(b.roh or {})
    ordner = config.book_dir(book_id)
    plan_fehler, g = None, None
    try:
        with _cl.redirect_stdout(_io.StringIO()):
            g = P.run(book_id, wer="monitor", trocken=True)
    except Exception as e:
        plan_fehler = f"{type(e).__name__}: {e}"
    met = (g.metriken if g else {}) or {}
    pruef = (getattr(g, "pruef", None) if g else None) or _m200_lesen(book_id, "510_pruefung.json") or {}
    man = (_m200_lesen(book_id, "510_overlay.json") or {}).get("eintraege") or {}
    m5 = (_m200_lesen(book_id, "500_vertonung.json") or {}).get("eintraege") or {}
    ent = P.entscheidungen(book_id)
    spr = (_m200_lesen(book_id, "420_sprecher.json") or {}).get("saetze") or {}
    cast = C.laden(book_id) or {}

    def rel(datei):
        if not datei:
            return None
        q = os.path.relpath(os.path.join(ordner, datei) if not os.path.isabs(datei) else datei, BASE)
        return None if q.startswith("..") or not os.path.isfile(os.path.join(BASE, q)) else q.replace("\\", "/")

    def dauer(r):
        return round(P5.wav_dauer(os.path.join(BASE, r)) or 0, 2) if r else None
    sprachen = {}
    ziele = met.get("hoerspielsprachen") or {}
    for lg in sorted(set(ziele) | set(pruef)):
        stufe = ziele.get(lg)
        bs = (((cast.get("rollen") or {}).get(lg) or {}).get(stufe) or {}) if stufe else {}
        ens = {e["figur"]: e for e in bs.get("ensemble") or [] if e.get("figur")}
        js = (met.get("je_sprache") or {}).get(lg) or {}
        p = pruef.get(lg) or {}
        eint = {k.split("/", 1)[1]: e for k, e in man.items() if k.startswith(lg + "/")}
        q, n_fig = {}, {}
        for e in eint.values():
            q[e.get("q") or "?"] = q.get(e.get("q") or "?", 0) + 1
            for f in e.get("figuren") or []:
                n_fig[f] = n_fig.get(f, 0) + 1
        tdir = P.take_dir(book_id, lg)

        def detail(tid, art, grund=None, extra=None):
            e = eint.get(tid) or {}
            segs = ((spr.get(tid) or {}).get(lg) or {}).get("seg") or []
            prot = {str(x.get("k")): x for x in e.get("schnitt") or []}
            quellen = {}
            seg = []
            for k, x in enumerate(segs):
                qq = x.get("s") if x.get("s") in ens else "erz"
                if qq not in quellen:
                    r = rel((m5.get(f"{lg}/{tid}") or {}).get("datei")) if qq == "erz" else \
                        rel(os.path.join(tdir, f"{tid}__{qq}.wav"))
                    quellen[qq] = {"audio": r, "dauer": dauer(r)}
                pr = prot.get(str(k)) or {}
                seg.append({"k": k, "sprecher": x.get("s"), "q": qq, "t": x.get("t"), "a": pr.get("a"), "b": pr.get("b")})
            return dict({"id": tid, "art": art, "grund": grund if grund is not None else e.get("pruefung"),
                         "q": e.get("q"), "audio": rel(e.get("datei")), "dauer": e.get("dauer"),
                         "werte": e.get("werte"), "versuche": e.get("versuche"), "seg": seg, "quellen": quellen,
                         "behalten": ent["behalten"].get(f"{lg}/{tid}"), "grenzen": ent["grenzen"].get(f"{lg}/{tid}"),
                         "usd_neu": P5.kosten("gemini", sum(len(x["t"] or "") for x in seg if x["q"] != "erz"))},
                        **(extra or {}))
        liste, ids = [], set()
        for x in p.get("auffaellig") or []:
            liste.append(detail(x["id"], "auffaellig", x.get("grund"),
                                {"woerter": x.get("woerter"), "block": (m5.get(f"{lg}/{x['id']}") or {}).get("block")}))
        for x in p.get("probe") or []:
            if x["id"] not in {y["id"] for y in liste}:
                liste.append(detail(x["id"], "probe"))
        ids = {y["id"] for y in liste}
        for k in sorted(set(ent["behalten"]) | set(ent["grenzen"])):
            if k.startswith(lg + "/") and k.split("/", 1)[1] not in ids:
                t = k.split("/", 1)[1]
                liste.append(detail(t, "behalten" if k in ent["behalten"] else "grenze"))
                ids.add(t)
        stich = {f: [detail(x["id"], "stichprobe", extra={"figur": f}) for x in v]
                 for f, v in (p.get("stichprobe") or {}).items()}
        figuren = []
        for f in sorted(set(ens) & (set(n_fig) | set((js.get("figuren") or {})) | set(stich))):
            e = ens[f]
            figuren.append({"figur": f, "stimme": e.get("stimme"), "gemini_id": e.get("gemini_id"),
                            "korrektur": e.get("korrektur") or None, "saetze": n_fig.get(f, 0),
                            "probe": _m410_probe(e.get("stimme"), lg), "stichprobe": len(stich.get(f) or [])})
        erz = (bs.get("erzaehler") or {}).get("stimme") or p.get("erzaehler")
        fish_b = [dict(x, vorher=rel(x.get("vorher")), nachher=rel(x.get("nachher"))) for x in p.get("beitraege") or []] \
            if p.get("motor") == "fish" or bs.get("engine") == "fish" else []
        if bs.get("engine") == "fish":
            for f in figuren:
                f["vc_ziel"] = (ens.get(f["figur"]) or {}).get("vc_ziel")
                f["grundhaltung"] = (ens.get(f["figur"]) or {}).get("fish_grundhaltung")
        sprachen[lg] = {"motor": "fish" if bs.get("engine") == "fish" else "gemini", "fish_beitraege": fish_b,
                        "stufe": stufe, "erzaehler": erz, "erzaehler_probe": _m410_probe(erz, lg),
                        "saetze": js.get("saetze"), "im_manifest": len(eint), "herkunft": q,
                        "fehlt": max(len(p.get("fehlt") or []), (js.get("saetze") or 0) - len(eint)),
                        "veraltet": len(p.get("veraltet") or []),
                        "offen": (met.get("kosten_je_sprache") or {}).get(lg) or {"saetze": 0, "takes": 0,
                                                                                  "zeichen": 0, "usd": 0.0},
                        "figuren": figuren, "hoerliste": liste, "stichprobe": stich}
    fr = (P._json(os.path.join(config.work_dir(book_id), "510_kosten.json"), {}) or {}).get("freigaben") or []
    return {"plan_fehler": plan_fehler, "mandant": b.mandant_art, "budget": float(rg["budget"]),
            "kosten_offen": met.get("kosten_usd"), "sprachen": sprachen, "freigaben": fr[-10:],
            "regler": {k: rg[k] for k, *_ in M510_REGLER}, "standard": {k: P.REGLER_STD[k] for k, *_ in M510_REGLER},
            "gruende_probe": (g.ergebnis or {}).get("gruende", []) if g and g.ergebnis else [],
            "hinweise_probe": (g.ergebnis or {}).get("hinweise", []) if g and g.ergebnis else []}


def _m510_argv(book_id, e, wer):
    import re as _re
    from pipeline import s420_sprecher as S4
    b = bestellung.lesen(book_id)
    ziele = set(S4._ziele(b))
    spr = (_m200_lesen(book_id, "420_sprecher.json") or {}).get("saetze") or {}
    a = [PY, "-m", "pipeline.s510_hoerspiel_hybrid", book_id, "--wer", wer]
    lg = e.get("lang")
    if lg is not None and lg not in ziele:
        raise ValueError(f"Hoerspiel-Sprache {lg!r} nicht bestellt {sorted(ziele)}")

    def tid_ok(t):
        if t not in spr or not _re.fullmatch(r"[\w-]+", t):
            raise ValueError(f"Satz-ID {t!r} unbekannt")
        return t
    hl = [k for k in ("satz", "behalten", "bauen", "grenze") if e.get(k)]
    if hl and not lg:
        raise ValueError("Hoerliste braucht die Sprache")
    if lg:
        a.append(f"--lang={lg}")
    a += [f"--satz={tid_ok(t)}" for t in e.get("satz") or []]
    a += [f"--behalten={lg}/{tid_ok(t)}" for t in e.get("behalten") or []]
    a += [f"--bauen={lg}/{tid_ok(t)}" for t in e.get("bauen") or []]
    for t, ks in (e.get("grenze") or {}).items():
        tid_ok(t)
        if ks in (None, "weg"):
            a.append(f"--grenze={lg}/{t}:0=weg")
            continue
        for k, v in ks.items():
            if not str(k).isdigit():
                raise ValueError(f"Segment {k!r}")
            x0, x1 = float(v[0]), float(v[1])
            if not 0 <= x0 < x1 <= 600:
                raise ValueError(f"Grenze {t}:{k} {x0}–{x1} s ungueltig")
            a.append(f"--grenze={lg}/{t}:{int(k)}={x0:g}-{x1:g}")
    if (e.get("behalten") or e.get("bauen") or e.get("grenze")) and e.get("trocken"):
        raise ValueError("Hoerliste-Entscheidungen werden sofort geschrieben – Probe ohne sie")
    ko = e.get("korrektur") or {}                              # Korrektur je Figur (schreibt 410, Protokoll)
    if ko:
        if len(ko) > 1 or not lg:
            raise ValueError("Korrektur: je Lauf eine Figur und die Sprache")
        from pipeline import trennung as T
        fig, w = next(iter(ko.items()))
        w = str(w).strip()
        if w != "weg":
            t_ = [x.strip() for x in w.split(",")]
            ff, ht = float(t_[0]), float(t_[1]) if len(t_) > 1 and t_[1] else 0.0
            if not T.FORMANT_MIN <= ff <= T.FORMANT_MAX or abs(ht) > T.TONHOEHE_MAX_HT:
                raise ValueError(f"Korrektur {fig}: Formant {T.FORMANT_MIN}–{T.FORMANT_MAX}, Tonhoehe ±{T.TONHOEHE_MAX_HT} HT")
            w = f"{ff:g},{ht:g}"
        grund = " ".join(str(e.get("grund") or "").split())
        if not grund:
            raise ValueError("Korrektur braucht einen Grund")
        a += [f"--korrektur={fig}:{lg}={w}", f"--grund={grund}"]
    for k, v in (e.get("kosten_freigeben") or {}).items():
        if k not in ziele:
            raise ValueError(f"Kostenfreigabe: Sprache {k!r} nicht bestellt")
        x = float(v)
        if not 0 <= x <= 500:
            raise ValueError("Kostenfreigabe 0–500 $")
        a.append(f"--kosten-freigeben={k}={x:g}")
    if e.get("probe") not in (None, ""):
        n = int(e["probe"])
        if not 1 <= n <= 20:
            raise ValueError("Probe 1–20 Saetze")
        a.append(f"--probe={n}")
    for k, lo, hi, typ in M510_REGLER:
        if e.get(k) not in (None, ""):
            x = typ(e[k])
            if not lo <= x <= hi:
                raise ValueError(f"{k} {lo}–{hi}")
            a.append(f"--{'ueberblend' if k == 'ueberblend_ms' else k.replace('_', '-')}={x:g}")
    if e.get("trocken"):
        a.append("--trocken")
    return a


MONITOR_DATEN["510"] = _m510_daten
MONITOR_SPEICHERN["510"] = _m510_argv


# ---- gemeinsame Helfer 530/520
def _m5x_trocken(mod, book_id):
    import contextlib as _cl
    import io as _io
    try:
        with _cl.redirect_stdout(_io.StringIO()):
            return mod.run(book_id, wer="monitor", trocken=True), None
    except Exception as e:
        return None, f"{type(e).__name__}: {e}"


def _m5x_rel(ordner, datei):
    if not datei:
        return None
    p = datei if os.path.isabs(datei) else os.path.join(ordner, datei)
    q = os.path.relpath(p, BASE)
    return None if q.startswith("..") or not os.path.isfile(p) else q.replace("\\", "/")


def _m5x_zahl(e, felder, a):
    for k, lo, hi, typ in felder:
        if e.get(k) not in (None, ""):
            x = typ(e[k])
            if not lo <= x <= hi:
                raise ValueError(f"{k} {lo}–{hi}")
            a.append(f"--{k.replace('_', '-')}={x:g}")


# ---- 530 Wortzeiten + 535 Wortbruecke (Steckbrief GATE_MONITORE 530: Karaoke-Vorschau je Satz; neu messen (--satz) +
#      Wortgrenze setzen (--zeit); Regler Pruefschwellen + Interpolation; --fa/--wiederholen nicht im Monitor)
M530_REGLER = (("lautwoerter_min", 0.5, 1, float), ("anker_min", 0.5, 1, float), ("wortdauer_min", 0, 1, float),
               ("wortdauer_max", 0.5, 10, float), ("unplausibel_max", 0, 1, float), ("toleranz_s", 0, 1, float))


def _m530_daten(book_id):
    import json as _j
    from pipeline import s530_wortzeiten as P
    b = bestellung.lesen(book_id)
    rg = P._regler(b.roh or {})
    g, fehler = _m5x_trocken(P, book_id)
    met = (g.metriken if g else {}) or {}
    pruef = P._json(P.pruef_pfad(book_id), {}) or {}
    korr = P._json(P.korr_pfad(book_id), {}) or {}
    spuren = met.get("spuren") or P._spuren(b)
    bruecke = {}
    bp = P.bruecke_pfad(book_id)
    if os.path.exists(bp) and os.path.getsize(bp) < 60e6:
        try:
            with open(bp, encoding="utf-8") as f:
                br = _j.load(f)
            bruecke = {lg: {"anker_quote": x.get("anker_quote"), "messung": x.get("messung"),
                            "hoerspiel": x.get("hoerspiel")} for lg, x in (br.get("je_ziel") or {}).items()}
        except (OSError, ValueError):
            pass
    out = {}
    for lg, sps in spuren.items():
        for spur in sps:
            wz = P._json(P.pfad(book_id, lg, spur), {}) or {}
            info = wz.get("saetze") or {}
            pr = (pruef.get(lg) or {}).get(spur) or {}
            js = (met.get("je_spur") or {}).get(f"{lg}/{spur}") or {}
            bz = {}
            for x in info.values():
                for f in x.get("befund") or []:
                    bz[f] = bz.get(f, 0) + 1
            liste = [dict(x, art="auffaellig") for x in pr.get("auffaellig") or []]
            ids = {x["id"] for x in liste}
            liste += [{"id": t, "befund": x.get("befund") or [], "art": "manuell", "manuell": x.get("manuell")}
                      for t, x in info.items() if x.get("manuell") and t not in ids]
            for x in liste:
                x.pop("datei", None)
                x["unplausibel"] = (info.get(x["id"]) or {}).get("unplausibel")
            out[f"{lg}/{spur}"] = {
                "sprache": lg, "spur": spur, "saetze": js.get("saetze"), "fehlt": js.get("fehlt"),
                "offen": js.get("offen"), "gemessen": len(info), "altformat": bool(wz) and "saetze" not in wz,
                "lautwoerter": pr.get("lautwoerter"), "unplausibel": pr.get("unplausibel"), "befunde": bz,
                "manuell": sum(1 for x in info.values() if x.get("manuell")), "abweich": len(pr.get("abweich") or []),
                "liste": liste, "fa": (wz.get("meta") or {}).get("fa")}
    return {"plan_fehler": fehler, "spuren": out, "bruecke": bruecke, "korrekturen": len(korr),
            "regler": {k: rg[k] for k, *_ in M530_REGLER} | {"interpolation": bool(rg["interpolation"])},
            "standard": {k: P.REGLER_STD[k] for k, *_ in M530_REGLER} | {"interpolation": P.REGLER_STD["interpolation"]},
            "gruende_probe": (g.ergebnis or {}).get("gruende", []) if g and g.ergebnis else [],
            "hinweise_probe": (g.ergebnis or {}).get("hinweise", []) if g and g.ergebnis else []}


def _m530_teil(book_id, q):
    """?lang=LG&spur=S&ids=a,b -> je Satz Lesetext-Tokens, Wortzeiten, Endfassung 520, Befund, manuelle Woerter."""
    import re as _re
    from pipeline import s530_wortzeiten as P
    b = bestellung.lesen(book_id)
    lg, spur = q.get("lang") or "", q.get("spur") or "hoerbuch"
    if spur not in P.SPUREN or spur not in (P._spuren(b).get(lg) or []):
        raise ValueError(f"{lg}/{spur} nicht bestellt")
    ids = [x for x in (q.get("ids") or "").split(",") if x][:40]
    data = _m200_lesen(book_id, "400_regie.json") or {}
    texte = P.saetze_text(data, lg)
    wz = P._json(P.pfad(book_id, lg, spur), {}) or {}
    m5 = (_m200_lesen(book_id, f"520_pruefung_{lg}.json") or {}).get("eintraege") or {}
    korr = P._json(P.korr_pfad(book_id), {}) or {}
    ordner = config.book_dir(book_id)
    out = []
    for t in ids:
        lese, sprech, _abb = texte.get(t, ("", "", []))
        e = m5.get(f"{spur}/{t}") or {}
        info = (wz.get("saetze") or {}).get(t) or {}
        out.append({"id": t, "tokens": _re.findall(r"\S+", lese), "sprechtext": sprech,
                    "tags": (wz.get("tags") or {}).get(t) or [], "audio": _m5x_rel(ordner, e.get("datei")),
                    "dauer": e.get("dauer"), "befund": info.get("befund") or [], "versuch": info.get("versuch"),
                    "fa": info.get("fa"), "manuell": info.get("manuell") or [],
                    "korr": (korr.get(f"{lg}/{spur}/{t}") or {}).get("zeiten") or {}, "bekannt": bool(lese)})
    return {"saetze": out}


def _m530_argv(book_id, e, wer):
    import re as _re
    from pipeline import s530_wortzeiten as P
    b = bestellung.lesen(book_id)
    sp = P._spuren(b)
    a = [PY, "-m", "pipeline.s530_wortzeiten", book_id, "--wer", wer]
    lg, spur = e.get("lang"), e.get("spur")
    if lg is not None and lg not in sp:
        raise ValueError(f"Audiosprache {lg!r} nicht bestellt {sorted(sp)}")
    if spur is not None and spur not in (sp.get(lg) or []):
        raise ValueError(f"Spur {spur!r} fuer {lg} nicht bestellt")
    data = _m200_lesen(book_id, "400_regie.json") or {}
    ids_ok = set(P.saetze_text(data, lg)) if lg else set()

    def tid_ok(t):
        if t not in ids_ok or not _re.fullmatch(r"[\w-]+", t):
            raise ValueError(f"Satz-ID {t!r} unbekannt")
        return t
    if (e.get("satz") or e.get("zeit")) and not (lg and spur):
        raise ValueError("Neu messen / Wortzeit braucht Sprache und Spur")
    if lg:
        a.append(f"--lang={lg}")
    if spur:
        a.append(f"--spur={spur}")
    a += [f"--satz={tid_ok(t)}" for t in e.get("satz") or []]
    for t, ws in (e.get("zeit") or {}).items():
        tid_ok(t)
        for i, v in ws.items():
            t0, t1 = float(v[0]), float(v[1])
            if not str(i).isdigit() or not 0 <= t0 < t1 <= 3600:
                raise ValueError(f"Wortzeit {t}:{i} {t0}–{t1} ungueltig")
            a.append(f"--zeit={lg}:{t}:{int(i)}={t0:g},{t1:g}")
    if e.get("zeit") and e.get("trocken"):
        raise ValueError("Wortzeiten werden sofort geschrieben – Probe ohne sie")
    _m5x_zahl(e, M530_REGLER, a)
    if e.get("interpolation") is not None:
        a.append(f"--interpolation={'an' if e['interpolation'] else 'aus'}")
    if e.get("trocken"):
        a.append("--trocken")
    return a


MONITOR_DATEN["530"] = _m530_daten
MONITOR_SPEICHERN["530"] = _m530_argv
MONITOR_TEIL["530"] = _m530_teil


# ---- 520 Audio-Pruefung (Steckbrief GATE_MONITORE 520: Hoerliste Roh | Endfassung + Kapitelpegel; neu bauen /
#      neu vertonen (Sprung 500/510) / annehmen mit Grund; Regler Klang + Schwellen; --fa/--sprache/Stichprobe/p-min/
#      kurz-s nicht im Monitor)
M520_REGLER = (("vor", 0, 1, float), ("nach", 0, 1, float), ("rand_max", 0.01, 1, float), ("lufs", -30, -10, float),
               ("lufs_tol", 0.1, 3, float), ("peak_max", -6, 0, float), ("verdacht_max", 0, 1, float),
               ("ohne_fa_max", 0, 1, float), ("cer_verdacht", 0.01, 1, float), ("versuche", 0, 3, int))


def _m520_daten(book_id):
    from pipeline import s520_audio_pruefung as P
    b = bestellung.lesen(book_id)
    rg = P._regler(b.roh or {})
    g, fehler = _m5x_trocken(P, book_id)
    met = (g.metriken if g else {}) or {}
    hoer = P._json(P.hoerliste_pfad(book_id), {}) or {}
    spuren = met.get("spuren") or P._spuren(b)
    ordner = config.book_dir(book_id)
    quellen = {"hoerbuch": (_m200_lesen(book_id, "500_vertonung.json") or {}).get("eintraege") or {},
               "hoerspiel": (_m200_lesen(book_id, "510_overlay.json") or {}).get("eintraege") or {}}
    m500 = _m200_lesen(book_id, "500_vertonung.json") or {}
    try:
        from pipeline import s400_regie as R4
        korr_sp = R4.korrekturen_lesen(book_id).get("sprechtext") or {}
    except Exception:
        korr_sp = {}
    out = {}
    for lg, sps in spuren.items():
        man = _m200_lesen(book_id, f"520_pruefung_{lg}.json") or {}
        ov_lg = korr_sp.get(lg) or {}
        eint, kmeta = man.get("eintraege") or {}, (man.get("meta") or {}).get("kapitel") or {}
        try:
            tempo = P.tempo_fuer(rg, lg, type("M", (), {"meta": m500.get("meta") or {}})())
        except Exception:
            tempo = None
        for spur in sps:
            h = (hoer.get(lg) or {}).get(spur) or {}
            js = (met.get("je_spur") or {}).get(f"{lg}/{spur}") or {}

            def zeile(x, art):
                t = x["id"] if isinstance(x, dict) else x
                e = eint.get(f"{spur}/{t}") or {}
                q = quellen[spur].get(f"{lg}/{t}") or {}
                r = dict(x) if isinstance(x, dict) else {"id": t}
                r.update(art=art, audio=_m5x_rel(ordner, e.get("datei")), roh=_m5x_rel(ordner, q.get("datei")),
                         dauer=e.get("dauer"), rand=e.get("rand"), sprache=e.get("sprache") or r.get("sprache"),
                         nachvertont=(h.get("nachvertont") or {}).get(f"{spur}/{t}", 0),
                         override=(ov_lg.get(t) or {}).get("text"), roh_dauer=q.get("dauer"),
                         # 28.11.2026: Rohfassung neuer als die Endfassung (500 neu vertont, 520 noch nicht gelaufen)
                         veraltet=bool(e and q and e.get("quelle_hash") != q.get("datei_hash")))
                r.pop("datei", None)
                return r
            liste = ([zeile(x, "gekippt") for x in h.get("gekippt") or []]
                     + [zeile(x, "verdacht") for x in h.get("verdacht") or []]
                     + [zeile(t, "ohne_fa") for t in h.get("ohne_fa") or []]
                     + [zeile(x, "angenommen") for x in h.get("angenommen") or []])
            kap = []
            for k, v in sorted(kmeta.items()):
                if k.startswith(spur + "/"):
                    kk = k.split("/", 1)[1]
                    kap.append(dict(v, kapitel=kk, lufs_aus=kk in (h.get("kapitel_lufs") or []),
                                    spitze_aus=kk in (h.get("kapitel_spitze") or [])))
            ein = [x for k, x in eint.items() if k.startswith(spur + "/")]
            st = {}
            for x in ein:
                s_ = (x.get("sprache") or {}).get("stufe") or "ungeprueft"
                st[s_] = st.get(s_, 0) + 1
            out[f"{lg}/{spur}"] = {
                "sprache": lg, "spur": spur, "quelle": P.QUELLE[spur], "saetze": js.get("saetze"),
                "fehlt": js.get("fehlt"), "fa_offen": js.get("fa_offen"), "tempo": js.get("tempo", tempo),
                "endfassung": len(ein), "rand_max": max([max(x["rand"]) for x in ein if x.get("rand")] or [0.0]),
                "dauer_min": round(sum(float(x.get("dauer") or 0) for x in ein) / 60, 1), "stufen": st,
                "liste": liste, "kapitel": kap,
                "aussprache": [dict(x, beispiele={f: [{"id": t, "audio": _m5x_rel(ordner, (eint.get(f"{spur}/{t}") or {})
                                                                                    .get("datei"))} for t in ids[:2]]
                                                  for f, ids in (x.get("ids") or {}).items()})
                               for x in h.get("aussprache") or []]}
    return {"plan_fehler": fehler, "spuren": out,
            "regler": {k: rg[k] for k, *_ in M520_REGLER} | {"tempo": rg.get("tempo") or {},
                                                             "nachvertonen": bool(rg["nachvertonen"])},
            "standard": {k: P.REGLER_STD[k] for k, *_ in M520_REGLER} | {"nachvertonen": P.REGLER_STD["nachvertonen"]},
            "gruende_probe": (g.ergebnis or {}).get("gruende", []) if g and g.ergebnis else [],
            "hinweise_probe": (g.ergebnis or {}).get("hinweise", []) if g and g.ergebnis else []}


def _m520_argv(book_id, e, wer):
    if e.get("teile") is not None:                  # 28.11.2026: Hoerliste in mehreren Sprachen/Spuren -> ein Lauf je Teil
        teile = e["teile"]
        if not isinstance(teile, list) or not teile or len(teile) > 8:
            raise ValueError("Teile: 1-8 Sprache/Spur-Eintraege")
        rest = {k: v for k, v in e.items() if k not in ("teile", "grund", "trocken")}
        folge = []
        for i, t in enumerate(teile):
            if not isinstance(t, dict) or t.get("sprechtext"):
                raise ValueError("Teile: nur Satz neu bauen/annehmen (Sprechtext einzeln uebernehmen)")
            sub = {k: t[k] for k in ("lang", "spur", "satz", "annehmen") if t.get(k)}
            if not (sub.get("lang") and sub.get("spur")):
                raise ValueError("Teile brauchen Sprache und Spur")
            if sub.get("annehmen"):
                sub["grund"] = e.get("grund")
            if e.get("trocken"):
                sub.pop("annehmen", None)
                sub["trocken"] = True
            if i == len(teile) - 1:                     # Regler/Tempo einmal, im letzten Lauf
                sub.update(rest)
            x = _m520_argv(book_id, sub, wer)
            folge += x if x and isinstance(x[0], list) else [x]
        return [WeiterBeiMensch(x) for x in folge[:-1]] + folge[-1:]   # mensch in einer Sprache haelt die naechste nicht auf
    import re as _re
    from pipeline import s500_vertonung_gemini as P5, s520_audio_pruefung as P
    b = bestellung.lesen(book_id)
    sp = P._spuren(b)
    a = [PY, "-m", "pipeline.s520_audio_pruefung", book_id, "--wer", wer]
    lg, spur = e.get("lang"), e.get("spur")
    if lg is not None and lg not in sp:
        raise ValueError(f"Audiosprache {lg!r} nicht bestellt {sorted(sp)}")
    if spur is not None and spur not in (sp.get(lg) or []):
        raise ValueError(f"Spur {spur!r} fuer {lg} nicht bestellt")
    data = _m200_lesen(book_id, "400_regie.json") or {}
    ids_ok = {u["id"] for u in P5.einheiten(data, lg)[0]} if lg else set()

    def tid_ok(t):
        if t not in ids_ok or not _re.fullmatch(r"[\w-]+", t):
            raise ValueError(f"Satz-ID {t!r} unbekannt")
        return t
    if (e.get("satz") or e.get("annehmen")) and not (lg and spur):
        raise ValueError("Hoerliste braucht Sprache und Spur")
    if lg:
        a.append(f"--lang={lg}")
    if spur:
        a.append(f"--spur={spur}")
    an = e.get("annehmen") or []
    if an:
        grund = " ".join(str(e.get("grund") or "").split())
        if not grund:
            raise ValueError("Annehmen braucht einen Grund")
        if e.get("trocken"):
            raise ValueError("Annehmen wird sofort geschrieben – Probe ohne Annehmen")
        a += [f"--annehmen={tid_ok(t)}" for t in an] + [f"--grund={grund}"]
    ov = {str(k): " ".join(str(v).split()) for k, v in (e.get("sprechtext") or {}).items()}
    if ov and not (lg and spur):
        raise ValueError("Sprechtext-Override braucht Sprache und Spur")
    if ov and e.get("trocken"):
        raise ValueError("Sprechtext-Override vertont neu (kostet) – Probe ohne Override")
    vor = []
    if ov:
        a4 = [PY, "-m", "pipeline.s400_regie", book_id, "--wer", wer, f"--lang={lg}"]
        for t, x in ov.items():
            if not _re.fullmatch(r"c\d+_\d+_[a-z]+", tid_ok(t)):
                raise ValueError(f"Knoten-ID {t!r} ungueltig (Ansagen sind nicht editierbar)")
            if not x or "\n" in x:
                raise ValueError(f"{t}: Sprechtext leer (- = zuruecksetzen)")
            a4.append(f"--sprechtext={t}={x}")
        q = P.QUELLE[spur]
        mod = "pipeline.s500_vertonung_gemini" if q == "500" else "pipeline.s510_hoerspiel_hybrid"
        neu = list(ov)                                  # auch "-" (zuruecksetzen) vertont neu
        frei = min(5.0, max(0.5, 0.15 * len(neu)))     # Fish vertont ganze Bloecke; Klick auf Uebernehmen = Freigabe
        vor = [a4] + ([WeiterBeiMensch([PY, "-m", mod, book_id, "--wer", wer, f"--lang={lg}",
                                        f"--kosten-freigeben={lg}={frei:g}"] + [f"--satz={t}" for t in neu])]
                      if neu else [])
    a += [f"--satz={tid_ok(t)}" for t in dict.fromkeys(list(e.get("satz") or []) + list(ov))]
    for k, v in (e.get("tempo") or {}).items():
        if k not in sp:
            raise ValueError(f"Tempo: Sprache {k!r} nicht bestellt")
        x = float(v)
        if not 0.5 <= x <= 2.0:
            raise ValueError("Tempo 0,5–2,0")
        a.append(f"--tempo={k}={x:g}")
    _m5x_zahl(e, M520_REGLER, a)
    if e.get("nachvertonen") is not None:
        a.append(f"--nachvertonen={'an' if e['nachvertonen'] else 'aus'}")
    if e.get("trocken"):
        a.append("--trocken")
    return vor + [a] if vor else a


MONITOR_DATEN["520"] = _m520_daten
MONITOR_SPEICHERN["520"] = _m520_argv


# ---- 540 Trennung Figur <-> Erzaehler (Steckbrief GATE_MONITORE 540: Figurentabelle Figur x Sprache mit ECAPA vs.
#      Schwelle, D, pyannote, Runde, Urteil; Hoerproben Figur | Erzaehler (A/B); Korrekturstufe hoch/runter (baut
#      510 -> 520 -> 530 neu), umbesetzen (Sprung 410), annehmen mit Grund; Regler ECAPA-Schwelle, Redezeit-min,
#      Nachrunde; Messung modal/cpu, Laengen, Eichen nicht im Monitor)
M540_REGLER = (("ecapa_min", 0.05, 1.5, float), ("redezeit_min", 0, 60, float))


def _m540_daten(book_id):
    import json as _j
    from pipeline import s540_trennung as P, s410_casting as S410, s420_sprecher as S420, trennung as T
    b = bestellung.lesen(book_id)
    rg = P._regler(b.roh or {})
    regel = T.regel()
    schwelle_regel = regel["ecapa"]["clip"]["schwelle_cosdist"]
    g, fehler = _m5x_trocken(P, book_id)
    plaene = getattr(g, "plaene", None) or {}
    c = S410.laden(book_id) or {}
    ziele = S420._ziele(b)
    ent = P.entscheidungen(book_id)
    ordner = config.book_dir(book_id)
    out = {}
    for lg, stufe in sorted(ziele.items()):
        try:
            with open(P.pfad(book_id, lg), encoding="utf-8") as f:
                doc = _j.load(f)
        except (OSError, ValueError):
            doc = {}
        p = plaene.get(lg) or {}
        bs = (((c.get("rollen") or {}).get(lg) or {}).get(stufe) or {})
        ens = P._ensemble(c, lg, stufe)
        erz = doc.get("erzaehler") or {}
        figs = []
        for f in sorted(set(ens) | set(doc.get("figuren") or {})):
            e, x = ens.get(f) or {}, (doc.get("figuren") or {}).get(f) or {}
            hp = x.get("hoerprobe") or {}
            an = ent["annahmen"].get(f"{lg}/{f}")
            nr = ent["nachrunden"].get(f"{lg}/{f}")
            figs.append({
                "figur": f, "stimme": e.get("stimme"), "statist": not e, "korrektur": P._korr(e),
                "korrektur_mess": x.get("korrektur"), "ziel_probe": _m410_probe(e.get("stimme"), lg),
                "saetze": len((p.get("fig_saetze") or {}).get(f) or []) if p else x.get("saetze"),
                "stuecke": x.get("stuecke"), "redezeit_s": x.get("redezeit_s"), "ecapa": x.get("ecapa"),
                "D": x.get("D"), "pyannote": x.get("pyannote_getrennt"), "nachrunden": x.get("nachrunden"),
                "urteil": x.get("urteil"), "grund": x.get("grund"), "korrektur_neu": x.get("korrektur_neu"),
                "probe_figur": _m5x_rel(ordner, hp.get("datei")), "probe_satz": hp.get("satz"),
                "probe_t": [hp.get("t0"), hp.get("t1")] if hp else None,
                "annahme": an if an and an.get("stimme") == e.get("stimme") and an.get("korrektur") == P._korr(e) else None,
                "annahme_alt": bool(an) and not (an.get("stimme") == e.get("stimme") and an.get("korrektur") == P._korr(e)),
                "nachrunde": nr, "protokoll": (e.get("korrektur_protokoll") or [])[-3:]})
        out[lg] = {
            "sprache": lg, "stufe": stufe, "erzaehler_stimme": (bs.get("erzaehler") or {}).get("stimme"),
            "erzaehler_probe": _m5x_rel(ordner, erz.get("hoerprobe")), "erzaehler_saetze": erz.get("saetze"),
            "kontrolle": doc.get("kontrolle"), "wechsel": (doc.get("diarisierung") or {}).get("wechsel"),
            "schwelle": doc.get("schwelle"), "messung": doc.get("messung"), "datum": doc.get("datum"),
            "regel": doc.get("regel"), "quellen": doc.get("quellen_regionen") or p.get("quellen"),
            "gemessen": bool(doc), "aktuell": bool(doc) and bool(p) and doc.get("eingang_hash") == p.get("eingang_hash"),
            "plan": {"figuren": len(p.get("fig_saetze") or {}), "stuecke": len(p.get("stuecke") or []),
                     "saetze": len(p.get("hs") or []), "erzaehler": len(p.get("erz") or []),
                     "fehler": [t for _, t, _ in p.get("fehler") or []],
                     "hinweise": [t for _, t in p.get("hinweise") or []]} if p else None,
            "figuren": figs}
    offen = [lg for lg, x in out.items() if x["plan"] and not x["aktuell"] and not x["plan"]["fehler"]]
    return {"plan_fehler": fehler, "sprachen": out, "protokoll": ent["protokoll"][-30:],
            "regler": {k: rg[k] for k, *_ in M540_REGLER} | {"nachrunde": bool(rg["nachrunde"]), "messung": rg["messung"]},
            "standard": {k: P.REGLER_STD[k] for k, *_ in M540_REGLER} | {"nachrunde": P.REGLER_STD["nachrunde"]},
            "regel": {"version": regel.get("version"), "stand": regel.get("stand"), "ecapa": schwelle_regel,
                      "D_schwelle": regel.get("D_schwelle")},
            "stufen": sorted({1.0, *T.STUFEN[1], *T.STUFEN[-1]}), "tonhoehe_max": T.TONHOEHE_MAX_HT,
            "kosten_offen": round(P.USD_JE_SPRACHE * len(offen), 2), "messung_offen": offen,
            "gruende_probe": (g.ergebnis or {}).get("gruende", []) if g and g.ergebnis else [],
            "hinweise_probe": (g.ergebnis or {}).get("hinweise", []) if g and g.ergebnis else []}


def _m540_argv(book_id, e, wer):
    from pipeline import s540_trennung as P, s410_casting as S410, s420_sprecher as S420, trennung as T
    b = bestellung.lesen(book_id)
    ziele = S420._ziele(b)
    c = S410.laden(book_id) or {}
    a = [PY, "-m", "pipeline.s540_trennung", book_id, "--wer", wer]

    def fl(x):
        f, lg = str(x).rsplit(":", 1)
        if lg not in ziele:
            raise ValueError(f"Hoerspiel-Sprache {lg!r} nicht bestellt {sorted(ziele)}")
        if f not in P._ensemble(c, lg, ziele[lg]):
            raise ValueError(f"Figur {f!r} in {lg} nicht im Ensemble (Statisten haben keine eigene Stimme)")
        return f"{f}:{lg}"
    an, ko = e.get("annehmen") or [], e.get("korrektur") or {}
    grund = " ".join(str(e.get("grund") or "").split())
    if (an or ko) and not grund:
        raise ValueError("Korrektur/Annehmen braucht einen Grund")
    if (an or ko) and e.get("trocken"):
        raise ValueError("Korrektur/Annehmen wird sofort geschrieben – Probe ohne sie")
    for k, v in ko.items():
        k = fl(k)
        if v == "weg":
            a.append(f"--korrektur={k}=weg")
            continue
        ff, ht = float(v[0]), float(v[1] if len(v) > 1 else 0)
        if not T.FORMANT_MIN - 1e-9 <= ff <= T.FORMANT_MAX + 1e-9:
            raise ValueError(f"Formant {ff} ausserhalb {T.FORMANT_MIN}–{T.FORMANT_MAX}")
        if abs(ht) > T.TONHOEHE_MAX_HT:
            raise ValueError(f"Tonhoehe ±{T.TONHOEHE_MAX_HT} HT")
        a.append(f"--korrektur={k}={ff:g},{ht:g}")
    a += [f"--annehmen={fl(x)}" for x in an]
    if an or ko:
        a.append(f"--grund={grund}")
    _m5x_zahl(e, M540_REGLER, a)
    if e.get("nachrunde") is not None:
        a.append(f"--nachrunde={'an' if e['nachrunde'] else 'aus'}")
    if e.get("lang"):
        if e["lang"] not in ziele:
            raise ValueError(f"Hoerspiel-Sprache {e['lang']!r} nicht bestellt")
        a.append(f"--lang={e['lang']}")
    if e.get("neu"):
        a.append("--neu")
    if e.get("trocken"):
        a.append("--trocken")
    return a


MONITOR_DATEN["540"] = _m540_daten
MONITOR_SPEICHERN["540"] = _m540_argv


# ---- 600 Klappentext (Steckbrief GATE_MONITORE 600: Shop-Vorschau je Sprache, Satz ersetzen, Block neu,
#      Koeder im Werktext markieren, Sicherheit/Edition annehmen mit Grund; Regler Modus + Laenge-max)
def _m600_daten(book_id):
    import contextlib as _cl
    import io as _io
    from pipeline import s600_klappentext as P
    b = bestellung.lesen(book_id)
    roh = b.roh or {}
    src = b.quellsprache or config.SOURCE_LANGUAGE
    langs = [src] + [z for z in (b.zielsprachen or []) if z != src]
    plan_fehler, g = None, None
    try:
        with _cl.redirect_stdout(_io.StringIO()):
            g = P.run(book_id, wer="monitor", trocken=True)
    except Exception as e:
        plan_fehler = f"{type(e).__name__}: {e}"
    aus = (getattr(g, "aus", None) if g else None) or _m200_lesen(book_id, "600_klappentext.json") or {}
    altformat = bool(aus) and aus.get("schema") != 2
    if altformat:
        aus = {}
    bef = (getattr(g, "befunde", None) if g else None) or {}
    met = (g.metriken if g else {}) or {}
    ents = P.entscheidungen(book_id)
    reg = roh.get("klappentext_regler") or {}
    epub_kt = P.epub_klappentext(roh, src)
    verlag = b.mandant_art == "verlag"
    modus_auto = "uebernehmen" if (epub_kt or verlag) else "erzeugen"
    modus = aus.get("modus") or ents.get("modus") or reg.get("modus") or modus_auto
    ah = met.get("ausgabe_hash")
    satz = []
    for art in ("leer", "sprache", "kopie", "lizenz", "markup", "koeder", "vermerk"):
        for x in bef.get(art) or []:
            blk, i, lg, t = (list(x) + [None] * 4)[:4]
            satz.append({"art": art, "block": blk, "i": i, "lg": lg, "text": t})
    autor = P.autor_laden(book_id) or {}
    meta = aus.get("meta") or {}
    ang = {k: dict(v, gilt=bool(ah) and v.get("hash") == ah) for k, v in (ents.get("angenommen") or {}).items()}
    body = P.quelltext(book_id)
    return {"vorhanden": bool(aus.get("blurb")), "altformat": altformat, "plan_fehler": plan_fehler, "sprachen": langs, "quelle": src,
            "modus": modus, "modus_auto": modus_auto, "epub_kt": epub_kt or "", "verlag": verlag,
            "herkunft": aus.get("herkunft"), "modell": aus.get("modell") or config.MODELS.get("profiler"),
            "erzeugt": aus.get("erzeugt"), "meta": meta, "blurb": aus.get("blurb") or {},
            "vermerke": aus.get("vermerke") or {}, "satz_befunde": satz,
            "laenge": bef.get("laenge") or {}, "laenge_max": int(reg.get("laenge_max") or P.LAENGE_MAX),
            "laenge_standard": P.LAENGE_MAX,
            "autor_ungedeckt": list(bef.get("autor_jahre") or []) + list(bef.get("autor_namen") or []),
            "edition": list(bef.get("edition") or []),
            "autor": {k: autor.get(k) for k in ("name_display", "geburtsjahr", "todesjahr", "geburtsort",
                                                 "sterbeort", "wirkungssprache", "verified", "qid")},
            "autor_pflicht": (b.rechte or {}).get("art") != "eigene",
            "genres": P.GENRES, "geschlechter": list(P.GESCHLECHT), "annehmbar": list(P.ANNEHMBAR),
            "manuell": {"genre": ents.get("genre"), "hauptfigur_geschlecht": ents.get("hauptfigur_geschlecht"),
                        "koeder": ents.get("koeder"), "modus": ents.get("modus"),
                        "ersetzt": ents.get("ersetzt") or {}},
            "angenommen": ang, "protokoll": (ents.get("protokoll") or [])[-15:],
            "werktext": {"vorhanden": bool(body), "zeichen": len(body or "")},
            "hinweise": (g.ergebnis.get("hinweise") if g else None) or [],
            "kosten": {"alles": round(P.kosten_schaetzen(len(langs), modus, aus.get("modell")), 4),
                       "koeder": round(P.kosten_schaetzen(len(langs), modus, aus.get("modell"), "meta"), 4),
                       "bloecke": round(P.kosten_schaetzen(len(langs), modus, aus.get("modell"), "bloecke"), 4),
                       "modus_erzeugen": round(P.kosten_schaetzen(len(langs), "erzeugen", aus.get("modell")), 4),
                       "modus_uebernehmen": round(P.kosten_schaetzen(len(langs), "uebernehmen",
                                                                     aus.get("modell")), 4)}}


def _m600_teil(book_id, q):
    from pipeline import s600_klappentext as P
    if q.get("werktext"):
        t = P.quelltext(book_id)
        if not t:
            raise ValueError("raw_modernized.txt (190) fehlt")
        return {"text": t}
    raise ValueError("Teil-Abruf 600: werktext=1")


def _m600_argv(book_id, e, wer):
    import re as _re
    from pipeline import s600_klappentext as P
    b = bestellung.lesen(book_id)
    src = b.quellsprache or config.SOURCE_LANGUAGE
    langs = [src] + [z for z in (b.zielsprachen or []) if z != src]
    a = [PY, "-m", "pipeline.s600_klappentext", book_id, "--wer", wer]
    for k, t in (e.get("ersetzen") or {}).items():
        m = _re.fullmatch(r"(einordnung|autor):(\d+):([a-z]{2})", str(k))
        if not m:
            raise ValueError(f"Satz {k!r} ungueltig (nur Einordnung/Autor; Koeder ueber Werktext waehlen)")
        if m.group(3) not in langs:
            raise ValueError(f"Sprache {m.group(3)!r} nicht im Werk {langs}")
        t = " ".join(str(t).split())
        if not t:
            raise ValueError(f"{k}: Text leer")
        a.append(f"--ersetzen={k}={t}")
    if e.get("koeder") is not None:
        k = " ".join(str(e["koeder"]).split())
        if k:
            body = P.quelltext(book_id) or ""
            if not P.KP.enthalten(k, body):
                raise ValueError("Köder-Passage steht so nicht im Werktext (190)")
            if len(k) > 1200:
                raise ValueError("Köder-Passage zu lang (max. 1.200 Zeichen)")
        a.append(f"--koeder={k}")
    if e.get("genre") is not None:
        a.append(f"--genre={str(e['genre']).strip()}")
    if e.get("geschlecht"):
        if e["geschlecht"] not in P.GESCHLECHT:
            raise ValueError("Geschlecht weiblich|maennlich|unklar")
        a.append(f"--geschlecht={e['geschlecht']}")
    if e.get("modus"):
        if e["modus"] not in ("uebernehmen", "erzeugen"):
            raise ValueError("Modus uebernehmen|erzeugen")
        a.append(f"--modus={e['modus']}")
    for blk in e.get("block_neu") or []:
        if blk not in ("koeder", "einordnung", "autor"):
            raise ValueError(f"Block {blk!r} ungueltig")
        a.append(f"--block-neu={blk}")
    if e.get("laenge_max") not in (None, ""):
        n = int(e["laenge_max"])
        if not 200 <= n <= 5000:
            raise ValueError("Länge-max 200–5.000 Zeichen")
        a.append(f"--laenge-max={n}")
    if e.get("annehmen"):
        g = " ".join(str(e.get("grund") or "").split())
        if not g:
            raise ValueError("Annehmen braucht einen Grund")
        for p in e["annehmen"]:
            if p not in P.ANNEHMBAR:
                raise ValueError(f"annehmen nur {P.ANNEHMBAR}")
            a.append(f"--annehmen={p}")
        a.append(f"--grund={g}")
        if e.get("trocken"):
            raise ValueError("Annehmen nicht als Probe")
    if e.get("neu"):
        a.append("--neu")
    if e.get("trocken"):
        a.append("--trocken")
    return a


MONITOR_DATEN["600"] = _m600_daten
MONITOR_SPEICHERN["600"] = _m600_argv
MONITOR_TEIL["600"] = _m600_teil


# ---- 610 Cover-Illustration (Steckbrief GATE_MONITORE 610: Bild + Pruefwerte + Prompt; Motiv/Varianten/Upload/Erbe;
#      annehmen trotz Rot mit Grund; Regler Schwellen der Bildpruefung)
_M610_NAMEN = {"breite": ("breite_min", "Breite ≥", "px"), "format": ("format_tol", "Format 2:3 ±", ""),
               "randfarbe": ("delta_e_max", "Randfarbe ΔE ≤", ""), "text_im_bild": ("ocr_woerter_max", "Text im Bild ≤", "Wörter"),
               "motiv_hoehe": ("motiv_hoehe_min", "Motivhöhe ≥", ""), "zentrum": ("zentrum_tol", "Zentrum ±", ""),
               "linien": ("linien_min", "Linienanteil", "")}


def _m610_daten(book_id):
    import contextlib as _cl
    import io as _io
    from pipeline import s610_cover as P
    b = bestellung.lesen(book_id)
    roh = b.roh or {}
    ordner = config.book_dir(book_id)
    man = P._json(P.manifest_pfad(book_id)) or {}
    ents = P.entscheidungen(book_id)
    if P.uebernahme_150(roh):
        return {"uebernahme": True, "datei": _rel(os.path.join(ordner, roh.get("cover") or ""))}
    plan_fehler, g = None, None
    try:
        with _cl.redirect_stdout(_io.StringIO()):
            g = P.run(book_id, wer="monitor", trocken=True)
    except Exception as e:
        plan_fehler = f"{type(e).__name__}: {e}"
    bi = (getattr(g, "bild", None) if g else None) or {}
    m = bi.get("metriken") or ((man.get("pruefung") or {}).get("metriken")) or {}
    s = bi.get("schwellen") or {**P.SCHWELLEN, **(ents.get("schwellen") or {})}
    rot = bi.get("rot") if bi else (P.rot_liste(m, s) if m else [])
    pruef = []
    if m.get("lesbar"):
        pruef = [{"art": "breite", "wert": m.get("breite"), "soll": f"≥ {s['breite_min']:g} px"},
                 {"art": "format", "wert": m.get("format"), "soll": f"±{s['format_tol']:g}"},
                 {"art": "randfarbe", "wert": m.get("delta_e"), "soll": f"ΔE ≤ {s['delta_e_max']:g}",
                  "extra": m.get("rand_rgb")},
                 {"art": "text_im_bild", "wert": m.get("ocr"), "soll": f"≤ {s['ocr_woerter_max']:g}",
                  "extra": m.get("ocr_beispiele")},
                 {"art": "motiv_hoehe", "wert": m.get("motiv_hoehe"), "soll": f"≥ {s['motiv_hoehe_min']:g}"},
                 {"art": "zentrum", "wert": m.get("zentrum"), "soll": f"±{s['zentrum_tol']:g}"},
                 {"art": "linien", "wert": m.get("linien"), "soll": f"{s['linien_min']:g}–{s['linien_max']:g}"}]
        for p in pruef:
            p["ok"] = p["art"] not in rot
            if p["art"] == "text_im_bild" and m.get("ocr") is None:
                p["ok"], p["soll"] = None, "OCR nicht verfügbar – in 615 sichten"
    var = (man.get("varianten") or {})
    vl = [dict(v, url=_rel(os.path.join(ordner, v["datei"])) if v.get("datei") else None) for v in var.get("liste") or []]
    ang = ents.get("angenommen") or {}
    teil1 = P._reihe_teil1(roh)
    pfad = bi.get("pfad") or P.bild_pfad(book_id)
    meta600 = (P._json(config.work_path(book_id, "600_klappentext")) or {}).get("meta") or {}
    return {"uebernahme": False, "plan_fehler": plan_fehler,
            "gruende": (g.ergebnis.get("gruende") if g else None) or [],
            "hinweise": (g.ergebnis.get("hinweise") if g else None) or [],
            "datei": _rel(pfad) if pfad else None,
            "stand": int(os.path.getmtime(pfad)) if pfad and os.path.exists(pfad) else None,
            "herkunft": bi.get("herkunft") or man.get("herkunft"), "prompt": man.get("prompt") or bi.get("prompt"),
            "prompt_jetzt": bi.get("prompt"), "modell": man.get("modell"),
            "versuche": (man.get("versuche") or [])[-12:], "metriken": m, "pruefungen": pruef, "rot": rot,
            "schwellen": s, "standard": P.SCHWELLEN, "schwellen_werk": ents.get("schwellen") or {},
            "motiv": ents.get("motiv") or "", "motiv_book": (roh.get("cover_motiv") or "").strip(),
            "titel": roh.get("titel_original") or book_id, "autor": P.autor_name(book_id, roh),
            "stimmung": P.stimmung(book_id), "genre_gruppe": meta600.get("genre_gruppe"),
            "reihe_teil1": teil1, "erbe": ents.get("reihen_erbe", "an") if teil1 else None,
            "varianten": vl, "varianten_prompt": var.get("prompt"), "gewaehlt": ents.get("variante"),
            "angenommen": dict(ang, gilt=bool(ang) and ang.get("bild_hash") == bi.get("bild_hash")) if ang else None,
            "mandant": b.mandant_art, "kosten_bild": P.KOSTEN_BILD,
            "protokoll": [{k: v for k, v in p.items() if k in ("wer", "wann")} | {"was": {k: str(v)[:120] for k, v in p.items()
                                                                                       if k not in ("wer", "wann")}}
                          for p in (ents.get("protokoll") or [])[-15:]]}


def _m610_argv(book_id, e, wer):
    from pipeline import s610_cover as P
    a = [PY, "-m", "pipeline.s610_cover", book_id, "--wer", wer]
    if e.get("motiv") is not None:
        a.append(f"--motiv={' '.join(str(e['motiv']).split())}")
    if e.get("erbe"):
        if e["erbe"] not in ("an", "aus"):
            raise ValueError("Erbe an|aus")
        a.append(f"--erbe={e['erbe']}")
    for k, v in (e.get("schwellen") or {}).items():
        if k not in P.SCHWELLEN:
            raise ValueError(f"Schwelle {k!r} unbekannt")
        x = float(v)
        if x < 0:
            raise ValueError(f"Schwelle {k}: >= 0")
        a.append(f"--schwelle={k}={x:g}")
    wege = [x for x in ("neu", "varianten", "waehle", "bild") if e.get(x) not in (None, "", False)]
    if len(wege) > 1:
        raise ValueError("nur ein Bildweg je Lauf: neu erzeugen, Varianten, Variante wählen oder Upload")
    if e.get("neu"):
        a.append("--neu")
    if e.get("varianten") not in (None, ""):
        n = int(e["varianten"])
        if not 1 <= n <= 6:
            raise ValueError("Varianten 1–6")
        a.append(f"--varianten={n}")
    if e.get("waehle") not in (None, ""):
        a.append(f"--waehle={int(e['waehle'])}")
    if e.get("bild"):
        p = os.path.normpath(os.path.join(BASE, str(e["bild"])))
        if not p.startswith(os.path.normpath(UPLOAD_DIR)) or not os.path.isfile(p):
            raise ValueError("Upload-Datei nicht gefunden (erst hochladen)")
        a.append(f"--bild={p}")
    if e.get("annehmen"):
        g = " ".join(str(e.get("grund") or "").split())
        if not g:
            raise ValueError("Annehmen braucht einen Grund")
        if e.get("trocken") or e.get("varianten"):
            raise ValueError("Annehmen nicht mit Probe/Varianten")
        a += ["--annehmen", f"--grund={g}"]
    if e.get("trocken"):
        if wege:
            raise ValueError("Probe prüft nur das vorhandene Bild")
        a.append("--trocken")
    return a


MONITOR_DATEN["610"] = _m610_daten
MONITOR_SPEICHERN["610"] = _m610_argv


# ---- 615 Cover final (Steckbrief GATE_MONITORE 615: Galerie Sprache x Variante, eine Sichtfreigabe;
#      Typo-Felder mit Live-Vorschau ueber --trocken)
def _m615_daten(book_id):
    import contextlib as _cl
    import io as _io
    from pipeline import s615_cover_final as P, s610_cover as P610
    b = bestellung.lesen(book_id)
    roh = b.roh or {}
    ents = P.entscheidungen(book_id)
    man = (P._json(P.manifest_pfad(book_id)) or {}).get("varianten") or {}
    st = (status.laden(book_id)["stages"].get("615") or {}).get("teile") or {}
    plan_fehler, gates = None, []
    try:
        with _cl.redirect_stdout(_io.StringIO()):
            gates = P.run(book_id, wer="monitor", trocken=True)
    except Exception as e:
        plan_fehler = f"{type(e).__name__}: {e}"
    gz = {g.scope: g for g in gates}
    ill, herkunft = P.illustration(book_id, roh)
    kacheln = []
    for lg, var in P.varianten(b):
        sc = f"{lg}:{var}"
        g, mi, t = gz.get(sc), man.get(sc) or {}, st.get(sc) or {}
        pfad = P.ausgabe_pfad(book_id, lg, var)
        da = os.path.exists(pfad)
        lay = ((g.aus or {}).get("layout") if g and getattr(g, "aus", None) else None) or mi.get("layout") or {}
        aktuell = None
        if g and da:
            aktuell = (g.metriken or {}).get("ausgabe_hash") == mi.get("ausgabe_hash")
        kacheln.append({"scope": sc, "sprache": lg, "variante": var, "zustand": t.get("zustand") or "offen",
                        "wer": t.get("wer"), "wann": t.get("wann"),
                        "probe": (g.ergebnis or {}).get("ergebnis") if g else "uebersprungen",
                        "gruende": (g.ergebnis or {}).get("gruende") if g else
                        ["wartet auf Freigabe 410 (Sprecher)"] if var == "audio" else [],
                        "hinweise": (g.ergebnis or {}).get("hinweise") if g else [],
                        "pruefungen": [{"name": p["name"], "ok": p["ok"], "wert": p.get("wert"), "text": p.get("text"),
                                        "bei_fehler": p.get("bei_fehler")} for p in (g.pruefungen if g else [])
                                       if p["name"] in ("titel_quelle", "titel_pruefen", "titel_zeilen", "titel_schrift",
                                                        "titel_breite", "ueberlappung", "vermerke", "masse", "sprecher")],
                        "datei": _rel(pfad) if da else None, "stand": int(os.path.getmtime(pfad)) if da else None,
                        "aktuell": aktuell, "titel": (g.metriken or {}).get("titel") if g else mi.get("titel"),
                        "titel_quelle": (g.metriken or {}).get("titel_quelle") if g else mi.get("titel_quelle"),
                        "layout": {k: lay.get(k) for k in ("titel_zeilen", "schrift", "passt", "ueberlappung",
                                                            "position", "transparenz", "sprecher", "vermerke")}})
    titel = {}
    for lg in b.sprachen:
        t, q, fb, pr = P.titel(roh, lg, b.quellsprache)
        titel[lg] = {"titel": t, "quelle": q, "fallback": fb, "pruefen": pr}
    return {"plan_fehler": plan_fehler, "herkunft": herkunft, "illustration": _rel(ill) if ill else None,
            "kacheln": kacheln, "titel": titel, "quellsprache": b.quellsprache,
            "regler": {"umbruch": ents.get("umbruch") or {}, "schrift": ents.get("schrift") or 0,
                       "position": ents.get("position") or "oben",
                       "transparenz": ents.get("transparenz") if ents.get("transparenz") is not None else 0.55,
                       "sprecher": ents.get("sprecher") or "an"},
            "schriften": list(P.SCHRIFTEN), "schwellen": P.SCHWELLEN,
            "sichtfreigabe": ents.get("sichtfreigabe"),
            "offen": [k["scope"] for k in kacheln if k["zustand"] == "mensch"],
            "reihe_folge": bool(roh.get("reihe")) and str(roh.get("teil") or "1") not in ("", "1"),
            "zustand_610": status.zustand(book_id, "610"), "uebernahme_150": P610.uebernahme_150(roh),
            "protokoll": [{"wer": p.get("wer"), "wann": p.get("wann"),
                           "was": {k: str(v)[:120] for k, v in p.items() if k not in ("wer", "wann")}}
                          for p in (ents.get("protokoll") or [])[-15:]]}


def _m615_regler(e, sprachen):
    """Monitor-Eingabe -> run()-Argumente (gemeinsam fuer Vorschau und Speichern)."""
    titel = {}
    for lg, t in (e.get("titel") or {}).items():
        if lg not in sprachen:
            raise ValueError(f"Sprache {lg!r} nicht bestellt")
        t = " ".join(str(t).split())
        if not t:
            raise ValueError(f"Titel {lg}: leer")
        titel[lg] = t
    umb = {}
    for lg, u in (e.get("umbruch") or {}).items():
        if lg not in sprachen:
            raise ValueError(f"Sprache {lg!r} nicht bestellt")
        u = "|".join(z.strip() for z in str(u or "").split("|") if z.strip())
        umb[lg] = u
    r = {"titel_neu": titel or None, "umbruch": umb or None}
    if e.get("schrift") not in (None, ""):
        n = int(e["schrift"])
        if n and not 40 <= n <= 120:
            raise ValueError("Schrift 40–120 pt (0 = automatisch)")
        r["schrift"] = n
    if e.get("position"):
        if e["position"] not in ("oben", "unten"):
            raise ValueError("Position oben|unten")
        r["position"] = e["position"]
    if e.get("transparenz") not in (None, ""):
        x = float(e["transparenz"])
        if not 0 <= x <= 1:
            raise ValueError("Transparenz 0–1")
        r["transparenz"] = x
    if e.get("sprecher"):
        if e["sprecher"] not in ("an", "aus"):
            raise ValueError("Sprecherzeile an|aus")
        r["sprecher_an"] = e["sprecher"]
    return r


def _m615_teil(book_id, q):
    """Live-Vorschau einer Kachel: ?vorschau=<lg>:<variante>&e=<JSON Monitor-Eingabe> -> JPEG (data-URL) + Pruefung."""
    import base64 as _b64
    import contextlib as _cl
    import io as _io
    import json as _j
    from pipeline import s615_cover_final as P
    sc = q.get("vorschau") or ""
    if ":" not in sc:
        raise ValueError("Teil-Abruf 615: vorschau=<lg>:<variante>")
    lg, var = sc.split(":", 1)
    b = bestellung.lesen(book_id)
    r = _m615_regler(_j.loads(q.get("e") or "{}"), b.sprachen)
    with _cl.redirect_stdout(_io.StringIO()):
        gates = P.run(book_id, wer="monitor", trocken=True, nur=[lg], **r)
    g = next((x for x in gates if x.scope == sc), None)
    if not g:
        raise ValueError(f"{sc}: keine Vorschau (Variante nicht bestellt oder wartet auf 410)")
    im = (getattr(g, "aus", None) or {}).get("bild")
    url = None
    if im is not None:
        im = im.copy()
        im.thumbnail((600, 900))
        buf = _io.BytesIO()
        im.save(buf, "JPEG", quality=85)
        url = "data:image/jpeg;base64," + _b64.b64encode(buf.getvalue()).decode()
    lay = (getattr(g, "aus", None) or {}).get("layout") or {}
    return {"scope": sc, "bild": url, "ergebnis": g.ergebnis.get("ergebnis"), "gruende": g.ergebnis.get("gruende"),
            "hinweise": g.ergebnis.get("hinweise"),
            "layout": {k: lay.get(k) for k in ("titel_zeilen", "schrift", "passt", "ueberlappung", "position",
                                                "transparenz")}}


def _m615_argv(book_id, e, wer):
    b = bestellung.lesen(book_id)
    a = [PY, "-m", "pipeline.s615_cover_final", book_id, "--wer", wer]
    if e.get("freigeben"):
        if any(e.get(k) not in (None, "", {}, False) for k in ("titel", "umbruch", "schrift", "position",
                                                                "transparenz", "sprecher", "neu", "trocken")):
            raise ValueError("Sichtfreigabe allein auslösen (erst Änderungen übernehmen und ansehen)")
        return a + ["--freigeben"]
    r = _m615_regler(e, b.sprachen)
    for lg, t in (r.get("titel_neu") or {}).items():
        a.append(f"--titel={lg}={t}")
    for lg, u in (r.get("umbruch") or {}).items():
        a.append(f"--umbruch={lg}={u}")
    if "schrift" in r:
        a.append(f"--schrift={r['schrift']}")
    if "position" in r:
        a.append(f"--position={r['position']}")
    if "transparenz" in r:
        a.append(f"--transparenz={r['transparenz']:g}")
    if "sprecher_an" in r:
        a.append(f"--sprecher={r['sprecher_an']}")
    if e.get("neu"):
        a.append("--neu")
    if e.get("trocken"):
        a.append("--trocken")
    return a


MONITOR_DATEN["615"] = _m615_daten
MONITOR_SPEICHERN["615"] = _m615_argv
MONITOR_TEIL["615"] = _m615_teil


# ---- 650 Hoerbuch (Steckbrief STECKBRIEFE_620-710 650: Kapiteltabelle je Sprache x Profil mit Ampel je Wert,
#      Player je Kapitel, Hoerprobe + Ansagen, Cover _quadrat, M4B; Regler Ausgabe/Ansagen/Sprache neu bauen;
#      Profilwerte nur Admin (CK 21.11.2026); Freigabe Hoerprobe (Kanal extern) ueber s650 --freigeben)
M650_WERTE = ("lufs", "lufs_tol", "peak", "rauschen", "kopf", "schluss", "kapitel_max_min", "bitrate", "rate")


def _m650_ampel(e, pw):
    """Kapitelzeile -> {wert: ok} wie die Pruefung in s650.run."""
    try:
        br = int(str(pw["bitrate"]).rstrip("k")) * 1000
    except ValueError:
        br = 0
    return {"lufs": abs(e.get("lufs", 0) - pw["lufs"]) <= pw["lufs_tol"], "peak": e.get("peak", 0) <= pw["peak"],
            "rauschen": e.get("rauschen", 0) <= pw["rauschen"], "kopf": e.get("kopf", 0) >= pw["kopf"] - 0.05,
            "schluss": e.get("schluss", 0) >= pw["schluss"] - 0.05, "rate": e.get("rate") == pw["rate"],
            "bitrate": abs((e.get("bitrate") or 0) - br) <= 2000,
            "dauer": abs((e.get("dauer") or 0) - (e.get("dauer_soll") or 0)) <= 0.5,
            "laenge": (e.get("dauer") or 0) <= pw["kapitel_max_min"] * 60}


def _m650_daten(book_id):
    import contextlib as _cl
    import io as _io
    from pipeline import s615_cover_final as P615, s650_hoerbuch as P
    b = bestellung.lesen(book_id)
    ents = P.entscheidungen(book_id)
    ordner = config.book_dir(book_id)
    st = (status.laden(book_id)["stages"].get("650") or {}).get("teile") or {}
    d400 = _m200_lesen(book_id, "400_regie.json") or {}
    plan_fehler, gates = None, []
    try:
        with _cl.redirect_stdout(_io.StringIO()):
            gates = P.run(book_id, wer="monitor", trocken=True)
    except Exception as e:
        plan_fehler = f"{type(e).__name__}: {e}"
    gz = {g.scope: g for g in gates}
    sprachen, ohne = [], []
    for lg in b.audiosprachen():
        prof = P.profile_fuer(b, lg)
        if not prof:
            ohne.append(lg)
            continue
        man = P._json(P.pfad(book_id, lg), {}) or {}
        m520 = (_m200_lesen(book_id, f"520_pruefung_{lg}.json") or {}).get("eintraege") or {}
        t = st.get(lg) or {}
        profile = {}
        for p in prof:
            pw = P.profil_werte(ents, p)
            mp = (man.get("profile") or {}).get(p) or {}
            kap = []
            for e in mp.get("kapitel") or []:
                kap.append({k: e.get(k) for k in ("kapitel", "nr", "titel", "dauer", "dauer_soll", "lufs", "peak",
                                                  "rauschen", "kopf", "schluss", "rate", "bitrate", "gain_db")}
                           | {"saetze": len(e.get("saetze") or {}), "audio": _m5x_rel(ordner, e.get("datei")),
                              "ok": _m650_ampel(e, pw)})
            m4 = mp.get("m4b") or {}
            profile[p] = {"werte": pw, "kapitel": kap, "m4b": _m5x_rel(ordner, m4.get("datei")),
                          "m4b_dauer": m4.get("dauer"),
                          "hoerprobe": _m5x_rel(config.work_dir(book_id), os.path.join("_650", lg, f"hoerprobe_{p}.mp3")),
                          "dauer_min": round(sum(k["dauer"] or 0 for k in kap) / 60, 1),
                          "auffaellig": sum(1 for k in kap if not all(k["ok"].values()))}
        ansagen = [{"id": a.get("id"), "position": a.get("position"), "text": a.get("text"),
                    "sprechtext": a.get("sprechtext"),
                    "audio": _m5x_rel(ordner, (m520.get(f"hoerbuch/{a.get('id')}") or {}).get("datei"))}
                   for a in (d400.get("ansagen") or {}).get(lg) or []]
        cover = P615.ausgabe_pfad(book_id, lg, "quadrat") if "extern" in prof else None
        g = gz.get(lg)
        sprachen.append({
            "sprache": lg, "profile": profile, "zustand": t.get("zustand") or "offen", "wer": t.get("wer"),
            "wann": t.get("wann"), "gruende": t.get("gruende") or ((man.get("pruefung") or {}).get("gruende") or []),
            "hinweise": (man.get("pruefung") or {}).get("hinweise") or [],
            "probe": (g.ergebnis or {}).get("ergebnis") if g and g.ergebnis else None,
            "probe_gruende": (g.ergebnis or {}).get("gruende", []) if g and g.ergebnis else [],
            "freigabe": (ents.get("freigabe") or {}).get(lg), "extern": "extern" in prof,
            "ansagen": ansagen, "cover": _rel(cover) if cover and os.path.exists(cover) else None,
            "cover_stand": int(os.path.getmtime(cover)) if cover and os.path.exists(cover) else None,
            "gebaut": bool(man)})
    return {"plan_fehler": plan_fehler, "sprachen": sprachen, "ohne_hoerbuch": ohne,
            "regler": {"ausgabe": ents.get("ausgabe", "mp3"), "ansagen": ents.get("ansagen", "an"),
                       "profile": ents.get("profile") or {}},
            "standard": P.PROFILE, "werte": list(M650_WERTE),
            "offen": [s["sprache"] for s in sprachen if s["zustand"] == "mensch"],
            "protokoll": [{"wer": p.get("wer"), "wann": p.get("wann"),
                           "was": {k: str(v)[:120] for k, v in p.items() if k not in ("wer", "wann")}}
                          for p in (ents.get("protokoll") or [])[-15:]]}


def _m650_argv(book_id, e, wer):
    from pipeline import s650_hoerbuch as P
    b = bestellung.lesen(book_id)
    a = [PY, "-m", "pipeline.s650_hoerbuch", book_id, "--wer", wer]
    if e.get("freigeben"):
        if any(e.get(k) not in (None, "", {}, [], False) for k in ("profil", "ausgabe", "ansagen", "neu", "sprache", "trocken")):
            raise ValueError("Hörprobe allein freigeben (erst Änderungen übernehmen und anhören)")
        grund = " ".join(str(e.get("grund") or "").split())
        return a + ["--freigeben"] + ([f"--grund={grund}"] if grund else [])
    if e.get("profil"):
        if s080_mandant.rolle(wer) != "admin":
            raise PermissionError("Profilwerte ändert nur Admin (CK 21.11.2026)")
        for p, kv in e["profil"].items():
            if p not in P.PROFILE:
                raise ValueError(f"Profil {p!r} unbekannt")
            for k, v in (kv or {}).items():
                if k not in M650_WERTE:
                    raise ValueError(f"Profilwert {k!r} nicht im Monitor")
                alt = P.PROFILE[p][k]
                if isinstance(alt, str):
                    v = str(v).strip()
                    if not re.fullmatch(r"\d{2,3}k", v):
                        raise ValueError(f"{p}:{k} Format z. B. 128k")
                else:
                    v = type(alt)(v)
                a.append(f"--profil={p}:{k}={v}")
    if e.get("ausgabe") is not None:
        if e["ausgabe"] not in ("mp3", "m4b", "beide"):
            raise ValueError("Ausgabe mp3|m4b|beide")
        a.append(f"--ausgabe={e['ausgabe']}")
    if e.get("ansagen") is not None:
        if e["ansagen"] not in ("an", "aus"):
            raise ValueError("Ansagen an|aus")
        a.append(f"--ansagen={e['ansagen']}")
    for lg in e.get("sprache") or []:
        if lg not in b.audiosprachen():
            raise ValueError(f"Sprache {lg!r} ohne Hörbuch")
        a.append(f"--sprache={lg}")
    if e.get("neu"):
        a.append("--neu")
    if e.get("trocken"):
        a.append("--trocken")
    return a


MONITOR_DATEN["650"] = _m650_daten
MONITOR_SPEICHERN["650"] = _m650_argv


# ---- 620/630 ePub (Steckbrief STECKBRIEFE_620-710: EIN Monitor fuer 620 und 630, Reiter je Sprache; Kacheln
#      Sprache x Variante mit Pruefwerten vs. Schwelle, geklebte Kapitel (-> 200), Leseansicht aus dem gebauten
#      XHTML (CK 21.11.2026, kein epub.js), Audio-Variante mit Satzmarkierung aus SMIL; Regler Mobil-Absaetze,
#      Bilder, Fussnoten, Kolophon (nur Admin), Sprache neu bauen; Freigabe je Stage ueber --freigeben --grund)
def _m620_kacheln(book_id):
    from pipeline import s620_epub_original as P
    b = bestellung.lesen(book_id)
    d = status.laden(book_id)
    man = (P._json(P.manifest_pfad(book_id)) or {}).get("varianten") or {}
    out = []
    for stg in (P.STAGE_Q, P.STAGE_Z):
        teile = (d["stages"].get(stg) or {}).get("teile") or {}
        for lg, var in P.varianten(b, stg):
            sc = f"{lg}:{var}"
            t, mi = teile.get(sc) or {}, man.get(sc) or {}
            met, gm = mi.get("metriken") or {}, t.get("metriken") or {}
            pfad = P.ausgabe_pfad(book_id, lg, var)
            ec = met.get("epubcheck") or {}
            werte = [("epubcheck", ec.get("fehler"), 0, ec.get("fehler") == 0 if ec else None, "Fehler"),
                     ("textabgleich", met.get("textabgleich"), P.SCHWELLEN["textabgleich_min"],
                      (met.get("textabgleich") or 0) >= P.SCHWELLEN["textabgleich_min"] if met else None, ""),
                     ("kapitel", met.get("kapitel_epub"), gm.get("kapitel"),
                      met.get("kapitel_epub") == gm.get("kapitel") if met and gm.get("kapitel") else None, ""),
                     ("vermerke", met.get("vermerke_ist"), None, None, ""),
                     ("bilder", met.get("bilder_epub"), met.get("bilder_soll"),
                      met.get("bilder_epub") == met.get("bilder_soll") if met else None, ""),
                     ("fussnoten", met.get("noten_epub"), met.get("noten_soll"),
                      met.get("noten_epub") == met.get("noten_soll") if met else None, "")]
            if stg == P.STAGE_Z:
                werte.append(("fallback", gm.get("fallback"), P.SCHWELLEN["fallback_max"],
                              gm.get("fallback") == 0 if gm.get("fallback") is not None else None, "Saetze"))
            if var == "audio":
                werte.append(("smil", gm.get("smil_abdeckung"), P.SCHWELLEN["smil_min"],
                              (gm.get("smil_abdeckung") or 0) >= P.SCHWELLEN["smil_min"]
                              if gm.get("smil_abdeckung") is not None else None, ""))
            out.append({"scope": sc, "stage": stg, "sprache": lg, "variante": var,
                        "zustand": t.get("zustand") or "offen", "wer": t.get("wer"), "wann": t.get("wann"),
                        "gruende": t.get("gruende") or [], "hinweise": t.get("hinweise") or [],
                        "werte": [{"name": n, "ist": i, "soll": s_, "ok": o, "einheit": e_} for n, i, s_, o, e_ in werte],
                        "geklebt": gm.get("geklebt_kapitel") or [], "warnungen": ec.get("warnungen"),
                        "meldungen": (ec.get("meldungen") or [])[:10], "fallback_ids": gm.get("fallback_ids") or [],
                        "datei": _rel(pfad) if os.path.isfile(pfad) else None,
                        "mb": round(os.path.getsize(pfad) / 1e6, 1) if os.path.isfile(pfad) else None,
                        "gebaut": mi.get("gebaut"), "titel": mi.get("titel")})
    return b, out


def _m620_daten(book_id):
    from pipeline import s620_epub_original as P
    b, kacheln = _m620_kacheln(book_id)
    ents = P.entscheidungen(book_id)
    prot = (P._json(P.entscheidungen_pfad(book_id)) or {}).get("protokoll") or []
    return {"kacheln": kacheln, "quellsprache": b.quellsprache, "verlag": b.mandant_art == "verlag",
            "sprachen": list(dict.fromkeys(k["sprache"] for k in kacheln)),
            "regler": {k: ents.get(k) for k in ("mobil", "mobil_laenge", "bilder", "fussnoten", "kolophon")},
            "standard": {k: v for k, v in P.REGLER.items()},
            "offen": {s: [k["scope"] for k in kacheln if k["stage"] == s and k["zustand"] == "mensch"]
                      for s in (P.STAGE_Q, P.STAGE_Z)},
            "protokoll": [{"wer": p.get("wer"), "wann": p.get("wann"), "was": ", ".join(p.get("was") or [])}
                          for p in prot[-15:]]}


def _m620_teil(book_id, q):
    """Leseansicht: ?scope=<lg>:<variante>&seite=N -> Seitenliste (Spine), XHTML als srcdoc (CSS + Bilder inline),
    Audio-Variante zusaetzlich Kapitel-MP3 (aus dem EPUB nach work/_620/ entpackt) und SMIL-Clips."""
    import base64 as _b64
    import posixpath as _pp
    import zipfile as _zf
    from pipeline import s620_epub_original as P
    sc = q.get("scope") or ""
    m = re.fullmatch(r"([a-z]{2,3}):(text|audio)", sc)
    if not m:
        raise ValueError("scope <lg>:text|audio")
    pfad = P.ausgabe_pfad(book_id, m.group(1), m.group(2))
    if not os.path.isfile(pfad):
        raise ValueError(f"{sc}: ePub noch nicht gebaut")
    with _zf.ZipFile(pfad) as z:
        namen = set(z.namelist())
        cont = z.read("META-INF/container.xml").decode("utf-8")
        opf = re.search(r'full-path="([^"]+)"', cont).group(1)
        basis = _pp.dirname(opf)
        o = z.read(opf).decode("utf-8")
        items = {mm.group("id"): mm.group("href") for mm in re.finditer(
            r'<item\b(?=[^>]*\bid="(?P<id>[^"]+)")(?=[^>]*\bhref="(?P<href>[^"]+)")[^>]*>', o)}
        overlay = {mm.group(1): mm.group(2) for mm in re.finditer(
            r'<item\b[^>]*\bid="([^"]+)"[^>]*\bmedia-overlay="([^"]+)"', o)}
        spine = re.findall(r'<itemref\b[^>]*\bidref="([^"]+)"', o)
        seiten = []
        for i in spine:
            h = items.get(i)
            if not h:
                continue
            x = z.read(_pp.join(basis, h)).decode("utf-8", "replace")
            t = re.search(r"<h[12][^>]*>(.*?)</h[12]>", x, re.S) or re.search(r"<title>(.*?)</title>", x, re.S)
            seiten.append({"id": i, "href": h, "titel": re.sub(r"<[^>]+>|\s+", " ", t.group(1)).strip() if t else i})
        n = max(0, min(int(q.get("seite") or 0), len(seiten) - 1))
        s = seiten[n]
        voll = _pp.join(basis, s["href"])
        ordner = _pp.dirname(voll)
        x = z.read(voll).decode("utf-8", "replace")

        def css(mm):
            p = _pp.normpath(_pp.join(ordner, mm.group(1)))
            return f"<style>{z.read(p).decode('utf-8', 'replace')}</style>" if p in namen else ""
        x = re.sub(r'<link\b[^>]*\bhref="([^"]+\.css)"[^>]*/?>', css, x)

        def bild(mm):
            p = _pp.normpath(_pp.join(ordner, mm.group(2)))
            if p not in namen or z.getinfo(p).file_size > 3_000_000:
                return mm.group(0)
            ext = os.path.splitext(p)[1].lower()
            mt = P.BILD_MEDIA.get(ext, "application/octet-stream")
            return f'{mm.group(1)}="data:{mt};base64,{_b64.b64encode(z.read(p)).decode()}"'
        x = re.sub(r'\b(src|xlink:href)="([^"]+\.(?:jpe?g|png|gif|svg|webp))"', bild, x, flags=re.I)
        x = re.sub(r"<script\b.*?</script>", "", x, flags=re.S | re.I)
        x = re.sub(r"^<\?xml[^>]*>\s*", "", x)
        aus = {"seiten": [t["titel"] for t in seiten], "seite": n, "html": x, "clips": [], "audio": None}
        sm = overlay.get(s["id"])
        if sm and items.get(sm):
            sp = _pp.normpath(_pp.join(basis, items[sm]))
            smil = z.read(sp).decode("utf-8", "replace")
            clips, quelle = [], None
            for mm in re.finditer(r'<text\s+src="[^"#]*#([^"]+)"\s*/>\s*<audio\s+src="([^"]+)"\s+clipBegin="([\d.]+)s"\s+'
                                  r'clipEnd="([\d.]+)s"', smil):
                clips.append([mm.group(1), float(mm.group(3)), float(mm.group(4))])
                quelle = quelle or _pp.normpath(_pp.join(_pp.dirname(sp), mm.group(2)))
            if quelle in namen:
                ziel = os.path.join(config.work_dir(book_id), "_620", sc.replace(":", "_"), _pp.basename(quelle))
                info = z.getinfo(quelle)
                if not (os.path.isfile(ziel) and os.path.getsize(ziel) == info.file_size
                        and os.path.getmtime(ziel) >= os.path.getmtime(pfad)):
                    os.makedirs(os.path.dirname(ziel), exist_ok=True)
                    with z.open(quelle) as f_, open(ziel + ".tmp", "wb") as g_:
                        shutil.copyfileobj(f_, g_)
                    os.replace(ziel + ".tmp", ziel)
                aus["audio"] = _rel(ziel)
            aus["clips"] = clips
    return aus


def _m620_argv_fuer(stage):
    def f(book_id, e, wer):
        from pipeline import s620_epub_original as P
        b = bestellung.lesen(book_id)
        mod = {P.STAGE_Q: "pipeline.s620_epub_original", P.STAGE_Z: "pipeline.s630_epub_zielsprache"}
        kopf = lambda s: [PY, "-m", mod[s], book_id, "--wer", wer]
        if e.get("freigeben"):
            if any(e.get(k) not in (None, "", {}, [], False) for k in
                   ("mobil", "mobil_laenge", "bilder", "fussnoten", "kolophon", "sprache", "neu")):
                raise ValueError("Freigabe allein auslösen (erst Änderungen übernehmen und ansehen)")
            grund = " ".join(str(e.get("grund") or "").split())
            return kopf(stage) + ["--freigeben"] + ([f"--grund={grund}"] if grund else [])
        regler = []
        for k in ("mobil", "bilder", "fussnoten"):
            if e.get(k) is not None:
                if e[k] not in ("an", "aus"):
                    raise ValueError(f"{k} an|aus")
                regler.append(f"--{k}={e[k]}")
        if e.get("mobil_laenge") not in (None, ""):
            n = int(e["mobil_laenge"])
            if not 80 <= n <= 2000:
                raise ValueError("Mobil-Länge 80–2000 Zeichen")
            regler.append(f"--mobil-laenge={n}")
        for lg, t in (e.get("kolophon") or {}).items():
            if s080_mandant.rolle(wer) != "admin":
                raise PermissionError("Kolophon ändert nur Admin")
            if lg not in b.sprachen:
                raise ValueError(f"Kolophon: Sprache {lg!r} nicht bestellt")
            regler.append(f"--kolophon={lg}={' '.join(str(t).split())}")
        stg_lg = {s: [lg for lg, _ in P.varianten(b, s)] for s in (P.STAGE_Q, P.STAGE_Z)}
        neu = list(e.get("sprache") or [])
        for lg in neu:
            if not any(lg in v for v in stg_lg.values()):
                raise ValueError(f"Sprache {lg!r} ohne ePub")
        folge = []
        for s in (P.STAGE_Q, P.STAGE_Z):
            if not stg_lg[s]:
                continue
            mine = [lg for lg in neu if lg in stg_lg[s]]
            if not (regler or mine):
                continue
            a = kopf(s) + (regler if not folge else [])
            if mine and not regler:
                a += [f"--sprache={lg}" for lg in dict.fromkeys(mine)]
            if mine:
                a.append("--neu")
            folge.append(a)
        if not folge:
            folge = [kopf(stage)]
        return folge if len(folge) > 1 else folge[0]
    return f


MONITOR_DATEN["620"] = MONITOR_DATEN["630"] = _m620_daten
MONITOR_TEIL["620"] = MONITOR_TEIL["630"] = _m620_teil
MONITOR_SPEICHERN["620"] = _m620_argv_fuer("620")
MONITOR_SPEICHERN["630"] = _m620_argv_fuer("630")


# ---- 640 Teaser (Steckbrief STECKBRIEFE_620-710 640: je Sprache Teaser am Stueck + Satzliste mit Player und Befund,
#      Stimme/Engine/Stil/Tempo, Kosten; Satz neu vertonen (kostet) / annehmen mit Grund; Regler je Sprache;
#      Verlag: Anhoeren und Freigeben ueber den Rahmen (gilt bei gleichem ausgabe_hash))
M640_GRUND = {"dauer": "Länge passt nicht zum Text", "leer": "kein hörbarer Ton", "rand": "Anfang/Ende abgeschnitten oder zu lang",
              "ohne_fa": "Satzgrenzen nicht gefunden", "lufs": "Lautstärke", "spitze": "zu laut (Spitze)",
              "gekippt": "falsche Sprache / unverständlich", "verdacht": "Text weicht ab"}


def _m640_daten(book_id):
    from pipeline import s640_teaser as P
    from pipeline.s600_klappentext import autor_laden
    b = bestellung.lesen(book_id)
    ordner = config.book_dir(book_id)
    rg = P.regler(book_id)
    ents = P.entscheidungen(book_id)
    an = ents.get("annahmen") or {}
    man = P._json(config.work_path(book_id, "640_teaser"), {}) or {}
    ein, mmeta = man.get("eintraege") or {}, man.get("meta") or {}
    k600 = _m200_lesen(book_id, "600_klappentext.json") or {}
    meta, blurb = k600.get("meta") or {}, k600.get("blurb") or {}
    aj = autor_laden(book_id)
    st = (status.laden(book_id)["stages"].get("640") or {}).get("teile") or {}
    out = []
    for lg in P.sprachen(b):
        ss = P.saetze(blurb, lg)
        try:
            info, fe, rs = P.stimme_waehlen(book_id, b, lg, meta, aj, rg) if ss else (None, "kein Klappentext", "600")
        except Exception as e:
            info, fe, rs = None, f"{type(e).__name__}: {e}", "640"
        zeilen = []
        for s in ss:
            e = ein.get(f"{lg}/{s['id']}") or {}
            gr = e.get("grund")
            ok_an = bool(gr) and an.get(f"{lg}/{s['id']}") == e.get("datei_hash")
            zeilen.append({"id": s["id"], "block": s.get("block") or e.get("block"), "text": s["text"],
                           "audio": _m5x_rel(ordner, e.get("datei")), "dauer": e.get("dauer"), "lufs": e.get("lufs"),
                           "peak": e.get("peak"), "rand": e.get("rand"), "cer": e.get("cer"),
                           "abschrift": e.get("abschrift"), "versuche": e.get("versuche"),
                           "grund": gr, "grund_text": M640_GRUND.get(gr, gr) if gr else None, "angenommen": ok_an,
                           "aktuell": e.get("text") == s["text"],
                           "kosten": round(P.kosten(info, len(s["text"])), 4) if info else None})
        t = st.get(lg) or {}
        mm = mmeta.get(lg) or {}
        out.append({"sprache": lg, "zustand": t.get("zustand") or "offen", "wer": t.get("wer"), "wann": t.get("wann"),
                    "gruende": t.get("gruende") or [], "audio_bestellt": lg in b.audiosprachen(),
                    "stimme": (info or {}).get("stimme") or mm.get("stimme"), "engine": (info or {}).get("engine") or mm.get("engine"),
                    "quelle": (info or {}).get("quelle") or mm.get("quelle"), "stimm_grund": (info or {}).get("grund") or mm.get("grund"),
                    "stimm_fehler": fe, "stimm_ruecksprung": rs, "stil": mm.get("stil"), "tempo": mm.get("tempo"),
                    "saetze": zeilen, "kosten_alle": round(P.kosten(info, sum(len(z["text"]) for z in zeilen)), 4) if info else None,
                    "auffaellig": sum(1 for z in zeilen if z["grund"] and not z["angenommen"])})
    return {"sprachen": out, "verlag": b.mandant_art == "verlag",
            "regler": {k: rg.get(k) for k in ("stimme", "stil", "engine", "tempo", "aussprache")},
            "eigen": (ents.get("regler") or {}),
            "protokoll": [{"wer": p.get("wer"), "wann": p.get("wann"),
                           "was": {k: str(v)[:120] for k, v in p.items() if k not in ("wer", "wann")}}
                          for p in (ents.get("protokoll") or [])[-15:]]}


def _m640_argv(book_id, e, wer):
    from pipeline import s640_teaser as P
    b = bestellung.lesen(book_id)
    lgs = P.sprachen(b)
    a = [PY, "-m", "pipeline.s640_teaser", book_id, "--wer", wer]
    man = (P._json(config.work_path(book_id, "640_teaser"), {}) or {}).get("eintraege") or {}

    def ziel(x):
        lg, _, sid = str(x).partition(":")
        if lg not in lgs or f"{lg}/{sid}" not in man or not re.fullmatch(r"[\w-]+", sid):
            raise ValueError(f"Satz {x!r} unbekannt")
        return f"{lg}:{sid}"
    an = [ziel(x) for x in e.get("annehmen") or []]
    if an:
        grund = " ".join(str(e.get("grund") or "").split())
        if not grund:
            raise ValueError("Annehmen braucht einen Grund")
        if e.get("trocken"):
            raise ValueError("Annehmen wird sofort geschrieben – Probe ohne Annehmen")
        a += [f"--annehmen={x}" for x in an] + [f"--grund={grund}"]
    a += [f"--satz={ziel(x)}" for x in e.get("satz") or []]
    for k in ("stimme", "stil", "engine", "tempo"):
        for lg, v in (e.get(k) or {}).items():
            if lg not in lgs:
                raise ValueError(f"{k}: Sprache {lg!r} ohne Teaser")
            if v in (None, ""):
                v = "weg"
            elif k == "engine" and v not in ("gemini", "chatterbox"):
                raise ValueError("Engine gemini|chatterbox")
            elif k == "tempo":
                v = float(v)
                if not 0.5 <= v <= 2.0:
                    raise ValueError("Tempo 0,5–2,0")
                v = f"{v:g}"
            elif k == "stimme" and not re.fullmatch(r"[\w-]+", str(v)):
                raise ValueError("Stimme: Name aus dem Stimmarchiv")
            a.append(f"--{k}={lg}={' '.join(str(v).split())}")
    if e.get("aussprache") is not None:
        if e["aussprache"] not in ("an", "aus"):
            raise ValueError("Aussprache an|aus")
        a.append(f"--aussprache={e['aussprache']}")
    for lg in e.get("sprache") or []:
        if lg not in lgs:
            raise ValueError(f"Sprache {lg!r} ohne Teaser")
        a.append(f"--sprache={lg}")
    if e.get("neu"):
        a.append("--neu")
    if e.get("trocken"):
        a.append("--trocken")
    return a


MONITOR_DATEN["640"] = _m640_daten
MONITOR_SPEICHERN["640"] = _m640_argv


# ---- 700 Auslieferungs-Vertrag (Steckbrief STECKBRIEFE_620-710 700: Produktmatrix Scope x Artefakt (Stage, Datei,
#      Gate, Hash, Befund) gruen/rot mit Sprung in den Monitor der Stage; liefern ja/nein; zurueckhalten mit Grund /
#      wieder liefern; Verlag-Endabnahme je Produkt). Daten aus dem letzten Lauf (work/700_guard.json) – ein
#      Probelauf hasht alle Auslieferungsdateien (Art of War ~1 min) und gehoert nicht in die Anzeige.
def _m700_daten(book_id):
    from pipeline import s700_guard as P
    b = bestellung.lesen(book_id)
    g = P._json(P.pfad(book_id), {}) or {}
    ents = P.entscheidungen(book_id)
    teile = (status.laden(book_id)["stages"].get("700") or {}).get("teile") or {}
    prod = g.get("produkte") or {}
    zeilen = []
    for sc, p, kanal in P.scopes(b):
        x = prod.get(sc) or {}
        t = teile.get(sc) or {}
        zeilen.append({"scope": sc, "sprache": p["sprache"], "inhalt": p["inhalt"], "stufe": p["stufe"], "kanal": kanal,
                       "zustand": t.get("zustand") or "offen", "wer": t.get("wer"), "wann": t.get("wann"),
                       "geprueft": bool(x), "ergebnis": x.get("ergebnis"), "liefern": x.get("liefern"),
                       "zurueckgehalten": (ents.get("zurueckhalten") or {}).get(sc),
                       "gruende": x.get("gruende") or [], "ruecksprung": x.get("ruecksprung"),
                       "artefakte": [{k: a.get(k) for k in ("stage", "scope", "name", "datei", "gate", "befunde", "ruecksprung")}
                                     for a in x.get("artefakte") or []]})
    idd = g.get("id_deckung") or {}
    return {"zeit": g.get("zeit"), "produkte": zeilen, "verlag": b.mandant_art == "verlag",
            "id_deckung": {"ok": idd.get("ok"), "ids": idd.get("ids"), "fehlt": {k: len(v) for k, v in (idd.get("fehlt") or {}).items()}},
            "gemini_kanaele": list(P.gemini_kanaele()),
            "protokoll": [p for p in (ents.get("protokoll") or [])[-15:]]}


def _m700_argv(book_id, e, wer):
    from pipeline import s700_guard as P
    b = bestellung.lesen(book_id)
    ok = {s for s, _, _ in P.scopes(b)}
    halt = P.entscheidungen(book_id).get("zurueckhalten") or {}
    kopf = [PY, "-m", "pipeline.s700_guard", book_id, "--wer", wer]
    folge = []
    grund = " ".join(str(e.get("grund") or "").split())
    for sc in e.get("zurueckhalten") or []:
        if sc not in ok:
            raise ValueError(f"Produkt {sc!r} nicht bestellt")
        if not grund:
            raise ValueError("Zurückhalten braucht einen Grund")
        folge.append(kopf + [f"--zurueckhalten={sc}", f"--grund={grund}"])
    for sc in e.get("liefern") or []:
        if sc not in halt:
            raise ValueError(f"Produkt {sc!r} ist nicht zurückgehalten")
        folge.append(kopf + [f"--liefern={sc}"])
    if e.get("trocken"):
        if folge:
            raise ValueError("Zurückhalten/Liefern wird sofort geschrieben – Probe ohne Änderungen")
        return kopf + ["--trocken"]
    if not folge:
        return kopf
    return folge if len(folge) > 1 else folge[0]


MONITOR_DATEN["700"] = _m700_daten
MONITOR_SPEICHERN["700"] = _m700_argv


# ---- 710 Auslieferung (Steckbrief STECKBRIEFE_620-710 710: je Sprache x Kanal Ziel, Dateien, Katalogstatus,
#      Extern-Paket mit Metadaten/Plattformen; Regler Ziel/Bitrate/nur Manifest/Kanal/Probelauf; Freigaben
#      "Im Katalog freischalten", "Extern hochgeladen" je Sprache; Werk zurueckziehen nur Admin (CK 21.11.2026)).
#      Daten aus work/710_export.json; Dateien neu/geaendert/verwaist zeigt der Probelauf (--dry) im Lauf-Log.
ZIEL_NAMEN = {"lokal": "Mockup", "gcs": "Cloud / App"}


def _m710_lieferung(b, exp, teile, std, zurueckgezogen):
    """Wo ist das Werk ausgeliefert (CK 13.12.2026)? Je erwartetem Ziel (Standard + config.AUSLIEFERUNG_ZUSATZ):
    stand ok | unsichtbar | unvollstaendig | abweichend (anderer Stand als das Standardziel) | zurueckgezogen | fehlt."""
    from pipeline import s710_cloud_export as P
    arten = list(dict.fromkeys([std] + [z.split(":", 1)[0] for z in getattr(config, "AUSLIEFERUNG_ZUSATZ", []) or []]))
    soll = [f"{lg}:{k}" for lg in b.sprachen for k in P.KANAELE if k != "extern" and b.hat(sprache=lg, kanal=k)
            and (teile.get(f"{lg}:{k}") or {}).get("zustand") != "entfaellt"]
    ziele = list((exp.get("ziele") or {}).values())
    hash_std = {}
    for z in ziele:
        if z.get("art") == std:
            hash_std = {s: x.get("ausgabe_hash") for s, x in (z.get("scopes") or {}).items()}
    out = []
    for art in arten:
        z = next((x for x in ziele if x.get("art") == art), None)
        sc = (z or {}).get("scopes") or {}
        da = [s for s in soll if s in sc]
        fehlt = [s for s in soll if s not in sc or sc[s].get("ergebnis") == "stopp"]
        alt = [s for s in da if hash_std.get(s) and sc[s].get("ausgabe_hash") and sc[s]["ausgabe_hash"] != hash_std[s]]
        stand = ("fehlt" if not da else "zurueckgezogen" if zurueckgezogen else "unvollstaendig" if fehlt
                 else "unsichtbar" if not z.get("sichtbar") or any(sc[s].get("ergebnis") == "mensch" for s in da)
                 else "abweichend" if alt else "ok")
        out.append({"art": art, "name": ZIEL_NAMEN.get(art, art), "stand": stand, "fehlt": fehlt if da else [],
                    "zeit": max((sc[s].get("zeit") or "" for s in da), default=None),
                    "inhalte": {s.split(":")[0]: sc[s].get("inhalte") or [] for s in da if s.endswith(":taella")},
                    "epub": [s.split(":")[0] for s in da if s.endswith(":epub")]})
    return out


def _m710_titel(exp):
    """Titel, unter denen das Werk im Mockup steht ({lg: titel}); nur lokaler Katalog, kein Netz."""
    from pipeline import s710_cloud_export as P
    for kenn, z in (exp.get("ziele") or {}).items():
        if z.get("art") == "lokal" and z.get("katalog"):
            try:
                return (P.katalog_hat(P.ziel_aus(kenn), z["katalog"], z.get("werk_id")) or {}).get("titel") or {}
            except Exception:
                return {}
    return {}


def _m710_daten(book_id):
    from pipeline import s700_guard as P7, s710_cloud_export as P, s710_kanaele as K
    b = bestellung.lesen(book_id)
    exp = P._json(P.pfad(book_id), {}) or {}
    ents = P.entscheidungen(book_id)
    teile = (status.laden(book_id)["stages"].get("710") or {}).get("teile") or {}
    std = P.standardziel()
    zusatz = {z.split(":", 1)[0] for z in getattr(config, "AUSLIEFERUNG_ZUSATZ", []) or []}
    ziele = []
    for kenn, z in (exp.get("ziele") or {}).items():
        sc = {}
        for s, x in (z.get("scopes") or {}).items():
            sc[s] = {"dateien": len(x.get("dateien") or {}),
                     "mb": round(sum((v or {}).get("groesse") or 0 for v in (x.get("dateien") or {}).values()) / 1e6, 1),
                     "zeit": x.get("zeit"), "ergebnis": x.get("ergebnis"), "gruende": x.get("gruende") or [],
                     "inhalte": x.get("inhalte"), "downloads": x.get("downloads")}
        ziele.append({"kennung": kenn, "art": z.get("art"), "standard": z.get("art") == std,
                      "zusatz": z.get("art") in zusatz, "name": ZIEL_NAMEN.get(z.get("art"), z.get("art")), "prefix": z.get("prefix"),
                      "katalog": z.get("katalog"), "sichtbar": z.get("sichtbar"), "bitrate": z.get("bitrate"),
                      "zeit": z.get("zeit"), "scopes": sc})
    extern = {}
    for lg, x in (exp.get("extern") or {}).items():
        meta = K._json(os.path.join(K.paket_dir(book_id, lg), "metadaten.json"), {}) or {}
        pk = (os.path.relpath(K.paket_dir(book_id, lg), BASE).replace("\\", "/")   # Download relativ zu read_layer
              if x.get("paket") else None)                                        # (710 speichert werkrelativ, 17.12.2026)
        extern[lg] = {"paket": pk, "dateien": len(x.get("dateien") or {}), "hochgeladen": x.get("hochgeladen"),
                      "ergebnis": x.get("ergebnis"), "gruende": x.get("gruende") or [], "zeit": x.get("zeit"),
                      "meta": {k: meta.get(k) for k in ("titel", "autor", "sprecher", "sprache", "isbn", "dauer_s")},
                      "plattformen": [{"name": v.get("name"), "zulaessig": v.get("zulaessig")}
                                      for v in (meta.get("plattformen") or {}).values()]}
    kanaele = []
    for lg in b.sprachen:
        for k in P.KANAELE:
            if b.hat(sprache=lg, kanal=k):
                t = teile.get(f"{lg}:{k}") or {}
                kanaele.append({"scope": f"{lg}:{k}", "sprache": lg, "kanal": k, "zustand": t.get("zustand") or "offen",
                                "gruende": (t.get("gate") or {}).get("gruende") or t.get("hinweise") or [],
                                "wer": t.get("wer"), "wann": t.get("wann"), "art": t.get("art"),
                                "lieferbar_700": P7.lieferbar(book_id, lg, k)})
    return {"lieferung": _m710_lieferung(b, exp, teile, std, ents.get("zurueckgezogen")), "titel": _m710_titel(exp),
            "standardziel": std, "ziele": ziele, "extern": extern, "kanaele": kanaele,
            "freigabe": ents.get("freigabe"), "zurueckgezogen": ents.get("zurueckgezogen"),
            "bitrate": (ents.get("bitrate") or {}).get("taella") or P.bitrate_std()["taella"],
            "bitrate_std": P.bitrate_std()["taella"], "privat": b.mandant_art == "user", "verlag": b.mandant_art == "verlag",
            "zustand_700": status.zustand(book_id, "700"),
            "protokoll": [{"wer": p.get("wer"), "wann": p.get("wann"), "aktion": p.get("aktion")}
                          for p in (ents.get("protokoll") or [])[-15:]]}


def _m710_argv(book_id, e, wer):
    from pipeline import s710_cloud_export as P
    b = bestellung.lesen(book_id)
    a = [PY, "-m", "pipeline.s710_cloud_export", book_id, "--wer", wer]
    grund = " ".join(str(e.get("grund") or "").split())
    if e.get("zurueckziehen"):
        if s080_mandant.rolle(wer) != "admin":
            raise PermissionError("Werk zurückziehen darf nur Admin (CK 21.11.2026)")
        if not grund:
            raise ValueError("Zurückziehen braucht einen Grund")
        a += ["--zurueckziehen", f"--grund={grund}"]
    if e.get("freigeben") or e.get("extern_hochgeladen"):
        s080_mandant.darf(book_id, "entscheiden", wer)
    if e.get("freigeben"):
        if e.get("zurueckziehen"):
            raise ValueError("Freischalten und Zurückziehen schließen sich aus")
        a.append("--freigeben")
    for lg in e.get("extern_hochgeladen") or []:
        if not b.hat(sprache=lg, kanal="extern"):
            raise ValueError(f"Kein Extern-Produkt {lg!r}")
        a.append(f"--extern-hochgeladen={lg}")
    if e.get("ziel") not in (None, ""):
        z = str(e["ziel"])
        if z not in ("gcs", "lokal"):
            raise ValueError("Ziel gcs|lokal")
        a.append(f"--ziel={z}")
    if e.get("bitrate") not in (None, ""):
        if not re.fullmatch(r"\d{2,3}k", str(e["bitrate"])):
            raise ValueError("Bitrate z. B. 96k")
        a.append(f"--bitrate={e['bitrate']}")
    for k in e.get("kanal") or []:
        if k not in P.KANAELE:
            raise ValueError(f"Kanal {k!r} unbekannt")
        a.append(f"--kanal={k}")
    for lg in e.get("sprache") or []:
        if lg not in b.sprachen:
            raise ValueError(f"Sprache {lg!r} nicht bestellt")
        a.append(f"--lang={lg}")
    if e.get("nur_manifest"):
        a.append("--nur-manifest")
    if e.get("trocken"):
        if any(e.get(k) for k in ("zurueckziehen", "freigeben", "extern_hochgeladen")):
            raise ValueError("Probelauf ohne Freigaben")
        a.append("--dry")
    return a


MONITOR_DATEN["710"] = _m710_daten
MONITOR_SPEICHERN["710"] = _m710_argv


# ---- Stage-Ergebnis (Monitor-Abschnitt "Ergebnis", CK 04.11.2026: Ergebnis je Stage ansehen)
ERGEBNIS_EXTRA = {"100": ["book.json", "raw.txt", "@author.json"], "110": ["book.json", "@author.json"], "115": ["book.json"], "120": ["raw_modernized.txt"],
                  "150": ["book.json", "work/ingest_bericht.json", "raw_modernized.txt"], "195": ["book.json"]}


def ergebnis(book_id, stage):
    """Dateien, die eine Stage hinterlaesst: Manifeste work/<stage>_* (auch Unterordner work/<stage>_*/),
    dazu je Stage feste Werkdateien (ERGEBNIS_EXTRA; '@' = Autorordner)."""
    stage = status._norm(stage)
    try:
        ordner = bestellung.werkordner(book_id)
        w = config.work_dir(book_id)
    except Exception as e:
        return {"fehler": str(e), "dateien": []}
    pfade = sorted(glob.glob(os.path.join(w, f"{stage}_*")))
    for x in ERGEBNIS_EXTRA.get(stage, []):
        if x.startswith("@"):
            try:
                a = bestellung.lesen(book_id).roh.get("author_slug")
                pfade.append(os.path.join(config.author_dir(a), x[1:]) if a
                             else os.path.join(os.path.dirname(os.path.dirname(ordner)), x[1:]))
            except Exception:
                pass
        else:
            pfade.append(os.path.join(ordner, x))
    out = []
    for p in pfade:
        for q in ([p] if os.path.isfile(p) else sorted(glob.glob(os.path.join(p, "**", "*"), recursive=True))
                  if os.path.isdir(p) else []):
            if not os.path.isfile(q):
                continue
            ext = os.path.splitext(q)[1].lower()
            art = ("json" if ext in (".json", ".jsonl") else "text" if ext in (".txt", ".md", ".log", ".csv", ".srt", ".vtt")
                   else "audio" if ext in (".wav", ".mp3", ".m4a", ".m4b", ".ogg") else "bild"
                   if ext in (".png", ".jpg", ".jpeg", ".webp") else "datei")
            out.append({"datei": os.path.relpath(q, BASE).replace("\\", "/"), "name": (os.path.relpath(q, w) if q.startswith(w) else os.path.relpath(q, ordner)
                                 if q.startswith(ordner) else os.path.basename(q)).replace("\\", "/"),
                        "art": art, "groesse": os.path.getsize(q),
                        "wann": dt.datetime.fromtimestamp(os.path.getmtime(q)).isoformat(timespec="seconds")})
            if len(out) >= 300:
                return {"dateien": out, "gekappt": True}
    return {"dateien": out}


# ---- Hilfe je Stage (config/stage_hilfe.json; Popup im Cockpit, Texte auch fuer docs/STAGE_SKRIPT.md)
def hilfe():
    import json as _j
    p = os.path.join(BASE, "config", "stage_hilfe.json")
    try:
        with open(p, encoding="utf-8") as f:
            return {k: v for k, v in _j.load(f).items() if not k.startswith("_")}
    except (OSError, ValueError):
        return {}


# ---- 550 Klangteppich
M550_PEGEL = (-30.0, 0.0)
M550_DUCK = (-24.0, 0.0)


def _m550_probe_satz(book_id, lg, spur, tid):
    """Endfassung (520 bzw. 500 bei audio_produktion "neu") des ersten Satzes einer Szene (fuer 'unter Sprache hoeren');
    None wenn nicht da."""
    from pipeline import endfassung as EF
    try:
        m5 = EF.manifest_end(book_id, bestellung.lesen(book_id), lg)
        if m5 is None:
            return None
        for sp in (spur, "hoerbuch"):
            k = f"{sp}/{tid}"
            e = m5.get(k) or {}
            if e and m5.datei_aktuell(k):
                return _m5x_rel(config.book_dir(book_id), m5._abs(e["datei"]))
    except Exception:
        pass
    return None


def _m550_daten(book_id):
    import json as _j
    from pipeline import s550_klangteppich as P
    b = bestellung.lesen(book_id)
    spuren = P.teppich_spuren(b)
    if not spuren:
        return {"bestellt": False, "sprachen": {}, "szenen": []}
    doc = P._json(P.pfad_szenen(book_id), {}) or {}
    ent = P.entscheidungen(book_id)
    rg = P.regler(book_id)
    t = config.TEPPICH
    ordner = config.book_dir(book_id)
    lg0 = sorted(spuren)[0]
    spur0 = spuren[lg0][0]
    szenen = []
    for s in doc.get("szenen") or []:
        s = dict(s)
        man = (ent.get("prompts") or {}).get(s["id"])
        an = (ent.get("szenen_an") or {}).get(s["id"], s.get("an", True))
        cp = os.path.join(P.clip_dir(book_id), s["clip"])
        da = os.path.isfile(cp)
        try:
            rms = P.clip_rms_db(cp) if da else None
        except Exception:
            rms = None
        szenen.append({
            "id": s["id"], "kapitel": s["kapitel"], "ort": s.get("ort"), "tageszeit": s.get("tageszeit"),
            "stimmung": s.get("stimmung"), "geraeusche": s.get("geraeusche"),
            "prompt": man or s.get("prompt"), "prompt_manuell": bool(man or s.get("prompt_manuell")),
            "an": bool(an), "clip_da": da, "clip": _m5x_rel(os.path.dirname(cp), s["clip"]) if da else None,
            "rms_db": rms, "probe_satz": _m550_probe_satz(book_id, lg0, spur0, s.get("von_knoten"))})
    fehlend = [s for s in szenen if s["an"] and not s["clip_da"]]
    sprachen = {}
    for lg, sp in spuren.items():
        mf = P._json(P.pfad_manifest(book_id, lg), {}) or {}
        sprachen[lg] = {"spuren": sp, "kapitel": {
            spur: {k: {"datei": _m5x_rel(ordner, e.get("datei")), "dauer": e.get("dauer"),
                       "szenen": len(e.get("szenen") or [])}
                   for k, e in ((mf.get("spuren") or {}).get(spur, {}).get("kapitel") or {}).items()}
            for spur in sp}}
    return {"bestellt": True, "sprachen": sprachen, "szenen": szenen, "vorhanden": bool(doc.get("szenen")),
            "regler": rg, "standard": {"pegel_db": t["pegel_db"], "ducking_db": t["ducking_db"]},
            "grenzen": {"pegel_db": M550_PEGEL, "ducking_db": M550_DUCK},
            "clip_s": t["sekunden"], "usd_je_clip": t["usd_je_clip"],
            "kosten_offen": round(len(fehlend) * float(t["usd_je_clip"]), 4), "clips_offen": len(fehlend),
            "protokoll": (ent.get("protokoll") or [])[-20:]}


def _m550_argv(book_id, e, wer):
    from pipeline import s550_klangteppich as P
    doc = P._json(P.pfad_szenen(book_id), {}) or {}
    ids = {s["id"] for s in doc.get("szenen") or []}
    a = [PY, "-m", "pipeline.s550_klangteppich", book_id, "--wer", wer]
    for sid, an in (e.get("szenen") or {}).items():
        if sid not in ids:
            raise ValueError(f"Szene {sid!r} unbekannt")
        a.append(f"--szene={sid}={'an' if an else 'aus'}")
    for sid, txt in (e.get("prompts") or {}).items():
        txt = " ".join(str(txt).split())
        if sid not in ids or not txt:
            raise ValueError(f"Prompt fuer {sid!r} ungueltig")
        a.append(f"--prompt={sid}={txt}")
    for sid in e.get("neu_clip") or []:
        if sid not in ids:
            raise ValueError(f"Szene {sid!r} unbekannt")
        a.append(f"--neu-clip={sid}")
    for k, (lo, hi), fl in (("pegel_db", M550_PEGEL, "--pegel"), ("ducking_db", M550_DUCK, "--ducking")):
        if e.get(k) not in (None, ""):
            x = float(e[k])
            if not lo <= x <= hi:
                raise ValueError(f"{k} {x} ausserhalb {lo}…{hi} dB")
            a.append(f"{fl}={x:g}")
    if e.get("freigabe"):
        a.append("--freigabe")
    if e.get("neu"):
        a.append("--neu")
    if e.get("trocken"):
        a.append("--trocken")
    return a


MONITOR_DATEN["550"] = _m550_daten
MONITOR_SPEICHERN["550"] = _m550_argv
