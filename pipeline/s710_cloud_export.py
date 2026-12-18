"""STAGE 710 — Auslieferung TAELLA (Umbau Phase 2, AP 710a, 03.11.2026; GATE_KATALOG.md Zeile 710)
Funktion:      Liefert die von Gate 700 freigegebenen TAELLA-Produkte eines Werks an ein Ziel aus: Cloud (GCS) oder
               lokal (Ordner public/ der TAELLA-App) im selben Paketformat. Kanaele EPUB (Download) und Extern
               (Plattform-Paket) seit AP 710b, Teil pipeline/s710_kanaele.py.
Wirkungsweise: Ein Gate je Scope "<lg>:taella", nur Sprachen mit lieferbarem 700-Scope (s700_guard.lieferbar).
               Paket je Sprache: manifest_<lg>.json (Schema 2, Obermenge des Altformats), audio/<lg>/<tid>.mp3 (Hoerbuch,
               Endfassung 520), audio_hoerspiel/<lg>/<tid>.mp3 (Hoerspiel), wordtimes_<lg>[_hoerspiel].json (530),
               cover_<lg>.jpg (615 text bzw. audio), teaser/<lg>/ (640); je Werk blurb.json (600) und Katalogeintrag.
               Anker je Zielsprache align_<lg> aus 340 mit Wortzeiten aus 530/535 (je_ziel); "align" = erste
               Zielsprache (Altfeld; App liest align_<lg>). Pausen 400, Sprechergeschlecht 410/210, Rollen 420.
               Manifest work/710_export.json je Ziel x Scope: Datei -> {quelle_hash, md5, groesse}; nur Geaendertes wird
               hochgeladen, Verwaistes geloescht; MP3-Zwischenstand work/_710/<lg>/<spur>/ (Hash Endfassung + Bitrate).
Gate:          je Scope: Gate 700 frei + Scope lieferbar, Text/Audio/Wortzeit-Abdeckung laut Bestellung 100 %, Manifest
               besteht Schema-Pruefung, jede Datei im Ziel mit Groesse/MD5 = lokal, Upload-Fehler (1x neu) = 0,
               Katalog stimmt (privat nie im oeffentlichen Katalog) -> sonst Stopp. Erstes Freischalten im oeffentlichen
               Katalog -> Mensch (--freigeben, einmal je Werk; Update danach auto); Mandant verlag -> immer Mensch
               (Freigabe gilt bei gleichem ausgabe_hash). Katalog nur bei unveraenderter Generation (1x neu gelesen).
               EPUB "<lg>:epub": ePub 620/630 (Hash = Manifest 620) im Ziel unter download/, Groesse/MD5 = lokal,
               Katalogfeld downloads (sobald das Werk im Katalog steht, sonst Hinweis) -> auto.
               Extern "<lg>:extern": Paket fassungen/<lg>/extern_paket/ vollstaendig (Kapitel 650 extern aktuell,
               Gate 650/615 frei, Cover _quadrat, Metadaten Titel/Autor/Sprecher/Sprache), Gemini-Plattformregel
               -> sonst Stopp; vollstaendig -> Mensch "Paket bereit" (Upload manuell durch CK, danach
               --extern-hochgeladen LG; gilt bei gleichem ausgabe_hash -> auto).
Ziel-Adapter:  GCS (Bucket config.GCS_BUCKET, ifGenerationMatch) | Lokal (Ordner config.APP_PUBLIC, Standard
               ../taella-app/public; demo/<slug>/ bzw. privat/<uid>/<slug>/). status.json nur beim Standardziel
               (config.AUSLIEFERUNG_ZIEL, Standard lokal seit 23.11.2026); andere Ziele nur Manifest + Bericht;
               config.AUSLIEFERUNG_ZUSATZ = weitere Ziele, die jeder Standardlauf mit beliefert (ohne Status).
Eingang:       Gate 700 + work/700_guard.json, book.json (Bestellung, Mandant 080), work/330_rueckuebersetzung.json
               (ohne Uebersetzung work/200_tagging.json), 340_wortalignment.json, 400_regie.json, 520_pruefung_<lg>.json +
               audio_final/ bzw. hoerspiel_final/, 530_wortzeiten_<lg>[_hoerspiel].json, 535_wortbruecke.json,
               600_klappentext.json, 615 Cover, fassungen/<lg>/blurb/ (640), casting.json, 420_sprecher.json;
               EPUB: work/620_epub.json + fassungen/<lg>/output/<werk>_<lg>[_audio].epub; Extern: work/650_hoerbuch_<lg>
               (Profil extern), cover_final_<lg>_quadrat.jpg, config.EXTERN_PLATTFORMEN / GEMINI_AUDIO_KANAELE.
Ausgabe:       Ziel (s. oben), fassungen/<lg>/extern_paket/, work/710_export.json (ziele.<kennung>.scopes, extern.<lg>),
               Gate je Scope in status.json, Regler work/710_entscheidungen.json.
Regler:        --ziel gcs|lokal[:PFAD], --lang LG, --bitrate 96k (Kanal taella), --nur-manifest (Audio nicht neu
               umwandeln/hochladen), --freigeben (erstes Freischalten/Verlag), --zurueckziehen --grund TEXT (Werk aus
               dem Katalog nehmen, Dateien bleiben), --kanal taella|epub|extern (nur diese Kanaele),
               --extern-hochgeladen LG (Paket auf der Plattform, Protokoll), --dry (Probelauf ohne Upload/Status).
Kosten:        0 $ LLM; GCS-Bytes je Lauf in kosten.jsonl unter Stage 710 (gcs_upload_gb).
Aufruf:        py -3.11 -m pipeline.s710_cloud_export <werk> [Regler] [--wer CK]
Exit:          0 auto, 2 Stopp, 3 Mensch, 1 Fehler.
"""
import argparse
import base64
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from config import config
from pipeline import bestellung, gate, manifest, status

STAGE = "710"
VERSION = 1
APP_SCHEMA = 2                      # Manifest-Schema, das die App kennt (taella-app src/lib/loader.js APP_SCHEMA)
AUDIO = ("hoerbuch", "hoerspiel")
KANAELE = ("taella", "epub", "extern")
NO_AUDIO_TYPES = set(getattr(config, "NO_AUDIO_TYPES", ["p"]))
ERZ_NAMEN = {"erzaehler", "erzähler", "narrator", "narration", "narrateur", "narratore", "narrador"}
WERK = "_werk"                      # Scope werkweiter Dateien (blurb.json)
MANIFEST_PFLICHT = ("schema", "werk_id", "book_slug", "sprache", "quellsprache", "originalsprache", "sprachen", "titel",
                    "autor", "saetze", "audio_vollstaendig", "audio_count", "spuren")
KNOTEN_PFLICHT = ("tag_id", "typ", "kapitel", "text", "audio_path", "pause_after_ms")


def bitrate_std():
    return dict(getattr(config, "AUSLIEFERUNG_BITRATE", None) or {"taella": "128k", "epub": "64k", "extern": "192k"})


# ============================================================ Ablage
def pfad(werk):
    return config.work_path(werk, "710_export")


def entscheidungen_pfad(werk):
    return config.work_path(werk, "710_entscheidungen")


def _json(p, leer=None):
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return leer


def entscheidungen(werk):
    return _json(entscheidungen_pfad(werk), {}) or {}


def _entscheidung(werk, wer, aktion, **kw):
    e = entscheidungen(werk)
    e.update(kw)
    e.setdefault("protokoll", []).append({"wer": wer, "aktion": aktion, "wann": manifest.jetzt(),
                                         **{k: v for k, v in kw.items() if k != "freigabe"}})
    manifest.json_atomar(entscheidungen_pfad(werk), e, indent=1)
    return e


def _jbytes(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def md5_bytes(b):
    return hashlib.md5(b).hexdigest()


def md5_datei(p, block=1 << 20):
    h = hashlib.md5()
    with open(p, "rb") as f:
        for c in iter(lambda: f.read(block), b""):
            h.update(c)
    return h.hexdigest()


# ============================================================ Ziel-Adapter
class UploadFehler(RuntimeError):
    pass


class KatalogKonflikt(RuntimeError):
    pass


class Ziel:
    """Schnittstelle: inventar(prefix), hochladen, schreiben, loeschen, katalog_lesen/-schreiben (mit Generation).
    Pfade relativ zur Zielwurzel mit "/"."""
    art = None

    def __init__(self):
        self.bytes, self.hochgeladen, self.geloescht = 0, 0, 0

    def kennung(self):
        raise NotImplementedError

    def werk_prefix(self, werk_id, slug, uid=None):
        raise NotImplementedError

    def katalog_rel(self, uid=None):
        raise NotImplementedError


class GCS(Ziel):
    art = "gcs"

    def __init__(self, bucket=None, client=None):
        super().__init__()
        from pipeline import datenfluss, eu_modus
        eu_modus.sperre("Google Cloud Storage (USA)", ersatz="Auslieferung lokal (--ziel lokal)")
        datenfluss.vermerken("gcs", "storage.googleapis.com", "auslieferung", bucket or getattr(config, "GCS_BUCKET", ""))
        if client is None:
            try:
                from google.cloud import storage
            except ImportError:
                raise RuntimeError("google-cloud-storage nicht installiert (pip install google-cloud-storage)")
            client = storage.Client()
        self.client = client
        self.name = bucket or getattr(config, "GCS_BUCKET", "")
        if not self.name:
            raise RuntimeError("config.GCS_BUCKET nicht gesetzt")
        self.b = client.bucket(self.name)

    def kennung(self):
        return f"gcs:{self.name}"

    def werk_prefix(self, werk_id, slug, uid=None):
        return f"users/{uid}/works/{slug}" if uid else f"werke/{werk_id}"

    def katalog_rel(self, uid=None):
        # Oeffentlicher Katalog unter werke/ (06.12.2026): nur der Managed Folder werke/ ist oeffentlich lesbar
        # (allUsers-Freigaben vertragen keine Bedingungen; users/ bleibt privat).
        return f"users/{uid}/catalog.json" if uid else "werke/catalog.json"

    @staticmethod
    def _hex(b64):
        return base64.b64decode(b64).hex() if b64 else None

    def inventar(self, prefix):
        return {bl.name: (self._hex(bl.md5_hash), bl.size)
                for bl in self.client.list_blobs(self.b, prefix=prefix.rstrip("/") + "/")}

    def hochladen(self, quelle, rel, ctype=None):
        self.b.blob(rel).upload_from_filename(quelle, content_type=ctype)

    def schreiben(self, data, rel, ctype=None):
        self.b.blob(rel).upload_from_string(data, content_type=ctype)

    def loeschen(self, rel):
        try:
            self.b.blob(rel).delete()
        except Exception as e:                      # NotFound = schon weg
            if type(e).__name__ != "NotFound":
                raise

    def katalog_lesen(self, rel):
        bl = self.b.get_blob(rel)
        if bl is None:
            return None, 0
        return json.loads(bl.download_as_text()), bl.generation

    def katalog_schreiben(self, rel, obj, generation):
        try:
            self.b.blob(rel).upload_from_string(json.dumps(obj, ensure_ascii=False, indent=1),
                                                content_type="application/json", if_generation_match=generation)
        except Exception as e:
            if type(e).__name__ == "PreconditionFailed":
                raise KatalogKonflikt(rel)
            raise


class Lokal(Ziel):
    """Ordner public/ der TAELLA-App: demo/<slug>/ (Katalog demo/katalog.json), privat/<uid>/<slug>/."""
    art = "lokal"

    def __init__(self, wurzel=None):
        super().__init__()
        self.wurzel = os.path.abspath(wurzel or getattr(config, "APP_PUBLIC", None) or
                                      os.path.join(os.path.dirname(config.BASE_DIR), "taella-app", "public"))

    def kennung(self):
        return f"lokal:{self.wurzel}"

    def werk_prefix(self, werk_id, slug, uid=None):
        return f"privat/{uid}/{slug}" if uid else f"demo/{slug}"

    def katalog_rel(self, uid=None):
        return f"privat/{uid}/katalog.json" if uid else "demo/katalog.json"

    def _p(self, rel):
        return os.path.join(self.wurzel, *rel.split("/"))

    def inventar(self, prefix):
        out, basis = {}, self._p(prefix)
        for dp, _, fs in os.walk(basis):
            for f in fs:
                p = os.path.join(dp, f)
                rel = os.path.relpath(p, self.wurzel).replace(os.sep, "/")
                out[rel] = (md5_datei(p), os.path.getsize(p))
        return out

    def _ersetzen(self, rel, schreib):
        p = self._p(rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        tmp = p + ".tmp710"
        schreib(tmp)
        for i in range(8):       # Windows: kurze Sperre (Virenscanner, Lesezugriff) abwarten, wie manifest.json_atomar
            try:
                return os.replace(tmp, p)
            except PermissionError:
                time.sleep(0.05 * (i + 1))
        # Das laufende Mockup (Vite) haelt Dateien dauerhaft offen: Austauschen geht dann nicht, Ueberschreiben schon
        # (13.12.2026). Groesse/MD5 prueft das Gate danach wie immer.
        shutil.copyfile(tmp, p)
        os.remove(tmp)

    def hochladen(self, quelle, rel, ctype=None):
        self._ersetzen(rel, lambda t: shutil.copyfile(quelle, t))

    def schreiben(self, data, rel, ctype=None):
        def w(t):
            with open(t, "wb") as f:
                f.write(data)
        self._ersetzen(rel, w)

    def loeschen(self, rel):
        p = self._p(rel)
        if os.path.exists(p):
            os.remove(p)

    def katalog_lesen(self, rel):
        p = self._p(rel)
        if not os.path.exists(p):
            return None, 0
        return _json(p, {}) or {}, os.stat(p).st_mtime_ns

    def katalog_schreiben(self, rel, obj, generation):
        p = self._p(rel)
        ist = os.stat(p).st_mtime_ns if os.path.exists(p) else 0
        if ist != generation:
            raise KatalogKonflikt(rel)
        self.schreiben(json.dumps(obj, ensure_ascii=False, indent=1).encode("utf-8"), rel)


def ziel_aus(name=None):
    name = name or getattr(config, "AUSLIEFERUNG_ZIEL", "gcs")
    if name == "gcs":
        return GCS()
    if name == "lokal" or name.startswith("lokal:"):
        return Lokal(name.split(":", 1)[1] if ":" in name else None)
    raise ValueError(f"Ziel {name!r} unbekannt (gcs | lokal[:PFAD])")


def standardziel():
    return getattr(config, "AUSLIEFERUNG_ZIEL", "gcs").split(":", 1)[0]


def _zweimal(fn, *a):
    """Upload-Fehler -> 1x automatisch neu, dann UploadFehler."""
    try:
        return fn(*a)
    except Exception:
        try:
            return fn(*a)
        except Exception as e:
            raise UploadFehler(f"{type(e).__name__}: {e}")


# ============================================================ MP3
def mp3_ffmpeg(quelle, ziel, bitrate, anheben_db=0.0):
    os.makedirs(os.path.dirname(ziel), exist_ok=True)
    tmp = ziel + ".tmp.mp3"
    r = subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", quelle,
                        *(["-af", f"volume={anheben_db}dB,alimiter=limit=0.89:level=disabled"] if anheben_db else []),
                        "-codec:a", "libmp3lame", "-b:a", bitrate,
                        "-map_metadata", "-1", tmp], capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0 or not os.path.exists(tmp):
        raise RuntimeError(f"ffmpeg {os.path.basename(quelle)}: {r.stderr.strip()[:200]}")
    os.replace(tmp, ziel)


_mp3 = mp3_ffmpeg                   # Tests ersetzen den Wandler


# ============================================================ Eingaenge
class Daten:
    """Alle Eingaenge eines Werks, einmal geladen."""

    def __init__(self, werk, b):
        self.werk, self.b, self.src = werk, b, b.quellsprache
        w = lambda n: _json(config.work_path(werk, n))
        self.d330 = w("330_rueckuebersetzung")
        self.text_quelle = "330" if self.d330 else "200"
        self.text = self.d330 or w("200_tagging") or {}
        self.d340 = w("340_wortalignment") or {}
        self.d400 = w("400_regie") or {}
        from pipeline import endfassung as EF            # Altkette oder neue Stage 500 (16.12.2026)
        self.EF = EF
        self.d535 = EF.wortbruecke(werk, b) or {}
        self.d600 = w("600_klappentext") or {}
        self.d420 = w("420_sprecher") or {}
        self.casting = _json(os.path.join(config.work_dir(werk), "casting.json")) or {}
        self.d530 = {}
        for lg in b.sprachen:
            for spur in AUDIO:
                self.d530[(lg, spur)] = EF.wortzeiten(werk, b, lg, spur) or {}
        self.m520 = {}

    @property
    def content(self):
        return self.text.get("content") or {}

    @property
    def meta(self):
        return self.text.get("meta") or {}

    def manifest520(self, lg):
        if lg not in self.m520:
            self.m520[lg] = self.EF.manifest_end(self.werk, self.b, lg)
        return self.m520[lg]

    def pause(self, tid, lg):
        pa = ((self.d400.get("production") or {}).get("pause_after_ms") or {}).get(tid)
        if isinstance(pa, dict):
            return pa.get(lg) or 0
        return pa or 0

    def audio_ids(self, lg):
        """Audio-Knoten (ohne Ansagen) in Hoerreihenfolge laut 400."""
        if not self.d400:
            return []
        from pipeline import s500_vertonung_gemini as s500
        return [u["id"] for u in s500.einheiten(self.d400, lg)[0] if u["typ"] != "ansage"]

    def geschlecht(self, lg=None):
        """{Figur: m|w|n} aus casting.json (Steckbriefe 410), Rueckfall Profil 210 (gender); mit lg auch unter dem
        Anzeigenamen (App faerbt nach dem angezeigten Namen)."""
        out = self._geschlecht_roh()
        if lg:
            from pipeline import figuren
            tab = figuren.laden(self.werk) or {}
            for f in tab.get("figuren") or []:
                g = out.get(f["name"]) or (f.get("geschlecht") if f.get("geschlecht") in ("m", "w") else None)
                if g:
                    out.setdefault(f["name"], g)
            for k, v in self.anzeige(lg).items():
                if k in out:
                    out.setdefault(v, out[k])
        return out

    def _geschlecht_roh(self):
        out = {}
        for f in ((self.casting.get("steckbriefe") or {}).get("figuren") or []):
            g = str(((f.get("merkmale") or {}).get("geschlecht")) or "").lower()[:1]
            if f.get("name") and g in ("m", "w", "n"):
                out[f["name"]] = g
        prof = ((self.d400.get("meta") or self.meta or {}).get("profile") or {}).get("characters") or {}
        if not prof:
            prof = ((_json(config.work_path(self.werk, "210_profil")) or {}).get("profile") or {}).get("characters") or {}
        for n, x in (prof.items() if isinstance(prof, dict) else []):
            g = str((x or {}).get("gender") or "").lower()[:1] if isinstance(x, dict) else ""
            g = {"f": "w"}.get(g, g)
            if g in ("m", "w", "n"):
                out.setdefault(n, g)
        return out

    def anzeige(self, lg):
        """{kanonischer Figurenname | id: Anzeigename} je Sprache (AP Figuren-Lektorat 09.12.2026): Export und App
        zeigen ausschliesslich den Anzeigenamen (hart gesetzt > Vorschlag 210 > Name), nie den Rohnamen aus 420."""
        out = {}
        for x in ((self.d420.get("sprachen") or {}).get(lg) or {}).get("figuren") or []:
            if x.get("figur"):
                out[x["figur"]] = x.get("name") or x["figur"]
                if x.get("id"):
                    out[x["id"]] = out[x["figur"]]
        if not out:
            from pipeline import figuren
            for f in (figuren.laden(self.werk) or {}).get("figuren") or []:
                out[f["name"]] = out[f["id"]] = figuren.anzeige(f, lg)
        return out

    def hoerspiel_segmente(self, lg, tids):
        """{tag: [{a, e, s}]} je Segment: a/e = Anteil an der Spieldauer (0..1), s = Anzeigename der Figur bzw. null
        (Erzaehler). Nur Saetze mit Figurenrede. 13.12.2026: aus den Wortzeiten 530 der Hoerspiel-Endfassung; nur ohne
        Wortzeiten wie bisher nach Zeichen des Sprechtexts."""
        an = self.anzeige(lg)
        out = {}
        saetze = self.d420.get("saetze") or {}
        for t in tids:
            seg = ((saetze.get(t) or {}).get(lg) or {}).get("seg") or []
            if not any(x.get("s") and x["s"].lower() not in ERZ_NAMEN for x in seg):
                continue
            namen = {x["s"]: an[x["f"]] for x in seg if x.get("f") and an.get(x["f"])}
            echt = self._segment_zeiten(lg, t, seg)
            if echt:
                out[t] = [{"a": a, "e": e, "s": None if (not s or s.lower() in ERZ_NAMEN) else namen.get(s) or an.get(s) or s}
                          for a, e, s in echt]
                continue
            ges = sum(len(x.get("t") or "") for x in seg) or 1
            pos, liste = 0, []
            for x in seg:
                n = len(x.get("t") or "")
                s = x.get("s")
                fig = None if (not s or s.lower() in ERZ_NAMEN) else an.get(x.get("f")) or an.get(s) or s
                liste.append({"a": round(pos / ges, 4), "e": round((pos + n) / ges, 4), "s": fig})
                pos += n
            out[t] = liste
        return out

    def _segment_zeiten(self, lg, tid, seg):
        """[(a, e, Sprecher)] aus den Regionen der Endfassung (wie 540) oder None."""
        m = self.manifest520(lg) if getattr(self, "m520", None) is not None else None
        dauer = float(((m.get(f"hoerspiel/{tid}") if m else None) or {}).get("dauer") or 0)
        if not dauer:
            return None
        from pipeline import s530_wortzeiten as s530, s540_trennung as s540
        if not hasattr(self, "_s530_texte"):
            self._s530_texte = {}
        if lg not in self._s530_texte:
            self._s530_texte[lg] = s530.saetze_text(self.d400, lg)
        lese, sprech, abb = self._s530_texte[lg].get(tid, ("", "", []))
        tags = (self.d530.get((lg, "hoerspiel")) or {}).get(tid)
        alle = {x.get("s") for x in seg}
        reg, _q = s540.regionen(seg, alle, lese, sprech, abb, tags, dauer)
        wer = []                                          # gesprochene Reihenfolge laut 420 (gleiche Nachbarn zusammen)
        for x in seg:
            q = x.get("s") if x.get("s") else s540.ERZ
            if any(c.isalnum() for c in x.get("t") or "") and (not wer or wer[-1] != q):
                wer.append(q)
        if [r["q"] for r in reg] != wer:                  # ein Abschnitt ohne Wortzeit: lieber die Naeherung
            return None
        g = [0.0] + [(reg[i]["t1"] + reg[i + 1]["t0"]) / 2 for i in range(len(reg) - 1)] + [dauer]
        return [(round(g[i] / dauer, 4), round(g[i + 1] / dauer, 4), r["q"]) for i, r in enumerate(reg)]

    def hoerspiel_sprecher(self, lg, tids):
        """Altfeld je Satz: Anzeigename der ersten Figur (App vor Segment-Anzeige)."""
        out = {}
        for t, liste in self.hoerspiel_segmente(lg, tids).items():
            s = next((x["s"] for x in liste if x["s"]), None)
            if s:
                out[t] = s
        return out


def _slim(al, br, src, lg):
    """Anker auf die App-Felder: i, <src>_span, <lg>, <lg>_span (+ zspans, t, tz, ths, tzhs aus 535)."""
    k_src, k_tgt, k_tgt_span = f"{src}_span", lg, f"{lg}_span"          # = s340.schluessel(src, lg)
    bm = {x["i"]: x for x in (br or []) if isinstance(x, dict)}
    out = []
    for w in al:
        n = {"i": w.get("i"), k_src: w.get(k_src), k_tgt: w.get(k_tgt)}
        if w.get(k_tgt_span) is not None:
            n[k_tgt_span] = w[k_tgt_span]
        x = bm.get(w.get("i"))
        if x:
            if x.get("zspans") and n.get(k_tgt_span) is None:
                n[k_tgt_span] = x["zspans"][0]
            if len(x.get("zspans") or []) > 1:
                n["zspans"] = x["zspans"]
            for k in ("t", "tz", "ths", "tzhs"):
                if x.get(k):
                    n[k] = x[k]
        out.append(n)
    return out


def kompakt(tags):
    """530-Tags {tid: [{i, t0, t1}]} -> {tid: [t0 je Token, None = ohne Zeit]} (Format export_app)."""
    out = {}
    for tid, ws in (tags or {}).items():
        ws = [x for x in ws or [] if isinstance(x, dict) and x.get("i") is not None]
        if not ws:
            continue
        st = [None] * (max(x["i"] for x in ws) + 1)
        for x in ws:
            st[x["i"]] = x.get("t0")
        out[tid] = st
    return out


# ============================================================ Paket je Sprache
class Plan:
    """Dateien eines Scopes: rel (zum Werkordner) -> {art: mp3|kopie|json, quelle|daten, quelle_hash, ctype, cache}."""

    def __init__(self):
        self.dateien = {}
        self.befunde = []           # (name, text, ruecksprung)
        self.metriken = {}

    def json(self, rel, obj):
        data = _jbytes(obj)
        self.dateien[rel] = {"art": "json", "daten": data, "quelle_hash": md5_bytes(data),
                             "ctype": "application/json"}

    def kopie(self, rel, quelle, ctype=None):
        self.dateien[rel] = {"art": "kopie", "quelle": quelle, "quelle_hash": manifest.hash_datei(quelle),
                             "ctype": ctype}

    def mp3(self, rel, quelle, quelle_hash, cache, bitrate, anheben_db=0.0):
        self.dateien[rel] = {"art": "mp3", "quelle": quelle, "ctype": "audio/mpeg", "cache": cache, "bitrate": bitrate,
                             "quelle_hash": manifest.hash_obj([quelle_hash, bitrate] + ([anheben_db] if anheben_db else [])),
                             "anheben_db": anheben_db}


def inhalte_lieferbar(werk, lg):
    """{inhalt: [scopes]} der lieferbaren 700-Scopes (Kanal taella) einer Sprache."""
    from pipeline import s700_guard
    d = _json(s700_guard.pfad(werk), {}) or {}
    out = {}
    for sc in s700_guard.lieferbar(werk, lg=lg, kanal="taella"):
        x = (d.get("produkte") or {}).get(sc) or {}
        out.setdefault(x.get("inhalt") or "text", []).append(sc)
    return out


def taella_sprachen(b):
    return [lg for lg in b.sprachen if b.hat(sprache=lg, kanal="taella")]


def paket(D, lg, inhalte, werk_id, bitrate, titel, autor):
    """-> (Plan, manifest_obj). Pruefbefunde im Plan (Abdeckung Text/Audio/Wortzeiten)."""
    from pipeline import s615_cover_final as s615
    werk, b, src = D.werk, D.b, D.src
    P = Plan()
    hb = "hoerbuch" in inhalte or "hoerspiel" in inhalte     # Hoerspiel setzt die Erzaehlerspur voraus
    hs = "hoerspiel" in inhalte
    ziele = [z for z in taella_sprachen(b) if z != src]
    content, kap = D.content, D.meta.get("chapters") or {}
    m520 = D.manifest520(lg) if hb else None

    # ---- Audio Hoerbuch
    audio_rel, fehlt_audio = {}, []
    soll_audio = D.audio_ids(lg) if hb else []
    if hb and not D.d400:
        P.befunde.append(("regie", "400_regie.json fehlt (Audio bestellt)", "400"))
    if hb and m520 is None:
        P.befunde.append(("endfassung", f"{D.EF.manifest_name(D.b, lg)}.json fehlt", D.EF.stage(D.b)))
    for tid in soll_audio:
        k = f"hoerbuch/{tid}"
        e = m520.get(k) if m520 else None
        if not e or not m520.datei_aktuell(k):
            fehlt_audio.append(tid)
            continue
        rel = f"audio/{lg}/{tid}.mp3"
        P.mp3(rel, m520._abs(e["datei"]), e.get("datei_hash"),
              os.path.join(config.work_dir(werk), "_710", lg, "hoerbuch", f"{tid}.mp3"), bitrate)
        audio_rel[tid] = rel
    # ---- Audio Hoerspiel
    hs_rel, fehlt_hs = {}, []
    if hs and m520 is not None:
        for k in sorted(x for x in m520.eintraege if x.startswith("hoerspiel/")):
            tid = k.split("/", 1)[1]
            e = m520.get(k)
            if not e or not m520.datei_aktuell(k):
                fehlt_hs.append(tid)
                continue
            rel = f"audio_hoerspiel/{lg}/{tid}.mp3"
            P.mp3(rel, m520._abs(e["datei"]), e.get("datei_hash"),
                  os.path.join(config.work_dir(werk), "_710", lg, "hoerspiel", f"{tid}.mp3"), bitrate)
            hs_rel[tid] = rel
        if not hs_rel and not fehlt_hs:
            P.befunde.append(("hoerspiel", f"keine Hoerspiel-Endfassung {lg} in 520", "510"))
    # ---- Wortzeiten
    wt, wt_hs, fehlt_wt, fehlt_wths = {}, {}, [], []
    if hb:
        wt = kompakt(D.d530.get((lg, "hoerbuch")))
        fehlt_wt = [t for t in audio_rel if not wt.get(t)]
        P.json(f"wordtimes_{lg}.json", {"sprache": lg, "spur": "hoerbuch", "tags": wt})
    if hs:
        wt_hs = kompakt(D.d530.get((lg, "hoerspiel")))
        fehlt_wths = [t for t in hs_rel if not wt_hs.get(t)]
        P.json(f"wordtimes_{lg}_hoerspiel.json", {"sprache": lg, "spur": "hoerspiel", "tags": wt_hs})

    # ---- Klangteppich (BETA, 550): eigene abschaltbare Spur in der App ("Symbolischer Teppich"), nie in die Sprachspur gemischt
    from pipeline import s550_klangteppich as s550
    tp = s550.app_daten(werk, lg, b) if hb else None
    teppich = None
    if hb and lg in s550.teppich_sprachen(b) and not tp:
        P.befunde.append(("teppich", f"Klangteppich {lg} bestellt, aber Gate 550 nicht frei oder keine Clips", "550"))
    if tp:
        def clip_name(z):        # angehobene Clips heissen anders: Zwischenspeicher (App, Cloud) liefern sonst den leisen
            h = z.get("anheben_db") or 0.0
            return z["clip"][:-4] + (f"_p{round(h * 10)}" if h else "") + ".mp3"
        for sz in tp["szenen"]:
            P.mp3(f"teppich/{lg}/{clip_name(sz)}", os.path.join(s550.clip_dir(werk), sz["clip"]), sz["clip"][:-4],
                  os.path.join(config.work_dir(werk), "_710", lg, "teppich", clip_name(sz)), bitrate, sz.get("anheben_db") or 0.0)
        rg_ = tp["regler"]
        teppich = {"version": 1, "standard": False, "symbol": "teppich", "loop": True,
                   "pegel_db": rg_["pegel_db"], "ducking_db": rg_["ducking_db"],
                   "crossfade_s": rg_["crossfade_s"], "blende_s": rg_["blende_s"],
                   "szenen": [{"id": z["id"], "kapitel": z["kapitel"], "clip": f"teppich/{lg}/{clip_name(z)}",
                               "gain_db": z["gain_db"], "von_knoten": z["von_knoten"], "bis_knoten": z["bis_knoten"], "ort": z.get("ort", ""),
                               "stimmung": z.get("stimmung", "")} for z in tp["szenen"]]}

    # ---- Saetze
    saetze, ohne_text = [], 0
    c340 = D.d340.get("content") or {}
    je_ziel = D.d535.get("je_ziel") or {}
    for tid, e in content.items():
        if not isinstance(e, dict):
            continue
        typ = e.get("type", "s")
        text = e.get(lg) or ""
        if not text and typ not in NO_AUDIO_TYPES:
            if lg != src and str(e.get(src) or "").strip():      # leerer Quellknoten (z. B. Kapitel ohne Titel) ok
                ohne_text += 1
            continue
        kk = tid.split("_")[0] if "_" in tid else ""
        n = {"tag_id": tid, "typ": typ, "kapitel": kap.get(kk) or kk, "text": text,
             "audio_path": audio_rel.get(tid, ""), "pause_after_ms": D.pause(tid, lg)}
        if tid in hs_rel:
            n["audio_hs_path"] = hs_rel[tid]
        if tp:
            sid_ = s550.szene_von(tp["szenen"], tid)
            if sid_:
                n["szene"] = sid_
        for f in ("sprecher", "rolle"):
            if e.get(f):
                n[f] = e[f]
        if lg == src:
            erst = None
            for z in ziele:
                al = (c340.get(tid) or {}).get(f"align_{z}")
                if not al and z == (ziele[0] if ziele else None):
                    al = (c340.get(tid) or {}).get("align")
                if al:
                    s = _slim(al, ((je_ziel.get(z) or {}).get("tags") or {}).get(tid), src, z)
                    n[f"align_{z}"] = s
                    erst = erst or s
            if erst:
                n["align"] = erst
        saetze.append(n)
    if ohne_text:
        P.befunde.append(("text", f"{ohne_text} Knoten ohne Text {lg} (Quelle {D.text_quelle})",
                          "310" if lg != src else "200"))
    if fehlt_audio:
        P.befunde.append(("audio", f"Hoerbuch {lg}: {len(fehlt_audio)}/{len(soll_audio)} ohne aktuelle Endfassung "
                                   f"(z. B. {', '.join(fehlt_audio[:3])})", D.EF.stage(D.b)))
    if fehlt_hs:
        P.befunde.append(("audio_hoerspiel", f"Hoerspiel {lg}: {len(fehlt_hs)} ohne aktuelle Endfassung "
                                             f"(z. B. {', '.join(fehlt_hs[:3])})", D.EF.stage(D.b)))
    if fehlt_wt:
        P.befunde.append(("wortzeiten", f"Wortzeiten {lg}: {len(fehlt_wt)}/{len(audio_rel)} Saetze ohne Zeiten "
                                        f"(z. B. {', '.join(fehlt_wt[:3])})", D.EF.wz_stage(D.b)))
    if fehlt_wths:
        P.befunde.append(("wortzeiten_hoerspiel", f"Wortzeiten Hoerspiel {lg}: {len(fehlt_wths)} ohne Zeiten "
                                                  f"(z. B. {', '.join(fehlt_wths[:3])})", D.EF.wz_stage(D.b)))
    if lg == src and ziele and not any(f"align_{z}" in n for n in saetze for z in ziele):
        P.befunde.append(("anker", f"keine Anker align_{'/'.join(ziele)} im Manifest {lg}", "340"))

    # ---- Cover, Teaser
    var = "audio" if hb else "text"
    cp = s615.ausgabe_pfad(werk, lg, var)
    if os.path.exists(cp):
        P.kopie(f"cover_{lg}.jpg", cp, "image/jpeg")
    else:
        P.befunde.append(("cover", f"Cover {lg}:{var} fehlt ({os.path.relpath(cp, config.book_dir(werk))})", "615"))
    tdir = os.path.join(config.book_dir(werk), "fassungen", lg, "blurb")
    teaser = []
    for dp, _, fs in os.walk(tdir):
        for f in sorted(fs):
            if f.endswith((".tmp", ".part")):
                continue
            p = os.path.join(dp, f)
            rel = "teaser/" + lg + "/" + os.path.relpath(p, tdir).replace(os.sep, "/")
            P.kopie(rel, p, "audio/mpeg" if f.endswith(".mp3") else
                    "application/json" if f.endswith(".json") else None)
            teaser.append(rel)
    if not teaser:
        P.befunde.append(("teaser", f"Teaser {lg} fehlt (fassungen/{lg}/blurb/)", "640"))
    # Hook (27.11.2026): Koeder-Saetze des Teasers als eigenes Produkt (App: beim Durchblaettern statt ganzem Teaser)
    hook = None
    if "hook" in inhalte:
        mf = _json(os.path.join(tdir, "audio", "manifest.json"), {}) or {}
        sn = [{"id": x.get("id"), "text": x.get("text"), "dauer": x.get("dauer"),
               "datei": f"teaser/{lg}/audio/{x.get('file')}"}
              for x in mf.get("snippets") or [] if x.get("block") == "koeder" and x.get("file")]
        if sn:
            hook = {"snippets": sn, "dauer": round(sum(x["dauer"] or 0 for x in sn), 2)}
        else:
            P.befunde.append(("hook", f"Hook {lg}: keine Koeder-Saetze im Teaser (fassungen/{lg}/blurb/audio)", "640"))

    n_audio = sum(1 for s in saetze if s["audio_path"])
    m = {"schema": APP_SCHEMA, "werk_id": werk_id, "book_slug": werk, "sprache": lg,
         "quellsprache": src, "originalsprache": src, "sprachen": taella_sprachen(b),
         "titel": titel or D.meta.get("title") or werk, "autor": autor or "",
         "modus": D.meta.get("modus") or (b.roh.get("modus") or ""),
         "inhalte": sorted(inhalte), "spuren": {"hoerbuch": bool(hb), "hoerspiel": bool(hs)},
         "audio_format": {"typ": "mp3", "bitrate": bitrate},
         "audio_vollstaendig": bool(hb) and bool(soll_audio) and not fehlt_audio,
         "audio_count": n_audio,
         "hoerspiel": bool(hs_rel), "hoerspiel_saetze": sorted(hs_rel),
         "hoerspiel_sprecher": D.hoerspiel_sprecher(lg, sorted(hs_rel)) if hs_rel else {},
         "hoerspiel_segmente": D.hoerspiel_segmente(lg, sorted(hs_rel)) if hs_rel else {},
         "sprecher_geschlecht": D.geschlecht(lg),
         "dateien": {"cover": f"cover_{lg}.jpg" if f"cover_{lg}.jpg" in P.dateien else None,
                     "blurb": "blurb.json",
                     "wordtimes": f"wordtimes_{lg}.json" if hb else None,
                     "wordtimes_hoerspiel": f"wordtimes_{lg}_hoerspiel.json" if hs else None,
                     "teaser": f"teaser/{lg}/" if teaser else None},
         **({"teppich": teppich} if teppich else {}),
         "hook": hook,
         "text_quelle": D.text_quelle,
         "saetze": saetze}
    P.json(f"manifest_{lg}.json", m)
    P.metriken.update({"saetze": len(saetze), "audio": n_audio, "audio_soll": len(soll_audio),
                       "hoerspiel": len(hs_rel), "teaser": len(teaser)})
    return P, m


def schema_pruefen(m):
    """Fehlerliste: Manifest im Schema, das die App kennt."""
    f = []
    if m.get("schema") != APP_SCHEMA:
        f.append(f"schema {m.get('schema')!r} != {APP_SCHEMA}")
    f += [f"Feld {k} fehlt" for k in MANIFEST_PFLICHT if k not in m]
    if not isinstance(m.get("saetze"), list) or not m.get("saetze"):
        f.append("saetze leer")
    else:
        for n in m["saetze"]:
            fe = [k for k in KNOTEN_PFLICHT if k not in n]
            if fe:
                f.append(f"Knoten {n.get('tag_id')}: {', '.join(fe)} fehlt")
                break
        ids = [n.get("tag_id") for n in m["saetze"]]
        if len(ids) != len(set(ids)):
            f.append("doppelte tag_id")
    if m.get("sprache") not in (m.get("sprachen") or []):
        f.append("sprache nicht in sprachen")
    return f


def blurb(D, sprachen):
    k = D.d600.get("blurb") or {}
    return {"autor": (D.d600.get("meta") or {}).get("autor") or D.d600.get("autor"), "covers": sprachen,
            "sprachen": sprachen, "koeder": k.get("koeder") or [], "einordnung": k.get("einordnung") or [],
            "autor_info": k.get("autor") or [], "vermerke": D.d600.get("vermerke") or {}}


# ============================================================ Ausfuehren je Ziel
def ausfuehren(ziel, prefix, plan, alt, inventar, nur_manifest=False):
    """Plan ins Ziel. -> (eintraege {rel: {quelle_hash, md5, groesse}}, fehler [text])."""
    neu, fehler = {}, []
    for rel, d in plan.items():
        voll = f"{prefix}/{rel}"
        a = alt.get(rel) or {}
        try:
            if d["art"] == "mp3":
                if nur_manifest and a:
                    neu[rel] = a
                    continue
                c = d["cache"]
                if a.get("quelle_hash") == d["quelle_hash"] and os.path.exists(c) and os.path.getsize(c) == a.get("groesse"):
                    md5, gr = a["md5"], a["groesse"]
                else:
                    _mp3(d["quelle"], c, d["bitrate"], **({"anheben_db": d["anheben_db"]} if d.get("anheben_db") else {}))
                    md5, gr = md5_datei(c), os.path.getsize(c)
                quelle = c
            elif d["art"] == "kopie":
                quelle = d["quelle"]
                md5, gr = md5_datei(quelle), os.path.getsize(quelle)
            else:
                quelle, md5, gr = None, md5_bytes(d["daten"]), len(d["daten"])
            if inventar.get(voll) != (md5, gr):
                if quelle:
                    _zweimal(ziel.hochladen, quelle, voll, d.get("ctype"))
                else:
                    _zweimal(ziel.schreiben, d["daten"], voll, d.get("ctype"))
                ziel.bytes += gr
                ziel.hochgeladen += 1
            neu[rel] = {"quelle_hash": d["quelle_hash"], "md5": md5, "groesse": gr}
        except (UploadFehler, RuntimeError, OSError) as e:
            fehler.append(f"{rel}: {e}")
    for rel in sorted(set(alt) - set(plan)):
        try:
            _zweimal(ziel.loeschen, f"{prefix}/{rel}")
            ziel.geloescht += 1
        except UploadFehler as e:
            fehler.append(f"loeschen {rel}: {e}")
            neu[rel] = alt[rel]
    return neu, fehler


def pruefen_im_ziel(eintraege, prefix, inventar):
    return sorted(rel for rel, x in eintraege.items() if inventar.get(f"{prefix}/{rel}") != (x["md5"], x["groesse"]))


# ============================================================ Katalog
def katalog_eintrag(D, werk_id, prefix, sprachen, pakete, titel, autor):
    b = D.b
    q = (pakete.get(D.src) or next(iter(pakete.values())))[1]
    try:
        sys.path.insert(0, os.path.join(config.BASE_DIR, "tools"))
        from regal import regal_von
        regal = regal_von(D.werk)
    except Exception:
        regal = {}
    audio = {lg: bool(pakete[lg][1]["audio_count"]) for lg in sprachen}
    return {"schema": APP_SCHEMA, "werk_id": werk_id, "slug": D.werk, "book_slug": D.werk,
            "titel": {lg: titel.get(lg) or q["titel"] for lg in sprachen}, "autor": autor.get(D.src) or q["autor"],
            "erscheinungsjahr": b.roh.get("erscheinungsjahr"), "quellsprache": D.src, "sprachen": sprachen,
            "cover": [f"cover_{lg}.jpg" for lg in sprachen if pakete[lg][1]["dateien"]["cover"]],
            "cover_path": f"{prefix}/cover_{D.src if D.src in sprachen else sprachen[0]}.jpg",
            "kapitel": sum(1 for s in q["saetze"] if s["typ"] == "h"),
            "woerter": sum(len(s["text"].split()) for s in q["saetze"]),
            "audio_vorhanden": audio, "audio": audio, "audio_im_demo": any(audio.values()),
            "hoerspiel": {lg: True for lg in sprachen if pakete[lg][1]["hoerspiel"]},
            "teaser": {lg: bool(pakete[lg][1]["dateien"]["teaser"]) for lg in sprachen},
            "bilder": 0, "pfad": prefix + "/", "status": "sichtbar", "aktualisiert": manifest.jetzt(), **regal}


def katalog_setzen(ziel, rel, werk_id, eintrag):
    """Eintrag setzen (eintrag None = entfernen); Schreiben nur bei unveraenderter Generation, 1x neu gelesen."""
    for versuch in (1, 2):
        kat, gen = ziel.katalog_lesen(rel)
        kat = kat or {"werke": []}
        werke = [w for w in kat.get("werke") or [] if w.get("werk_id") != werk_id]
        if eintrag:
            werke.append(eintrag)
        werke.sort(key=lambda w: (w.get("autor") or "", w.get("slug") or w.get("werk_id") or ""))
        kat["werke"], kat["aktualisiert"], kat["schema"] = werke, manifest.jetzt(), APP_SCHEMA
        try:
            ziel.katalog_schreiben(rel, kat, gen)
            return True
        except KatalogKonflikt:
            if versuch == 2:
                raise


def katalog_hat(ziel, rel, werk_id):
    kat, _ = ziel.katalog_lesen(rel)
    return next((w for w in (kat or {}).get("werke") or [] if w.get("werk_id") == werk_id), None)


def katalog_downloads(ziel, rel, werk_id, downloads):
    """Nur das Feld downloads eines vorhandenen Eintrags setzen (Generation wie katalog_setzen)."""
    for versuch in (1, 2):
        kat, gen = ziel.katalog_lesen(rel)
        w = next((x for x in (kat or {}).get("werke") or [] if x.get("werk_id") == werk_id), None)
        if not w:
            return False
        if w.get("downloads") == downloads:
            return True
        w["downloads"], w["aktualisiert"], kat["aktualisiert"] = downloads, manifest.jetzt(), manifest.jetzt()
        try:
            ziel.katalog_schreiben(rel, kat, gen)
            return True
        except KatalogKonflikt:
            if versuch == 2:
                raise


def katalog_bleibt(eintrag, alt, sprachen):
    """Sprachen, die 700 gerade nicht freigibt (wartet/Stopp), aber schon ausgeliefert sind, bleiben unveraendert im
    Eintrag – ein Teilstopp nimmt keine veroeffentlichte Sprache aus dem Katalog."""
    for lg in sprachen:
        if lg not in ((alt or {}).get("sprachen") or []) or lg in eintrag["sprachen"]:
            continue
        eintrag["sprachen"] = eintrag["sprachen"] + [lg]
        for f in ("titel", "audio_vorhanden", "audio", "hoerspiel", "teaser"):
            if isinstance(alt.get(f), dict) and lg in alt[f]:
                eintrag.setdefault(f, {})[lg] = alt[f][lg]
        if f"cover_{lg}.jpg" in (alt.get("cover") or []):
            eintrag["cover"] = eintrag["cover"] + [f"cover_{lg}.jpg"]
        eintrag["audio_im_demo"] = any((eintrag.get("audio") or {}).values())
    return eintrag


def _bestellt(b, lg, k):
    from pipeline import s700_guard
    return [s700_guard.scope_name(p, k) for p in b.produkte_fuer(sprache=lg, kanal=k)]


# ============================================================ Lauf
def run(werk, wer=None, ziel=None, nur=None, bitrate=None, nur_manifest=False, freigeben=False,
        zurueckziehen=False, grund=None, dry=False, kanaele=None, extern_hochgeladen=None):
    """-> Liste der Gates (je Scope). ziel: Name ('gcs', 'lokal[:PFAD]') oder Ziel-Objekt."""
    from pipeline import s615_cover_final as s615
    from pipeline import s710_kanaele as K
    wer = wer or "pipeline"
    kanaele = set(kanaele or KANAELE)
    unbekannt = kanaele - set(KANAELE)
    if unbekannt:
        raise ValueError(f"Kanal unbekannt: {', '.join(sorted(unbekannt))} ({' | '.join(KANAELE)})")
    b = bestellung.lesen(werk)
    exp = _json(pfad(werk), {}) or {}
    if extern_hochgeladen:
        hg = dict(entscheidungen(werk).get("extern_hochgeladen") or {})
        for lg in extern_hochgeladen:
            h = ((exp.get("extern") or {}).get(lg) or {}).get("ausgabe_hash")
            if not h:
                raise ValueError(f"kein Extern-Paket {lg} gebaut (erst 710 laufen lassen)")
            hg[lg] = {"wer": wer, "wann": manifest.jetzt(), "hash": h}
        _entscheidung(werk, wer, "extern_hochgeladen", extern_hochgeladen=hg)
    Z = ziel if isinstance(ziel, Ziel) else ziel_aus(ziel)
    schreibt = not dry and Z.art == standardziel()
    if bitrate:
        _entscheidung(werk, wer, "bitrate", bitrate={**(entscheidungen(werk).get("bitrate") or {}), "taella": bitrate})
    if zurueckziehen:
        if not grund:
            raise ValueError("--grund ist Pflicht beim Zurueckziehen")
        _entscheidung(werk, wer, "zurueckziehen", zurueckgezogen={"wer": wer, "grund": grund, "wann": manifest.jetzt()})
    ents = entscheidungen(werk)
    br = (ents.get("bitrate") or {}).get("taella") or bitrate_std()["taella"]
    verlag = b.mandant_art == "verlag"
    uid = b.mandant.split(":", 1)[1] if b.mandant_art == "user" else None
    autor_slug = ""
    try:
        autor_slug = config.author_of(werk) or ""
    except Exception:
        pass
    werk_id = werk if uid else (f"{autor_slug}_{werk}" if autor_slug and not autor_slug.startswith("user:") else werk)
    prefix = Z.werk_prefix(werk_id, werk, uid)
    from pipeline import s700_guard
    d700 = status.laden(werk)
    gates, blockiert, zurueckgeh = [], set(), set()         # je "<lg>:<kanal>"

    def gate_700(g):
        """Wirksamer Stand aus 700 je Sprache x Kanal. -> True = Paket bauen. Alles zurueckgehalten -> entfaellt,
        Entscheidung/Bau offen -> wartet (beide ohne Frage in 710), Stopp -> Stopp nur dieses Kanals."""
        lg, k = g.scope.split(":")
        stand, txt = s700_guard.kanal_stand(werk, b, lg, k, d=d700)
        if stand == "frei":
            return True
        if stand == "entfaellt":
            zurueckgeh.add(g.scope)
            g.ergebnis = dict(ergebnis="entfaellt", gruende=[], hinweise=[txt], ruecksprung=None, versuche=0)
            if schreibt:
                status.entfaellt(werk, STAGE, txt, wer=wer, scope=g.scope, art="zurueckgehalten")
            gates.append(g)
            return False
        blockiert.add(g.scope)
        if stand == "wartet":
            g.warten(txt, "700", schreiben=schreibt)
            gates.append(g)
        else:
            g.pflicht("gate_700", False, stand, ruecksprung="700", text=txt)
        return False

    # ---- EPUB / Extern: Gates und Plaene
    ep_ggs, ep_plans, ep_dl, ex_ggs, ex_plans, ex_meta = {}, {}, {}, {}, {}, {}
    for lg in b.sprachen:
        if nur and lg not in nur:
            continue
        for k in ("epub", "extern"):
            if k not in kanaele or not b.hat(sprache=lg, kanal=k):
                continue
            g = gate.Gate(werk, STAGE, scope=f"{lg}:{k}", ruecksprung="710", wer=wer)
            prod = []
            if gate_700(g):
                prod = K.produkte_700(werk, lg, k)
                bestellt = _bestellt(b, lg, k)
                g.pflicht("lieferbar", bool(prod), ruecksprung="700",
                          text=f"lieferbare 700-Scopes {lg}:{k}: {', '.join(sc for sc, _ in prod) or '–'}"
                               f" (bestellt: {', '.join(bestellt)})")
                fehlt = [sc for sc in bestellt if sc not in {s for s, _ in prod}]
                if prod and fehlt:
                    g.hinweis("zurueckgehalten", False, text=f"nicht lieferbar (700): {', '.join(fehlt)} – Rest wird geliefert")
            elif g.ergebnis:                                # wartet/entfaellt
                continue
            if not g.fehler():
                P = Plan()
                if k == "epub":
                    ep_dl[lg] = K.epub_plan(werk, lg, b.quellsprache, prod, P)
                    ep_plans[lg] = P
                else:
                    ex_meta[lg] = K.extern_plan(werk, b, lg, prod, P)
                    ex_plans[lg] = P
                for name, text, rs in P.befunde:
                    g.pflicht(name, False, ruecksprung=rs, text=text)
                for mk, mv in P.metriken.items():
                    g.metrik(mk, mv)
            (ep_ggs if k == "epub" else ex_ggs)[lg] = g

    # ---- TAELLA: Scopes und Plaene
    D = Daten(werk, b)
    alle = taella_sprachen(b) if "taella" in kanaele else []
    lieferbar = {lg: inhalte_lieferbar(werk, lg) for lg in alle}
    titel, autor = {}, {}
    for lg in alle:
        titel[lg] = s615.titel(b.roh, lg, b.quellsprache)[0]
        try:
            autor[lg] = s615.autor(werk, b.roh, lg)
        except Exception:
            autor[lg] = D.meta.get("author") or ""
    pakete, ggs = {}, {}
    for lg in alle:
        if nur and lg not in nur:
            continue
        sc = f"{lg}:taella"
        g = gate.Gate(werk, STAGE, scope=sc, ruecksprung="710", wer=wer)
        weiter = gate_700(g)
        if g.ergebnis:                                      # wartet/entfaellt
            continue
        ggs[lg] = g
        if weiter:
            bestellt = [p["inhalt"] for p in b.produkte_fuer(sprache=lg, kanal="taella")]
            inh = lieferbar[lg]
            g.pflicht("lieferbar", bool(inh), ruecksprung="700",
                      text=f"lieferbare 700-Scopes {lg}: {', '.join(s for v in inh.values() for s in v) or '–'}"
                           f" (bestellt: {', '.join(bestellt)})")
            fehlt = [i for i in bestellt if i not in inh]
            if inh and fehlt:
                g.hinweis("zurueckgehalten", False, text=f"nicht lieferbar (700): {', '.join(fehlt)} – Rest wird geliefert")
        if not g.fehler():
            P, m = paket(D, lg, set(lieferbar[lg]), werk_id, br, titel[lg], autor[lg])
            pakete[lg] = (P, m)
            for name, text, rs in P.befunde:
                g.pflicht(name, False, ruecksprung=rs, text=text)
            sf = schema_pruefen(m)
            g.pflicht("schema", not sf, text=f"Manifest Schema {APP_SCHEMA}" + (f": {'; '.join(sf[:3])}" if sf else " ok"))
            for k, v in P.metriken.items():
                g.metrik(k, v)
    werk_plan = Plan()
    ze = (exp.get("ziele") or {}).get(Z.kennung()) or {}
    alt_sc = ze.get("scopes") or {}
    # blockierte, aber frueher ausgelieferte Sprachen bleiben sichtbar (Blurb, Katalog)
    bleibt = [lg for lg in alle if f"{lg}:taella" in blockiert and (alt_sc.get(f"{lg}:taella") or {}).get("dateien")]
    if pakete:
        stand_lg = {lg for lg in alle if s700_guard.kanal_stand(werk, b, lg, "taella", d=d700)[0] == "frei"}
        werk_plan.json("blurb.json", blurb(D, [lg for lg in alle if (lieferbar[lg] and lg in stand_lg) or lg in bleibt]))

    # ---- Ausfuehren im Ziel (TAELLA + EPUB)
    ok_lg = [lg for lg in pakete if not ggs[lg].fehler()]
    ok_ep = [lg for lg in ep_plans if not ep_ggs[lg].fehler()]
    eintraege, upload_fehler = {}, {}
    inv = {}
    if dry:
        for lg in pakete:
            print(f"[710] DRY {lg}:taella -> {Z.kennung()}/{prefix}: {len(pakete[lg][0].dateien)} Dateien")
        for lg in ep_plans:
            print(f"[710] DRY {lg}:epub -> {Z.kennung()}/{prefix}: {', '.join(ep_plans[lg].dateien) or '–'}")
    elif ok_lg or ok_ep:
        try:
            inv = _zweimal(Z.inventar, prefix)
        except UploadFehler as e:
            for g in [ggs[lg] for lg in ok_lg] + [ep_ggs[lg] for lg in ok_ep]:
                g.pflicht("upload", False, text=f"Ziel nicht erreichbar (1x neu): {e}")
            ok_lg, ok_ep = [], []
    if (ok_lg or ok_ep) and not dry:
        laeufe = [(f"{lg}:taella", pakete[lg][0].dateien, nur_manifest) for lg in ok_lg] + \
                 [(f"{lg}:epub", ep_plans[lg].dateien, False) for lg in ok_ep]
        for sc, dat, nm in laeufe:
            if schreibt:
                status.start(werk, STAGE, wer=wer, scope=sc)
            eintraege[sc], upload_fehler[sc] = ausfuehren(Z, prefix, dat, (alt_sc.get(sc) or {}).get("dateien") or {},
                                                          inv, nm)
        if ok_lg:
            eintraege[WERK], upload_fehler[WERK] = ausfuehren(Z, prefix, werk_plan.dateien,
                                                              (alt_sc.get(WERK) or {}).get("dateien") or {}, inv)
        try:
            inv2 = _zweimal(Z.inventar, prefix)
        except UploadFehler:
            inv2 = {}
        for lg, k, g in [(lg, "taella", ggs[lg]) for lg in ok_lg] + [(lg, "epub", ep_ggs[lg]) for lg in ok_ep]:
            sc = f"{lg}:{k}"
            mit = {**eintraege[sc], **(eintraege.get(WERK, {}) if k == "taella" else {})}
            fe = upload_fehler[sc] + (upload_fehler.get(WERK, []) if k == "taella" else [])
            g.pflicht("upload", not fe, len(fe), text="Upload ohne Fehler (1x neu)" + (f": {'; '.join(fe[:3])}" if fe else ""))
            abw = pruefen_im_ziel(mit, prefix, inv2)
            g.pflicht("ziel_md5", not abw, len(abw),
                      text=f"{len(mit)} Dateien im Ziel, Groesse/MD5 = lokal" + (f" – abweichend: {', '.join(abw[:3])}" if abw else ""))
            g.metrik("dateien", len(eintraege[sc]))

    # ---- Katalog + Entscheidung
    fg = ents.get("freigabe") or {}
    zurueck = ents.get("zurueckgezogen")
    kat_rel = Z.katalog_rel(uid)
    def ahash(sc, werkweit=True):
        e = {**eintraege.get(sc, {}), **(eintraege.get(WERK, {}) if werkweit else {})}
        return manifest.hash_obj({r: x["md5"] for r, x in e.items()})
    ausgabe_hash = {lg: ahash(f"{lg}:taella") for lg in ok_lg}
    ep_hash = {lg: ahash(f"{lg}:epub", False) for lg in ok_ep}
    gruen = [lg for lg in ok_lg if not ggs[lg].fehler()]
    ep_gruen = [lg for lg in ok_ep if not ep_ggs[lg].fehler()]
    # Downloads ueber alle Laeufe: fruehere EPUB-Scopes dieses Ziels + dieser Lauf
    downloads = {}
    for sc, x in alt_sc.items():
        if sc.endswith(":epub") and x.get("downloads") and x.get("ergebnis") != "stopp":
            downloads[sc.split(":")[0]] = x["downloads"]
    weg = [sc.split(":")[0] for sc in zurueckgeh if sc.endswith(":epub") and sc.split(":")[0] in downloads]
    for lg in [lg for lg in ep_ggs if f"{lg}:epub" not in blockiert] + weg:
        downloads.pop(lg, None)
    for lg in ep_gruen:
        if ep_dl.get(lg):
            downloads[lg] = ep_dl[lg]
    downloads = {lg: downloads[lg] for lg in sorted(downloads)}
    if freigeben and not dry:
        fg = {"wer": wer, "wann": manifest.jetzt(), "hash": {f"{lg}:taella": ausgabe_hash[lg] for lg in gruen}}
        _entscheidung(werk, wer, "freigeben", freigabe=fg, zurueckgezogen=None)
        zurueck = None
    def mensch_offen(lg):
        if uid:
            return None
        if verlag and (fg.get("hash") or {}).get(f"{lg}:taella") != ausgabe_hash.get(lg):
            return ("Abnahme durch den Verlag: im Cockpit (Monitor 710) „Im Katalog freischalten“ "
                    f"(Kommandozeile: --freigeben)")
        if not fg and not zurueck:
            return ("Erstes Freischalten im öffentlichen TÆLLA-Katalog: im Cockpit (Monitor 710) „Im Katalog freischalten“ "
                    "(Kommandozeile: --freigeben)")
        return None
    offen = {lg: mensch_offen(lg) for lg in gruen}
    sichtbar = [lg for lg in gruen if not offen[lg]]
    kat_fehler = None
    def eintrag(lgs):
        e = katalog_eintrag(D, werk_id, prefix, lgs, pakete, titel, autor)
        return {**katalog_bleibt(e, katalog_hat(Z, kat_rel, werk_id) if bleibt else None, bleibt), "downloads": downloads}
    if not dry and (gruen or ep_gruen or weg):
        try:
            if gruen and uid:
                katalog_setzen(Z, kat_rel, werk_id, eintrag(gruen))
            elif gruen and zurueck:
                katalog_setzen(Z, kat_rel, werk_id, None)
            elif gruen and sichtbar:
                katalog_setzen(Z, kat_rel, werk_id, eintrag(sichtbar))
            elif (ep_gruen or weg) and not zurueck:
                katalog_downloads(Z, kat_rel, werk_id, downloads)
        except (KatalogKonflikt, UploadFehler, OSError) as e:
            kat_fehler = f"{type(e).__name__}: {e}"
    kat_ist = katalog_hat(Z, kat_rel, werk_id) if (not dry and (gruen or ep_gruen)) else None
    oeff_ist = katalog_hat(Z, Z.katalog_rel(None), werk_id) if (not dry and (gruen or ep_gruen) and uid) else None
    for lg in ok_lg:
        sc, g = f"{lg}:taella", ggs[lg]
        if dry:
            continue
        if kat_fehler:
            g.pflicht("katalog", False, text=f"Katalog nicht geschrieben (Generation/Upload): {kat_fehler}")
        elif uid:
            g.pflicht("katalog", bool(kat_ist) and lg in (kat_ist.get("sprachen") or []) and not oeff_ist,
                      text=f"privat: Eintrag in {kat_rel}, nicht im oeffentlichen Katalog")
        elif zurueck:
            g.pflicht("katalog", not kat_ist, text=f"zurueckgezogen: Werk nicht im Katalog ({zurueck.get('grund')})")
            g.hinweis("zurueckgezogen", False, text=f"Werk zurueckgezogen von {zurueck.get('wer')} – unsichtbar")
        elif lg in sichtbar:
            g.pflicht("katalog", bool(kat_ist) and lg in (kat_ist.get("sprachen") or []),
                      text=f"Katalog {kat_rel}: Eintrag mit Sprache {lg}")
        g.metrik("ausgabe_hash", ausgabe_hash.get(lg))
        g.metrik("ziel", Z.kennung())
    for lg in ok_ep:
        g = ep_ggs[lg]
        if dry:
            continue
        if kat_fehler:
            g.pflicht("katalog", False, text=f"Katalog nicht geschrieben (Generation/Upload): {kat_fehler}")
        elif uid and oeff_ist:
            g.pflicht("katalog", False, text="privates Werk im oeffentlichen Katalog")
        elif kat_ist:
            g.pflicht("katalog", (kat_ist.get("downloads") or {}).get(lg) == ep_dl.get(lg),
                      text=f"Katalog {kat_rel}: downloads.{lg} = {', '.join(sorted(ep_dl.get(lg) or {}))}")
        else:
            g.hinweis("katalog", False, text="Werk (noch) nicht im Katalog – Download liegt im Ziel, Katalogfeld "
                                             "folgt mit der TAELLA-Freischaltung")
        g.metrik("ausgabe_hash", ep_hash.get(lg))
        g.metrik("ziel", Z.kennung())
    for lg, g in ggs.items():
        immer = bool(offen.get(lg))
        g.entscheide(mensch_immer=immer, mensch_grund=offen.get(lg), schreiben=schreibt)
        gates.append(g)
    for lg, g in ep_ggs.items():
        g.entscheide(schreiben=schreibt)
        gates.append(g)

    # ---- Extern: Paket bauen (immer lokal im Werkordner)
    ex_neu = dict(exp.get("extern") or {})
    hg = ents.get("extern_hochgeladen") or {}
    for lg, g in ex_ggs.items():
        P = ex_plans.get(lg)
        pak_rel = f"fassungen/{lg}/{K.PAKET}"
        if P is not None and not g.fehler():
            if dry:
                print(f"[710] DRY {lg}:extern -> {pak_rel}/: {len(P.dateien)} Dateien")
            else:
                PZ = Lokal(config.book_dir(werk))
                alt = ((exp.get("extern") or {}).get(lg) or {}).get("dateien") or {}
                try:
                    inv_p = PZ.inventar(pak_rel)
                    e_p, fe = ausfuehren(PZ, pak_rel, P.dateien, alt, inv_p)
                    abw = pruefen_im_ziel(e_p, pak_rel, PZ.inventar(pak_rel))
                except OSError as e:
                    e_p, fe, abw = {}, [str(e)], []
                g.pflicht("paket", not fe, len(fe), text=f"Paket {pak_rel}/ geschrieben" + (f": {'; '.join(fe[:3])}" if fe else ""))
                g.pflicht("paket_md5", not abw, len(abw), text=f"{len(e_p)} Dateien im Paket, Groesse/MD5 = Quelle"
                          + (f" – abweichend: {', '.join(abw[:3])}" if abw else ""))
                h = manifest.hash_obj({r: x["md5"] for r, x in e_p.items()})
                g.metrik("ausgabe_hash", h)
                g.metrik("paket", pak_rel + "/")
                ok = not g.fehler()
                hoch = hg.get(lg) or {}
                mensch = None
                if ok and hoch.get("hash") == h:
                    g.hinweis("hochgeladen", True, text=f"auf Plattform hochgeladen von {hoch.get('wer')} ({hoch.get('wann')})")
                elif ok:
                    pl = [v["name"] for v in (ex_meta[lg].get("plattformen") or {}).values() if v.get("zulaessig")]
                    mensch = (f"Paket bereit ({len(e_p)} Dateien, {ex_meta[lg].get('dauer_s', 0) / 60:.0f} min): "
                              f"herunterladen und von Hand hochladen auf {', '.join(pl) or '–'}; danach im Cockpit "
                              f"(Monitor 710) „Upload bestätigen“ – oder den Kanal in 700 zurückhalten "
                              f"(Kommandozeile: --extern-hochgeladen {lg})")
                if not ex_meta[lg].get("isbn"):
                    g.hinweis("isbn", False, text="ISBN leer (Plattform vergibt bzw. manuell in metadaten.json)")
                ex_neu[lg] = {"paket": pak_rel, "dateien": e_p, "ausgabe_hash": h, "zeit": manifest.jetzt(),
                              "hochgeladen": hoch if hoch.get("hash") == h else None}
                g.entscheide(mensch_immer=bool(mensch), mensch_grund=mensch, schreiben=schreibt)
                ex_neu[lg].update({"ergebnis": g.ergebnis["ergebnis"], "gruende": g.ergebnis["gruende"]})
                gates.append(g)
                continue
        g.entscheide(schreiben=schreibt)
        gates.append(g)

    # ---- Ablage, Kosten, Altcheckpoint
    if not dry:
        sc_neu = dict(alt_sc)
        for lg in weg:                                      # zurueckgehalten: Download aus dem Katalog genommen
            sc_neu[f"{lg}:epub"] = {**sc_neu[f"{lg}:epub"], "downloads": {}}
        for sc, e in eintraege.items():
            lg, k = (sc.split(":") + [""])[:2]
            if sc == WERK:
                sc_neu[sc] = {"dateien": e, "zeit": manifest.jetzt()}
            elif k == "epub":
                g = ep_ggs[lg]
                sc_neu[sc] = {"dateien": e, "zeit": manifest.jetzt(), "downloads": ep_dl.get(lg) or {},
                              "ausgabe_hash": ep_hash.get(lg), "ergebnis": g.ergebnis["ergebnis"],
                              "gruende": g.ergebnis["gruende"]}
            else:
                sc_neu[sc] = {"dateien": e, "zeit": manifest.jetzt(), "inhalte": sorted(lieferbar[lg]),
                              "ausgabe_hash": ausgabe_hash.get(lg), "ergebnis": ggs[lg].ergebnis["ergebnis"],
                              "gruende": ggs[lg].ergebnis["gruende"]}
        if eintraege or Z.kennung() in (exp.get("ziele") or {}):
            (exp.setdefault("ziele", {}))[Z.kennung()] = {
                "art": Z.art, "prefix": prefix, "werk_id": werk_id, "katalog": kat_rel, "bitrate": br,
                "sichtbar": bool(kat_ist) if (gruen or ep_gruen) else ze.get("sichtbar", False),
                "zeit": manifest.jetzt(), "scopes": sc_neu}
        if ex_neu:
            exp["extern"] = ex_neu
        exp.update({"schema": 1, "stage": STAGE, "version": VERSION, "werk": werk, "mandant": b.mandant})
        manifest.json_atomar(pfad(werk), exp, indent=1)
        if Z.art == "gcs" and (Z.bytes or Z.geloescht):
            try:
                from pipeline import usage_log
                usage_log.log_stueck("gcs_upload_gb", round(Z.bytes / 1e9, 6), book_id=werk, stage=STAGE,
                                     extra={"bytes": Z.bytes, "dateien": Z.hochgeladen, "geloescht": Z.geloescht})
            except Exception:
                pass
        for lg in b.sprachen:
            a = config.work_path(werk, f"710_cloud_export_{lg}")
            if os.path.exists(a):
                os.replace(a, config.work_path(werk, f"710_cloud_export_{lg}_alt"))
        print(f"[710] {Z.kennung()}/{prefix}: {Z.hochgeladen} hochgeladen ({Z.bytes / 1e6:.1f} MB), "
              f"{Z.geloescht} geloescht, Katalog {'sichtbar' if kat_ist else 'nicht sichtbar'}"
              + (f"; Extern-Paket: {', '.join(sorted(ex_plans))}" if ex_plans else ""))
    return gates


def main(argv=None):
    ap = argparse.ArgumentParser(description="Stage 710 Auslieferung (TAELLA, EPUB, Extern)")
    ap.add_argument("werk")
    ap.add_argument("--wer")
    ap.add_argument("--ziel", help="gcs | lokal[:PFAD] (Standard config.AUSLIEFERUNG_ZIEL)")
    ap.add_argument("--lang", action="append", help="nur diese Sprache(n)")
    ap.add_argument("--kanal", action="append", choices=list(KANAELE), help="nur diese Kanaele")
    ap.add_argument("--bitrate", help="MP3-Bitrate Kanal taella, z. B. 96k (wird gemerkt)")
    ap.add_argument("--nur-manifest", action="store_true", help="Audio nicht neu umwandeln/hochladen")
    ap.add_argument("--freigeben", action="store_true", help="erstes Freischalten im Katalog / Abnahme Verlag")
    ap.add_argument("--zurueckziehen", action="store_true", help="Werk aus dem Katalog nehmen (Dateien bleiben)")
    ap.add_argument("--grund")
    ap.add_argument("--extern-hochgeladen", action="append", metavar="LG",
                    help="Extern-Paket dieser Sprache wurde auf die Plattform hochgeladen (Protokoll)")
    ap.add_argument("--dry", action="store_true", help="Probelauf ohne Upload und Status")
    a = ap.parse_args(argv)
    try:
        gates = run(a.werk, a.wer, ziel=a.ziel, nur=a.lang, bitrate=a.bitrate, nur_manifest=a.nur_manifest,
                    freigeben=a.freigeben, zurueckziehen=a.zurueckziehen, grund=a.grund, dry=a.dry,
                    kanaele=a.kanal, extern_hochgeladen=a.extern_hochgeladen)
    except (ValueError, RuntimeError) as e:
        print(f"[710] {e}")
        return 1
    for g in gates:
        print(g.bericht())
    # Zusatzziele (config.AUSLIEFERUNG_ZUSATZ, z. B. Mockup lokal neben gcs): gleiche Auslieferung, ohne Status;
    # Entscheidungen (Freigabe, Zurueckziehen, Upload) sind oben schon gespeichert und gelten dort mit.
    if not a.ziel and not a.dry:
        for z in getattr(config, "AUSLIEFERUNG_ZUSATZ", []) or []:
            if z.split(":", 1)[0] == standardziel():
                continue
            try:
                print(f"[710] Zusatzziel {z}")
                for g in run(a.werk, a.wer, ziel=z, nur=a.lang, bitrate=a.bitrate, nur_manifest=a.nur_manifest,
                             kanaele=a.kanal):
                    print(g.bericht())
            except (ValueError, RuntimeError) as e:
                print(f"[710] Zusatzziel {z}: {e}")
    return gate.EXIT[gate.gesamt([g.ergebnis["ergebnis"] for g in gates] or ["auto"])]


if __name__ == "__main__":
    sys.exit(main())
