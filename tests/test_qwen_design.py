"""410 Qwen-Design je Figur (pipeline/qwen_design.py, CK 28.11.2026).  cd tests; py -3.11 -m unittest test_qwen_design"""
import json, math, os, struct, sys, unittest, wave

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import test_s410 as B  # noqa: E402
from config import config  # noqa: E402
from pipeline import eu_modus, qwen_design as QD, s410_casting as P, voice_registry as vr  # noqa: E402


def sinus(pfad, hz, sek=1.0, sr=24000):
    with wave.open(pfad, "w") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(b"".join(struct.pack("<h", int(8000 * math.sin(2 * math.pi * hz * i / sr)))
                               for i in range(int(sek * sr))))


class TQwenDesign(unittest.TestCase):
    setUp, tearDown, werk, lauf = B.T410.setUp, B.T410.tearDown, B.T410.werk, B.T410.lauf

    def _modal_fake(self, f0=110):
        laeufe = []

        def fake(werk, paket, jobs):
            laeufe.append((werk, paket, jobs))
            out = os.path.join(config.BASE_DIR, "gpu_qwen", paket, "out")
            os.makedirs(out, exist_ok=True)
            for j in jobs["design"] + jobs["klon"]:
                if j["key"] in self.auslassen:                        # Clip kam nicht zurueck
                    continue
                sinus(os.path.join(out, j["key"] + ".wav"), f0)
                with open(os.path.join(out, j["key"] + ".emb.json"), "w") as f:
                    json.dump([1.0, 0.5, float(j["seed"])], f)
            return out
        self.auslassen = set()
        self._alt_modal, QD._modal = QD._modal, fake
        self.addCleanup(setattr, QD, "_modal", self._alt_modal)
        return laeufe

    def test_jobs_je_sprache_eigene_referenz(self):
        p = QD.prompt_voll("A calm old man with a deep, warm voice, speaking slowly.")
        self.assertIn("studio recording", p)
        j = QD.jobs_bauen(p, [11, 22])
        self.assertEqual([x["key"] for x in j["design"]], ["s11_de", "s22_de"])
        self.assertEqual([x["language"] for x in j["design"]], ["German", "German"])
        self.assertEqual([(x["key"], x["ref"], x["language"]) for x in j["klon"]],
                         [("s11_en", "s11_de", "English"), ("s22_en", "s22_de", "English")])
        self.assertTrue(j["klon"][0]["text"].startswith("The North Wind"))
        with self.assertRaises(ValueError):
            QD.prompt_voll("zu kurz")
        self.assertNotEqual(QD.paket_name("w", "Erzaehler", p, [11]), QD.paket_name("w", "Erzaehler", p + "x", [11]))

    def test_entwerfen_uebernehmen_besetzt_erzaehler(self):
        self.assertEqual(self.lauf().ergebnis["ergebnis"], "auto")           # Bestand herr_a (Gemini-Fixture)
        P.VC_QUELLEN = ("qwen",)                                              # ab jetzt echte Sperre
        laeufe = self._modal_fake(f0=110)
        d = QD.entwerfen("w", QD.ERZAEHLER, "A calm old man with a deep, warm voice, speaking slowly.", [11, 22],
                         wer="CK")
        self.assertEqual(len(laeufe), 1)
        self.assertEqual(d["fehlt"], [])
        self.assertEqual([c["seed"] for c in d["clips"]], [11, 22])
        self.assertTrue(all(c["de"].endswith("s%d_de.wav" % c["seed"]) and c["en"] for c in d["clips"]))
        self.assertAlmostEqual(d["clips"][0]["f0_de"], 110, delta=3)
        self.assertEqual(QD.lesen("w", QD.ERZAEHLER)["paket"], d["paket"])

        name, rc = QD.uebernehmen("w", QD.ERZAEHLER, 22, wer="CK")
        self.assertEqual(name, "m_mittel_01")                                 # Erzaehler-Steckbrief m, 110 Hz
        ordner = os.path.join(vr.STIMMEN_DIR, name)
        for f in ("klon_de.wav", "klon_en.wav", "hoerprobe.wav", "steckbrief.json"):
            self.assertTrue(os.path.exists(os.path.join(ordner, f)), f)
        s = vr.laden()[name]
        self.assertEqual((vr.quelle(s), s["casting"], s["seed"]), ("qwen", "hoertest", 22))
        self.assertEqual(s["herkunft_410"]["figur"], QD.ERZAEHLER)
        self.assertEqual(rc, 0)
        e = P.laden("w")["rollen"]["de"]["basic"]["erzaehler"]
        self.assertEqual(e["stimme"], name)
        self.assertEqual(e["referenz"], f"stimmen_archiv/{name}/klon_de.wav")
        self.assertEqual(QD.lesen("w", QD.ERZAEHLER)["uebernommen"]["name"], name)
        name2, _rc = QD.uebernehmen("w", QD.ERZAEHLER, 11, wer="CK", besetzen=False)
        self.assertEqual(name2, "m_mittel_02")                                # naechste freie Nummer
        QD.verwerfen("w", QD.ERZAEHLER)
        self.assertIsNone(QD.lesen("w", QD.ERZAEHLER))
        self.assertIn(name, vr.laden())                                       # Archiv bleibt

    def test_uebernehmen_braucht_beide_sprachen(self):
        self._modal_fake()
        self.auslassen = {"s11_en"}
        d = QD.entwerfen("w", QD.ERZAEHLER, "A calm old man with a deep, warm voice, speaking slowly.", [11], wer="CK")
        self.assertEqual(d["fehlt"], ["s11_en"])
        with self.assertRaises(ValueError):
            QD.uebernehmen("w", QD.ERZAEHLER, 11, wer="CK")
        self.assertFalse(os.path.exists(os.path.join(vr.STIMMEN_DIR, "m_mittel_01")))

    def test_rechte_vor_kosten_und_archiv(self):
        laeufe = self._modal_fake()
        with self.assertRaises(PermissionError):
            QD.entwerfen("w", QD.ERZAEHLER, "A calm old man with a deep, warm voice.", [11], wer="fremd")
        self.assertEqual(laeufe, [])
        QD.entwerfen("w", QD.ERZAEHLER, "A calm old man with a deep, warm voice.", [11], wer="CK")
        n = len(vr.laden())
        with self.assertRaises(PermissionError):
            QD.uebernehmen("w", QD.ERZAEHLER, 11, wer="fremd")
        self.assertEqual(len(vr.laden()), n)

    def test_eu_werk_ohne_eu_region_kein_modal(self):
        self.werk(extra={"modus": "eu"})
        alt_run, alt_reg = QD.subprocess.run, getattr(config, "MODAL_REGION", "us")
        QD.subprocess.run = lambda *a, **k: self.fail("Modal darf nicht starten")
        config.MODAL_REGION = "us"
        try:
            with self.assertRaises(eu_modus.EUModusSperre):
                QD._modal("w", "w410_test", QD.jobs_bauen(QD.prompt_voll("A calm old man with a deep voice."), [11]))
        finally:
            QD.subprocess.run, config.MODAL_REGION = alt_run, alt_reg

    def test_cockpit_argv(self):
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "cockpit"))
        import werk_api as W
        a = W._m410_argv("w", {"qwen_design": {"art": "entwerfen", "figur": "Erzaehler",
                                               "prompt": "A calm old man with a deep, warm voice."}}, "test")
        self.assertEqual(a[1:6], ["-m", "pipeline.qwen_design", "w", "entwerfen", "Erzaehler"])
        self.assertTrue(any(x.startswith("--prompt=") and "studio recording" in x for x in a))
        a = W._m410_argv("w", {"qwen_design": {"art": "uebernehmen", "figur": "Alice", "seed": 22}}, "test")
        self.assertIn("--seed=22", a)
        with self.assertRaises(ValueError):
            W._m410_argv("w", {"qwen_design": {"art": "entwerfen", "figur": "Niemand", "prompt": "x" * 30}}, "test")
        with self.assertRaises(ValueError):
            W._m410_argv("w", {"qwen_design": {"art": "loeschen", "figur": "Alice"}}, "test")


if __name__ == "__main__":
    unittest.main()
