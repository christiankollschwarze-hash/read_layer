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
