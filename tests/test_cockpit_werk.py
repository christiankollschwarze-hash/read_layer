"""Phase 3, P3-1: Tests fuer cockpit/werk_api.py (Einzeltitel-Ansicht).
  py -3.11 -m unittest tests.test_cockpit_werk
"""
import json, os, sys, tempfile, time, unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from config import config
from pipeline import bestellung, status as S
from cockpit import werk_api as A

PROD = [{"sprache": "en", "inhalt": "text", "kanaele": ["taella"]},
        {"sprache": "de", "inhalt": "text", "kanaele": ["taella"]}]


def B():
    return bestellung.Bestellung(dict(quellsprache="en", produkte=PROD, fassung="modernisiert", herkunft="privat_upload",
                                      mandant="user:anna", besitzer="anna",
                                      rechte={"art": "gemeinfrei", "bearbeitung": True}))


class T(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self._wd, self._lesen = config.work_dir, bestellung.lesen
        config.work_dir = lambda b: self.tmp.name
        bestellung.lesen = lambda w: B()
        reg = os.path.join(self.tmp.name, "rollen.json")
        with open(reg, "w", encoding="utf-8") as f:
            json.dump({"standard": "CK", "nutzer": {"CK": {"rolle": "admin"}, "anna": {"rolle": "kurator"},
                                                     "bob": {"rolle": "kurator"}}}, f)
        self._env = os.environ.get("READLAYER_ROLLEN")
        os.environ["READLAYER_ROLLEN"] = reg
        self.w = "u-test"

    def tearDown(self):
        config.work_dir, bestellung.lesen = self._wd, self._lesen
        if self._env is None:
            os.environ.pop("READLAYER_ROLLEN", None)
        else:
            os.environ["READLAYER_ROLLEN"] = self._env
        self.tmp.cleanup()

    def _stand(self):
        from pipeline import kette
        S.bedarf_setzen(self.w, kette.bedarf(B()))
        for s in ("080", "090", "095", "150", "115", "120", "190", "195", "200", "210", "300"):
            S.ergebnis(self.w, s, "auto")
        S.ergebnis(self.w, "310", "auto", scope="c001/de")
        S.ergebnis(self.w, "310", "mensch", gruende=["Treue 98 %"], ruecksprung="300", scope="c002/de",
                   metriken={"treue": 0.98, "liste": [1, 2], "klein": {"a": 1}, "gross": {"a": [1]}})

    def test_lesen_schreibt_nichts(self):
        d = A.werk(self.w)                                   # ohne status.json: nichts anlegen
        self.assertFalse(os.path.exists(S.pfad(self.w)))
        self.assertFalse(d["status_vorhanden"])
        self._stand()
        lies = lambda: open(S.pfad(self.w), "rb").read()
        roh = lies()
        A.werk(self.w)
        self.assertEqual(roh, lies())

    def test_stages_befunde_naechster(self):
        self._stand()
        d = A.werk(self.w)
        st = {s["stage"]: s for s in d["stages"]}
        self.assertEqual([s["stage"] for s in d["stages"]], S.STAGES)
        self.assertEqual(st["310"]["zustand"], "mensch")
        self.assertEqual(st["310"]["befunde"], ["c002/de: Treue 98 %"])
        self.assertEqual(st["310"]["ruecksprung_ziele"], [{"ziel": "300", "scope": "c002/de"}])
        self.assertEqual(st["310"]["teile"]["c002/de"]["metriken"], {"treue": 0.98, "liste": "1, 2", "klein": "a=1", "gross": "{a}"})
        self.assertFalse(st["500"]["bestellt"])
        self.assertEqual(st["500"]["zustand"], "entfaellt")
        self.assertEqual(st["310"]["vorgaenger"], ["300"])
        self.assertEqual(d["naechster"], {"stage": "310", "monitor": "310", "zustand": "mensch", "ruecksprung": "300",
                                          "grund": "mensch"})
        self.assertEqual((st["300"]["nachbar"], st["310"]["mitlaeufer"], st["310"]["nachbar"]), ("310", ["300"], None))
        self.assertTrue(d["rechte"]["override"]["ok"])
        self.assertIn("095", [s["stage"] for s in d["stages"] if s["regler"]])

    def test_aktionen(self):
        self._stand()
        self.assertFalse(A.aktion(self.w, "entscheiden", "310", "CK", "", scope="c002/de", nach="frei")["ok"])
        r = A.aktion(self.w, "entscheiden", "310", "CK", "gegengehoert", scope="c002/de", nach="frei")
        self.assertEqual(r, {"ok": True, "zustand": "frei"})
        self.assertEqual(S.zustand(self.w, "310"), "frei")
        p = S.laden(self.w)["protokoll"][-1]
        self.assertEqual((p["aktion"], p["wer"], p["rolle"], p["grund"]), ("entscheidung", "CK", "admin", "gegengehoert"))
        r = A.aktion(self.w, "entscheiden", "310", "CK", "x", nach="frei")        # nicht mensch
        self.assertFalse(r["ok"])
        r = A.aktion(self.w, "override", "310", "anna", "x", nach="stopp")          # Kurator: kein Override
        self.assertFalse(r["ok"])
        self.assertIn("admin", r["fehler"])
        r = A.aktion(self.w, "zuruecksetzen", "310", "bob", "x")                    # fremdes Werk
        self.assertFalse(r["ok"])
        self.assertTrue(A.aktion(self.w, "zuruecksetzen", "310", "anna", "neu", scope="c002/de")["ok"])
        self.assertEqual(S.zustand(self.w, "310", "c002/de"), "offen")
        self.assertTrue(A.aktion(self.w, "override", "320", "CK", "Smoke", nach="frei")["ok"])
        self.assertEqual(S.laden(self.w)["stages"]["320"]["override"]["grund"], "Smoke")

    def test_mitlaufend(self):
        """Mitlaufende Stages (CK 28.11.2026): nur Anzeige – Zielstage zeigt sie, Ablauf (kette/run.py) unveraendert."""
        from pipeline import kette
        self._stand()
        d = A.werk(self.w)
        st = {s["stage"]: s for s in d["stages"]}
        self.assertEqual({s: st[s]["mitlaufend_in"] for s in ("080", "090", "190", "300", "320", "700")},
                         {"080": "095", "090": "095", "190": "120", "300": "310", "320": "310", "700": "710"})
        self.assertEqual((st["120"]["mitlaufend"], st["310"]["mitlaufend"], st["710"]["mitlaufend"]),
                         (["190"], ["300", "320"], ["700"]))
        self.assertIsNone(st["310"]["mitlaufend_in"])
        self.assertEqual(kette.NACHBAR, {"080": "095", "090": "095", "300": "310", "320": "330"})
        # Stopp einer mitlaufenden Stage: naechster Schritt fuehrt in den Monitor der Zielstage, dort mit Grund
        S.ergebnis(self.w, "310", "auto", scope="c002/de")
        S.ergebnis(self.w, "320", "stopp", gruende=["ID-Menge de unvollstaendig"], ruecksprung="310")
        d = A.werk(self.w)
        self.assertEqual((d["naechster"]["stage"], d["naechster"]["monitor"]), ("320", "310"))
        m = A.monitor(self.w, "310")
        x = {k["stage"]: k for k in m["mitlaeufer"]}
        self.assertEqual(list(x), ["300", "320"])
        self.assertEqual((x["320"]["zustand"], x["320"]["befunde"]), ("stopp", ["ID-Menge de unvollstaendig"]))
        self.assertEqual({k["stage"]: k["mitlaufend_in"] for k in m["kette"]}["320"], "310")
        # 700 bringt seinen Vertragsbericht in 710 mit (Daten oder Fehlertext, nie still weg)
        m7 = [k for k in A.monitor(self.w, "710")["mitlaeufer"] if k["stage"] == "700"][0]
        self.assertTrue("daten" in m7 or "daten_fehler" in m7)
        # ohne bestellte Zielstage bleibt die Stage sichtbar
        self.assertIsNone(A.mitlaufend_in("190", {"190", "195"}))
        self.assertEqual(A.mitlaufend_in("190", {"150", "190"}), "150")

    def test_lauf_ueberholt(self):
        """Alter Stopp im Log-Fenster: nicht mehr rot, wenn die anhaltenden Gates heute frei sind (CK 13.12.2026)."""
        self._stand()
        st = {"laeuft": False, "deutung": "stopp", "log": "Gate 300: AUTO\nGate 310 c002/de: STOPP\n  X   [stopp] Treue"}
        self.assertFalse(A._lauf_ueberholt(self.w, st))                       # 310 c002/de wartet noch
        S.ergebnis(self.w, "310", "auto", scope="c002/de")
        self.assertTrue(A._lauf_ueberholt(self.w, st))
        S.zuruecksetzen(self.w, "310", wer="CK", grund="neu", scope="c002/de")
        self.assertFalse(A._lauf_ueberholt(self.w, st))                       # offen ist nicht erledigt
        self.assertFalse(A._lauf_ueberholt(self.w, dict(st, deutung="fehler")))
        self.assertFalse(A._lauf_ueberholt(self.w, dict(st, log="Traceback")))

    def test_nachbar_monitor(self):
        self._stand()
        S.ergebnis(self.w, "300", "stopp", gruende=["Luecke"], ruecksprung="210")
        d = A.werk(self.w)
        self.assertEqual((d["naechster"]["stage"], d["naechster"]["monitor"]), ("300", "310"))
        m = A.monitor(self.w, "310")
        self.assertEqual([x["stage"] for x in m["mitlaeufer"]], ["300", "320"])          # 320 Anzeige in 310 (28.11.)
        self.assertEqual(m["mitlaeufer"][0]["ruecksprung_ziele"], [{"ziel": "210", "scope": None}])
        self.assertEqual({k["stage"]: k["nachbar"] for k in m["kette"]}["320"], "330")         # Ablauf unveraendert
        self.assertEqual([x["stage"] for x in A.monitor(self.w, "330")["mitlaeufer"]], [])
        # Monitor 310 "uebernehmen": 300 nicht frei -> run.py --only 300 vorweg; frei -> nichts
        self.assertEqual([a[1:5] for a in A.mitlauf_argv(self.w, "310", "CK")], [["run.py", self.w, "--only", "300"]])
        S.ergebnis(self.w, "300", "auto")
        self.assertEqual(A.mitlauf_argv(self.w, "310", "CK"), [])
        self.assertEqual(A.mitlauf_argv(self.w, "095", "CK"), [])                    # 080 laeuft ohnehin

    def test_kostenbefund_nicht_freigeben(self):
        from pipeline import kette
        S.bedarf_setzen(self.w, kette.bedarf(B()) | {"500"})
        S.ergebnis(self.w, "500", "mensch", ruecksprung="500", gruende=[
            "de: Kosten ~1.20 $ fuer 40 Saetze (gemini) nicht freigegeben – Mandant user – Freigabe im Cockpit (Monitor 500)"])
        st = S.laden(self.w)["stages"]["500"]
        self.assertTrue(A.nur_kosten("500", st))
        r = A.aktion(self.w, "entscheiden", "500", "CK", "ok", nach="frei")
        self.assertFalse(r["ok"])
        self.assertIn("Kostenfreigabe je Sprache", r["fehler"])
        self.assertEqual(S.zustand(self.w, "500"), "mensch")
        self.assertTrue(A.aktion(self.w, "entscheiden", "500", "CK", "spaeter", nach="stopp")["ok"])
        S.ergebnis(self.w, "500", "mensch", gruende=["de: Kosten ~1 $ nicht freigegeben", "Hoerprobe anhoeren"])
        self.assertFalse(A.nur_kosten("500", S.laden(self.w)["stages"]["500"]))   # gemischt: Knopf bleibt
        self.assertFalse(A.nur_kosten("310", {"zustand": "mensch", "gate": {"gruende": ["Kosten nicht freigegeben"]}}))

    def test_freigeben_gibt_teile_frei(self):
        self._stand()
        S.ergebnis(self.w, "310", "mensch", gruende=["Treue 97 %"], scope="c003/de")
        r = A.aktion(self.w, "entscheiden", "310", "CK", "alles gehoert", nach="frei")   # Stage ohne Scope
        self.assertEqual(r, {"ok": True, "zustand": "frei", "teile": ["c002/de", "c003/de"]})
        self.assertEqual((S.zustand(self.w, "310", "c002/de"), S.zustand(self.w, "310", "c003/de")), ("frei", "frei"))
        pr = [p for p in S.laden(self.w)["protokoll"] if p["aktion"] == "entscheidung"]
        self.assertEqual([p["scope"] for p in pr], ["c002/de", "c003/de"])
        S.ergebnis(self.w, "310", "mensch", gruende=["x"], scope="c004/de")
        S.ergebnis(self.w, "310", "stopp", gruende=["y"], scope="c005/de")
        r = A.aktion(self.w, "entscheiden", "310", "CK", "ok", nach="frei")               # Stopp-Teil bleibt
        self.assertEqual((r["zustand"], r["teile"]), ("stopp", ["c004/de"]))

    def test_lauf_folge(self):
        L = A.Laeufe()
        A_LOG = A.LOGDIR
        A.LOGDIR = self.tmp.name
        try:
            L.start(self.w, [[sys.executable, "-c", "print('eins')"], [sys.executable, "-c", "print('zwei')"]], "folge")
            for _ in range(200):
                if not L.state(self.w)["laeuft"]:
                    break
                time.sleep(0.05)
            st = L.state(self.w)
            self.assertEqual(st["exit"], 0)
            self.assertIn("eins", st["log"]); self.assertIn("zwei", st["log"])
            self.assertIn(" && ", st["cmd"])
            L.start(self.w, [[sys.executable, "-c", "import sys; sys.exit(2)"], [sys.executable, "-c", "print('nie')"]], "f2")
            for _ in range(200):
                if not L.state(self.w)["laeuft"]:
                    break
                time.sleep(0.05)
            st = L.state(self.w)
            self.assertEqual(st["exit"], 2)
            self.assertNotIn("nie", st["log"].replace("print('nie')", ""))
        finally:
            A.LOGDIR = A_LOG

    def test_letzter_lauf_aus_logdatei(self):
        L = A.Laeufe()
        A_LOG = A.LOGDIR
        A.LOGDIR = self.tmp.name
        try:
            self.assertIsNone(L.letzter(self.w))                                         # nie gelaufen
            L.start(self.w, [sys.executable, "-c", "print('hallo'); import sys; sys.exit(3)"], "test")
            for _ in range(200):
                if not L.state(self.w)["laeuft"]:
                    break
                time.sleep(0.05)
            self.assertEqual(L.letzter(self.w)["art"], "test")                           # Sitzung geht vor
            st = A.Laeufe().letzter(self.w)                                              # nach Neustart
            self.assertEqual((st["laeuft"], st["exit"], st["deutung"]), (False, 3, "mensch"))
            self.assertIn("hallo", st["log"])
            with open(os.path.join(self.tmp.name, f"werk_{self.w}-zwei_20990101_000000.log"), "w") as f:
                f.write("$ fremd\n")                                                     # anderes Werk, gleicher Anfang
            self.assertNotIn("fremd", A.Laeufe().letzter(self.w)["log"])
            with open(os.path.join(self.tmp.name, f"werk_{self.w}_20990101_000000.log"), "w") as f:
                f.write("$ run.py x --only 190\nalt\n")                                  # altes Log ohne Ende-Zeile
            st = A.Laeufe().letzter(self.w)
            self.assertEqual((st["exit"], st["deutung"], st["cmd"]), (None, None, "run.py x --only 190"))
        finally:
            A.LOGDIR = A_LOG

    def test_lauf_argv(self):
        self.assertEqual(A.lauf_argv(self.w, "fortsetzen", "CK")[1:], ["run.py", self.w, "--wer", "CK"])
        self.assertEqual(A.lauf_argv(self.w, "ab", "CK", von="300", live=True)[1:],
                         ["run.py", self.w, "--from", "300", "--live", "--wer", "CK"])
        self.assertEqual(A.lauf_argv(self.w, "nur", "CK", von="615")[3:5], ["--only", "615"])
        with self.assertRaises(ValueError):
            A.lauf_argv(self.w, "ab", "CK", von="999")
        with self.assertRaises(ValueError):
            A.lauf_argv(self.w, "bulk", "CK")

    def test_regler_argv(self):
        argv, akt = A.regler_argv(self.w, "615", {"--titel": "de=Die Spiegelschwestern\nen=--force", "--schrift": "84",
                                                  "--position": "unten", "--neu": True, "--trocken": False,
                                                  "--transparenz": "0,7"}, "CK")
        self.assertEqual(akt, "lauf")
        self.assertEqual(argv[1:], ["-m", "pipeline.s615_cover_final", self.w, "--wer", "CK",
                                    "--titel=de=Die Spiegelschwestern", "--titel=en=--force", "--schrift=84",
                                    "--position=unten", "--neu", "--transparenz=0.7"])
        self.assertEqual(A.regler_argv(self.w, "095", {"--produkt": "de:text:taella"}, "CK")[1], "bestellen")
        for st, w in (("615", {"--force": True}), ("615", {"--position": "mitte"}), ("500", {}),
                      ("410", {"--max-ensemble": "x"})):
            with self.assertRaises(ValueError):
                A.regler_argv(self.w, st, w, "CK")
        self.assertTrue(A.regler(self.w, "710", {"--bitrate": "96k"}, "CK", nur_vorschau=True)["cmd"].endswith("--bitrate=96k"))
        self.assertFalse(A.regler(self.w, "095", {"--default": True}, "bob")["ok"])     # Rechte vor Start

    def test_unterprozess_exit3_ist_mensch(self):
        L = A.Laeufe()
        A_LOG = A.LOGDIR
        A.LOGDIR = self.tmp.name
        try:
            L.start("u-zwei", [sys.executable, "-c", "import time; time.sleep(2)"], "lang")
            with self.assertRaises(RuntimeError):
                L.start("u-zwei", [sys.executable, "-c", "pass"], "zweiter")
            self.assertTrue(L.stop("u-zwei"))
            L.start(self.w, [sys.executable, "-c", "print('hallo'); import sys; sys.exit(3)"], "test")
            for _ in range(100):
                if not L.state(self.w)["laeuft"]:
                    break
                time.sleep(0.05)
            st = L.state(self.w)
            self.assertEqual((st["exit"], st["deutung"]), (3, "mensch"))
            self.assertIn("hallo", st["log"])
        finally:
            A.LOGDIR = A_LOG

    def test_ampel(self):
        self._stand()
        a = A.ampel(self.w)
        self.assertEqual((a["farbe"], a["blink"]), ("handlung", True))              # 310 wartet
        S.ergebnis(self.w, "300", "stopp", gruende=["Luecke"])
        self.assertEqual((A.ampel(self.w)["farbe"], A.ampel(self.w)["blink"]), ("angehalten", False))
        S.ergebnis(self.w, "320", "stopp", gruende=["Fehler: KeyError 'x'"])        # Ausnahme (run.py)
        self.assertEqual((A.ampel(self.w)["farbe"], A.ampel(self.w)["blink"]), ("fehler", True))
        S.start(self.w, "330")                                                      # Lauf ausserhalb Cockpit
        a = A.ampel(self.w)
        self.assertEqual((a["farbe"], a["laufend"][0]["stage"]), ("produktion", "330"))
        alt = time.time() - 3600                                                    # 1 h keine Aktivitaet
        for p in [self.tmp.name] + [os.path.join(self.tmp.name, f) for f in os.listdir(self.tmp.name)]:
            os.utime(p, (alt, alt))
        self.assertEqual((A.ampel(self.w)["farbe"], A.ampel(self.w)["blink"]), ("stockt", True))
        S.ergebnis(self.w, "330", "auto")
        S.ergebnis(self.w, "320", "auto")
        S.ergebnis(self.w, "300", "auto")
        S.entscheiden(self.w, "310", "frei", "CK", "ok", scope="c002/de")
        self.assertEqual(A.werk(self.w)["ampel"]["farbe"], "ruhe")

    def test_teilstopp_verdeckt_entscheidung_nicht(self):
        """12.12.2026: ein Teil auf Stopp, einer auf mensch -> Entscheidung genannt und freigebbar, Ausnahme gemeldet."""
        S.ergebnis(self.w, "620", "stopp", gruende=["kaputt"], scope="en:audio", wer="test",
                   pruefungen=[{"name": "x", "text": "kaputt", "fp": "1", "ausnehmbar": True, "bei_fehler": "stopp"}])
        S.ergebnis(self.w, "620", "mensch", gruende=["ansehen"], scope="en:text", wer="test")
        self.assertEqual(S.zustand(self.w, "620"), "stopp")
        a = A._ampel_aus(S.laden(self.w), config.work_dir(self.w), None)
        self.assertIn("620", a["entscheidung"])
        self.assertIn("Entscheidung offen", a["text"])
        r = A.aktion(self.w, "entscheiden", "620", "CK", "gelesen", nach="frei")
        self.assertEqual((r["ok"], r.get("teile")), (True, ["en:text"]), r)
        self.assertEqual(S.zustand(self.w, "620", scope="en:text"), "frei")
        r = A.aktion(self.w, "override", "620", "CK", "geprueft", scope="en:audio", nach="frei")
        self.assertIn("Ausnahme", r.get("hinweis") or "", r)

    def test_folge_weiter_bei_mensch(self):               # 28.11.2026: 520-Kette 400 -> 500 (mensch) -> 520
        alt = A.LOGDIR
        A.LOGDIR = tempfile.mkdtemp()
        try:
            def lauf(folge):
                L = A.Laeufe()
                L.start("x", folge, "t")
                j = L.jobs["x"]
                t0 = time.time()
                while j["exit"] is None and time.time() - t0 < 30:
                    time.sleep(0.1)
                with open(j["log"], encoding="utf-8") as f:
                    return j["exit"], f.read().count("$ ")
            ex = lambda c: [sys.executable, "-c", f"import sys;sys.exit({c})"]
            self.assertEqual(lauf([ex(3), ex(0)]), (3, 1))
            self.assertEqual(lauf([A.WeiterBeiMensch(ex(3)), ex(0)]), (0, 2))
            self.assertEqual(lauf([A.WeiterBeiMensch(ex(2)), ex(0)]), (2, 1))
        finally:
            A.LOGDIR = alt

if __name__ == "__main__":
    unittest.main()
