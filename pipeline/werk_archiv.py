"""Werk archivieren / wiederherstellen (AP 28.11.2026).

Archivieren nimmt ein Werk aus Werk-Katalog, Startseite und Titelwechsel, ohne es zu loeschen:
  - daten/index.json: books[<id>] bleibt, neu "archiviert": {<id>: {datum, wer, rolle, grund, ordner,
    herkunft, index_wert, autor_ordner_mit, ausgeliefert, katalog_offen}} (atomar, Sicherung vorher nach
    archive/werke/_index_sicherung/).
  - Ordner: authors/<autor>/books/<id> bzw. users/<uid>/works/<id> -> archive/werke/<datum>_<id>/ (verschieben).
    Hat der Autor keine weiteren Werke, wandert der Rest des Autor-Ordners (author.json ...) nach
    archive/werke/<datum>_<id>/_autor/ und kommt beim Wiederherstellen zurueck.
  - config.book_dir() zeigt fuer archivierte Werke auf den Archivordner (Protokoll, 710-Zurueckziehen bleiben moeglich).
  - Neuanlage unter derselben ID (12.12.2026): id_freigeben() legt den Archiveintrag vorher unter <id>-alt-<datum> ab.
    Ohne das zeigte config.book_dir() fuer das neue Werk in den Archivordner. Jede Neuanlage (100, 150, 160, Teile 195)
    ruft es auf; run.py und Stage 100 verweigern archivierte Werke.
  - Protokoll: status.json "protokoll" (aktion archiviert / wiederhergestellt, wer, rolle, grund).

Schutzregeln
  - keine Stage im Zustand laeuft (auch Teile), kein laufender Fortschritt, keine Kosten in Arbeit
    (work/kosten.jsonl in den letzten KOSTEN_RUHE_MIN Minuten geschrieben) -> Stopp (Exit 2).
  - ausgeliefert (710 frei): nur mit zweiter Bestaetigung (--ausgeliefert-ok), sonst Exit 3. Der Katalogeintrag
    wird NICHT automatisch zurueckgenommen; ist er noch aktiv, sagt die Meldung, dass das manuell noetig ist
    (Monitor 710 bzw. python -m pipeline.s710_cloud_export <id> --zurueckziehen --grund TEXT).
  - Rechte: admin/kurator; verlag nur eigene, nicht ausgelieferte Werke; sonst nichts.
  - Wiederherstellen: Ordner zurueck nur, wenn der Zielordner frei ist und der Index-Eintrag books[<id>] noch auf
    dieselbe Herkunft zeigt (Slug nicht inzwischen vergeben).

CLI
  python -m pipeline.werk_archiv pruefen <id> [--wer CK]
  python -m pipeline.werk_archiv archivieren <id> --grund TEXT [--wer CK] [--ausgeliefert-ok]
  python -m pipeline.werk_archiv wiederherstellen <id> --grund TEXT [--wer CK]
  python -m pipeline.werk_archiv liste
Exit-Codes: 0 erledigt, 1 Fehler, 2 Stopp (Schutzregel/Rechte), 3 Mensch (zweite Bestaetigung noetig).
"""
import argparse
import datetime as dt
import json
import os
import shutil
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from config import config                                     # noqa: E402
from pipeline import s080_mandant, status                    # noqa: E402

KOSTEN_RUHE_MIN = 15
ROLLEN_FREI = ("admin", "kurator")


class Stopp(RuntimeError):
    """Schutzregel oder Rechte verhindern die Aktion (Exit 2)."""


class Bestaetigung(RuntimeError):
    """Zweite Bestaetigung noetig (Exit 3)."""


def _rel(p):
    return os.path.relpath(p, config.BASE_DIR).replace("\\", "/")


def _json(p, leer=None):
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return leer


def _jetzt():
    return status.jetzt()


def liste():
    """{<id>: eintrag} aller archivierten Werke."""
    return dict(config._load_index().get("archiviert") or {})


def _index_sichern(idx, aktion, book_id):
    d = os.path.join(config.ARCHIV_WERKE_DIR, "_index_sicherung")
    os.makedirs(d, exist_ok=True)
    p = os.path.join(d, f"{dt.datetime.now():%Y%m%d_%H%M%S}_{aktion}_{book_id}.json")
    with open(p, "w", encoding="utf-8") as f:
        json.dump(idx, f, ensure_ascii=False, indent=2)
    return p


# ------------------------------------------------------------------ Pruefen
def _laufend(d, work):
    """Gruende, warum gerade etwas laeuft/Kosten in Arbeit sind (leer = ruhig)."""
    out = []
    for s, st in (d.get("stages") or {}).items():
        teile = sorted(sc for sc, t in (st.get("teile") or {}).items() if t.get("zustand") == "laeuft")
        if st.get("zustand") == "laeuft" or teile:
            out.append(f"Stage {s} laeuft" + (f" ({', '.join(teile)})" if teile else "")
                       + f" seit {st.get('wann') or '?'} – erst beenden bzw. abgebrochenen Lauf zuruecksetzen "
                         f"(python -m pipeline.status <werk> --zuruecksetzen {s})")
    fs_dir = os.path.join(work, "_fortschritt")
    if os.path.isdir(fs_dir):
        for n in sorted(os.listdir(fs_dir)):
            fs = _json(os.path.join(fs_dir, n), {}) or {}
            if fs.get("zustand") == "laeuft":
                out.append(f"Fortschritt {n[:-5]} laeuft")
    kp = os.path.join(work, "kosten.jsonl")
    if os.path.exists(kp):
        alter = time.time() - os.path.getmtime(kp)
        if alter < KOSTEN_RUHE_MIN * 60:
            out.append(f"Kosten in Arbeit: kosten.jsonl vor {int(alter // 60)} min geschrieben "
                       f"(Ruhe {KOSTEN_RUHE_MIN} min abwarten)")
    return out


def pruefen(book_id, wer=None, extra_laufend=None):
    """Stand fuer Knopf/CLI. Wirft nichts; -> dict mit ok, gruende, ausgeliefert, katalog_offen, rolle, recht."""
    wer = s080_mandant.nutzer(wer)
    r = {"book_id": book_id, "wer": wer, "rolle": s080_mandant.rolle(wer), "archiviert": None,
         "ausgeliefert": False, "katalog_offen": False, "laufend": [], "recht": False, "recht_grund": "",
         "ok": False, "gruende": [], "hinweise": []}
    idx = config._load_index()
    if book_id not in idx.get("books", {}):
        r["gruende"].append(f"Werk {book_id!r} nicht im Index")
        return r
    r["archiviert"] = (idx.get("archiviert") or {}).get(book_id)
    if r["archiviert"]:
        r["gruende"].append(f"bereits archiviert ({r['archiviert'].get('datum')})")
    ordner = config.book_dir(book_id)
    work = os.path.join(ordner, "work")
    try:
        d = status.laden(book_id) if os.path.exists(os.path.join(work, "status.json")) else {"stages": {}}
    except Exception as e:
        d = {"stages": {}}
        r["gruende"].append(f"status.json nicht lesbar: {e}")
    r["laufend"] = _laufend(d, work) + list(extra_laufend or [])
    r["gruende"] += r["laufend"]
    st710 = (d.get("stages") or {}).get("710") or {}
    r["ausgeliefert"] = st710.get("zustand") == "frei"
    ents = _json(os.path.join(work, "710_entscheidungen.json"), {}) or {}
    r["katalog_offen"] = r["ausgeliefert"] and not ents.get("zurueckgezogen")
    if r["katalog_offen"]:
        r["hinweise"].append("Katalogeintrag ist freigeschaltet und wird NICHT automatisch zurueckgenommen: "
                             "vorher in Monitor 710 zurueckziehen (python -m pipeline.s710_cloud_export "
                             f"{book_id} --zurueckziehen --grund TEXT)")
    r["recht"], r["recht_grund"] = recht(book_id, wer, r["ausgeliefert"])
    if not r["recht"]:
        r["gruende"].append(r["recht_grund"])
    r["ok"] = not r["gruende"]
    return r


def recht(book_id, wer, ausgeliefert):
    """(ok, grund): admin/kurator immer; verlag nur eigene, nicht ausgelieferte Werke."""
    rl = s080_mandant.rolle(wer)
    if rl in ROLLEN_FREI:
        return True, f"{wer}: {rl}"
    if rl == "verlag":
        if not s080_mandant.eigenes_werk(book_id, wer):
            return False, f"{wer} (verlag): fremdes Werk – archivieren nur eigene Werke"
        if ausgeliefert:
            return False, f"{wer} (verlag): Werk ist ausgeliefert (710) – archivieren nur durch admin/kurator"
        return True, f"{wer} (verlag): eigenes, nicht ausgeliefertes Werk"
    return False, f"{wer} ({rl or 'ohne Rolle'}): archivieren nur admin/kurator (verlag: eigene Werke)"


# ------------------------------------------------------------------ Archivieren
def _ziel_ordner(book_id):
    basis = f"{dt.date.today():%Y-%m-%d}_{book_id}"
    p, n = os.path.join(config.ARCHIV_WERKE_DIR, basis), 2
    while os.path.exists(p):
        p, n = os.path.join(config.ARCHIV_WERKE_DIR, f"{basis}_{n}"), n + 1
    return p


def _versuche(f, n=10):
    """Dateisystem-Schritt mit Wiederholung (Windows: PermissionError, solange ein Leser den Ordner offen hat)."""
    for i in range(n):
        try:
            return f()
        except PermissionError:
            if i == n - 1:
                raise
            time.sleep(0.2 * (i + 1))


def _protokoll(book_id, **eintrag):
    with status.aendern(book_id) as d:
        status._protokoll(d, **eintrag)


def archivieren(book_id, grund, wer=None, ausgeliefert_ok=False, extra_laufend=None):
    """-> Ergebnis-dict. Stopp/Bestaetigung/ValueError bei Hindernis."""
    if not (grund or "").strip():
        raise ValueError("Grund ist Pflicht")
    p = pruefen(book_id, wer, extra_laufend)
    if not p["ok"]:
        raise Stopp("; ".join(p["gruende"]))
    if p["ausgeliefert"] and not ausgeliefert_ok:
        raise Bestaetigung("Werk ist ausgeliefert (710 abgeschlossen) – zweite Bestaetigung noetig"
                           + (". " + p["hinweise"][0] if p["hinweise"] else ""))
    wer = p["wer"]
    idx = config._load_index()
    herkunft_wert = idx["books"][book_id]
    quelle = config.original_book_dir(book_id, herkunft_wert)
    if not os.path.isdir(quelle):
        raise Stopp(f"Werkordner fehlt: {_rel(quelle)}")
    ziel = _ziel_ordner(book_id)
    os.makedirs(os.path.dirname(ziel), exist_ok=True)
    sicherung = _index_sichern(idx, "archivieren", book_id)
    _versuche(lambda: shutil.move(quelle, ziel))
    autor_mit, hinweise = False, list(p["hinweise"])
    try:
        if not herkunft_wert.startswith("user:"):
            adir = config.author_dir(herkunft_wert)
            books = os.path.join(adir, "books")
            if os.path.isdir(adir) and not (os.path.isdir(books) and os.listdir(books)):
                try:                                  # Windows: frisch geleerter Ordner kurz gesperrt (Explorer/Indexer)
                    _versuche(lambda: os.path.isdir(books) and os.rmdir(books))
                    _versuche(lambda: shutil.move(adir, os.path.join(ziel, "_autor", herkunft_wert)))
                    autor_mit = True
                except OSError as ex:
                    os.makedirs(books, exist_ok=True)
                    hinweise.append(f"Autor-Ordner {_rel(adir)} blieb liegen (gesperrt: {ex.strerror or ex}) – "
                                    f"Werk ist trotzdem archiviert")
        eintrag = {"datum": _jetzt(), "wer": wer, "rolle": p["rolle"], "grund": grund.strip(), "ordner": _rel(ziel),
                   "herkunft": _rel(quelle), "index_wert": herkunft_wert, "autor_ordner_mit": autor_mit,
                   "ausgeliefert": p["ausgeliefert"], "katalog_offen": p["katalog_offen"]}
        idx.setdefault("archiviert", {})[book_id] = eintrag
        config._save_index(idx)
    except Exception:
        if autor_mit:
            shutil.move(os.path.join(ziel, "_autor", herkunft_wert), config.author_dir(herkunft_wert))
        shutil.move(ziel, quelle)
        raise
    _protokoll(book_id, wer=wer, rolle=p["rolle"], aktion="archiviert", grund=grund.strip(),
               von=eintrag["herkunft"], nach=eintrag["ordner"])
    return {"ok": True, "eintrag": eintrag, "index_sicherung": _rel(sicherung), "hinweise": hinweise}


# ------------------------------------------------------------------ Neuanlage unter archivierter ID
def id_freigeben(idx, book_id, speichern=False):
    """Ist book_id archiviert, bekommt der Archiveintrag eine eigene ID (<id>-alt-<datum>); book_id ist danach frei.
    Aendert idx (Aufrufer speichert, ausser speichern=True). Der Archivordner bleibt unberuehrt. -> neue ID | None."""
    e = (idx.get("archiviert") or {}).get(book_id)
    if not e:
        return None
    basis = f"{book_id}-alt-{str(e.get('datum') or _jetzt())[:10]}"
    neu, n = basis, 2
    while neu in idx["books"] or neu in idx["archiviert"]:
        neu, n = f"{basis}-{n}", n + 1
    _index_sichern(idx, "id_freigeben", book_id)
    del idx["archiviert"][book_id]
    e = dict(e, urspruengliche_id=e.get("urspruengliche_id") or book_id,
             herkunft=e["herkunft"].rsplit("/", 1)[0] + "/" + neu)
    idx["archiviert"][neu] = e
    idx["books"][neu] = e.get("index_wert") or idx["books"][book_id]
    idx["books"].pop(book_id, None)
    if speichern:
        config._save_index(idx)
    print(f"[ARCHIV] {book_id} war archiviert: alter Stand heisst jetzt {neu} ({e['ordner']}), die ID ist frei")
    return neu


def sperre(book_id):
    """Text, wenn book_id archiviert ist (keine Stage darf in den Archivordner schreiben), sonst None."""
    try:
        e = config.archiv_eintrag(book_id)
    except config.IndexDefekt:                        # meldet die Stage selbst (Gate 100: index -> Stopp)
        return None
    return (f"{book_id} ist archiviert ({e.get('ordner')}) – erst wiederherstellen oder neu anlegen") if e else None


# ------------------------------------------------------------------ Wiederherstellen
def wiederherstellen(book_id, grund, wer=None):
    if not (grund or "").strip():
        raise ValueError("Grund ist Pflicht")
    wer = s080_mandant.nutzer(wer)
    idx = config._load_index()
    e = (idx.get("archiviert") or {}).get(book_id)
    if not e:
        raise Stopp(f"{book_id} ist nicht archiviert")
    ok, rg = recht(book_id, wer, e.get("ausgeliefert"))
    if not ok:
        raise Stopp(rg)
    if idx.get("books", {}).get(book_id) != e.get("index_wert"):
        raise Stopp(f"Slug {book_id!r} inzwischen anders vergeben (Index: {idx.get('books', {}).get(book_id)!r}, "
                    f"archiviert: {e.get('index_wert')!r})")
    quelle = os.path.join(config.BASE_DIR, *e["ordner"].split("/"))
    ziel = os.path.join(config.BASE_DIR, *e["herkunft"].split("/"))
    if not os.path.isdir(quelle):
        raise Stopp(f"Archivordner fehlt: {e['ordner']}")
    if os.path.exists(ziel):
        raise Stopp(f"Slug {book_id!r} inzwischen vergeben: {e['herkunft']} existiert")
    autor_q = os.path.join(quelle, "_autor", e.get("index_wert") or "")
    autor_z = config.author_dir(e.get("index_wert") or "")
    autor_zurueck = bool(e.get("autor_ordner_mit")) and os.path.isdir(autor_q)
    if autor_zurueck and e.get("urspruengliche_id") and os.path.exists(autor_z):
        autor_zurueck = False                         # Werk inzwischen neu angelegt: neuer Autor gilt, alter bleibt in _autor
    if autor_zurueck and os.path.exists(autor_z):
        raise Stopp(f"Autor-Ordner {_rel(autor_z)} inzwischen neu angelegt – Archiv-Autor in {_rel(autor_q)} "
                    f"bitte von Hand abgleichen")
    sicherung = _index_sichern(idx, "wiederherstellen", book_id)
    if autor_zurueck:
        _versuche(lambda: shutil.move(autor_q, autor_z))
        try:
            os.rmdir(os.path.join(quelle, "_autor"))
        except OSError:
            pass
    os.makedirs(os.path.dirname(ziel), exist_ok=True)
    _versuche(lambda: shutil.move(quelle, ziel))
    del idx["archiviert"][book_id]
    if not idx["archiviert"]:
        del idx["archiviert"]
    config._save_index(idx)
    _protokoll(book_id, wer=wer, rolle=s080_mandant.rolle(wer), aktion="wiederhergestellt", grund=grund.strip(),
               von=e["ordner"], nach=e["herkunft"])
    return {"ok": True, "ordner": e["herkunft"], "index_sicherung": _rel(sicherung)}


# ------------------------------------------------------------------ CLI
def main(argv=None):
    ap = argparse.ArgumentParser(description="Werk archivieren / wiederherstellen")
    ap.add_argument("aktion", choices=("pruefen", "archivieren", "wiederherstellen", "liste"))
    ap.add_argument("werk", nargs="?")
    ap.add_argument("--grund", default="")
    ap.add_argument("--wer")
    ap.add_argument("--ausgeliefert-ok", action="store_true", help="zweite Bestaetigung fuer ausgelieferte Werke")
    a = ap.parse_args(argv)
    try:
        if a.aktion == "liste":
            for k, v in sorted(liste().items()):
                print(f"{k}  {v.get('datum')}  {v.get('wer')}  {v.get('ordner')}  – {v.get('grund')}")
            return 0
        if not a.werk:
            ap.error("werk fehlt")
        if a.aktion == "pruefen":
            print(json.dumps(pruefen(a.werk, a.wer), ensure_ascii=False, indent=1))
            return 0
        if a.aktion == "archivieren":
            r = archivieren(a.werk, a.grund, a.wer, a.ausgeliefert_ok)
            print(f"[OK] archiviert: {a.werk} -> {r['eintrag']['ordner']}"
                  + (" (Autor-Ordner mit verschoben)" if r["eintrag"]["autor_ordner_mit"] else ""))
        else:
            r = wiederherstellen(a.werk, a.grund, a.wer)
            print(f"[OK] wiederhergestellt: {a.werk} -> {r['ordner']}")
        for h in r.get("hinweise") or []:
            print(f"[HINWEIS] {h}")
        print(f"Index-Sicherung: {r['index_sicherung']}")
        return 0
    except Stopp as e:
        print(f"[STOPP] {e}")
        return 2
    except Bestaetigung as e:
        print(f"[MENSCH] {e}\n  -> erneut mit --ausgeliefert-ok")
        return 3
    except (ValueError, KeyError, OSError, RuntimeError) as e:
        print(f"[FEHLER] {e}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
