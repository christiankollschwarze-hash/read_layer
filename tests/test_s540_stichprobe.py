"""540 Stichprobe je Figur (05.12.2026): laengste Stuecke bis figur_s plus kurze."""
import unittest


class TStichprobe(unittest.TestCase):
    def test_je_figur(self):
        from pipeline import s540_trennung as T
        st = [{"id": f"a{i}", "figur": "Lady", "t0": 0.0, "t1": float(i)} for i in range(1, 31)]   # 1..30 s
        st += [{"id": "b1", "figur": "Jack", "t0": 0.0, "t1": 2.0}]
        aus = T.stichprobe_stuecke(st, 60.0, n_kurz=2)
        ids = [x["id"] for x in aus]
        self.assertEqual([i for i in ids if i.startswith("a")], ["a1", "a2", "a28", "a29", "a30"])  # 30+29+28 >= 60
        self.assertIn("b1", ids)                                   # kleine Figur bleibt ganz
        self.assertEqual(ids, [x["id"] for x in st if x["id"] in ids])   # Reihenfolge wie vorher


if __name__ == "__main__":
    unittest.main()
