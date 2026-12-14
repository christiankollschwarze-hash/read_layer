"""Stage 500 neu, Etappe 5: Wortbruecke, Gate und Freigabe, Korrekturen des Menschen, Kosten-Ist, Monitor. Alles Attrappen.
py -3.11 tests/test_s500_abschluss.py"""
import contextlib, io, json, os, sys, unittest
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "cockpit"))
from config import config
from pipeline import bestellung, usage_log
from pipeline import produktion_abschluss as A
from pipeline import produktion_korrektur as KO
from pipeline import produktion_motoren as M
from pipeline import produktion_saetze as SZ
from pipeline import produktion_vertrag as V
from pipeline import s500_produktion as P
from pipeline import s511_vc_fish as s511
from pipeline import s530_wortzeiten as s530
from pipeline import status as S
from test_s500_hoerspiel import FIG, FREIGABE, ModalVC, Ohr
from test_s500_hoerspiel import Basis as _Basis
from test_s500_produktion import HOERBUCH, HOERSPIEL, Q
from test_s500_saetze import H1, KIPP, Lauscher, S1, S2, SatzSprecher

# 340: Quellwort i -> Stelle im Zieltext
ANKER = {S1: [(0, "Ich"), (2, "gehe"), (3, "heim"), (4, "sagte"), (5, "Alice")], S2: [(1, "Katze"), (2, "grinste")],
         H1: [(0, "Kapitel"), (1, "eins")]}


class Mithoerer(Lauscher):
    """Hoert den Solltext in der Sprache, um die es geht."""
    def __init__(self, lg, urteile=None):
        super().__init__(urteile)
        self.lg = lg

    def hoeren(self, jobs):
        return {i: {**r, "top": self.lg if r["top"] == "de" else r["top"]} for i, r in super().hoeren(jobs).items()}


class Basis(_Basis):
    def setUp(self):
        super().setUp()
        self.s340()

    def s340(self, **aendern):
        c = {}
        for t, (typ, q, z) in Q.items():
            c[t] = {"type": typ, "en": q, "de": z}
            if t in ANKER:
                c[t]["align_de"] = [{"i": i, "de": w, "de_span": [z.index(w), z.index(w) + len(w)]} for i, w in ANKER[t]]
        for t, f in aendern.items():
            c[t].update(f)
        self.schreib("340_wortalignment.json", {"content": c})

    def alles(self, sprachen=("en", "de"), urteile=None, vc=None, produkte=HOERSPIEL, werk=None, ohr=None, **kw):
        """Ganzer Lauf ueber mehrere Sprachen. -> {scope: Gate}"""
        self.motor, self.vc = SatzSprecher(), vc or ModalVC()
        self.werk(produkte=produkte, **(werk or {}))
        self.ohr = ohr or Ohr(self.motor)
        with mock.patch.object(M, "motor_fuer", lambda *a: self.motor), mock.patch.object(M, "Ausrichter", lambda *a: self.ohr), \
                mock.patch.object(M, "Hoerer", lambda w, lg, art: Mithoerer(lg, {k: list(v) for k, v in (urteile or {}).items()})), \
                mock.patch.object(s511.subprocess, "run", self.vc), contextlib.redirect_stdout(io.StringIO()):
            return {g.scope: g for g in P.run("w", wer="test", sprachen=list(sprachen), **kw)}

    def urteile(self, gates):
        return dict(zip(gates, self.ergebnis(gates.values())))

    def bruecke(self):
        with open(V.wortbruecke_pfad("w"), encoding="utf-8") as f:
            d = json.load(f)
        self.assertEqual(V.form_fehler("wortbruecke", d), [])
        return d

    def korr(self):
        return SZ.korrekturen("w")


class Wortbruecke(Basis):
    def test_wie_die_alte_kette(self):
        """Dieselben Wortzeiten in der Ablage der Altkette ergeben dieselbe Bruecke."""
        g = self.alles()
        self.assertEqual(self.urteile(g), {"en:hoerbuch": "auto", "en:hoerspiel": "freigabe", "de:hoerbuch": "auto",
                                           "de:hoerspiel": "freigabe"})
        neu = self.bruecke()
        for lg in ("en", "de"):
            m = V.manifest_laden("w", lg)
            for spur in V.SPUREN:
                tags = {k.split("/")[1]: x["woerter"] for k, x in m.eintraege.items() if k.startswith(spur + "/")}
                with open(s530.pfad("w", lg, spur), "w", encoding="utf-8") as f:
                    json.dump({"tags": tags}, f)
        with open(config.work_path("w", "340_wortalignment"), encoding="utf-8") as f:
            s530.bruecke("w", bestellung.lesen("w"), json.load(f), s530.REGLER_STD)
        with open(s530.bruecke_pfad("w"), encoding="utf-8") as f:
            self.assertEqual(neu, json.load(f))
        x = neu["je_ziel"]["de"]
        self.assertEqual(x["anker_quote"], 1.0)
        heim = next(w for w in x["tags"][S1] if w["i"] == 3)
        self.assertTrue(heim["t"] and heim["tz"] and heim["ths"] and heim["tzhs"])
        self.assertNotIn("ths", x["tags"][S2][0])                          # ohne Figur: kein eigener Hoerspiel-Clip
        self.assertEqual(g["de:hoerbuch"].metriken["anker_zeit_de"], 1.0)

    def test_sprache_fuer_sprache(self):
        self.alles(["de"])
        x = self.bruecke()["je_ziel"]["de"]
        self.assertTrue(all(w["t"] is None and w["tz"] for w in x["tags"][S2]))
        self.assertEqual(x["anker_quote"], 1.0)                            # Englisch fehlt noch: zaehlt nicht als Luecke
        self.alles(["en"])
        self.assertTrue(all(w["t"] and w["tz"] for w in self.bruecke()["je_ziel"]["de"]["tags"][S2]))

    def test_fehlende_anker_fragt_der_mensch_einmal_je_stand(self):
        luecke = lambda n: {"align_de": [{"i": i, "de_span": [0, 3] if i >= n else [90, 95]} for i in range(6)]}
        self.s340(**{S1: luecke(1)})
        g = self.alles(["de"])["de:hoerbuch"]
        self.assertEqual((g.ergebnis["ergebnis"], g.ergebnis["ruecksprung"]), ("mensch", "340"))
        S.entscheiden("w", "500", "frei", "CK", "geprueft", scope="de:hoerbuch")
        self.assertEqual(self.alles(["de"])["de:hoerbuch"].ergebnis["ergebnis"], "auto")       # Freigabe gilt weiter
        self.s340(**{S1: luecke(3)})                                       # neues 340, mehr Luecken: andere Frage
        self.assertEqual(self.alles(["de"])["de:hoerbuch"].ergebnis["ergebnis"], "mensch")

    def test_340_mit_anderem_text_haelt_vor_der_ersten_ausgabe(self):
        self.s340(**{S1: {"de": "Ich gehe heim, sagte Alice."}})
        g = self.alles(["de"])["de:hoerbuch"]
        self.assertEqual((g.ergebnis["ergebnis"], g.ergebnis["ruecksprung"], self.motor.verlauf), ("stopp", "400", []))
        self.assertIn(S1, g.ergebnis["gruende"][0])

    def test_ohne_anker_entfaellt_sie(self):
        self.alles(["de"])
        self.s340(**{t: {"align_de": []} for t in ANKER})
        self.assertEqual(self.alles(["de"])["de:hoerbuch"].ergebnis["ergebnis"], "auto")
        self.assertFalse(os.path.exists(V.wortbruecke_pfad("w")))
        self.assertEqual([f for f in os.listdir(self.wd) if f.endswith(".tmp")], [])


class Freigabe(Basis):
    def frei(self, sc="de:hoerspiel"):
        S.entscheiden("w", "500", "frei", "CK", "angehoert", scope=sc)

    def test_hoerspiel_immer_mensch_bis_zur_freigabe(self):
        g = self.alles(["de"])
        self.assertEqual(g["de:hoerspiel"].ergebnis["gruende"], [FREIGABE])
        self.frei()
        g = self.alles(["de"])
        self.assertEqual(self.urteile(g), {"de:hoerbuch": "auto", "de:hoerspiel": "auto"})
        self.assertEqual((self.motor.verlauf, self.vc.laeufe), ([], []))
        self.assertEqual(S.zustand("w", "500", "de:hoerspiel"), "frei")
        self.frisch()                                                      # andere Zielstimme: neuer Klang, neue Freigabe
        vc = ModalVC()
        vc.laeufe.append([])                                               # die Attrappe spricht im zweiten Lauf anders
        self.assertEqual(self.alles(["de"], vc=vc)["de:hoerspiel"].ergebnis["gruende"], [FREIGABE])

    def test_wortzeit_von_hand_ist_ein_neues_ergebnis(self):
        g = self.alles(["de"])
        self.frei()
        w = V.manifest_laden("w", "de").get(f"hoerspiel/{S1}")["woerter"][1]
        KO.wortzeiten("w", "de", "hoerspiel", S1, {1: (w["t0"], w["t1"] + .02)}, "CK")
        n = self.alles(["de"])
        self.assertEqual(self.urteile(n), {"de:hoerbuch": "auto", "de:hoerspiel": "freigabe"})
        h = lambda x, sc: x[sc].metriken["ausgabe_hash"]
        self.assertEqual(h(g, "de:hoerbuch"), h(n, "de:hoerbuch"))
        self.assertNotEqual(h(g, "de:hoerspiel"), h(n, "de:hoerspiel"))

    def test_hoerspiel_haengt_auch_an_den_erzaehlersaetzen(self):
        g = self.alles(["de"])
        self.frei()
        x = V.manifest_laden("w", "de").get(f"hoerbuch/{S2}")["woerter"][0]
        KO.wortzeiten("w", "de", "hoerbuch", S2, {0: (x["t0"], x["t1"] + .02)}, "CK")
        n = self.alles(["de"])
        self.assertEqual(n["de:hoerspiel"].ergebnis["gruende"], [FREIGABE])
        self.assertNotEqual(g["de:hoerbuch"].metriken["ausgabe_hash"], n["de:hoerbuch"].metriken["ausgabe_hash"])

    def test_verlag_immer_mensch(self):
        with mock.patch.object(bestellung.Bestellung, "mandant_art", "verlag"), mock.patch.dict(P.REGLER_STD, {"budget": 0.0}):
            g = self.alles(["de"], produkte=HOERBUCH, kosten_freigeben=9)
            self.assertIn("Verlagswerk", g["de:hoerbuch"].ergebnis["gruende"][0])
            self.frei("de:hoerbuch")
            self.assertEqual(self.alles(["de"], produkte=HOERBUCH)["de:hoerbuch"].ergebnis["ergebnis"], "auto")

    def test_mock_audio_im_live_lauf(self):
        self.alles(["de"], produkte=HOERBUCH)
        with mock.patch.object(A, "mock_saetze", lambda *a: [S1]):
            g = self.alles(["de"], produkte=HOERBUCH)["de:hoerbuch"]
        self.assertEqual(g.ergebnis["ergebnis"], "stopp")
        self.assertIn("im Live-Lauf", g.ergebnis["gruende"][0])

    def test_rest_der_hoerliste(self):
        g = self.alles(["de"], produkte=HOERBUCH, urteile={S1: [KIPP]})["de:hoerbuch"]
        self.assertEqual(g.ergebnis["ergebnis"], "mensch")
        with self.assertRaises(ValueError):
            KO.annehmen("w", "de", "hoerbuch", [S1], "CK", " ")
        KO.annehmen("w", "de", "hoerbuch", [S1], "CK", "klingt richtig")
        self.assertEqual(self.alles(["de"], produkte=HOERBUCH)["de:hoerbuch"].ergebnis["ergebnis"], "auto")
        self.assertEqual(self.motor.verlauf, [])


class Korrekturen(Basis):
    def test_wortzeit_im_hoerspiel_ueberlebt_den_ungenauen_einbau(self):
        """Praat liefert bei jedem Aufruf einen leicht anderen Ton: ein Neubau wuerde die Korrektur sofort entwerten."""
        self.alles(["de"])
        x = V.manifest_laden("w", "de").get(f"hoerspiel/{S1}")
        alt = x["woerter"][1]
        KO.wortzeiten("w", "de", "hoerspiel", S1, {1: (alt["t0"], alt["t1"] + .03)}, "CK")
        with mock.patch.object(s511, "montage", side_effect=AssertionError("neu eingebaut")):
            self.alles(["de"])
            y = V.manifest_laden("w", "de").get(f"hoerspiel/{S1}")
            self.assertEqual(y["woerter"][1], {"i": 1, "t0": alt["t0"], "t1": round(alt["t1"] + .03, 3), "manuell": True})
            self.assertEqual((y["roh"]["datei_hash"], y["datei_hash"]), (x["roh"]["datei_hash"], x["datei_hash"]))
            KO.wortzeiten("w", "de", "hoerspiel", S1, {2: tuple(x["woerter"][2][k] for k in ("t0", "t1"))}, "CK")
            self.assertEqual(sorted(self.korr()["wortzeiten"][f"de/hoerspiel/{S1}"]["woerter"]), ["1", "2"])     # ergaenzt
            os.remove(V.korrekturen_pfad("w"))
            self.alles(["de"])
            self.assertEqual(V.manifest_laden("w", "de").get(f"hoerspiel/{S1}")["woerter"], x["woerter"])
        with self.assertRaises(ValueError):
            KO.wortzeiten("w", "de", "hoerspiel", S1, {1: (0.1, 99)}, "CK")

    def test_grenzen_eines_blocks(self):
        self.alles(["de"])
        e, m = self.eingang(), V.manifest_laden("w", "de")
        block = e["bloecke"][0]["id"]
        z = SZ.grenzen_zeigen(e, m, block, self.korr())
        self.assertEqual([(x["tid"], x["fig"]) for x in z["stuecke"]], [(H1, "Erzaehler"), (S1, "Alice"), (S1, "Erzaehler")])
        self.assertEqual((len(z["auto"]), z["grenzen"], z["hand"]), (2, z["auto"], {"schnitt": False, "abschnitte": []}))
        sp, roh = m.get(f"hoerbuch/{S1}")["spannen"], m.get(f"hoerbuch/{S1}")["roh"]
        self.assertAlmostEqual(z["auto"][1], roh["a"] + sp[0]["b"], delta=.002)               # zeigt, was geschnitten wurde
        self.assertTrue(m.get(f"hoerbuch/{H1}")["roh"]["b"] <= z["auto"][0] + .13)
        with self.assertRaises(ValueError):
            KO.grenzen("w", e, block, [z["auto"][1], z["auto"][0]], "CK")
        with self.assertRaises(ValueError):
            KO.grenzen("w", e, block, z["auto"][:1], "CK")
        # nur die Grenze im Satz verschoben: die Satzgrenze bleibt automatisch
        KO.grenzen("w", e, block, [z["auto"][0], z["auto"][1] + .04], "CK")
        self.assertEqual((self.korr()["schnitt"], list(self.korr()["abschnitte"])), ({}, [f"de/{S1}"]))
        self.alles(["de"])
        self.assertEqual((self.motor.verlauf, self.vc.laeufe), ([], [[FIG]]))
        n = V.manifest_laden("w", "de")
        self.assertAlmostEqual(n.get(f"hoerbuch/{S1}")["spannen"][0]["b"], sp[0]["b"] + .04, delta=.002)
        y = SZ.grenzen_zeigen(e, n, block, self.korr())
        self.assertEqual((y["auto"], y["hand"]["abschnitte"]), (z["auto"], [S1]))
        self.assertAlmostEqual(y["grenzen"][1], z["auto"][1] + .04, delta=.002)
        # Satzgrenze dazu, danach alles wieder automatisch
        KO.grenzen("w", e, block, [z["auto"][0] - .03, z["auto"][1]], "CK")
        self.assertEqual((list(self.korr()["schnitt"]), self.korr()["abschnitte"]), ([f"de/{block}"], {}))
        KO.grenzen("w", e, block, z["auto"], "CK")
        self.assertEqual((self.korr()["schnitt"], self.korr()["abschnitte"]), ({}, {}))

    def test_regler(self):
        KO.regler("w", {"lufs": -19.0, "versuche": 2, "tempo.fish": 0.95})
        r = lambda: bestellung.lesen("w").roh["produktion_regler"]
        self.assertEqual(r(), {"lufs": -19.0, "tempo": {"fish": 0.95}})    # Standardwerte werden nicht gespeichert
        KO.regler("w", {"lufs": None, "tempo.fish": None})
        self.assertEqual(r(), {})
        for falsch in ({"lufs": -5}, {"unfug": 1}, {"tempo": 1}, {"tempo.fish": 9}, {"lufs.x": 1}, {"lufs": "laut"}):
            with self.assertRaises(ValueError):
                KO.regler("w", falsch)
        self.assertEqual(r(), {})

    def cli(self, *argv):
        with mock.patch.object(P, "run", lambda *a, **k: []), contextlib.redirect_stdout(io.StringIO()) as out:
            return P.main(["w", "--wer", "CK", *argv]), out.getvalue()

    def test_schalter(self):
        self.alles(["de"])
        e = self.eingang()
        block, x = e["bloecke"][0]["id"], V.manifest_laden("w", "de").get(f"hoerbuch/{S1}")["woerter"][1]
        with mock.patch("pipeline.s080_mandant.darf") as darf:
            rc, out = self.cli(f"--annehmen=de:hoerbuch:{S1}", f"--annehmen=de:block:{block}", "--grund=gut", "--regler=lufs=-19",
                               "--regler=figur_pegel=false", f"--zeit=de:hoerbuch:{S1}:1={x['t0']},{x['t1']}",
                               f"--grenzen=de:{block}=1.0,2.0", "--fish-weg=de=api")
            self.assertEqual(rc, 0, out)
            darf.assert_called_once_with("w", "entscheiden", "CK")
        k, roh = self.korr(), bestellung.lesen("w").roh
        self.assertEqual(sorted(k["annahmen"]), sorted([f"de/block/{block}", f"de/hoerbuch/{S1}"]))
        self.assertEqual((k["annahmen"][f"de/block/{block}"]["wer"], list(k["wortzeiten"])), ("CK", [f"de/hoerbuch/{S1}"]))
        self.assertEqual((k["schnitt"][f"de/{block}"]["grenzen"], k["abschnitte"][f"de/{S1}"]["grenzen"]), ([1.0], [2.0]))
        self.assertEqual((roh["produktion_regler"], roh["fish_weg"]), ({"lufs": -19, "figur_pegel": False}, {"de": "api"}))
        with mock.patch("pipeline.s080_mandant.darf", side_effect=PermissionError("nein")):
            self.assertEqual(self.cli("--regler=lufs=-20")[0], 1)
            self.assertEqual(self.cli("--kosten-freigeben=de=1")[0], 1)
            self.assertEqual(self.cli()[0], 0)
        with mock.patch("pipeline.s080_mandant.darf"):
            self.assertEqual(self.cli("--regler=lufs=-20", "--trocken")[0], 1)
            self.assertEqual(self.cli("--zeit=de:hoerbuch:x=1,2")[0], 1)
        self.assertEqual(bestellung.lesen("w").roh["produktion_regler"]["lufs"], -19)


class KostenIst(Basis):
    def test_je_teil(self):
        """Was die Attrappen buchen, landet unter Stage 500 bei Sprache und Teil; Altzeilen zaehlen nicht mit."""
        usage_log.log_gpu("w", "500", 3600, extra={"sprache": "de"})       # Altkette ohne Teil
        echt = SatzSprecher.sprechen

        def sprechen(mo, block, versuch, ziel):
            usage_log.log_stueck("probe", 1, extra={"usd": 0.25})
            return echt(mo, block, versuch, ziel)
        with mock.patch.object(SatzSprecher, "sprechen", sprechen):
            k = self.alles(["de"])["de:hoerspiel"].metriken["kosten_ist"]
        self.assertEqual((k["synthese"]["aufrufe"], k["synthese"]["usd"]), (2, 0.5))
        self.assertEqual(k["vc"]["aufrufe"], 1)                            # Bericht der VC-Attrappe: 12 s
        self.assertGreater(k["vc"]["usd"], 0)
        self.assertEqual((k["lauf"], k["usd"]), (k["usd"], round(0.5 + k["vc"]["usd"], 4)))
        self.assertEqual({r["stage"] for r in usage_log.zeilen("w")}, {"500"})
        self.assertEqual(self.alles(["de"])["de:hoerspiel"].metriken["kosten_ist"]["lauf"], 0)


class Monitor(Basis):
    """Cockpit: Daten, Teile und Aufruf fuer Werke auf dem neuen Weg."""
    def setUp(self):
        super().setUp()
        import werk_api
        self.A = werk_api
        for n in ("motor_fuer", "Ausrichter"):
            p = mock.patch.object(M, n)
            x = p.start().return_value
            x.kosten.return_value, x.pruefen.return_value = 0.5, None
            self.addCleanup(p.stop)
        p = mock.patch.object(M, "Hoerer")
        p.start().return_value.kosten.return_value = 0.1
        self.addCleanup(p.stop)
        p = mock.patch.object(werk_api, "BASE", self.d)         # Pfade relativ zur Testablage
        p.start()
        self.addCleanup(p.stop)

    def test_vor_dem_ersten_lauf(self):
        d = self.A._m500_daten("w")
        self.assertTrue(d["neu"])
        self.assertEqual((d["plan_fehler"], sorted(d["spuren"])), (None, ["de/hoerbuch", "de/hoerspiel", "en/hoerbuch", "en/hoerspiel"]))
        x = d["sprachen"]["de"]
        self.assertEqual((x["vertont"], x["geprueft"], x["zurueck"], x["kosten_ist"]["usd"]), (0, 0, 0, 0))
        self.assertGreater(x["kosten"]["usd"], 0)
        self.assertEqual(sorted(x["motor"]), ["engine", "modell", "stufe", "weg", "weg_grund"])
        self.assertIsNone(d["spuren"]["de/hoerbuch"]["kennzahlen"])
        json.dumps(d)                                              # geht so an den Browser

    def test_nach_dem_lauf(self):
        self.alles(["de"], urteile={S1: [KIPP]})
        vor = {f: os.path.getmtime(os.path.join(self.wd, f)) for f in os.listdir(self.wd)}
        d = self.A._m500_daten("w")
        self.assertEqual({f: os.path.getmtime(os.path.join(self.wd, f)) for f in os.listdir(self.wd)}, vor)      # liest nur
        json.dumps(d)
        b = d["sprachen"]["de"]["bloecke"]
        self.assertEqual((d["sprachen"]["de"]["vertont"], d["sprachen"]["de"]["geprueft"], d["sprachen"]["de"]["zurueck"]), (len(b), len(b), 1))
        s = d["spuren"]["de/hoerbuch"]
        self.assertEqual([(x["id"], x["stand"], x["hart"]) for x in s["liste"]], [(S1, "offen", True)])
        self.assertTrue(s["liste"][0]["roh"] and s["liste"][0]["endfassung"])
        self.assertEqual((s["stand"], s["kapitel"][0]["lufs_aus"]), ("mensch", False))
        self.assertEqual(d["bruecke"], {"de": 1.0})
        KO.annehmen("w", "de", "hoerbuch", [S1], "CK", "gut")
        self.alles(["de"])
        x, = self.A._m500_daten("w")["spuren"]["de/hoerbuch"]["liste"]
        self.assertEqual((x["stand"], x["annahme"]["grund"]), ("angenommen", "gut"))

    def test_hoerproben_je_figur(self):
        self.alles(["de"])
        p = self.A._m500_daten("w")["spuren"]["de/hoerspiel"]["proben"]
        self.assertEqual([(x["fig"], x["id"]) for x in p], [("Alice", S1)])
        self.assertTrue(p[0]["audio"])

    def test_teile(self):
        self.alles(["de"])
        r = self.A.monitor_teil("w", "500", {"art": "satz", "lg": "de", "spur": "hoerspiel", "id": S1})
        self.assertEqual((len(r["tags"]), [y["fig"] for y in r["spannen"]]), (len(r["tokens"]), ["Alice", "Erzaehler"]))
        self.assertTrue(r["audio"] and r["roh"])
        block = self.eingang()["bloecke"][0]["id"]
        z = self.A.monitor_teil("w", "500", {"art": "schnitt", "lg": "de", "block": block})
        self.assertEqual((len(z["grenzen"]), len(z["beitraege"]), z["hand"]), (2, 3, False))
        KO.grenzen("w", self.eingang(), block, [z["auto"][0], z["auto"][1] + .05], "CK")
        z = self.A.monitor_teil("w", "500", {"art": "schnitt", "lg": "de", "block": block})
        self.assertEqual((z["hand"], z["hand_wer"]), (True, "CK"))
        for q in ({"art": "satz", "lg": "fr", "id": S1}, {"art": "satz", "lg": "de", "id": "x"}, {"art": "schnitt", "lg": "de", "block": "x"}):
            self.assertIn("fehler", self.A.monitor_teil("w", "500", q))

    def test_aufruf(self):
        ruf = lambda e: self.A._m500_argv("w", e, "CK")[5:]
        self.assertEqual(ruf({}), ["CK"])
        self.assertEqual(ruf({"trocken": True, "sprache": ["de"]})[1:], ["--sprache=de", "--trocken"])
        a = ruf({"neu": {"de": [S1]}, "kosten_freigeben": {"de": 0.5}, "annehmen": {"de/block": ["b1"], "de/hoerspiel": [S1]},
                 "grund": "gut  so", "zeit": {"de/hoerbuch": {S2: {"1": [0.1, 0.4]}}}})
        self.assertEqual(a[1:], ["--kosten-freigeben=de=0.5", f"--neu=de:{S1}", "--annehmen=de:block:b1", f"--annehmen=de:hoerspiel:{S1}",
                                 "--grund=gut so", f"--zeit=de:hoerbuch:{S2}:1=0.1,0.4", "--sprache=de"])
        self.assertEqual(ruf({"regler": {"lufs": -19, "figur_pegel": False, "tempo.fish": None}, "fish_weg": {"de": "api"}})[1:],
                         ["--regler=lufs=-19", "--regler=figur_pegel=false", "--regler=tempo.fish=standard", "--fish-weg=de=api"])
        self.assertEqual(ruf({"schnitt": {"lg": "de", "block": "b1", "grenzen": [1, 2.5]}})[1:], ["--grenzen=de:b1=1.000,2.500", "--sprache=de"])
        for falsch in ({"annehmen": {"de/hoerbuch": [S1]}}, {"annehmen": {"fr/block": ["b"]}, "grund": "x"}, {"regler": {"lufs": 3}},
                       {"neu": {"de": ["a b"]}}, {"kosten_freigeben": {"de": 900}}, {"trocken": True, "regler": {"lufs": -19}},
                       {"schnitt": {"lg": "de", "block": "b", "grenzen": [2, 1]}}, {"fish_weg": {"de": "bahn"}}, {"sprache": ["fr"]}):
            with self.assertRaises(ValueError, msg=falsch):
                ruf(falsch)

    def test_altwerk_behaelt_seinen_monitor(self):
        self.werk(produkte=HOERBUCH, audio_produktion=None)
        self.assertIn("s500_vertonung_gemini", self.A._m500_argv("w", {"trocken": True}, "CK")[2])
        self.assertNotIn("neu", self.A._m500_daten("w"))


if __name__ == "__main__":
    unittest.main()
