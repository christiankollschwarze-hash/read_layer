"""Stage 550 Klangteppich.  py -3.11 -m unittest tests.test_s550   (kein fal.ai-Aufruf: ERZEUGER/LLM sind Mocks)"""
import json, os, shutil, sys, tempfile, unittest, wave

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from config import config
from pipeline import status as S
from pipeline import s550_klangteppich as T


def rauschen_wav(ziel, sek=10, sr=24000):
    os.makedirs(os.path.dirname(ziel), exist_ok=True)
    x = (np.random.default_rng(1).normal(0, 0.2, sek * sr) * 32767).astype("<i2")
    with wave.open(ziel, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(sr); w.writeframes(x.tobytes())


class Bestellt:
    def __init__(self, zusatz=True):
        self.produkte = [{"sprache": "de", "inhalt": "hoerspiel", "stufe": "drama", "kanaele": ["taella"],
                          "zusatz": ["sound_carpet"] if zusatz else []}]
        self.sprachen = ["de"]


class T550(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.r = self.tmp.name
        self.alt = (config.book_dir, config.work_dir, config.RUN_MODE, T.ERZEUGER, T.LLM, T.bestellung.lesen,
                    T.kapitel_zeitachse, S.zustand, config.TEPPICH)
        config.TEPPICH = {**config.TEPPICH, "min_szene_s": 20.0}       # Testszenen sind 45 s lang
        config.book_dir = lambda b: os.path.join(self.r, b)
        config.work_dir = lambda b: os.makedirs(os.path.join(self.r, b, "work"), exist_ok=True) or os.path.join(self.r, b, "work")
        config.RUN_MODE = "live"
        self.erzeugt = []
        T.ERZEUGER = lambda s, ziel: (self.erzeugt.append(s["id"]), rauschen_wav(ziel))
        self.achse = {"c001": [(f"c001_{i:05d}_s", i * 3.0, i * 3.0 + 2.5) for i in range(30)],
                      "c002": [(f"c002_{i:05d}_s", i * 3.0, i * 3.0 + 2.5) for i in range(30)]}
        T.kapitel_zeitachse = lambda werk, lg, spur, d400=None, b=None: (self.achse, [], [])
        T.bestellung.lesen = lambda w: Bestellt()
        S.zustand = lambda *a, **k: "frei"
        T.LLM = lambda p: json.dumps({"scenes": [
            {"from": 1, "to": 15, "place_en": "garden", "daytime_en": "morning", "mood_en": "calm", "sounds_en": "birds, wind"},
            {"from": 16, "to": 30, "place_en": "kitchen", "daytime_en": "evening", "mood_en": "warm", "sounds_en": "clock, kettle"}]})
        os.makedirs(os.path.join(self.r, "w", "work"), exist_ok=True)

    def tearDown(self):
        (config.book_dir, config.work_dir, config.RUN_MODE, T.ERZEUGER, T.LLM, T.bestellung.lesen,
         T.kapitel_zeitachse, S.zustand, config.TEPPICH) = self.alt
        self.tmp.cleanup()

    def test_pruefen_schliesst_luecken(self):
        r = T._pruefen([{"from": 1, "to": 5}, {"from": 8, "to": 10}], 12)
        self.assertEqual([(s["from"], s["to"]) for s in r], [(1, 7), (8, 12)])
        self.assertIsNone(T._pruefen([{"x": 1}], 5))

    def test_prompt_ohne_namen_mit_pflichtsatz(self):
        p = T.prompt_bauen({"ort": "garden", "tageszeit": "morning", "geraeusche": "birds, wind"})
        self.assertIn("No music, no melody, no drums, no intelligible speech", p)
        self.assertTrue(p.startswith("Garden, morning."))

    def test_stoppliste_geraeusche(self):
        """CK 17.12.2026: Musik, Stimme, Handlung fallen aus dem Prompt (Beispiele aus Amok)."""
        bleibt, weg = T.geraeusche_filtern("servants' soft footsteps, watch ticking, crowd rustle, dance music from adjoining room, "
                                           "glasses at buffet, ceiling fans")
        self.assertEqual(weg, ["dance music from adjoining room"])
        self.assertNotIn("music", bleibt)
        _, weg = T.geraeusche_filtern("hesitant servant footsteps, door movement, muffled sobbing, harbor water at night")
        self.assertEqual(weg, ["muffled sobbing"])
        _, weg = T.geraeusche_filtern("labored breathing, piano scales, distant singing, door slam, approaching police boots, "
                                      "low laughter, crystal glasses, single bell")
        self.assertEqual(weg, ["labored breathing", "piano scales", "distant singing", "door slam", "approaching police boots",
                               "low laughter"])
        p = T.prompt_bauen({"ort": "hotel lounge", "tageszeit": "night", "geraeusche": "piano scales, creaking armchairs"})
        self.assertEqual(p, "Hotel lounge, night. Ambient sounds: creaking armchairs. " + T.PROMPT_ENDE)

    def test_kurze_szenen_anhaengen(self):
        achse = [(f"c001_{i:05d}_s", i * 10.0, i * 10.0 + 9.0) for i in range(21)]      # 10 s je Satz
        roh = [{"from": 1, "to": 2, "place_en": "a"}, {"from": 3, "to": 12, "place_en": "b"},
               {"from": 13, "to": 14, "place_en": "c"}, {"from": 15, "to": 21, "place_en": "d"}]
        r = T.kurze_anhaengen(roh, achse, 60.0)
        self.assertEqual([(x["from"], x["to"], x["place_en"]) for x in r], [(1, 14, "b"), (15, 21, "d")])
        self.assertEqual(len(T.kurze_anhaengen(roh[:1], achse, 600.0)), 1)                # Kapitel kuerzer: bleibt eine Szene
        self.assertEqual(T.kurze_anhaengen(roh, achse, 0.0), roh)

    def test_loop_laenge_und_ducking(self):
        x = np.ones((T.SR * 5, 2), np.float32) * 0.1
        self.assertEqual(len(T.loopen(x, T.SR * 17, 3.0)), T.SR * 17)
        rg = {"ducking_db": -8.0}
        k = T.ducking_kurve(T.SR * 10, [(2, 4)], rg)
        self.assertAlmostEqual(float(k[0]), 1.0, 3)
        self.assertLess(float(k[int(3.9 * T.SR)]), 0.5)
        self.assertGreater(float(k[int(9.9 * T.SR)]), 0.9)

    def test_lauf_szenen_clips_mix_gate(self):
        g = T.run("w", "t", freigabe=True)
        self.assertEqual(len(g), 1)
        doc = json.load(open(T.pfad_szenen("w"), encoding="utf-8"))
        self.assertEqual([s["id"] for s in doc["szenen"]], ["c001_s01", "c001_s02", "c002_s01", "c002_s02"])
        self.assertEqual(len(self.erzeugt), 4)
        for kid in ("c001", "c002"):
            p = os.path.join(T.ausgabe_dir("w", "de", "hoerspiel"), f"550_teppich_{kid}.wav")
            with wave.open(p) as w:
                self.assertAlmostEqual(w.getnframes() / w.getframerate(), 29 * 3.0 + 2.5, 2)
        self.assertEqual(g[0].ergebnis["ergebnis"], "mensch")      # Szenenschnitt + Hoerprobe immer Mensch
        # zweiter Lauf: keine neuen Clips, Mix aktuell
        self.erzeugt.clear()
        T.run("w", "t", freigabe=True)
        self.assertEqual(self.erzeugt, [])

    def test_ohne_freigabe_keine_clips(self):
        g = T.run("w", "t")
        self.assertEqual(self.erzeugt, [])
        self.assertEqual(g[0].ergebnis["ergebnis"], "stopp")      # Clip je Szene fehlt

    def test_520_aendert_sich_nur_zeiten_clips_bleiben(self):
        T.run("w", "t", freigabe=True)
        self.erzeugt.clear()
        self.achse["c001"] = [(t, a, b + 0.5) if i == 3 else (t, a + (0.5 if i > 3 else 0), b + (0.5 if i >= 3 else 0))
                              for i, (t, a, b) in enumerate(self.achse["c001"])]
        T.run("w", "t", freigabe=True)
        self.assertEqual(self.erzeugt, [])

    def test_szene_aus_und_prompt_manuell(self):
        T.run("w", "t", freigabe=True)
        T.aendern("w", "t", szene_an={"c001_s02": False}, prompts={"c001_s01": "Custom birds. No music."})
        self.erzeugt.clear()
        T.run("w", "t", freigabe=True)
        doc = json.load(open(T.pfad_szenen("w"), encoding="utf-8"))
        s = {x["id"]: x for x in doc["szenen"]}
        self.assertFalse(s["c001_s02"]["an"])
        self.assertEqual(s["c001_s01"]["prompt"], "Custom birds. No music.")
        self.assertEqual(self.erzeugt, ["c001_s01"])               # nur die geaenderte Szene kostet neu

    def test_einmischen_und_app_daten(self):
        T.run("w", "t", freigabe=True)
        S.zustand = lambda *a, **k: "frei"
        tp = T.teppich_fuer("w", "de", spur="hoerspiel")
        self.assertEqual(set(tp), {"c001", "c002"})
        y = np.zeros(24000 * 5, np.float32)
        y2 = T.einmischen(y, tp["c001"], 24000)
        self.assertEqual(len(y2), len(y))
        self.assertGreater(float(np.abs(y2).max()), 0.0)
        self.assertEqual(float(np.abs(y).max()), 0.0)                # Sprache selbst bleibt unveraendert
        ad = T.app_daten("w", "de")
        self.assertEqual(len(ad["szenen"]), 4)
        self.assertEqual(T.szene_von(ad["szenen"], "c001_00003_s"), "c001_s01")
        self.assertEqual(T.szene_von(ad["szenen"], "c002_00020_s"), "c002_s02")
        S.zustand = lambda *a, **k: "mensch"
        self.assertEqual(T.teppich_fuer("w", "de", spur="hoerspiel"), {})
        self.assertIsNone(T.app_daten("w", "de"))

    def test_app_daten_leiser_clip_wird_angehoben(self):
        T.run("w", "t", freigabe=True)
        S.zustand = lambda *a, **k: "frei"
        rg, alt = T.regler("w"), T.clip_rms_db
        ziel = T.CLIP_RMS_DB + rg["pegel_db"] + rg["ducking_db"]
        try:
            for rms, gain, hoch in ((ziel + 10, -10.0, 0.0), (ziel, 0.0, 0.0), (ziel - 7.2, 0.0, 7.2), (-120.0, 0.0, T.ANHEBEN_MAX_DB)):
                T.clip_rms_db = lambda p, r=rms: r
                z = T.app_daten("w", "de")["szenen"][0]
                self.assertAlmostEqual(z["gain_db"], gain); self.assertAlmostEqual(z["anheben_db"], hoch)
        finally:
            T.clip_rms_db = alt

    def test_hoerspiel_ohne_hoerbuch_teppich(self):
        """CK 30.11.2026: Hoerspiel bestellt -> Teppich nur in der Hoerspiel-Spur, Hoerbuch bleibt ohne."""
        T.bestellung.lesen = lambda w: type("B", (), {"produkte": [
            {"sprache": "de", "inhalt": "hoerbuch", "stufe": "basic", "kanaele": ["taella", "extern"], "zusatz": ["sound_carpet"]},
            {"sprache": "de", "inhalt": "hoerspiel", "stufe": "drama", "kanaele": ["taella"], "zusatz": ["sound_carpet"]}]})()
        aufrufe = []
        T.kapitel_zeitachse = lambda werk, lg, spur, d400=None, b=None: (aufrufe.append(spur) or self.achse, [], [])
        T.run("w", "t", freigabe=True)
        self.assertEqual(set(aufrufe), {"hoerspiel"})
        self.assertEqual(T.teppich_spuren(T.bestellung.lesen("w")), {"de": ["hoerspiel"]})
        self.assertTrue(os.path.exists(os.path.join(T.ausgabe_dir("w", "de", "hoerspiel"), "550_teppich_c001.wav")))
        self.assertFalse(os.path.exists(T.ausgabe_dir("w", "de", "hoerbuch")))
        S.zustand = lambda *a, **k: "frei"
        self.assertEqual(T.teppich_fuer("w", "de"), {})              # 650 (Hoerbuch extern) mischt nichts ein

    def test_hoerbuch_allein_mit_teppich(self):
        T.bestellung.lesen = lambda w: type("B", (), {"produkte": [
            {"sprache": "de", "inhalt": "hoerbuch", "stufe": "basic", "kanaele": ["taella"], "zusatz": ["sound_carpet"]}]})()
        self.assertEqual(T.teppich_spuren(T.bestellung.lesen("w")), {"de": ["hoerbuch"]})

    def test_nicht_bestellt_aendert_nichts(self):
        T.bestellung.lesen = lambda w: Bestellt(zusatz=False)
        self.assertEqual(T.run("w", "t"), [])
        self.assertFalse(os.path.exists(T.pfad_szenen("w")))

    def test_mock_ruft_kein_fal(self):
        config.RUN_MODE = "mock"
        T.ERZEUGER = None
        T.run("w", "t")
        self.assertTrue(os.path.exists(os.path.join(T.clip_dir("w"), json.load(open(T.pfad_szenen("w")))["szenen"][0]["clip"])))


class Neu:
    """Werk der neuen Audio-Produktion (audio_produktion "neu"), Hoerbuch DE mit Teppich."""
    def __init__(self, art="neu"):
        self.roh = {"audio_produktion": art}
        self.produkte = [{"sprache": "de", "inhalt": "hoerbuch", "stufe": "basic", "kanaele": ["taella", "extern"],
                          "zusatz": ["sound_carpet"]}]
        self.sprachen = ["de"]


class T550Neu(unittest.TestCase):
    """17.12.2026: 550 an der Weiche – Zeiten aus 500_produktion_<lg>, Gate 500 je <lg>:<spur>, Ruecksprung 500."""
    def setUp(self):
        T550.setUp(self)
        T.bestellung.lesen = lambda w: Neu()

    def tearDown(self):
        T550.tearDown(self)

    def _werk_500(self, art="neu"):
        """400_regie mit 3 Saetzen in c001 (Pause 500 ms nach dem ersten) + Endfassung in 500_produktion_de."""
        from pipeline import manifest as M
        T.kapitel_zeitachse = self.alt[6]
        ids = ["c001_00001_s", "c001_00002_s", "c001_00003_s"]
        d400 = {"content": {t: {"type": "s", "de": f"Satz {i}."} for i, t in enumerate(ids)},
                "production": {"sprechtext": {t: {"de": f"Satz {i}."} for i, t in enumerate(ids)},
                               "pause_after_ms": {ids[0]: {"de": 500}}}}
        m = M.Manifest("w", "500_produktion_de", stage="500")
        for t, sek in zip(ids, (2, 3, 1)):
            ziel = os.path.join(self.r, "w", "fassungen", "de", "500", f"{t}.wav")
            rauschen_wav(ziel, sek=sek)
            m.setzen(f"hoerbuch/{t}", "e", datei=ziel, woerter=[])
        M.json_atomar(m.pfad, m.d, indent=1)
        return d400, Neu(art)

    def test_zeitachse_aus_500(self):
        d400, b = self._werk_500()
        achse, fehlt, mocks = T.kapitel_zeitachse("w", "de", "hoerbuch", d400, b=b)
        self.assertEqual((fehlt, mocks), ([], []))
        self.assertEqual(achse["c001"], [("c001_00001_s", 0.0, 2.0), ("c001_00002_s", 2.5, 5.5), ("c001_00003_s", 5.5, 6.5)])
        # Altkette liest die 500-Endfassung nicht (dort fehlt 520_pruefung_de -> alle Saetze fehlen)
        achse, fehlt, _ = T.kapitel_zeitachse("w", "de", "hoerbuch", d400, b=Neu("alt"))
        self.assertEqual((achse, len(fehlt)), ({}, 3))

    def test_gate_500_je_spur(self):
        gesehen = []
        S.zustand = lambda w, st, scope=None, d=None: (gesehen.append((st, scope)), "frei" if st == "500" else "offen")[1]
        g = T.run("w", "t", freigabe=True)
        self.assertIn(("500", "de:hoerbuch"), gesehen)
        self.assertNotIn("520", [s for s, _ in gesehen])          # 520 gibt es bei "neu" nicht
        self.assertEqual(g[0].ergebnis["ergebnis"], "mensch")
        self.assertIn("gate_500_hoerbuch", [p["name"] for p in g[0].pruefungen])

    def test_ruecksprung_500(self):
        S.zustand = lambda w, st, scope=None, d=None: "mensch" if st == "500" else "frei"
        g = T.run("w", "t", freigabe=True)
        self.assertEqual(g[0].ergebnis["ergebnis"], "stopp")
        self.assertEqual(g[0].ergebnis["ruecksprung"], "500")
        self.assertEqual(self.erzeugt, [])
        S.zustand = lambda *a, **k: "frei"                         # Endfassung unvollstaendig -> ebenfalls 500
        T.kapitel_zeitachse = lambda werk, lg, spur, d400=None, b=None: (self.achse, ["c003_00001_s"], [])
        g = T.run("w", "t", freigabe=True)
        self.assertEqual(g[0].ergebnis["ruecksprung"], "500")

    def test_ruecksprung_alt_bleibt_520(self):
        T.bestellung.lesen = lambda w: Neu("alt")
        S.zustand = lambda w, st, scope=None, d=None: "mensch" if st == "520" else "frei"
        g = T.run("w", "t", freigabe=True)
        self.assertEqual(g[0].ergebnis["ruecksprung"], "520")
        self.assertIn("gate_520", [p["name"] for p in g[0].pruefungen])


if __name__ == "__main__":
    unittest.main()
