"""520 Stichprobe je Stimme (05.12.2026): kuerzester, mittlerer, laengster Satz je Figur."""
import unittest


class TStimmen(unittest.TestCase):
    def test_auswahl(self):
        from pipeline import s520_audio_pruefung as P
        soll = {f"e{i}": {"text": "x" * (i + 1)} for i in range(5)}
        soll.update({"a1": {"text": "Oh!"}, "a2": {"text": "Lange Rede der Lady."}, "f": {"text": "Fremd", "fremd": True}})
        fig = {"a1": "Lady Bracknell", "a2": "Lady Bracknell", "f": "Lady Bracknell"}
        self.assertEqual(P.stimmen_auswahl(soll, fig), {"e0", "e2", "e4", "a1", "a2"})

    def test_namen_nicht_gekippt(self):
        from pipeline import s520_audio_pruefung as P
        rg = P.REGLER_STD
        r = {"text": "The Manor House, Woolton, Hertfordshire", "top": "en", "p": 0.2, "dauer": 3.0}
        self.assertEqual(P.urteil(r, "The Manor House, Woolton, Hertfordshire.", "de", rg)[0], "ok")
        r = {"text": "I really love you very much indeed, my dear friend", "top": "en", "p": 0.2, "dauer": 3.0}
        self.assertEqual(P.urteil(r, "Ich liebe dich wirklich sehr, mein lieber Freund.", "de", rg)[0], "gekippt")

    def test_figur(self):
        from pipeline import s520_audio_pruefung as P

        class M:
            def get(self, k):
                return {"de/t1": {"spannen": [{"fig": "Erzaehler"}, {"fig": "Jack"}]},
                        "de/t2": {"spannen": [{"fig": "Erzaehler"}]}}.get(k)
        self.assertEqual(P.figur_von(M(), "de", ["t1", "t2", "t3"]),
                         {"t1": "Jack", "t2": "Erzaehler", "t3": "Erzaehler"})


if __name__ == "__main__":
    unittest.main()
