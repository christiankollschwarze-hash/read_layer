"""Stage 500 neu (Audio-Produktion), Vertrag, Geruest, Weiche in der Kette.
py -3.11 tests/test_s500_produktion.py"""
import contextlib, copy, io, json, os, requests, subprocess, sys, tempfile, unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from config import config
from pipeline import bestellung, kette, manifest
from pipeline import produktion_motoren as M
from pipeline import produktion_vertrag as V
from pipeline import s410_casting as C
from pipeline import s430_fish_regie as s430
from pipeline import s500_produktion as P
from pipeline import s500_vertonung_gemini as ALT
from pipeline import s520_audio_pruefung as ALT520
from pipeline import status as S

ERZ = V.ERZ
HOERSPIEL = [{"sprache": lg, "inhalt": i, "stufe": "premium", "kanaele": ["taella"]}
             for lg in ("en", "de") for i in ("hoerbuch", "hoerspiel")]
HOERBUCH = [{"sprache": "de", "inhalt": "hoerbuch", "stufe": "premium", "kanaele": ["taella"]}]
Q = {"c001_00001_h": ("h", "Chapter One", "Kapitel eins"),
     "c001_00002_s": ("s", "I am going home, said Alice.", "Ich gehe jetzt heim, sagte Alice."),
     "c001_00003_p": ("p", "", ""),
     "c002_00001_h": ("h", "Chapter Two", "Kapitel zwei"),
     "c002_00002_s": ("s", "The cat grinned.", "Die Katze grinste.")}
SEG = {"en": [{"t": "I am going home,", "s": "Alice"}, {"t": " said Alice.", "s": ERZ}],
       "de": [{"t": "Ich gehe jetzt heim,", "s": "Alice"}, {"t": " sagte Alice.", "s": ERZ}]}


def B(produkte, **roh):
    return bestellung.Bestellung(dict(quellsprache="en", produkte=produkte, fassung="original",
                                      rechte={"art": "gemeinfrei", "bearbeitung": True}, **roh))


class Basis(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = self.tmp.name
        self.wd = os.path.join(self.d, "work")
        os.makedirs(self.wd)
        self.alt = (config.book_dir, config.work_dir, config.RUN_MODE)
        config.book_dir, config.work_dir, config.RUN_MODE = (lambda b: self.d), (lambda b: self.wd), "live"
        self.sperre()
        self.werk()

    def sperre(self):
        """Die Tests laufen im Live-Modus: ohne Sperre spraeche ein durchlaufendes Gate die echte Fish-API an (14.12.2026)."""
        def nein(*a, **kw):
            raise AssertionError("Test ruft einen echten Dienst auf")
        echt = subprocess.Popen                        # ffmpeg ist lokal und erlaubt, modal/python nicht
        popen = lambda cmd, *a, **kw: echt(cmd, *a, **kw) if cmd[0] == "ffmpeg" else nein()
        for ziel, name, ersatz in ((M, "motor_fuer", nein), (M, "Ausrichter", nein), (ALT520, "sprache", nein),
                                   (requests.Session, "request", nein),
                                   (subprocess, "Popen", popen)):
            p = mock.patch.object(ziel, name, ersatz)
            p.start()
            self.addCleanup(p.stop)

    def tearDown(self):
        config.book_dir, config.work_dir, config.RUN_MODE = self.alt
        self.tmp.cleanup()

    def schreib(self, name, o, ordner=None):
        with open(os.path.join(ordner or self.wd, name), "w", encoding="utf-8") as f:
            json.dump(o, f, ensure_ascii=False)

    def werk(self, produkte=HOERSPIEL, frei=True, **roh):
        self.schreib("book.json", {"quelle": "gutenberg", "quellsprache": "en", "fassung": "original", "mandant": "somnio",
                                   "produkte": produkte, "audio_motor": "fish", "audio_produktion": "neu",
                                   "rechte": {"art": "gemeinfrei", "bearbeitung": True}, **roh}, self.d)
        content = {k: {"type": t, "en": q, "de": z} for k, (t, q, z) in Q.items()}
        data = {"book_id": "w", "meta": {}, "content": content, "ansagen": {},
                "production": {"sprechtext": {k: {"en": q, "de": z} for k, (t, q, z) in Q.items() if t != "p"},
                               "direction": {}, "pause_after_ms": {}}}
        self.schreib("400_regie.json", data)
        ens = {"figur": "Alice", "stimme": "w_hoch_01", "vc_ziel": "stimmen_archiv/w_hoch_01/klon_de.wav"}
        rollen = {lg: {"premium": {"engine": "fish", "erzaehler": {"stimme": "m_mittel_02", "fish_id": "x" * 32,
                                                                  "gemini_id": "Charon"}, "ensemble": [ens]}}
                  for lg in ("en", "de")}
        self.schreib("casting.json", {"schema": 2, "rollen": rollen,
                                      "freigabe": {"wer": "CK", "hash": C.kern(rollen)} if frei else None})
        self.schreib("420_sprecher.json", {"schema": 2, "saetze": {"c001_00002_s": {lg: {"seg": SEG[lg]} for lg in SEG}}})
        spr = {}
        for lg in ("en", "de"):
            bts, _ = s430.beitraege_bauen(data, lg, lambda t: SEG[lg] if t == "c001_00002_s" else None, {"Alice": ens})
            spr[lg] = {"beitraege": bts, "bloecke": s430.bloecke_bilden(bts)}
        self.schreib("430_fish_regie.json", {"schema": 1, "sprachen": spr})
        for g in ("340", "400", "410", "420", "430"):
            S.ergebnis("w", g, "auto", wer="test")

    def eingang(self, lg="de"):
        return V.eingang("w", bestellung.lesen("w"), lg)


class Eingang(Basis):
    def test_aus_400_bis_430(self):
        e = self.eingang()
        self.assertEqual(V.eingang_fehler(e), [])
        self.assertEqual(e["spuren"], ["hoerbuch", "hoerspiel"])
        self.assertEqual(e["motor"]["engine"], "fish")
        self.assertEqual([s["id"] for s in e["saetze"]], [k for k, v in Q.items() if v[0] != "p"])
        self.assertEqual([x["fig"] for x in e["saetze"][1]["spannen"]], ["Alice", ERZ])
        self.assertEqual([x["kapitel"] for x in e["bloecke"]], ["c001", "c002"])      # Kapitelwechsel = neuer Block
        self.assertEqual(V.hoerspiel_saetze(e), ["c001_00002_s"])

    def test_anderer_motor_ohne_430(self):
        self.werk(audio_motor="gemini")
        os.remove(os.path.join(self.wd, "430_fish_regie.json"))
        e = self.eingang()
        self.assertEqual(V.eingang_fehler(e), [])
        self.assertEqual((e["motor"]["engine"], e["bloecke_quelle"]), ("gemini", "500"))
        self.assertEqual([x["kapitel"] for x in e["bloecke"]], ["c001", "c002"])
        self.assertEqual([x["fig"] for x in e["saetze"][1]["spannen"]], ["Alice", ERZ])

    def test_fehlende_430_nennt_ruecksprung(self):
        os.remove(os.path.join(self.wd, "430_fish_regie.json"))
        with self.assertRaises(V.VertragsFehler) as x:
            self.eingang()
        self.assertEqual(x.exception.ruecksprung, "430")

    def verletzt(self, aendern, text):
        e = self.eingang()
        aendern(e)
        self.assertIn(text, " | ".join(V.eingang_fehler(e)))

    def test_verstoesse(self):
        self.verletzt(lambda e: e["saetze"][0].update(sprechtext="Kapitel zwölf"), "decken den Sprechtext nicht")
        self.verletzt(lambda e: e["bloecke"][0]["abschnitte"].pop(), "Block-Abschnitte passen nicht")
        self.verletzt(lambda e: e["stimmen"]["figuren"].clear(), "Figur ohne Stimme: Alice")
        self.verletzt(lambda e: e["stimmen"]["figuren"]["Alice"].update(vc_ziel=None), "ohne VC-Zielstimme")
        self.verletzt(lambda e: e["bloecke"].pop(), "Bloecke passen nicht")
        self.verletzt(lambda e: e["bloecke"].reverse(), "Reihenfolge")
        self.verletzt(lambda e: e["saetze"].append(e["saetze"][0]), "Satz-id doppelt")
        self.verletzt(lambda e: e.pop("motor"), "'motor' is a required property")

        def quer(e):
            e["bloecke"][0]["ids"] += e["bloecke"].pop()["ids"]
        self.verletzt(quer, "ueber Kapitelgrenze")


class Hashes(Basis):
    """Ein Regler darf nur ausloesen, was er wirklich aendert (sonst kostet ein Pegelregler eine Neuvertonung)."""
    def hashes(self, e, rg, tempo=1.0, spur="hoerspiel"):
        s = e["saetze"][1]
        b = V.block_hash(e, e["bloecke"][0], rg)
        sh = V.satz_hash(e, s, spur, b, tempo, rg)
        return b, sh, V.kapitel_hash([sh], rg)

    def test_wirkung(self):
        e, rg = self.eingang(), P.regler({})
        b, s, k = self.hashes(e, rg)
        self.assertEqual(self.hashes(e, rg), (b, s, k))
        b2, s2, k2 = self.hashes(e, dict(rg, lufs=-20.0))
        self.assertEqual((b2, s2), (b, s)); self.assertNotEqual(k2, k)
        for neu in (self.hashes(e, dict(rg, nach=0.1)), self.hashes(e, rg, tempo=0.95)):
            self.assertEqual(neu[0], b); self.assertNotEqual(neu[1], s); self.assertNotEqual(neu[2], k)
        f = copy.deepcopy(e)
        f["stimmen"]["figuren"]["Alice"]["vc_ziel"] = "anders.wav"
        self.assertEqual(self.hashes(f, rg)[0], b); self.assertNotEqual(self.hashes(f, rg)[1], s)
        self.assertEqual(self.hashes(f, rg, spur="hoerbuch"), self.hashes(e, rg, spur="hoerbuch"))
        f = copy.deepcopy(e)
        f["bloecke"][0]["text"] += " Mehr."
        self.assertNotEqual(self.hashes(f, rg)[0], b)
        self.assertEqual(self.hashes(e, dict(rg, ex=0.9))[0], b)                     # ex/cfg nur Chatterbox

    def test_fish_kennung_loest_nichts_aus(self):
        """410 traegt die Kennung nach, sobald das Fish-Modell angelegt ist: keine zweite Vertonung."""
        e, rg = self.eingang(), P.regler({})
        f = copy.deepcopy(e)
        f["stimmen"]["erzaehler"]["fish_id"] = None
        self.assertEqual(self.hashes(f, rg), self.hashes(e, rg))


class FishModell(Basis):
    """Stimme ohne Fish-Modell: angelegt wird beim Sprechen (wie 503), nie beim Pruefen oder Schaetzen."""
    def test_anlegen_erst_beim_sprechen(self):
        e = self.eingang()
        with mock.patch.object(M.fish_motor, "api_key", return_value="k"), \
                mock.patch.object(M.fish_motor, "fish_id", side_effect=lambda s, lg, anlegen=False: "neu" if anlegen else None) as fid, \
                mock.patch.object(M.fish_motor, "klon_clip", return_value="klon_de.wav") as klon, \
                mock.patch.object(M.fish_motor, "tts_zeitmarken", return_value=(b"x", [], {"bytes": 1})) as tts, \
                mock.patch.object(M.usage_log, "log_stueck"):
            motor = M.FishApi(e, bestellung.lesen("w"), P.regler({}))
            self.assertIsNone(motor.pruefen())
            self.assertFalse(any(c.kwargs.get("anlegen") for c in fid.call_args_list))
            motor.sprechen(e["bloecke"][0], 0, os.path.join(self.wd, "x.wav"))
            self.assertEqual(tts.call_args.args[1], "neu")
            klon.return_value = None
            self.assertIn("weder Fish-Modell noch klon_de.wav", motor.pruefen())


class Ausgabe(Basis):
    def manifest(self, e):
        m = V.manifest_laden("w", "de")
        rg = P.regler({})
        wav = os.path.join(self.d, "x.wav")
        with open(wav, "wb") as f:
            f.write(b"RIFF")
        roh = {"datei": "x.wav", "datei_hash": "0" * 20, "a": 0.0, "b": 1.0}
        for bl in e["bloecke"]:
            m.setzen("block/" + bl["id"], V.block_hash(e, bl, rg), datei=wav, engine="fish", modell="drama-3", stimme="s",
                     weg="api", kapitel=bl["kapitel"], ids=bl["ids"], q="neu", versuche=1, tempo=1.0, dauer=2.0,
                     abdeckung=1.0, befund=[])
        zu = {i: bl["id"] for bl in e["bloecke"] for i in bl["ids"]}
        for s in e["saetze"]:
            for spur in ["hoerbuch"] + (["hoerspiel"] if s["id"] in V.hoerspiel_saetze(e) else []):
                m.setzen(f"{spur}/{s['id']}", "1" * 20, datei=wav, kapitel=s["kapitel"], block=zu[s["spannen"][0]["id"]],
                         roh=dict(roh), q="neu", versuche=0, tempo=1.0, rand=[0.05, 0.12], dauer=1.0, sprache=None,
                         woerter=[{"i": 0, "t0": 0.05, "t1": 0.4}, {"i": 1, "t0": 0.4, "t1": 0.9}], befund=[],
                         **({"figuren": ["Alice"]} if spur == "hoerspiel" else {}))
        m.meta["kapitel"] = {"hoerbuch/c001": {"hash": "2" * 20, "lufs_vor": -17.0, "gain_db": -1.0, "begrenzt": False,
                                               "lufs": -18.0, "peak": -1.2, "saetze": 2}}
        return m

    def test_gueltig_und_gespeichert(self):
        e = self.eingang()
        m = self.manifest(e)
        self.assertEqual(V.manifest_fehler(m.d, e), [])
        m.speichern()
        with open(V.produktion_pfad("w", "de"), encoding="utf-8") as f:
            d = json.load(f)
        self.assertEqual(V.manifest_fehler(d, e), [])
        self.assertEqual(d["einheit"], "sekunden_clip_relativ_endfassung_500")
        self.assertTrue(V.manifest_laden("w", "de").datei_aktuell("hoerbuch/c001_00002_s"))

    def test_verstoesse(self):
        e = self.eingang()
        m = self.manifest(e)

        def verletzt(aendern, text):
            d = copy.deepcopy(m.d)
            aendern(d["eintraege"])
            self.assertIn(text, " | ".join(V.manifest_fehler(d, e)))
        k = "hoerbuch/c001_00002_s"
        verletzt(lambda x: x.pop(k), "Saetze fehlen: " + k)
        verletzt(lambda x: x.update({"hoerbuch/c009_x": x[k]}), "nicht mehr im Text")
        verletzt(lambda x: x[k]["woerter"].reverse(), "Reihenfolge")
        verletzt(lambda x: x[k]["woerter"][1].update(t0=0.2), "ueberlappt")
        verletzt(lambda x: x[k]["woerter"][1].update(t1=1.2), "endet nach dem Clip")
        verletzt(lambda x: x[k].update(woerter=[]), "keine Wortzeiten")
        verletzt(lambda x: x[k].update(block="weg"), "Block weg fehlt")
        verletzt(lambda x: x["hoerspiel/c001_00002_s"].pop("figuren"), "'figuren' is a required property")
        verletzt(lambda x: x[k].update(befund=["unfug"]), "unfug")
        verletzt(lambda x: x.update({"sonst/x": {}}), "sonst/x")
        d = copy.deepcopy(m.d)                                  # mit Befund (Hoerliste) sind schiefe Zeiten erlaubt
        d["eintraege"][k].update(woerter=[], befund=["ohne_zeiten"])
        self.assertEqual(V.manifest_fehler(d, e), [])

    def test_uebrige_formen(self):
        wer = {"wer": "CK", "wann": "2026-12-14"}
        gut = {"hoerliste": {"schema": 1, "werk": "w", "eintraege": [
                   {"art": "satz", "sprache": "de", "spur": "hoerbuch", "id": "c001_00002_s", "befund": ["gekippt"],
                    "erkannt": "en", "cer": 0.8, "stand": "offen"}]},
               "korrekturen": {"schema": 1, "wortzeiten": {"de/hoerbuch/c1": dict(wer, datei_hash="0" * 20,
                                                                                 woerter={"3": [0.1, 0.4]})},
                               "schnitt": {"de/b1": dict(wer, eingang="0" * 20, grenzen=[1.5])},
                               "annahmen": {"de/hoerspiel/c1": dict(wer, datei_hash="0" * 20, grund="klingt gut")}},
               "wortbruecke": {"quelle": "en", "ziel": "de", "version": 1, "tags": {}, "messung": {}, "je_ziel": {}}}
        for art, d in gut.items():
            self.assertEqual(V.form_fehler(art, d), [], art)
        gut["korrekturen"]["annahmen"]["de/hoerspiel/c1"].pop("grund")
        self.assertTrue(V.form_fehler("korrekturen", gut["korrekturen"]))
        self.assertTrue(V.form_fehler("hoerliste", {"schema": 1, "werk": "w", "eintraege": [{"id": "x"}]}))


class Regler(unittest.TestCase):
    def test_standard_wie_altkette(self):
        from pipeline import s503_vertonung_fish as s503, s520_audio_pruefung as s520, s530_wortzeiten as s530
        rg = P.REGLER_STD
        self.assertEqual(P.regler_fehler(P.regler({})), [])
        for mod, keys in ((s430, ("block_min", "block_max")), (ALT, ("ex", "cfg", "parallel", "versuche", "auffaellig_max", "fa")),
                          (s520, ("vor", "nach", "rand_max", "lufs", "lufs_tol", "peak_max", "sprache", "cer_verdacht", "p_min",
                                  "verdacht_max", "ohne_fa_max")),
                          (s530, ("lautwoerter_min", "anker_min", "wortdauer_min", "wortdauer_max", "unplausibel_max"))):
            for k in keys:
                self.assertEqual(rg[k], mod.REGLER_STD[k], f"{mod.__name__} {k}")
        self.assertEqual((rg["abdeckung_min"], rg["abdeckung_max"]), s503.ABDECKUNG)

    def test_ungueltig(self):
        for k, v in (("lufs", -5), ("versuche", 9), ("fa", "x"), ("vor", 0.4), ("block_min", 4000), ("tempo", {"fish": 5}),
                     ("motor", {"de": "unfug"}), ("lufs", "laut")):
            self.assertTrue(P.regler_fehler(P.regler({"produktion_regler": {k: v}})), (k, v))
        P.regler({})["tempo"]["x"] = 1
        self.assertEqual(P.REGLER_STD["tempo"], {})                       # Standard bleibt unberuehrt


class Weiche(unittest.TestCase):
    """book.json audio_produktion: 'neu' -> eine Stage 500; sonst unveraendert 500 510 520 530."""
    def test_standard_ist_altkette(self):
        self.assertFalse(kette.ist_neu({}))
        self.assertFalse(kette.ist_neu({"audio_produktion": "alt"}))
        self.assertTrue(kette.ist_neu({"audio_produktion": "neu"}))
        s = kette.bedarf(B(HOERSPIEL))
        self.assertTrue({"500", "510", "520", "530", "540"} <= s)
        self.assertEqual(kette.wirksame_vorgaenger("540", s, S.STAGES), ["510", "520", "530"])
        self.assertEqual(kette.wirksame_vorgaenger("500", s, S.STAGES), ["400", "410", "430"])

    def test_neu(self):
        s = kette.bedarf(B(HOERSPIEL, audio_produktion="neu"))
        self.assertTrue({"400", "410", "420", "430", "500", "540"} <= s)
        self.assertFalse({"510", "520", "530"} & s)
        self.assertEqual(kette.wirksame_vorgaenger("500", s, S.STAGES), ["340", "400", "420", "410", "430"])
        self.assertEqual(kette.wirksame_vorgaenger("540", s, S.STAGES), ["500"])
        self.assertIn("500", kette.wirksame_vorgaenger("650", s | {"650"}, S.STAGES))
        self.assertIn("500", kette.wirksame_vorgaenger("700", s, S.STAGES))

    def test_ohne_audio_gleich(self):
        text = [{"sprache": "de", "inhalt": "text", "kanaele": ["taella"]}]
        self.assertEqual(kette.bedarf(B(text)), kette.bedarf(B(text, audio_produktion="neu")))


class Geruest(Basis):
    def lauf(self, **kw):
        with contextlib.redirect_stdout(io.StringIO()):
            return P.run("w", wer="test", **kw)

    def vertont(self, **felder):
        """Statt des Fliessbands ein festes Ergebnis."""
        r = {"stopp": None, "kosten": {}, "kosten_ist": {}, "plan": {}, "offen": [], "saetze": None, "hoerspiel": None,
             "manifest": None, "lauf": {"fertig": 2, "bloecke": 2, "gebremst": None}, **felder}
        p = mock.patch.object(P, "bloecke_vertonen", lambda *a, **kw: r)
        p.start()
        self.addCleanup(p.stop)

    def test_haelt_je_sprache_und_spur_an(self):
        self.vertont(stopp="Kosten nicht freigegeben", lauf=None)
        gates = self.lauf()
        self.assertEqual([g.scope for g in gates], ["en:hoerbuch", "en:hoerspiel", "de:hoerbuch", "de:hoerspiel"])
        for g in gates:
            self.assertEqual(g.ergebnis["ergebnis"], "stopp", g.bericht())
            self.assertIn("nicht freigegeben", g.ergebnis["gruende"][0])
        self.assertEqual(S.zustand("w", "500"), "stopp")
        with self.assertRaises(ValueError):                                # fehlendes Audio laesst sich nicht freigeben
            S.override("w", "500", "CK", "admin", "egal", scope="de:hoerbuch")
        self.assertFalse(os.path.exists(os.path.join(self.d, "fassungen")))

    def test_eine_sprache(self):
        self.vertont()
        with mock.patch.object(P.A, "ausgabe_hash", lambda *a: "a" * 20), mock.patch.object(P.A, "mock_saetze", lambda *a: []):
            self.assertEqual([g.scope for g in self.lauf(sprachen=["de"])], ["de:hoerbuch", "de:hoerspiel"])
            self.assertEqual(S.zustand("w", "500", "de:hoerbuch"), "frei")
            self.assertEqual(S.zustand("w", "500", "de:hoerspiel"), "mensch")
            self.assertEqual(S.zustand("w", "500", "en:hoerbuch"), "offen")
            S.entscheiden("w", "500", "frei", "CK", "gehoert", scope="de:hoerspiel")
            self.assertEqual(S.zustand("w", "500"), "offen")               # nicht fertig, solange en fehlt
            self.lauf(sprachen=["en"])
            S.entscheiden("w", "500", "frei", "CK", "gehoert", scope="en:hoerspiel")
            self.assertEqual(S.zustand("w", "500"), "frei")                # de behaelt ihren Stand

    def test_sprache_nicht_bestellt(self):
        g, = self.lauf(sprachen=["fr"])
        self.assertEqual(g.ergebnis["ergebnis"], "stopp")
        self.assertIn("fr", g.ergebnis["gruende"][0])

    def test_vorpruefung(self):
        self.werk(frei=False)
        self.assertIn("freigegeben", " ".join(self.lauf()[0].ergebnis["gruende"]))
        self.werk()
        S.ergebnis("w", "430", "mensch", gruende=["x"], wer="test")
        g, = self.lauf()
        self.assertEqual((g.ergebnis["ergebnis"], g.ergebnis["ruecksprung"]), ("stopp", "430"))
        S.ergebnis("w", "430", "auto", wer="test")
        self.werk(audio_produktion="alt")
        self.assertIn("audio_produktion", " ".join(self.lauf()[0].ergebnis["gruende"]))

    def test_veralteter_eingang(self):
        with open(os.path.join(self.wd, "400_regie.json"), encoding="utf-8") as f:
            d = json.load(f)
        d["production"]["sprechtext"]["c001_00001_h"]["de"] = "Kapitel zwölf"
        self.schreib("400_regie.json", d)
        self.vertont(stopp="Kosten nicht freigegeben", lauf=None)
        e = {g.scope: g.ergebnis for g in self.lauf()}
        self.assertEqual(e["de:hoerbuch"]["ruecksprung"], "430")
        self.assertIn("c001_00001_h", e["de:hoerbuch"]["gruende"][0])
        self.assertIn("nicht freigegeben", e["en:hoerbuch"]["gruende"][0])

    def test_trocken_schreibt_nichts(self):
        for n in ("motor_fuer", "Ausrichter"):
            p = mock.patch.object(M, n)
            x = p.start().return_value
            x.kosten.return_value, x.pruefen.return_value = 0.5, None
            self.addCleanup(p.stop)
        vor = S.laden("w")
        self.assertEqual(len(self.lauf(trocken=True)), 4)
        self.assertEqual(S.laden("w"), vor)

    def test_altstage_lehnt_neue_werke_ab(self):
        with contextlib.redirect_stdout(io.StringIO()):
            g = ALT.run("w", wer="test", trocken=True)
        self.assertEqual(g.ergebnis["ergebnis"], "stopp")
        self.assertIn("s500_produktion", " ".join(g.ergebnis["gruende"]))

    def test_eingang_hash_folgt_der_weiche(self):
        """status.eingang (bindet Ausnahmen): 540 haengt bei neuen Werken an 500, nicht an entfallenen Stages."""
        kette.bedarf_setzen("w")
        S.ergebnis("w", "500", "auto", metriken={"ausgabe_hash": "a" * 20}, wer="test")
        h = S.eingang("w", "540")
        S.ergebnis("w", "500", "auto", metriken={"ausgabe_hash": "b" * 20}, wer="test")
        self.assertNotEqual(S.eingang("w", "540"), h)

    def test_run_py(self):
        import run
        kette.bedarf_setzen("w")
        for s in S.STAGES[:S.STAGES.index("500")]:
            if S.zustand("w", s) == "offen":
                S.ergebnis("w", s, "auto", wer="test")
        neu, run.NEU["500"] = run.NEU["500"], lambda *a: self.fail("Altstage 500 gestartet")
        ws, config.werk_sprachen = config.werk_sprachen, lambda b: ("en", ["de"])
        from pipeline import s080_mandant
        m, s080_mandant.run = s080_mandant.run, lambda *a, **k: "auto"
        self.vertont(stopp="Kosten nicht freigegeben", lauf=None)
        try:
            with contextlib.redirect_stdout(io.StringIO()) as out:
                rc = run.run_pipeline("w", start_from="500", only_lang="de", wer="test")
            self.assertEqual(rc, 2, out.getvalue())
            self.assertIn("nicht freigegeben", out.getvalue())
            self.assertEqual(S.zustand("w", "500", "de:hoerbuch"), "stopp")
            self.assertEqual(S.zustand("w", "500", "en:hoerbuch"), "offen")       # --lang de erreicht die Stage
            self.assertEqual(S.zustand("w", "520"), "entfaellt")
        finally:
            run.NEU["500"], config.werk_sprachen, s080_mandant.run = neu, ws, m

    def test_soll_teile(self):
        import run
        self.assertEqual(run.SOLL_SCOPES["500"](B(HOERBUCH, audio_produktion="neu")), ["de:hoerbuch"])
        self.assertEqual(run.SOLL_SCOPES["500"](B(HOERSPIEL)), [])                 # Altkette: keine Teile in 500


if __name__ == "__main__":
    unittest.main()
