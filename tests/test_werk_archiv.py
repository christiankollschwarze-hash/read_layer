"""Werk archivieren / wiederherstellen.  py -3.11 -m unittest tests.test_werk_archiv"""
import contextlib, io, json, os, sys, tempfile, time, unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from config import config
from pipeline import status as S
from pipeline import werk_archiv as A

REG = {"standard": "CK", "nutzer": {
    "CK": {"rolle": "admin"}, "kur": {"rolle": "kurator"},
    "vd": {"rolle": "verlag", "verlag": "vd", "mandanten": ["user:anna"]},
    "fremd": {"rolle": "verlag", "verlag": "fremd"}, "au": {"rolle": "autor"}}, "mandanten": {}}


def dump(obj, p):
    with open(p, "w", encoding="utf-8") as f:
        json.dump(obj, f)


class T(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        r = self.r = self.tmp.name
        self.alt = (config.BASE_DIR, config.AUTHORS_DIR, config.USERS_DIR, config.INDEX_PATH, config.ARCHIV_WERKE_DIR)
        config.BASE_DIR = r
        config.AUTHORS_DIR = os.path.join(r, "authors")
        config.USERS_DIR = os.path.join(r, "users")
        config.INDEX_PATH = os.path.join(r, "daten", "index.json")
        config.ARCHIV_WERKE_DIR = os.path.join(r, "archive", "werke")
        reg = os.path.join(r, "rollen.json")
        dump(REG, reg)
        os.environ["READLAYER_ROLLEN"] = reg
        os.environ.pop("READLAYER_NUTZER", None)
        self.werk("a-bid", "boothby-g")
        self.werk("zweites", "wells-h")
        self.werk("drittes", "wells-h")
        self.werk("u-mirror", "user:anna", mandant="user:anna")
        config._save_index({"books": {"a-bid": "boothby-g", "zweites": "wells-h", "drittes": "wells-h",
                                      "u-mirror": "user:anna"}, "authors": {"boothby-g": "Q1", "wells-h": "Q2"}})

    def tearDown(self):
        (config.BASE_DIR, config.AUTHORS_DIR, config.USERS_DIR, config.INDEX_PATH, config.ARCHIV_WERKE_DIR) = self.alt
        os.environ.pop("READLAYER_ROLLEN", None)
        self.tmp.cleanup()

    def werk(self, bid, a, mandant="somnio"):
        if a.startswith("user:"):
            d = os.path.join(self.r, "users", a[5:], "works", bid)
        else:
            d = os.path.join(self.r, "authors", a, "books", bid)
            os.makedirs(os.path.join(self.r, "authors", a), exist_ok=True)
            dump({"name_display": a}, os.path.join(self.r, "authors", a, "author.json"))
        os.makedirs(os.path.join(d, "work"))
        dump({"titel_original": bid, "quellsprache": "en", "mandant": mandant}, os.path.join(d, "book.json"))
        return d

    def stage(self, bid, s, z, teile=None):
        with S.aendern(bid) as d:
            d["stages"][s] = {**S._stage_leer(), "zustand": z, "teile": teile or {}}

    def still(self, f, *a, **kw):
        with contextlib.redirect_stdout(io.StringIO()):
            return f(*a, **kw)

    # ------------------------------------------------------------------
    def test_archivieren_und_zurueck_autor_ordner_mit(self):
        r = A.archivieren("a-bid", "Testwerk", "CK")
        e = r["eintrag"]
        self.assertTrue(e["ordner"].startswith("archive/werke/") and e["ordner"].endswith("_a-bid"))
        self.assertTrue(e["autor_ordner_mit"])
        self.assertFalse(os.path.exists(os.path.join(self.r, "authors", "boothby-g")))
        self.assertTrue(os.path.isfile(os.path.join(self.r, *e["ordner"].split("/"), "_autor", "boothby-g", "author.json")))
        idx = config._load_index()
        self.assertEqual(idx["books"]["a-bid"], "boothby-g")              # bleibt im Index
        self.assertEqual(idx["archiviert"]["a-bid"]["grund"], "Testwerk")
        self.assertEqual(config.book_dir("a-bid"), os.path.join(self.r, *e["ordner"].split("/")))
        self.assertEqual(S.laden("a-bid")["protokoll"][-1]["aktion"], "archiviert")
        self.assertTrue(os.listdir(os.path.join(config.ARCHIV_WERKE_DIR, "_index_sicherung")))
        A.wiederherstellen("a-bid", "doch behalten", "CK")
        self.assertTrue(os.path.isfile(os.path.join(self.r, "authors", "boothby-g", "books", "a-bid", "book.json")))
        self.assertTrue(os.path.isfile(os.path.join(self.r, "authors", "boothby-g", "author.json")))
        self.assertNotIn("archiviert", config._load_index())
        p = S.laden("a-bid")["protokoll"]
        self.assertEqual([x["aktion"] for x in p[-2:]], ["archiviert", "wiederhergestellt"])

    def test_autor_ordner_gesperrt(self):
        alt_rmdir, alt_sleep = os.rmdir, A.time.sleep
        def gesperrt(p):
            raise PermissionError(5, "Zugriff verweigert", p)
        os.rmdir, A.time.sleep = gesperrt, (lambda s: None)
        try:
            r = A.archivieren("a-bid", "x", "CK")
        finally:
            os.rmdir, A.time.sleep = alt_rmdir, alt_sleep
        self.assertFalse(r["eintrag"]["autor_ordner_mit"])
        self.assertTrue(any("blieb liegen" in h for h in r["hinweise"]))
        self.assertTrue(os.path.isfile(os.path.join(self.r, "authors", "boothby-g", "author.json")))
        self.assertIn("archiviert", config._load_index())
        A.wiederherstellen("a-bid", "zurueck", "CK")
        self.assertTrue(os.path.isfile(os.path.join(self.r, "authors", "boothby-g", "books", "a-bid", "book.json")))

    def test_autor_bleibt_bei_weiteren_werken(self):
        e = A.archivieren("zweites", "weg", "CK")["eintrag"]
        self.assertFalse(e["autor_ordner_mit"])
        self.assertTrue(os.path.isdir(os.path.join(self.r, "authors", "wells-h", "books", "drittes")))

    def test_nutzerwerk(self):
        e = A.archivieren("u-mirror", "Smoke", "CK")["eintrag"]
        self.assertEqual(e["herkunft"], "users/anna/works/u-mirror")
        self.assertTrue(os.path.isdir(os.path.join(self.r, "users", "anna")))
        A.wiederherstellen("u-mirror", "zurueck", "CK")
        self.assertTrue(os.path.isdir(os.path.join(self.r, "users", "anna", "works", "u-mirror")))

    def test_grund_pflicht(self):
        with self.assertRaises(ValueError):
            A.archivieren("a-bid", "  ", "CK")

    def test_stage_laeuft_stopp(self):
        self.stage("a-bid", "500", "frei", {"de": {"zustand": "laeuft"}})
        with self.assertRaises(A.Stopp) as c:
            A.archivieren("a-bid", "x", "CK")
        self.assertIn("500", str(c.exception))
        self.assertTrue(os.path.isdir(os.path.join(self.r, "authors", "boothby-g", "books", "a-bid")))

    def test_kosten_in_arbeit_stopp(self):
        with open(os.path.join(self.r, "authors", "boothby-g", "books", "a-bid", "work", "kosten.jsonl"), "w") as f:
            f.write("{}\n")
        with self.assertRaises(A.Stopp) as c:
            A.archivieren("a-bid", "x", "CK")
        self.assertIn("Kosten", str(c.exception))
        alt = time.time() - 3600
        os.utime(os.path.join(self.r, "authors", "boothby-g", "books", "a-bid", "work", "kosten.jsonl"), (alt, alt))
        A.archivieren("a-bid", "x", "CK")

    def test_cockpit_lauf_stopp(self):
        with self.assertRaises(A.Stopp):
            A.archivieren("a-bid", "x", "CK", extra_laufend=["Cockpit-Lauf laeuft: run.py"])

    def test_ausgeliefert_zweite_bestaetigung(self):
        self.stage("a-bid", "710", "frei")
        p = A.pruefen("a-bid", "CK")
        self.assertTrue(p["ausgeliefert"] and p["katalog_offen"] and p["hinweise"])
        with self.assertRaises(A.Bestaetigung):
            A.archivieren("a-bid", "x", "CK")
        e = A.archivieren("a-bid", "x", "CK", ausgeliefert_ok=True)["eintrag"]
        self.assertTrue(e["katalog_offen"])

    def test_zurueckgezogen_kein_katalog_offen(self):
        self.stage("a-bid", "710", "frei")
        dump({"zurueckgezogen": {"wer": "CK"}}, os.path.join(
            self.r, "authors", "boothby-g", "books", "a-bid", "work", "710_entscheidungen.json"))
        p = A.pruefen("a-bid", "CK")
        self.assertTrue(p["ausgeliefert"])
        self.assertFalse(p["katalog_offen"])

    def test_rechte(self):
        self.assertTrue(A.pruefen("a-bid", "kur")["recht"])
        self.assertFalse(A.pruefen("a-bid", "au")["recht"])
        self.assertFalse(A.pruefen("a-bid", "fremd")["recht"])            # fremdes Werk
        self.assertTrue(A.pruefen("u-mirror", "vd")["recht"])            # eigenes (mandanten user:anna)
        self.stage("u-mirror", "710", "frei")
        self.assertFalse(A.pruefen("u-mirror", "vd")["recht"])           # ausgeliefert -> nur admin/kurator
        with self.assertRaises(A.Stopp):
            A.archivieren("u-mirror", "x", "vd", ausgeliefert_ok=True)

    def test_wiederherstellen_slug_vergeben(self):
        A.archivieren("zweites", "weg", "CK")
        os.makedirs(os.path.join(self.r, "authors", "wells-h", "books", "zweites"))   # inzwischen neu angelegt
        with self.assertRaises(A.Stopp):
            A.wiederherstellen("zweites", "x", "CK")
        os.rmdir(os.path.join(self.r, "authors", "wells-h", "books", "zweites"))
        idx = config._load_index()
        idx["books"]["zweites"] = "user:bob"                                         # Slug anders vergeben
        config._save_index(idx)
        with self.assertRaises(A.Stopp):
            A.wiederherstellen("zweites", "x", "CK")

    def test_neuanlage_nie_ins_archiv(self):
        """12.12.2026: archivierte ID neu anlegen -> neuer Ordner; Archiv bleibt byte-gleich und wiederherstellbar."""
        from tools import s100_anlegen as N
        import run
        e = A.archivieren("a-bid", "Neuaufbau", "CK")["eintrag"]
        arch = os.path.join(self.r, *e["ordner"].split("/"))
        def stand():
            return {os.path.relpath(os.path.join(o, f), arch): open(os.path.join(o, f), "rb").read()
                    for o, _d, fs in os.walk(arch) for f in fs}
        vor = stand()
        self.assertEqual(self.still(run.run_pipeline, "a-bid", wer="CK"), 2)        # Kette/Stage 100 am Archiv gesperrt
        with self.assertRaises(ValueError):
            N.run("a-bid", "CK")
        q = os.path.join(self.r, "q.txt")
        with open(q, "w", encoding="utf-8") as f:
            f.write("One sentence follows another. " * 300)
        self.still(N.neu_anlegen_txt, q, "A Bid", "Guy Boothby", "en", 1905, slug="a-bid", wer="CK")
        idx = config._load_index()
        alt = f"a-bid-alt-{e['datum'][:10]}"
        self.assertEqual(set(idx["archiviert"]), {alt})
        self.assertNotIn("archive", os.path.relpath(config.book_dir("a-bid"), self.r))
        self.assertTrue(os.path.isfile(os.path.join(config.work_dir("a-bid"), "status.json")))
        self.assertEqual(config.book_dir(alt), arch)
        self.assertEqual(stand(), vor)
        with self.assertRaises(ValueError):                                          # nicht archiviert -> wie bisher
            self.still(N.neu_anlegen_txt, q, "A Bid", "Guy Boothby", "en", 1905, slug="a-bid", wer="CK")
        r = self.still(A.wiederherstellen, alt, "Vergleich", "CK")                   # beide Staende nebeneinander
        self.assertTrue(os.path.isfile(os.path.join(self.r, *r["ordner"].split("/"), "book.json")))
        self.assertNotEqual(config.book_dir(alt), config.book_dir("a-bid"))
        # zweimal am selben Tag archiviert und neu angelegt -> eigene Namen
        A.archivieren("drittes", "x", "CK")
        idx = config._load_index()
        idx["books"][f"drittes-alt-{e['datum'][:10]}"] = "wells-h"
        self.assertEqual(self.still(A.id_freigeben, idx, "drittes"), f"drittes-alt-{e['datum'][:10]}-2")
        self.assertIsNone(A.id_freigeben(idx, "drittes"))

    def test_doppelt_archivieren(self):
        A.archivieren("zweites", "weg", "CK")
        with self.assertRaises(A.Stopp):
            A.archivieren("zweites", "weg", "CK")

    def test_cli_exitcodes(self):
        self.stage("a-bid", "710", "frei")
        self.assertEqual(self.still(A.main, ["archivieren", "a-bid", "--grund", "x"]), 3)
        self.assertEqual(self.still(A.main, ["archivieren", "a-bid", "--grund", "x", "--wer", "au"]), 2)
        self.assertEqual(self.still(A.main, ["archivieren", "a-bid", "--grund", "x", "--ausgeliefert-ok"]), 0)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            A.main(["liste"])
        self.assertIn("a-bid", out.getvalue())
        self.assertEqual(self.still(A.main, ["wiederherstellen", "a-bid", "--grund", "y"]), 0)


if __name__ == "__main__":
    unittest.main()
