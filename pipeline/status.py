"""Phase 2, Fundament 1: Statusdatei je Werk -> books/<werk>/work/status.json.

Kommandozeile und Cockpit lesen und schreiben dieselbe Datei. Schreiben nur ueber
diese Funktionen: Sperrdatei (status.json.lock) + atomares Ersetzen (tmp -> os.replace).

Zustaende je Stage (Katalog GATE_KATALOG.md):
  offen      gebraucht, noch nicht gelaufen
  laeuft     Stage arbeitet gerade
  entfaellt  laut Bestellung (095) nicht gebraucht -> zaehlt fuer Nachfolger als frei
  frei       Gate bestanden (auto, Mensch-Freigabe oder Admin-Override)
  mensch     Gate wartet auf menschliche Entscheidung
  stopp      harter Halt
Gate-Ergebnis: auto | mensch | stopp (Rohentscheidung des Gates, vor Mensch/Override).
Teilbereiche (Kapitel x Sprache, Sprache x Variante ...) unter stages[NNN]["teile"][<scope>].

Wirksamer Stand (12.12.2026, Resiliente Kette): EINE Stelle fuer alle Folgestages -> wirksam(werk, stage, scope):
  frei | ausnahme | zurueckgehalten | platzhalter | nicht_lieferbar | entfaellt   -> Folgestages laufen (WIRKSAM_FREI)
  offen | laeuft | mensch | stopp                                                -> Folgestages warten
Bindende Entscheidungen:
  freigabe_hash   Mensch-Freigabe, gilt bis sich der Hash des Ergebnisses aendert (freigabe_gilt)
  ausnahmen       {pruefung: {fp, eingang, wer, grund}} – freigegebener Stopp; gilt, solange Pruefung (Wert, Text) und
                  Eingangs-Hash gleich sind. gate.Gate wertet sie aus, die Stage baut danach normal weiter.

CLI:
  python -m pipeline.status <werk>                         Uebersicht
  python -m pipeline.status <werk> --stage 310             Stage-Eintrag als JSON
  python -m pipeline.status <werk> --entscheiden 310 frei --wer CK --grund "..."
  python -m pipeline.status <werk> --override 320 --wer CK --rolle admin --grund "..."
  python -m pipeline.status <werk> --zuruecksetzen 310 --wer CK --grund "..."
"""
import argparse
import contextlib
import json
import os
import sys
import time
from datetime import datetime, timezone

SCHEMA = 1

# Katalog-Reihenfolge (GATE_KATALOG.md, 01.11.2026; 430 Fish-Regie seit 25.11.2026). 345 ist Teil von 340, 502 Teil von 500,
# 535 Teil von 530; 550 Klangteppich (BETA, Zusatz sound_carpet); 900/910 ausserhalb der Pipeline.
STAGES = ["080", "090", "095", "100", "110", "150", "115", "120", "190", "195", "200",
          "210", "300", "310", "320", "330", "340", "400", "420", "410", "430", "500", "510",
          "520", "530", "540", "550", "600", "610", "615", "650", "620", "630", "640", "700", "710"]

ZUSTAENDE = ("offen", "laeuft", "entfaellt", "frei", "mensch", "stopp")
GATE_ERGEBNISSE = ("auto", "mensch", "stopp")
FREI = ("frei", "entfaellt")
ARTEN = ("zurueckgehalten", "platzhalter", "nicht_lieferbar")          # genauere Art von 'entfaellt'
LIEFERBAR = ("frei", "ausnahme")                                       # wirksam: es gibt ein Ergebnis
WIRKSAM_FREI = LIEFERBAR + ARTEN + ("entfaellt",)                      # wirksam: blockiert nie
HASH_FELDER = ("ausgabe_hash", "eingang_hash", "bild_hash")            # Reihenfolge = Vorrang

LOCK_TIMEOUT_S = 30
LOCK_STALE_S = 120


def jetzt():
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def pfad(book_id):
    from config import config
    return os.path.join(config.work_dir(book_id), "status.json")


def _leer(book_id):
    return {"schema": SCHEMA, "book_id": book_id, "angelegt": jetzt(), "aktualisiert": None,
            "stages": {}, "protokoll": []}


def _stage_leer():
    return {"zustand": "offen", "gate": None, "metriken": {}, "hinweise": [],
            "versuche": 0, "teile": {}, "wer": None, "wann": None}


def _norm(stage):
    s = str(stage).strip()
    if s.isdigit():
        s = s.zfill(3)
    if s not in STAGES:
        raise ValueError(f"Unbekannte Stage {stage!r} (erlaubt: {', '.join(STAGES)})")
    return s


# ---------------------------------------------------------------- Lesen/Schreiben
def laden(book_id):
    """Status lesen. Fehlt die Datei -> leeres Schema (nicht gespeichert).
    Kaputte Datei -> Fehler (nie still ueberschreiben)."""
    p = pfad(book_id)
    if not os.path.exists(p):
        return _leer(book_id)
    with open(p, encoding="utf-8") as f:
        d = json.load(f)
    if d.get("schema") != SCHEMA:
        raise RuntimeError(f"{p}: Schema {d.get('schema')} != {SCHEMA}")
    return d


def _schreiben(book_id, d):
    p = pfad(book_id)
    d["aktualisiert"] = jetzt()
    tmp = f"{p}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=1)
        f.flush()
        os.fsync(f.fileno())
    for i in range(20):                       # Windows: Ziel kann kurz von Leser offen sein
        try:
            os.replace(tmp, p)
            return
        except PermissionError:
            time.sleep(0.05 * (i + 1))
    os.replace(tmp, p)


@contextlib.contextmanager
def _sperre(book_id):
    lock = pfad(book_id) + ".lock"
    t0 = time.time()
    while True:
        try:
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, f"{os.getpid()} {jetzt()}".encode())
            os.close(fd)
            break
        except FileExistsError:
            try:
                if time.time() - os.path.getmtime(lock) > LOCK_STALE_S:
                    os.remove(lock)               # verwaiste Sperre (abgestuerzter Prozess)
                    continue
            except FileNotFoundError:
                continue
            if time.time() - t0 > LOCK_TIMEOUT_S:
                raise TimeoutError(f"status.json gesperrt: {lock}")
            time.sleep(0.1)
    try:
        yield
    finally:
        with contextlib.suppress(FileNotFoundError):
            os.remove(lock)


@contextlib.contextmanager
def aendern(book_id):
    """with aendern(werk) as d: ...  -> sperren, lesen, aendern, atomar schreiben."""
    with _sperre(book_id):
        d = laden(book_id)
        yield d
        _schreiben(book_id, d)


def _st(d, stage):
    return d["stages"].setdefault(stage, _stage_leer())


def _ziel(d, stage, scope):
    st = _st(d, stage)
    if scope is None:
        return st
    t = st["teile"].setdefault(str(scope), _stage_leer())
    t.pop("teile", None)
    return t


def _protokoll(d, **eintrag):
    d["protokoll"].append({"wann": jetzt(), **eintrag})


# ---------------------------------------------------------------- Stage-API
def bedarf_setzen(book_id, laeuft, wer="095"):
    """Aus 095: laeuft = Menge der gebrauchten Stages. Alle anderen -> entfaellt.
    Gebrauchte, die auf entfaellt standen, gehen auf offen; andere bleiben."""
    laeuft = {_norm(s) for s in laeuft}
    with aendern(book_id) as d:
        for s in STAGES:
            st = _st(d, s)
            if s not in laeuft:
                st["zustand"] = "entfaellt"
            elif st["zustand"] == "entfaellt":
                st["zustand"] = "offen"
            st["wer"], st["wann"] = wer, jetzt()
        _protokoll(d, wer=wer, aktion="bedarf", stages=sorted(laeuft))


def entfaellt(book_id, stage, grund, wer="pipeline", scope=None, art=None):
    """Stage (bzw. Teil) stellt selbst fest, dass sie nicht gebraucht wird (z. B. 610 bei Cover aus 150,
    700 Produkt zurueckgehalten). art: zurueckgehalten | platzhalter | nicht_lieferbar (sonst schlicht entfaellt)."""
    stage = _norm(stage)
    if art is not None and art not in ARTEN:
        raise ValueError(f"Art {art!r} ungueltig")
    with aendern(book_id) as d:
        st = _ziel(d, stage, scope)
        gleich = st.get("zustand") == "entfaellt" and st.get("hinweise") == [grund]
        st.update(zustand="entfaellt", hinweise=[grund], art=art, wer=wer, wann=jetzt())
        if scope is not None:
            _gesamt_aus_teilen(_st(d, stage))
        if not gleich:
            _protokoll(d, wer=wer, aktion="entfaellt", stage=stage, scope=scope, grund=grund)


def warten(book_id, stage, grund, wer="pipeline", scope=None):
    """Stage (bzw. Teil) kann noch nicht laufen, weil ein Vorgaenger auf eine Entscheidung wartet oder steht:
    'offen' mit Hinweis, kein Stopp und keine eigene Frage. Freigabe und Ausnahmen bleiben erhalten."""
    stage = _norm(stage)
    with aendern(book_id) as d:
        z = _ziel(d, stage, scope)
        _signatur_sichern(z)
        z.update(zustand="offen", gate=None, hinweise=[grund], art=None, wer=wer, wann=jetzt())
        if scope is not None:
            _gesamt_aus_teilen(_st(d, stage))


def start(book_id, stage, wer="pipeline", scope=None):
    stage = _norm(stage)
    with aendern(book_id) as d:
        z = _ziel(d, stage, scope)
        if z.get("zustand") != "laeuft":   # 06.12.2026: Stand vor dem Lauf merken (Mensch-Freigabe bei gleichem Ergebnis)
            z["vorlauf"] = {"zustand": z.get("zustand"), "gate": z.get("gate"), "metriken": z.get("metriken")}
        z.update(zustand="laeuft", wer=wer, wann=jetzt())
        if scope is None:                  # neuer Lauf: Befunde/Hinweise des Vorlaufs gelten nicht mehr
            _signatur_sichern(z)
            z.update(gate=None, hinweise=[])
        else:
            _st(d, stage)["zustand"] = "laeuft"


def ergebnis(book_id, stage, gate, metriken=None, gruende=None, ruecksprung=None,
             hinweise=None, wer="pipeline", scope=None, pruefungen=None, eingang=None, ausnahmen=None):
    """Gate-Ergebnis schreiben. gate: auto -> frei, mensch -> mensch, stopp -> stopp.
    Ohne Gate (Stage ohne Pruefung) gate='auto' uebergeben.
    pruefungen: massgebliche Pruefungen [{name, text, fp, ausnehmbar, bei_fehler}] (Grundlage fuer Ausnahmen),
    eingang: Hash der Vorgaenger beim Lauf, ausnahmen: Namen der angewandten Ausnahmen."""
    stage = _norm(stage)
    if gate not in GATE_ERGEBNISSE:
        raise ValueError(f"Gate-Ergebnis {gate!r} ungueltig")
    zustand = {"auto": "frei", "mensch": "mensch", "stopp": "stopp"}[gate]
    with aendern(book_id) as d:
        z = _ziel(d, stage, scope)
        _signatur_sichern(z)
        ah_alt = (z.get("metriken") or {}).get("ausgabe_hash") if isinstance(z.get("metriken"), dict) else None
        z.update(zustand=zustand, metriken=metriken or {}, hinweise=list(hinweise or []),
                 gate={"ergebnis": gate, "gruende": list(gruende or []),
                       "ruecksprung": ruecksprung, "wann": jetzt(),
                       **({"pruefungen": pruefungen, "eingang": eingang} if pruefungen else {}),
                       **({"ausnahmen": list(ausnahmen)} if ausnahmen else {})},
                 art=None, wer=wer, wann=jetzt())
        sig = _signatur(gate, gruende, hinweise, metriken)
        ah_neu = (metriken or {}).get("ausgabe_hash") if isinstance(metriken, dict) else None
        # 06.12.2026 (CK, Earnest): Hat die Stage einen Ausgabe-Hash, zaehlt nur er als Ergebnisaenderung. Befundtexte,
        # mensch/auto oder "[Freigabe gilt]" machen Folgestages nicht mehr veraltet (sonst 700: "Gate 510 neuer").
        geaendert = (ah_neu != ah_alt) if (ah_neu is not None and ah_alt is not None) else z.get("signatur") != sig
        z["signatur"] = sig
        h_neu = hash_von(metriken)
        if z.get("freigabe_hash") and h_neu and z["freigabe_hash"] != h_neu:
            z.pop("freigabe_hash", None)   # anderes Ergebnis -> Freigabe gilt nicht mehr (ohne Hash: Lauf brach vorher ab)
        if geaendert:                      # Ergebnis geaendert -> Folgestages sind veraltet (Frische)
            z["stand"] = jetzt()
        if scope is not None:
            _gesamt_aus_teilen(_st(d, stage))
    return zustand


def hash_von(metriken):
    """Hash des Ergebnisses, an den eine Mensch-Freigabe gebunden ist (None = Stage ohne Hash)."""
    m = metriken if isinstance(metriken, dict) else {}
    return next((m[f] for f in HASH_FELDER if m.get(f)), None)


# Metriken, die sich bei jedem Lauf aendern, zaehlen nicht als Ergebnisaenderung.
FLUECHTIG = ("dauer", "sek", "wann", "zeitpunkt", "laufzeit")


def _signatur(gate, gruende, hinweise, metriken):
    import hashlib
    m = metriken or {}
    if isinstance(m, dict):
        m = {k: v for k, v in m.items() if not any(f in str(k).lower() for f in FLUECHTIG)}
    roh = json.dumps([gate, list(gruende or []), list(hinweise or []), m], sort_keys=True,
                     ensure_ascii=False, default=str)
    return hashlib.sha1(roh.encode("utf-8")).hexdigest()[:16]


def _zeit(t):
    try:
        return datetime.fromisoformat(t) if t else None
    except (TypeError, ValueError):
        return None


def _zeiten(st, feld):
    """Zeitpunkte von Stage + Teilen: feld 'stand' (letzte Ergebnisaenderung, Rueckfall Gate-Zeit)
    oder 'lauf' (letztes Gate-Ergebnis)."""
    out = []
    for t in [st] + list((st.get("teile") or {}).values()):
        g = (t.get("gate") or {}).get("wann")
        z = _zeit(t.get("stand") or g) if feld == "stand" else _zeit(g)
        if z:
            out.append(z)
    return out


def _signatur_sichern(z):
    """Altbestand ohne 'signatur': Signatur und Stand aus dem vorhandenen Gate nachtragen, bevor es
    ueberschrieben/geloescht wird – sonst gaelte der erste Neulauf als Ergebnisaenderung (Kaskade)."""
    g = z.get("gate")
    if "signatur" in z or not g:
        return
    z["signatur"] = _signatur(g.get("ergebnis"), g.get("gruende"), z.get("hinweise"), z.get("metriken"))
    z["stand"] = z.get("stand") or g.get("wann")


def vor_lauf(book_id, stage):
    """Stand der Stage VOR dem laufenden Lauf ({zustand, gate, metriken}) – fuer die Pruefung, ob eine
    Mensch-Freigabe bei gleichem Ausgabe-Hash weiter gilt. In der Kette setzt gate.vorgaenger_frei die Stage vorab
    auf 'laeuft' (gate geloescht); ohne diesen Rueckgriff verfiel jede Freigabe beim Wiederlauf (Earnest 05./06.12.)."""
    st = laden(book_id)["stages"].get(_norm(stage)) or {}
    v = st["vorlauf"] if st.get("zustand") == "laeuft" and st.get("vorlauf") else st
    fh = st.get("freigabe_hash")
    if fh and v.get("zustand") == "frei" and hash_von(v.get("metriken")) == fh:
        # Freigabe bestaetigt (ein spaeterer Lauf mit gleichem Ergebnis endete 'auto'): fuer die Stage-Pruefung
        # weiter wie "Mensch hat freigegeben" – sonst verfiel die Freigabe beim zweiten Wiederlauf (Earnest 06.12.)
        v = dict(v, gate=dict(v.get("gate") or {}, ergebnis="mensch"))
    return v


def freigabe_gilt(book_id, stage, h, scope=None, d=None):
    """Gilt eine Mensch-Freigabe fuer genau dieses Ergebnis (Hash h)? Einzige Stelle dafuer; Stages rufen
    gate.Gate.freigabe. Ein laufender Lauf ('laeuft') wird ueber den Vorlauf beruecksichtigt."""
    if not h:
        return False
    st = (d or laden(book_id))["stages"].get(_norm(stage)) or {}
    if scope is not None:
        st = (st.get("teile") or {}).get(str(scope)) or {}
    if st.get("freigabe_hash") == h:
        return True
    v = st["vorlauf"] if st.get("zustand") == "laeuft" and st.get("vorlauf") else st
    m = v.get("metriken") if isinstance(v.get("metriken"), dict) else {}        # Altbestand ohne freigabe_hash
    # Wiederlauf vor dem 12.12.2026 schrieb 'auto' mit Hinweis "[Mensch-Freigabe gilt, ...]": dieselbe Freigabe
    erteilt = (v.get("gate") or {}).get("ergebnis") == "mensch" \
        or any("Mensch-Freigabe gilt" in str(x) for x in v.get("hinweise") or [])
    return v.get("zustand") == "frei" and erteilt and h in [m.get(f) for f in HASH_FELDER]


def eingang(book_id, stage, scope=None, d=None):
    """Eingangs-Hash einer Stage: Ergebnis-Hashes ihrer Vorgaenger. Vorgaenger ohne eigenen Hash werden durch ihre
    Vorgaenger ersetzt. Bei Teilen zaehlen aus einem Vorgaenger mit Teilen nur die derselben Sprache."""
    import hashlib
    from pipeline import kette
    d = d or laden(book_id)
    lg = str(scope).split(":")[0] if scope is not None else None
    neu = kette.laeuft_neu({s for s, x in d["stages"].items() if x.get("zustand") != "entfaellt"})
    out, gesehen, stapel = {}, set(), list(kette.vorgaenger(stage, neu))
    while stapel:
        v = stapel.pop()
        if v in gesehen:
            continue
        gesehen.add(v)
        st = d["stages"].get(v) or {}
        if st.get("zustand") == "entfaellt":
            continue
        teile = st.get("teile") or {}
        if lg and any(sc.split(":")[0] == lg for sc in teile):
            teile = {sc: t for sc, t in teile.items() if sc.split(":")[0] == lg}
        hs = {sc: h for sc, t in teile.items() if (h := hash_von(t.get("metriken")))}
        if not teile and (h := hash_von(st.get("metriken"))):
            hs[""] = h
        if hs:
            out[v] = hs
        else:
            stapel.extend(kette.vorgaenger(v, neu))
    return hashlib.sha1(json.dumps(out, sort_keys=True).encode("utf-8")).hexdigest()[:16]


def fingerabdruck(name, wert, text):
    """Kennung einer Pruefung: gleicher Name, Wert und Text = dieselbe Frage."""
    import hashlib
    return hashlib.sha1(json.dumps([name, wert, text], sort_keys=True, ensure_ascii=False,
                                   default=str).encode("utf-8")).hexdigest()[:16]


def stand(book_id, stage, d=None):
    """Zeit der letzten Ergebnisaenderung (Stage oder ein Teil) – Bezug fuer Nachfolger. None = nie."""
    st = (d or laden(book_id))["stages"].get(_norm(stage)) or {}
    z = _zeiten(st, "stand")
    return max(z) if z else None


def gelaufen(book_id, stage, d=None):
    """Zeit des letzten Gate-Ergebnisses (Stage oder ein Teil). None = nie."""
    st = (d or laden(book_id))["stages"].get(_norm(stage)) or {}
    z = _zeiten(st, "lauf")
    return max(z) if z else None


def _gesamt_aus_teilen(st):
    """Stage-Zustand aus Teilen: stopp > mensch > laeuft > offen > frei."""
    zs = [t["zustand"] for t in st["teile"].values()]
    for z in ("stopp", "mensch", "laeuft", "offen"):
        if z in zs:
            st["zustand"] = z
            return
    if zs:
        st["zustand"] = "frei"


def versuch(book_id, stage, scope=None):
    """Reparaturzaehler +1, gibt neuen Stand zurueck."""
    stage = _norm(stage)
    with aendern(book_id) as d:
        z = _ziel(d, stage, scope)
        z["versuche"] = z.get("versuche", 0) + 1
        return z["versuche"]


def _binden(z, wer, grund):
    """Mensch-Freigabe festhalten: an den Ergebnis-Hash; Stage ohne Hash -> je Pruefung (Kostenfreigaben nie)."""
    h = hash_von(z.get("metriken"))
    if h:
        z["freigabe_hash"] = h
        return
    z.pop("freigabe_hash", None)
    _ausnahmen_eintragen(z, [p for p in (z.get("gate") or {}).get("pruefungen") or []
                             if p.get("bei_fehler") != "stopp" and not p["name"].startswith("kosten")], wer, grund)


def _ausnahmen_eintragen(z, pruefungen, wer, grund):
    for p in pruefungen:
        z.setdefault("ausnahmen", {})[p["name"]] = {
            "fp": p["fp"], "eingang": p.get("eingang") or (z.get("gate") or {}).get("eingang"), "text": p["text"],
            "wer": wer, "grund": grund, "wann": jetzt()}


def _loesen(z):
    """Anhalten/Zuruecksetzen: gebundene Freigabe und Ausnahmen gelten nicht mehr."""
    z.pop("freigabe_hash", None)
    z.pop("ausnahmen", None)


def entscheiden(book_id, stage, nach, wer, grund, scope=None, rolle="kurator"):
    """Mensch-Entscheidung an einem Gate im Zustand 'mensch': nach = frei | stopp | offen (neu)."""
    stage = _norm(stage)
    if nach not in ("frei", "stopp", "offen"):
        raise ValueError("nach muss frei/stopp/offen sein")
    if not wer or not grund:
        raise ValueError("wer und grund sind Pflicht")
    with aendern(book_id) as d:
        z = _ziel(d, stage, scope)
        if z["zustand"] != "mensch":
            raise RuntimeError(f"Stage {stage}{'/' + str(scope) if scope else ''} steht auf "
                               f"{z['zustand']}, nicht auf mensch (Admin: override)")
        von = z["zustand"]
        z.update(zustand=nach, wer=wer, wann=jetzt())
        if nach == "frei":                 # 06.12.2026: Mensch-Freigabe gilt fuer genau dieses Ergebnis
            _binden(z, wer, grund)
        else:
            _loesen(z)
        if scope is not None:
            _gesamt_aus_teilen(_st(d, stage))
        _protokoll(d, wer=wer, rolle=rolle, aktion="entscheidung", stage=stage, scope=scope,
                   von=von, nach=nach, grund=grund)
    if stage == "410" and nach == "frei":           # Casting-Freigabe gehoert zur Gate-Freigabe (420 prueft casting.json)
        from pipeline import s410_casting
        s410_casting.freigabe_nachziehen(book_id, wer)


def override(book_id, stage, wer, rolle, grund, nach="frei", scope=None):
    """Admin-Override mit Protokoll (ersetzt READLAYER_WEITER u. a.). Nur Rolle admin. -> neuer Zustand.
    Stopp -> frei (12.12.2026): traegt je Pruefung eine Ausnahme ein und stellt die Stage auf 'offen'; beim
    Fortsetzen laeuft sie neu, uebergeht genau diese Befunde und baut ihre Ausgabe. Nicht ausnehmbare Befunde
    (fehlende Dateien, Mock, geaenderte Hashes, Vorgaenger nicht frei) -> ValueError."""
    stage = _norm(stage)
    if rolle != "admin":
        raise PermissionError("Override nur fuer Rolle admin")
    if not wer or not grund:
        raise ValueError("wer und grund sind Pflicht")
    if nach not in ZUSTAENDE:
        raise ValueError(f"Zustand {nach!r} ungueltig")
    with aendern(book_id) as d:
        z = _ziel(d, stage, scope)
        von = z["zustand"]
        g = z.get("gate") or {}
        if nach == "frei" and von == "stopp" and g.get("ergebnis") == "stopp" and g.get("pruefungen"):
            hart = [p["text"] for p in g["pruefungen"] if not p.get("ausnehmbar")]
            if hart:
                raise ValueError("keine Ausnahme moeglich, Ursache beheben"
                                 + (f" (Ruecksprung {g['ruecksprung']})" if g.get("ruecksprung") else "")
                                 + ": " + "; ".join(hart[:5]))
            _ausnahmen_eintragen(z, g["pruefungen"], wer, grund)
            nach = "offen"
        elif nach == "frei":
            _binden(z, wer, grund)
        elif nach in ("stopp", "offen"):
            _loesen(z)
        z.update(zustand=nach, art=None, wer=wer, wann=jetzt(),
                 override={"wer": wer, "grund": grund, "von": von, "wann": jetzt()})
        if scope is not None:
            _gesamt_aus_teilen(_st(d, stage))
        _protokoll(d, wer=wer, rolle=rolle, aktion="override", stage=stage, scope=scope,
                   von=von, nach=nach, grund=grund)
    if stage == "410" and nach == "frei":
        from pipeline import s410_casting
        s410_casting.freigabe_nachziehen(book_id, wer)
    return nach


def zuruecksetzen(book_id, stage, wer, grund, scope=None):
    """Stage (bzw. Teil) auf offen, Versuche 0 (z. B. Ruecksprung, Neu-Lauf)."""
    stage = _norm(stage)
    with aendern(book_id) as d:
        z = _ziel(d, stage, scope)
        von = z["zustand"]
        _signatur_sichern(z)
        _loesen(z)
        z.update(zustand="offen", versuche=0, gate=None, art=None, wer=wer, wann=jetzt())
        if scope is not None:
            _gesamt_aus_teilen(_st(d, stage))
        _protokoll(d, wer=wer, aktion="zuruecksetzen", stage=stage, scope=scope,
                   von=von, nach="offen", grund=grund)


# ---------------------------------------------------------------- Abfragen
def zustand(book_id, stage, scope=None, d=None):
    d = d or laden(book_id)
    st = d["stages"].get(_norm(stage))
    if not st:
        return "offen"
    if scope is not None:
        return st["teile"].get(str(scope), {}).get("zustand", "offen")
    return st["zustand"]


def ist_frei(book_id, stage, scope=None, d=None):
    return zustand(book_id, stage, scope, d) in FREI


def wirksam(book_id, stage, scope=None, d=None):
    """Wirksamer Stand einer Stage bzw. eines Teils – die einzige Stelle, aus der Folgestages lesen.
    -> {stand, grund, wer, wann}; stand s. Kopf. Stage ohne Teile gilt fuer jeden Scope."""
    d = d or laden(book_id)
    st = d["stages"].get(_norm(stage)) or {}
    z = st
    if scope is not None and st.get("teile") and st.get("zustand") != "entfaellt":
        z = st["teile"].get(str(scope)) or {}
    s = z.get("zustand", "offen")
    g = z.get("gate") or {}
    if s == "entfaellt":
        s = z.get("art") or "entfaellt"
    elif s == "frei" and (g.get("ausnahmen") or (g.get("ergebnis") == "stopp" and z.get("override"))):
        s = "ausnahme"
    grund = "; ".join(g.get("gruende") or []) if s in ("mensch", "stopp") else "; ".join(z.get("hinweise") or [])
    return {"stand": s, "grund": grund, "wer": z.get("wer"), "wann": z.get("wann")}


def wirksam_frei(book_id, stage, scope=None, d=None):
    """Blockiert der wirksame Stand die Folgestages nicht?"""
    return wirksam(book_id, stage, scope, d)["stand"] in WIRKSAM_FREI


def _befund_zeile(st):
    """Befunde nur fuer offene Entscheidungen/Halts (mensch, stopp) – bei frei/entfaellt keine alten
    Fehlertexte. Stage-Gate leer -> Befunde der nicht freien Teile als '<scope>: <grund>'."""
    if st.get("zustand") not in ("mensch", "stopp"):
        return ""
    g = st.get("gate") or {}
    gr, rs = list(g.get("gruende") or []), [g["ruecksprung"]] if g.get("ruecksprung") else []
    if not gr:
        for sc, t in sorted((st.get("teile") or {}).items()):
            if t.get("zustand") in ("mensch", "stopp"):
                tg = t.get("gate") or {}
                gr += [f"{sc}: {x}" for x in (tg.get("gruende") or [t["zustand"]])]
                if tg.get("ruecksprung") and tg["ruecksprung"] not in rs:
                    rs.append(tg["ruecksprung"])
    info = (" | " + "; ".join(gr)[:100]) if gr else ""
    return info + (f" -> {','.join(rs)}" if rs else "")


def uebersicht(book_id):
    d = laden(book_id)
    zeilen = [f"Werk {book_id}  (aktualisiert {d.get('aktualisiert')})"]
    for s in STAGES:
        st = d["stages"].get(s)
        if not st:
            continue
        info = _befund_zeile(st)
        teile = f" [{len(st['teile'])} Teile]" if st.get("teile") else ""
        zeilen.append(f"  {s}  {st['zustand']:<9} v{st.get('versuche', 0)}{teile}{info}")
    return "\n".join(zeilen)


def main(argv=None):
    ap = argparse.ArgumentParser(description="status.json je Werk lesen/aendern")
    ap.add_argument("werk")
    ap.add_argument("--stage")
    ap.add_argument("--scope")
    ap.add_argument("--entscheiden", nargs=2, metavar=("STAGE", "NACH"))
    ap.add_argument("--override", metavar="STAGE")
    ap.add_argument("--nach", default="frei")
    ap.add_argument("--zuruecksetzen", metavar="STAGE")
    ap.add_argument("--wer")
    ap.add_argument("--rolle", help="veraltet: Rolle kommt aus config/rollen.json (Stage 080)")
    ap.add_argument("--grund")
    a = ap.parse_args(argv)
    try:
        if a.entscheiden or a.override or a.zuruecksetzen:     # Stage 080: Rolle aus config/rollen.json
            from pipeline import s080_mandant as m
            a.wer = m.nutzer(a.wer)
            aktion = "entscheiden" if a.entscheiden else ("override" if a.override else "zuruecksetzen")
            a.rolle = m.darf(a.werk, aktion, a.wer)
        if a.entscheiden:
            entscheiden(a.werk, a.entscheiden[0], a.entscheiden[1], a.wer, a.grund, a.scope, a.rolle)
        elif a.override:
            if override(a.werk, a.override, a.wer, a.rolle, a.grund, a.nach, a.scope) == "offen" and a.nach == "frei":
                print(f"Ausnahme eingetragen. Stage {a.override} baut beim Fortsetzen: "
                      f"python run.py {a.werk} --from {a.override}")
        elif a.zuruecksetzen:
            zuruecksetzen(a.werk, a.zuruecksetzen, a.wer, a.grund, a.scope)
        elif a.stage:
            st = laden(a.werk)["stages"].get(_norm(a.stage))
            print(json.dumps(st, ensure_ascii=False, indent=1))
            return 0
        print(uebersicht(a.werk))
        return 0
    except (ValueError, PermissionError, RuntimeError, TimeoutError) as e:
        print(f"FEHLER: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
