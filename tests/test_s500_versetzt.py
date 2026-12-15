"""Stage 500: Hoeren versetzt zur Vertonung (15.12.2026, CK: „Ja, umbauen"). Nur Attrappen, kein Modal.
- Fish liefert jeden fertigen Block schon waehrend des H100-Laufs; Tempo, Wortzeiten und Pruefung laufen daneben.
- Whisper wird beim Fish-Start warm (HOER_GPUS Container, Modal-Plaetze gehalten) und hoert ohne Warten.
py -3.11 tests/test_s500_versetzt.py"""
import contextlib, io, json, os, sys, tempfile, threading, types, unittest
from unittest import mock

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from config import config
from pipeline import grenzen as G
from pipeline import produktion_motoren as M
from pipeline import s500_produktion as P
from pipeline import s503_vertonung_fish as s503
from pipeline import s520_audio_pruefung as s520
from pipeline import spuren as SP
from test_s500_fliessband import Basis, Lauscher, Ohr, Sprecher
from test_s500_produktion import HOERBUCH


class LieferSprecher(Sprecher):
    """Stapel-Motor wie Fish Modal: meldet jeden Block, sobald er gesprochen ist. warte_vor_letztem: Event, das gesetzt
    sein muss, bevor der letzte Block gesprochen wird (beweist, dass das Band schon arbeitet). wirft_nach: nach so vielen
    Bloecken bricht der Lauf ab."""
    liefert = True

    def __init__(self, warte_vor_letztem=None, wirft_nach=None, **kw):
        super().__init__("stapel", **kw)
        self.warte, self.wirft_nach, self.lieferungen = warte_vor_letztem, wirft_nach, []

    def stapel(self, liste, geliefert=None):
        self.laeufe.append([(b["id"], v) for b, v, _ in liste])
        out = {}
        for k, (b, v, z) in enumerate(liste):
            if self.wirft_nach is not None and k == self.wirft_nach:
                raise RuntimeError("H100 weg")
            if k == len(liste) - 1 and self.warte and not self.warte.wait(20):
                raise AssertionError("Wortzeiten kamen erst nach dem Ende des Stapels")
            out[b["id"]] = self.sprechen(b, v, z)
            self.lieferungen.append(b["id"])
            if geliefert:
                geliefert(b["id"], out[b["id"]])
        return out


class Lieferung(Basis):
    def test_wortzeiten_waehrend_des_stapels(self):
        e, da = self.viele(4), threading.Event()
        mo = LieferSprecher(warte_vor_letztem=da)
        r, m = self.band(mo, Ohr(mo, warte_auf=da), e=e)
        self.assertEqual(r["fertig"], 4)
        self.assertEqual(len(mo.laeufe), 1)                                  # ein Lauf, ein Kaltstart
        self.assertEqual(sorted(mo.lieferungen), [f"b{k:02d}" for k in range(4)])
        self.assertTrue(all(m.get(f"block/b{k:02d}")["versuche"] == 1 for k in range(4)))   # jeder Block einmal

    def test_rueckgaben_wie_bisher_im_zweiten_lauf(self):
        e = self.viele(6)
        mo = LieferSprecher(fehler={("b01", 0): "fehlt"})
        r, _ = self.band(mo, e=e)
        self.assertEqual(r["fertig"], 6)
        self.assertEqual([len(x) for x in mo.laeufe], [6, 1])
        self.assertEqual(mo.laeufe[1], [("b01", 1)])

    def test_abbruch_behaelt_gelieferte(self):
        e = self.viele(4)
        mo = LieferSprecher(wirft_nach=2)
        r, m = self.band(mo, e=e)
        self.assertIn("H100 weg", r["abbruch"])
        for k in (0, 1):                                                    # bezahlt und geliefert: gesichert, geprueft
            x = m.get(f"block/b{k:02d}")
            self.assertTrue(x and x["zeiten"] and not x["befund"], k)
        self.assertIsNone(m.get("block/b03"))

    def test_motor_ohne_lieferung_unveraendert(self):
        e = self.viele(3)
        mo = Sprecher("stapel")
        r, _ = self.band(mo, e=e)
        self.assertEqual((r["fertig"], len(mo.laeufe)), (3, 1))


class FakeProc:
    """'modal run' als Prozess: je poll() wird ein Block fertig; am Ende legt main() alle unter out/ ab."""
    def __init__(self, d, keys, fertig):
        self.d, self.keys, self.fertig, self.returncode = d, keys, fertig, None

    def poll(self):
        if len(self.fertig) < len(self.keys):
            self.fertig.append(self.keys[len(self.fertig)])
            return None
        os.makedirs(os.path.join(self.d, "out"), exist_ok=True)
        for k in self.keys:
            with open(os.path.join(self.d, "out", k + ".wav"), "wb") as f:
                f.write(b"WAV" + k.encode())
            with open(os.path.join(self.d, "out", k + ".json"), "w", encoding="utf-8") as f:
                json.dump({"woerter": [], "info": {"sek": 1.0}}, f)
        with open(os.path.join(self.d, "bericht.txt"), "w", encoding="utf-8") as f:
            f.write("GPU NVIDIA H100 80GB HBM3\nMODELL drama-3 {}\nWALL 0.0 s\n")
        self.returncode = 0
        return 0


class Abholen(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        clip = os.path.join(self.tmp.name, "klon.wav")
        M.schreiben(clip, np.zeros(100, "float32"))
        self.fertig, self.procs = [], []

        def popen(cmd, cwd=None):
            d = os.path.join(self.tmp.name, "gpu_fish", cmd[cmd.index("--paket") + 1])
            with open(os.path.join(d, "jobs.json"), encoding="utf-8") as f:
                j = json.load(f)
            self.lauf = j.get("lauf")
            self.procs.append(FakeProc(d, [x["key"] for x in j["jobs"]], self.fertig))
            return self.procs[-1]
        for p in (mock.patch.object(config, "BASE_DIR", self.tmp.name),
                  mock.patch.object(s503.fish_motor, "klon_clip", lambda *a: clip),
                  mock.patch.object(s503.fish_motor, "klon_text", lambda *a: "Nordwind"),
                  mock.patch.object(s503, "_modal_jobs", lambda b, r: {"key": f"k_{b['key']}", "text": b["text"], "woerter": []}),
                  mock.patch.object(s503, "_fertig_lesen", lambda lauf: list(self.fertig)),
                  mock.patch.object(s503, "_vol_holen", lambda p: json.dumps({"woerter": [], "info": {}}).encode()
                                    if p.endswith(".json") else b"WAV" + p.split("/")[-1][:-4].encode()),
                  mock.patch.object(s503, "LIEFER_TAKT_S", 0),
                  mock.patch.object(s503.subprocess, "Popen", popen),
                  mock.patch.object(SP, "modal_platz", contextlib.nullcontext),
                  mock.patch.object(s503.usage_log, "log_gpu", lambda *a, **k: None)):
            p.start()
            self.addCleanup(p.stop)
        self.bloecke = [{"key": f"b{k}", "ids": [f"b{k}"], "text": f"Block {k}"} for k in range(3)]

    def test_jeder_block_einmal_und_frueh(self):
        bdir, gemeldet = os.path.join(self.tmp.name, "bl"), []

        def geliefert(key, x):
            gemeldet.append((key, self.procs[0].returncode))                # None = Lauf laeuft noch
            with open(x[0], "rb") as f:
                self.assertEqual(f.read(), b"WAVk_" + key.encode())
        with contextlib.redirect_stdout(io.StringIO()):
            erg, ber = s503.modal_stapel("w", "de", self.bloecke, {"stimme": "x"}, bdir=bdir, geliefert=geliefert)
        self.assertTrue(self.lauf)                                          # jobs.json traegt die Lauf-Kennung
        self.assertEqual([k for k, _ in gemeldet], ["b0", "b1", "b2"])
        self.assertTrue(all(rc is None for _, rc in gemeldet))
        self.assertEqual(sorted(erg), ["b0", "b1", "b2"])
        self.assertTrue(all(x[2]["gpu"] == "H100" for x in erg.values()))  # am Ende nachgetragen
        self.assertEqual(os.listdir(os.path.join(self.procs[0].d, "out")), [])   # keine doppelten Dateien

    def test_ohne_abholung_kein_lauf_kennung(self):
        laeufe = []
        with mock.patch.object(s503.subprocess, "run", lambda cmd, cwd=None: laeufe.append(cmd) or
                               types.SimpleNamespace(returncode=0)), contextlib.redirect_stdout(io.StringIO()):
            s503.modal_stapel("w", "de", self.bloecke, {"stimme": "x"}, bdir=os.path.join(self.tmp.name, "bl"))
        d = os.path.join(self.tmp.name, "gpu_fish", s503.paket_name("w", "de"))
        with open(os.path.join(d, "jobs.json"), encoding="utf-8") as f:
            self.assertNotIn("lauf", json.load(f))
        self.assertEqual(len(laeufe), 1)


class Fn:
    """Whisper-Funktion auf Modal: merkt Autoscaler-Einstellungen und belegte Plaetze je Aufruf."""
    def __init__(self):
        self.skala, self.belegt, self.stuecke = [], [], []

    def update_autoscaler(self, **kw):
        self.skala.append(kw)

    def map(self, stuecke):
        for st in stuecke:
            self.stuecke.append(len(st))
            self.belegt.append(G.stand()["modal"]["belegt"])
            yield {a["key"]: {"top": "de", "p": 1.0, "text": "ok", "dauer": 1.0} for a in st}


class Warm(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.fn, self.gebucht, self.app_fehler = Fn(), [], None

        @contextlib.contextmanager
        def run():
            if self.app_fehler:
                raise self.app_fehler
            yield
        modul = types.SimpleNamespace(app=types.SimpleNamespace(run=run), pruefen=self.fn)
        for p in (mock.patch.object(config, "GRENZEN_DIR", tmp.name),
                  mock.patch.object(config, "GRENZEN", {"modal": {"gleichzeitig": 10, "ttl_s": 60}}),
                  mock.patch.dict(sys.modules, {"gpu_sprache.sprache_modal": modul}),
                  mock.patch.object(SP, "_modal_vermerk", lambda *a: None),
                  mock.patch.object(s520, "_wav16", lambda p: b""),
                  mock.patch.object(s520.usage_log, "log_laeufe", lambda *a, **k: 0.0),
                  mock.patch.object(M.usage_log, "log_gpu", lambda *a, **k: self.gebucht.append((a, k)))):
            p.start()
            self.addCleanup(p.stop)
        self.jobs = [(f"s{k}", "x.wav", "Text") for k in range(5)]

    def test_warm_hoeren_und_freigeben(self):
        h = M.Hoerer("w", "de", "modal")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertTrue(h.vorwaermen())
            out = h.hoeren(self.jobs)
            h._warm["seit"] -= 100                                           # 100 s warm, davon kaum gerechnet
            h.schliessen()
        self.assertEqual(sorted(out), [f"s{k}" for k in range(5)])
        self.assertEqual(self.fn.skala[0], {"min_containers": M.HOER_GPUS, "max_containers": M.HOER_GPUS})
        self.assertEqual(self.fn.skala[-1], {"min_containers": 0})
        self.assertEqual(self.fn.stuecke, [3, 2])                           # auf beide warmen Container verteilt
        self.assertEqual(set(self.fn.belegt), {M.HOER_GPUS})                # Plaetze gehalten, keine weiteren
        self.assertEqual(G.stand()["modal"]["belegt"], 0)
        (a, k), = self.gebucht
        self.assertEqual(k["extra"]["art"], "whisper-warm")
        self.assertAlmostEqual(a[2], M.HOER_GPUS * 100, delta=5)

    def test_vorwaermen_scheitert_dann_normal(self):
        self.app_fehler = RuntimeError("keine GPU")
        h, normal = M.Hoerer("w", "de", "modal"), []
        with mock.patch.object(s520, "sprache", lambda jobs, *a, **k: normal.append(len(jobs)) or {}), \
                contextlib.redirect_stdout(io.StringIO()):
            h.vorwaermen()
            h.hoeren(self.jobs)
            h.schliessen()
        self.assertEqual(normal, [5])
        self.assertEqual(G.stand()["modal"]["belegt"], 0)

    def test_cpu_und_mock_nie_warm(self):
        self.assertFalse(M.Hoerer("w", "de", "cpu").vorwaermen())
        self.assertEqual(M.Hoerer("w", "de", "cpu").warm_kosten(600), 0.0)
        self.assertAlmostEqual(M.Hoerer("w", "de", "modal").warm_kosten(3600),
                               M.HOER_GPUS * float(config.MODAL_L4_USD_H))


class WarmLauscher(Lauscher):
    def __init__(self, beim_warm=None):
        self.verlauf, self.beim_warm, self.n = [], beim_warm, None

    def warm_kosten(self, sek, n=2):
        self.kosten_arg = (sek, n)
        return 0.5

    def vorwaermen(self, n=None):
        self.verlauf.append("warm")
        self.n = n
        if self.beim_warm:
            self.beim_warm()

    def schliessen(self):
        self.verlauf.append("zu")

    def hoeren(self, jobs):
        self.verlauf.append("hoeren")
        return super().hoeren(jobs)


class Stage(Basis):
    def lauf(self, motor, ohr, hoerer, **kw):
        with mock.patch.object(M, "motor_fuer", lambda *a: motor), mock.patch.object(M, "Ausrichter", lambda *a: ohr), \
                mock.patch.object(M, "Hoerer", lambda *a: hoerer), contextlib.redirect_stdout(io.StringIO()):
            return {g.scope: {**g.ergebnis, "metriken": g.metriken} for g in P.run("w", wer="test", **kw)}

    def test_warm_mit_fish_start_zu_vor_hoerspiel(self):
        self.werk(produkte=HOERBUCH)
        mo, hoerer = LieferSprecher(), WarmLauscher()
        mo.dauer_s = lambda bl: 100.0
        self.lauf(mo, Ohr(mo), hoerer, sprachen=["de"])
        self.assertEqual(hoerer.verlauf[0], "warm")
        self.assertEqual(hoerer.verlauf[-1], "zu")
        self.assertIn("hoeren", hoerer.verlauf)

    def test_warmkosten_in_schaetzung(self):
        self.werk(produkte=HOERBUCH)
        mo, hoerer = LieferSprecher(), WarmLauscher()
        mo.dauer_s = lambda bl: 100.0
        k = self.lauf(mo, Ohr(mo), hoerer, sprachen=["de"], trocken=True)["de:hoerbuch"]["metriken"]["kosten"]
        self.assertEqual(k["pruefung"], round(0.5 * P.PUFFER, 4))
        self.assertEqual(hoerer.verlauf, [])                                # trocken: nichts gestartet

    def test_viele_saetze_spaet_und_mehr_container(self):
        self.werk(produkte=HOERBUCH)
        mo = LieferSprecher()
        mo.dauer_s = lambda bl: 100.0
        hoerer = WarmLauscher(beim_warm=lambda: stand.append(len(mo.lieferungen)))
        stand = []
        with mock.patch.object(M, "warm_spaet", lambda n: True), mock.patch.object(M, "warm_zahl", lambda n: 4):
            self.lauf(mo, Ohr(mo), hoerer, sprachen=["de"])
        self.assertEqual(hoerer.n, 4)
        self.assertEqual(hoerer.verlauf.count("warm"), 1)
        self.assertGreater(stand[0], 0)                                     # erst, als schon Bloecke fertig waren

    def test_spaet_kosten_nur_vorlauf(self):
        self.werk(produkte=HOERBUCH)
        mo, hoerer = LieferSprecher(), WarmLauscher()
        mo.dauer_s = lambda bl: 1000.0
        with mock.patch.object(M, "warm_spaet", lambda n: True), mock.patch.object(M, "warm_zahl", lambda n: 5):
            self.lauf(mo, Ohr(mo), hoerer, sprachen=["de"], trocken=True)
        self.assertEqual(hoerer.kosten_arg, (M.WARM_VORLAUF_S, 5))

    def test_ohne_lieferung_nicht_warm(self):
        self.werk(produkte=HOERBUCH)
        mo, hoerer = Sprecher("stapel"), WarmLauscher()
        self.lauf(mo, Ohr(mo), hoerer, sprachen=["de"])
        self.assertNotIn("warm", hoerer.verlauf)


import test_s500_hoerspiel as THS                               # noqa: E402


class HoerspielLauscher(THS.Lauscher):
    def __init__(self, verlauf, *a):
        super().__init__(*a)
        self.verlauf = verlauf

    def warm_kosten(self, sek, n=2):
        self.verlauf.append(("warm_kosten", round(sek)))
        return 1.0

    def vorwaermen(self, n=None):
        self.verlauf.append("warm")

    def schliessen(self):
        self.verlauf.append("zu")

    def hoeren(self, jobs):
        if jobs:
            self.verlauf.append("hoeren")
        return super().hoeren(jobs)


class HoerspielWarm(THS.Basis):
    """Hoerspielpruefung: Whisper warm ab Beginn der Stimmwandlung, frei nach dem Hoerspiel (CK: „Ja, einbauen")."""
    def lauf_mit(self, lokal_unter, **kw):
        self.verlauf, verlauf = [], None
        verlauf = self.verlauf

        class VC(THS.ModalVC):
            def __call__(self, cmd, *a, **k):
                if "gpu_overlay/vc_modal.py" in cmd:
                    verlauf.append("vc")
                return super().__call__(cmd, *a, **k)
        with mock.patch.object(config, "MODAL_LOKAL_UNTER", lokal_unter, create=True):
            return self.lauf(lauscher=HoerspielLauscher(self.verlauf), vc=VC(), **kw)

    def test_warm_vor_der_stimmwandlung(self):
        self.lauf_mit(0)
        v = [x for x in self.verlauf if isinstance(x, str)]
        hs = v[v.index("vc") - 1:]                                          # ab dem Hoerspiel
        self.assertEqual(hs[0], "warm")
        self.assertLess(hs.index("vc"), hs.index("hoeren"))
        self.assertEqual(hs[-1], "zu")
        self.assertEqual(v.count("warm"), 1)                                # Hoerbuch ohne liefernden Motor: nicht warm

    def test_kleiner_lauf_bleibt_lokal(self):
        self.lauf_mit(20)
        self.assertNotIn("warm", self.verlauf)
        self.assertNotIn(("warm_kosten", 0), self.verlauf)

    def test_warmkosten_in_schaetzung(self):
        with mock.patch.dict(P.REGLER_STD, {"budget": 0.0}):
            g = self.lauf_mit(0, trocken=True)[1]
        self.assertGreaterEqual(g.metriken["kosten"]["hoerspiel"], P.PUFFER * 1.0)
        sek = [x[1] for x in self.verlauf if isinstance(x, tuple)]
        self.assertTrue(sek and all(s >= THS.s511.LADEZEIT_S for s in sek))     # Wandzeit der VC mit Ladezeit
        self.assertNotIn("warm", self.verlauf)                              # trocken: nichts gestartet


class Zahl(unittest.TestCase):
    def test_warm_zahl_und_zeitpunkt(self):
        self.assertEqual([M.warm_zahl(n) for n in (0, 164, 900, 1940, 5000)], [2, 2, 3, 5, 5])
        self.assertEqual([M.warm_spaet(n) for n in (164, 1000, 1230, 1940)], [False, False, True, True])
        self.assertLessEqual(1 + M.FA_CONTAINER_MAX + M.HOER_WARM_MAX, 10)       # Fish + Wortzeiten + warm
        from pipeline import s511_vc_fish as s511
        self.assertLessEqual(s511.VC_MAX_TEILE + M.HOER_WARM_MAX, 10)             # Stimmwandlung + warm


class HoerspielSpaet(HoerspielWarm):
    def lauf_mit(self, lokal_unter, **kw):
        with mock.patch.object(M, "warm_spaet", lambda n: True):
            return super().lauf_mit(lokal_unter, **kw)

    def test_warm_vor_der_stimmwandlung(self):                             # hier: erst nach der Stimmwandlung
        self.lauf_mit(0)
        v = [x for x in self.verlauf if isinstance(x, str)]
        hs = v[v.index("vc"):]
        self.assertEqual(hs[:2], ["vc", "warm"])
        self.assertLess(hs.index("warm"), hs.index("hoeren"))
        self.assertEqual(hs[-1], "zu")

    def test_warmkosten_in_schaetzung(self):
        with mock.patch.dict(P.REGLER_STD, {"budget": 0.0}):
            self.lauf_mit(0, trocken=True)
        self.assertIn(("warm_kosten", M.WARM_VORLAUF_S), self.verlauf)


class WarmZweimal(Warm):
    def test_nach_schliessen_wieder_warm(self):
        h = M.Hoerer("w", "de", "modal")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertTrue(h.vorwaermen())
            self.assertFalse(h.vorwaermen())                                # schon warm: kein zweiter Start
            h.schliessen()
            self.assertTrue(h.vorwaermen())                                 # Hoerspiel nach dem Hoerbuch
            h.schliessen()
        self.assertEqual([k.get("min_containers") for k in self.fn.skala], [2, 0, 2, 0])
        self.assertEqual(G.stand()["modal"]["belegt"], 0)


if __name__ == "__main__":
    unittest.main()
