"""Stage 410 Casting.  py -3.11 -m unittest tests.test_s410"""
import contextlib, io, json, os, sys, tempfile, unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from config import config
from pipeline import api_layer, legacy_tor, trennung
from pipeline import status as S
from pipeline import voice_registry as vr
from pipeline import s410_casting as P

Q = {"c001_00001_h": ("h", "Chapter One", "Kapitel eins"),
     "c001_00002_s": ("s", "Alice sat by the river.", "Alice saß am Fluss."),
     "c001_00003_dl": ("dl", "\"Who are you?\" said the Hatter.", "„Wer bist du?“, sagte der Hutmacher."),
     "c001_00004_dl": ("dl", "\"I am Alice,\" she said.", "„Ich bin Alice“, sagte sie.")}
FIG = {"Alice": {"de": "Alice", "gender": "f", "pronunciation": "ˈælɪs"},
       "Hatter": {"de": "Hutmacher", "gender": "m"},
       "Cat": {"de": "Katze", "gender": "m"}}
REG = {"herr_a": {"id": "voice_herr", "status": "freigegeben", "rolle_typ": "erzaehler", "grundton_hz": 95,
                  "merkmale": {"geschlecht": "m", "alter": "alt", "tonlage": "tief", "klangfarbe": ["warm"],
                               "temperament": ["ruhig"]}},
       "w_jung": {"id": "voice_wj", "status": "kandidat", "rolle_typ": "figur", "grundton_hz": 210,
                  "merkmale": {"geschlecht": "w", "alter": "jung", "tonlage": "hoch", "klangfarbe": ["hell"],
                               "temperament": ["neugierig"]}},
       "m_mittel": {"id": "voice_mm", "status": "kandidat", "rolle_typ": "figur", "grundton_hz": 130,
                    "merkmale": {"geschlecht": "m", "alter": "mittel", "tonlage": "mittel", "klangfarbe": ["nasal"],
                                 "temperament": ["albern"]}},
       "alt_weg": {"id": "voice_x", "status": "abgelehnt", "rolle_typ": "erzaehler",
                   "merkmale": {"geschlecht": "m", "alter": "alt", "tonlage": "tief"}}}


def sb(genre="abenteuer", erz_m=None, figuren=True):
    d = {"erzaehler": {"erzaehlform": "allwissend", "genre_stimme": genre,
                       "merkmale": erz_m or {"geschlecht": "m", "alter": "alt", "tonlage": "tief",
                                             "klangfarbe": ["warm"], "temperament": ["ruhig"]}}}
    if figuren:
        d["figuren"] = [
            {"name": "Alice", "gewicht": "haupt", "dialog_anteil_prozent": 50, "kurz": "neugieriges Maedchen",
             "merkmale": {"geschlecht": "w", "alter": "jung", "tonlage": "hoch", "klangfarbe": ["hell"],
                          "temperament": ["neugierig"]}},
            {"name": "hatter", "gewicht": "neben", "dialog_anteil_prozent": 30,
             "merkmale": {"geschlecht": "m", "alter": "mittel", "tonlage": "mittel", "klangfarbe": ["nasal"],
                          "temperament": ["albern"]}},
            {"name": "Cat", "gewicht": "statist", "dialog_anteil_prozent": 1, "merkmale": {"geschlecht": "m"}},
            {"name": "Queen", "gewicht": "neben", "dialog_anteil_prozent": 10, "merkmale": {"geschlecht": "w"}}]
    return d


class T410(unittest.TestCase):
    def setUp(self):
        # klassische Motoren (Chatterbox/Gemini) pruefen; Fish-Default (seit 28.11.2026) prueft test_fish
        self._motor_alt, config.AUDIO_MOTOR_STANDARD = getattr(config, "AUDIO_MOTOR_STANDARD", None), "gemini"
        self.tmp = tempfile.TemporaryDirectory()
        r = self.r = self.tmp.name
        self.d = os.path.join(r, "a", "books", "w")
        os.makedirs(os.path.join(self.d, "work"))
        # Besetzungslogik unabhaengig von der Herkunftssperre pruefen (Fixture-Stimmen haben Gemini-IDs);
        # die Sperre selbst (nur Qwen fuer Klon/VC) prueft test_vc_nur_qwen.
        self.alt_vc, P.VC_QUELLEN = P.VC_QUELLEN, ("qwen", "gemini_design", "gemini_standard")
        self.alt = (config.book_dir, config.work_dir, config.RUN_MODE, config.BASE_DIR,
                    getattr(config, "LORA_ADAPTER", None), getattr(config, "TTS_LORA", None),
                    vr.REGISTER, vr.STIMMEN_DIR, legacy_tor.ARCHIV, api_layer.call_model,
                    trennung.erzaehler_profil, trennung.stimm_profil)
        config.book_dir = lambda b: self.d
        config.work_dir = lambda b: os.path.join(self.d, "work")
        config.BASE_DIR = r
        config.RUN_MODE = "live"
        config.TTS_LORA = {"de": "mix_v1"}
        config.LORA_ADAPTER = {"mix_v1": {"version": "1", "freigegeben": True, "datei": "gpu_lora/mix_v1.st"},
                               "test_v0": {"version": "0", "freigegeben": False, "datei": "gpu_lora/mix_v1.st"}}
        os.makedirs(os.path.join(r, "gpu_lora"))
        open(os.path.join(r, "gpu_lora", "mix_v1.st"), "w").close()
        arch = os.path.join(r, "stimmen_archiv")
        vr.STIMMEN_DIR = arch
        vr.REGISTER = os.path.join(arch, "stimmen.json")
        legacy_tor.ARCHIV = arch
        for n in REG:
            os.makedirs(os.path.join(arch, n))
            for lg in ("de", "en"):
                open(os.path.join(arch, n, f"klon_{lg}.wav"), "w").close()
        os.makedirs(os.path.join(arch, "_gemini_standard", "Charon"))
        open(os.path.join(arch, "_gemini_standard", "Charon", "klon_de.wav"), "w").close()
        with open(os.path.join(arch, "_gemini_standard", "standard.json"), "w", encoding="utf-8") as f:
            json.dump({"Charon": {"geschlecht": "m", "grundton_hz": 100}}, f)
        vr.speichern(json.loads(json.dumps(REG)))
        self.antworten, self.n_llm = [json.dumps(sb())], 0

        def llm(task, prompt, **kw):
            self.n_llm += 1
            self.prompt = prompt
            return self.antworten[min(self.n_llm - 1, len(self.antworten) - 1)]
        api_layer.call_model = llm
        prof = {"herr_a": {"f0_hz": 95, "vtl_cm": 17.5}, "w_jung": {"f0_hz": 210, "vtl_cm": 14.5},
                "m_mittel": {"f0_hz": 96, "vtl_cm": 17.4}}
        trennung.erzaehler_profil = lambda wd, lg, stimme=None, **k: dict(prof.get(stimme, {}))
        trennung.stimm_profil = lambda name, lg="de": dict(prof.get(name, {}))
        with open(os.path.join(r, "a", "author.json"), "w", encoding="utf-8") as f:
            json.dump({"name_display": "Jane Doe"}, f)
        self.werk()

    def tearDown(self):
        config.AUDIO_MOTOR_STANDARD = self._motor_alt
        (config.book_dir, config.work_dir, config.RUN_MODE, config.BASE_DIR, la, tl,
         vr.REGISTER, vr.STIMMEN_DIR, legacy_tor.ARCHIV, api_layer.call_model,
         trennung.erzaehler_profil, trennung.stimm_profil) = self.alt
        config.LORA_ADAPTER, config.TTS_LORA = la, tl
        P.VC_QUELLEN = self.alt_vc
        self.tmp.cleanup()

    def werk(self, produkte=None, extra=None, gates=("400", "420")):   # 420 (Lektorat) vor 410 seit 09.12.2026
        b = {"book_slug": "w", "quelle": "gutenberg", "quellsprache": "en", "fassung": "modernisiert",
             "mandant": "somnio", "titel_original": "The House",
             "produkte": produkte or [{"sprache": "de", "inhalt": "hoerbuch", "stufe": "basic", "kanaele": ["taella"]}],
             "rechte": {"art": "gemeinfrei", "bearbeitung": True, "versichert": {"wer": "t", "wann": "x"}}}
        b.update(extra or {})
        with open(os.path.join(self.d, "book.json"), "w", encoding="utf-8") as f:
            json.dump(b, f)
        data = {"book_id": "w", "meta": {"title": "The House", "profile": {"characters": FIG,
                                                                         "style": {"voice_note": "calm"}}},
                "content": {k: {"type": t, "en": q, "de": z} for k, (t, q, z) in Q.items()}}
        with open(os.path.join(self.d, "work", "400_regie.json"), "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        for g in gates:
            S.ergebnis("w", g, "auto", wer="test")

    def lauf(self, **kw):
        with contextlib.redirect_stdout(io.StringIO()):
            return P.run("w", wer="test", **kw)

    def bj(self):
        with open(os.path.join(self.d, "book.json"), encoding="utf-8") as f:
            return json.load(f)

    HS = [{"sprache": "en", "inhalt": "hoerbuch", "stufe": "premium", "kanaele": ["taella"]},
          {"sprache": "en", "inhalt": "hoerspiel", "stufe": "premium", "kanaele": ["taella"]}]

    # ------------------------------------------------------------------
    def _qwen(self, name, sprachen=("de", "en")):
        arch = vr.STIMMEN_DIR
        os.makedirs(os.path.join(arch, name))
        for lg in sprachen:
            open(os.path.join(arch, name, f"klon_{lg}.wav"), "w").close()
        open(os.path.join(arch, name, "hoerprobe.wav"), "w").close()
        reg = vr.laden()
        reg[name] = {"id": f"qwen_{name}", "status": "kandidat", "casting": "hoertest", "herkunft": "design",
                     "werkzeug": "Qwen3-TTS VoiceDesign 1.7B", "rolle_typ": "beides", "grundton_hz": 120,
                     "merkmale": {"geschlecht": "m", "tonlage": "mittel"}}
        vr.speichern(reg)

    def test_vc_nur_qwen(self):
        """CK 28.11.2026: Klon/VC (Chatterbox, Fish) nur mit Qwen-Stimmen, Referenz in derselben Sprache."""
        P.VC_QUELLEN = ("qwen",)
        self._qwen("q_m")
        self._qwen("q_nur_en", sprachen=("en",))
        reg = vr.laden()
        self.assertEqual(vr.quelle(reg["q_m"]), "qwen")
        self.assertEqual(vr.quelle(reg["herr_a"]), "gemini_design")
        for eng in ("chatterbox", "fish"):
            self.assertFalse(P.nutzbar("herr_a", "de", eng)[0], eng)          # Gemini-Design gesperrt
            self.assertFalse(P.nutzbar("Charon", "de", eng)[0], eng)          # Gemini-Bestand gesperrt
        for lg in ("de", "en"):
            ok, info, _g = P.nutzbar("q_m", lg, "chatterbox")
            self.assertTrue(ok)
            self.assertEqual(info["referenz"], f"stimmen_archiv/q_m/klon_{lg}.wav")
        self.assertTrue(P.nutzbar(P.CB_STANDARD, "de", "chatterbox")[0])
        ok, _i, grund = P.nutzbar("q_m", "de", "gemini")                    # Qwen-ID ist keine Gemini-ID
        self.assertFalse(ok)
        self.assertIn("Qwen", grund)
        self.assertTrue(P.nutzbar("herr_a", "de", "gemini")[0])              # Premium (Gemini) unveraendert

    def test_referenz_sprachrein(self):
        """Keine Referenz aus der anderen Sprache oder hoerprobe.wav (faerbt die Aussprache)."""
        P.VC_QUELLEN = ("qwen",)
        self._qwen("q_nur_en", sprachen=("en",))
        self.assertIsNone(legacy_tor.ref_clip("q_nur_en", "de"))
        self.assertTrue(legacy_tor.ref_clip("q_nur_en", "en").endswith("klon_en.wav"))
        ok, _i, grund = P.nutzbar("q_nur_en", "de", "chatterbox")
        self.assertFalse(ok)
        self.assertIn("de", grund)

    def test_hoerbuch_basic_auto(self):
        g = self.lauf()
        self.assertEqual(g.ergebnis["ergebnis"], "auto", g.bericht())
        c = P.laden("w")
        bs = c["rollen"]["de"]["basic"]
        self.assertEqual(bs["erzaehler"]["stimme"], "herr_a")
        self.assertEqual(bs["erzaehler"]["quelle"], "genre")
        self.assertTrue(bs["erzaehler"]["referenz"].endswith("herr_a/klon_de.wav"))
        self.assertEqual(bs["adapter"], {"name": "mix_v1", "version": "1"})
        self.assertEqual(bs["ensemble"], [])
        self.assertTrue(P.freigegeben(c))
        self.assertEqual(c["tor"], "freigegeben")
        self.assertEqual(c["plan"]["erzaehler"]["stimme"], "herr_a")
        self.assertEqual(self.bj()["casting"], "work/casting.json")
        self.assertEqual(P.stimme("w", "de"), "herr_a")
        self.assertEqual(legacy_tor.stimme("w", "de"), "herr_a")
        self.assertNotIn("CHARACTER LIST", self.prompt)          # Hoerbuch: nur Erzaehler
        self.assertEqual(self.n_llm, 1)
        g = self.lauf()                                           # Wiederholung: kein LLM, gleich
        self.assertEqual((g.ergebnis["ergebnis"], self.n_llm), ("auto", 1))

    def test_lektorat_vor_casting(self):
        """AP Figuren-Lektorat (09.12.2026): 420 vor 410; Ensemble = Figuren, die nach dem Lektorat sprechen,
        Dialoganteil gemessen aus 420, Anzeigename als name_lg."""
        self.werk(produkte=self.HS, gates=("400",))
        S.zuruecksetzen("w", "420", "test", "Lektorat offen")
        g = self.lauf()
        self.assertEqual((g.ergebnis["ergebnis"], g.ergebnis["ruecksprung"]), ("stopp", "420"))
        S.ergebnis("w", "420", "auto", wer="test")
        seg = lambda s, f, t: {"t": t, "s": s, "f": f}
        a = {"schema": 2, "sprachen": {"en": {"figuren": [{"figur": "Alice", "name": "Alice L.", "id": "alice"},
                                                         {"figur": "Hatter", "name": "Hatter", "id": "hatter"}]}},
             "saetze": {"c001_00003_dl": {"en": {"seg": [seg("Hatter", "hatter", "x" * 30), seg("Erzaehler", None, "y")]}},
                        "c001_00004_dl": {"en": {"seg": [seg("Alice", "alice", "x" * 70)]}}}}
        with open(os.path.join(self.d, "work", "420_sprecher.json"), "w", encoding="utf-8") as f:
            json.dump(a, f)
        g = self.lauf()
        self.assertNotEqual(g.ergebnis["ergebnis"], "stopp", g.bericht())
        self.assertEqual(g.metriken["figuren_aus_420"], 2)
        bs = P.laden("w")["rollen"]["en"]["premium"]
        alle = {e["figur"]: e for e in bs["ensemble"] + bs["statisten"]}
        self.assertNotIn("Cat", alle)                              # spricht nach dem Lektorat nicht
        self.assertEqual(alle["Alice"].get("anteil"), 70.0)
        if alle["Alice"].get("name_lg"):
            self.assertEqual(alle["Alice"]["name_lg"], "Alice L.")

    def test_hoerspiel_immer_mensch_dann_freigabe(self):
        self.werk(produkte=self.HS)
        g = self.lauf()
        self.assertEqual(g.ergebnis["ergebnis"], "mensch", g.bericht())
        self.assertTrue(any("zu nah: hatter" in x.lower() or "zu nah: Hatter" in x for x in g.ergebnis["gruende"]),
                        g.ergebnis["gruende"])
        self.assertTrue(any("nicht in 210: 1" in h for h in g.ergebnis["hinweise"]))
        bs = P.laden("w")["rollen"]["en"]["premium"]
        ens = {e["figur"]: e for e in bs["ensemble"]}
        self.assertEqual(ens["Alice"]["stimme"], "w_jung")
        self.assertEqual(ens["Alice"]["gemini_id"], "voice_wj")
        self.assertEqual(ens["Hatter"]["stimme"], "m_mittel")
        self.assertIn("korrektur", ens["Hatter"])
        self.assertEqual([s["figur"] for s in bs["statisten"]], ["Cat"])
        self.assertIsNone(P.stimme("w", "en"))                   # noch nicht freigegeben
        self.assertIn("CHARACTER LIST", self.prompt)
        S.entscheiden("w", "410", "frei", "CK", "Hoerprobe ok")
        self.assertTrue(P.freigegeben(P.laden("w")))            # Gate-Freigabe zieht casting.json sofort nach (420)
        g = self.lauf()
        self.assertEqual(g.ergebnis["ergebnis"], "auto", g.bericht())
        c = P.laden("w")
        self.assertTrue(P.freigegeben(c))
        self.assertEqual(P.stimme("w", "en", figur="Alice"), "w_jung")
        self.assertEqual(vr.laden()["w_jung"]["status"], "freigegeben")
        g = self.lauf()
        self.assertEqual(g.ergebnis["ergebnis"], "auto")
        # H-6: freigegeben -> Aenderung nur mit --neu --grund
        with self.assertRaises(ValueError):
            self.lauf(regler={"figur": ["Alice=m_mittel"]})
        with self.assertRaises(ValueError):
            self.lauf(neu=True)
        g = self.lauf(neu=True, grund="Umbesetzung Test", regler={"statist": ["Hatter"]})
        self.assertEqual(g.ergebnis["ergebnis"], "mensch")
        c = P.laden("w")
        self.assertFalse(P.freigegeben(c))
        self.assertEqual(c["protokoll"][-1]["aktion"], "neu")
        self.assertIn("Hatter", [s["figur"] for s in c["rollen"]["en"]["premium"]["statisten"]])

    def test_korrektur_ohne_neu(self):
        self.werk(produkte=self.HS)
        self.lauf()
        S.entscheiden("w", "410", "frei", "CK", "ok")
        self.lauf()
        P.korrektur_setzen("w", "Hatter", "en", 1.08, 0, wer="540", grund="Nachrunde")
        c = P.laden("w")
        self.assertTrue(P.freigegeben(c))
        e = [x for x in c["rollen"]["en"]["premium"]["ensemble"] if x["figur"] == "Hatter"][0]
        self.assertEqual(e["korrektur"]["formant_faktor"], 1.08)
        self.assertEqual(c["protokoll"][-1]["aktion"], "korrektur")
        g = self.lauf()
        self.assertEqual(g.ergebnis["ergebnis"], "auto")
        e = [x for x in P.laden("w")["rollen"]["en"]["premium"]["ensemble"] if x["figur"] == "Hatter"][0]
        self.assertEqual(e["korrektur"]["formant_faktor"], 1.08)      # bleibt

    def test_erzaehler_unbesetzt_stopp(self):
        self.antworten = [json.dumps(sb(genre="anderes", erz_m={"geschlecht": "w", "alter": "kind"}))]
        g = self.lauf()
        self.assertEqual(g.ergebnis["ergebnis"], "stopp")
        self.assertTrue(any("Erzaehlerstimme noch nicht gewaehlt" in x for x in g.ergebnis["gruende"]))
        g = self.lauf(regler={"erzaehler": ["Charon"]})              # Vorgabe Standardstimme (Klon de)
        self.assertEqual(g.ergebnis["ergebnis"], "auto", g.bericht())
        self.assertTrue(any("Passung" in h for h in g.ergebnis["hinweise"]))
        self.assertEqual(self.bj()["casting_regler"]["erzaehler"], {"*": "Charon"})
        self.assertEqual(self.n_llm, 1)

    def test_premium_vorgabe_gemini(self):
        self.werk(produkte=[{"sprache": "de", "inhalt": "hoerbuch", "stufe": "premium", "kanaele": ["taella"]}],
                  extra={"erzaehler_stimme": "Charon"})
        g = self.lauf()
        self.assertEqual(g.ergebnis["ergebnis"], "auto", g.bericht())
        e = P.laden("w")["rollen"]["de"]["premium"]["erzaehler"]
        self.assertEqual((e["stimme"], e["gemini_id"], e["quelle"]), ("Charon", "Charon", "vorgabe_altfeld"))

    def test_unnutzbar_und_adapter_stopp(self):
        self.werk(extra={"erzaehler_stimme": "alt_weg"})
        g = self.lauf()
        self.assertEqual(g.ergebnis["ergebnis"], "stopp")
        self.assertTrue(any("abgelehnt" in x for x in g.ergebnis["gruende"]))
        self.werk(extra={"tts_lora": "test_v0"})
        g = self.lauf()
        self.assertEqual(g.ergebnis["ergebnis"], "stopp")
        self.assertTrue(any("nicht freigegeben" in x for x in g.ergebnis["gruende"]))

    def test_gerettet_mensch(self):
        self.antworten = ['{"erzaehler": {"erzaehlform": "allwissend", "genre_stimme": "abenteuer", '
                          '"merkmale": {"geschlecht": "m", "alter": "alt"}}, "hinweise": "abgeschni']
        g = self.lauf()
        self.assertEqual(self.n_llm, 2)
        self.assertEqual(g.ergebnis["ergebnis"], "mensch")
        self.assertTrue(any("gerettet" in x for x in g.ergebnis["gruende"]))

    def test_mock_dann_live_stopp(self):
        config.RUN_MODE = "mock"
        self.werk(produkte=self.HS)
        g = self.lauf()
        self.assertEqual(self.n_llm, 0)
        self.assertNotEqual(g.ergebnis["ergebnis"], "stopp", g.bericht())
        config.RUN_MODE = "live"
        g = self.lauf()
        self.assertEqual(g.ergebnis["ergebnis"], "stopp")
        self.assertTrue(any("mock" in x for x in g.ergebnis["gruende"]))

    def test_gate400_stopp_und_trocken(self):
        S.zuruecksetzen("w", "400", "test", "test")
        g = self.lauf()
        self.assertEqual((g.ergebnis["ergebnis"], g.ergebnis["ruecksprung"]), ("stopp", "400"))
        g = self.lauf(trocken=True)
        self.assertFalse(os.path.exists(P.casting_pfad("w")))

    def test_altfassung_v1(self):
        alt = {"werk": "w", "tor": "freigegeben", "steckbriefe": sb(),
               "plan": {"erzaehler": {"stimme": "herr_a", "id": "voice_herr"},
                        "ensemble": [{"figur": "Alice", "stimme": "w_jung", "korrektur": {"en": {"formant_faktor": 1.05}}}],
                        "statisten": []}}
        with open(P.casting_pfad("w"), "w", encoding="utf-8") as f:
            json.dump(alt, f)
        self.werk(produkte=self.HS)
        g = self.lauf()
        self.assertEqual(self.n_llm, 0)
        self.assertTrue(os.path.exists(os.path.join(self.d, "work", "casting_v1.json")))
        c = P.laden("w")
        bs = c["rollen"]["en"]["premium"]
        self.assertEqual((bs["erzaehler"]["stimme"], bs["erzaehler"]["quelle"]), ("herr_a", "uebernommen"))
        a = [e for e in bs["ensemble"] if e["figur"] == "Alice"][0]
        self.assertEqual((a["stimme"], a["korrektur"]["formant_faktor"]), ("w_jung", 1.05))
        self.assertTrue(any("Schema 1" in h for h in g.ergebnis["hinweise"]))

    def test_teaser_sprache_und_reihe(self):
        self.werk(produkte=[{"sprache": "en", "inhalt": "text", "kanaele": ["taella"]},
                            {"sprache": "de", "inhalt": "hoerbuch", "stufe": "basic", "kanaele": ["taella"]}],
                  extra={"reihe": "r1", "teil": 1})
        g = self.lauf()
        self.assertEqual(g.ergebnis["ergebnis"], "auto", g.bericht())
        c = P.laden("w")
        self.assertEqual(c["rollen"]["en"]["basic"]["inhalte"], ["teaser"])
        self.assertEqual(c["rollen"]["en"]["basic"]["erzaehler"]["stimme"], "herr_a")
        with open(P.reihe_pfad("r1"), encoding="utf-8") as f:
            rp = json.load(f)
        self.assertEqual(rp["rollen"]["de"]["basic"]["erzaehler"]["stimme"], "herr_a")
        # Teil 2 erbt die Reihenstimme
        os.remove(P.casting_pfad("w"))
        S.zuruecksetzen("w", "410", "test", "test")
        self.antworten = [json.dumps(sb(genre="anderes"))]
        self.werk(produkte=[{"sprache": "de", "inhalt": "hoerbuch", "stufe": "basic", "kanaele": ["taella"]}],
                  extra={"reihe": "r1", "teil": 2})
        g = self.lauf()
        self.assertEqual(g.ergebnis["ergebnis"], "auto", g.bericht())
        self.assertEqual(P.laden("w")["rollen"]["de"]["basic"]["erzaehler"]["quelle"], "reihe")

    def _design_fake(self):
        self.designs = []

        def fake(name, figur, ensemble, muster, werk):
            reg = vr.laden()
            reg[name] = {"id": "voice_" + name, "status": "kandidat", "rolle_typ": figur.get("rolle_typ"),
                         "grundton_hz": 300 + 40 * len(self.designs), "merkmale": figur.get("merkmale") or {}}
            vr.speichern(reg)
            self.designs.append((name, figur.get("stimm_beschreibung_en")))
            return reg[name]
        alt = vr.neu_designen
        vr.neu_designen = fake
        self.addCleanup(setattr, vr, "neu_designen", alt)

    def test_neu_entwerfen_und_aenderung_mit_grund(self):
        self._design_fake()
        self.werk(produkte=self.HS)
        g = self.lauf(regler={"figur": ["Hatter=@neu"]})                 # ohne --design: vorgemerkt, unbesetzt
        self.assertTrue(any("Neu entwerfen vorgemerkt" in h for h in g.ergebnis["hinweise"]), g.bericht())
        self.assertEqual(self.designs, [])
        g = self.lauf(design=True, regler={"design_prompt": ["Hatter=A silly nasal hatter, middle-aged, quick."]})
        self.assertEqual(len(self.designs), 1)
        self.assertEqual(self.designs[0][1], "A silly nasal hatter, middle-aged, quick.")
        neu = self.designs[0][0]
        h = [e for e in P.laden("w")["rollen"]["en"]["premium"]["ensemble"] if e["figur"] == "Hatter"][0]
        self.assertEqual((h["stimme"], h["quelle"]), (neu, "neu"))
        self.assertEqual(self.bj()["casting_regler"]["figuren"]["Hatter"], neu)      # @neu ersetzt
        self.assertEqual(g.ergebnis["ergebnis"], "mensch")
        self.lauf(design=True)                                                       # kein zweites Design
        self.assertEqual(len(self.designs), 1)
        S.entscheiden("w", "410", "frei", "CK", "Hoerprobe ok")
        self.lauf()
        self.assertTrue(P.freigegeben(P.laden("w")))
        with self.assertRaises(ValueError):
            self.lauf(regler={"statist": ["Hatter"]})
        g = self.lauf(regler={"statist": ["Hatter"]}, grund="Hatter spricht kaum")  # ohne --neu: Bestand bleibt
        c = P.laden("w")
        self.assertEqual(c["protokoll"][-1]["aktion"], "aenderung")
        bs = c["rollen"]["en"]["premium"]
        self.assertIn("Hatter", [s["figur"] for s in bs["statisten"]])
        self.assertEqual([e["stimme"] for e in bs["ensemble"] if e["figur"] == "Alice"], ["w_jung"])
        self.assertFalse(P.freigegeben(c))

    def test_erzaehler_neu_entwerfen(self):
        self._design_fake()
        g = self.lauf(design=True, regler={"erzaehler": ["de=@neu"]})
        e = P.laden("w")["rollen"]["de"]["basic"]["erzaehler"]
        self.assertEqual(e["quelle"], "neu")
        self.assertEqual(self.bj()["casting_regler"]["erzaehler"], {"de": e["stimme"]})
        self.assertEqual(g.ergebnis["ergebnis"], "stopp")          # Fake-Stimme ohne Referenz-Audio (Chatterbox)

    def test_monitor_410(self):
        from cockpit import werk_api as W
        self.werk(produkte=self.HS)
        self.lauf()
        d = W._m410_daten("w")
        self.assertTrue(d["hoerspiel"] and d["schema_ok"])
        self.assertEqual([(x["lg"], x["stufe"], x["engine"]) for x in d["gruppen"]], [("en", "premium", "gemini")])
        z = {r["figur"]: r for r in d["gruppen"][0]["zeilen"]}
        self.assertEqual(z["Erzaehler"]["rolle"], "erzaehler")
        self.assertIn("zu_nah", z["Hatter"]["befunde"])
        self.assertEqual(z["Alice"]["stimme"], "w_jung")
        k = {x["name"]: x for x in z["Alice"]["kandidaten"]}
        self.assertNotIn("alt_weg", k)
        self.assertIn("Charon", k)                                  # Gemini-Standardstimme waehlbar
        self.assertEqual(k["herr_a"]["belegt"], "Erzaehler")
        self.assertEqual(z["Alice"]["kandidaten"][0]["name"], "w_jung")  # beste Passung zuerst (eigene)
        self.assertEqual([s["figur"] for s in d["gruppen"][0]["statisten"]], ["Cat"])
        self.assertEqual(d["steckbriefe"]["fremd"], ["Queen"])
        a = W._m410_argv("w", {"figur": {"Hatter": "@neu", "Cat": "m_mittel"}, "statist": ["Alice"],
                               "design_prompt": {"Hatter": "A silly nasal hatter, middle-aged."},
                               "korrektur": {"Alice:en": "1.05,0"}, "schwelle": 60, "grund": "Test"}, "CK")
        self.assertEqual(a[6:], ["--figur=Hatter=@neu", "--figur=Cat=m_mittel", "--statist=Alice",
                                 "--design-prompt=Hatter=A silly nasal hatter, middle-aged.", "--schwelle=60",
                                 "--korrektur=Alice:en=1.05,0", "--design", "--grund=Test"])
        for e in ({"figur": {"Alice": "gibtsnicht"}}, {"figur": {"Nobody": "w_jung"}}, {"figur": {"Alice": "alt_weg"}},
                  {"erzaehler": {"fr": "herr_a"}}, {"korrektur": {"Alice:en": "1.3"}, "grund": "x"},
                  {"korrektur": {"Alice:en": "1.05"}}, {"korrektur": {"Alice:en": "1.05"}, "grund": "x", "trocken": True},
                  {"schwelle": 120}, {"neu": True}):
            with self.assertRaises(ValueError, msg=e):
                W._m410_argv("w", e, "CK")
        S.entscheiden("w", "410", "frei", "CK", "ok")
        self.lauf()
        with self.assertRaises(ValueError):
            W._m410_argv("w", {"statist": ["Hatter"]}, "CK")        # freigegeben -> Grund Pflicht
        with contextlib.redirect_stdout(io.StringIO()):
            rc = P.main(W._m410_argv("w", {"korrektur": {"Hatter:en": "1.08,0"}, "grund": "Probe"}, "CK")[3:])
        self.assertEqual(rc, 0)
        h = [e for e in P.laden("w")["rollen"]["en"]["premium"]["ensemble"] if e["figur"] == "Hatter"][0]
        self.assertEqual(h["korrektur"]["formant_faktor"], 1.08)
        self.assertTrue(W._m410_daten("w")["freigabe"]["gilt"])

    def test_geschichten_getrennt(self):
        self.werk(produkte=self.HS)
        p = os.path.join(self.d, "work", "400_regie.json")
        with open(p, encoding="utf-8") as f:
            data = json.load(f)
        data["content"]["c002_00001_s"] = {"type": "s", "en": "The Cat smiled.", "de": "Die Katze laechelte."}
        with open(p, "w", encoding="utf-8") as f:
            json.dump(data, f)
        g = self.lauf(regler={"figur": ["Alice=w_jung", "Cat=w_jung"]})
        self.assertTrue(any("doppelt: w_jung" in x for x in g.ergebnis["gruende"]), g.bericht())
        g = self.lauf(regler={"geschichten": "kapitel"})
        self.assertFalse(any("doppelt" in x for x in g.ergebnis["gruende"]), g.bericht())
        bs = P.laden("w")["rollen"]["en"]["premium"]
        e = {x["figur"]: x for x in bs["ensemble"]}
        self.assertEqual((e["Alice"]["geschichten"], e["Cat"]["geschichten"]), ([0], [1]))
        self.assertEqual([x["name"] for x in bs["geschichten"]], ["c001", "c002"])
        self.assertEqual(self.bj()["casting_regler"]["geschichten"], "kapitel")
        g = self.lauf(regler={"figur": ["Hatter=w_jung"]})                 # Hatter und Alice in c001 -> doppelt
        self.assertTrue(any("doppelt: w_jung" in x for x in g.ergebnis["gruende"]), g.bericht())
        self.assertFalse(P._regler_gueltig(dict(P.REGLER_STD, geschichten="c1-c3")))
        self.assertEqual([x["kapitel"] for x in P.geschichten_bauen(data, "en", "c002")], [["c001"], ["c002"]])

    def test_abgleich_gleicher_name_zuerst(self):
        """13.12.2026 (Alice Kap. 7): „Mouse“ stand vor „Dormouse“ und gab der Haselmaus ihren Steckbrief."""
        fig = [{"name": "Mouse", "kurz": "Maus"}, {"name": "Dormouse", "kurz": "Haselmaus"}, {"name": "Mad Hatter", "kurz": "H"}]
        je, fremd, fehlt = P._abgleich({"figuren": fig}, ["Dormouse", "Hatter"])
        self.assertEqual((je["Dormouse"]["kurz"], je["Hatter"]["kurz"], fremd, fehlt), ("Haselmaus", "H", ["Mouse"], []))

    def test_unterscheidbar_mindestabstand(self):
        """12.12.2026: Monitor 410 markiert zu nahe Stimmen vorab – gleiche Regel wie das Gate, Abstand als Parameter."""
        m = {"geschlecht": "m", "tonlage": "mittel"}
        a, b = {"name": "a", "merkmale": m, "grundton_hz": 100}, {"name": "b", "merkmale": m, "grundton_hz": 110}
        self.assertEqual([vr.unterscheidbar(a, [b])[0], vr.unterscheidbar(b, [a])[0]], [False, False])
        self.assertTrue(vr.unterscheidbar(a, [b], 0.05)[0])
        self.assertFalse(vr.unterscheidbar(a, [b], 0.12)[0])

    def test_monitor_figuren_aus_lektorat(self):
        """12.12.2026 (The Charwoman): Figuren aus 420 stehen nicht in 210 und muessen im Monitor besetzbar sein."""
        from cockpit import werk_api as W
        c = {"rollen": {"de": {"premium": {"ensemble": [{"figur": "Neu 420"}], "statisten": [{"figur": "Statist 420"}]}}},
             "steckbriefe": {"erzaehler": {"ich_figur": "Ich"}}}
        self.assertEqual(W._m410_figuren(c, ["Alice"]), ["Neu 420", "Statist 420", "Ich"])
        self.assertEqual(W._m410_figuren(None, ["Alice"]), ["Alice"])

    def test_cli(self):
        with contextlib.redirect_stdout(io.StringIO()):
            rc = P.main(["w", "--wer", "CK", "--schwelle", "60"])
        self.assertEqual(rc, 0)
        self.assertEqual(self.bj()["casting_regler"]["schwelle"], 60)


class TStimmenLauf(unittest.TestCase):
    """410 „Stimmen automatisch erzeugen“ (pipeline/stimmen_lauf.py, CK 13.12.2026). Modal, ECAPA und Whisper sind
    Attrappen: Der Stimmabdruck kommt aus self.emb(key), die Sprachpruefung aus self.sprache(key)."""
    tearDown, werk, lauf, bj = T410.tearDown, T410.werk, T410.lauf, T410.bj
    HS = [{"sprache": lg, "inhalt": i, "stufe": "basic", "kanaele": ["taella"]}
          for lg in ("de", "en") for i in ("hoerbuch", "hoerspiel")]

    def setUp(self):
        from pipeline import qwen_design as QD
        from pipeline import stimmen_lauf as L
        self.L, self.QD = L, QD
        T410.setUp(self)
        config.AUDIO_MOTOR_STANDARD = "fish"
        P.VC_QUELLEN = ("qwen",)
        config.TTS_LORA = dict(config.TTS_LORA, en="mix_v1")
        self.stimme("q_erz", [1, 0, 0, 0, 0, 0], {"geschlecht": "m", "alter": "alt", "tonlage": "tief"})
        T410.werk(self, produkte=self.HS, extra={"casting_regler": {"erzaehler": {"de": "q_erz", "en": "q_erz"}}})
        self.saetze({"Alice": 900, "Hatter": 600, "Cat": 100})
        self.modal, self.whisper, self.schlecht = [], [], set()
        self.emb = lambda k, n: [0, 0, 1, 0, 0, 0] if k.startswith("alice") else [0, 0, 0, 1, 0, 0]
        for obj, name, neu in ((QD, "_modal", self._modal), (L, "sprache_pruefen", self._sprache),
                               (L, "_modul_da", lambda n: True), (vr, "grundton", lambda p: 150.0)):
            alt = getattr(obj, name)
            setattr(obj, name, neu)
            self.addCleanup(setattr, obj, name, alt)
        self.lauf()                                    # Grundcasting: Steckbriefe und Erzaehler

    def saetze(self, zeichen, kap=None):
        d, sa = (kap or {}), {}
        for i, (f, n) in enumerate(zeichen.items()):
            satz = (f"{f} spricht hier einen ganzen Satz. " * 60)[:n]
            sa[f"{d.get(f, 'c001')}_{i:05d}_dl"] = {lg: {"seg": [{"t": satz, "s": f}]} for lg in ("de", "en")}
        with open(os.path.join(self.d, "work", "420_sprecher.json"), "w", encoding="utf-8") as fh:
            json.dump({"schema": 2, "saetze": sa}, fh)

    def stimme(self, name, emb, merkmale, **mehr):
        T410._qwen(self, name)
        reg = vr.laden()
        hz = 280 if merkmale.get("alter") == "kind" else 210 if merkmale["geschlecht"] == "w" else 110
        reg[name].update({"grundton_hz": hz, "merkmale": merkmale, **mehr})
        vr.speichern(reg)
        for lg in ("de", "en"):                        # Inhalt je Stimme verschieden (Pruefung merkt sich den Hash)
            with open(os.path.join(vr.STIMMEN_DIR, name, f"klon_{lg}.wav"), "w") as f:
                f.write(name + lg)
        with open(os.path.join(vr.STIMMEN_DIR, name, "steckbrief.json"), "w") as f:
            json.dump({"speaker_embedding": {"modell": "x", "de": emb, "en": emb}}, f)

    def _modal(self, werk, paket, jobs):
        self.modal.append(jobs)
        out = os.path.join(config.BASE_DIR, "gpu_qwen", paket, "out")
        os.makedirs(out, exist_ok=True)
        for j in jobs["design"] + jobs["klon"]:
            with open(os.path.join(out, j["key"] + ".wav"), "w") as f:
                f.write(j["key"])
            if jobs["embed"]:
                with open(os.path.join(out, j["key"] + ".emb.json"), "w") as f:
                    json.dump(self.emb(j["key"], len(self.modal)), f)
        return out

    def _sprache(self, werk, jobs):
        self.whisper.append(jobs)
        return {k: {"top": "nl" if k in self.schlecht else lg, "p": 0.6 if k in self.schlecht else 0.99, "cer": 0.0,
                    "ok": k not in self.schlecht} for lg, js in jobs.items() for k, _w, _s in js}

    def st(self, **kw):
        with contextlib.redirect_stdout(io.StringIO()) as o:
            rc, d = self.L.lauf("w", "CK", **kw)
        self.text = o.getvalue()
        return rc, d

    def cli(self, *a):
        with contextlib.redirect_stdout(io.StringIO()) as o:
            rc = self.L.main(["w", *a, "--wer", "CK"])
        self.text = o.getvalue()
        return rc

    def designs(self):
        return [j for j in self.modal if j["design"]]

    # ------------------------------------------------------------------
    def test_schranke_und_override(self):
        rc, d = self.st(trocken=True)
        f = d["figuren"]
        self.assertEqual(rc, 0, self.text)
        self.assertEqual(f["Alice"]["sprechzeit"], {"de": round(900 / 13.3, 1), "en": round(900 / 13.7, 1)})
        self.assertEqual([f[x]["entscheidung"] for x in ("Alice", "Hatter", "Cat")], ["design", "design", "erzaehler"])
        self.assertEqual(self.modal, [])                                          # trocken kostet nichts
        self.assertFalse(os.path.exists(self.L.pfad("w")))
        _rc, d = self.st(trocken=True, aend={"erzwingen": ["Cat"], "keine": ["Hatter"], "eigene_stimme_ab": 300})
        self.assertEqual([d["figuren"][x]["entscheidung"] for x in ("Alice", "Hatter", "Cat")],
                         ["erzaehler", "erzaehler", "design"])
        self.assertNotIn("stimmen_regler", self.bj())                             # trocken merkt sich nichts
        self.assertEqual(self.cli("lauf", "--erzwingen=Niemand", "--trocken"), 1)
        self.assertEqual(self.L.sekunden("1:05"), 65)

    def test_sprachen_aus_bestellung(self):
        _rc, d = self.st()
        self.assertEqual(d["sprachen"], ["de", "en"])
        j = self.designs()[0]
        self.assertEqual((len(j["design"]), len(j["klon"])), (6, 6))              # 2 Figuren x 3 Seeds, je DE + Klon EN
        b = self.bj()
        b["produkte"] = [p for p in self.HS if p["sprache"] == "en"]
        with open(os.path.join(self.d, "book.json"), "w", encoding="utf-8") as f:
            json.dump(b, f)
        os.remove(self.L.pfad("w"))
        self.modal.clear()
        _rc, d = self.st()
        self.assertEqual(d["sprachen"], ["en"])
        j = self.designs()[0]
        self.assertEqual({x["language"] for x in j["design"]}, {"English"})       # nur bestellte Sprache, kein DE-Anker
        self.assertEqual(j["klon"], [])

    def test_katalog_zuerst(self):
        m = {"geschlecht": "w", "alter": "jung", "tonlage": "hoch", "klangfarbe": ["hell"], "temperament": ["neugierig"]}
        self.stimme("q_nah", [1, 0.1, 0, 0, 0, 0], m)                             # passt, aber zu nah am Erzaehler
        self.stimme("q_fremd", [0, 1, 0, 0, 0, 0], m, sichtbarkeit="exklusiv:kunde")
        self.stimme("q_gut", [0, 0, 0, 0, 1, 0], m)
        rc, d = self.st()
        a = d["figuren"]["Alice"]
        self.assertEqual((a["entscheidung"], a["stimme"], a["status"]), ("katalog", "q_gut", "vorschlag"))
        self.assertEqual(rc, 3)
        self.assertTrue(all(x["key"].startswith("hatter") for x in self.designs()[0]["design"]))
        self.assertTrue(a["probe"]["de"]["passage"]["text"].startswith("Alice spricht"))
        self.assertLessEqual(len(a["probe"]["de"]["passage"]["text"]), 30 * 13.3)

    def test_katalog_auto_nur_mit_regler(self):
        m = {"geschlecht": "w", "alter": "jung", "tonlage": "hoch", "klangfarbe": ["hell"], "temperament": ["neugierig"]}
        self.stimme("q_gut", [0, 0, 0, 0, 1, 0], m)
        _rc, d = self.st(aend={"katalog_auto": True})
        self.assertEqual([d["figuren"][x]["status"] for x in ("Alice", "Hatter")], ["freigegeben", "vorschlag"])
        self.assertEqual(self.bj()["casting_regler"]["figuren"], {"Alice": "q_gut"})   # Design nie automatisch

    def test_neudesign_mit_hinweis_dann_gut(self):
        self.emb = lambda k, n: ([1, 0, 0, 0, 0, 0] if k.startswith("alice") and "__r1_" in k else
                                 [0, 0, 1, 0, 0, 0] if k.startswith("alice") else [0, 0, 0, 1, 0, 0])
        _rc, d = self.st()
        a = d["figuren"]["Alice"]
        self.assertEqual((a["status"], a["runde"], len(a["kandidaten"])), ("vorschlag", 2, 6))
        self.assertTrue(a["gewaehlt"].startswith("r2_"))
        zwei = self.designs()[1]["design"]
        self.assertTrue(all(x["key"].startswith("alice") for x in zwei))          # Hatter nicht noch einmal
        self.assertIn("than the narrator voice", zwei[0]["instruct"])

    def test_zwei_runden_dann_mensch_und_trotzdem_freigebbar(self):
        self.emb = lambda k, n: [1, 0, 0, 0, 0, 0] if k.startswith("alice") else [0, 0, 0, 1, 0, 0]
        rc, d = self.st()
        a = d["figuren"]["Alice"]
        self.assertEqual((rc, a["status"], a["runde"], len(self.designs())), (3, "mensch", 2, 2))
        self.cli("freigeben")                                                     # Sammelfreigabe nur ohne Befund
        self.assertEqual([self.L.laden("w")["figuren"][x]["status"] for x in ("Alice", "Hatter")],
                         ["mensch", "freigegeben"])
        self.cli("freigeben", "Alice")                                            # Naehe ist keine Sperre (CK 12.12.)
        x = self.L.laden("w")["figuren"]["Alice"]
        self.assertEqual(x["status"], "freigegeben")
        self.assertTrue(any("zu nah" in t for t in x["freigabe"]["trotz"]))

    def test_sprache_unsicher_hinweis(self):
        s = self.L._slug("Alice")
        self.schlecht = {f"{s}__r1_s{n}_en" for n in (11, 22, 33)}
        _rc, d = self.st()
        self.assertEqual(d["figuren"]["Alice"]["runde"], 2)
        self.assertIn("accent-free English", self.designs()[1]["design"][0]["instruct"])

    def test_freigabe_archiv_und_gate(self):
        self.st()
        g = self.lauf()
        self.assertEqual(g.ergebnis["ergebnis"], "mensch")
        self.assertTrue(any("Stimmen-Lauf" in t for t in g.ergebnis["gruende"]), g.bericht())
        self.cli("freigeben")
        n = self.L.laden("w")["figuren"]["Alice"]["stimme"]
        s = vr.laden()[n]
        self.assertEqual((vr.quelle(s), s["sichtbarkeit"], s["herkunft_410"]["figur"]), ("qwen", "katalog", "Alice"))
        self.assertTrue(os.path.exists(os.path.join(vr.STIMMEN_DIR, n, "probe_de.wav")))
        for lg in ("de", "en"):
            e = {x["figur"]: x["stimme"] for x in P.laden("w")["rollen"][lg]["basic"]["ensemble"]}
            self.assertEqual(e["Alice"], n)
        self.assertEqual(self.L.offene("w"), [])

    def test_h6_freigegebenes_bleibt(self):
        self.st()
        self.cli("freigeben")
        S.entscheiden("w", "410", "frei", "CK", "ok")
        self.lauf()
        self.assertTrue(P.freigegeben(P.laden("w")))
        pf = os.path.join(self.d, "work", "casting.json")
        with open(pf, "rb") as f:
            vorher = f.read()
        self.modal.clear()
        self.st()
        self.st(aend={"eigene_stimme_ab": 1})                                     # Cat ist entschiedener Statist
        with open(pf, "rb") as f:
            self.assertEqual(f.read(), vorher)
        self.assertEqual(self.modal, [])
        self.assertIn(S.zustand("w", "410"), S.FREI)

    def test_besetzte_figur_aendern_ohne_vorigen_lauf(self):
        from cockpit import werk_api as W
        self.st()
        self.cli("freigeben")
        S.entscheiden("w", "410", "frei", "CK", "ok")
        self.lauf()
        os.remove(self.L.pfad("w"))                                               # z. B. Werk von vor dem 13.12.2026
        z = {x["figur"]: x for x in W._m410_daten("w")["stimmen"]["zeilen"]}
        self.assertEqual((z["Alice"]["status"], z["Alice"]["je"]["de"]["erz"]), ("bestand", 1.0))
        self.assertTrue(z["Alice"]["je"]["en"]["referenz"])
        m = {"geschlecht": "w", "alter": "jung", "tonlage": "hoch"}
        self.stimme("q_gut", [0, 0, 0, 0, 1, 0], m)
        self.assertEqual(self.cli("katalog", "Alice", "--stimme", "q_gut"), 3)
        self.st()                                                                 # Neulauf behaelt die Wahl
        self.assertEqual(self.L.offene("w"), ["Alice"])
        self.assertTrue(P.freigegeben(P.laden("w")))                              # bis zur Freigabe bleibt casting.json
        self.cli("freigeben", "Alice")
        e = {x["figur"]: x["stimme"] for x in P.laden("w")["rollen"]["de"]["basic"]["ensemble"]}
        self.assertEqual(e["Alice"], "q_gut")
        self.cli("neu", "Hatter")
        self.assertEqual(self.L.offene("w"), ["Hatter"])

    def test_hash_resume_und_notiz(self):
        _rc, d = self.st()
        h, n = d["figuren"]["Alice"]["ausgabe_hash"], len(self.modal)
        _rc, d = self.st()                                                        # Eingang gleich -> kein Lauf
        self.assertEqual((len(self.modal), d["figuren"]["Alice"]["ausgabe_hash"]), (n, h))
        self.cli("neu", "Alice", "--notiz", "older and rougher")
        neu = self.designs()[-1]["design"]
        self.assertTrue(all(x["key"].startswith("alice") for x in neu))
        self.assertTrue(neu[0]["instruct"].startswith("DIRECTOR'S NOTE"))
        self.assertEqual([x["seed"] for x in neu], [111, 122, 133])
        d = self.L.laden("w")
        self.assertNotEqual(d["figuren"]["Alice"]["ausgabe_hash"], h)
        d["figuren"]["Alice"]["gewaehlt"] = d["figuren"]["Alice"]["kandidaten"][1]["id"]
        self.L._schreiben("w", d)                                                 # Hash passt nicht mehr
        self.assertEqual(self.cli("freigeben", "Alice"), 1)
        self.assertEqual(self.cli("waehlen", "Alice", "--kandidat", d["figuren"]["Alice"]["gewaehlt"]), 3)
        self.cli("freigeben", "Alice")
        self.assertEqual(self.L.laden("w")["figuren"]["Alice"]["status"], "freigegeben")

    def test_abbruch_wird_fortgesetzt(self):
        echt = self.L.proben_bauen

        def bricht(*a):
            raise RuntimeError("Modal weg")
        self.L.proben_bauen = bricht
        try:
            self.assertEqual(self.cli("lauf"), 1)
        finally:
            self.L.proben_bauen = echt
        n = len(self.designs())
        _rc, d = self.st()
        self.assertEqual(len(self.designs()), n)                                  # fertige Clips wiederverwendet
        self.assertEqual(d["figuren"]["Alice"]["status"], "vorschlag")
        self.assertTrue(d["figuren"]["Alice"]["probe"]["de"]["passage"])

    def test_410_fehler_laesst_vorschlag_offen(self):
        self.st()
        alt, P.main = P.main, lambda a: 1
        try:
            self.assertEqual(self.cli("freigeben", "Alice"), 1)
        finally:
            P.main = alt
        n = self.L.laden("w")["figuren"]["Alice"]["stimme"]
        self.assertEqual(self.L.offene("w"), ["Alice", "Hatter"])
        self.cli("freigeben", "Alice")
        self.assertEqual(self.L.laden("w")["figuren"]["Alice"]["stimme"], n)       # nicht doppelt im Archiv

    def test_erzaehler_statt_stimme(self):
        self.st()
        self.cli("erzaehler", "Hatter")
        self.assertEqual(self.bj()["stimmen_regler"]["keine"], ["Hatter"])
        self.assertIn("Hatter", self.bj()["casting_regler"]["statisten"])
        self.assertEqual(self.L.offene("w"), ["Alice"])

    def test_stopps(self):
        S.ergebnis("w", "420", "stopp", wer="test")
        self.assertEqual(self.st()[0], 2)
        self.assertIn("Gate 420 frei", self.text)
        S.ergebnis("w", "420", "auto", wer="test")
        self.L._modul_da = lambda n: n != "modal"
        self.assertEqual(self.st()[0], 2)
        self.L._modul_da = lambda n: True
        with open(self.L.pfad("w"), "w", encoding="utf-8") as f:
            json.dump({"schema": 1, "mock": True, "figuren": {}}, f)
        self.assertEqual(self.st()[0], 2)
        self.assertEqual(self.modal, [])

    def test_kosten_freigabe(self):
        alt = getattr(config, "KOSTEN_KLEINBETRAG_USD", None)
        config.KOSTEN_KLEINBETRAG_USD = 0.01
        self.addCleanup(setattr, config, "KOSTEN_KLEINBETRAG_USD", alt)
        self.assertEqual(self.st()[0], 3)
        self.assertIn("Kosten nicht freigegeben", self.text)
        self.assertEqual(self.modal, [])
        self.st(kosten_freigeben=5)
        self.assertTrue(self.modal)

    def test_namensfilter(self):
        t, weg = self.L.namensfilter("Warm British baritone, like Alan Rickman, slow. Sounds like Judi Dench.")
        self.assertNotIn("Rickman", t)
        self.assertNotIn("Dench", t)
        self.assertIn("British baritone", t)
        self.assertEqual(len(weg), 2)

    def test_monitor(self):
        from cockpit import werk_api as W
        s = W._m410_daten("w")["stimmen"]
        self.assertEqual((s["stopps"], s["design"]), ([], ["Alice", "Hatter"]))
        self.assertGreater(s["kosten"]["usd_max"], s["kosten"]["usd"])
        self.st()
        s = W._m410_daten("w")["stimmen"]
        z = {x["figur"]: x for x in s["zeilen"]}
        self.assertEqual((z["Alice"]["status"], z["Cat"]["status"], z["Cat"]["ueber"]), ("vorschlag", "erzaehler", False))
        self.assertEqual(z["Alice"]["je"]["de"]["nah"]["figur"], "Hatter")
        self.assertTrue(z["Alice"]["je"]["en"]["sprache"]["ok"])
        self.assertEqual(len(z["Alice"]["kandidaten"]), 3)
        a = W._m410_argv("w", {"stimmen": {"art": "freigeben", "figuren": ["Alice"]}}, "CK")
        self.assertIn("pipeline.stimmen_lauf", a)
        k = z["Alice"]["kandidaten"][1]["id"]
        self.assertIn("waehlen", W._m410_argv("w", {"stimmen": {"art": "waehlen", "figur": "Alice", "kandidat": k}}, "CK"))
        a = W._m410_argv("w", {"stimmen": {"art": "lauf", "regler": {"eigene_stimme_ab": "1:00", "kandidaten": 2,
                               "katalog_auto": True, "tempo": {"de": 14}}, "override": {"Cat": "erzwingen"}}}, "CK")
        with contextlib.redirect_stdout(io.StringIO()):
            rc = self.L.main(a[3:] + ["--trocken"])
        self.assertEqual(rc, 0, a)
        for e in ({"art": "quatsch"}, {"art": "neu", "figur": "Niemand"}, {"art": "lauf", "regler": {"kandidaten": 99}},
                  {"art": "katalog", "figur": "Alice", "stimme": "gibtsnicht"}):
            with self.assertRaises(ValueError, msg=e):
                W._m410_argv("w", {"stimmen": e}, "CK")

    # ------------------------------------------------------------------ Herkunft, Tonhoehe, automatisch (13.12.2026)
    def ohne_erzaehler(self, **mehr):
        """Werk ohne gewaehlten Erzaehler; Steckbriefe stehen schon."""
        b = self.bj()
        b["casting_regler"].update(erzaehler={}, figuren={})
        b.update(mehr)
        with open(os.path.join(self.d, "book.json"), "w", encoding="utf-8") as f:
            json.dump(b, f)
        c = P.laden("w")
        with open(os.path.join(self.d, "work", "casting.json"), "w", encoding="utf-8") as f:
            json.dump({"schema": c["schema"], "steckbriefe": c["steckbriefe"]}, f)
        self.lauf()
        self.emb = lambda k, n: {"alice": [0, 0, 1, 0, 0, 0], "erzae": [0, 0, 0, 0, 0, 1]}.get(k[:5], [0, 0, 0, 1, 0, 0])

    def test_herkunft_eigen(self):
        m = {"geschlecht": "w", "alter": "jung", "tonlage": "hoch", "klangfarbe": ["hell"], "temperament": ["neugierig"]}
        self.stimme("q_gut", [0, 0, 0, 0, 1, 0], m)                               # wuerde im Katalogmodus gewinnen
        self.ohne_erzaehler(reihe="alice", stimmen_regler={"herkunft": "eigen"})
        _rc, d = self.st()
        self.assertEqual({f: d["figuren"][f]["entscheidung"] for f in ("Erzaehler", "Alice", "Hatter")},
                         dict.fromkeys(("Erzaehler", "Alice", "Hatter"), "design"))
        self.assertEqual(d["figuren"]["Alice"]["kandidaten"][0]["messwerte"]["de"]["erzaehler"], 1.0)
        n = len(self.modal)
        self.cli("freigeben", "Erzaehler")
        s = vr.laden()[self.L.laden("w")["figuren"]["Erzaehler"]["stimme"]]
        self.assertEqual((s["sichtbarkeit"], s["nur_werk"], s["nur_reihe"]), ("exklusiv:somnio", "w", "alice"))
        self.assertEqual([vr.sichtbar_fuer(s, "somnio", *x) for x in (("w",), ("x",), ("x", "alice"), ("x", "andere"))],
                         [True, False, True, False])
        self.assertEqual(P.laden("w")["rollen"]["en"]["basic"]["erzaehler"]["stimme"], s["name"])
        self.st()                                                                 # neuer Erzaehler entwertet nichts
        self.assertEqual(len(self.modal), n)
        self.assertEqual(self.L.offene("w"), ["Alice", "Hatter"])

    def test_herkunft_standard_je_mandant(self):
        self.assertEqual(self.L.Ctx("w").herkunft, "katalog")
        b = self.bj()
        b["mandant"] = "verlag:demo"
        with open(os.path.join(self.d, "book.json"), "w", encoding="utf-8") as f:
            json.dump(b, f)
        self.assertEqual(self.L.Ctx("w").herkunft, "eigen")
        b["stimmen_regler"] = {"herkunft": "katalog"}
        with open(os.path.join(self.d, "book.json"), "w", encoding="utf-8") as f:
            json.dump(b, f)
        self.assertEqual(self.L.Ctx("w").herkunft, "katalog")

    def test_archiv_aehnlichkeit(self):
        self.stimme("q_fremd", [0, 0, 1, 0.1, 0, 0], {"geschlecht": "w", "alter": "jung"}, sichtbarkeit="exklusiv:verlag:x")
        self.stimme("q_katalog", [0, 0, 0.1, 1, 0, 0], {"geschlecht": "m", "alter": "kind"})
        _rc, d = self.st()                                                        # Katalogmodus: nur fremde Exklusive
        a, h = d["figuren"]["Alice"], d["figuren"]["Hatter"]
        self.assertEqual((a["status"], a["runde"], h["status"]), ("mensch", 2, "vorschlag"))
        t = a["kandidaten"][0]["verstoesse"][0]["text"]
        self.assertIn("Exklusivstimme eines anderen", t)
        self.assertNotIn("q_fremd", t)                                            # fremder Stimmname bleibt verborgen
        _rc, d = self.st(aend={"herkunft": "eigen"})
        self.assertIn("q_katalog", d["figuren"]["Hatter"]["kandidaten"][0]["verstoesse"][0]["text"])

    def test_tonhoehe(self):
        vr.grundton = lambda p: 250.0 if "__r1_" in p else 120.0 if "hatter" in p else 210.0
        _rc, d = self.st()
        h = d["figuren"]["Hatter"]
        self.assertEqual((h["status"], h["runde"], d["figuren"]["Alice"]["runde"]), ("vorschlag", 2, 1))
        self.assertIn("adult man", self.designs()[1]["design"][0]["instruct"])
        self.assertEqual(self.L.tonhoehe(self.L.Ctx("w"), "Hatter", {"de": 199, "en": None}), [])

    def test_ausweichen_auf_anderen_kandidaten(self):
        """Alices bester Kandidat liegt an jeder Hatter-Stimme, der zweite nicht (Hatter waehlt nach Alice)."""
        self.emb = lambda k, n: ([0, 0, 0, 1, 0, 0] if k.startswith("hatter") else
                                 [0, 0, 0, 1, 0.1, 0] if "_s11_" in k else [0.3, 0, 1, 0, 0, 0])
        _rc, d = self.st()
        a = d["figuren"]["Alice"]
        self.assertEqual((a["status"], a["gewaehlt"], d["figuren"]["Hatter"]["status"]), ("vorschlag", "r1_s22", "vorschlag"))

    def test_hoehenangabe_widerspricht_hinweis_nicht(self):
        """13.12.2026: Maerzhase „high-pitched“ + Hinweis „lower pitch“ im selben Prompt; Alice 279/338 Hz zu piepsig."""
        t = self.L.ohne_hoehe("A high-pitched, energetic male voice. A high, thin, and sleepy male voice. High spirits.")
        self.assertEqual(t, "An energetic male voice. A thin, and sleepy male voice. High spirits.")
        sb = {"merkmale": {"geschlecht": "m", "alter": "mittel"}, "stimm_beschreibung_en": "A high-pitched, energetic male voice."}
        self.assertIn("high-pitched", self.L.prompt_bauen(sb)[0])
        h = self.L.hinweise_aus([{"verstoesse": [{"art": "tonhoehe", "soll": "m", "zu_tief": False}]}])
        self.assertNotIn("high-pitched", self.L.prompt_bauen(sb, hinweise=h)[0])
        ctx = self.L.Ctx("w")
        ctx.sb["Alice"] = {"merkmale": {"geschlecht": "w", "alter": "kind"}}
        self.assertEqual([v["lg"] for v in self.L.tonhoehe(ctx, "Alice", {"de": 240, "en": 233})], ["de"])
        self.assertIn("never high, squeaky", self.L.prompt_bauen(ctx.sb["Alice"])[0])

    def test_ungeeignete_stimme_nur_nicht_neu_anbieten(self):
        """CK 13.12.2026: Kinderstimmen k_* nie neu vorschlagen, besetzte Werke behalten sie."""
        m = {"geschlecht": "w", "alter": "jung", "tonlage": "hoch", "klangfarbe": ["hell"], "temperament": ["neugierig"]}
        self.stimme("q_gut", [0, 0, 0, 0, 1, 0], m)
        ctx = self.L.Ctx("w")
        ctx.sb["Alice"] = {"merkmale": m}
        self.assertEqual(self.L.katalog_suchen(ctx, "Alice", {}, set(), pruefen=False)["stimme"], "q_gut")
        ctx.reg["q_gut"]["ungeeignet"] = "piepsig"
        self.assertIsNone(self.L.katalog_suchen(ctx, "Alice", {}, set(), pruefen=False))
        self.assertNotIn("abgelehnt", P.nutzbar("q_gut", "de", "fish", ctx.reg)[2] or "")

    # ------------------------------------------------------------------ Charakterprofil (13.12.2026)
    PROFIL = {"Alice": {"farbe": ["weich", "klar"], "sprechweise": "fliessend", "auftreten": "selbstsicher"},
              "Hatter": {"farbe": ["rau", "nasal"], "sprechweise": "staccato", "auftreten": "nervoes"}}

    def gh(self, f):
        return next(e for e in P.laden("w")["rollen"]["de"]["premium"]["ensemble"] if e["figur"] == f).get("fish_grundhaltung")

    def test_profil_aus_dem_buch(self):
        from pipeline import charakter as CH
        self.antworten, self.n_llm = [json.dumps({"figuren": self.PROFIL})], 0
        _rc, d = self.st()
        self.assertEqual(self.n_llm, 1)
        self.assertIn("Alice", self.prompt)
        p = d["figuren"]["Hatter"]["prompt_en"]
        self.assertIn("rough and nasal", p)                                        # Farbe -> Entwurf
        self.assertNotIn("staccato", p)                                            # Sprechweise -> nur Grundhaltung
        ctx = self.L.Ctx("w")
        self.assertEqual(CH.aehnlich(ctx.profil, {f: i["kapitel"] for f, i in ctx.figuren.items()}), {})
        n = len(self.modal)
        self.st()
        self.assertEqual((self.n_llm, len(self.modal)), (1, n))                    # weder neu fragen noch neu entwerfen

    def test_profil_ergaenzen_laesst_vorschlaege_gueltig(self):
        self.st()                                                                  # LLM-Antwort ohne Profile
        n = len(self.modal)
        self.antworten = [json.dumps({"figuren": self.PROFIL})]
        self.cli("profile")
        self.assertEqual(self.L.Ctx("w").profil["Alice"]["farbe"], ["weich", "klar"])
        self.st()
        self.assertEqual(len(self.modal), n)

    def test_profil_von_hand(self):
        self.antworten = [json.dumps({"figuren": self.PROFIL})]
        self.st()
        n = len(self.modal)
        self.cli("profil", "Hatter", "--profil=sprechweise:getragen|auftreten:herrisch")
        self.st()
        self.assertEqual(len(self.modal), n)                                       # nur Grundhaltung, kein Entwurf
        c = self.L.Ctx("w").profil["Hatter"]
        self.assertEqual((c["farbe"], c["auftreten"], c["hand"]), (["rau", "nasal"], "herrisch", ["auftreten", "sprechweise"]))
        self.cli("profil", "Hatter", "--profil=farbe:warm")
        self.assertEqual(self.L.plan("w")["design"], ["Hatter"])                   # Farbe -> neuer Entwurf, vorher mit Preis
        self.assertEqual(self.cli("profil", "Hatter", "--profil=farbe:lila"), 1)
        self.assertEqual(self.cli("profil", "Erzaehler", "--profil=auftreten:herrisch"), 1)
        self.cli("profil", "Hatter", "--profil=")
        self.assertEqual(self.L.Ctx("w").profil["Hatter"]["hand"], [])

    def test_grundhaltung_mit_und_ohne_profil(self):
        from pipeline import charakter as CH, fish_motor as F
        s = {"merkmale": {"temperament": ["streng", "aengstlich"], "tonlage": "hoch", "alter": "kind", "tempo": "langsam"}}
        alt = F.grundhaltung("X", s)
        self.assertEqual(alt, "voicing X: stern, timid, slow, high-pitched, childlike")   # ohne Profil wie bisher (Hash)
        self.assertEqual(F.grundhaltung("X", s, {}), alt)
        self.assertEqual(F.grundhaltung("X", s, CH.von({}, "X", dict(s, charakter={"farbe": ["rau"], "sprechweise": "staccato",
                                                                                   "auftreten": "herrisch"}))),
                         "voicing X: domineering, clipped staccato speech, stern, timid, slow")
        hand = CH.von({"charakter": {"X": {"auftreten": "herrisch"}}}, "X", s)
        self.assertEqual(F.grundhaltung("X", s, hand), "voicing X: domineering, slow")     # kein widersprechendes Temperament
        for sw in CH.SPRECHWEISE:
            for au in CH.AUFTRETEN:
                self.assertTrue(F.grundhaltung_ok(F.grundhaltung("The Ghost of Christmas Present", s, {"sprechweise": sw, "auftreten": au})))
        self.assertEqual(CH.ohne_farbe("A bright, clear, and curious voice of a girl. Her warm heart."),
                         "A curious voice of a girl. Her warm heart.")

    def test_profil_fehler_stoppt_lauf_nicht(self):
        self.antworten = ["kein JSON"]
        _rc, d = self.st()
        self.assertEqual(d["figuren"]["Alice"]["status"], "vorschlag")

    def test_auto_bis_gate_frei(self):
        self.ohne_erzaehler(stimmen_regler={"auto": True})
        self.emb = lambda k, n: [0, 0, 0, 0, 0, 1] if k.startswith("erzae") else [0, 0, 1, 0, 0, 0]   # Figuren zu nah
        vr.grundton = lambda p: 110.0 if "hatter" in p or "erzae" in p else 210.0
        with contextlib.redirect_stdout(io.StringIO()):
            self.L.kette("w", "CK")                                               # wie run.py Stage 410
        d = self.L.laden("w")["figuren"]
        self.assertEqual([d[f]["status"] for f in ("Erzaehler", "Alice", "Hatter", "Cat")], ["freigegeben"] * 3 + ["erzaehler"])
        self.assertTrue(d["Hatter"]["freigabe"]["auto"] and d["Hatter"]["freigabe"]["trotz"])     # Naehe vermerkt
        self.assertIn(S.zustand("w", "410"), S.FREI)
        c = P.laden("w")
        self.assertTrue(P.freigegeben(c) and c["freigabe"]["automatisch"])
        n = len(self.modal)
        with contextlib.redirect_stdout(io.StringIO()):
            self.L.kette("w", "CK")
        self.assertEqual(len(self.modal), n)
        self.assertIn(S.zustand("w", "410"), S.FREI)

    def test_auto_haelt_bei_sprache_und_ohne_erzaehler(self):
        self.ohne_erzaehler(stimmen_regler={"auto": True, "runden": 1})
        vr.grundton = lambda p: 110.0 if "hatter" in p or "erzae" in p else 210.0
        s = self.L._slug("Alice")
        self.schlecht = {f"{s}__r1_s{n}_en" for n in (11, 22, 33)}
        rc, d = self.st()
        self.assertEqual((rc, self.L.offene("w"), S.zustand("w", "410")), (3, ["Alice"], "mensch"))
        self.cli("freigeben", "Alice")                                            # Mensch entscheidet den Rest
        self.assertIn(S.zustand("w", "410"), S.FREI)

    def test_auto_ohne_gueltigen_erzaehler_nichts(self):
        self.ohne_erzaehler(stimmen_regler={"auto": True, "runden": 1, "herkunft": "eigen"})
        vr.grundton = lambda p: 300.0 if "erzae" in p else 110.0 if "hatter" in p else 210.0
        self.st()
        self.assertEqual(self.L.offene("w"), ["Alice", "Erzaehler", "Hatter"])

    def test_auto_aus_ist_standard(self):
        self.ohne_erzaehler()
        with contextlib.redirect_stdout(io.StringIO()):
            self.L.kette("w", "CK")
        self.assertEqual(self.modal, [])
        self.assertEqual(S.zustand("w", "410"), "stopp")

    def test_hoerbuch_nur_erzaehler(self):
        self.ohne_erzaehler(produkte=[p for p in self.HS if p["inhalt"] == "hoerbuch"], stimmen_regler={"auto": True})
        vr.grundton = lambda p: 110.0
        with contextlib.redirect_stdout(io.StringIO()):
            self.L.kette("w", "CK")
        d = self.L.laden("w")
        self.assertEqual(list(d["figuren"]), ["Erzaehler"])
        self.assertEqual(d["figuren"]["Erzaehler"]["status"], "freigegeben")
        self.assertTrue(d["figuren"]["Erzaehler"]["probe"]["de"]["passage"]["text"])
        self.assertIn(S.zustand("w", "410"), S.FREI)


if __name__ == "__main__":
    unittest.main()
