"""Parallel-VC (05.12.2026): Aufteilung der Figurenbeitraege auf Container und Zusammenfuehren der Berichte."""
import ast
import os
import unittest

HIER = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _funktionen(pfad, namen):
    """Reine Hilfsfunktionen aus vc_modal.py laden, ohne modal zu importieren."""
    baum = ast.parse(open(pfad, encoding="utf-8").read())
    mod = ast.Module(body=[n for n in baum.body if isinstance(n, ast.FunctionDef) and n.name in namen],
                     type_ignores=[])
    ns = {}
    exec(compile(mod, pfad, "exec"), ns)
    return ns


class TVcParallel(unittest.TestCase):
    def setUp(self):
        self.f = _funktionen(os.path.join(HIER, "gpu_overlay", "vc_modal.py"), {"teilen", "bericht_zusammen"})

    def test_teilen_gleich_lang(self):
        jobs = [{"id": str(i)} for i in range(10)]
        t = self.f["teilen"](jobs, [1] * 10, 4)
        self.assertEqual(len(t), 4)
        self.assertEqual([j["id"] for tt in t for j in tt], [str(i) for i in range(10)])   # Reihenfolge, nichts fehlt
        self.assertTrue(max(len(x) for x in t) - min(len(x) for x in t) <= 1)

    def test_teilen_wenige_jobs(self):
        t = self.f["teilen"]([{"id": "a"}, {"id": "b"}], [5, 1], 4)
        self.assertEqual(sum(len(x) for x in t), 2)
        self.assertTrue(len(t) <= 2)

    def test_bericht(self):
        b = self.f["bericht_zusammen"]([
            "Jobs: 3 | Audio gesamt 100 s | VC 20 s (RTF 0.20) | TTS 0 s (RTF 0.00) | GPU NVIDIA L4\nWALL 30.0 s\n",
            "Jobs: 2 | Audio gesamt 100 s | VC 24 s (RTF 0.24) | TTS 0 s (RTF 0.00) | GPU NVIDIA L4\nVC  x: kaputt\nWALL 40.0 s\n"])
        self.assertIn("Jobs: 5 | Audio gesamt 200 s | VC 44 s", b)
        self.assertIn("WALL 70.0 s", b)          # Kosten = Summe
        self.assertIn("ZEIT 40.0 s", b)          # Laufzeit = laengster Teil
        self.assertIn("VC  x: kaputt", b)
        self.assertIn("GPU NVIDIA L4", b)

    def test_teile_zahl(self):
        from pipeline import s511_vc_fish as V
        self.assertEqual(V.teile_zahl(120), 1)
        self.assertEqual(V.teile_zahl(1500), 2)
        self.assertEqual(V.teile_zahl(7547), 4)


if __name__ == "__main__":
    unittest.main()
