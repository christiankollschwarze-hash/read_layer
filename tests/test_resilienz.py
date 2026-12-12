"""Resiliente Kette (12.12.2026): synthetisches Werk laeuft ueber run.py von 190 bis 710.  python -m unittest tests.test_resilienz

Das Werk hat ein Kapitel "." (c002), einen Platzhalter-Titel "." (c001), einen zurueckgehaltenen Kanal
(en:hoerbuch-basic:epub) und einen Befund in 630, den CK per Ausnahme freigibt.
Echt laufen: 190, 200 (Tagger-Antwort gefaelscht), 400, 620, 630, 650, 700, 710 (Ziel: lokaler Ordner).
Attrappen ohne Kosten: 195, 210, 300–340, 420/410, 430, 500, 520, 530, 600, 610, 615, 640.
"""
import contextlib, hashlib, io, json, os, sys, tempfile, unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from config import config
from pipeline import epub_bau, manifest, status as S
from pipeline import s200_tagging, s700_guard, s710_cloud_export
import run as R

W = "synth"
KAP = [(".", ["The house stood at the end of the lane.", "Nobody moved the mirror."]),
       (".", ["."]),
       ("Chapter Three", ["The glazier arrived the next morning."])]
DE = {"The house stood at the end of the lane.": "Das Haus stand am Ende der Gasse.",
      "Nobody moved the mirror.": "Niemand rückte den Spiegel.",
      "The glazier arrived the next morning.": "Der Glaser kam am nächsten Morgen.",
      "Chapter Three": "Kapitel Drei"}
HALT = "en:hoerbuch-basic:epub"
EPUB_FEHLER = {"de": 1}                                   # Befund in 630 (epubcheck), per Ausnahme freigebbar


def dump(o, p):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        json.dump(o, f, ensure_ascii=False)


def lade(p):
    with open(p, encoding="utf-8") as f:
        return json.load(f)


class Resilienz(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        r = self.r = self.tmp.name
        self.d = os.path.join(r, W)
        self.alt = {k: getattr(config, k) for k in ("book_dir", "work_dir", "author_of", "author_dir", "RUN_MODE",
                                                    "AUSLIEFERUNG_ZIEL")}
        self.alt_f = (s200_tagging._tag_robust, epub_bau.epubcheck, dict(R.NEU))
        config.book_dir = lambda b: os.path.join(r, b)
        config.work_dir = lambda b: os.makedirs(os.path.join(r, b, "work"), exist_ok=True) or os.path.join(r, b, "work")
        config.author_of = lambda b: "autor"
        config.author_dir = lambda s: os.path.join(r, "_autor")
        config.RUN_MODE = "live"
        self.pub = os.path.join(r, "public")
        config.AUSLIEFERUNG_ZIEL = "lokal"
        dump({"name_display": "Jane Doe"}, os.path.join(r, "_autor", "author.json"))
        self.lief = []
        self.epub_fehler = dict(EPUB_FEHLER)

        def tag(n, titel, text, tiefe=0):
            return {"content": {f"x{i}{t}": {"type": t, "en": a if t == "s" else ""}
                                for i, a in enumerate(x.strip() for x in text.split("\n") if x.strip()) for t in ("p", "s")}}
        s200_tagging._tag_robust = tag

        def check(p, timeout=300):
            lg = "de" if "_de" in os.path.basename(p) or os.sep + "de" + os.sep in p else "en"
            n = self.epub_fehler.get(lg, 0)
            return {"werkzeug": True, "fehler": n, "warnungen": 0, "meldungen": ["RSC-005 Testbefund"] * n}
        epub_bau.epubcheck = check
        for s in ("195", "210", "300", "310", "320", "330", "340", "410", "420", "430", "500", "520", "530", "600",
                  "610", "615", "640"):
            R.NEU[s] = self.attrappe(s)
        R.NEU["710"] = lambda w, b, f, wer: (self.lief.append("710"), s710_cloud_export.run(
            w, wer=wer, ziel=s710_cloud_export.Lokal(self.pub)))
        for s in ("190", "200", "400", "620", "630", "650", "700"):
            R.NEU[s] = self.zaehlen(s, self.alt_f[2][s])
        self.werk()

    def tearDown(self):
        for k, v in self.alt.items():
            setattr(config, k, v)
        s200_tagging._tag_robust, epub_bau.epubcheck = self.alt_f[:2]
        R.NEU.clear()
        R.NEU.update(self.alt_f[2])
        self.tmp.cleanup()

    # ------------------------------------------------------------ Werk und Attrappen
    def werk(self):
        dump({"book_slug": W, "quelle": "gutenberg", "gutenberg_id": 7, "quellsprache": "en", "fassung": "original",
              "mandant": "somnio", "titel_original": "The Mirror", "autor_name": "Jane Doe", "audio_motor": "gemini",
              "fassungen": [{"sprache": "en", "titel": "The Mirror", "titel_quelle": "wikidata"},
                            {"sprache": "de", "titel": "Der Spiegel", "titel_quelle": "wikidata"}],
              "produkte": [{"sprache": "en", "inhalt": "text", "kanaele": ["epub", "taella"]},
                           {"sprache": "de", "inhalt": "text", "kanaele": ["epub", "taella"]},
                           {"sprache": "en", "inhalt": "hoerbuch", "stufe": "basic", "kanaele": ["epub"]}],
              "rechte": {"art": "gemeinfrei", "bearbeitung": True, "versichert": {"wer": "t", "wann": "x"}}},
             os.path.join(self.d, "book.json"))
        z = ["###TITLE### The Mirror", "###AUTHOR### Jane Doe", ""]
        for n, (t, ps) in enumerate(KAP, 1):
            dump({"title": t, "paragraphs": ps, "fassung": "original"},
                 os.path.join(self.d, "work", "modernized", f"chapter-{n}.json"))
            z += [f"###CHAPTER### {t}", ""] + [x for p in ps for x in (p, "")]
        with open(os.path.join(self.d, "raw_modernized.txt"), "w", encoding="utf-8") as f:
            f.write("\n".join(z))
        dump({"bilder": [], "fussnoten": []}, config.work_path(W, "anhang"))
        for s in ("080", "090", "095", "100", "110", "115", "120"):
            S.ergebnis(W, s, "auto", metriken={"modus": "live", "kapitel": len(KAP)}, wer="test")
        with contextlib.redirect_stdout(io.StringIO()):
            s700_guard.zurueckhalten(W, HALT, "CK", "Hoerbuch spaeter")

    def zaehlen(self, s, fn):
        return lambda *a: (self.lief.append(s), fn(*a))[1]

    def attrappe(self, s):
        fn = getattr(self, "_s" + s, lambda: {None: {}})

        def f(w, b, force, wer):
            self.lief.append(s)
            for sc, met in fn().items():
                S.ergebnis(W, s, "auto", metriken={"modus": "live", **met}, scope=sc, wer="test")
        return f

    def _s330(self):
        d = lade(config.work_path(W, "200_tagging"))
        c = {t: dict(e, **({"de": DE[e["en"]]} if e.get("en") else {})) for t, e in d["content"].items()}
        dump({"meta": {"title": "The Mirror", "chapters": {}}, "content": c}, config.work_path(W, "330_rueckuebersetzung"))
        return {None: {"ausgabe_hash": manifest.hash_obj({"de": {t: e.get("de") for t, e in c.items()}, "_flags": None})}}

    def _s340(self):
        d = lade(config.work_path(W, "330_rueckuebersetzung"))
        for e in d["content"].values():
            if e.get("de"):
                e["align_de"] = [{"i": 0, "en_span": [0, 3], "de": e["de"][:3], "de_span": [0, 3], "source": "direct"}]
        dump(d, config.work_path(W, "340_wortalignment"))
        return {None: {"ausgabe_hash": manifest.hash_obj({"de": {t: e.get("align_de") for t, e in d["content"].items()}})}}

    def _s600(self):
        k = {"blurb": {"koeder": [{"en": "Nobody moved the mirror.", "de": "Niemand rückte den Spiegel."}],
                       "einordnung": [{"en": "A quiet story.", "de": "Eine leise Geschichte."}],
                       "autor": [{"en": "Jane Doe wrote it.", "de": "Jane Doe schrieb es."}]},
             "vermerke": {}, "meta": {"genre": "novel", "ton": "ruhig"}}
        dump(k, config.work_path(W, "600_klappentext"))
        return {None: {"ausgabe_hash": manifest.hash_obj({"b": k["blurb"], "v": {}, "m": {
            "genre": "novel", "hauptfigur_geschlecht": None, "ton": "ruhig"}})}}

    def _s615(self):
        from PIL import Image
        var, out = {}, {}
        for lg, v in (("en", "text"), ("de", "text"), ("en", "audio")):
            p = os.path.join(self.d, "fassungen", lg, "output", f"cover_final_{lg}{'' if v == 'text' else '_' + v}.jpg")
            os.makedirs(os.path.dirname(p), exist_ok=True)
            Image.new("RGB", (100, 150), "#faf8f4").save(p, "JPEG")
            with open(p, "rb") as f:
                h = hashlib.sha256(f.read()).hexdigest()
            var[f"{lg}:{v}"] = {"datei": os.path.relpath(p, self.d), "ausgabe_hash": h}
            out[f"{lg}:{v}"] = {"ausgabe_hash": h}
        dump({"schema": 1, "varianten": var}, config.work_path(W, "615_cover_final"))
        return out

    def _s640(self):
        m, out = manifest.Manifest(W, "640_teaser", stage="640"), {}
        for lg in ("en", "de"):
            p = os.path.join(self.d, "fassungen", lg, "blurb", "audio", "k1.mp3")
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "wb") as f:
                f.write(b"T" + lg.encode())
            m.setzen(f"{lg}/k1", "e", datei=p)
            dump({"snippets": [{"id": "k1", "block": "koeder", "file": "k1.mp3", "text": "x"}]},
                 os.path.join(os.path.dirname(p), "manifest.json"))
            dump({"saetze": [lg]}, os.path.join(self.d, "fassungen", lg, "blurb", "text", "blurb.json"))
            out[lg] = {"ausgabe_hash": manifest.hash_obj([("k1", m.get(f"{lg}/k1").get("datei_hash"))])}
        m.speichern()
        return out

    # ------------------------------------------------------------ Hilfen
    def kette(self, **kw):
        self.lief.clear()
        aus = io.StringIO()
        with contextlib.redirect_stdout(aus):
            code = R.run_pipeline(W, wer="CK", **kw)
        self.aus = aus.getvalue()
        return code

    def auf(self, z):
        """Stages und Teile im Zustand z."""
        out = []
        for s, st in S.laden(W)["stages"].items():
            t = [f"{s} {sc}" for sc, x in (st.get("teile") or {}).items() if x.get("zustand") == z]
            out += t or ([s] if st.get("zustand") == z else [])
        return sorted(out)

    # ------------------------------------------------------------ Abnahme
    def test_abnahme_190_bis_710(self):
        # 1. Lauf: 630 haelt an, alle anderen Kanaele werden fertig
        self.assertEqual(self.kette(start_from="190"), 2, self.aus)
        self.assertEqual(self.auf("stopp"), ["630 de:text", "700 de:text:epub", "710 de:epub"], self.aus)
        self.assertEqual(self.auf("mensch"), ["710 de:taella", "710 en:taella"], self.aus)
        self.assertEqual(self.lief[-1], "710")
        # Ausnahme in 630: Kette fortsetzen, die Stage baut ihre Ausgabe
        self.assertEqual(S.override(W, "630", "CK", "admin", "Befund geprueft", scope="de:text"), "offen")
        self.assertEqual(self.kette(), 3, self.aus)
        self.assertEqual((self.auf("stopp"), self.auf("offen")), ([], []), self.aus)
        self.assertEqual(self.auf("mensch"), ["710 de:taella", "710 en:taella"])          # nur die Katalog-Freigabe
        g = S.laden(W)["stages"]["710"]["teile"]["en:taella"]["gate"]["gruende"]
        self.assertTrue(all("Erstes Freischalten" in x for x in g), g)
        self.assertTrue(os.path.exists(os.path.join(self.d, "fassungen", "de", "output", f"{W}_de.epub")))
        self.assertEqual(S.wirksam(W, "630", "de:text")["stand"], "ausnahme")
        # 3. Lauf ohne Aenderung: keine Schleife, nichts Neues, Ausnahme bleibt
        self.assertEqual(self.kette(), 3, self.aus)
        self.assertEqual(self.lief, ["700", "710"], self.aus)
        self.assertEqual(self.auf("mensch"), ["710 de:taella", "710 en:taella"])
        # auch ein erzwungener Neulauf von 630 fragt nicht noch einmal
        self.kette(only="630")
        self.assertEqual(S.wirksam(W, "630", "de:text")["stand"], "ausnahme", self.aus)
        # Katalog freigeben -> Kette ist fertig und bleibt es
        with contextlib.redirect_stdout(io.StringIO()):
            s710_cloud_export.run(W, wer="CK", ziel=s710_cloud_export.Lokal(self.pub), freigeben=True)
        for _ in range(2):
            self.assertEqual(self.kette(), 0, self.aus)
        self.assertEqual((self.auf("mensch"), self.auf("stopp"), self.auf("offen")), ([], [], []))
        kat = lade(os.path.join(self.pub, "demo", "katalog.json"))["werke"][0]
        self.assertEqual(kat["sprachen"], ["en", "de"])

    def test_platzhalter(self):
        self.kette(start_from="190")
        c = lade(config.work_path(W, "200_tagging"))["content"]
        self.assertEqual({t[:4] for t in c}, {"c001", "c003"})                           # c002 fehlt, Nummern bleiben
        for s in ("190", "200", "400"):
            self.assertEqual(S.zustand(W, s), "frei", self.aus)
        self.assertIn("Platzhalter-Kapitel", " ".join(S.laden(W)["stages"]["190"]["hinweise"]))
        r = epub_bau.lesen(os.path.join(self.d, "fassungen", "en", "output", f"{W}_en.epub"))
        self.assertEqual(len(r["kapitel"]), 2)
        self.assertIn("glazier", " ".join(r["kapitel"]))

    def test_zurueckgehalten_ohne_frage(self):
        self.kette(start_from="190")
        for s, sc in (("650", "en"), ("620", "en:audio"), ("700", HALT)):
            self.assertEqual(S.wirksam(W, s, sc)["stand"], "zurueckgehalten", f"{s} {sc}\n{self.aus}")
        self.assertFalse(os.path.exists(config.work_path(W, "650_hoerbuch_en")))
        # wieder liefern: die bauenden Stages sind offen, nicht mehr zurueckgehalten
        with contextlib.redirect_stdout(io.StringIO()):
            s700_guard.liefern(W, HALT, "CK")
        self.assertIn("650 en", self.auf("offen"))
        self.assertIn("620 en:audio", self.auf("offen"))

    def test_geaenderter_eingang_fragt_neu(self):
        """Ausnahme gilt nur fuer genau diesen Befund und Eingang."""
        self.kette(start_from="190")
        S.override(W, "630", "CK", "admin", "geprueft", scope="de:text")
        self.kette()
        self.assertEqual(S.wirksam(W, "630", "de:text")["stand"], "ausnahme", self.aus)
        # Eingang geaendert (Klappentext), Befund gleich -> Ausnahme gilt nicht mehr
        p = config.work_path(W, "600_klappentext")
        k = lade(p)
        k["blurb"]["einordnung"][0]["de"] = "Eine ganz andere Geschichte."
        dump(k, p)
        self.kette(only="630")
        self.assertEqual(S.zustand(W, "630", scope="de:text"), "stopp", self.aus)

    def test_fehlende_datei_bleibt_stopp(self):
        self.kette(start_from="190")
        os.remove(os.path.join(self.d, "fassungen", "en", "output", f"{W}_en.epub"))
        self.kette(only="700")
        self.assertEqual(S.zustand(W, "700", scope="en:text:epub"), "stopp", self.aus)
        with self.assertRaises(ValueError):
            S.override(W, "700", "CK", "admin", "egal", scope="en:text:epub")


if __name__ == "__main__":
    unittest.main()
