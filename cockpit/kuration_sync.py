"""Kuration: Eintraege aus Mock-up (work/kuration.jsonl) und App (Bucket kuration_in/<werk_id>/) zusammenfuehren
und je Werk eine To-do-Liste bauen (AP Kuration Android, 09.12.2026).

Dateien im Werkordner (work/):
  kuration.jsonl            Mock-up-Anmerkungen (vom Vite-Dev-Server geschrieben, wird hier NIE veraendert)
  kuration_in/<id>.jsonl    aus dem Bucket geholt (je Eintrag eine Zeile), <id>.m4a = Audio-Anmerkung, <id>.txt = Transkript
  kuration_status.json      {id: {status: offen|erledigt, wann, wer, kategorie, notiz}}  = Entscheidungen von CK; bleibt bei jedem Abgleich erhalten
Abgleich ueber die Eintrags-ID; zweimal geholt/hochgeladen ergibt nie zwei Eintraege.
Transkription: faster-whisper lokal (optional). Ergebnis ist nur ein Notiz-Vorschlag, die Kategorie entscheidet CK.
"""
import datetime as dt
import glob
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
BASE = os.path.dirname(HERE)
if BASE not in sys.path:
    sys.path.insert(0, BASE)

from config import config  # noqa: E402

KATEGORIEN = {"sprecher": "Sprecher falsch", "aussprache": "Aussprache", "uebersetzung": "Übersetzung",
              "text": "Text / Modernisierung", "audio": "Audio (Betonung, Störung)", "wortzeit": "Wortzeit / Hervorhebung",
              "sonstiges": "Sonstiges", "": "noch ohne Kategorie"}
ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,80}$")


def _work(book_id):
    return config.work_dir(book_id)


def _ordner(book_id):
    return os.path.dirname(_work(book_id))


def _jetzt():
    return dt.datetime.now().isoformat(timespec="seconds")


def _json(p, leer):
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return leer


def _zeilen(p):
    out = []
    try:
        with open(p, encoding="utf-8") as f:
            for z in f:
                z = z.strip()
                if z:
                    try:
                        out.append(json.loads(z))
                    except ValueError:
                        pass
    except OSError:
        pass
    return out


def werk_id(book_id):
    """Bucket-Praefix: werk_id aus dem Export (710), sonst book_id."""
    e = _json(os.path.join(_work(book_id), "710_export.json"), {})
    s = json.dumps(e) if e else ""
    m = re.search(r'"werk_id":\s*"([^"]+)"', s)
    return m.group(1) if m else book_id


# ------------------------------------------------------------------ Bucket holen
def holen(book_id):
    """Neue Eintraege aus kuration_in/<werk_id>/ nach work/kuration_in/ kopieren (nur was lokal fehlt). Gibt Zaehler zurueck."""
    from pipeline.s710_cloud_export import GCS          # EU-Sperre und Datenfluss-Vermerk wie bei der Auslieferung
    wid = werk_id(book_id)
    ziel = os.path.join(_work(book_id), "kuration_in")
    os.makedirs(ziel, exist_ok=True)
    g = GCS()
    neu = 0
    fehler = []
    for bl in g.client.list_blobs(g.b, prefix=f"kuration_in/{wid}/"):
        name = bl.name.rsplit("/", 1)[-1]
        if not ID_RE.fullmatch(name) or not name.endswith((".jsonl", ".m4a")):
            continue
        lok = os.path.join(ziel, name)
        if os.path.exists(lok) and os.path.getsize(lok) == bl.size:
            continue
        try:
            bl.download_to_filename(lok + ".tmp")
            os.replace(lok + ".tmp", lok)
            neu += 1
        except Exception as ex:                          # noqa: BLE001
            fehler.append(f"{name}: {ex}")
    return {"werk_id": wid, "neu": neu, "fehler": fehler}


# ------------------------------------------------------------------ Transkription
_whisper = None


def transkribieren(book_id, nur_neue=True):
    """faster-whisper lokal -> kuration_in/<id>.txt. Ohne Paket: Hinweis, kein Fehler."""
    global _whisper
    ziel = os.path.join(_work(book_id), "kuration_in")
    dateien = sorted(glob.glob(os.path.join(ziel, "*.m4a")))
    todo = [d for d in dateien if not (nur_neue and os.path.exists(d[:-4] + ".txt"))]
    if not todo:
        return {"transkribiert": 0}
    try:
        from faster_whisper import WhisperModel
    except ImportError:
        return {"transkribiert": 0, "hinweis": "faster-whisper nicht installiert (pip install faster-whisper)"}
    if _whisper is None:
        _whisper = WhisperModel(os.environ.get("KURATION_WHISPER", "small"), device="auto", compute_type="auto")
    n = 0
    for d in todo:
        eintr = {}
        for z in _zeilen(d[:-4] + ".jsonl"):
            eintr = z
        lg = eintr.get("sprache") if eintr.get("sprache") in ("de", "en") else None
        seg, _ = _whisper.transcribe(d, language=lg, vad_filter=True)
        with open(d[:-4] + ".txt", "w", encoding="utf-8") as f:
            f.write(" ".join(s.text.strip() for s in seg).strip())
        n += 1
    return {"transkribiert": n}


# ------------------------------------------------------------------ Zusammenfuehren
def eintraege(book_id):
    """Mock-up + App, id-Abgleich. Bei doppelter id gewinnt der aelteste Zeitstempel."""
    w = _work(book_id)
    alle = {}
    quellen = [(os.path.join(w, "kuration.jsonl"), "mockup")]
    quellen += [(p, "app") for p in sorted(glob.glob(os.path.join(w, "kuration_in", "*.jsonl")))]
    for p, q in quellen:
        for e in _zeilen(p):
            i = e.get("id")
            if not i:
                continue
            e.setdefault("quelle", q)
            e.setdefault("art", "notiz")
            if i not in alle or str(e.get("zeit", "")) < str(alle[i].get("zeit", "")):
                alle[i] = e
    return alle


def _status(book_id):
    return _json(os.path.join(_work(book_id), "kuration_status.json"), {})


def setzen(book_id, eid, status=None, kategorie=None, notiz=None, wer=None):
    """Entscheidung von CK speichern (Status, Kategorie, Notiz). Gleiche Datei wird bei jedem Abgleich weiterverwendet."""
    if eid not in eintraege(book_id):
        return {"fehler": "Eintrag unbekannt"}
    p = os.path.join(_work(book_id), "kuration_status.json")
    s = _status(book_id)
    e = s.setdefault(eid, {})
    if status in ("offen", "erledigt"):
        e["status"] = status
        e["wann"] = _jetzt()
        e["wer"] = wer or ""
    if kategorie is not None:
        if kategorie not in KATEGORIEN:
            return {"fehler": "Kategorie unbekannt"}
        e["kategorie"] = kategorie
    if notiz is not None:
        e["notiz"] = str(notiz)[:2000]
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(s, f, ensure_ascii=False, indent=1)
    os.replace(tmp, p)
    return {"ok": True}


def _satz_audio(book_id, e):
    lg, tag = e.get("sprache"), e.get("tag_id")
    if not (lg and tag and ID_RE.fullmatch(str(tag))):
        return None
    for g in sorted(glob.glob(os.path.join(_ordner(book_id), "fassungen", lg, "*", f"{tag}.wav"))):
        return os.path.relpath(g, BASE).replace(os.sep, "/")
    return None


def todo(book_id):
    """Je Werk: offen/erledigt, nach Kategorie, mit Satztext, Sprache, Hoerprobe."""
    st = _status(book_id)
    w = _work(book_id)
    posten = []
    for i, e in eintraege(book_id).items():
        s = st.get(i, {})
        lg = e.get("sprache") or "de"
        txt = e.get(f"text_{lg}") or e.get("text_de") or e.get("text_en") or ""
        vorschlag = ""
        t = os.path.join(w, "kuration_in", i + ".txt")
        if os.path.exists(t):
            with open(t, encoding="utf-8") as f:
                vorschlag = f.read().strip()
        m4a = os.path.join(w, "kuration_in", i + ".m4a")
        satz = _satz_audio(book_id, e)
        kat = s.get("kategorie", e.get("kategorie") or "")
        posten.append({
            "id": i, "zeit": e.get("zeit"), "art": e.get("art"), "quelle": e.get("quelle"), "geraet": e.get("geraet"),
            "tag_id": e.get("tag_id"), "sprache": lg, "modus": e.get("modus"), "sekunde": e.get("sekunde"),
            "kategorie": kat, "kategorie_name": KATEGORIEN.get(kat, kat),
            "text": txt, "notiz": s.get("notiz", e.get("notiz", "")), "notiz_vorschlag": vorschlag,
            "sprecher_alt": e.get("sprecher_alt"), "sprecher_neu": e.get("sprecher_neu"),
            "status": s.get("status", e.get("status") or "offen"), "erledigt_wann": s.get("wann"),
            "aufnahme": os.path.relpath(m4a, BASE).replace(os.sep, "/") if os.path.exists(m4a) else None,
            "hoerprobe": satz,
        })
    posten.sort(key=lambda x: (x["status"] == "erledigt", x["kategorie"] or "~", x.get("tag_id") or "", x.get("zeit") or ""))
    return {"book_id": book_id, "werk_id": werk_id(book_id), "offen": sum(1 for p in posten if p["status"] != "erledigt"),
            "erledigt": sum(1 for p in posten if p["status"] == "erledigt"), "posten": posten, "kategorien": KATEGORIEN}


def abgleich(book_id, transkription=True):
    """Alles in einem Zug: Bucket holen (Fehler stoppen den Abgleich nicht), transkribieren, Liste bauen."""
    r = {"bucket": None, "whisper": None}
    try:
        r["bucket"] = holen(book_id)
    except Exception as ex:                              # noqa: BLE001
        r["bucket"] = {"fehler": str(ex)}
    if transkription:
        try:
            r["whisper"] = transkribieren(book_id)
        except Exception as ex:                          # noqa: BLE001
            r["whisper"] = {"fehler": str(ex)}
    r["liste"] = todo(book_id)
    return r


# ------------------------------------------------------------------ Export
def markdown(book_id):
    d = todo(book_id)
    z = [f"# Kuration – {book_id}", f"Stand {_jetzt()} · offen {d['offen']} · erledigt {d['erledigt']}", ""]
    for status, titel in (("offen", "Offen"), ("erledigt", "Erledigt")):
        z.append(f"## {titel}")
        gruppen = {}
        for p in d["posten"]:
            if (p["status"] == "erledigt") == (status == "erledigt"):
                gruppen.setdefault(p["kategorie_name"], []).append(p)
        if not gruppen:
            z.append("_nichts_\n")
        for k, ps in gruppen.items():
            z.append(f"### {k}")
            for p in ps:
                box = "x" if status == "erledigt" else " "
                z.append(f"- [{box}] `{p['tag_id']}` ({p['sprache']}, {p['art']}, {p['quelle']}) {p['text']}")
                if p["notiz"]:
                    z.append(f"  - Notiz: {p['notiz']}")
                if p["notiz_vorschlag"]:
                    z.append(f"  - Aufnahme (Transkript, Vorschlag): {p['notiz_vorschlag']}")
            z.append("")
    return "\n".join(z)


def word(book_id, pfad):
    """Optional .docx (python-docx); ohne Paket None."""
    try:
        import docx
    except ImportError:
        return None
    d = todo(book_id)
    doc = docx.Document()
    doc.add_heading(f"Kuration – {book_id}", 1)
    doc.add_paragraph(f"Stand {_jetzt()} · offen {d['offen']} · erledigt {d['erledigt']}")
    for status, titel in (("offen", "Offen"), ("erledigt", "Erledigt")):
        doc.add_heading(titel, 2)
        gruppen = {}
        for p in d["posten"]:
            if (p["status"] == "erledigt") == (status == "erledigt"):
                gruppen.setdefault(p["kategorie_name"], []).append(p)
        for k, ps in gruppen.items():
            doc.add_heading(k, 3)
            for p in ps:
                t = f"{'☑' if status == 'erledigt' else '☐'} {p['tag_id']} ({p['sprache']}, {p['art']}): {p['text']}"
                if p["notiz"]:
                    t += f"\n  Notiz: {p['notiz']}"
                if p["notiz_vorschlag"]:
                    t += f"\n  Aufnahme (Vorschlag): {p['notiz_vorschlag']}"
                doc.add_paragraph(t)
    doc.save(pfad)
    return pfad
