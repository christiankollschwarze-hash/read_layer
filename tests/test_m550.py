"""Monitor 550 (Backend).  py -3.11 -m unittest tests.test_m550"""
import json, os, sys, unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests import test_s550 as B
from cockpit import werk_api as W


class M550(B.T550):
    def setUp(self):
        super().setUp()
        self.alt_wb = W.bestellung.lesen
        W.bestellung.lesen = lambda w: B.Bestellt()

    def tearDown(self):
        W.bestellung.lesen = self.alt_wb
        super().tearDown()

    def test_daten_vor_und_nach_lauf(self):
        d = W._m550_daten("w")
        self.assertTrue(d["bestellt"])
        self.assertFalse(d["vorhanden"])
        B.T.run("w", "t", freigabe=True)
        d = W._m550_daten("w")
        self.assertEqual([s["id"] for s in d["szenen"]], ["c001_s01", "c001_s02", "c002_s01", "c002_s02"])
        self.assertTrue(all(s["clip_da"] for s in d["szenen"]))
        self.assertEqual(d["clips_offen"], 0)
        self.assertEqual(d["kosten_offen"], 0)
        self.assertEqual(list(d["sprachen"]["de"]["spuren"]), ["hoerspiel"])
        B.T.aendern("w", "t", szene_an={"c001_s02": False}, prompts={"c001_s01": "Custom. No music."})
        d = W._m550_daten("w")
        s = {x["id"]: x for x in d["szenen"]}
        self.assertFalse(s["c001_s02"]["an"])
        self.assertTrue(s["c001_s01"]["prompt_manuell"])

    def test_argv(self):
        B.T.run("w", "t", freigabe=True)
        a = W._m550_argv("w", {"szenen": {"c001_s01": False}, "prompts": {"c001_s02": " Wind  noise "},
                               "neu_clip": ["c002_s01"], "pegel_db": -14, "ducking_db": -6, "freigabe": True}, "t")
        for x in ("--szene=c001_s01=aus", "--prompt=c001_s02=Wind noise", "--neu-clip=c002_s01", "--pegel=-14",
                  "--ducking=-6", "--freigabe"):
            self.assertIn(x, a)
        with self.assertRaises(ValueError):
            W._m550_argv("w", {"szenen": {"x_s99": True}}, "t")
        with self.assertRaises(ValueError):
            W._m550_argv("w", {"pegel_db": 5}, "t")

    def test_nicht_bestellt(self):
        W.bestellung.lesen = lambda w: B.Bestellt(zusatz=False)
        self.assertFalse(W._m550_daten("w")["bestellt"])


del B.T550     # Basisklasse nicht doppelt laufen lassen
if __name__ == "__main__":
    unittest.main()
