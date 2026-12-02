import os, sys, tempfile, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from pipeline import s120_regie as R


class G:
    def __init__(self): self.m, self.p = {}, {}
    def metrik(self, k, v): self.m[k] = v
    def pruefe(self, n, ok, **kw): self.p[n] = ok
    def hinweis(self, n, ok, **kw): self.p[n] = ok


class B:
    def __init__(self, roh=None, werkart="drama"): self.roh, self.quellsprache, self.werkart = roh or {}, "en", werkart


def fake_llm(items, sprache, modell=None):
    reg = {"Sitting down.": "He sits down.", "Goes out, looking back at Jack.": "He goes out, looking back at Jack.",
           "Taking it": "Algernon takes it.", "Enter Lane.": "Lane enters."}
    return {n: reg.get(d, "Someone acts.") for n, _s, _c, d in items}


DRAMA = [("Act I", ["ALGERNON.", "Hello there. [Sitting down.]", "LANE.", "[Enter Lane.]", "Yes, sir. [Goes out, looking back at Jack.]",
                    "ALGERNON [Taking it].", "Thanks.", "[Enter Lane.]"] +
         [x for i in range(8) for x in ("ALGERNON.", "Line %d." % i, "JACK.", "Reply %d." % i)])]


class T(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        R.pfad = lambda werk: os.path.join(self.d, "120_regie.json")
        R._llm = fake_llm

    def test_zerlegen(self):
        self.assertEqual(R.zerlegen("[Languidly.] I do not care."), (["Languidly."], "I do not care.", []))
        self.assertEqual(R.zerlegen("Yes, sir. [Lane goes out.]"), ([], "Yes, sir.", ["Lane goes out."]))
        self.assertEqual(R.zerlegen("[Enter Lane.]"), (["Enter Lane."], "", []))
        self.assertEqual(R.zerlegen("(Aside.)"), (["Aside."], "", []))
        self.assertEqual(R.zerlegen("Plain (speech) here."), ([], "Plain (speech) here.", []))
        self.assertEqual(R.zerlegen("ALGERNON [Taking it]."), ([], "ALGERNON.", ["Taking it"]))

    def test_schritt(self):
        g = G()
        kap = R.schritt(g, "w", B(), DRAMA)
        ps = kap[0][1]
        txt = "\n".join(ps)
        for z in "[]()":
            self.assertNotIn(z, txt)
        i = ps.index("Hello there.")
        self.assertEqual(ps[i + 1], "He sits down.")                       # nach der Replik
        j = ps.index("Yes, sir.")
        self.assertEqual(ps[j + 1], "He goes out, looking back at Jack.")
        k = ps.index("ALGERNON.", j)
        self.assertEqual(ps[k - 1], "Algernon takes it.")                  # vor dem Sprecherkopf
        self.assertIn("Lane enters.", ps)
        self.assertEqual(g.m["regie"]["rueckfall"], 0)
        self.assertTrue(g.p["regie_klammern"])
        self.assertEqual(R.texte_laden("w")[1].count("Lane enters."), 2)

    def test_anweisung_vor_sprecherkopf(self):
        kap = R.schritt(G(), "w", B(), [("A", ["LANE.", "Yes.", "ALGERNON.", "[Sitting down.] Oh well."])])
        self.assertEqual(kap[0][1], ["LANE.", "Yes.", "He sits down.", "ALGERNON.", "Oh well."])

    def test_prosa_unveraendert(self):
        kap = [("K", ["Er ging [sagte er] fort."])]
        self.assertEqual(R.schritt(G(), "w", B(werkart="prosa"), kap), kap)
        self.assertEqual(R.schritt(G(), "w", B(werkart=None), kap), kap)
        self.assertFalse(os.path.exists(R.pfad("w")))

    def test_rueckfall(self):
        R._llm = lambda items, s, m=None: {}
        g = G()
        kap = R.schritt(g, "w", B(), [("A", ["X.", "[waves (a bit)]"])])
        self.assertEqual(kap[0][1][1], "Waves a bit.")                      # Rueckfall ohne Klammern
        self.assertEqual(g.m["regie"]["rueckfall"], 1)

    def test_cache_und_version(self):
        n = []
        def zaehl(items, s, m=None):
            n.append(len(items)); return fake_llm(items, s, m)
        R._llm = zaehl
        R.schritt(G(), "w", B(), DRAMA); R.schritt(G(), "w", B(), DRAMA)
        self.assertEqual(len(n), 1)                                         # zweiter Lauf aus dem Zwischenspeicher
        R.REGIE_PROMPT_V += 1
        try:
            R.schritt(G(), "w", B(), DRAMA)
        finally:
            R.REGIE_PROMPT_V -= 1
        self.assertEqual(len(n), 2)                                         # neue Prompt-Version -> neu

    def test_werkart_und_vorschlag(self):
        self.assertTrue(R.ist_drama(B(werkart="drama")))
        self.assertFalse(R.ist_drama(B(werkart="prosa")))
        self.assertFalse(R.ist_drama(B(werkart=None)))                      # ohne Wahl nie anfassen
        prosa = ("Chapter text. " * 40 + "\n\n") * 30 + "\n\n".join(f"KUBLAI.\n\nWord {i}." for i in range(40))
        self.assertFalse(R.vorschlag_text(prosa))
        stueck = "\n\n".join(x for i in range(60) for x in ("ALGERNON.", "Hello %d there." % i, "JACK.", "Hi %d." % i))
        self.assertTrue(R.vorschlag_text(stueck))

    def test_drama_struktur(self):
        c = {"1": {"type": "h", "en": "Act One"}, "2": {"type": "s", "en": "Morning-room in the flat."},
             "3": {"type": "s", "en": "ALGERNON."}, "4": {"type": "s", "en": "Hello."}, "5": {"type": "dl", "en": "How are you?"},
             "6": {"type": "s", "rolle": "regie", "en": "He sits down."}, "7": {"type": "s", "en": "LADY BRACKNELL."},
             "8": {"type": "s", "en": "Good afternoon."}, "9": {"type": "p", "en": ""}, "10": {"type": "s", "en": "ACT II."}}
        fig = R.drama_struktur(c, "en")
        self.assertEqual(fig, {"Algernon": 1, "Lady Bracknell": 1})
        self.assertEqual((c["2"]["type"], c["2"]["rolle"]), ("s", "regie"))          # Szenenbeschreibung -> Erzaehler
        self.assertEqual((c["3"]["type"], c["3"]["rolle"]), ("skip", "sprecherkopf"))
        self.assertEqual((c["4"]["type"], c["4"]["sprecher"]), ("dl", "Algernon"))
        self.assertEqual((c["5"]["type"], c["5"]["sprecher"], c["5"]["replik"]), ("dl", "Algernon", 1))
        self.assertEqual((c["6"]["type"], c["6"]["rolle"]), ("s", "regie"))          # Regie bleibt Erzaehler
        self.assertEqual((c["8"]["type"], c["8"]["sprecher"]), ("dl", "Lady Bracknell"))
        self.assertEqual(c["10"]["type"], "dl")                                     # ACT II. ist kein Kopf (hier: Rede, kein Kopf)

    def test_markieren(self):
        c = {"a": {"type": "dl", "en": "He sits down."}, "b": {"type": "dl", "en": "Hello."}, "c": {"type": "s", "en": "He  sits down."}}
        self.assertEqual(R.markieren(c, ["He sits down."], "en"), 2)
        self.assertEqual((c["a"]["type"], c["a"]["rolle"], c["b"]["type"]), ("s", "regie", "dl"))


if __name__ == "__main__":
    unittest.main()
