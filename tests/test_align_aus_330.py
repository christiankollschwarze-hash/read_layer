"""330 liefert das Wort-Alignment in der Bewertung mit, 340 uebernimmt es (align_aus_330, 17.12.2026).
cd tests && py -3.11 -m unittest test_align_aus_330"""
import contextlib, io, json, os, re, sys, tempfile, unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from config import config
from pipeline import api_layer
from pipeline import status as S
from pipeline import s330_rueckuebersetzung as P330
from pipeline import s340_wortalignment as P340

Q = {"c001_00001_h": ("h", "Chapter IV", "Kapitel IV"),
     "c001_00002_s": ("s", "Margaret walked slowly to the old house.", "Margarete ging langsam zu dem alten Haus."),
     "c001_00003_s": ("s", "The door was open and the wind was cold.", "Die Tür war offen und der Wind war kalt."),
     "c002_00001_h": ("h", "Chapter V", "Kapitel V"),
     "c002_00002_s": ("s", "She knocked twice at the door.", "Sie klopfte zweimal an die Tür.")}
RICHTIG = {"c001_00001_h": ["Kapitel", "IV"],
           "c001_00002_s": ["Margarete", "ging", "langsam", "zu", "dem", "alten", "Haus"],
           "c001_00003_s": ["Die", "Tür", "war", "offen", "und", "der", "Wind", "war", "kalt"],
           "c002_00001_h": ["Kapitel", "V"],
           "c002_00002_s": ["Sie", "klopfte", "zweimal", "an", "die", "Tür"]}


REPARIERT = "Die Tür stand offen und der Wind war kalt."


def _spans(z, frags):
    out, cur = [], 0
    for i, f in enumerate(frags):
        if f:
            a = z.find(f, cur)
            a = z.find(f) if a < 0 else a
            out.append([i, [[a, a + len(f)]]])
            cur = a + len(f)
    return out


class TAlign330(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        r = self.tmp.name
        self.d = os.path.join(r, "w")
        os.makedirs(os.path.join(self.d, "work"))
        self.alt = (config.book_dir, config.work_dir, config.RUN_MODE, api_layer.call_model, config.BASE_DIR,
                    P340.PRUEFALIGNER, P340.PRUEFALIGNER_WARTE)
        P340.PRUEFALIGNER_WARTE = 0
        config.book_dir = lambda b: self.d
        config.work_dir = lambda b: os.path.join(self.d, "work")
        config.BASE_DIR = r
        config.RUN_MODE = "live"
        self.aufrufe = []          # (art, ids)
        self.bew_antwort = []      # je Bewertungsaufruf eine Funktion ids -> raw (leer = normal)
        self.align = {}            # id -> Wert unter "align" (Standard: RICHTIG)
        self.rueck_kaputt = 0      # so viele Rueckuebersetzungen liefern kaputtes JSON
        self.score = {}            # id -> Score in der Bewertung mit Alignment (Standard 95)

        def normal(ids):
            return json.dumps({i: {"score": self.score.get(i, 95), "align": self.align.get(i, {str(k): f for k, f in
                                                                             enumerate(RICHTIG[i])})} for i in ids},
                              ensure_ascii=False)
        self.normal = normal

        def fake(task, prompt, **kw):
            if task == "aligner":
                ids = re.findall(r'^ID "(c\d+_\d+_\w+)"$', prompt, re.M)
                self.aufrufe.append(("aligner", ids))
                return json.dumps({i: {str(k): f for k, f in enumerate(RICHTIG[i])} for i in ids}, ensure_ascii=False)
            if task == "validator":
                if "JOB 2" in prompt:
                    ids = re.findall(r'^ID "(c\d+_\d+_\w+)"$', prompt, re.M)
                    self.aufrufe.append(("bewertung_align", ids))
                    f = self.bew_antwort.pop(0) if self.bew_antwort else None
                    return (f or normal)(ids)
                teil = prompt.split("(as JSON")[-1]
                ids = re.findall(r'^\s+"(c\d+_\d+_\w+)":', teil, re.M)
                self.aufrufe.append(("bewertung", ids))
                return json.dumps({i: 95 for i in ids})
            teil = prompt.split("(as JSON")[-1]
            ids = re.findall(r'^\s+"(c\d+_\d+_\w+)":', teil, re.M)
            if prompt.startswith("Translate each sentence from de into en"):
                self.aufrufe.append(("rueck", ids))
                if self.rueck_kaputt:
                    self.rueck_kaputt -= 1
                    return '{"' + ids[0] + '": "abgebroch'
                texte = dict(re.findall(r'^\s+"(c\d+_\d+_\w+)": (".*")$', teil, re.M))
                return json.dumps({i: "BACK:" + json.loads(texte[i]) for i in ids}, ensure_ascii=False)
            ids = re.findall(r'"(c\d+_\d+_\w+)"', prompt)
            self.aufrufe.append(("reparatur", sorted(set(ids) & set(Q))))
            return json.dumps({i: REPARIERT for i in set(ids) & set(Q)}, ensure_ascii=False)
        api_layer.call_model = fake

        def pa(werk, lg, paare):
            return {p["id"]: _spans(p["z"], RICHTIG[p["id"]]) for p in paare}
        P340.PRUEFALIGNER = pa
        self.werk()

    def tearDown(self):
        (config.book_dir, config.work_dir, config.RUN_MODE, api_layer.call_model, config.BASE_DIR,
         P340.PRUEFALIGNER, P340.PRUEFALIGNER_WARTE) = self.alt
        self.tmp.cleanup()

    def werk(self):
        b = {"book_slug": "w", "quelle": "gutenberg", "quellsprache": "en", "fassung": "modernisiert",
             "mandant": "somnio", "produkte": [{"sprache": "de", "inhalt": "text", "kanaele": ["taella"]}],
             "rechte": {"art": "gemeinfrei", "bearbeitung": True, "versichert": {"wer": "t", "wann": "x"}}}
        with open(os.path.join(self.d, "book.json"), "w", encoding="utf-8") as f:
            json.dump(b, f)
        data = {"book_id": "w", "meta": {"profile": {}},
                "content": {k: {"type": t, "en": q, "de": z} for k, (t, q, z) in Q.items()}}
        with open(os.path.join(self.d, "work", "320_integritaet.json"), "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        S.ergebnis("w", "320", "auto", wer="test")

    def l330(self, **kw):
        with contextlib.redirect_stdout(io.StringIO()):
            return P330.run("w", wer="test", **kw)

    def l340(self, **kw):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            g = P340.run("w", wer="test", **kw)
        self.log340 = out.getvalue()
        return g

    def art(self, a):
        return [x[1] for x in self.aufrufe if x[0] == a]

    def a330(self):
        with open(os.path.join(self.d, "work", "330_alignment.json"), encoding="utf-8") as f:
            return json.load(f)["saetze"]

    def aus340(self):
        with open(os.path.join(self.d, "work", "340_wortalignment.json"), encoding="utf-8") as f:
            return json.load(f)["content"]

    # ---- 330 ----
    def test_regler_aus_unveraendert(self):
        g = self.l330(align_aus_330="aus")
        self.assertEqual(g.ergebnis["ergebnis"], "auto", g.bericht())
        self.assertEqual(len(self.art("bewertung")), 2)
        self.assertEqual(self.art("bewertung_align"), [])
        self.assertFalse(os.path.exists(P330.alignment_pfad("w")))
        self.assertEqual(g.metriken["align_aus_330"], "aus")

    def test_standard_an_fuer_neues_werk(self):
        g = self.l330()
        self.assertEqual(g.metriken["align_aus_330"], "an")
        self.assertTrue(os.path.exists(P330.alignment_pfad("w")))
        self.l340()
        self.assertEqual(self.art("aligner"), [])                       # 340 ohne Eintrag: an (Uebergabe da)

    def test_standard_bestand_bleibt_aus(self):
        self.l330(align_aus_330="aus")                                  # Bestand: 330 ohne Alignment gelaufen
        with open(os.path.join(self.d, "book.json"), encoding="utf-8") as f:
            b = json.load(f)
        b.pop("align_aus_330")                                          # kein Eintrag -> Standard
        with open(os.path.join(self.d, "book.json"), "w", encoding="utf-8") as f:
            json.dump(b, f)
        n = len(self.aufrufe)
        g = self.l330()
        self.assertEqual(g.metriken["align_aus_330"], "aus")
        self.assertEqual(len(self.aufrufe), n)                          # kein Neulauf aller Saetze
        self.l340()
        self.assertEqual(len(self.art("aligner")), 2)                   # 340 ohne Uebergabe: eigener Lauf

    def test_330_liefert_alignment(self):
        g = self.l330(align_aus_330="an")
        self.assertEqual(g.ergebnis["ergebnis"], "auto", g.bericht())
        self.assertEqual(self.art("bewertung"), [])
        a = self.a330()["de"]
        self.assertEqual(set(a), set(Q))
        e = a["c001_00002_s"]
        self.assertEqual(e["h"], P340.satz_hash(Q["c001_00002_s"][1], Q["c001_00002_s"][2]))
        self.assertEqual(e["v"], P330.PROMPT_V_ALIGN)
        self.assertEqual(e["a"]["1"], "ging")
        with open(os.path.join(self.d, "book.json"), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["align_aus_330"], "an")        # Regler je Werk gespeichert
        n = len(self.aufrufe)
        self.l330()
        self.assertEqual(len(self.aufrufe), n)                          # Checkpoint, Regler aus book.json

    def test_parse_fehler_halbieren(self):
        self.bew_antwort = [lambda ids: '{"c001_00001_h": {"score": 9'] * 1 + [lambda ids: "Leider kein JSON"]
        g = self.l330(align_aus_330="an")
        self.assertEqual(g.ergebnis["ergebnis"], "auto", g.bericht())
        b = self.art("bewertung_align")
        self.assertEqual(b[0], ["c001_00001_h", "c001_00002_s", "c001_00003_s"])
        self.assertEqual(b[1], ["c001_00001_h", "c001_00002_s"])         # halbiert, Teil 1 wieder kaputt
        self.assertEqual(b[2:4], [["c001_00001_h"], ["c001_00002_s"]])   # zweites Halbieren
        self.assertEqual(b[4], ["c001_00003_s"])
        self.assertGreaterEqual(g.metriken["halbiert"], 2)
        self.assertEqual(len(self.a330()["de"]), 5)
        self.assertTrue(all(x["a"] for x in self.a330()["de"].values()))

    def test_parse_rettung_ohne_neuanfrage(self):
        def kaputt(ids):                                                # Komma am Ende + abgeschnitten
            ok = json.loads(self.normal(ids))
            s = json.dumps({ids[0]: ok[ids[0]]}, ensure_ascii=False)[:-1] + ","
            return s + json.dumps(ids[1]) + ': {"score": 93, "align": {"0": "Margar'
        self.bew_antwort = [kaputt]
        g = self.l330(align_aus_330="an")
        b = self.art("bewertung_align")
        self.assertEqual(b[1:3], [["c001_00002_s"], ["c001_00003_s"]])   # erster Satz gerettet, Rest halbiert neu
        self.assertEqual(self.a330()["de"]["c001_00001_h"]["a"], {"0": "Kapitel", "1": "IV"})
        self.assertEqual(g.ergebnis["ergebnis"], "auto", g.bericht())

    def test_rueck_kaputt_halbiert(self):
        self.rueck_kaputt = 2
        g = self.l330(align_aus_330="an")
        self.assertEqual(g.ergebnis["ergebnis"], "auto", g.bericht())
        r = self.art("rueck")
        self.assertEqual(r[0], ["c001_00001_h", "c001_00002_s", "c001_00003_s"])
        self.assertIn(["c001_00001_h", "c001_00002_s"], r)              # halbiert statt gleiches Paket nochmal
        self.assertEqual(g.metriken["je_sprache"]["de"]["nicht_bewertbar"], 0)

    def test_ohne_score_im_checkpoint_neu(self):
        self.rueck_kaputt = 99
        g = self.l330(align_aus_330="an")
        self.assertEqual(g.metriken["je_sprache"]["de"]["nicht_bewertbar"], 5)
        self.rueck_kaputt = 0
        n = len(self.art("rueck"))
        g = self.l330()
        self.assertEqual(g.metriken["je_sprache"]["de"]["nicht_bewertbar"], 0)
        self.assertGreater(len(self.art("rueck")), n)

    def test_reparatur_ohne_alignment_offen_fuer_340(self):
        self.score = {"c001_00003_s": 40}
        g = self.l330(align_aus_330="an")
        self.assertEqual(g.metriken["repariert"], 1)
        self.assertEqual(self.art("reparatur"), [["c001_00003_s"]])
        self.assertEqual(self.art("bewertung"), [["c001_00003_s"]])     # Neubewertung mit Kurzprompt
        self.assertEqual(len(self.art("bewertung_align")), 2)           # nur die Hauptpakete
        e = self.a330()["de"]["c001_00003_s"]
        self.assertIsNone(e["a"])
        self.assertEqual(e["h"], P340.satz_hash(Q["c001_00003_s"][1], REPARIERT))
        RICHTIG["c001_00003_s_alt"] = RICHTIG["c001_00003_s"]
        RICHTIG["c001_00003_s"] = ["Die", "Tür", None, "offen", "und", "der", "Wind", "war", "kalt"]
        try:
            g = self.l340()
        finally:
            RICHTIG["c001_00003_s"] = RICHTIG.pop("c001_00003_s_alt")
        self.assertEqual(self.art("aligner"), [["c001_00003_s"]])        # nur der reparierte Satz
        self.assertEqual(g.metriken["je_sprache"]["de"]["aus_330"], 4)

    def test_satz_offen_score_bleibt(self):
        self.align = {"c001_00003_s": "kaputt", "c002_00002_s": {"x": "Sie"}}
        g = self.l330(align_aus_330="an")
        self.assertEqual(g.ergebnis["ergebnis"], "auto", g.bericht())
        a = self.a330()["de"]
        self.assertIsNone(a["c001_00003_s"]["a"])
        self.assertIsNone(a["c002_00002_s"]["a"])
        self.assertEqual(len(self.art("bewertung_align")), 2)           # kein Halbieren, Score war da
        self.assertEqual(g.metriken["alignment"]["de"], {"mit_alignment": 3, "offen": 2})
        self.assertEqual(g.metriken["je_sprache"]["de"]["bewertet"], 5)
        self.l340(align_aus_330="an")
        self.assertEqual(self.art("aligner"), [["c001_00003_s"], ["c002_00002_s"]])

    # ---- 340 ----
    def test_340_uebernimmt(self):
        self.l330(align_aus_330="an")
        g = self.l340()
        self.assertEqual(g.ergebnis["ergebnis"], "auto", g.bericht())
        self.assertEqual(self.art("aligner"), [])                       # kein eigener LLM-Lauf
        js = g.metriken["je_sprache"]["de"]
        self.assertEqual((js["aus_330"], js["eigener_lauf"]), (5, 0))
        self.assertEqual(js["inhalt_mit_anker"], 1.0)
        e = self.aus340()["c001_00002_s"]
        self.assertEqual(e["align_de"][1], {"i": 1, "en": "walked", "en_span": [9, 15], "de": "ging",
                                            "de_span": [10, 14], "source": "direct"})
        self.assertIn("aus 330 uebernommen 5 · neu angefragt 0", self.log340)

    def test_340_ohne_regler_eigener_lauf(self):
        self.l330(align_aus_330="an")
        with open(os.path.join(self.d, "book.json"), encoding="utf-8") as f:
            b = json.load(f)
        b["align_aus_330"] = "aus"
        with open(os.path.join(self.d, "book.json"), "w", encoding="utf-8") as f:
            json.dump(b, f)
        self.l340()
        self.assertEqual(len(self.art("aligner")), 2)

    def test_hash_abgleich(self):
        self.l330(align_aus_330="an")
        p = os.path.join(self.d, "work", "330_rueckuebersetzung.json")   # Satz nach 330 geaendert
        with open(p, encoding="utf-8") as f:
            d = json.load(f)
        d["content"]["c002_00002_s"]["de"] = "Sie klopfte zweimal an die Tür ."
        with open(p, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False)
        g = self.l340()
        self.assertEqual(self.art("aligner"), [["c002_00002_s"]])
        self.assertEqual(g.metriken["je_sprache"]["de"]["aus_330"], 4)

    def test_ausfall_neu(self):
        self.align = {"c001_00002_s": {"0": "Margarete", "1": "lief", "2": "Feld", "3": "Wald"}}   # 3 unresolved
        self.l330(align_aus_330="an")
        g = self.l340()
        self.assertEqual(self.art("aligner"), [["c001_00002_s"]])
        self.assertEqual(g.metriken["aus_330_ausfall"], 1)

    def test_handanker_vorrang(self):
        self.l330(align_aus_330="an")
        g = self.l340(anker_regler=["c001_00002_s:2=-", "c001_00003_s:3=kalt"])
        self.assertEqual(self.art("aligner"), [])
        al = self.aus340()["c001_00002_s"]["align_de"]
        self.assertEqual((al[2]["de"], al[2]["source"]), (None, "manuell"))
        al3 = self.aus340()["c001_00003_s"]["align_de"]
        self.assertEqual((al3[3]["de"], al3[3]["source"]), ("kalt", "manuell"))
        self.assertEqual(g.metriken["manuell"], 2)
        self.assertIn("Hand 2", self.log340)

    def test_kapitel_neu_eigener_lauf(self):
        self.l330(align_aus_330="an")
        self.l340()
        self.l340(kapitel=["2"])
        self.assertEqual(self.art("aligner"), [["c002_00001_h", "c002_00002_s"]])

    # ---- Bausteine ----
    def test_pakete_nach_woertern(self):
        it = [(f"c001_{i:05d}_s", " ".join(["w"] * n), "z") for i, n in enumerate([300, 150, 100, 20, 600, 5])]
        self.assertEqual([[x[0][-7:-2] for x in p] for p in P330.pakete(it, 20, 500)],
                         [["00000", "00001"], ["00002", "00003"], ["00004"], ["00005"]])
        self.assertEqual(len(P330.pakete(it * 10, 20, 10 ** 6)), 3)

    def test_parse_teilweise(self):
        ids = ["c001_00001_s", "c001_00002_s"]
        self.assertEqual(P330.parse_teilweise('{"c001_00001_s": 5, "c001_00002_s": 7,}', ids),
                         {"c001_00001_s": 5, "c001_00002_s": 7})
        self.assertEqual(P330.parse_teilweise('```json\n{"c001_00001_s": {"score": 5}, "c001_00002_s": {"sc', ids),
                         {"c001_00001_s": {"score": 5}})
        self.assertEqual(P330.parse_teilweise('{"c001_00001_s": {"score": 5}, x "c001_00002_s": {"score": 6}}', ids),
                         {"c001_00001_s": {"score": 5}, "c001_00002_s": {"score": 6}})
        self.assertEqual(P330.parse_teilweise(None, ids), {})

    def test_monitor_argv(self):
        from cockpit import werk_api as W
        a = W._m340_argv("w", {"aus_330": "an"}, "test")
        self.assertIn("--align-aus-330=an", a)
        with self.assertRaises(ValueError):
            W._m340_argv("w", {"aus_330": "ja"}, "test")


if __name__ == "__main__":
    unittest.main()
