"""Stage 500 neu, Etappe 4: Figurenstimmen, Wortzeiten danach, Pruefung. Attrappen fuer Motor, Modal-VC, FA und Whisper;
Paketbau, Einbau (s511.montage), Schnitt und Wortpruefung laufen echt.
py -3.11 tests/test_s500_hoerspiel.py"""
import contextlib, io, json, os, shutil, subprocess, sys, unittest, zipfile
from types import SimpleNamespace
from unittest import mock

import numpy as np
import scipy.signal  # noqa: F401 – vorab laden, die Sperre der Tests blockiert den Unterprozess des ersten Imports

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from config import config
from pipeline import kanten
from pipeline import produktion_hoerspiel as H
from pipeline import produktion_motoren as M
from pipeline import produktion_saetze as SZ
from pipeline import produktion_vertrag as V
from pipeline import s500_produktion as P
from pipeline import s510_hoerspiel_hybrid as s510
from pipeline import s511_vc_fish as s511
from pipeline import schnittkern as KERN
from test_s500_fliessband import stamm
from test_s500_produktion import ERZ, HOERSPIEL
from test_s500_saetze import H1, KIPP, Lauscher, S1, S2, SatzOhr, SatzSprecher, ton
from test_s500_saetze import Basis as _Basis

SR = M.SR
FREIGABE = "Hoerspiel: Figurenstimmen anhoeren und freigeben (Monitor 500)"
FIG, BEGL = "c001_00002_s_00", "c001_00002_s_01"               # "Ich gehe jetzt heim," (Alice) / " sagte Alice."


def toene(x):
    """[(a, b)] s der Toene im Clip (Grundrauschen liegt weit darunter, Luecken sind 100 ms)."""
    n = len(x) // 120
    laut = np.abs(x[:n * 120].reshape(n, 120)).max(1) > 0.02
    out, a = [], None
    for i, v in enumerate([*laut, False]):
        if v and a is None:
            a = i
        elif not v and a is not None:
            out.append((a * .005, i * .005))
            a = None
    return [t for t in out if t[1] - t[0] > 0.05]


class Ohr(SatzOhr):
    """Bloecke wie bisher; Hoerspielsaetze: ein Ton je Wort, gemessen am Klang."""
    def __init__(self, motor):
        super().__init__(motor)
        self.saetze = []

    def rechnen(self, jobs):
        block = [j for j in jobs if stamm(j[1]) in self.motor.gesprochen]
        out = super().rechnen(block) if block else {}
        for i, p, w in jobs:
            if i not in out:
                self.saetze.append(i)
                t = toene(M.lesen(p)[0])
                out[i] = [(*t[k], 0.9) if k < len(t) else None for k in range(len(w))]
        return out


class ModalVC:
    """Steht fuer 'modal run gpu_overlay/vc_modal.py': andere Tonhoehe, gleiche Laenge. fehler {abschnitt: [art je Lauf]}
    mit art = None | fehlt | lang; exit != 0: ganzer Lauf scheitert."""
    def __init__(self, fehler=None, exit=0):
        self.fehler, self.exit, self.laeufe, self.echt = fehler or {}, exit, [], subprocess.run

    def __call__(self, cmd, *a, **kw):
        if "gpu_overlay/vc_modal.py" not in cmd:
            return self.echt(cmd, *a, **kw)
        d = os.path.join(config.BASE_DIR, "gpu_overlay", cmd[cmd.index("--paket") + 1])
        with open(os.path.join(d, "jobs.json"), encoding="utf-8") as f:
            jobs = json.load(f)["jobs"]
        self.laeufe.append([j["id"] for j in jobs])
        if self.exit:
            return SimpleNamespace(returncode=self.exit)
        with zipfile.ZipFile(os.path.join(d, "ergebnis.zip"), "w") as z:
            for j in jobs:
                assert os.path.exists(os.path.join(d, "ref", j["stimme"] + ".wav"))
                arten = self.fehler.get(j["id"]) or [None]
                art = arten.pop(0) if len(arten) > 1 else arten[0]
                if art == "fehlt":
                    continue
                x = s510.lesen(os.path.join(d, "src", j["id"] + ".wav"))
                y = np.where(np.abs(x) > 0, x * np.sign(np.sin(np.arange(len(x)) * (.9 + .01 * len(self.laeufe)))), 0).astype("float32")
                if art == "lang":
                    y = np.concatenate([y, y])
                p = os.path.join(d, "t.wav")
                M.schreiben(p, y)
                z.write(p, f"vc/{j['id']}.wav")
            z.writestr("bericht.txt", "GPU A10G\nWALL 12.0 s\n")
        return SimpleNamespace(returncode=0)


class Basis(_Basis):
    def setUp(self):
        super().setUp()
        self.base = os.path.join(self.d, "base")
        os.makedirs(os.path.join(self.base, "stimmen_archiv", "w_hoch_01"))
        self.klon = os.path.join(self.base, "stimmen_archiv", "w_hoch_01", "klon_de.wav")
        M.schreiben(self.klon, np.zeros(SR, "float32") + .1)
        self.vc = ModalVC()
        for p in (mock.patch.object(config, "BASE_DIR", self.base), mock.patch.dict(sys.modules, {"modal": mock.MagicMock()})):
            p.start()
            self.addCleanup(p.stop)
        self.werk(produkte=HOERSPIEL)

    def lauf(self, motor=None, lauscher=None, vc=None, regler=None, e=None, **kw):
        """-> (gate hoerbuch, gate hoerspiel)"""
        self.motor = motor or SatzSprecher()
        self.ohr, self.lauscher, self.vc = Ohr(self.motor), lauscher or Lauscher(), vc or ModalVC()
        self.werk(produkte=HOERSPIEL, produktion_regler=regler or {})
        e = e or self.eingang()
        with mock.patch.object(M, "motor_fuer", lambda *a: self.motor), mock.patch.object(M, "Ausrichter", lambda *a: self.ohr), \
                mock.patch.object(M, "Hoerer", lambda *a: self.lauscher), mock.patch.object(s511.subprocess, "run", self.vc), \
                mock.patch.object(V, "eingang", lambda *a, **k: e), contextlib.redirect_stdout(io.StringIO()):
            gates = P.run("w", wer="test", **{"sprachen": ["de"], **kw})
        self.m = V.manifest_laden("w", "de")
        return gates

    def ergebnis(self, gates):
        """Urteil je Spur; 'freigabe' = alles gut, es fehlt nur die Freigabe, die beim Hoerspiel immer ein Mensch gibt."""
        return tuple("freigabe" if g.ergebnis["gruende"] == [FREIGABE] else g.ergebnis["ergebnis"] for g in gates)

    def hs(self, t=S1):
        return self.m.get(f"hoerspiel/{t}")

    def audio(self, x):
        return M.lesen(self.m._abs(x["roh"]["datei"]))[0]

    def frisch(self):
        """Andere Zielstimme unter gleichem Namen: Alice muss neu umgewandelt werden."""
        M.schreiben(self.klon, np.zeros(SR, "float32") + .3)
        return self.eingang()

    def korrektur(self, art, key, **felder):
        d = {"schema": 1, "wortzeiten": {}, "schnitt": {}, "annahmen": {}, "abschnitte": {}}
        d[art][key] = {"wer": "CK", "wann": "2026-12-14", **felder}
        self.schreib("500_korrekturen.json", d)


class Durchlauf(Basis):
    def test_figur_bekommt_ihre_stimme(self):
        gates = self.lauf()
        self.assertEqual(self.ergebnis(gates), ("auto", "freigabe"), gates[1].bericht())
        self.assertEqual(V.manifest_fehler(self.m.d, self.eingang()), [])
        self.assertEqual(self.vc.laeufe, [[FIG]])                          # nur Alice' Worte
        self.assertEqual(self.ohr.saetze, [S1])                            # nur dieser Satz wird neu ausgerichtet
        hb, hs = self.x(S1), self.hs()
        self.assertIsNone(self.hs(H1))                                     # reine Erzaehlersaetze: Hoerbuchfassung gilt
        self.assertEqual([(a["id"], a["fig"]) for a in hs["spannen"]], [(FIG, "Alice"), (BEGL, ERZ)])
        self.assertIsNone(kanten.spannen_fehler(hs["spannen"], hs["dauer"]))
        self.assertEqual(hs["figuren"], ["Alice"])
        # Grenze liegt in der Luecke zwischen Wort 4 und 5; Erzaehlerteil unveraendert, Figurenteil anders
        a, b, g = self.audio(hb), self.audio(hs), hb["spannen"][0]["b"]
        t = toene(a)
        self.assertTrue(t[3][1] - .01 <= g <= t[4][0] + .01, (t, g))
        i = int((g + .02) * SR)
        np.testing.assert_allclose(a[i:-400], b[i:len(a) - 400], atol=2e-4)
        self.assertGreater(float(np.abs(a[:i - 1000] - b[:i - 1000]).max()), 0.1)
        # Wortzeiten gelten fuer diesen Clip
        for w, (t0, t1) in zip(hs["woerter"], toene(b)):
            self.assertAlmostEqual(w["t0"], t0, delta=.011)
            self.assertAlmostEqual(w["t1"], t1, delta=.011)
        self.assertEqual(len(hs["woerter"]), 6)
        for x in (hb, hs):
            self.assertTrue(os.path.exists(self.m._abs(x["datei"])))
        self.assertIn("hoerspiel_final", hs["datei"])
        self.assertEqual(sorted(self.m.meta["ausgabe_hash"]), ["hoerbuch", "hoerspiel"])
        # gemischter Satz: im Ganzen und je Abschnitt gehoert
        self.assertEqual(self.lauscher.laeufe[-1], [S1, FIG, BEGL])
        self.assertEqual(hs["abschnitte"]["grund"], None)
        self.assertEqual(os.listdir(os.path.join(self.wd, "_500", "de", "einbau")), [])

    def test_vc_kosten_unter_stage_500(self):
        with mock.patch("pipeline.usage_log.log_gpu") as log:
            self.lauf()
        z = [c for c in log.call_args_list if (c.kwargs.get("extra") or {}).get("art") == "fish-vc"]
        self.assertEqual([(*c.args[:3], c.kwargs["extra"]["teil"]) for c in z], [("w", "500", 12.0, "vc")])

    def test_neulauf_tut_nichts(self):
        self.lauf()
        vor = {k: x["datei_sig"] for k, x in self.m.eintraege.items()}
        self.assertEqual(self.ergebnis(self.lauf()), ("auto", "freigabe"))
        self.assertEqual((self.motor.verlauf, self.vc.laeufe, self.ohr.saetze, self.lauscher.laeufe), ([], [], [], []))
        self.assertEqual({k: x["datei_sig"] for k, x in self.m.eintraege.items()}, vor)

    def test_was_wovon_abhaengt(self):
        self.lauf()
        hb = self.x(S1)["datei_sig"]
        e = self.eingang()
        e["stimmen"]["figuren"]["Alice"]["korrektur"] = {"formant_faktor": 1.05, "tonhoehe_ht": 1.0}
        with mock.patch.object(s510, "korrigieren", lambda y, sr, f, h: y * .5), \
                mock.patch.dict(sys.modules, {"parselmouth": mock.MagicMock()}):
            self.lauf(e=e)                                                 # Korrektur: neu einbauen, keine VC
            self.assertEqual((self.vc.laeufe, self.ohr.saetze, self.motor.verlauf), ([], [S1], []))
            M.schreiben(self.klon, np.zeros(SR, "float32") + .2)
            self.lauf(e=e)                                                 # andere Zielstimme unter gleichem Namen
        self.assertEqual((self.vc.laeufe, self.motor.verlauf), ([[FIG]], []))
        self.assertEqual(self.x(S1)["datei_sig"], hb)
        self.lauf(regler={"naht_db": 5.0})                                 # (Korrektur weg) Schwelle: nichts umwandeln
        self.assertEqual(self.vc.laeufe, [])
        self.lauf(regler={"lufs": -19.0})
        self.assertEqual((self.vc.laeufe, self.ohr.saetze, self.lauscher.laeufe), ([], [], []))

    def test_bis(self):
        self.lauf(bis="satzpruefung")
        self.assertEqual((self.vc.laeufe, self.hs()), ([], None))
        self.lauf(bis="vc")
        self.assertEqual(self.vc.laeufe, [[FIG]])
        self.assertIsNone(self.hs().get("datei"))
        gates = self.lauf(bis="lautheit")
        self.assertEqual([g.ergebnis["gruende"] for g in gates], [["Lauf bis zum Ende – nur bis lautheit (--bis)"]] * 2)
        self.assertEqual(self.vc.laeufe, [])

    def test_satz_ohne_figur_verschwindet(self):
        self.lauf()
        dateien = [self.m._abs(self.hs()["datei"]), self.m._abs(self.hs()["roh"]["datei"])]
        e = self.eingang()
        for a in e["saetze"][1]["spannen"]:
            a["fig"] = ERZ
        self.lauf(e=e)
        self.assertIsNone(self.hs())
        self.assertFalse(any(os.path.exists(p) for p in dateien))
        self.assertTrue(os.path.exists(self.m._abs(self.x(S1)["datei"])))

    def test_satzzeichen_als_abschnitt(self):
        e = self.eingang()
        s = e["saetze"][1]
        komma = {**s["spannen"][1], "id": "c001_00002_s_09", "text": "."}
        s["spannen"].append(komma)
        for b in e["bloecke"]:
            if BEGL in b["ids"]:
                i = b["ids"].index(BEGL) + 1
                b["ids"].insert(i, komma["id"])
                b["abschnitte"].insert(i, {**b["abschnitte"][i - 1], "id": komma["id"], "text": "."})
        self.assertEqual(self.ergebnis(self.lauf(e=e)), ("auto", "freigabe"))
        z = self.hs()["spannen"][2]
        self.assertEqual((z["a"], z["b"]), (self.hs()["dauer"],) * 2)
        self.assertEqual(self.lauscher.laeufe[-1], [S1, FIG, BEGL])        # das Satzzeichen hoert niemand ab

    def test_mock(self):
        config.RUN_MODE = "mock"
        shutil.rmtree(self.base)
        gates = self.lauf()
        self.assertEqual(V.manifest_fehler(self.m.d, self.eingang()), [])
        self.assertEqual((self.vc.laeufe, self.hs()["figuren"]), ([], ["Alice"]))
        self.assertNotIn("werkzeug", gates[1].bericht().lower())


class Fehlerfaelle(Basis):
    def test_gekippt_nach_vc(self):
        """Der Hoerbuch-Satz ist gut, die Umwandlung kippt: nur die Figurenstimme kommt neu."""
        gut = {"top": "de", "p": 1.0, "text": "Ich gehe jetzt heim, sagte Alice."}
        gates = self.lauf(lauscher=Lauscher({S1: [gut, KIPP, gut]}))
        self.assertEqual(self.ergebnis(gates), ("auto", "freigabe"), gates[1].bericht())
        self.assertEqual(self.vc.laeufe, [[FIG], [FIG]])
        self.assertEqual(len([v for v in self.motor.verlauf if v[0] == "sprechen"]), 2)    # kein Block neu gesprochen
        self.assertEqual((self.hs()["versuche"], self.x(S1)["versuche"]), (2, 1))

    def test_vc_fehlt(self):
        gates = self.lauf(vc=ModalVC({FIG: ["fehlt"]}))
        self.assertEqual(self.ergebnis(gates), ("auto", "stopp"))
        self.assertEqual(len(self.vc.laeufe), 3)                           # 1 + 2 Versuche
        self.assertIn("vc_fehlt", self.hs()["befund"])
        self.assertIn("Erzaehlerstimme", " ".join(gates[1].ergebnis["gruende"]))
        gates = self.lauf()                                                # naechster Lauf holt sie nach
        self.assertEqual((self.ergebnis(gates), self.vc.laeufe), (("auto", "freigabe"), [[FIG]]))

    def test_falsche_laenge(self):
        gates = self.lauf(vc=ModalVC({FIG: ["lang", None]}))
        self.assertEqual((self.ergebnis(gates), len(self.vc.laeufe)), (("auto", "freigabe"), 2))
        gates = self.lauf(vc=ModalVC({FIG: ["lang"]}), regler={"versuche": 0}, e=self.frisch())
        self.assertEqual(self.ergebnis(gates)[1], "mensch")
        self.assertIn("dauer", self.hs()["befund"])

    def test_wort_in_falscher_stimme(self):
        """Grenze im Satz sitzt falsch: Hoerliste statt neuer VC; die Korrektur von Hand schneidet neu."""
        falsch = Lauscher({FIG: [{"top": "de", "p": 1, "text": "Ich gehe jetzt"}],
                           BEGL: [{"top": "de", "p": 1, "text": "heim sagte Alice"}]})
        gates = self.lauf(lauscher=falsch)
        self.assertEqual((self.ergebnis(gates), self.vc.laeufe), (("auto", "mensch"), [[FIG]]))
        self.assertEqual(self.hs()["befund"], ["wort_in_falscher_stimme"])
        x, = [z for z in self.liste() if z["spur"] == "hoerspiel"]
        self.assertEqual((x["id"], x["befund"]), (S1, ["wort_in_falscher_stimme"]))
        alt = self.x(S1)
        t = toene(self.audio(alt))
        neu = (t[3][1] + t[4][0]) / 2                                      # Mitte der Luecke vor "sagte"
        self.assertNotAlmostEqual(neu, alt["spannen"][0]["b"], delta=.005)
        z = self.m.get(f"block/{alt['block']}")["zeiten"]["eingang"]
        self.korrektur("abschnitte", f"de/{S1}", eingang=z, grenzen=[alt["roh"]["a"] + neu])
        gates = self.lauf()
        self.assertAlmostEqual(self.x(S1)["spannen"][0]["b"], neu, delta=.002)
        self.assertIn(FIG, self.lauscher.laeufe[-1])                       # neue Grenze = neu gehoert
        self.assertEqual(self.hs()["befund"], [])
        self.assertEqual((self.ergebnis(gates), self.vc.laeufe, self.motor.verlauf), (("auto", "freigabe"), [[FIG]], []))

    def test_annahme(self):
        self.lauf(vc=ModalVC({FIG: ["lang"]}))
        self.assertEqual(len(self.vc.laeufe), 3)
        self.korrektur("annahmen", f"de/hoerspiel/{S1}", datei_hash=self.hs()["roh"]["datei_hash"], grund="passt so")
        self.assertEqual((self.ergebnis(self.lauf()), self.vc.laeufe), (("auto", "freigabe"), []))

    def test_vc_faellt_aus(self):
        """Das Hoerbuch wird trotzdem fertig; der naechste Lauf macht nur das Hoerspiel."""
        gates = self.lauf(vc=ModalVC(exit=1))
        self.assertEqual(self.ergebnis(gates), ("auto", "stopp"))
        self.assertIn("Exit 1", " ".join(gates[1].ergebnis["gruende"]))
        self.assertTrue(os.path.exists(self.m._abs(self.x(S1)["datei"])))
        gates = self.lauf()
        self.assertEqual((self.ergebnis(gates), self.motor.verlauf, self.vc.laeufe), (("auto", "freigabe"), [], [[FIG]]))

    def test_zielstimme_fehlt(self):
        os.remove(self.klon)
        gates = self.lauf()
        self.assertEqual(self.ergebnis(gates), ("stopp", "stopp"))
        self.assertEqual((self.motor.verlauf, self.vc.laeufe), ([], []))   # vor der ersten Ausgabe
        self.assertIn("klon_de.wav (Alice)", " ".join(gates[1].ergebnis["gruende"]))

    def test_schlechter_block_kostet_keine_vc(self):
        gut = {"top": "de", "p": 1.0, "text": "Ich gehe jetzt heim, sagte Alice."}
        gates = self.lauf(lauscher=Lauscher({S1: [KIPP, gut]}))
        self.assertEqual(self.ergebnis(gates), ("auto", "freigabe"))
        self.assertEqual((self.vc.laeufe, self.x(S1)["versuche"]), ([[FIG]], 2))


class Kosten(Basis):
    def geld(self, **kw):
        with mock.patch.dict(P.REGLER_STD, {"budget": 0.0}):
            return self.lauf(**kw)

    def test_vc_in_schaetzung_und_freigabe(self):
        g = self.geld(trocken=True)[1]
        k = g.metriken["kosten"]
        self.assertGreater(k["vc"], 0.02)                                  # Ladezeit des Containers
        self.assertEqual((k["figurenabschnitte"], k["usd"]), (1, round(k["synthese"] + k["vc"] + k["fa"] + k["pruefung"], 4)))
        self.assertEqual(self.ergebnis(self.geld(kosten_freigeben={"de": k["usd"] - .01})), ("stopp", "stopp"))
        self.assertEqual(self.motor.verlauf, [])
        self.assertEqual(self.ergebnis(self.geld(kosten_freigeben={"de": k["usd"] + .001})), ("auto", "freigabe"))

    def test_betrag_begrenzt_wiederholungen(self):
        umsonst = SatzSprecher()
        umsonst.preis = 0.0
        usd = self.geld(trocken=True, motor=umsonst)[1].metriken["kosten"]["usd"]
        g = self.geld(motor=umsonst, vc=ModalVC({FIG: ["lang"]}), kosten_freigeben={"de": usd + .001})[1]
        self.assertEqual(len(self.vc.laeufe), 1)                           # fuer eine zweite Umwandlung reicht es nicht
        self.assertIn("reicht nicht", g.metriken["vc"]["gebremst"])
        self.assertEqual(g.ergebnis["ergebnis"], "mensch")

    def test_block_wiederholung_nimmt_der_vc_nichts_weg(self):
        usd = self.geld(trocken=True)[1].metriken["kosten"]["usd"]
        gates = self.geld(lauscher=Lauscher({S2: [KIPP]}), kosten_freigeben={"de": usd + .12})     # Platz fuer genau einen Block
        self.assertEqual(len([v for v in self.motor.verlauf if v[0] == "sprechen"]), 3)
        self.assertEqual((self.ergebnis(gates), self.vc.laeufe), (("mensch", "freigabe"), [[FIG]]))


class Abschnitte(unittest.TestCase):
    """Wechsel im Satz: dieselbe Mechanik wie die Redetrennung."""
    def setUp(self):
        self.x = np.random.default_rng(1).normal(0, 3e-5, 8 * SR).astype("float32")
        for a, b in ((1.0, 2.0), (2.4, 3.0), (3.05, 4.0), (5.0, 6.0)):
            ton(self.x, a, b)
        self.sp = [{"id": i, "fig": f, "text": "Wort"} for i, f in (("a", "Alice"), ("b", ERZ), ("c", "Alice"))]
        self.lage = {"a": 0.95, "b": 4.12}
        self.pegel = KERN._pegel(self.x)

    def test_wie_redetrennung(self):
        f = [(1.0, 2.0), (2.4, 3.0), (3.05, 4.0)]
        sp, laut = SZ.abschnitte(self.x, SR, self.pegel, self.lage, self.sp, f)
        soll = [kanten._schnitt(self.x, SR, self.pegel, a[1], b[0]) - .95 for a, b in zip(f, f[1:])]
        self.assertEqual([s["b"] for s in sp[:2]], [round(v, 3) for v in soll])
        self.assertAlmostEqual(soll[0], 2.2 - .95, delta=.011)
        self.assertIsNone(kanten.spannen_fehler(sp, 4.12 - .95))
        self.assertEqual(laut, [None, None])

    def test_grenze_im_klang_faellt_auf(self):
        f = [(1.0, 2.0), (2.4, 2.7), (2.7, 4.0)]
        self.assertIsNotNone(SZ.abschnitte(self.x, SR, self.pegel, self.lage, self.sp, f)[1][1])
        gleich = [{**s, "fig": ERZ} for s in self.sp]                      # ohne Stimmwechsel ist sie nicht zu hoeren
        self.assertEqual(SZ.abschnitte(self.x, SR, self.pegel, self.lage, gleich, f)[1], [None, None])

    def test_nur_satzzeichen(self):
        """Echter Fall: »Ich glaube«, – das Komma ist ein eigener Erzaehler-Abschnitt und bekam das Satzende der Figur."""
        punkt = {"id": "p", "fig": ERZ, "text": "“,"}
        sp, laut = SZ.abschnitte(self.x, SR, self.pegel, self.lage, [self.sp[0], punkt], [(1.0, 4.0), None])
        self.assertEqual(([(s["a"], s["b"]) for s in sp], laut), ([(0.0, 3.17), (3.17, 3.17)], [None]))
        sp, _ = SZ.abschnitte(self.x, SR, self.pegel, self.lage, [punkt, self.sp[0]], [None, (1.0, 4.0)])
        self.assertEqual([(s["a"], s["b"]) for s in sp], [(0.0, 0.0), (0.0, 3.17)])
        sp, _ = SZ.abschnitte(self.x, SR, self.pegel, self.lage, [self.sp[0], punkt, self.sp[1]], [(1.0, 2.0), None, (2.4, 4.0)])
        self.assertAlmostEqual(sp[0]["b"], 2.2 - .95, delta=.011)          # Grenze in der Pause, das Komma liegt darauf
        self.assertEqual(sp[1]["a"], sp[1]["b"])
        self.assertIsNone(kanten.spannen_fehler(sp, 3.17))

    def test_abschnitt_ohne_lautwort(self):
        sp, _ = SZ.abschnitte(self.x, SR, self.pegel, self.lage, self.sp, [(1.0, 2.0), None, (3.05, 4.0)])
        self.assertAlmostEqual(sp[0]["b"], 2.2 - .95, delta=.05)
        self.assertIsNone(kanten.spannen_fehler(sp, 4.12 - .95))


class Mitnutzung(unittest.TestCase):
    def test_alte_ablage_unveraendert(self):
        with mock.patch.object(config, "work_dir", lambda w: "W"):
            self.assertEqual((s511.vc_dir("w", "de"), s511.src_dir("w", "de", "500")),
                             (os.path.join("W", "_510", "de", "vc"), os.path.join("W", "_500", "de", "src")))
        self.assertEqual((s511.paket_name("w", "de"), s511.paket_name("w", "de", "500")), ("w_de_510", "w_de_500"))

    def test_regler_wie_510(self):
        neu, alt = P.REGLER_STD, s510.REGLER_STD
        self.assertEqual([neu[k] for k in ("ueberblend_ms", "figur_pegel", "naht_db", "vc_dauer_min", "vc_dauer_max")],
                         [alt[k] for k in ("ueberblend_ms", "lautheit", "naht_db", "dauer_min", "dauer_max")])


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0]] + sys.argv[1:])
