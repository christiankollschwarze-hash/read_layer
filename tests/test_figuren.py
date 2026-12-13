"""Figurentabelle (pipeline/figuren) und Redetrennung (pipeline/redetrennung), AP Figuren-Lektorat 09.12.2026.
cd tests; py -3.11 -m unittest test_figuren"""
import json, os, sys, tempfile, unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from config import config
from pipeline import figuren as F
from pipeline import redetrennung as R

ROH = {"figuren": [
    {"name": "Hassan el-Toork", "aliase": ["Bird-of-Evil", "Hassan el-Toork"], "geschlecht": "M", "spricht": True,
     "anzeige": {"de": "Hassan"}},
    {"name": "Zobeid", "aliase": ["the Princess"], "geschlecht": "f", "spricht": True},
    {"name": "Haroun el-Rashid", "aliase": [], "spricht": False},
    {"name": "the Caliph", "aliase": [], "spricht": True},
    {"name": "Hassan el-Toork", "aliase": ["ancient goat"], "spricht": True}],
    "mehrdeutig": [{"alias": "the Caliph", "kandidaten": ["Shirzad", "Haroun el-Rashid"], "regel": "x"}]}


class TFiguren(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.wd = os.path.join(self.tmp.name, "work")
        os.makedirs(self.wd)
        self.alt = (config.work_dir, config.book_dir)
        config.work_dir = lambda b: self.wd
        config.book_dir = lambda b: self.tmp.name
        with open(os.path.join(self.tmp.name, "book.json"), "w", encoding="utf-8") as f:
            json.dump({"book_slug": "w", "produkte": []}, f)

    def tearDown(self):
        config.work_dir, config.book_dir = self.alt
        self.tmp.cleanup()

    def test_normalisieren(self):
        t = F.normalisieren(ROH)
        ids = [f["id"] for f in t["figuren"]]
        self.assertEqual(ids, ["hassan-el-toork", "zobeid", "haroun-el-rashid", "the-caliph"])
        h = t["figuren"][0]
        self.assertEqual(h["aliase"], ["Bird-of-Evil", "ancient goat"])              # doppelt zusammengefuehrt
        self.assertEqual((h["geschlecht"], t["figuren"][1]["geschlecht"]), ("m", "w"))
        self.assertEqual(t["mehrdeutig"][0]["kandidaten"], ["Shirzad", "haroun-el-rashid"])
        i = F.Index.aus(t)
        self.assertEqual(i.id("bird-of-evil"), "hassan-el-toork")
        self.assertEqual(i.id("The Princess"), "zobeid")
        self.assertEqual(i.id("Caliph"), "the-caliph")

    def test_ids_stabil(self):
        alt = F.normalisieren(ROH)["figuren"]
        alt[0]["id"] = "hassan"                                                    # Vorlauf hatte andere id
        neu = F.normalisieren({"figuren": [{"name": "Bird-of-Evil", "aliase": ["Hassan"]},
                                           {"name": "Zobeid"}, {"name": "Neuer"}]}, alt)
        self.assertEqual([f["id"] for f in neu["figuren"]], ["hassan", "zobeid", "neuer"])
        self.assertIn("Hassan el-Toork", neu["figuren"][0]["aliase"])

    def test_eingriffe(self):
        with open(F.pfad("w"), "w", encoding="utf-8") as f:
            json.dump(F.normalisieren(ROH), f)
        F.anzeige_setzen("w", "zobeid", "de", "Prinzessin Zobeid", "CK")
        F.zusammenlegen("w", "the-caliph", "haroun-el-rashid", "CK")
        F.spricht_setzen("w", "haroun-el-rashid", True, "CK")
        nid = F.aufteilen("w", "hassan-el-toork", ["ancient goat"], "Ziege", "CK")
        t = F.laden("w")
        i = F.Index.aus(t)
        z = i.figur("zobeid")
        self.assertEqual((z["anzeige"]["de"], z["anzeige_quelle"]["de"]), ("Prinzessin Zobeid", "fest"))
        self.assertEqual(i.figur("hassan-el-toork")["anzeige"]["de"], "Hassan")                  # Vorschlag
        self.assertEqual(i.id("the-caliph"), "haroun-el-rashid")                                      # Umleitung
        self.assertTrue(i.figur("haroun-el-rashid")["spricht"])
        self.assertEqual(i.id("ancient goat"), nid)
        self.assertNotIn("ancient goat", i.figur("hassan-el-toork")["aliase"])
        self.assertEqual(F.ohne_anzeige(t, ["de"]), [("haroun-el-rashid", "de"), (nid, "de")])
        # Neulauf der Rohtabelle aendert die Eingriffe nicht
        with open(F.pfad("w"), "w", encoding="utf-8") as f:
            json.dump(F.normalisieren(ROH, t["figuren"]), f)
        self.assertEqual(F.Index.aus(F.laden("w")).figur("zobeid")["anzeige"]["de"], "Prinzessin Zobeid")
        F.anzeige_setzen("w", "zobeid", "de", "", "CK")
        self.assertEqual(F.Index.aus(F.laden("w")).figur("zobeid")["anzeige_quelle"].get("de"), None)
        with self.assertRaises(ValueError):
            F.zusammenlegen("w", "zobeid", "niemand", "CK")


class TRedetrennung(unittest.TestCase):
    def test_selbstheilung_ohne_absatzmarken(self):
        z = {}
        for t in ['“In the pagoda.\n\nMy thoughts roam …"', 'She cut off her song.',
                  '“Yes!”', '“Wah!” laughed Bird-of-Evil.']:
            segs, z, p = R.trennen(t, "en", z, False, "dl")
        self.assertEqual([x["rede"] for x in segs], [True, False])
        self.assertEqual(z["stapel"], [])
        segs, z, p = R.trennen("„O du Unerwünschte!« kreischte eine Frau.", "de", {}, True, "dl")
        self.assertEqual([x["rede"] for x in segs], [True, False])

    def test_einschub_in_offener_rede(self):
        segs, z, p = R.trennen("« Nun, Monsieur Morrel, sagte Danglars, Ihr wisst es?", "de", {}, True, "dl")
        self.assertEqual([x["rede"] for x in segs], [True, False, True])
        self.assertIn("einschub", p)
        segs, z, p = R.trennen("-- Ainsi, le mariage ? dit Danglars en saluant.", "fr", {}, False, "dl")
        self.assertEqual([x["rede"] for x in segs], [True, False])
        segs, z, p = R.trennen("Suite de la réplique.", "fr", z, False, "dl")
        self.assertTrue(segs[0]["rede"])
        segs, z, p = R.trennen("Ils sortirent.", "fr", z, False, "s")
        self.assertFalse(segs[0]["rede"])

    def test_projizieren_alte_korrektur(self):
        text = "»Und die Ladung?« fragte der Reeder lebhaft."
        regel, _, _ = R.trennen(text, "de", absatz_anfang=True)
        alt = [{"t": text, "s": "M. Morrel", "f": "morrel"}]
        self.assertTrue(R.zeichen_widerspruch(alt, regel))
        pj = R.projizieren(alt, regel)
        self.assertEqual("".join(x["t"] for x in pj), text)
        self.assertEqual([x["s"] for x in pj], ["M. Morrel", "Erzaehler"])
        self.assertEqual(R.zeichen_widerspruch(pj, regel), [])

    def t(self, text, lg="en", **kw):
        segs, z, p = R.trennen(text, lg, absatz_anfang=True, **kw)
        self.assertEqual("".join(x["t"] for x in segs), text)
        return [(x["rede"], x["t"]) for x in segs], z, p

    def test_zeichen(self):
        self.assertEqual(self.t("“Can you make it?” whispered Bird-of-Evil.")[0],
                         [(True, "“Can you make it?”"), (False, " whispered Bird-of-Evil.")])
        self.assertEqual(self.t("„Schaffst du es?“, flüsterte er.", "de")[0],
                         [(True, "„Schaffst du es?“"), (False, ", flüsterte er.")])
        self.assertEqual(self.t("»Ah!« rief er. »Was?«", "de")[0], [(True, "»Ah!«"), (False, " rief er. "), (True, "»Was?«")])
        self.assertEqual(self.t("« Holà, hé ! » dit-il.", "fr")[0], [(True, "« Holà, hé ! »"), (False, " dit-il.")])
        self.assertEqual(self.t("He said ‘tis nothing, don’t worry.")[0], [(False, "He said ‘tis nothing, don’t worry.")])
        segs, _z, p = self.t("“He told me ‘go away’ and left,” she said.")
        self.assertEqual(len(segs), 2)
        self.assertIn("zitat_im_zitat", p)

    def test_gedankenstrich(self):
        segs, z, p = self.t("— Et le chargement ? demanda vivement l’armateur.", "fr")
        self.assertEqual(segs, [(True, "— Et le chargement ?"), (False, " demanda vivement l’armateur.")])
        self.assertTrue(z["strich"])
        self.assertIn("einschub", p)

    def test_kapitel_zustand(self):
        e = [("p1", {"type": "p"}), ("a", {"type": "s", "en": "“Wait,” he said. “I am"}),
             ("b", {"type": "s", "en": "not done. Wah!” Bird-of-Evil interrupted himself."}),
             ("c", {"type": "s", "en": "Narration."}), ("p2", {"type": "p"}), ("d", {"type": "s", "en": "“Open"}),
             ("p3", {"type": "p"}), ("e", {"type": "s", "en": "Narration again."}),
             ("f", {"type": "dl", "en": "No marks."}), ("g", {"type": "qt", "en": "“To my love,” the letter began."})]
        k = R.kapitel(e, "en")
        self.assertEqual(sorted(k), ["a", "b", "d", "f", "g"])
        self.assertEqual([x["rede"] for x in k["b"]["seg"]], [True, False])
        self.assertEqual(k["d"]["pruefen"], ["rede_offen"])
        self.assertEqual(k["f"]["pruefen"], ["grenze_unklar", "ohne_zeichen"])
        self.assertEqual(k["g"]["pruefen"], ["brief"])
        # mehrabsaetzige Rede: neuer Absatz mit Oeffner setzt fort, ohne zu verschachteln
        e2 = [("a", {"type": "s", "en": "“First part."}), ("p", {"type": "p"}), ("b", {"type": "s", "en": "“Second part.”"})]
        k2 = R.kapitel(e2, "en")
        self.assertEqual(k2["b"]["pruefen"], [])
        self.assertEqual(k2["b"]["seg"], [{"t": "“Second part.”", "rede": True}])

    def test_widerspruch(self):
        regel = [{"t": "“Can you make it?”", "rede": True}, {"t": " whispered Bird-of-Evil.", "rede": False}]
        self.assertEqual(R.zeichen_widerspruch([{"t": "“Can you make it?” whispered Bird-of-Evil.", "s": "Zobeid"}], regel), [0])
        self.assertEqual(R.zeichen_widerspruch([{"t": "“Can you make it?”", "s": "Zobeid"},
                                                {"t": " whispered Bird-of-Evil.", "s": "Erzaehler"}], regel), [])
        self.assertEqual(R.zeichen_widerspruch([{"t": "“Can you make it?”", "s": "Erzaehler"},
                                                {"t": " whispered Bird-of-Evil.", "s": "Erzaehler"}], regel), [0])
        self.assertEqual(R.zeichen_widerspruch([{"t": "“Can you make it?”", "s": "Erzaehler", "p": "zitat_erzaehler"},
                                                {"t": " whispered Bird-of-Evil.", "s": "Erzaehler"}], regel), [])


class TExport(unittest.TestCase):
    def test_hoerspiel_segmente(self):
        from pipeline import s710_cloud_export as X
        D = X.Daten.__new__(X.Daten)
        D.werk = "w"
        D.d420 = {"sprachen": {"de": {"figuren": [{"figur": "Hassan el-Toork", "name": "Hassan", "id": "hassan-el-toork"}]}},
                  "saetze": {"a": {"de": {"seg": [{"t": "„Schaffst du es?“", "s": "Hassan el-Toork", "f": "hassan-el-toork"},
                                                  {"t": ", flüsterte er.", "s": "Erzaehler", "b": 1}]}},
                             "b": {"de": {"seg": [{"t": "Nur Erzaehler.", "s": "Erzaehler"}]}}}}
        seg = D.hoerspiel_segmente("de", ["a", "b"])
        self.assertEqual(list(seg), ["a"])
        self.assertEqual([x["s"] for x in seg["a"]], ["Hassan", None])               # Anzeigename, nie Rohname
        self.assertEqual((seg["a"][0]["a"], seg["a"][-1]["e"]), (0.0, 1.0))
        self.assertEqual(D.hoerspiel_sprecher("de", ["a", "b"]), {"a": "Hassan"})


if __name__ == "__main__":
    unittest.main()


class TRegieModell(unittest.TestCase):
    """CK 09.12.2026: Regie-Aufgaben (Denkarbeit vor der Produktion) auf Gemini 3.8 Flash, EU-Modus weicht aus."""

    def test_regie_aufgaben_gemini_produktion_deepseek(self):
        from config import config as C
        for t in ("profiler", "ssml"):
            self.assertEqual(C.MODELS[t], "gemini-3.8-flash", t)
        self.assertEqual(C.MODELS["caster"], C.KIMI_REGIE)       # CK 12.12.2026: Regie-Nagelprobe -> Kimi
        self.assertEqual(C.FIGUREN_MODELL, C.KIMI_REGIE)
        for t in ("tagger", "translator", "pretranslator", "validator", "aligner"):
            self.assertTrue(C.MODELS[t].startswith("deepseek"), t)

    def test_eu_modus_weicht_aus(self):
        from unittest import mock as M
        from pipeline import api_layer, eu_modus
        gesehen = []

        def fang(model, werk=None):
            gesehen.append(model)
            raise RuntimeError("stopp")
        for eu, task, soll in ((True, "caster", "lyc/moonshotai/kimi-k3.1-pro"), (False, "caster", "or/moonshotai/kimi-k3.1-pro"),
                               (True, "translator", "deepseek-flash")):
            with M.patch.object(eu_modus, "aktiv", return_value=eu), M.patch.object(eu_modus, "text_modell", fang):
                with self.assertRaises(RuntimeError):
                    api_layer._live_response(task, "x")
            self.assertEqual(gesehen[-1], soll, (eu, task))
