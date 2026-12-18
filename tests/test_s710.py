"""Stage 710 Auslieferung (AP 710a).  py -3.11 -m unittest tests.test_s710"""
import base64, contextlib, hashlib, io, json, os, shutil, sys, tempfile, unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from config import config
from pipeline import manifest, status as S
from pipeline import s700_guard
from pipeline import s710_cloud_export as P

RECHTE = {"art": "gemeinfrei", "bearbeitung": True, "versichert": {"wer": "t", "wann": "x"}}
PRODUKTE = [{"sprache": "en", "inhalt": "text", "kanaele": ["taella"]},
            {"sprache": "de", "inhalt": "hoerbuch", "stufe": "basic", "kanaele": ["taella"]}]


def dump(o, p):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        json.dump(o, f)


def fake_mp3(q, z, br):
    os.makedirs(os.path.dirname(z), exist_ok=True)
    with open(q, "rb") as f, open(z, "wb") as g:
        g.write(b"MP3" + br.encode() + f.read())


class T710(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.r = self.tmp.name
        self.alt = (config.book_dir, config.work_dir, config.RUN_MODE, config.author_of,
                    getattr(config, "AUSLIEFERUNG_ZIEL", "gcs"), P._mp3)
        config.book_dir = lambda b: os.path.join(self.r, b)
        config.work_dir = lambda b: os.makedirs(os.path.join(self.r, b, "work"), exist_ok=True) or \
            os.path.join(self.r, b, "work")
        config.author_of = lambda b: "autor"
        config.RUN_MODE = "live"
        config.AUSLIEFERUNG_ZIEL = "lokal"
        P._mp3 = fake_mp3
        self.pub = os.path.join(self.r, "public")

    def tearDown(self):
        (config.book_dir, config.work_dir, config.RUN_MODE, config.author_of, config.AUSLIEFERUNG_ZIEL,
         P._mp3) = self.alt
        self.tmp.cleanup()

    def test_mp3_anheben(self):
        """Leise Teppich-Clips: echter Wandler hebt an, Quell-Hash aendert sich nur dann."""
        import subprocess
        q = os.path.join(self.r, "leise.wav")
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "sine=f=300:d=3", "-af", "volume=-35dB", q], check=True)
        def pegel(p):
            e = subprocess.run(["ffmpeg", "-i", p, "-af", "volumedetect", "-f", "null", "-"], capture_output=True, text=True).stderr
            return float(e.split("mean_volume: ")[1].split(" ")[0])
        a, b = os.path.join(self.r, "a.mp3"), os.path.join(self.r, "b.mp3")
        P.mp3_ffmpeg(q, a, "128k"); P.mp3_ffmpeg(q, b, "128k", 7.2)
        self.assertAlmostEqual(pegel(b) - pegel(a), 7.2, delta=0.3)
        pl = P.Plan()
        pl.mp3("x", q, "h", a, "128k"); pl.mp3("y", q, "h", b, "128k", 7.2)
        self.assertEqual(pl.dateien["x"]["quelle_hash"], P.manifest.hash_obj(["h", "128k"]))   # sonst liefert 710 alles neu
        self.assertNotEqual(pl.dateien["x"]["quelle_hash"], pl.dateien["y"]["quelle_hash"])

    # ------------------------------------------------------------ Werk
    def werk(self, w="w", produkte=PRODUKTE, mandant="somnio", g700="auto", motor=None):
        d = os.path.join(self.r, w)
        dump({"book_slug": w, "quelle": "gutenberg", "gutenberg_id": 1, "quellsprache": "en", "fassung": "original",
              "mandant": mandant, "produkte": produkte, "rechte": RECHTE, "titel_original": "The Tale",
              "fassungen": [{"sprache": "de", "titel": "Die Geschichte", "titel_quelle": "110"}],
              **({"audio_motor": motor} if motor else {})},
             os.path.join(d, "book.json"))
        content = {"c001_00001_h": {"type": "h", "en": "Chapter One", "de": "Kapitel eins"},
                   "c001_00002_s": {"type": "s", "en": "One dollar.", "de": "Ein Dollar."},
                   "c001_00003_s": {"type": "s", "en": "That was all.", "de": "Das war alles."}}
        meta = {"title": "The Tale", "author": "O. Henry", "chapters": {"c001": "One"}}
        dump({"meta": meta, "content": content}, config.work_path(w, "330_rueckuebersetzung"))
        c340 = {t: dict(e, align_de=[{"i": 0, "en_span": [0, 3], "de": "Ein", "de_span": [0, 3], "source": "direct"}])
                for t, e in content.items()}
        dump({"meta": meta, "content": c340}, config.work_path(w, "340_wortalignment"))
        dump({"meta": meta, "content": content,
              "production": {"pause_after_ms": {t: {"de": 400, "en": 300} for t in content}}},
             config.work_path(w, "400_regie"))
        dump({"je_ziel": {"de": {"tags": {"c001_00002_s": [{"i": 0, "t": [0.1, 0.4], "tz": [[0.0, 0.3]]}]}}}},
             config.work_path(w, "535_wortbruecke"))
        m = manifest.Manifest(w, "520_pruefung_de", stage="520")
        for t in content:
            p = os.path.join(d, "fassungen", "de", "audio_final", f"{t}.wav")
            os.makedirs(os.path.dirname(p), exist_ok=True)
            open(p, "wb").write(b"RIFF" + t.encode())
            m.setzen(f"hoerbuch/{t}", "e", datei=p)
        m.speichern()
        dump({"tags": {t: [{"i": 0, "t0": 0.0, "t1": 0.2}] for t in content}}, config.work_path(w, "530_wortzeiten_de"))
        dump({"blurb": {"koeder": [{"en": "A.", "de": "A."}], "einordnung": [], "autor": []}, "vermerke": {}},
             config.work_path(w, "600_klappentext"))
        for lg, var in (("en", ""), ("de", "_audio")):
            p = os.path.join(d, "fassungen", lg, "output", f"cover_final_{lg}{var}.jpg")
            os.makedirs(os.path.dirname(p), exist_ok=True)
            open(p, "wb").write(b"\xff\xd8" + lg.encode())
            dump({"saetze": [lg]}, os.path.join(d, "fassungen", lg, "blurb", "text", "blurb.json"))
            os.makedirs(os.path.join(d, "fassungen", lg, "blurb", "audio"), exist_ok=True)
            open(os.path.join(d, "fassungen", lg, "blurb", "audio", "k1.mp3"), "wb").write(b"T" + lg.encode())
        prod = {}
        for p in produkte:
            for k in p["kanaele"]:
                sc = s700_guard.scope_name(bestellung_norm(p), k)
                prod[sc] = {"sprache": p["sprache"], "inhalt": p["inhalt"], "stufe": p.get("stufe"), "kanal": k,
                            "zurueckgehalten": None}
                S.ergebnis(w, "700", g700, scope=sc, wer="test")
        dump({"produkte": prod}, s700_guard.pfad(w))
        return d

    def lauf(self, w="w", **kw):
        kw.setdefault("ziel", P.Lokal(self.pub))
        with contextlib.redirect_stdout(io.StringIO()):
            return {g.scope: g for g in P.run(w, wer="test", **kw)}

    def pub_json(self, rel):
        return json.load(open(os.path.join(self.pub, *rel.split("/")), encoding="utf-8"))

    # ------------------------------------------------------------ Tests
    def test_erstlauf_mensch_dann_freigeben(self):
        self.werk()
        gs = self.lauf()
        self.assertEqual(set(gs), {"en:taella", "de:taella"})
        for g in gs.values():
            self.assertEqual(g.ergebnis["ergebnis"], "mensch", g.bericht())
            self.assertIn("Erstes Freischalten", " ".join(g.ergebnis["gruende"]))
        self.assertFalse(os.path.exists(os.path.join(self.pub, "demo", "katalog.json")))
        en = self.pub_json("demo/w/manifest_en.json")
        de = self.pub_json("demo/w/manifest_de.json")
        self.assertEqual(en["schema"], 2)
        self.assertEqual(P.schema_pruefen(en), [])
        self.assertEqual(en["sprachen"], ["en", "de"])
        n = next(x for x in en["saetze"] if x["tag_id"] == "c001_00002_s")
        self.assertEqual(n["align_de"][0]["t"], [0.1, 0.4])
        self.assertEqual(n["align"], n["align_de"])
        self.assertEqual(n["align_de"][0]["de_span"], [0, 3])
        self.assertTrue(all(x["audio_path"] == "" for x in en["saetze"]))
        self.assertEqual(de["audio_count"], 3)
        self.assertTrue(de["audio_vollstaendig"])
        self.assertEqual(de["titel"], "Die Geschichte")
        self.assertEqual(next(x for x in de["saetze"] if x["tag_id"] == "c001_00002_s")["pause_after_ms"], 400)
        self.assertTrue(open(os.path.join(self.pub, "demo", "w", "audio", "de", "c001_00002_s.mp3"), "rb")
                        .read().startswith(b"MP3128k"))
        for f in ("cover_en.jpg", "cover_de.jpg", "blurb.json", "wordtimes_de.json", "teaser/de/audio/k1.mp3",
                  "teaser/en/text/blurb.json"):
            self.assertTrue(os.path.exists(os.path.join(self.pub, "demo", "w", *f.split("/"))), f)
        self.assertEqual(self.pub_json("demo/w/wordtimes_de.json")["tags"]["c001_00002_s"], [0.0])
        self.assertEqual(S.zustand("w", "710", scope="de:taella"), "mensch")
        gs = self.lauf(freigeben=True)
        self.assertEqual({g.ergebnis["ergebnis"] for g in gs.values()}, {"auto"})
        kat = self.pub_json("demo/katalog.json")
        e = kat["werke"][0]
        self.assertEqual((e["werk_id"], e["sprachen"], e["status"]), ("autor_w", ["en", "de"], "sichtbar"))
        self.assertEqual(e["audio_vorhanden"], {"en": False, "de": True})
        self.assertEqual(S.zustand("w", "710"), "frei")
        exp = json.load(open(P.pfad("w"), encoding="utf-8"))
        ze = exp["ziele"][P.Lokal(self.pub).kennung()]
        self.assertIn("audio/de/c001_00002_s.mp3", ze["scopes"]["de:taella"]["dateien"])
        self.assertIn("blurb.json", ze["scopes"][P.WERK]["dateien"])

    def test_nur_geaendertes_und_verwaistes(self):
        d = self.werk()
        self.lauf(freigeben=True)
        Z = P.Lokal(self.pub)
        self.lauf(ziel=Z)
        self.assertEqual((Z.hochgeladen, Z.geloescht), (0, 0))
        p = os.path.join(d, "fassungen", "de", "audio_final", "c001_00003_s.wav")
        open(p, "wb").write(b"RIFF neu")
        m = manifest.Manifest("w", "520_pruefung_de")
        m.setzen("hoerbuch/c001_00003_s", "e2", datei=p)
        m.speichern()
        os.remove(os.path.join(d, "fassungen", "de", "blurb", "audio", "k1.mp3"))
        Z = P.Lokal(self.pub)
        gs = self.lauf(ziel=Z)
        self.assertEqual(Z.geloescht, 1)
        self.assertEqual(Z.hochgeladen, 1)          # nur die MP3 (Manifest unveraendert)
        self.assertFalse(os.path.exists(os.path.join(self.pub, "demo", "w", "teaser", "de", "audio", "k1.mp3")))
        self.assertEqual(gs["de:taella"].ergebnis["ergebnis"], "auto")
        # Ziel von aussen veraendert -> wieder hochgeladen
        q = os.path.join(self.pub, "demo", "w", "cover_en.jpg")
        open(q, "wb").write(b"kaputt")
        Z = P.Lokal(self.pub)
        self.lauf(ziel=Z)
        self.assertEqual(Z.hochgeladen, 1)
        self.assertEqual(open(q, "rb").read(), b"\xff\xd8en")

    def test_gate_700_nicht_frei(self):
        self.werk(g700="stopp")
        gs = self.lauf()
        self.assertEqual(gs["en:taella"].ergebnis["ergebnis"], "stopp")
        self.assertEqual(gs["en:taella"].ergebnis["ruecksprung"], "700")
        self.assertFalse(os.path.exists(os.path.join(self.pub, "demo", "w")))

    def test_zurueckgehalten_rest_wird_geliefert(self):
        self.werk()
        S.entfaellt("w", "700", "zurueckgehalten", scope="de:hoerbuch-basic:taella")
        g = json.load(open(s700_guard.pfad("w"), encoding="utf-8"))
        g["produkte"]["de:hoerbuch-basic:taella"]["zurueckgehalten"] = {"wer": "CK"}
        dump(g, s700_guard.pfad("w"))
        gs = self.lauf(freigeben=True)
        self.assertEqual(gs["en:taella"].ergebnis["ergebnis"], "auto", gs["en:taella"].bericht())
        self.assertEqual(gs["de:taella"].ergebnis["ergebnis"], "entfaellt")         # 12.12.2026: Hinweis, kein Stopp
        self.assertEqual(S.wirksam("w", "710", "de:taella")["stand"], "zurueckgehalten")
        self.assertEqual(S.zustand("w", "710"), "frei")
        self.assertEqual(self.pub_json("demo/katalog.json")["werke"][0]["sprachen"], ["en"])

    def test_teilstopp_blockiert_nur_seine_sprache(self):
        """12.12.2026: en liefert, de steht in 700; schon veroeffentlichtes de bleibt im Katalog."""
        self.werk()
        self.lauf(freigeben=True)
        for z, erg in (("stopp", "stopp"), ("mensch", "wartet")):
            S.ergebnis("w", "700", z, scope="de:hoerbuch-basic:taella", wer="test")
            gs = self.lauf()
            self.assertEqual(gs["en:taella"].ergebnis["ergebnis"], "auto", gs["en:taella"].bericht())
            self.assertEqual(gs["de:taella"].ergebnis["ergebnis"], erg)
            k = self.pub_json("demo/katalog.json")["werke"][0]
            self.assertEqual((k["sprachen"], k["audio_vorhanden"]), (["en", "de"], {"en": False, "de": True}))
            self.assertEqual(self.pub_json("demo/w/blurb.json")["sprachen"], ["en", "de"])

    def test_audio_luecke_stopp_520(self):
        self.werk()
        m = manifest.Manifest("w", "520_pruefung_de")
        m.entfernen("hoerbuch/c001_00003_s")
        m.speichern()
        gs = self.lauf()
        g = gs["de:taella"]
        self.assertEqual(g.ergebnis["ergebnis"], "stopp")
        self.assertEqual(g.ergebnis["ruecksprung"], "520")
        self.assertEqual(gs["en:taella"].ergebnis["ergebnis"], "mensch")

    def test_wortzeiten_luecke_stopp_530(self):
        self.werk()
        dump({"tags": {"c001_00002_s": [{"i": 0, "t0": 0.0}]}}, config.work_path("w", "530_wortzeiten_de"))
        g = self.lauf()["de:taella"]
        self.assertEqual((g.ergebnis["ergebnis"], g.ergebnis["ruecksprung"]), ("stopp", "530"))

    def test_privat(self):
        self.werk(mandant="user:u1")
        gs = self.lauf()
        self.assertEqual({g.ergebnis["ergebnis"] for g in gs.values()}, {"auto"})
        self.assertTrue(os.path.exists(os.path.join(self.pub, "privat", "u1", "w", "manifest_de.json")))
        self.assertEqual(self.pub_json("privat/u1/katalog.json")["werke"][0]["werk_id"], "w")
        self.assertFalse(os.path.exists(os.path.join(self.pub, "demo", "katalog.json")))

    def test_verlag_mensch_bei_aenderung(self):
        d = self.werk(mandant="verlag:v1")
        gs = self.lauf(freigeben=True)
        self.assertEqual({g.ergebnis["ergebnis"] for g in gs.values()}, {"auto"})
        gs = self.lauf()
        self.assertEqual({g.ergebnis["ergebnis"] for g in gs.values()}, {"auto"})
        open(os.path.join(d, "fassungen", "en", "output", "cover_final_en.jpg"), "wb").write(b"\xff\xd8neu")
        gs = self.lauf()
        self.assertEqual(gs["en:taella"].ergebnis["ergebnis"], "mensch")
        self.assertEqual(gs["de:taella"].ergebnis["ergebnis"], "auto")

    def test_zurueckziehen(self):
        self.werk()
        self.lauf(freigeben=True)
        with self.assertRaises(ValueError):
            self.lauf(zurueckziehen=True)
        gs = self.lauf(zurueckziehen=True, grund="Rechte pruefen")
        self.assertEqual({g.ergebnis["ergebnis"] for g in gs.values()}, {"auto"})
        self.assertEqual(self.pub_json("demo/katalog.json")["werke"], [])
        self.assertIn("zurueckgezogen", " ".join(gs["en:taella"].ergebnis["hinweise"]))
        self.lauf(freigeben=True)
        self.assertEqual(len(self.pub_json("demo/katalog.json")["werke"]), 1)

    def test_katalog_generation(self):
        self.werk()

        class Konflikt(P.Lokal):
            n = 0

            def katalog_schreiben(s, rel, obj, gen):
                s.n += 1
                if s.n <= s.grenze:
                    raise P.KatalogKonflikt(rel)
                return super().katalog_schreiben(rel, obj, gen)
        Z = Konflikt(self.pub)
        Z.grenze = 1
        gs = self.lauf(ziel=Z, freigeben=True)
        self.assertEqual(gs["en:taella"].ergebnis["ergebnis"], "auto")
        Z = Konflikt(self.pub)
        Z.grenze = 5
        gs = self.lauf(ziel=Z)
        self.assertEqual(gs["en:taella"].ergebnis["ergebnis"], "stopp")
        self.assertIn("Generation", " ".join(gs["en:taella"].ergebnis["gruende"]))
        # Lokal: fremde Aenderung seit dem Lesen -> Konflikt
        Z = P.Lokal(self.pub)
        kat, gen = Z.katalog_lesen("demo/katalog.json")
        with self.assertRaises(P.KatalogKonflikt):
            Z.katalog_schreiben("demo/katalog.json", kat, gen + 1)

    def test_md5_abweichung_und_uploadfehler(self):
        self.werk()

        class Kaputt(P.Lokal):
            def hochladen(s, quelle, rel, ctype=None):
                if rel.endswith("cover_de.jpg"):
                    return s.schreiben(b"falsch", rel)
                return super().hochladen(quelle, rel, ctype)
        g = self.lauf(ziel=Kaputt(self.pub))["de:taella"]
        self.assertEqual(g.ergebnis["ergebnis"], "stopp")
        self.assertIn("cover_de.jpg", " ".join(g.ergebnis["gruende"]))

        class Fehler(P.Lokal):
            n = 0

            def hochladen(s, quelle, rel, ctype=None):
                if rel.endswith("cover_en.jpg"):
                    s.n += 1
                    if s.n == 1:
                        raise OSError("Netz")      # 1x neu -> ok
                return super().hochladen(quelle, rel, ctype)
        shutil.rmtree(os.path.join(self.pub, "demo"))
        os.remove(P.pfad("w"))
        Z = Fehler(self.pub)
        g = self.lauf(ziel=Z)["en:taella"]
        self.assertEqual(Z.n, 2)
        self.assertNotIn("upload", [p["name"] for p in g.fehler()])

    def test_altcheckpoint(self):
        self.werk()
        dump({"x": 1}, config.work_path("w", "710_cloud_export_de"))
        self.lauf()
        self.assertTrue(os.path.exists(config.work_path("w", "710_cloud_export_de_alt")))

    # ------------------------------------------------------------ AP 710b: EPUB
    def epub_620(self, w="w", lg="en", var="text"):
        name = f"{w}_{lg}{'_audio' if var == 'audio' else ''}.epub"
        p = os.path.join(self.r, w, "fassungen", lg, "output", name)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        open(p, "wb").write(b"PK" + name.encode())
        m = json.load(open(config.work_path(w, "620_epub"), encoding="utf-8")) \
            if os.path.exists(config.work_path(w, "620_epub")) else {"schema": 1, "varianten": {}}
        m["varianten"][f"{lg}:{var}"] = {"datei": os.path.relpath(p, os.path.join(self.r, w)), "sprache": lg,
                                         "variante": var, "ausgabe_hash": manifest.hash_datei(p)}
        dump(m, config.work_path(w, "620_epub"))
        return p

    def test_epub_download_und_katalogfeld(self):
        self.werk(produkte=PRODUKTE + [{"sprache": "en", "inhalt": "text", "kanaele": ["epub"]}])
        p = self.epub_620()
        gs = self.lauf()
        g = gs["en:epub"]
        self.assertEqual(g.ergebnis["ergebnis"], "auto", g.bericht())
        self.assertIn("noch) nicht im Katalog", " ".join(g.ergebnis["hinweise"]))
        z = os.path.join(self.pub, "demo", "w", "download", "w_en.epub")
        self.assertEqual(open(z, "rb").read(), open(p, "rb").read())
        self.assertEqual(S.zustand("w", "710", scope="en:epub"), "frei")
        gs = self.lauf(freigeben=True)
        self.assertEqual(gs["en:epub"].ergebnis["ergebnis"], "auto", gs["en:epub"].bericht())
        e = self.pub_json("demo/katalog.json")["werke"][0]
        self.assertEqual(e["downloads"], {"en": {"text": "download/w_en.epub"}})
        exp = json.load(open(P.pfad("w"), encoding="utf-8"))
        sc = exp["ziele"][P.Lokal(self.pub).kennung()]["scopes"]["en:epub"]
        self.assertEqual(sc["downloads"], {"text": "download/w_en.epub"})
        # nur Kanal epub: Katalogfeld bleibt, ePub geaendert ohne 620 -> Stopp
        gs = self.lauf(kanaele=["epub"])
        self.assertEqual(set(gs), {"en:epub"})
        self.assertEqual(self.pub_json("demo/katalog.json")["werke"][0]["downloads"], {"en": {"text": "download/w_en.epub"}})
        open(p, "ab").write(b"x")
        g = self.lauf(kanaele=["epub"])["en:epub"]
        self.assertEqual(g.ergebnis["ergebnis"], "stopp")
        self.assertIn("veraendert", " ".join(g.ergebnis["gruende"]))

    def test_epub_fehlt_im_manifest_stopp_620(self):
        self.werk(produkte=PRODUKTE + [{"sprache": "de", "inhalt": "hoerbuch", "stufe": "basic", "kanaele": ["epub"]}])
        g = self.lauf()["de:epub"]
        self.assertEqual(g.ergebnis["ergebnis"], "stopp")
        self.assertIn("620", json.dumps(g.ergebnis, ensure_ascii=False))

    # ------------------------------------------------------------ AP 710b: Extern
    def extern_vorstufen(self, w="w", lg="de"):
        from pipeline import s615_cover_final as s615
        d = os.path.join(self.r, w)
        kap = []
        for i, k in enumerate(("anfang", "c001", "ende")):
            p = os.path.join(d, "fassungen", lg, "hoerbuch", "extern", f"{i:02d}_{k}.mp3")
            os.makedirs(os.path.dirname(p), exist_ok=True)
            open(p, "wb").write(b"ID3" + k.encode())
            kap.append({"kapitel": k, "nr": i, "titel": k, "datei": os.path.relpath(p, d).replace(os.sep, "/"),
                        "datei_hash": manifest.hash_datei(p), "dauer": 60.0})
        m4 = os.path.join(d, "fassungen", lg, "hoerbuch", "extern", f"{w}_{lg}.m4b")
        open(m4, "wb").write(b"M4B")
        dump({"profile": {"extern": {"werte": {"bitrate": "192k"}, "kapitel": kap,
                                     "m4b": {"datei": os.path.relpath(m4, d), "eingang_hash": "h"}}}},
             config.work_path(w, f"650_hoerbuch_{lg}"))
        c = s615.ausgabe_pfad(w, lg, "quadrat")
        os.makedirs(os.path.dirname(c), exist_ok=True)
        open(c, "wb").write(b"\xff\xd8Q")
        from pipeline import s615_cover_final as s615_
        alt_autor = s615_.autor
        s615_.autor = lambda *a, **k: "O. Henry"
        self.addCleanup(setattr, s615_, "autor", alt_autor)
        S.ergebnis(w, "650", "auto", scope=lg, wer="test")
        S.ergebnis(w, "615", "auto", scope=f"{lg}:quadrat", wer="test")
        return kap

    def test_extern_paket_mensch_dann_hochgeladen(self):
        from pipeline import s410_casting
        self.werk(produkte=PRODUKTE + [{"sprache": "de", "inhalt": "hoerbuch", "stufe": "basic", "kanaele": ["extern"]}])
        kap = self.extern_vorstufen()
        alt = s410_casting.stimme
        s410_casting.stimme = lambda w, lg, *a, **k: "margaret"
        try:
            g = self.lauf()["de:extern"]
            self.assertEqual(g.ergebnis["ergebnis"], "mensch", g.bericht())
            self.assertIn("Paket bereit", " ".join(g.ergebnis["gruende"]))
            pk = os.path.join(self.r, "w", "fassungen", "de", "extern_paket")
            for f in ("kapitel/00_anfang.mp3", "kapitel/01_c001.mp3", "kapitel/02_ende.mp3", "w_de.m4b", "cover.jpg",
                      "metadaten.json"):
                self.assertTrue(os.path.exists(os.path.join(pk, *f.split("/"))), f)
            m = json.load(open(os.path.join(pk, "metadaten.json"), encoding="utf-8"))
            self.assertEqual((m["titel"], m["sprache"], m["isbn"], m["sprecher"]),
                             ("Die Geschichte", "de", "", "margaret (KI-Stimme)"))
            self.assertEqual(len(m["kapitel"]), 3)
            self.assertTrue(m["plattformen"]["acx"]["zulaessig"])
            self.assertEqual(S.zustand("w", "710", scope="de:extern"), "mensch")
            gs = self.lauf(extern_hochgeladen=["de"])
            self.assertEqual(gs["de:extern"].ergebnis["ergebnis"], "auto", gs["de:extern"].bericht())
            # Kapitel neu gebaut (650) -> Paket neu, wieder Mensch
            p = os.path.join(self.r, "w", *kap[1]["datei"].split("/"))
            open(p, "wb").write(b"ID3neu")
            d650 = json.load(open(config.work_path("w", "650_hoerbuch_de"), encoding="utf-8"))
            d650["profile"]["extern"]["kapitel"][1]["datei_hash"] = manifest.hash_datei(p)
            dump(d650, config.work_path("w", "650_hoerbuch_de"))
            g = self.lauf()["de:extern"]
            self.assertEqual(g.ergebnis["ergebnis"], "mensch")
            self.assertEqual(open(os.path.join(pk, "kapitel", "01_c001.mp3"), "rb").read(), b"ID3neu")
            # Kapitel veraendert ohne 650 -> Stopp
            open(p, "ab").write(b"x")
            g = self.lauf()["de:extern"]
            self.assertEqual(g.ergebnis["ergebnis"], "stopp")
            self.assertIn("650", json.dumps(g.ergebnis, ensure_ascii=False))
        finally:
            s410_casting.stimme = alt

    def test_monitor_710(self):
        from cockpit import werk_api as W
        from pipeline import s080_mandant, s410_casting
        self.werk(produkte=PRODUKTE + [{"sprache": "de", "inhalt": "hoerbuch", "stufe": "basic", "kanaele": ["extern"]}])
        self.extern_vorstufen()
        alt = s410_casting.stimme
        s410_casting.stimme = lambda w, lg, *a, **k: "margaret"
        try:
            self.lauf()
        finally:
            s410_casting.stimme = alt
        d = W._m710_daten("w")
        k = {x["scope"]: x for x in d["kanaele"]}
        self.assertEqual(k["de:extern"]["zustand"], "mensch")
        self.assertEqual(d["extern"]["de"]["meta"]["sprecher"], "margaret (KI-Stimme)")
        self.assertTrue(d["ziele"])
        self.assertEqual({z["art"] for z in d["lieferung"]} >= {P.standardziel()}, True)
        a = W._m710_argv("w", {"freigeben": True, "extern_hochgeladen": ["de"]}, "CK")
        self.assertEqual(a[-2:], ["--freigeben", "--extern-hochgeladen=de"])
        self.assertEqual(W._m710_argv("w", {"trocken": True, "kanal": ["taella"]}, "CK")[-2:], ["--kanal=taella", "--dry"])
        alt_r = s080_mandant.rolle
        try:
            s080_mandant.rolle = lambda w, *x: "admin" if w == "CK" else "kurator"
            self.assertIn("--zurueckziehen", W._m710_argv("w", {"zurueckziehen": True, "grund": "Rechte"}, "CK"))
            with self.assertRaises(PermissionError):
                W._m710_argv("w", {"zurueckziehen": True, "grund": "Rechte"}, "kurt")
        finally:
            s080_mandant.rolle = alt_r
        for e in ({"zurueckziehen": True}, {"extern_hochgeladen": ["fr"]}, {"ziel": "ftp"}, {"bitrate": "viel"},
                  {"trocken": True, "freigeben": True}):
            with self.assertRaises((ValueError, PermissionError)):
                W._m710_argv("w", e, "CK")

    def test_lokal_katalog_kurz_gesperrt(self):
        """Windows sperrt die Zieldatei kurz (Mockup liest) -> neu versuchen statt Stopp (13.12.2026)."""
        Z, echt, n = P.Lokal(self.r), os.replace, []

        def gesperrt(a, b):
            n.append(1)
            if len(n) < 3:
                raise PermissionError(5, "Zugriff verweigert")
            return echt(a, b)
        os.replace = gesperrt
        try:
            Z._ersetzen("demo/katalog.json", lambda t: open(t, "w").close())
        finally:
            os.replace = echt
        self.assertEqual(len(n), 3)
        self.assertEqual(os.listdir(os.path.join(self.r, "demo")), ["katalog.json"])

        def immer(a, b):
            raise PermissionError(5, "Zugriff verweigert")

        def neu(t):
            with open(t, "w") as f:
                f.write("neu")
        os.replace = immer                                   # Mockup haelt die Datei dauerhaft offen -> ueberschreiben
        try:
            Z._ersetzen("demo/katalog.json", neu)
        finally:
            os.replace = echt
        with open(os.path.join(self.r, "demo", "katalog.json")) as f:
            self.assertEqual(f.read(), "neu")
        self.assertEqual(os.listdir(os.path.join(self.r, "demo")), ["katalog.json"])

    def test_monitor_lieferung(self):
        """Kopf 710: je Ziel ein klarer Stand; die Cloud als Zusatzziel zaehlt mit (CK 13.12.2026)."""
        from cockpit import werk_api as W

        class B:
            sprachen = ["en"]
            def hat(self, sprache=None, kanal=None):
                return kanal in ("taella", "extern")

        def z(art, **k):
            return {"art": art, "sichtbar": k.pop("sichtbar", True),
                    "scopes": {"en:taella": {"ergebnis": "auto", "ausgabe_hash": "a", "zeit": "2026-12-13T00:04:31+01:00",
                                             "inhalte": ["text"], **k}}}
        alt = config.AUSLIEFERUNG_ZUSATZ
        config.AUSLIEFERUNG_ZUSATZ = ["gcs"]
        try:
            def st(gcs, lokal=None, weg=None, teile=None):
                exp = {"ziele": {"l": lokal or z("lokal"), **({"g": gcs} if gcs else {})}}
                r = W._m710_lieferung(B(), exp, teile or {}, "lokal", weg)
                self.assertEqual([x["name"] for x in r], ["Mockup", "Cloud / App"])
                return [x["stand"] for x in r]
            self.assertEqual(st(z("gcs")), ["ok", "ok"])
            self.assertEqual(st(None), ["ok", "fehlt"])
            self.assertEqual(st(z("gcs", sichtbar=False)), ["ok", "unsichtbar"])
            self.assertEqual(st(z("gcs", ergebnis="stopp")), ["ok", "unvollstaendig"])
            self.assertEqual(st(z("gcs", ausgabe_hash="b")), ["ok", "abweichend"])
            self.assertEqual(st(z("gcs"), weg={"wer": "CK"}), ["zurueckgezogen"] * 2)
        finally:
            config.AUSLIEFERUNG_ZUSATZ = alt

    def test_extern_premium_gemini_regel(self):
        from pipeline import s410_casting
        self.werk(produkte=PRODUKTE + [{"sprache": "de", "inhalt": "hoerbuch", "stufe": "premium",
                                        "kanaele": ["extern"]}], motor="gemini")
        self.extern_vorstufen()
        alt = s410_casting.stimme
        s410_casting.stimme = lambda w, lg, *a, **k: "kore"
        alt_k = getattr(config, "GEMINI_AUDIO_KANAELE", None)
        try:
            g = self.lauf()["de:extern"]
            self.assertEqual(g.ergebnis["ergebnis"], "stopp")
            self.assertIn("gemini_regel", [p["name"] for p in g.fehler()])
            config.GEMINI_AUDIO_KANAELE = ("taella", "extern")
            g = self.lauf()["de:extern"]
            self.assertEqual(g.ergebnis["ergebnis"], "mensch", g.bericht())
            m = json.load(open(os.path.join(self.r, "w", "fassungen", "de", "extern_paket", "metadaten.json"),
                               encoding="utf-8"))
            self.assertTrue(m["gemini_audio"])
            self.assertTrue(m["plattformen"]["google_play"]["zulaessig"])
            self.assertFalse(m["plattformen"]["acx"]["zulaessig"])
            self.assertTrue(m["plattformen"]["spotify"].get("rueckfrage"))
        finally:
            s410_casting.stimme = alt
            if alt_k is None:
                config.__dict__.pop("GEMINI_AUDIO_KANAELE", None)
            else:
                config.GEMINI_AUDIO_KANAELE = alt_k

    def test_extern_premium_fish_ohne_gemini_regel(self):
        """Motor fish: Premium-Audio ist kein Gemini -> keine Gemini-Regel, alle Plattformen zulaessig."""
        from pipeline import s410_casting
        self.werk(produkte=PRODUKTE + [{"sprache": "de", "inhalt": "hoerbuch", "stufe": "premium",
                                        "kanaele": ["extern"]}])
        self.extern_vorstufen()
        alt = s410_casting.stimme
        s410_casting.stimme = lambda w, lg, *a, **k: "kore"
        try:
            g = self.lauf()["de:extern"]
            self.assertNotIn("gemini_regel", [p["name"] for p in g.fehler()], g.bericht())
            m = json.load(open(os.path.join(self.r, "w", "fassungen", "de", "extern_paket", "metadaten.json"),
                               encoding="utf-8"))
            self.assertFalse(m["gemini_audio"])
            self.assertTrue(m["plattformen"]["acx"]["zulaessig"])
        finally:
            s410_casting.stimme = alt

    def test_kanal_filter_und_unbekannt(self):
        self.werk(produkte=PRODUKTE + [{"sprache": "en", "inhalt": "text", "kanaele": ["epub"]}])
        self.epub_620()
        self.assertEqual(set(self.lauf(kanaele=["taella"])), {"en:taella", "de:taella"})
        with self.assertRaises(ValueError):
            self.lauf(kanaele=["spotify"])
        with self.assertRaises(ValueError):
            self.lauf(extern_hochgeladen=["de"])

    def test_dry_und_fremdes_ziel_ohne_status(self):
        self.werk()
        self.lauf(dry=True)
        self.assertFalse(os.path.exists(os.path.join(self.pub, "demo")))
        self.assertEqual(S.zustand("w", "710", scope="en:taella"), "offen")
        config.AUSLIEFERUNG_ZIEL = "gcs"
        self.lauf()                                   # Lokal ist nicht Standardziel -> kein Status
        self.assertEqual(S.zustand("w", "710", scope="en:taella"), "offen")
        self.assertTrue(os.path.exists(os.path.join(self.pub, "demo", "w", "manifest_en.json")))

    def test_gcs_adapter(self):
        class Blob:
            def __init__(s, b, n):
                s.b, s.name = b, n

            def upload_from_string(s, data, content_type=None, if_generation_match=None):
                alt = s.b.daten.get(s.name)
                if if_generation_match is not None and (alt[1] if alt else 0) != if_generation_match:
                    raise type("PreconditionFailed", (Exception,), {})()
                data = data.encode() if isinstance(data, str) else data
                s.b.daten[s.name] = (data, (alt[1] if alt else 0) + 1)

            def upload_from_filename(s, p, content_type=None):
                s.upload_from_string(open(p, "rb").read())

            def delete(s):
                if s.name not in s.b.daten:
                    raise type("NotFound", (Exception,), {})()
                del s.b.daten[s.name]

            def download_as_text(s):
                return s.b.daten[s.name][0].decode()

            @property
            def generation(s):
                return s.b.daten[s.name][1]

            @property
            def md5_hash(s):
                return base64.b64encode(hashlib.md5(s.b.daten[s.name][0]).digest()).decode()

            @property
            def size(s):
                return len(s.b.daten[s.name][0])

        class Bucket:
            name = "b"

            def __init__(s):
                s.daten = {}

            def blob(s, n):
                return Blob(s, n)

            def get_blob(s, n):
                return Blob(s, n) if n in s.daten else None

        class Client:
            def __init__(s):
                s.bk = Bucket()

            def bucket(s, n):
                return s.bk

            def list_blobs(s, bk, prefix=""):
                return [Blob(bk, n) for n in list(bk.daten) if n.startswith(prefix)]
        self.werk()
        Z = P.GCS("b", client=Client())
        gs = self.lauf(ziel=Z, freigeben=True)
        self.assertEqual(Z.kennung(), "gcs:b")
        self.assertIn("werke/autor_w/manifest_de.json", Z.b.daten)
        self.assertIn("werke/catalog.json", Z.b.daten)
        self.assertEqual(json.loads(Z.b.daten["werke/catalog.json"][0])["werke"][0]["pfad"], "werke/autor_w/")
        self.assertEqual(Z.inventar("werke/autor_w")["werke/autor_w/cover_en.jpg"],
                         (hashlib.md5(b"\xff\xd8en").hexdigest(), 4))
        with self.assertRaises(P.KatalogKonflikt):
            Z.katalog_schreiben("catalog.json", {}, 99)
        Z.loeschen("gibt/es/nicht")
        self.assertEqual(gs["de:taella"].ergebnis["ergebnis"], "auto")
        self.assertEqual(S.zustand("w", "710", scope="de:taella"), "offen")  # Standardziel lokal -> kein Status


def bestellung_norm(p):
    from pipeline import bestellung
    return bestellung.produkt_norm(p)


if __name__ == "__main__":
    unittest.main()
