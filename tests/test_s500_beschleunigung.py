"""Stage 500 schneller, weniger Eingriffe (15.12.2026).  py -3.11 tests/test_s500_beschleunigung.py
Modal-Grenze: die Stimmwandlung belegt je Container (GPU) einen Platz."""
import os, sys, tempfile, unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from config import config
from pipeline import grenzen as G
from pipeline import s511_vc_fish as s511
from test_s500_hoerspiel import Basis, ModalVC


class ZaehlVC(ModalVC):
    """Merkt sich je Lauf --teile und die belegten Modal-Plaetze waehrend des Laufs."""
    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.teile, self.belegt = [], []

    def __call__(self, cmd, *a, **kw):
        if "gpu_overlay/vc_modal.py" in cmd:
            self.teile.append(int(cmd[cmd.index("--teile") + 1]))
            self.belegt.append(G.stand()["modal"]["belegt"])
        return super().__call__(cmd, *a, **kw)


class VCPlaetze(Basis):
    def setUp(self):
        super().setUp()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for p in (mock.patch.object(config, "GRENZEN_DIR", tmp.name),
                  mock.patch.object(config, "GRENZEN", {"modal": {"gleichzeitig": 3, "ttl_s": 60}}),
                  mock.patch.object(s511, "teile_zahl", lambda dial_s: 4)):
            p.start()
            self.addCleanup(p.stop)

    def test_je_container_ein_platz(self):
        vc = ZaehlVC()
        self.lauf(vc=vc)
        self.assertTrue(vc.teile)
        self.assertEqual(vc.teile[0], 3)                    # 4 gewuenscht, 3 frei -> 3 Container
        self.assertEqual(vc.belegt[0], 3)                   # und 3 Plaetze belegt
        self.assertEqual(G.stand()["modal"]["belegt"], 0)   # danach frei

    def test_wenig_frei_weniger_container(self):
        vc = ZaehlVC()
        with G.platz("modal"), G.platz("modal"):           # zwei Plaetze anderweitig belegt
            self.lauf(vc=vc)
        self.assertEqual(vc.teile[0], 1)
        self.assertEqual(vc.belegt[0], 3)


if __name__ == "__main__":
    unittest.main()
