"""Stage 500 neu: Korrekturen aus dem Live-Test Alice Kap. 7 (14.12.2026) – Uebersteuerung der Figurenstimme, Zahl der
GPU-Starts, Kosten nach gemessener Rechenzeit, Grenze nach gebuchten Kosten. Alles mit Attrappen.
py -3.11 tests/test_s500_livetest.py"""
import ast, contextlib, io, os, sys, types, unittest
from unittest import mock

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from config import config
from pipeline import produktion_hoerspiel as H
from pipeline import produktion_motoren as M
from pipeline import s511_vc_fish as s511
from pipeline import s520_audio_pruefung as s520
from pipeline import usage_log
from test_s500_hoerspiel import Basis as _Basis, ModalVC
from test_s500_saetze import S1

WURZEL = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RG = {"dauer_min": .7, "dauer_max": 1.5, "ueberblend_ms": 12, "lautheit": True, "naht_db": 3.0}


class Uebersteuerung(unittest.TestCase):
    def test_einbau_begrenzt_statt_zu_kappen(self):
        n = s511.SR
        t = np.arange(n) / s511.SR
        x = (.5 * np.sin(2 * np.pi * 200 * t)).astype("float32")                  # Erzaehler, dicht und laut
        y = (.1 * np.sin(2 * np.pi * 200 * t)).astype("float32")
        y[::2000] = .9                                                            # Figur: leise mit hohen Spitzen
        sp = [{"id": "a", "fig": "Alice", "a": 0.0, "b": .5}, {"id": "b", "fig": "Erzaehler", "a": .5, "b": 1.0}]
        out, _, werte, _ = s511.montage(x, sp, {"a": y[:n // 2]}, {}, RG)
        self.assertEqual(len(out), n)
        self.assertLessEqual(float(np.abs(out).max()), 10 ** (s511.SPITZE_DB / 20) + 1e-4)
        self.assertLess(werte["naht_db"], .5)                                     # Pegel wie der Erzaehler
        np.testing.assert_allclose(out[n // 2 + 400:n - 400], x[n // 2 + 400:n - 400], atol=1e-6)

    def test_ohne_spitzen_unveraendert(self):
        x = (.3 * np.sin(np.arange(s511.SR) * .05)).astype("float32")
        with mock.patch.object(s520, "begrenzen", side_effect=AssertionError("nicht noetig")):
            s511.montage(x, [{"id": "b", "fig": "Erzaehler", "a": 0.0, "b": 1.0}], {}, {}, RG)

    def test_modal_skript_speichert_leiser(self):
        try:
            import torch
        except ImportError:
            self.skipTest("torch fehlt")
        with open(os.path.join(WURZEL, "gpu_overlay", "overlay_gpu.py"), encoding="utf-8") as f:
            fn = next(k for k in ast.parse(f.read()).body if isinstance(k, ast.FunctionDef) and k.name == "speichern")
        da = []
        raum = {"torchaudio": types.SimpleNamespace(save=lambda p, w, sr, **k: da.append(w))}
        exec(compile(ast.Module([fn], []), "overlay_gpu", "exec"), raum)
        laut, leise = torch.tensor([.5, -1.96, 1.0]), torch.tensor([.5, -.4])
        raum["speichern"]("x", laut, 24000)
        raum["speichern"]("x", leise, 24000)
        np.testing.assert_allclose(da[0].numpy()[0], [.25, -.98, .5], atol=1e-6)      # Verlauf bleibt, nur leiser
        np.testing.assert_allclose(da[1].numpy()[0], [.5, -.4], atol=1e-6)

    def test_keine_wiederholung_wegen_pegel(self):
        self.assertNotIn("clipping", H.VC_NEU)
        self.assertIn("nicht_gehoert", H.VC_NEU)


class Rechenzeit(unittest.TestCase):
    def test_wenige_container(self):
        self.assertEqual([M.fa_container(z) for z in (0, 12000, 40001, 10 ** 7)], [1, 1, 2, 2])   # 15.12.: HOER_GPUS
        self.assertEqual([M.hoeren_container(n) for n in (1, 60, 164, 5000)], [1, 1, 3, 10])

    def test_gebucht_wird_gemessene_zeit(self):
        with mock.patch.object(usage_log, "log_gpu") as log:
            usage_log.log_laeufe("w", "500", [{"s": 20, "neu": True, "gpu": "NVIDIA A10G"}, {"s": 5, "neu": False, "gpu": "NVIDIA A10G"},
                                              {"s": 10, "neu": True, "gpu": "Tesla T4"}], {"teil": "pruefung"})
        (_, _, sek), kw = log.call_args
        r = config.MODAL_RAND_S
        self.assertEqual(sek, 35 + 2 * r)
        self.assertEqual((kw["gpu"], kw["extra"]["container"], kw["extra"]["teil"]), ("A10G", 2, "pruefung"))
        usd = sek / 3600 * config.MODAL_A10G_USD_H * kw["aufschlag"]
        self.assertAlmostEqual(usd, ((25 + r) * config.MODAL_A10G_USD_H + (10 + r) * config.MODAL_T4_USD_H) / 3600, places=6)

    def test_ohne_meldung_wie_bisher(self):
        with mock.patch.object(usage_log, "log_gpu") as log:
            self.assertIsNone(usage_log.log_laeufe("w", "500", [{}, {}]))
        log.assert_not_called()

    def _whisper(self, antwort):
        app = mock.MagicMock()
        modul = types.SimpleNamespace(app=app, pruefen=mock.MagicMock())
        with mock.patch.dict(sys.modules, {"gpu_sprache.sprache_modal": modul}), mock.patch.object(s520, "_wav16", lambda p: b""), \
                mock.patch("pipeline.spuren.modal_map", lambda fn, st: [antwort(x) for x in st]), \
                mock.patch.object(usage_log, "log_gpu") as log, contextlib.redirect_stdout(io.StringIO()):
            out = s520.sprache_modal([(f"s{i}", "x") for i in range(70)], "w", "de", "500", "pruefung", mindest=60)
        return out, log

    def test_whisper_wartezeit_zaehlt_nicht(self):
        out, log = self._whisper(lambda st: {**{j["key"]: {"top": "de"} for j in st}, "_lauf": {"s": 12, "neu": True, "gpu": "NVIDIA L4"}})
        self.assertEqual(len(out), 70)
        self.assertNotIn("_lauf", out)
        self.assertEqual(log.call_args.args[2], 2 * (12 + config.MODAL_RAND_S))


class Leerlauf(unittest.TestCase):
    def test_wartende_gpu_wird_gebucht(self):
        al = M.Ausrichter("w", "de", "modal")
        with mock.patch.object(usage_log, "log_gpu") as log:
            al.schliessen()                                                       # nie gerechnet: nichts offen
            log.assert_not_called()
            al._fertig = (M.time.time() - 20, 2)
            al._leerlauf()
            al._fertig = (M.time.time() - 900, 1)                                 # Modal schaltet nach 60 s selbst ab
            al.schliessen()
            al.schliessen()                                                       # kein zweites Mal
        self.assertEqual([round(c.args[2]) for c in log.call_args_list], [40, M.FA_LEERLAUF_S])
        self.assertEqual(log.call_args.kwargs["extra"]["teil"], "fa")


class Grenze(_Basis):
    def test_gebuchte_synthese_bremst_bloecke(self):
        from collections import deque
        from pipeline.produktion_fliessband import Fliessband
        f = object.__new__(Fliessband)
        f.max_n, f.abbruch, f.gebremst, f.zurueck, f.hoer = 3, None, None, 0, {}
        f.usd, f.grenze, f.bl = .1, .5, {"b": {}}
        f.motor, f.melden = types.SimpleNamespace(kosten=lambda b: .1), lambda b: None
        f.ist, w = (lambda: .2), deque()
        f._zurueck("b", 1, ["x"], w)
        self.assertEqual((len(w), f.gebremst), (1, None))
        f.ist = lambda: .45
        f._zurueck("b", 1, ["x"], w)
        self.assertEqual(len(w), 1)
        self.assertIn("erreicht", f.gebremst)

    def test_gpu_zu_bevor_whisper_wartet(self):
        folge = []
        echt = H._hoeren
        from test_s500_hoerspiel import Ohr
        with mock.patch.object(Ohr, "schliessen", lambda s: folge.append("zu"), create=True), \
                mock.patch.object(H, "_bauen", side_effect=lambda *a, _b=H._bauen: (folge.append("fa"), _b(*a))), \
                mock.patch.object(H, "_hoeren", side_effect=lambda *a: (folge.append("whisper"), echt(*a))):
            self.lauf()
        i = folge.index("fa")
        self.assertEqual(folge[i:i + 3], ["fa", "zu", "whisper"])

    def test_gebuchte_kosten_bremsen(self):
        """Gebucht ist mehr als geschaetzt: die Wiederholung wird nicht mehr gestartet."""
        konto = iter([0.0, 0.0] + [0.9] * 20)
        vc = ModalVC({"c001_00002_s_00": ["fehlt"]})
        echt = H.laufen
        with mock.patch.object(H, "kosten", lambda *a, **k: {"vc": .1, "fa": 0.0, "pruefung": 0.0}), \
                mock.patch.object(H, "laufen", side_effect=lambda e, m, rg, korr, al, ho, rest, tempo, ist: echt(
                    e, m, rg, korr, al, ho, .5, tempo, lambda: next(konto))):
            g = self.lauf(vc=vc)[1]
        self.assertEqual(len(self.vc.laeufe), 1)
        self.assertIn("freigegebener Betrag reicht nicht", g.metriken["vc"]["gebremst"])


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0]] + sys.argv[1:])
