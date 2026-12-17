"""Roemische Zahlen im Sprechtext (REGELN_V 5, 23.11.2026)."""
import unittest

from pipeline import sprechtext as st

FAELLE = [
    ("de", "s", "Ludwig XIV. regierte lange.", "Ludwig der Vierzehnte regierte lange."),
    ("de", "s", "Unter Ludwig XIV. und Heinrich VIII. war es so.", "Unter Ludwig dem Vierzehnten und Heinrich dem Achten war es so."),
    ("de", "s", "Die Zeit Ludwigs XIV. war prächtig.", "Die Zeit Ludwigs des Vierzehnten war prächtig."),
    ("de", "s", "Unter König Ludwig XIV. blühte Paris.", "Unter König Ludwig dem Vierzehnten blühte Paris."),
    ("de", "s", "Papst Johannes XXIII. starb.", "Papst Johannes der Dreiundzwanzigste starb."),
    ("de", "s", "Ein Brief für Heinrich VIII. kam an.", "Ein Brief für Heinrich den Achten kam an."),
    ("de", "s", "Für Karl V. oder Philipp II. sprach viel.", "Für Karl den Fünften oder Philipp den Zweiten sprach viel."),
    ("de", "s", "Im XIX. Jahrhundert lebte er.", "Im neunzehnten Jahrhundert lebte er."),
    ("de", "s", "Der XIX. Band erschien.", "Der neunzehnte Band erschien."),
    ("de", "h", "Suntzu: I. Einleitende Gedanken", "Suntzu: Eins. Einleitende Gedanken"),
    ("en", "h", "Sun Tzu: I. Introductory Thoughts", "Sun Tzu: One. Introductory Thoughts"),
    ("de", "h", "Teil 2 – IV", "Teil 2 – Vier"),
    ("de", "h", "IX. Der Nimmervogel", "Neun. Der Nimmervogel"),
    ("de", "h", "Kapitel IV", "Kapitel vier"),
    ("en", "h", "Note: I went home", "Note: I went home"),
    ("en", "s", "Then I went home.", "Then I went home."),
    ("en", "s", "Louis XIV ruled.", "Louis the Fourteenth ruled."),
    ("de", "s", "Die meisten kamen in Klasse III, aber er in Klasse IV.", "Die meisten kamen in Klasse drei, aber er in Klasse vier."),
    ("de", "s", "seit Franz’ I. Niederlage bei Pavia", "seit Franz’ des Ersten Niederlage bei Pavia"),
    ("de", "s", "Arnim, Hans V., „Epictetos“", "Arnim, Hans V., „Epictetos“"),
    ("en", "s", "At 3 p.m. he left; see p. 12.", "At 3 p.m. he left; see page twelve."),
]

# Englisches "I" mit Satzzeichen danach (REGELN_V 6, 14.12.2026): Pronomen, ausser nach Herrschername oder -titel
PRONOMEN = [
    "“Not I!” said the Dormouse.", "Nor I, for that matter.", "“It's I.”", "“It’s I,” he said.", "“Wouldn’t I?”",
    "Says I, 'Food first.'", "Quoth I, “Look.”", "Another I.", "Unhappy I!", "So’d I.", "Well--shall I, after supper?",
    "Only I’ll have it to-night.", "By God I'll do it!", "Even I'm tired.", "Meanwhile I'd wait.", "All I’ve done.",
    "She promised George I'd go.", "Rudge--but I’ll not say.", "Like Socrates I, too, had a demon.",
]
HERRSCHER = [
    ("Charles I. was beheaded.", "Charles the First. was beheaded."),
    ("Elizabeth I, queen of England", "Elizabeth the First, queen of England"),
    ("CHARLES I.", "CHARLES the First."),
    ("the trial of Charles I!", "the trial of Charles the First!"),
    ("Charles I's reign", "Charles the First's reign"),
    ("Charles I’s reign", "Charles the First’s reign"),
    ("(Edward I.)", "(Edward the First.)"),
    ("Louis-Philippe I, king", "Louis-Philippe the First, king"),
    ("King Zog I, of Albania", "King Zog the First, of Albania"),
    ("Pope John Paul I.", "Pope John Paul the First."),
    ("Queen Pomare I, too", "Queen Pomare the First, too"),
    ("He sat in Class I.", "He sat in Class one."),
    ("Zog II, Cnut IV.", "Zog the Second, Cnut the Fourth."),
]

# "I" nach Schluesselwort (REGELN_V 7, 17.12.2026): klein ausgeschrieben = Pronomen, sonst Nummer ausser vor Hilfsverb
SCHLUESSEL_PRONOMEN = [
    "For my part I think so.", "In this letter I said nothing.", "She took the book I gave her.",
    "For my own part I have a mother's feelings.", "My dismal scene I needs must act alone.",
    "After the first act I asked my friend.", "in the sixth Book I will investigate", "Psalm I am", "Chapter I’m late.",
]
SCHLUESSEL_NUMMER = [
    ("Chapter I.", "Chapter One."), ("CHAPTER I: Down", "CHAPTER ONE: Down"), ("Act I, Scene I.", "Act One, Scene One."),
    ("Stave I: Marley's Ghost", "Stave One: Marley's Ghost"), ("World War I was over.", "World War One was over."),
    ("in Part I of the book", "in Part One of the book"), ("Volume I contains", "Volume One contains"),
    ("see vol. I, p. 5", "see volume one, page five"), ("Part II, Book IV", "Part Two, Book Four"),
]



class TRoemisch(unittest.TestCase):
    def test_pronomen_i(self):
        for t in PRONOMEN:
            for typ in ("s", "dl"):
                with self.subTest(t=t, typ=typ):
                    self.assertEqual(st.sprechtext_abb(t, "en", typ), (t, []))

    def test_herrscher_i(self):
        for ein, soll in HERRSCHER:
            with self.subTest(ein=ein):
                self.assertEqual(st.sprechtext(ein, "en", "dl"), soll)

    def test_schluessel_pronomen_i(self):
        for t in SCHLUESSEL_PRONOMEN:
            with self.subTest(t=t):
                self.assertEqual(st.sprechtext_abb(t, "en", "s"), (t, []))

    def test_schluessel_nummer_i(self):
        for ein, soll in SCHLUESSEL_NUMMER:
            with self.subTest(ein=ein):
                self.assertEqual(st.sprechtext(ein, "en", "s"), soll)

    def test_andere_sprachen_unveraendert(self):
        self.assertEqual(st.sprechtext("Zar Boris I. starb.", "de", "s"), "Zar Boris der Erste starb.")
        self.assertEqual(st.sprechtext("sous Zog I, roi", "fr", "s"), "sous Zog Premier, roi")

    def test_faelle(self):
        for lg, typ, ein, soll in FAELLE:
            with self.subTest(ein=ein):
                self.assertEqual(st.sprechtext(ein, lg, typ), soll)

    def test_gate_ruhig(self):
        for lg, typ, ein, _ in FAELLE:
            with self.subTest(ein=ein):
                self.assertEqual(st.roemisch_offen(st.sprechtext(ein, lg, typ), typ == "h"), [])

    def test_abbildung(self):
        t = "Unter Ludwig XIV. lebte er."
        sp, abb = st.sprechtext_abb(t, "de", "s")
        i = sp.index("dem Vierzehnten")
        self.assertEqual(t[slice(*st.lesespan(abb, i, i + len("dem Vierzehnten"), len(sp)))].strip(), "XIV.")


if __name__ == "__main__":
    unittest.main()
