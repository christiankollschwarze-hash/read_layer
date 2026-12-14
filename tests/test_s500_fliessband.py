"""Stage 500 neu, Etappe 2: Bloecke, Fliessband, Rueckgabe, Kosten. Nur Attrappen (kein Motor, kein Modal, keine FA).
py -3.11 tests/test_s500_fliessband.py"""
import json, os, re, shutil, sys, threading, time, unittest
from unittest import mock

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from config import config
from pipeline import bestellung, fish_motor, usage_log
from pipeline import produktion_fliessband as F
from pipeline import produktion_motoren as M
from pipeline import produktion_vertrag as V
from pipeline import s500_produktion as P
from pipeline import status as S
from test_s500_produktion import HOERBUCH, Basis as _Basis

WORT, TAKT = 0.4, 0.5                                          # s Ton je Wort, s von Wort zu Wort


def stamm(pfad):
    return re.sub(r"(\.tempo)?\.wav$", "", os.path.basename(pfad))


class Sprecher(M.Motor):
    """Spricht Toene: je Wort einer. fehler {(block, versuch): art} mit art = fehlt | doppelt | stille | wirft | rueckfall."""
    parallel, preis = 3, 0.10

    def __init__(self, art="einzeln", fehler=None, verlauf=None):
        self.art, self.fehler, self.verlauf = art, fehler or {}, verlauf if verlauf is not None else []
        self.laeufe, self.gesprochen, self.kontext = [], {}, []

    def kosten(self, bloecke):
        return self.preis * len(bloecke)

    def sprechen(self, block, versuch, ziel):
        self.kontext.append(dict(usage_log._aktiv()["extra"]))
        art = self.fehler.get((block["id"], versuch)) or self.fehler.get((block["id"], "*"))
        self.verlauf.append(("sprechen", block["id"], versuch))
        if art == "wirft":
            raise OSError("Verbindung weg")
        if art == "rueckfall":
            raise fish_motor.ModellRueckfall("s1 statt drama-3")
        n = len(F.lautwoerter(block))
        da = n // 2 if art == "fehlt" else n
        x = np.zeros(int((n * TAKT + 0.2) * M.SR) if art != "doppelt" else int((2 * n * TAKT + 0.2) * M.SR), dtype="float32")
        ton = 0.3 * np.sin(np.arange(int(WORT * M.SR)) * 0.1)
        for k in range(0 if art == "stille" else 2 * n if art == "doppelt" else da):
            a = int((0.1 + k * TAKT) * M.SR)
            x[a:a + len(ton)] = ton
        M.schreiben(ziel, x)
        self.gesprochen[stamm(ziel)] = da
        return {"woerter": None, "info": {"weg": "api"}}

    def stapel(self, liste):
        self.laeufe.append([(b["id"], v) for b, v, _ in liste])
        out = {}
        for b, v, z in liste:
            try:
                out[b["id"]] = self.sprechen(b, v, z)
            except OSError:
                pass
        return out


class Ohr:
    """Ausrichter-Attrappe: gleichmaessige Zeiten, schlechte Guete fuer nicht Gesprochenes."""
    def __init__(self, motor, warte_auf=None, wirft=False):
        self.motor, self.warte_auf, self.wirft = motor, warte_auf, wirft
        self.jobs, self.tempo, self.zu = [], 1.0, 0

    def pruefen(self):
        return None

    def kosten(self, zeichen):
        return 0.0

    def rechnen(self, jobs):
        if self.wirft:
            raise RuntimeError("FA kaputt")
        out = {}
        for i, p, w in jobs:
            self.jobs.append(i)
            self.motor.verlauf.append(("zeiten", i, None))
            x, sr = M.lesen(p)
            f, da = self.tempo, self.motor.gesprochen[stamm(p)]
            out[i] = [((0.1 + k * TAKT) / f, (0.1 + k * TAKT + WORT) / f, 0.9 if k < da else 0.1) for k in range(len(w))]
        if self.warte_auf:
            self.warte_auf.set()
        return out

    def schliessen(self):
        self.zu += 1


class Lauscher:
    """Whisper-Attrappe: hoert jeden Satz richtig (ausfuehrlich in test_s500_saetze)."""
    def pruefen(self):
        return None

    def kosten(self, saetze, zeichen):
        return 0.0

    def hoeren(self, jobs):
        return {i: {"top": "de", "p": 1.0, "text": t} for i, _, t in jobs}


class Basis(_Basis):
    """Testwerk mit zwei Bloecken je Sprache (c001, c002)."""
    A, B2 = "c001_00001_h_00", "c002_00001_h_00"

    def setUp(self):
        super().setUp()
        self.rg = P.regler({})

    def band(self, motor, ohr=None, neu=(), grenze=None, e=None, tempo=None):
        e = e or self.eingang()
        m = V.manifest_laden("w", e["sprache"])
        ohr = ohr or Ohr(motor)
        tempo = tempo or F.tempo_fuer(e, self.rg)
        ohr.tempo = tempo
        plan = F.planen(e, m, self.rg, tempo, neu)
        r = F.Fliessband(e, m, self.rg, motor, ohr, tempo, plan, grenze).laufen()
        self.assertEqual(V.form_fehler("produktion", {**m.d, "eintraege": m.eintraege}), [])
        return r, V.manifest_laden("w", e["sprache"])

    def viele(self, n):
        """Eingang mit n Bloecken (Kopien von Block 1 unter eigener id)."""
        e = self.eingang()
        b = e["bloecke"][0]
        e["bloecke"] = [{**b, "id": f"b{k:02d}", "ids": [f"b{k:02d}"], "text": f"{b['text']} {k}"} for k in range(n)]
        return e


class Ablauf(Basis):
    def test_alles_gut_und_neulauf_kostenlos(self):
        mo = Sprecher()
        r, m = self.band(mo)
        self.assertEqual((r["fertig"], r["synthesen"], r["zurueck"], r["hoerliste"], r["abbruch"]), (2, 2, 0, {}, None))
        x = m.get(f"block/{self.A}")
        self.assertEqual((x["versuche"], x["befund"], x["tempo"], x["klang"], x["q"]), (1, [], 1.0, None, "neu"))
        with open(m._abs(x["zeiten"]["datei"]), encoding="utf-8") as f:
            ww = json.load(f)["woerter"]
        self.assertEqual(" ".join(w["w"] for w in ww), "Kapitel eins Ich gehe jetzt heim sagte Alice")
        self.assertEqual(len({w["id"] for w in ww}), 3)                    # Woerter wissen, zu welcher Spanne sie gehoeren
        self.assertLessEqual(ww[-1]["t1"], x["dauer"])                     # Zeiten gelten ohne Umrechnung fuer den Klang
        self.assertEqual({k["teil"] for k in mo.kontext}, {"synthese"})
        zwei, ohr = Sprecher(), None
        r, _ = self.band(zwei, ohr)
        self.assertEqual((r["fertig"], r["synthesen"], zwei.verlauf), (2, 0, []))

    def test_schlechter_block_geht_zurueck_und_wird_gut(self):
        for art in ("fehlt", "doppelt", "stille"):
            with self.subTest(art):
                shutil.rmtree(os.path.join(self.d, "fassungen"), ignore_errors=True)
                r, m = self.band(Sprecher(fehler={(self.A, 0): art}))
                self.assertEqual((r["fertig"], r["synthesen"], r["zurueck"]), (2, 3, 1))
                self.assertEqual(m.get(f"block/{self.A}")["versuche"], 2)
                # nur die Dateien der gueltigen Aufnahmen bleiben liegen
                namen = sorted(os.listdir(V.block_dir("w", "de")))
                self.assertEqual([n.split(".")[-2] for n in namen if n.endswith(".wav")], ["v2", "v1"])

    def test_hoerliste_behaelt_beste_aufnahme(self):
        f = {(self.A, 0): "stille", (self.A, 1): "fehlt", (self.A, 2): "stille"}
        mo = Sprecher(fehler=f)
        r, m = self.band(mo)
        self.assertEqual((r["fertig"], r["synthesen"], list(r["hoerliste"])), (1, 4, [self.A]))
        x = m.get(f"block/{self.A}")
        self.assertIn(".v2.wav", x["datei"])                               # Aufnahme 2 war die beste
        self.assertEqual((x["versuche"], x["befund"]), (3, ["abdeckung"]))
        e = self.eingang()
        offen = F.hoerliste_schreiben("w", e, m, r["hoerliste"])
        with open(V.hoerliste_pfad("w"), encoding="utf-8") as fh:
            d = json.load(fh)
        self.assertEqual(V.form_fehler("hoerliste", d), [])
        self.assertEqual([(x["art"], x["id"], x["stand"]) for x in offen], [("block", self.A, "offen")])
        # Neulauf kostet nichts; eine Annahme ueberlebt ihn, solange die Aufnahme dieselbe ist
        from pipeline import produktion_korrektur as KO, produktion_saetze as SZ
        KO.annehmen("w", "de", "block", [self.A], "CK", "klingt gut")
        r, m = self.band(Sprecher())
        self.assertEqual((r["synthesen"], list(r["hoerliste"])), (0, [self.A]))
        gut = SZ.bloecke_angenommen(e, m, SZ.korrekturen("w"))
        self.assertEqual(F.hoerliste_schreiben("w", e, m, r["hoerliste"], gut), [])
        # auch mit freien Versuchen (z. B. nach einer Bremse) wird ein angenommener Block nicht noch einmal bezahlt
        rg = {**self.rg, "versuche": 3}
        self.assertEqual([F.planen(e, m, rg, 1.0, (), g)[self.A][0] for g in ((), gut)], ["synthese", "hoerliste"])
        # ausdruecklich neu -> Hoerliste leer
        r, m = self.band(Sprecher(), neu=[self.A])
        self.assertEqual((r["synthesen"], r["hoerliste"]), (1, {}))
        self.assertEqual(SZ.bloecke_angenommen(e, m, SZ.korrekturen("w")), set())      # galt nur fuer die alte Aufnahme
        F.hoerliste_schreiben("w", e, m, r["hoerliste"])
        with open(V.hoerliste_pfad("w"), encoding="utf-8") as fh:
            self.assertEqual(json.load(fh)["eintraege"], [])

    def test_fliessband_ueberlappt(self):
        """Der erste Block wird ausgerichtet, waehrend der letzte noch gesprochen wird."""
        da = threading.Event()
        mo = Sprecher()
        sprich = mo.sprechen

        def langsam(block, v, ziel):
            if block["id"] == self.B2 and not da.wait(20):
                raise AssertionError("Wortzeiten kamen erst nach der letzten Aufnahme")
            return sprich(block, v, ziel)
        mo.sprechen = langsam
        r, _ = self.band(mo, Ohr(mo, warte_auf=da))
        self.assertEqual(r["fertig"], 2)

    def test_stapel_sammelt_rueckgaben(self):
        e = self.viele(6)
        mo = Sprecher("stapel", {("b01", 0): "fehlt", ("b04", 0): "wirft"})
        r, _ = self.band(mo, e=e)
        self.assertEqual(r["fertig"], 6)
        self.assertEqual([len(x) for x in mo.laeufe], [6, 2])              # zwei Laeufe = zwei Kaltstarts, nicht drei
        self.assertEqual(sorted(mo.laeufe[1]), [("b01", 1), ("b04", 1)])


class Messung(Basis):
    def test_doppeltes_hinter_gedehntem_wort(self):
        """MMS_FA dehnt ein Wort ueber die Wiederholung: kein Laut 'ausserhalb', trotzdem erkannt (geeicht an echten Bloecken)."""
        b = {"abschnitte": [{"id": "a", "text": " ".join(["Wort"] * 40)}]}
        ww = F.lautwoerter(b)
        ton = 0.3 * np.sin(np.arange(int(25 * M.SR)) * 0.1)
        p = os.path.join(self.d, "x.wav")
        M.schreiben(p, ton)
        gut = [(k * .5 + .05, k * .5 + .45, .9) for k in range(40)]
        M.schreiben(p, ton[:20 * M.SR])
        self.assertEqual(F.befund(F.messen(p, b, ww, gut, None, 1.0, self.rg), self.rg), [])
        M.schreiben(p, ton)
        dehnung = [z if k < 20 else (z[0] + (5 if k > 20 else 0), z[1] + 5, .9) for k, z in enumerate(gut)]
        me = F.messen(p, b, ww, dehnung, None, 1.0, self.rg)
        self.assertGreater(me["fremd_s"], 4)
        self.assertEqual(F.befund(me, self.rg), ["abdeckung"])


class Tempo(Basis):
    def test_tempo_vor_wortzeiten(self):
        self.rg["tempo"] = {"fish": 0.8}
        mo = Sprecher()
        r, m = self.band(mo)
        x = m.get(f"block/{self.A}")
        self.assertEqual((r["tempo"], x["tempo"], x["befund"]), (0.8, 0.8, []))
        a, sr = M.lesen(m._abs(x["datei"]))
        b, _ = M.lesen(m._abs(x["klang"]))
        self.assertAlmostEqual(len(b) / len(a), 1 / 0.8, delta=0.02)
        self.assertAlmostEqual(x["dauer"], len(b) / sr, places=2)          # Dauer und Zeiten gelten fuer den Klang
        # anderes Tempo: dieselben Aufnahmen, nur Tempo und Wortzeiten neu
        self.rg["tempo"] = {"fish": 0.8, "m_mittel_02": 1.1}               # Stimme vor Motor
        zwei = Sprecher()
        zwei.gesprochen = mo.gesprochen
        r, m = self.band(zwei)
        self.assertEqual((r["synthesen"], r["tempo"], r["fertig"]), (0, 1.1, 2))
        self.assertEqual([v[0] for v in zwei.verlauf], ["zeiten", "zeiten"])

    def test_chatterbox_nimmt_adapter_tempo(self):
        e = {"motor": {"engine": "chatterbox"}, "stimmen": {"erzaehler": {"stimme": "x", "adapter": None}}}
        from pipeline import s502_vertonung_chatterbox as cb
        self.assertEqual(F.tempo_fuer(e, {"tempo": {}}), cb.TEMPO_STD)
        self.assertEqual(F.tempo_fuer(e, {"tempo": {"chatterbox": 1.0}}), 1.0)


class Gezielt(Basis):
    def test_nur_geaenderter_block(self):
        self.band(Sprecher())
        e = self.eingang()
        b = e["bloecke"][1]
        b["text"] = b["text"].replace("grinste", "lachte")
        b["abschnitte"][-1]["text"] = b["abschnitte"][-1]["text"].replace("grinste", "lachte")
        mo = Sprecher()
        r, _ = self.band(mo, e=e)
        self.assertEqual((r["synthesen"], {v[1] for v in mo.verlauf}), (1, {self.B2}))

    def test_schwelle_aendern_bewertet_neu_ohne_aufnahme(self):
        p = mock.patch.object(F, "SATZ_FEHLT", 0.0)                        # nur der Regler abdeckung_min soll entscheiden
        p.start()
        self.addCleanup(p.stop)
        mo = Sprecher(fehler={(self.A, "*"): "fehlt"})
        r, _ = self.band(mo)
        self.assertEqual(list(r["hoerliste"]), [self.A])
        self.rg["abdeckung_min"] = 0.3
        zwei = Sprecher()
        r, _ = self.band(zwei)
        self.assertEqual((r["synthesen"], r["hoerliste"], zwei.verlauf), (0, {}, []))

    def test_mock_aufnahme_gilt_live_nicht(self):
        config.RUN_MODE = "mock"
        e = self.eingang()
        mo, al = M.Attrappe(e, None, self.rg), mock.Mock(rechnen=lambda j: {k: M._gleichmaessig(p, w) for k, p, w in j})
        r, m = self.band(mo, al)
        self.assertEqual((r["fertig"], m.get(f"block/{self.A}")["q"]), (2, "mock"))
        config.RUN_MODE = "live"
        self.assertEqual({w for w, _ in F.planen(e, m, self.rg, 1.0).values()}, {"synthese"})


class Stoerung(Basis):
    def test_fa_ausfall_verliert_keine_aufnahme(self):
        mo = Sprecher()
        r, m = self.band(mo, Ohr(mo, wirft=True))
        self.assertIn("FA kaputt", r["abbruch"])
        gesichert = [k for k, x in m.eintraege.items() if x["befund"] == ["ohne_zeiten"]]
        self.assertEqual(len(gesichert), r["synthesen"])
        zwei = Sprecher()
        zwei.gesprochen = mo.gesprochen
        r, _ = self.band(zwei)
        self.assertEqual((r["fertig"], r["synthesen"]), (2, 2 - len(gesichert)))

    def test_modell_rueckfall_stoppt(self):
        e = self.viele(12)
        mo = Sprecher(fehler={("b03", 0): "rueckfall"})
        r, _ = self.band(mo, e=e)
        self.assertIn("ModellRueckfall", r["abbruch"])
        self.assertLess(r["synthesen"], 12)
        self.assertTrue(r["offen"])

    def test_dienst_gestoert(self):
        e = self.viele(12)
        r, _ = self.band(Sprecher(fehler={(f"b{k:02d}", "*"): "wirft" for k in range(12)}), e=e)
        self.assertIn("Motor-Fehler in Folge", r["abbruch"])
        self.assertLess(r["synthesen"], 10)                                # nicht 12 x 3

    def test_bremse_bei_systemfehler(self):
        e = self.viele(12)
        r, _ = self.band(Sprecher(fehler={(f"b{k:02d}", "*"): "fehlt" for k in range(12)}), e=e)
        self.assertIsNone(r["abbruch"])
        self.assertIn("ersten Aufnahmen fehlerhaft", r["gebremst"])
        self.assertLess(r["synthesen"], 36)
        self.assertEqual(len(r["hoerliste"]), 12)

    def test_freigabe_begrenzt_wiederholungen(self):
        r, _ = self.band(Sprecher(fehler={(self.A, "*"): "fehlt"}), grenze=0.30)
        self.assertEqual((r["synthesen"], list(r["hoerliste"])), (3, [self.A]))       # 2 + 1 Wiederholung = 0,30 $
        self.assertIn("freigegebener Betrag", r["gebremst"])


class Bloecke(Basis):
    def test_alle_motoren_gleiche_bloecke(self):
        fish = self.eingang()
        os.remove(os.path.join(self.wd, "430_fish_regie.json"))
        self.werk(audio_motor="gemini")
        b = bestellung.lesen("w")
        erw = [(x["id"], x["ids"]) for x in fish["bloecke"]]
        for mo in ("gemini", "qwen"):
            e = V.eingang("w", b, "de", mo)
            self.assertEqual((V.eingang_fehler(e), [(x["id"], x["ids"]) for x in e["bloecke"]]), ([], erw), mo)
            self.assertEqual(e["motor"]["engine"], mo)
        self.assertEqual("stil" in V.eingang("w", b, "de", "gemini")["bloecke"][0], True)

    def test_blockgroesse_aus_regler(self):
        self.werk(audio_motor="gemini", produkte=HOERBUCH)
        e = V.eingang("w", bestellung.lesen("w"), "de", "gemini", 5, 5)
        self.assertEqual(V.eingang_fehler(e), [])
        self.assertGreater(len(e["bloecke"]), 2)

    def test_430_aelter_als_sprechtext(self):
        with open(os.path.join(self.wd, "400_regie.json"), encoding="utf-8") as f:
            d = json.load(f)
        d["production"]["sprechtext"]["c002_00002_s"]["de"] = "Die Katze lachte."
        self.schreib("400_regie.json", d)
        with self.assertRaises(V.VertragsFehler) as x:
            self.eingang()
        self.assertEqual(x.exception.ruecksprung, "430")
        self.assertIn("c002_00002_s", str(x.exception))

    def test_stuecke(self):
        satz = "Er ging langsam durch den Garten und sah sich um. "
        b = {"abschnitte": [{"id": "a", "text": "»Komm!«"}, {"id": "b", "text": satz * 12}, {"id": "c", "text": "Ich gehe,"},
                            {"id": "d", "text": "sagte sie."}, {"id": "e", "text": "wort " * 100}]}
        st = M.stuecke(b, 280)
        self.assertTrue(all(len(t) <= 280 for t, _ in st))
        self.assertEqual(re.sub(r"\s+", "", "".join(t for t, _ in st)),
                         re.sub(r"\s+", "", "".join(a["text"] for a in b["abschnitte"])))
        self.assertEqual(st[0], ("»Komm!«", 0))
        self.assertTrue(all(t.endswith("um.") for t, nr in st if nr == 1))            # nur an Satzenden
        self.assertIn(("Ich gehe, sagte sie.", 3), st)                                # Begleitsatz bleibt dran

    def test_zusammensetzen(self):
        p = [os.path.join(self.d, f"{k}.wav") for k in range(3)]
        for q in p:
            M.schreiben(q, np.ones(M.SR, dtype="float32") * 0.1)
        M.zusammensetzen(p, [0, 0, 1], p[0] + "z.wav")
        self.assertAlmostEqual(len(M.lesen(p[0] + "z.wav")[0]) / M.SR, 3 + sum(M.PAUSE_S.values()), places=3)


class Motoren(Basis):
    """Anschluss an die bestehenden Wege; alles, was nach aussen geht, ist ersetzt."""
    def motor(self, kl, **info):
        e = self.eingang()
        e["stimmen"]["erzaehler"].update(info)
        return kl(e, bestellung.lesen("w"), self.rg), e["bloecke"]

    def test_fish_modal_stapel_und_nachrunde(self):
        from pipeline import s503_vertonung_fish as s503
        mo, bl = self.motor(M.FishModal)
        rufe = []

        def modal(werk, lg, auftrag, info, runde, stage, paket, bdir):
            rufe.append((runde, len(auftrag)))
            out = {}
            for a in auftrag:
                p = os.path.join(bdir, a["key"] + ".wav")
                M.schreiben(p, np.zeros(100))
                out[a["key"]] = (p, [], {"weg": "modal"})
            return out, {}
        ziel = lambda b: os.path.join(self.d, b["id"] + ".wav")
        with mock.patch.object(s503, "modal_stapel", modal), mock.patch.object(M.FishApi, "pruefen", lambda s: None), \
                mock.patch.object(M.FishApi, "sprechen", lambda s, b, v, z: rufe.append(("api", v)) or {"woerter": [], "info": {}}):
            out = mo.stapel([(b, 0, ziel(b)) for b in bl])
            self.assertEqual((rufe, sorted(out)), ([(0, 2)], [b["id"] for b in bl]))
            self.assertTrue(all(os.path.exists(ziel(b)) for b in bl))
            mo.stapel([(bl[0], 1, ziel(bl[0]))])                             # ein Nachzuegler: API statt Kaltstart
            self.assertEqual(rufe[-1], ("api", 1))
            mo.api = None                                                    # Kundenwerk/EU: nie ueber die Fish-Cloud
            mo.stapel([(bl[0], 1, ziel(bl[0]))])
            self.assertEqual(rufe[-1], (1, 1))

    def test_stueckweise_fehlendes_stueck_gibt_block_zurueck(self):
        from pipeline import s502_vertonung_chatterbox as cb
        mo, bl = self.motor(M.Chatterbox, referenz=None)
        mo.info.setdefault("adapter", None)

        def einsetzen(werk, lg, daten, adir):
            out = {}
            for j in daten["jobs"]:
                if not j["id"].startswith(bl[1]["id"]):
                    out[j["id"]] = os.path.join(adir, j["id"] + ".wav")
                    M.schreiben(out[j["id"]], np.ones(2400) * 0.1)
            return out
        with mock.patch.object(cb, "paket_bauen", lambda w, lg, jobs, *a, **kw: (None, {"jobs": [{"id": i, "text": t} for i, t in jobs]})), \
                mock.patch.object(cb, "modal_lauf", lambda *a, **kw: {}), mock.patch.object(cb, "einsetzen", einsetzen):
            out = mo.stapel([(b, 0, os.path.join(self.d, b["id"] + ".wav")) for b in bl])
        self.assertEqual(list(out), [bl[0]["id"]])

    def test_auswahl(self):
        e = self.eingang()
        b = bestellung.lesen("w")
        echt = {("fish", "api"): M.FishApi, ("fish", "modal"): M.FishModal, ("gemini", "api"): M.Gemini,
                ("chatterbox", "modal"): M.Chatterbox, ("qwen", "modal"): M.Qwen}
        for (en, weg), kl in echt.items():
            e["motor"].update(engine=en, weg=weg)
            mo = ECHT_MOTOR_FUER(e, b, self.rg)
            self.assertIs(type(mo), kl)
            self.assertGreater(mo.kosten(e["bloecke"]), 0, en)
        config.RUN_MODE = "mock"
        self.assertIs(type(ECHT_MOTOR_FUER(e, b, self.rg)), M.Attrappe)


class Stage(Basis):
    """s500_produktion.run: Kosten, Freigabe, Gate."""
    def lauf(self, motor, ohr=None, **kw):
        import contextlib, io
        ohr = ohr or Ohr(motor)
        with mock.patch.object(M, "motor_fuer", lambda *a: motor), mock.patch.object(M, "Ausrichter", lambda *a: ohr), \
                mock.patch.object(M, "Hoerer", lambda *a: Lauscher()), contextlib.redirect_stdout(io.StringIO()):
            return {g.scope: {**g.ergebnis, "metriken": g.metriken} for g in P.run("w", wer="test", **kw)}

    def test_modell_rueckfall_ist_stopp(self):
        self.werk(produkte=HOERBUCH)
        e = self.lauf(Sprecher(fehler={(self.A, 0): "rueckfall"}))["de:hoerbuch"]
        self.assertEqual(e["ergebnis"], "stopp")
        self.assertIn("ModellRueckfall", e["gruende"][0])

    def test_trocken_schaetzt_nur(self):
        mo = Sprecher()
        e = self.lauf(mo, trocken=True)
        self.assertEqual(mo.verlauf, [])
        self.assertFalse(os.path.exists(os.path.join(self.d, "fassungen")))
        k = e["de:hoerbuch"]["metriken"]["kosten"]
        self.assertEqual(k["synthese"], round(2 * 0.10 * P.PUFFER, 4))
        self.assertEqual(k["usd"], round(k["synthese"] + k["vc"], 4))

    def test_bis_blockpruefung(self):
        mo = Sprecher()
        e = self.lauf(mo, bis="blockpruefung", sprachen=["de"])
        self.assertEqual(len([v for v in mo.verlauf if v[0] == "sprechen"]), 2)      # beide Spuren teilen die Bloecke
        for sc in ("de:hoerbuch", "de:hoerspiel"):
            self.assertEqual(e[sc]["metriken"]["bloecke"]["fertig"], 2)
            self.assertEqual(e[sc]["ergebnis"], "stopp")                   # nur ein Teil des Wegs
        with self.assertRaises(ValueError):
            self.lauf(mo, bis="wortbruecke")

    def test_hoerliste_ist_menschensache(self):
        self.werk(produkte=HOERBUCH)
        e = self.lauf(Sprecher(fehler={(self.A, "*"): "fehlt"}), sprachen=["de"])
        self.assertEqual(e["de:hoerbuch"]["ergebnis"], "mensch")
        self.assertIn(self.A, " ".join(e["de:hoerbuch"]["gruende"]))

    def test_kostenfreigabe(self):
        soll = round(2 * 0.10 * P.PUFFER, 4)
        with mock.patch.object(config, "KOSTEN_KLEINBETRAG_USD", 0.01), mock.patch.dict(P.REGLER_STD, {"budget": 0.0}):
            for kf in (None, {"de": soll - 0.01}, {"en": 5}):
                mo = Sprecher()
                e = self.lauf(mo, bis="blockpruefung", sprachen=["de"], kosten_freigeben=kf)
                self.assertEqual((e["de:hoerbuch"]["ergebnis"], mo.verlauf), ("stopp", []), kf)
                self.assertIn("nicht freigegeben", " ".join(e["de:hoerbuch"]["gruende"]))
            mo = Sprecher(fehler={(self.A, "*"): "fehlt"})
            self.lauf(mo, bis="blockpruefung", sprachen=["de"], kosten_freigeben={"de": soll})
            self.assertEqual(len([v for v in mo.verlauf if v[0] == "sprechen"]), 2)  # Betrag deckt keine Wiederholung
        with open(os.path.join(self.wd, "500_kosten.json"), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["freigaben"][0]["grenze"], soll)

    def test_werkzeug_fehlt(self):
        mo = Sprecher()
        mo.pruefen = lambda: "kein Schluessel"
        e = self.lauf(mo, bis="blockpruefung", sprachen=["de"])
        self.assertIn("kein Schluessel", " ".join(e["de:hoerbuch"]["gruende"]))
        self.assertEqual(mo.verlauf, [])


ECHT_MOTOR_FUER = M.motor_fuer

if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0]] + sys.argv[1:])
