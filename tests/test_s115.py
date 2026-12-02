"""Stage 115 Modernisierungs-Weiche.  py -3.11 -m unittest tests.test_s115"""
import contextlib, io, json, os, sys, tempfile, unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from config import config
from pipeline import status as S
from pipeline import s115_fassung as F
from pipeline import s115_pruefung as P

REG = {"standard": "CK", "nutzer": {"CK": {"rolle": "admin"}}, "mandanten": {}}


class T(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        r = self.tmp.name
        self.alt = (config.book_dir, config.work_dir)
        self.dir = os.path.join(r, "werk")
        os.makedirs(os.path.join(self.dir, "work"))
        config.book_dir = lambda b: self.dir
        config.work_dir = lambda b: os.path.join(self.dir, "work")
        with open(os.path.join(self.dir, "raw.txt"), "w") as f:
            f.write("x" * 200000)
        reg = os.path.join(r, "rollen.json")
        with open(reg, "w") as f:
            json.dump(REG, f)
        os.environ["READLAYER_ROLLEN"] = reg
        os.environ.pop("READLAYER_NUTZER", None)
        self.alt_llm, self.llm_aufrufe, self.llm_antwort = P.llm_probe, [], {"empfehlung": None, "modus": "live"}
        def probe(werk, lg, belege):                       # nie echte LLM-Aufrufe im Test
            self.llm_aufrufe.append(len(belege))
            return dict(self.llm_antwort)
        P.llm_probe = probe

    def tearDown(self):
        P.llm_probe = self.alt_llm
        config.book_dir, config.work_dir = self.alt
        os.environ.pop("READLAYER_ROLLEN", None)
        self.tmp.cleanup()

    def book(self, **kw):
        b = {"book_slug": "w", "quellsprache": "en", "quelle": "gutenberg", "gutenberg_id": 1,
             "mandant": "somnio", "rechte": {"art": "gemeinfrei", "bearbeitung": True}}
        b.update(kw)
        json.dump({k: v for k, v in b.items() if v is not None},
                  open(os.path.join(self.dir, "book.json"), "w"))

    def lauf(self, **kw):
        with contextlib.redirect_stdout(io.StringIO()):
            return F.run("w", **kw)

    def bj(self):
        return json.load(open(os.path.join(self.dir, "book.json")))

    def met(self):
        return S.laden("w")["stages"]["115"]["metriken"]

    def _buehne(self):
        with open(os.path.join(self.dir, "raw.txt"), "w") as f:
            f.write("\n\n".join(x for i in range(300) for x in ("ALGERNON.", "Hello %d there, my dear friend." % i, "JACK.", "Hi %d." % i)))

    def test_werkart_vorschlag_drama_ohne_wahl_mensch(self):
        self._buehne(); self.book(fassung="original")
        self.assertEqual(self.lauf(), "mensch")
        self.assertNotIn("werkart", self.bj())

    def test_werkart_gewaehlt_drama(self):
        self._buehne(); self.book(fassung="original")
        self.assertEqual(self.lauf(werkart="drama"), "auto")
        self.assertEqual(self.bj()["werkart"], "drama")
        self.assertEqual(self.met().get("werkart"), "drama")
        self.assertEqual(self.lauf(), "auto")                         # Wahl bleibt, kein erneutes Mensch

    def test_werkart_prosa_bewusst(self):
        self._buehne(); self.book(fassung="original")
        self.assertEqual(self.lauf(werkart="prosa"), "auto")
        self.assertEqual(self.bj()["werkart"], "prosa")
        self.assertNotIn("werkart", self.met())                       # Prosa behaelt die Signatur

    def test_werkart_prosa_text_auto(self):
        self.book()
        self.assertEqual(self.lauf(), "auto")
        with self.assertRaises(ValueError):
            self.lauf(werkart="roman")

    def test_gutenberg_default_auto(self):
        self.book()
        self.assertEqual(self.lauf(), "auto")
        self.assertEqual(self.bj()["fassung"], "modernisiert")
        self.assertEqual(self.met()["vermerk"], "Sanft modernisierte Fassung")

    def test_ohne_bearbeitungsrecht_stopp(self):
        self.book(rechte={"art": "lizenz", "bearbeitung": False})
        self.assertEqual(self.lauf(), "stopp")
        self.assertNotIn("fassung", self.bj())

    def test_user_epub_default_original_auto(self):
        self.book(quelle="user_epub", mandant="user:max", gutenberg_id=None,
                  rechte={"art": "eigene", "bearbeitung": True})
        self.assertEqual(self.lauf(), "auto")
        self.assertEqual(self.bj()["fassung"], "original")
        self.assertIsNone(self.met()["vermerk"])

    def test_user_optin_mensch_mit_angebot(self):
        self.book(quelle="user_epub", mandant="user:max", gutenberg_id=None,
                  rechte={"art": "eigene", "bearbeitung": True})
        self.assertEqual(self.lauf(modernisieren=True), "mensch")
        self.assertEqual(self.bj()["fassung"], "modernisiert")
        self.assertAlmostEqual(self.met()["angebot_usd"], 0.14)

    def test_verlag_immer_mensch(self):
        self.book(quelle="verlag_epub", mandant="verlag:abc", gutenberg_id=None,
                  rechte={"art": "verlag", "bearbeitung": False})
        self.assertEqual(self.lauf(), "mensch")
        self.assertEqual(self.bj()["fassung"], "original")

    def test_quellsprache_ohne_prompt_original(self):
        self.book(quellsprache="it")   # de (22.11.) und fr (25.11.2026) haben einen Prompt
        self.assertEqual(self.lauf(), "auto")
        self.assertEqual(self.bj()["fassung"], "original")

    def test_book_json_bleibt_und_wechsel_hinweis(self):
        self.book(fassung="original")
        self.assertEqual(self.lauf(), "auto")
        self.assertEqual(self.bj()["fassung"], "original")
        open(os.path.join(self.dir, "raw_modernized.txt"), "w").write("x")
        self.assertEqual(self.lauf(modernisieren=True), "auto")
        self.assertEqual(self.bj()["fassung"], "modernisiert")
        h = " ".join(S.laden("w")["stages"]["115"].get("hinweise") or [])
        self.assertIn("120 neu", h)

    def test_stufe_regler(self):                           # 28.11.2026: Original/Sanft/Medium/Progressiv
        self.book(fassung="modernisiert")
        self.assertEqual(self.lauf(), "auto")
        self.assertNotIn("stufe", self.met())                # Standard sanft: Signatur der Altwerke bleibt
        self.assertNotIn("modernisierung_stufe", self.bj())
        open(os.path.join(self.dir, "raw_modernized.txt"), "w").write("x")
        self.assertEqual(self.lauf(stufe="progressiv"), "auto")
        self.assertEqual(self.bj()["modernisierung_stufe"], "progressiv")
        self.assertEqual(self.met()["stufe"], "progressiv")
        h = " ".join(S.laden("w")["stages"]["115"].get("hinweise") or [])
        self.assertIn("Sanft -> Progressiv", h)
        self.assertIn("120 neu modernisieren", h)
        self.assertEqual(self.lauf(stufe="original"), "auto")
        self.assertEqual(self.bj()["fassung"], "original")
        self.assertNotIn("stufe", self.met())
        self.assertEqual(self.lauf(stufe="mittel"), "auto")
        self.assertEqual((self.bj()["fassung"], self.bj()["modernisierung_stufe"]), ("modernisiert", "mittel"))
        with self.assertRaises(ValueError):
            self.lauf(stufe="stark")
        from cockpit import werk_api as W
        self.assertEqual(W._m115_argv("w", {"stufe": "progressiv"}, "CK")[-2:], ["--stufe", "progressiv"])
        with self.assertRaises(ValueError):
            W._m115_argv("w", {"stufe": "stark"}, "CK")

    def test_stufe_ohne_bearbeitungsrecht_nichts_geschrieben(self):
        self.book(fassung="original", rechte={"art": "lizenz", "bearbeitung": False})
        self.assertEqual(self.lauf(stufe="progressiv"), "stopp")
        self.assertNotIn("modernisierung_stufe", self.bj())
        self.assertEqual(self.bj()["fassung"], "original")

    def test_modell_je_werk(self):                         # 28.11.2026: Gemini fuer die Modernisierung waehlbar
        self.book(fassung="modernisiert")
        self.assertEqual(self.lauf(), "auto")
        self.assertNotIn("mod_modell", self.met())
        self.assertEqual(self.lauf(stufe="progressiv", mod_modell="gemini-3.8-flash"), "auto")
        bj = self.bj()
        self.assertEqual((bj["modernisierung_stufe"], bj["modernisierung_modell"]), ("progressiv", "gemini-3.8-flash"))
        self.assertEqual(self.met()["mod_modell"], "gemini-3.8-flash")
        self.assertEqual(self.lauf(), "auto")                       # bleibt ohne Regler erhalten
        self.assertEqual(self.bj()["modernisierung_modell"], "gemini-3.8-flash")
        self.assertEqual(self.lauf(mod_modell="standard"), "auto")
        self.assertNotIn("modernisierung_modell", self.bj())
        with self.assertRaises(ValueError):
            self.lauf(mod_modell="gpt-9")
        from cockpit import werk_api as W
        a = W._m115_argv("w", {"stufe": "progressiv", "mod_modell": "gemini-3.8-flash"}, "CK")
        self.assertEqual(a[-4:], ["--stufe", "progressiv", "--mod-modell", "gemini-3.8-flash"])
        with self.assertRaises(ValueError):
            W._m115_argv("w", {"mod_modell": "gpt-9"}, "CK")

    def test_modell_gemini_im_eu_modus_stopp(self):
        self.book(fassung="modernisiert", modus="eu")
        self.assertEqual(self.lauf(mod_modell="gemini-3.8-flash"), "stopp")
        self.assertNotIn("modernisierung_modell", self.bj())

    def test_monitor_115(self):
        from cockpit import werk_api as W
        self.book(rechte={"art": "lizenz", "bearbeitung": False})
        d = W._m115_daten("w")
        self.assertEqual(d["default"], "modernisiert")
        self.assertIsNone(d["fassung"])
        self.assertFalse(d["bearbeitung"])
        self.assertEqual(d["angebot_usd"], 0.14)
        self.assertEqual(d["pruefung"], {})                     # noch nicht gelaufen
        a = W._m115_argv("w", {"fassung": "original"}, "CK")
        self.assertEqual(a[-2:], ["--modernisieren", "nein"])
        a = W._m115_argv("w", {"pruefen": "neu"}, "CK")
        self.assertEqual(a[-2:], ["--pruefen", "neu"])
        with self.assertRaises(ValueError):
            W._m115_argv("w", {}, "CK")

    # ---- Pruefung (28.11.2026)
    ALT = ("Thou hast heard it said, and to-day I shew thee that he hath gone hither, ere the night. " * 3 + "\n\n") * 300
    NEU = ("The house was quiet and the evening light fell across the hall where the mirror hung. " * 3 + "\n\n") * 300

    def raw(self, t):
        with open(os.path.join(self.dir, "raw.txt"), "w", encoding="utf-8") as f:
            f.write(t)

    def test_zaehlung(self):
        z = P.zaehlen(self.ALT, "en")
        self.assertEqual(z["vorschlag"], "modernisieren")
        self.assertEqual(len(z["belege"]), 3)
        self.assertTrue(any(f["merkmal"].startswith("Anrede") for f in z["funde"]))
        self.assertEqual(P.zaehlen(self.NEU, "en")["vorschlag"], "original")
        self.assertEqual(P.zaehlen("thou " * 50, "en")["vorschlag"], "unsicher")     # zu wenig Text
        self.assertEqual(P.zaehlen("Die Thür war zu, und er gieng bey Nacht. " * 400, "de")["vorschlag"], "modernisieren")
        self.assertEqual(P.zaehlen("Les gens avoient peur, il étoit tard. " * 400, "fr")["vorschlag"], "modernisieren")
        self.assertEqual(P.zaehlen("This is a simple modern sentence with plain words. " * 400 + "s" * 50, "en")["rate"], 0)

    def test_empfehlung_weicht_ab_mensch(self):
        self.book()
        self.raw(self.NEU)
        self.assertEqual(self.lauf(), "mensch")                 # Zaehlung: original, Default modernisiert
        gr = " ".join(S.laden("w")["stages"]["115"]["gate"]["gruende"])
        self.assertIn("empfiehlt original", gr)
        self.assertEqual(self.lauf(modernisieren=True), "auto")  # Mensch entscheidet -> auto
        self.assertEqual(self.lauf(), "auto")                   # danach book.json, keine erneute Rueckfrage

    def test_llm_gewinnt_und_cache(self):
        self.book()
        self.raw(self.NEU)
        self.llm_antwort = {"empfehlung": "modernisieren", "sicherheit": 80, "begruendung": "x", "beispiele": [], "modus": "live"}
        self.assertEqual(self.lauf(), "auto")
        e = P.lesen("w")
        self.assertEqual((e["empfehlung"], e["quelle"]), ("modernisieren", "llm"))
        self.assertNotIn("empfehlung", self.met())               # nicht in den Gate-Metriken (Signatur)
        self.lauf()
        self.assertEqual(len(self.llm_aufrufe), 1)                 # wiederverwendet
        self.lauf(pruefen="neu")
        self.assertEqual(len(self.llm_aufrufe), 2)
        self.raw(self.NEU + "Neuer Absatz mit genug Text, damit er als Absatz zaehlt, und noch ein wenig mehr dazu.\n\n")
        self.lauf()
        self.assertEqual(len(self.llm_aufrufe), 3)                 # raw.txt geaendert
        self.lauf(pruefen="aus")
        self.assertEqual(len(self.llm_aufrufe), 3)

    def test_llm_fehler_bricht_nicht_ab(self):
        self.book()
        self.raw(self.ALT)
        self.llm_antwort = {"fehler": "LLM-Probe fehlgeschlagen: Timeout"}
        self.assertEqual(self.lauf(), "auto")
        self.assertEqual(P.lesen("w")["quelle"], "zaehlung")
        self.lauf()
        self.assertEqual(len(self.llm_aufrufe), 2)                 # Fehler wird nicht wiederverwendet

    def test_llm_probe_antwort(self):
        from pipeline import api_layer
        alt, alt_mode = api_layer.call_model, config.RUN_MODE
        try:
            config.RUN_MODE = "live"
            api_layer.call_model = lambda *a, **k: '```json\n{"empfehlung": "original", "sicherheit": 140, "begruendung": "gut lesbar", "beispiele": [{"alt": "shew", "neu": "show"}]}\n```'
            r = self.alt_llm("w", "en", [{"text": "abc"}])
            self.assertEqual((r["empfehlung"], r["sicherheit"], r["beispiele"][0]["neu"]), ("original", 100, "show"))
            api_layer.call_model = lambda *a, **k: "Kauderwelsch"
            self.assertIn("fehler", self.alt_llm("w", "en", [{"text": "abc"}]))
            config.RUN_MODE = "mock"
            self.assertEqual(self.alt_llm("w", "en", [{"text": "abc"}])["modus"], "mock")
        finally:
            api_layer.call_model, config.RUN_MODE = alt, alt_mode


if __name__ == "__main__":
    unittest.main()
