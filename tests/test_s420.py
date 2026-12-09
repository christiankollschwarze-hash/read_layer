"""Stage 420 Figuren-Lektorat (AP 09.12.2026).  cd tests; py -3.11 -m unittest test_s420"""
import contextlib, io, json, os, re, sys, tempfile, unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from config import config
from pipeline import api_layer
from pipeline import figuren as F
from pipeline import status as S
from pipeline import s420_sprecher as P

Q = {"c001_00001_h": ("h", "Chapter One", "Kapitel eins"),
     "c001_00002_s": ("s", "Ahmed sat by the river.", "Ahmed saß am Fluss."),
     "c001_00003_dl": ("dl", "“Can you make it?” whispered Bird-of-Evil.", "„Schaffst du es?“, flüsterte Vogel-des-Unheils."),
     "c001_00004_dl": ("dl", "“I am Zobeid,” she said. “Go!”", "„Ich bin Zobeid“, sagte sie. „Geh!“"),
     "c001_00005_p": ("p", "", ""),
     "c001_00006_s": ("s", "“Wait, my son.", "„Warte, mein Sohn."),
     "c001_00007_s": ("s", "Wah!” Bird-of-Evil interrupted himself.", "Wah!“ Vogel-des-Unheils unterbrach sich."),
     "c002_00001_h": ("h", "Chapter Two", "Kapitel zwei"),
     "c002_00002_s": ("s", "The palace was quiet.", "Der Palast war still."),
     "c002_00003_dl": ("dl", "“Hello,” said the Caliph.", "„Hallo“, sagte der Kalif.")}
# Antwort des Modells je Satz: Liste je Redestueck (Name/Alias/id)
WER = {"c001_00003_dl": ["Bird-of-Evil"], "c001_00004_dl": ["zobeid", "zobeid"], "c001_00006_s": ["hassan-el-toork"],
       "c001_00007_s": ["hassan-el-toork"], "c002_00003_dl": ["the Caliph"]}
TAB = {"figuren": [
    {"name": "Hassan el-Toork", "aliase": ["Bird-of-Evil"], "geschlecht": "m", "spricht": True,
     "anzeige": {"de": "Hassan", "en": "Hassan"}},
    {"name": "Zobeid", "aliase": ["Princess Zobeid", "the Princess"], "geschlecht": "w", "spricht": True,
     "anzeige": {"de": "Zobeid", "en": "Zobeid"}},
    {"name": "Shirzad Kemal-ud-Dowlah", "aliase": ["the Caliph", "Father"], "geschlecht": "m", "spricht": True,
     "anzeige": {"de": "Kalif Shirzad", "en": "Caliph Shirzad"}},
    {"name": "Haroun el-Rashid", "aliase": ["the great Caliph Haroun"], "geschlecht": "m", "spricht": False,
     "anzeige": {"de": "Haroun", "en": "Haroun"}},
    {"name": "Hassan el-Toork", "aliase": ["ancient goat of my soul"], "spricht": True}],      # doppelt -> zusammen
    "mehrdeutig": [{"alias": "the Caliph", "kandidaten": ["Shirzad Kemal-ud-Dowlah", "Haroun el-Rashid"],
                    "regel": "Haroun nur in der Anekdote"}]}
HS = [{"sprache": "de", "inhalt": "hoerspiel", "stufe": "premium", "kanaele": ["taella"]},
      {"sprache": "en", "inhalt": "hoerspiel", "stufe": "premium", "kanaele": ["taella"]}]


class T420(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        r = self.tmp.name
        self.d = os.path.join(r, "a", "books", "w")
        self.wd = os.path.join(self.d, "work")
        os.makedirs(self.wd)
        self.alt = (config.book_dir, config.work_dir, config.RUN_MODE, config.BASE_DIR, api_layer.call_model)
        config.book_dir = lambda b: self.d
        config.work_dir = lambda b: self.wd
        config.BASE_DIR = r
        config.RUN_MODE = "live"
        self.aufrufe, self.fehler, self.wer, self.prompts = [], 0, dict(WER), []
        api_layer.call_model = self.fake
        self.werk()

    def tearDown(self):
        (config.book_dir, config.work_dir, config.RUN_MODE, config.BASE_DIR, api_layer.call_model) = self.alt
        self.tmp.cleanup()

    # ---------------------------------------------------------- Attrappen
    def fake(self, task, prompt, **kw):
        self.prompts.append(prompt)
        if self.fehler:
            self.fehler -= 1
            return "kein json"
        teil = prompt.split("LINES (in reading order):", 1)[1]
        out, ids = {}, []
        for z in teil.strip().splitlines():
            j = json.loads(z)
            if "id" not in j:
                continue
            ids.append(j["id"])
            n = len(re.findall(r"⟦\d+⟧", j["text"]))
            w = self.wer.get(j["id"]) or []
            out[j["id"]] = {str(i + 1): w[min(i, len(w) - 1)] for i in range(n)} if w else {}
        self.aufrufe.append(ids)
        return json.dumps(out, ensure_ascii=False)

    def werk(self, produkte=None, extra=None, gates=("400",), tab=TAB, sprech=None):
        b = {"book_slug": "w", "quelle": "gutenberg", "quellsprache": "en", "fassung": "modernisiert",
             "mandant": "somnio", "produkte": produkte or HS,
             "rechte": {"art": "gemeinfrei", "bearbeitung": True, "versichert": {"wer": "t", "wann": "x"}}}
        b.update(extra or {})
        self.schreib(os.path.join(self.d, "book.json"), b)
        content = {k: {"type": t, "en": q, "de": z} for k, (t, q, z) in Q.items()}
        sp = {k: {"de": (sprech or {}).get(k, z), "en": q} for k, (t, q, z) in Q.items() if t not in ("p",)}
        self.schreib(os.path.join(self.wd, "400_regie.json"),
                     {"book_id": "w", "meta": {}, "content": content, "production": {"sprechtext": sp}})
        if tab is not None:
            self.schreib(F.pfad("w"), F.normalisieren(tab))
        for g in gates:
            S.ergebnis("w", g, "auto", wer="test")

    def schreib(self, p, o):
        with open(p, "w", encoding="utf-8") as f:
            json.dump(o, f, ensure_ascii=False)

    def lesen(self, n):
        with open(os.path.join(self.wd, n), encoding="utf-8") as f:
            return json.load(f)

    def lauf(self, **kw):
        with contextlib.redirect_stdout(io.StringIO()):
            return P.run("w", wer="test", **kw)

    def seg(self, tid, lg="de"):
        return self.lesen("420_sprecher.json")["saetze"][tid][lg]["seg"]

    # ---------------------------------------------------------- Tests
    def test_trennung_alias_begleitsatz(self):
        g = self.lauf()
        self.assertEqual(g.ergebnis["ergebnis"], "mensch", g.bericht())          # Hoerspiel -> Lektorat immer Mensch
        self.assertTrue(any("Figuren-Lektorat" in x for x in g.ergebnis["gruende"]), g.ergebnis["gruende"])
        for lg, t in (("en", "“Can you make it?”"), ("de", "„Schaffst du es?“")):
            s = self.seg("c001_00003_dl", lg)
            self.assertEqual([(x["s"], x.get("f")) for x in s], [("Hassan el-Toork", "hassan-el-toork"), ("Erzaehler", None)])
            self.assertEqual(s[0]["t"], t)
            self.assertEqual(s[1].get("b"), 1)                                    # Begleitsatz grau
        self.assertEqual([x["s"] for x in self.seg("c001_00004_dl", "en")], ["Zobeid", "Erzaehler", "Zobeid"])
        self.assertEqual([x["s"] for x in self.seg("c001_00007_s", "en")], ["Hassan el-Toork", "Erzaehler"])
        self.assertEqual(self.seg("c001_00007_s", "en")[0]["t"], "Wah!”")         # Rede ueber zwei Saetze
        self.assertEqual(self.seg("c002_00003_dl", "de")[0]["f"], "shirzad-kemal-ud-dowlah")   # Alias "the Caliph"
        a = self.lesen("420_sprecher.json")
        self.assertNotIn("c001_00002_s", a["saetze"])
        self.assertEqual(a["schema"], 2)
        bes = {x["id"]: x["name"] for x in a["sprachen"]["de"]["besetzung"]}
        self.assertEqual(bes, {"hassan-el-toork": "Hassan", "zobeid": "Zobeid", "shirzad-kemal-ud-dowlah": "Kalif Shirzad"})
        self.assertEqual(g.metriken["llm_aufrufe"], 4)                            # 2 Kapitel x 2 Sprachen
        self.assertIn("haroun-el-rashid", self.prompts[0].split("ONLY MENTIONED", 1)[1].split("Rules:")[0])
        self.assertIn("\"the Caliph\"", self.prompts[0])                         # mehrdeutige Aliasse im Prompt
        self.assertEqual(self.lesen("sprecher.json")["c001_00003_dl"]["de"][0]["s"], "Hassan el-Toork")
        self.assertEqual(g.metriken["je_sprache"]["de"]["anteil"]["hassan-el-toork"] > 0, True)

    def test_freigabe_und_checkpoint(self):
        self.lauf()
        n = len(self.aufrufe)
        S.entscheiden("w", "420", "frei", "CK", "geprueft", rolle="admin")
        g = self.lauf()
        self.assertEqual(len(self.aufrufe), n, "unveraendert -> kein LLM")
        self.assertEqual(g.ergebnis["ergebnis"], "auto", g.bericht())             # Lektorat-Freigabe gilt
        self.werk(sprech={"c001_00004_dl": "„Ich bin Zobeid!“, sagte sie. „Geh!“"})
        g = self.lauf()
        self.assertEqual(self.aufrufe[-1], ["c001_00004_dl"])
        self.assertEqual(g.ergebnis["ergebnis"], "mensch")

    def test_ohne_figurentabelle_stopp(self):
        os.remove(F.pfad("w"))
        g = self.lauf()
        self.assertEqual((g.ergebnis["ergebnis"], g.ergebnis["ruecksprung"]), ("stopp", "210"))
        self.assertEqual(self.aufrufe, [])

    def test_nur_erwaehnt_stopp(self):
        self.wer["c002_00003_dl"] = ["haroun-el-rashid"]
        g = self.lauf()
        self.assertEqual(g.ergebnis["ergebnis"], "stopp", g.bericht())
        self.assertTrue(any("nur erwaehnt" in x for x in g.ergebnis["gruende"]))
        with contextlib.redirect_stdout(io.StringIO()):                          # Lektorat: Haroun spricht doch
            rc = P.main(["w", "--spricht", "haroun-el-rashid", "--wer", "CK"])
        self.assertEqual(rc, 3)

    def test_unbekannt_rueckfall(self):
        self.wer["c002_00003_dl"] = ["Dormouse"]
        g = self.lauf()
        r = self.lesen("420_sprecher.json")["saetze"]["c002_00003_dl"]["de"]
        self.assertEqual((r["rf"], r["unbekannt"], r["seg"][0]["s"]), ("sprecher_unbekannt", ["Dormouse"], "Erzaehler"))
        self.assertTrue(any("Dormouse (1x)" in h for h in g.ergebnis["hinweise"]), g.ergebnis["hinweise"])
        self.assertTrue(any("rueckfaelle_de" in x for x in g.ergebnis["gruende"]))

    def test_kaputt_einzeln_neu(self):
        self.fehler = 1
        g = self.lauf()
        self.assertTrue(any(len(x) == 1 for x in self.aufrufe))
        self.assertNotEqual(g.ergebnis["ergebnis"], "stopp", g.bericht())
        self.fehler = 99
        g = self.lauf(neu=True)
        self.assertEqual(g.ergebnis["ergebnis"], "stopp")
        self.assertIn("Abdeckung", " ".join(g.ergebnis["gruende"]))

    def test_konsistenz_sprachen(self):
        self.wer["c001_00003_dl"] = ["Bird-of-Evil"]
        orig = self.fake

        def anders(task, prompt, **kw):
            if "(English)" in prompt.split("\n", 1)[0]:
                self.wer["c001_00003_dl"] = ["zobeid"]
            else:
                self.wer["c001_00003_dl"] = ["Bird-of-Evil"]
            return orig(task, prompt, **kw)
        api_layer.call_model = anders
        g = self.lauf()
        self.assertTrue(any("konsistenz" in x for x in g.ergebnis["gruende"]), g.bericht())
        self.assertEqual(self.lesen("420_pruefung.json")["inkonsistent"][0]["id"], "c001_00003_dl")

    def test_lektorat_cli(self):
        self.lauf()
        with contextlib.redirect_stdout(io.StringIO()):
            rc = P.main(["w", "--lang", "de", "--sprecher", "c001_00004_dl:0=hassan-el-toork", "--wer", "CK"])
        self.assertIn(rc, (0, 3))
        r = self.lesen("420_sprecher.json")["saetze"]["c001_00004_dl"]["de"]
        self.assertEqual((r["q"], r["seg"][0]["s"], r["seg"][0]["f"]), ("manuell", "Hassan el-Toork", "hassan-el-toork"))
        # Anzeigename hart setzen + Zusammenlegen ueberstehen einen Neulauf (auch --neu)
        with contextlib.redirect_stdout(io.StringIO()):
            P.main(["w", "--anzeige", "hassan-el-toork:de=Hassan der Alte", "--zusammen", "zobeid=shirzad-kemal-ud-dowlah",
                    "--wer", "CK"])
            self.lauf(neu=True)
        a = self.lesen("420_sprecher.json")
        bes = {x["id"]: x["name"] for x in a["sprachen"]["de"]["besetzung"]}
        self.assertEqual(bes["hassan-el-toork"], "Hassan der Alte")
        self.assertNotIn("zobeid", bes)
        self.assertEqual(a["saetze"]["c001_00004_dl"]["en"]["seg"][0]["s"], "Shirzad Kemal-ud-Dowlah")
        fest = F.fest_laden("w")
        self.assertEqual(fest["anzeige"]["hassan-el-toork"]["de"]["wer"], "CK")
        self.assertEqual([p["aktion"] for p in fest["protokoll"]], ["anzeige", "zusammen"])
        self.assertIn("Zobeid", F.Index.aus(F.laden("w")).figur("shirzad-kemal-ud-dowlah")["aliase"])
        # Korrektur mit unbekannter Figur -> veraltet (Hinweis)
        with contextlib.redirect_stdout(io.StringIO()):
            P.main(["w", "--lang", "de", "--segmente", 'c001_00002_s=[{"t":"Ahmed saß am Fluss.","s":"Nobody"}]', "--wer", "CK"])
        self.assertIn("veraltet", " ".join(S.laden("w")["stages"]["420"]["hinweise"]))

    def test_anzeige_fehlt_mensch(self):
        tab = json.loads(json.dumps(TAB))
        tab["figuren"][1].pop("anzeige")
        self.werk(tab=tab)
        g = self.lauf()
        self.assertTrue(any("Anzeigename" in x and "ohne: zobeid" in x for x in g.ergebnis["gruende"]), g.ergebnis["gruende"])

    def test_mock_und_trocken(self):
        self.lauf(trocken=True)
        self.assertFalse(os.path.exists(os.path.join(self.wd, "420_sprecher.json")))
        self.assertEqual(self.aufrufe, [])
        config.RUN_MODE = "mock"
        g = self.lauf()
        self.assertNotEqual(g.ergebnis["ergebnis"], "stopp", g.bericht())
        config.RUN_MODE = "live"
        g = self.lauf()
        self.assertEqual(g.ergebnis["ergebnis"], "stopp", "Mock-Zuordnung im Live-Lauf")

    def test_drama(self):
        dat = self.lesen("400_regie.json")
        dat["meta"]["modus"] = "drama"
        dat["content"]["c001_00003_dl"]["sprecher"] = "BIRD-OF-EVIL"
        dat["content"]["c002_00003_dl"]["sprecher"] = "Dormouse"
        self.schreib(os.path.join(self.wd, "400_regie.json"), dat)
        g = self.lauf()
        self.assertEqual(self.aufrufe, [])
        self.assertTrue(any("Drama-Rollennamen" in t for t in g.ergebnis["gruende"]))
        self.assertEqual(self.seg("c001_00003_dl")[0]["f"], "hassan-el-toork")

    def test_monitor_420(self):
        from cockpit import werk_api as W
        self.wer["c001_00006_s"] = ["hassan-el-toork?"]
        self.lauf()
        d = W._m420_daten("w")
        self.assertTrue(d["vorhanden"] and d["figurentabelle"])
        sp = d["sprachen"]["de"]
        bf = {x["id"]: x for x in sp["befunde"]}
        self.assertIn("unsicher", bf["c001_00006_s"]["arten"])
        self.assertIn("mehrdeutig", bf["c002_00003_dl"]["arten"])
        self.assertEqual(bf["c001_00003_dl"]["sprecher"], ["hassan-el-toork"])
        self.assertEqual({f["id"]: f["anzeige"]["de"] for f in d["figuren"]}["shirzad-kemal-ud-dowlah"], "Kalif Shirzad")
        self.assertGreater(sp["anteil"]["hassan-el-toork"], 0)
        k = W._m420_teil("w", {"lang": "de", "kap": "c001"})["saetze"]
        self.assertEqual([x["typ"] for x in k][:2], ["h", "s"])
        self.assertEqual([x["f"] for x in next(x for x in k if x["id"] == "c001_00003_dl")["seg"]], ["hassan-el-toork", None])
        seg = [{"t": "„Ich bin Zobeid“,", "s": "hassan-el-toork"}, {"t": " sagte sie. ", "s": "Erzaehler"},
               {"t": "„Geh!“", "s": "zobeid"}]
        a = W._m420_argv("w", {"lang": "de", "segmente": {"c001_00004_dl": seg}, "anzeige": {"zobeid": {"de": "Prinzessin"}},
                               "spricht": {"haroun-el-rashid": False}, "zusammen": {"zobeid": "hassan-el-toork"},
                               "aufteilen": [{"id": "hassan-el-toork", "name": "Ziege", "aliase": ["ancient goat of my soul"]}]},
                         "CK")
        self.assertIn("--anzeige=zobeid:de=Prinzessin", a)
        self.assertIn("--nur-erwaehnt=haroun-el-rashid", a)
        self.assertIn("--aufteilen=hassan-el-toork=Ziege:ancient goat of my soul", a)
        for e in ({"lang": "xx", "segmente": {"c001_00004_dl": seg}},
                  {"lang": "de", "segmente": {"c001_00004_dl": [dict(seg[0], s="Nobody")] + seg[1:]}},
                  {"lang": "de", "segmente": {"c001_00004_dl": seg[:1]}},
                  {"anzeige": {"niemand": {"de": "x"}}}, {"zusammen": {"zobeid": "zobeid"}},
                  {"anzeige": {"zobeid": {"de": "x"}}, "trocken": True}, {"satz": ["c009_00001_s"]}, {"kapitel": ["x1"]}):
            with self.assertRaises(ValueError, msg=e):
                W._m420_argv("w", e, "CK")
        with contextlib.redirect_stdout(io.StringIO()):
            rc = P.main(W._m420_argv("w", {"lang": "de", "segmente": {"c001_00004_dl": seg},
                                           "anzeige": {"zobeid": {"de": "Prinzessin"}}}, "CK")[3:])
        self.assertIn(rc, (0, 3))
        d = W._m420_daten("w")
        self.assertIn("manuell", {x["id"]: x for x in d["sprachen"]["de"]["befunde"]}["c001_00004_dl"]["arten"])
        z = {f["id"]: f for f in d["figuren"]}["zobeid"]
        self.assertEqual((z["anzeige"]["de"], z["anzeige_quelle"]["de"]), ("Prinzessin", "fest"))

    def test_kein_hoerspiel(self):
        self.werk(produkte=[dict(HS[0], inhalt="hoerbuch")])
        self.assertEqual(self.lauf().ergebnis["ergebnis"], "stopp")

    def test_kette(self):
        import run
        from pipeline import kette
        self.assertIn("420", run.UMGEBAUT)
        self.assertLess(S.STAGES.index("420"), S.STAGES.index("410"))
        self.assertIn("420", kette.vorgaenger("410"))
        self.assertIn("210", kette.vorgaenger("420"))
        self.assertNotIn("410", kette.vorgaenger("420"))


if __name__ == "__main__":
    unittest.main()
