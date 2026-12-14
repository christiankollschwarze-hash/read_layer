"""Stage 500 neu, Etappe 3: Satzschnitt, Satzpruefung, Lautheit. Nur Attrappen (kein Motor, kein Modal, keine FA, kein Whisper).
py -3.11 tests/test_s500_saetze.py"""
import contextlib, io, json, os, sys, unittest
from unittest import mock

import numpy as np
import scipy.ndimage, scipy.signal  # noqa: F401,E401 – vorab: der erste Import fragt Windows per Unterprozess, den die Sperre haelt

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from config import config
from pipeline import produktion_fliessband as F
from pipeline import produktion_motoren as M
from pipeline import produktion_saetze as SZ
from pipeline import produktion_vertrag as V
from pipeline import kanten
from pipeline import s500_produktion as P
from pipeline import s503_vertonung_fish as s503
from pipeline import schnittkern as KERN
from pipeline import s520_audio_pruefung as s520
from test_s500_fliessband import TAKT, WORT, Ohr, Sprecher, stamm
from test_s500_fliessband import Basis as _Basis
from test_s500_produktion import HOERBUCH

SR = M.SR
H1, S1, H2, S2 = "c001_00001_h", "c001_00002_s", "c002_00001_h", "c002_00002_s"


def ton(x, a, b, staerke=0.3, f=0.1):
    i, j = int(a * SR), int(b * SR)
    x[i:j] += staerke * np.sin(np.arange(j - i) * f).astype("float32")


class SatzSprecher(Sprecher):
    """Laesst ganze Saetze aus: stumm {(block, versuch): {tid, ...}}."""
    def __init__(self, stumm=None, **kw):
        super().__init__(**kw)
        self.stumm, self.weg = stumm or {}, {}

    def sprechen(self, block, versuch, ziel):
        r = super().sprechen(block, versuch, ziel)
        aus = self.stumm.get((block["id"], versuch)) or self.stumm.get((block["id"], "*")) or set()
        weg = {k for k, w in enumerate(F.lautwoerter(block)) if w[0].rsplit("_", 1)[0] in aus}
        self.weg[stamm(ziel)] = weg
        # leises Grundrauschen, Lautstaerke je Versuch anders: jede Aufnahme ist eine andere Datei
        x, _ = M.lesen(ziel)
        x = x * (0.5 + 0.1 * versuch) + np.random.default_rng(versuch).normal(0, 1e-4, len(x)).astype("float32")
        for k in weg:
            x[int((0.1 + k * TAKT) * SR):int((0.1 + k * TAKT + WORT) * SR)] *= 0
        M.schreiben(ziel, x)
        return r


class SatzOhr(Ohr):
    def rechnen(self, jobs):
        out = super().rechnen(jobs)
        for i, p, _ in jobs:
            out[i] = [(a, b, 0.1 if k in self.motor.weg[stamm(p)] else g) for k, (a, b, g) in enumerate(out[i])]
        return out


class Lauscher:
    """Whisper-Attrappe: hoert den Solltext; urteile {tid: [antwort je Anhoeren, ...]} (die letzte gilt weiter)."""
    preis = 0.0

    def __init__(self, urteile=None):
        self.urteile, self.laeufe = urteile or {}, []

    def pruefen(self):
        return None

    def kosten(self, saetze, zeichen):
        return self.preis * saetze

    def hoeren(self, jobs):
        if jobs:
            self.laeufe.append([j[0] for j in jobs])
        out = {}
        for i, p, t in jobs:
            assert os.path.exists(p)
            u = self.urteile.get(i) or [None]
            out[i] = (u.pop(0) if len(u) > 1 else u[0]) or {"top": "de", "p": 0.99, "text": t}
        return out


KIPP = {"top": "nl", "p": 0.01, "text": "iets heel anders in een andere taal"}


# ============================================================ Schnitt
class Schnitt(unittest.TestCase):
    """produktion_saetze.lagen an gebauten Klaengen (Rauschen -80 dB)."""
    def klang(self, dauer, *toene):
        x = np.random.default_rng(1).normal(0, 3e-5, int(dauer * SR)).astype("float32")
        for a, b, *s in toene:
            ton(x, a, b, *s)
        return x

    def lage(self, x, fenster, **kw):
        return SZ.lagen(x, SR, fenster, 0.05, 0.12, **kw)

    def test_raender_und_auslaut(self):
        x = self.klang(4, (0.5, 1.5), (1.5, 1.62, 0.01), (2.5, 3.5))       # leiser Auslaut hinter dem FA-Ende
        a, b = self.lage(x, [(0.5, 1.5), (2.5, 3.5)])
        self.assertAlmostEqual(a["a"], 0.45, delta=0.011)
        self.assertAlmostEqual(a["b"], 1.74, delta=0.011)                  # Auslaut ganz, dann 120 ms
        self.assertAlmostEqual(b["a"], 2.45, delta=0.011)
        for o in (a, b):
            self.assertAlmostEqual(o["rand"][0], 0.05, delta=0.011)
            self.assertAlmostEqual(o["rand"][1], 0.12, delta=0.011)
            self.assertEqual(o["kante"], [None, None])

    def test_atmer_bleibt_ganz_beim_naechsten_satz(self):
        x = self.klang(5, (0.5, 1.5), (2.1, 2.4, 0.002), (2.6, 3.5))       # Atmer -43 dB, 0,2 s vor dem Satz
        a, b = self.lage(x, [(0.5, 1.5), (2.6, 3.5)])
        self.assertLess(a["b"], 1.7)
        self.assertAlmostEqual(b["a"], 2.05, delta=0.015)
        self.assertAlmostEqual(b["rand"][0], 0.05, delta=0.011)            # Rand zaehlt ab dem Atmer

    def test_nachhall_ist_kein_atmer(self):
        x = self.klang(4, (0.5, 1.5), (1.5, 2.1, 0.0015), (2.5, 3.5))      # -46 dB, schliesst an den ersten Satz an
        _, b = self.lage(x, [(0.5, 1.5), (2.5, 3.5)])
        self.assertAlmostEqual(b["a"], 2.45, delta=0.011)

    def test_fremder_laut_bleibt_draussen(self):
        x = self.klang(9, (0.5, 1.5), (2.0, 5.0), (5.4, 6.5))              # 3 s Laut dazwischen: kein Atmer
        a, b = self.lage(x, [(0.5, 1.5), (5.4, 6.5)])
        self.assertAlmostEqual(a["b"], 1.62, delta=0.011)
        self.assertAlmostEqual(b["a"], 5.35, delta=0.011)

    def test_ohne_pause_am_leisesten_punkt(self):
        x = self.klang(3, (0.5, 1.48), (1.48, 1.52, 0.1), (1.52, 2.5))
        a, b = self.lage(x, [(0.5, 1.5), (1.5, 2.5)])
        self.assertAlmostEqual(a["b"], 1.5, delta=0.03)
        self.assertLessEqual(a["b"], b["a"] + 1e-6)                        # nichts doppelt
        self.assertGreater(a["kante"][1], KERN.PAUSE_DB)
        self.assertEqual(a["kante"][1], b["kante"][0])

    def test_satz_ohne_lautwort(self):
        """'1865.' hat kein Lautwort: der Klang zwischen den Nachbarn gehoert ihm; auch zwei hintereinander."""
        x = self.klang(6, (0.5, 1.0), (1.6, 2.2), (3.2, 3.8), (4.5, 5.5))
        o = self.lage(x, [(0.5, 1.0), None, None, (4.5, 5.5)])
        for v, a in zip(o, (0.45, 1.55, 3.15, 4.45)):
            self.assertAlmostEqual(v["a"], a, delta=0.011)
        self.assertAlmostEqual(o[1]["b"], 2.32, delta=0.011)
        o = self.lage(self.klang(2, (0.5, 1.0)), [None])
        self.assertAlmostEqual(o[0]["a"], 0.45, delta=0.011)

    def test_grenze_von_hand(self):
        x = self.klang(4, (0.5, 1.5), (1.8, 2.0), (2.5, 3.5))
        a, b = self.lage(x, [(0.5, 1.5), (2.5, 3.5)], hand=[2.2])
        self.assertLessEqual(a["b"], 2.2)
        self.assertAlmostEqual(b["a"], 2.45, delta=0.011)

    def alte_kette(self, x, fenster):
        """Altpfad mit MMS_FA-Zeiten: Schnittstelle wie kanten, danach Raender wie 520. -> Clips"""
        g = [0.0] + [kanten._schnitt(x, SR, s503._pegel(x), a[1], b[0]) for a, b in zip(fenster, fenster[1:])]
        g = [int(v * SR) for v in g] + [len(x)]
        return [s520.schneiden(x[a:b], (max(0, w[0] - a / SR), min(w[1] - a / SR, (b - a) / SR)), 0.05, 0.12, 1.0)[0]
                for a, b, w in zip(g, g[1:], fenster)]

    def test_schneidet_wie_die_alte_kette(self):
        """Ohne Atmer Sample fuer Sample dasselbe wie die vorhandene Mechanik; mit Atmer ist nur der Anfang laenger."""
        fenster = [(0.52, 1.5), (2.5, 3.45), (3.6, 4.2), (4.2, 5.0)]
        toene = [(0.5, 1.5), (1.55, 1.62, 0.02), (2.5, 3.5), (3.6, 4.18), (4.18, 4.22, 0.08), (4.22, 5.0)]
        for atmer in ([], [(2.1, 2.35, 0.002)]):
            x = self.klang(6, *toene, *atmer)
            neu = [SZ._clip(x, SR, o["a"], o["b"]) for o in self.lage(x, fenster)]
            for k, (n, a) in enumerate(zip(neu, self.alte_kette(x, fenster))):
                if atmer and k == 1:
                    self.assertAlmostEqual((len(n) - len(a)) / SR, 0.4, delta=0.011)
                    n, a = n[-len(a) + 240:], a[240:]                  # hinter der Einblendung gleich
                np.testing.assert_array_equal(n, a)

    def test_kurzer_satz_ohne_pause_bleibt(self):
        """Zwei Saetze ohne Pause, Zeiten stossen aneinander: der Schnitt springt nicht in die naechste Pause."""
        x = self.klang(4, (0.5, 1.5), (1.5, 2.0), (2.5, 3.5))
        _, b, _ = self.lage(x, [(0.5, 1.5), (1.5, 2.0), (2.5, 3.5)])
        self.assertAlmostEqual(b["a"], 1.5, delta=0.03)
        self.assertAlmostEqual(b["b"], 2.12, delta=0.02)

    def test_ein_schnittkern_fuer_alle(self):
        self.assertIs(s503._pausenmitte, KERN._pausenmitte)
        self.assertIs(kanten._schnitt, KERN._schnitt)
        self.assertIs(s520.schneiden, KERN.schneiden)

    def test_zeiten_auf_lesetext(self):
        satz = {"lesetext": "Am 3. Mai ging er.", "sprechtext": "Am dritten Mai ging er.", "abbildung": [[3, 10, 3, 5]]}
        ww = [(w, 2 + k * .5, 2.4 + k * .5, .9) for k, w in enumerate(["am", "dritten", "mai", "ging", "er"])]
        lage = {"a": 1.9, "b": 4.5, "klang": (2.0, 4.4)}
        out, n = SZ._auf_lesetext(satz, ww, {}, lage)
        self.assertEqual((n, [w["i"] for w in out]), (5, [0, 1, 2, 3, 4]))
        self.assertEqual((out[0]["t0"], out[1]["t0"], out[-1]["t1"]), (0.1, 0.6, 2.5))     # Blockzeit - Schnittanfang
        self.assertIsNone(V.wortzeiten_fehler(out, 2.6))
        out, n = SZ._auf_lesetext({"lesetext": "1865.", "sprechtext": "1865.", "abbildung": []}, [], {}, lage)
        self.assertEqual((n, out), (0, [{"i": 0, "t0": 0.1, "t1": 2.5}]))


# ============================================================ Lauf
class Basis(_Basis):
    def setUp(self):
        super().setUp()
        self.werk(produkte=HOERBUCH)
        p = mock.patch.object(P, "GEBAUT", {x[0] for x in P.SCHRITTE})
        p.start()
        self.addCleanup(p.stop)

    def lauf(self, motor, lauscher=None, ohr=None, **kw):
        self.ohr, self.lauscher = ohr or SatzOhr(motor), lauscher or Lauscher()
        if rg := kw.pop("regler", None):
            self.werk(produkte=HOERBUCH, produktion_regler=rg)
        with mock.patch.object(M, "motor_fuer", lambda *a: motor), mock.patch.object(M, "Ausrichter", lambda *a: self.ohr), \
                mock.patch.object(M, "Hoerer", lambda *a: self.lauscher), contextlib.redirect_stdout(io.StringIO()):
            g, = P.run("w", wer="test", **{"sprachen": ["de"], **kw})
        self.m = V.manifest_laden("w", "de")
        return g

    def x(self, tid):
        return self.m.get(f"hoerbuch/{tid}")

    def liste(self):
        p = V.hoerliste_pfad("w")
        if not os.path.exists(p):
            return []
        with open(p, encoding="utf-8") as f:
            d = json.load(f)
        self.assertEqual(V.form_fehler("hoerliste", d), [])
        return d["eintraege"]

    def korrektur(self, art, key, **felder):
        d = {"schema": 1, "wortzeiten": {}, "schnitt": {}, "annahmen": {}}
        d[art][key] = {"wer": "CK", "wann": "2026-12-14", **felder}
        self.schreib("500_korrekturen.json", d)


class Durchlauf(Basis):
    def test_von_der_aufnahme_bis_zur_endfassung(self):
        mo = SatzSprecher()
        g = self.lauf(mo)
        self.assertEqual(g.ergebnis["ergebnis"], "auto", g.bericht())
        e = self.eingang()
        self.assertEqual(V.manifest_fehler(self.m.d, e), [])
        for s in e["saetze"]:
            x = self.x(s["id"])
            y, sr = M.lesen(self.m._abs(x["datei"]))
            self.assertAlmostEqual(len(y) / sr, x["dauer"], places=3)      # Lautheit verschiebt keine Zeiten
            self.assertEqual(len(x["woerter"]), len(s["lesetext"].split()))
            # Wortzeit = Ton im Clip: im Wort laut, kurz davor leise
            for w in x["woerter"]:
                mitte = y[int((w["t0"] + w["t1"]) / 2 * sr):][:200]
                self.assertGreater(np.abs(mitte).max(), 0.02)
            self.assertLessEqual(max(x["rand"]), 0.15)
            self.assertIn("/audio_final/", x["datei"])
            self.assertIn("/audio/", x["roh"]["datei"])
        for k in ("c001", "c002"):
            v = self.m.meta["kapitel"][f"hoerbuch/{k}"]
            self.assertAlmostEqual(v["lufs"], -18, delta=1)
            self.assertLessEqual(v["peak"], -1 + 0.05)
        self.assertEqual(self.lauscher.laeufe, [[H1, S1, H2, S2]])         # ein Whisper-Lauf fuer alle Saetze
        self.assertEqual(self.liste(), [])

    def test_neulauf_tut_nichts(self):
        self.lauf(SatzSprecher())
        vor = {t: (self.x(t)["datei_sig"], self.x(t)["roh"]["datei_sig"]) for t in (H1, S1, H2, S2)}
        aus = self.m.meta["ausgabe_hash"]
        mo = SatzSprecher()
        self.assertEqual(self.lauf(mo).ergebnis["ergebnis"], "auto")
        self.assertEqual((mo.verlauf, self.lauscher.laeufe, self.m.meta["ausgabe_hash"]), ([], [], aus))
        self.assertEqual({t: (self.x(t)["datei_sig"], self.x(t)["roh"]["datei_sig"]) for t in vor}, vor)

    def test_regler_loesen_nur_ihren_schritt_aus(self):
        self.lauf(SatzSprecher())
        roh, fertig = self.x(S1)["roh"]["datei_hash"], self.x(S1)["datei_hash"]
        mo = SatzSprecher()
        g = self.lauf(mo, regler={"lufs": -20.0})
        self.assertEqual((mo.verlauf, self.lauscher.laeufe, self.x(S1)["roh"]["datei_hash"]), ([], [], roh))
        self.assertNotEqual(self.x(S1)["datei_hash"], fertig)
        self.assertAlmostEqual(g.metriken["kapitel"]["c001"]["lufs"], -20, delta=1)
        g = self.lauf(mo, regler={"nach": 0.08})                           # Rand: neu schneiden, aber nicht neu hoeren
        self.assertEqual((mo.verlauf, self.lauscher.laeufe), ([], []))
        self.assertAlmostEqual(self.x(S1)["rand"][1], 0.08, delta=0.011)
        self.assertEqual(self.x(S1)["sprache"]["stufe"], "ok")
        self.lauf(mo, regler={"nach": 0.08, "cer_verdacht": 0.5})
        self.assertEqual((mo.verlauf, self.lauscher.laeufe), ([], []))     # Schwelle: nur neu bewertet

    def test_geloeschte_datei_kommt_wieder(self):
        self.lauf(SatzSprecher())
        os.remove(self.m._abs(self.x(S2)["roh"]["datei"]))
        os.remove(self.m._abs(self.x(S1)["datei"]))
        mo = SatzSprecher()
        self.assertEqual(self.lauf(mo).ergebnis["ergebnis"], "auto")
        self.assertEqual((mo.verlauf, self.lauscher.laeufe), ([], []))
        for t in (S1, S2):
            self.assertTrue(os.path.exists(self.m._abs(self.x(t)["datei"])))

    def test_bis(self):
        g = self.lauf(SatzSprecher(), bis="satzpruefung")
        self.assertIsNone(self.x(S1).get("datei"))
        self.assertNotIn("kapitel", g.metriken)
        self.lauf(SatzSprecher(), bis="lautheit")
        self.assertTrue(self.x(S1)["datei"])

    def test_tempo(self):
        self.lauf(SatzSprecher())
        lang = self.x(S1)["dauer"]
        mo2 = SatzSprecher()
        ohr = SatzOhr(mo2)
        ohr.tempo = 0.8
        for t, x in self.m.eintraege.items():
            if t.startswith("block/"):
                mo2.gesprochen[stamm(x["datei"])], mo2.weg[stamm(x["datei"])] = 99, set()
        g = self.lauf(mo2, ohr=ohr, regler={"tempo": {"fish": 0.8}})
        self.assertEqual(g.ergebnis["ergebnis"], "auto", g.bericht())
        self.assertEqual([v[0] for v in mo2.verlauf], ["zeiten", "zeiten"])
        self.assertAlmostEqual((self.x(S1)["dauer"] - .17) / (lang - .17), 1 / 0.8, delta=0.03)
        self.assertEqual(V.manifest_fehler(self.m.d, self.eingang()), [])


class Rueckgabe(Basis):
    def test_fehlender_satz_faellt_im_fliessband_auf(self):
        """Ein ausgelassener langer Satz geht zurueck, ohne dass Whisper ihn hoeren muss."""
        mo = SatzSprecher({(self.A, 0): {S1}})
        self.rg["abdeckung_min"] = 0.1
        with mock.patch.dict(P.REGLER_STD, {"abdeckung_min": 0.1}):        # bei 2000 Zeichen faiele es der Abdeckung nicht auf
            g = self.lauf(mo)
        self.assertEqual(g.ergebnis["ergebnis"], "auto", g.bericht())
        self.assertEqual([v for v in mo.verlauf if v[0] == "sprechen" and v[1] == self.A],
                         [("sprechen", self.A, 0), ("sprechen", self.A, 1)])
        self.assertEqual(len(self.lauscher.laeufe), 1)

    def test_gekippter_satz_geht_zurueck(self):
        mo = SatzSprecher()
        g = self.lauf(mo, Lauscher({S1: [KIPP, None]}))
        self.assertEqual(g.ergebnis["ergebnis"], "auto", g.bericht())
        self.assertEqual(self.lauscher.laeufe, [[H1, S1, H2, S2], [H1, S1]])    # nur der neue Block wird wieder gehoert
        self.assertEqual((self.x(S1)["versuche"], self.m.get(f"block/{self.A}")["versuche"]), (2, 2))
        self.assertEqual(g.metriken["bloecke"]["zurueck"], 1)
        self.assertEqual(V.manifest_fehler(self.m.d, self.eingang()), [])
        self.assertEqual(sum(n.endswith(".wav") for n in os.listdir(V.block_dir("w", "de"))), 2)

    def test_bleibt_gekippt_hoerliste_annahme(self):
        mo = SatzSprecher()
        g = self.lauf(mo, Lauscher({S1: [KIPP]}))
        self.assertEqual(g.ergebnis["ergebnis"], "mensch")
        self.assertEqual(len([v for v in mo.verlauf if v[0] == "sprechen"]), 4)    # 2 Bloecke + 2 Wiederholungen
        x = self.x(S1)
        self.assertEqual((x["befund"], x["versuche"]), (["gekippt"], 3))
        self.assertTrue(os.path.exists(self.m._abs(x["datei"])))           # anhoerbar in der Endfassung
        eintrag, = self.liste()
        self.assertEqual((eintrag["art"], eintrag["id"], eintrag["erkannt"], eintrag["stand"]), ("satz", S1, "nl", "offen"))
        # Neulauf: nichts neu. Annahme an der Rohfassung gilt auch nach anderem Pegel
        zwei = SatzSprecher()
        self.assertEqual((self.lauf(zwei).ergebnis["ergebnis"], zwei.verlauf, self.lauscher.laeufe), ("mensch", [], []))
        self.korrektur("annahmen", f"de/hoerbuch/{S1}", datei_hash=eintrag["datei_hash"], grund="klingt richtig")
        self.assertEqual(self.lauf(zwei, regler={"lufs": -19.0}).ergebnis["ergebnis"], "auto")
        self.assertEqual((zwei.verlauf, self.liste()[0]["stand"]), ([], "angenommen"))

    def test_fruehere_aufnahme_bleibt_wenn_sie_besser_war(self):
        """Versuch 1: ein schlechter Satz, Versuch 2: zwei. Versuch 1 bleibt und wird nicht noch einmal gehoert."""
        mo = SatzSprecher()
        g = self.lauf(mo, Lauscher({S1: [KIPP], H1: [None, {"fehler": None, "top": "nl", "p": .01, "text": "x " * 9, "dauer": 3.0}]}),
                      regler={"versuche": 1})
        self.assertEqual(g.ergebnis["ergebnis"], "mensch")
        x = self.m.get(f"block/{self.A}")
        self.assertIn(".v1.wav", x["datei"])
        self.assertEqual((x["versuche"], list(x["satzbefund"]), "ersatz" in x), (2, [S1], False))
        self.assertEqual(len(self.lauscher.laeufe), 2)
        self.assertEqual((self.x(H1)["befund"], self.x(S1)["befund"]), ([], ["gekippt"]))

    def test_betrag_begrenzt(self):
        mo = SatzSprecher()
        with mock.patch.dict(P.REGLER_STD, {"budget": 0.0}):
            g = self.lauf(mo, Lauscher({S1: [KIPP]}), kosten_freigeben={"de": 0.31})
        self.assertEqual(len([v for v in mo.verlauf if v[0] == "sprechen"]), 3)    # 0,20 + eine Wiederholung
        self.assertIn("freigegebener Betrag", g.metriken["bloecke"]["gebremst"])
        self.assertEqual(g.ergebnis["ergebnis"], "mensch")

    def test_whisper_kostet_freigabe(self):
        class Teuer(Lauscher):
            preis = 1.0
        mo = SatzSprecher()
        with mock.patch.dict(P.REGLER_STD, {"budget": 0.0}):
            g = self.lauf(mo, Teuer(), kosten_freigeben={"de": 0.31})
        self.assertEqual((g.ergebnis["ergebnis"], mo.verlauf), ("stopp", []))
        self.assertEqual(g.metriken["kosten"]["pruefung"], round(4 * P.PUFFER, 4))

    def test_whisper_ausfall(self):
        """Ohne Urteil kein Auto; der naechste Lauf holt nur das Hoeren nach."""
        with mock.patch.dict(P.REGLER_STD, {"verdacht_max": 1.0}):
            g = self.lauf(SatzSprecher(), Lauscher({S1: [{"fehler": "weg"}]}))
            self.assertEqual(g.ergebnis["ergebnis"], "mensch")
            self.assertIn("3 von 4", " ".join(g.ergebnis["gruende"]))
            mo = SatzSprecher()
            g = self.lauf(mo)
        self.assertEqual((g.ergebnis["ergebnis"], mo.verlauf, self.lauscher.laeufe), ("auto", [], [[S1]]))

    def test_abbruch_schneidet_nichts(self):
        mo = SatzSprecher()
        g = self.lauf(mo, ohr=type("Kaputt", (SatzOhr,), {"rechnen": lambda s, j: 1 / 0})(mo))
        self.assertEqual(g.ergebnis["ergebnis"], "stopp")
        self.assertIsNone(self.x(S1))


class Befunde(Basis):
    def befund(self, sprache=None, satz=None, **mess):
        me = {"woerter": 6, "mit_zeit": 6, "gehoert": 1.0, "buchstaben": 25, "sprech_s": 2.0, "kante": [None, None],
              "unplausibel": 0, "clip": 0.0, "pegel_db": -20.0, **mess}
        x = {"messung": me, "sprache": sprache, "dauer": 2.2, "tempo": 1.0, "rand": [.05, .12], "pfad": os.path.join(self.d, "x"),
             "woerter": [{"i": 0, "t0": 0.1, "t1": 2.0}]}
        with mock.patch.object(SZ.mock, "ist_datei", lambda p: False):
            return SZ.befund(satz, x, self.rg)

    def test_befunde(self):
        ok = {"stufe": "ok", "cer": 0.0}
        self.assertEqual(self.befund(ok), [])
        self.assertEqual(self.befund(ok, pegel_db=-70.0), ["leer"])
        self.assertEqual(self.befund(ok, clip=0.01), ["clipping"])
        self.assertEqual(self.befund(ok, mit_zeit=0), ["ohne_zeiten"])
        self.assertEqual(self.befund(ok, mit_zeit=4), ["lautwoerter"])
        self.assertEqual(self.befund(ok, sprech_s=0.5), ["dauer"])
        self.assertEqual(self.befund(ok, kante=[None, -5.0]), ["kante_unsicher"])
        self.assertEqual(self.befund(ok, gehoert=0.2), [])                 # Whisper hat ihn gehoert
        self.assertEqual(self.befund({"stufe": "verdacht", "cer": 0.5}, gehoert=0.2), ["nicht_gehoert"])
        self.assertEqual(self.befund(None, gehoert=0.2), ["nicht_gehoert"])
        self.assertEqual(self.befund({"stufe": "verdacht", "cer": 0.9}), ["nicht_gehoert"])
        self.assertEqual(self.befund({"stufe": "verdacht", "cer": 0.5}), ["verdacht"])
        self.assertEqual(self.befund({"stufe": "gekippt", "cer": 0.9}), ["gekippt"])
        # kurze Saetze, an echten Aufnahmen geeicht: "Frederick!" fehlt, "Cecily!" (Whisper: "Sessily.") ist da
        kurz = {"woerter": 1, "mit_zeit": 1, "buchstaben": 9, "gehoert": 0.0}
        self.assertEqual(self.befund({"stufe": "verdacht", "cer": 0.74}, **kurz), ["nicht_gehoert"])
        self.assertEqual(self.befund({"stufe": "verdacht", "cer": 0.38}, **kurz), ["verdacht"])

    def test_ziffern_sind_kein_verdacht(self):
        satz = {"sprechtext": "Im Jahre achtzehnhundertfünfundsechzig.", "lesetext": "Im Jahre 1865."}
        x = {"sprache": {"text": "Im Jahre 1865.", "top": "de", "p": 1.0, "dauer": 2.0}}
        self.assertEqual(SZ._urteil(satz, x, "de", self.rg)[0], "ok")

    def test_verdacht_zaehlt_gegen_schwelle(self):
        u = {"top": "de", "p": .99, "text": "Ich sehe jetzt ein Haus und einen Garten"}
        mo = SatzSprecher()
        g = self.lauf(mo, Lauscher({S1: [u]}))
        self.assertEqual((self.x(S1)["befund"], g.ergebnis["ergebnis"]), (["verdacht"], "mensch"))     # 1 von 4 > 2 %
        self.assertEqual(len([v for v in mo.verlauf if v[0] == "sprechen"]), 2)    # keine neue Aufnahme
        with mock.patch.dict(P.REGLER_STD, {"verdacht_max": 0.5}):
            self.assertEqual(self.lauf(mo).ergebnis["ergebnis"], "auto")

    def test_fremdsprache_wird_nicht_gehoert(self):
        e = self.eingang()
        e["saetze"][1]["fremdsprache"] = "fr"
        with mock.patch.object(V, "eingang", lambda *a, **kw: e):
            g = self.lauf(SatzSprecher(), Lauscher())
        self.assertEqual((self.lauscher.laeufe, g.ergebnis["ergebnis"]), ([[H1, H2, S2]], "auto"))
        self.assertIsNone(self.x(S1)["sprache"])

    def test_sprachpruefung_aus(self):
        g = self.lauf(SatzSprecher(), regler={"sprache": "aus"})
        self.assertEqual((self.lauscher.laeufe, g.ergebnis["ergebnis"]), ([], "auto"))


class Korrektur(Basis):
    def test_wortgrenze_und_schnitt_von_hand(self):
        self.lauf(SatzSprecher())
        x = self.x(S1)
        alt = x["woerter"][1]
        self.korrektur("wortzeiten", f"de/hoerbuch/{S1}", datei_hash=x["datei_hash"], woerter={"1": [alt["t0"], alt["t1"] + .05]})
        mo = SatzSprecher()
        self.lauf(mo)
        self.assertEqual(self.x(S1)["woerter"][1], {"i": 1, "t0": alt["t0"], "t1": alt["t1"] + .05, "manuell": True})
        self.lauf(mo)
        self.assertTrue(self.x(S1)["woerter"][1]["manuell"])
        os.remove(V.korrekturen_pfad("w"))
        self.lauf(mo)
        self.assertEqual(self.x(S1)["woerter"][1], alt)                    # Korrektur weg -> gemessene Zeit wieder da
        z = self.m.get(f"block/{self.A}")["zeiten"]["eingang"]
        b = self.x(H1)["roh"]["b"]
        self.korrektur("schnitt", f"de/{self.A}", eingang=z, grenzen=[b - 0.05])
        self.lauf(mo)
        self.assertAlmostEqual(self.x(H1)["roh"]["b"], b - 0.05, delta=0.006)
        self.assertEqual(self.lauscher.laeufe, [[H1, S1]])                 # neu geschnitten = neu gehoert, nicht neu gesprochen
        self.assertEqual(mo.verlauf, [])


class Lautheit(Basis):
    def test_nur_geaendertes_kapitel(self):
        self.lauf(SatzSprecher())
        vor = self.x(S1)["datei_sig"], self.x(S2)["datei_hash"]
        e = self.eingang()
        b = e["bloecke"][1]
        b["text"] += " Laut."
        b["abschnitte"][-1]["text"] = "Die Katze lachte."
        for s in e["saetze"][3:]:
            s.update(lesetext="Die Katze lachte.", sprechtext="Die Katze lachte.", gesprochen="Die Katze lachte.")
            s["spannen"][0]["text"] = "Die Katze lachte."
        mo = SatzSprecher()
        with mock.patch.object(V, "eingang", lambda *a, **kw: e):
            self.lauf(mo)
        self.assertEqual({v[1] for v in mo.verlauf}, {self.B2})
        self.assertEqual(self.x(S1)["datei_sig"], vor[0])

    def test_spitze_begrenzt(self):
        x = np.random.default_rng(3).normal(0, 0.05, 6 * SR).astype("float32")
        x[::SR // 2] = 0.9                                                 # leise mit harten Spitzen
        y, i = SZ.pegeln(x, self.rg)
        self.assertTrue(i["begrenzt"])
        self.assertLessEqual(i["peak"], -0.95)
        self.assertAlmostEqual(i["lufs"], -18, delta=1)
        self.assertEqual(len(y), len(x))

    def test_entfallener_satz(self):
        mo = SatzSprecher()
        self.lauf(mo)
        datei = self.m._abs(self.x(S1)["datei"])
        e = self.eingang()
        weg = e["saetze"].pop(1)
        b = e["bloecke"][0]
        ids = {s["id"] for s in weg["spannen"]}
        b["ids"] = [i for i in b["ids"] if i not in ids]
        b["abschnitte"] = [a for a in b["abschnitte"] if a["id"] not in ids]
        with mock.patch.object(V, "eingang", lambda *a, **kw: e):
            self.lauf(mo)
        self.assertIsNone(self.x(S1))
        self.assertFalse(os.path.exists(datei))


class MockLauf(Basis):
    def test_mock_braucht_keine_dienste(self):
        config.RUN_MODE = "mock"
        with mock.patch.object(M, "motor_fuer", lambda e, b, rg: M.Attrappe(e, b, rg)), \
                mock.patch.object(M, "Ausrichter", ECHT_AUSRICHTER), \
                contextlib.redirect_stdout(io.StringIO()):
            g, = P.run("w", wer="test", sprachen=["de"])
        m = V.manifest_laden("w", "de")
        self.assertEqual(V.manifest_fehler(m.d, self.eingang()), [])
        self.assertEqual(m.get(f"hoerbuch/{S1}")["q"], "mock")
        self.assertNotEqual(g.ergebnis["ergebnis"], "stopp", g.bericht())


ECHT_AUSRICHTER = M.Ausrichter

if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0]] + sys.argv[1:])
