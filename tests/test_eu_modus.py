"""EU-Modus (28.11.2026).  py -3.11 tests/test_eu_modus.py"""
import datetime as dt
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from config import config
from pipeline import api_layer, eu_modus as EU, usage_log


class Antwort:
    status_code = 200

    def __init__(self, js):
        self._js = js

    def raise_for_status(self):
        pass

    def json(self):
        return self._js


class T(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name
        os.makedirs(os.path.join(self.dir, "work"))
        self.alt = (config.book_dir, config.work_dir, config.EU_MODUS, config.RUN_MODE, api_layer._post_robust,
                    config.MISTRAL_API_KEY, config.DEEPSEEK_API_KEY)
        config.book_dir = lambda b: self.dir
        config.work_dir = lambda b: os.path.join(self.dir, "work")
        config.EU_MODUS, config.RUN_MODE = False, "live"
        config.MISTRAL_API_KEY = config.DEEPSEEK_API_KEY = "x"
        self.aufrufe = []

        def post(url, anbieter=None, **kw):
            self.aufrufe.append((url, kw["json"]))
            return Antwort({"choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}],
                            "usage": {"prompt_tokens": 1000, "completion_tokens": 1000}})
        api_layer._post_robust = post
        EU._cache.clear()
        usage_log.set_context("w", "310")
        self.book({})

    def tearDown(self):
        (config.book_dir, config.work_dir, config.EU_MODUS, config.RUN_MODE, api_layer._post_robust,
         config.MISTRAL_API_KEY, config.DEEPSEEK_API_KEY) = self.alt
        usage_log.set_context(None, None)
        self.tmp.cleanup()

    def book(self, b):
        p = os.path.join(self.dir, "book.json")
        with open(p, "w", encoding="utf-8") as f:
            json.dump(b, f)
        t = os.path.getmtime(p) + len(self.aufrufe) + 1                  # Cache nach mtime sicher erneuern
        os.utime(p, (t, t))

    def test_standard_deepseek_direkt(self):
        self.assertEqual(api_layer.call_model("translator", "x", modell="deepseek-flash"), "ok")
        url, body = self.aufrufe[-1]
        self.assertIn("api.deepseek.com", url)
        self.assertEqual(body["model"], "deepseek-flash")

    def test_werk_eu_ueber_mistral_eu(self):
        self.book({"modus": "eu"})
        api_layer.call_model("translator", "x", modell="deepseek-flash")
        url, body = self.aufrufe[-1]
        self.assertEqual(url, EU.MISTRAL_EU_URL)
        self.assertEqual(body["model"], EU.EU_MODELL)
        self.assertNotIn("thinking", body)                               # Mistral lehnt "thinking" ab
        api_layer.call_model("translator", "x", modell="mistral-large-2512")
        self.assertEqual(self.aufrufe[-1][0], EU.MISTRAL_EU_URL)
        with self.assertRaises(EU.EUModusSperre):
            api_layer.call_model("translator", "x", modell="gemini-2.5-flash")
        with self.assertRaises(EU.EUModusSperre):
            api_layer.call_model("translator", "x", modell="or/qwen/qwen3")

    def test_global_schalter_und_werk_standard(self):
        config.EU_MODUS = True
        api_layer.call_model("translator", "x", modell="deepseek-flash")
        self.assertEqual(self.aufrufe[-1][0], EU.MISTRAL_EU_URL)
        self.book({"modus": "standard"})                                 # Werk nimmt sich aus
        api_layer.call_model("translator", "x", modell="deepseek-flash")
        self.assertIn("api.deepseek.com", self.aufrufe[-1][0])

    def test_mistral_praefix_ausserhalb_eu(self):
        api_layer.call_model("translator", "x", modell="mistral/deepseek-v4-1-flash-1017")
        url, body = self.aufrufe[-1]
        self.assertEqual(url, "https://api.mistral.ai/v1/chat/completions")
        self.assertEqual(body["model"], "deepseek-v4-1-flash-1017")

    def test_kosten_ohne_nachtrabatt_mit_eu_aufschlag(self):
        nacht = dt.datetime(2026, 11, 28, 22, 0, tzinfo=dt.timezone.utc)   # Samstag, Nebenzeit
        direkt = usage_log._usd("deepseek-flash", 1000000, 0, 0, nacht, "deepseek")
        mistral = usage_log._usd(EU.EU_MODELL, 1000000, 0, 0, nacht, "mistral")
        mistral_eu = usage_log._usd(EU.EU_MODELL, 1000000, 0, 0, nacht, "mistral", "eu")
        self.assertAlmostEqual(direkt, 0.15)                             # 0,30 $ halbiert
        self.assertAlmostEqual(mistral, 0.30)                            # bei Mistral kein Nachtrabatt
        self.assertAlmostEqual(mistral_eu, 0.30 * config.MISTRAL_EU_AUFSCHLAG)
        self.book({"modus": "eu"})
        api_layer.call_model("translator", "x", modell="deepseek-flash")
        with open(os.path.join(self.dir, "work", "kosten.jsonl"), encoding="utf-8") as f:
            z = json.loads(f.read().splitlines()[-1])
        self.assertEqual((z["modell"], z.get("region")), (EU.EU_MODELL, "eu"))

    def test_sperren_gemini_und_fish(self):
        from pipeline import fish_motor, s610_cover, tts_client
        self.book({"modus": "eu"})
        with self.assertRaises(EU.EUModusSperre):
            tts_client._gemini_call("Hallo", "", "Kore", "audio/wav")
        with self.assertRaises(EU.EUModusSperre):
            s610_cover._api("Cover", "gemini-2.5-flash-image", "x")
        with self.assertRaises(EU.EUModusSperre):
            fish_motor._post("/v1/tts")

        class B:
            roh = {"modus": "eu"}
            mandant = "somnio"
            mandant_art = "somnio"
        alt = config.FISH_MODAL_FREI
        try:
            config.FISH_MODAL_FREI = True
            self.assertEqual(fish_motor.weg(B(), "de", zeichen=10, einzel=True)["weg"], "modal")
            config.FISH_MODAL_FREI = False
            self.assertTrue(fish_motor.weg(B(), "de", zeichen=10)["stopp"])
        finally:
            config.FISH_MODAL_FREI = alt


if __name__ == "__main__":
    unittest.main()
