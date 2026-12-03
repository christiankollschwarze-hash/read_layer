import unittest
from pipeline import s430_fish_regie as S


class T(unittest.TestCase):
    def test_reset(self):
        e = S.ERZ
        b = [{"fig": e, "text": "Intro.", "anweisung": ""},
             {"fig": "Cecily", "text": "Sugar?", "anweisung": "[voicing Cecily: x]"},
             {"fig": e, "text": "She speaks sweetly.", "anweisung": ""},
             {"fig": e, "text": "Second narrator line.", "anweisung": ""},
             {"fig": "Cecily", "text": "Yes.", "anweisung": "[voicing Cecily: x]"},
             {"fig": e, "text": "x" * 200, "anweisung": ""}]
        self.assertEqual(S.erzaehler_reset(b), 1)
        self.assertEqual(b[2]["anweisung"], S.ERZ_RESET)
        self.assertEqual(b[0]["anweisung"], "")      # nicht nach Figur
        self.assertEqual(b[3]["anweisung"], "")      # nur direkt nach Figur
        self.assertEqual(b[5]["anweisung"], "")      # lang


if __name__ == "__main__":
    unittest.main()


class TTempo(unittest.TestCase):
    def test_tempo(self):
        from pipeline import s503_vertonung_fish as F
        bt = [{"text": "x" * 40} for _ in range(5)]
        self.assertEqual(F.tempo_ok(bt, [1.0, 2.0, 3.0, 4.0], 5.0), (False, 5))      # 40 Buchst./s
        self.assertEqual(F.tempo_ok(bt, [3.0, 6.0, 9.0, 12.0], 15.0), (True, 0))     # ~13/s
        self.assertEqual(F.tempo_ok(bt, [1.0, 6.0, 9.0, 12.0], 15.0), (True, 1))     # nur einer schnell


class TBloecke(unittest.TestCase):
    def test_h_eigen(self):
        def b(i, typ, eigen=False):
            d = {"id": i + "_00", "tid": "c001_" + i, "typ": typ, "text": "Text.", "absatz": True}
            if eigen:
                d["eigen"] = True
            return d
        bts = [b("1", "h", True), b("2", "s"), b("3", "dl")]
        bl = S.bloecke_bilden(bts, 2000, 2500)
        self.assertEqual([x["ids"] for x in bl], [["1_00"], ["2_00", "3_00"]])
        bts = [b("1", "h"), b("2", "s")]                                           # Prosa: wie bisher ein Block
        self.assertEqual(len(S.bloecke_bilden(bts, 2000, 2500)), 1)
