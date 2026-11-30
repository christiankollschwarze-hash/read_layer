import os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from pipeline.s430_fish_regie import klammern_weg
from pipeline import s500_vertonung_gemini as P


class T(unittest.TestCase):
    def test_eckig_ganz(self):
        self.assertEqual(klammern_weg("[Sitting down.]"), "Sitting down.")

    def test_eckig_innen(self):
        self.assertEqual(klammern_weg("Yes, sir. [Lane goes out.]"), "Yes, sir. – Lane goes out. –")

    def test_rund_unveraendert_verhalten(self):
        self.assertEqual(klammern_weg("(laughs)"), "laughs")
        self.assertEqual(klammern_weg("Oh (softly) yes."), "Oh – softly – yes.")

    def test_ohne_klammern(self):
        self.assertEqual(klammern_weg("Plain."), "Plain.")
        for t in ("[A] b (c)", "[x]", "(y) [z]"):
            self.assertNotIn("[", klammern_weg(t)); self.assertNotIn("(", klammern_weg(t))

    def test_grund_zu_kurz(self):
        ok = {"leer": False, "clip": 0.0, "dauer": 2.0}
        self.assertEqual(P._grund_lokal({**ok, "dauer": 0.2}, "He sits down.", 0.06, {}), "zu_kurz")
        self.assertEqual(P._grund_lokal({**ok, "dauer": 0.5}, "x" * 100, None, {}), "zu_kurz")
        self.assertIsNone(P._grund_lokal({**ok, "dauer": 0.9}, "Oh my.", None, {}))
        self.assertEqual(P._grund_lokal({**ok, "leer": True}, "He sits.", None, {}), "leer")


if __name__ == "__main__":
    unittest.main()
