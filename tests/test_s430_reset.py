import os
import unittest
os.environ["READLAYER_KANTEN_FA"] = "aus"
from pipeline import s430_fish_regie as S


class T(unittest.TestCase):
    def test_reset(self):
        e = S.ERZ
        b = [{"fig": e, "text": "Intro.", "anweisung": ""},
             {"fig": "Cecily", "text": "Sugar?", "anweisung": "[voicing Cecily: x]"},
             {"fig": e, "text": "She speaks sweetly.", "anweisung": ""},
             {"fig": e, "text": "Second narrator line.", "anweisung": ""},
             {"fig": "Cecily", "text": "Yes.", "anweisung": "[voicing Cecily: x]"},
             {"fig": e, "text": "x" * 200, "anweisung": ""}]
        self.assertEqual(S.erzaehler_reset(b), 1)
        self.assertEqual(b[2]["anweisung"], S.ERZ_RESET)
        self.assertEqual(b[0]["anweisung"], "")      # nicht nach Figur
        self.assertEqual(b[3]["anweisung"], "")      # nur direkt nach Figur
        self.assertEqual(b[5]["anweisung"], "")      # lang


if __name__ == "__main__":
    unittest.main()


class TTempo(unittest.TestCase):
    def test_tempo(self):
        from pipeline import s503_vertonung_fish as F
        bt = [{"text": "x" * 40} for _ in range(5)]
        self.assertEqual(F.tempo_ok(bt, [1.0, 2.0, 3.0, 4.0], 5.0), (False, 5))      # 40 Buchst./s
        self.assertEqual(F.tempo_ok(bt, [3.0, 6.0, 9.0, 12.0], 15.0), (True, 0))     # ~13/s
        self.assertEqual(F.tempo_ok(bt, [1.0, 6.0, 9.0, 12.0], 15.0), (True, 1))     # nur einer schnell


class TBloecke(unittest.TestCase):
    def test_h_eigen(self):
        def b(i, typ, eigen=False):
            d = {"id": i + "_00", "tid": "c001_" + i, "typ": typ, "text": "Text.", "absatz": True}
            if eigen:
                d["eigen"] = True
            return d
        bts = [b("1", "h", True), b("2", "s"), b("3", "dl")]
        bl = S.bloecke_bilden(bts, 2000, 2500)
        self.assertEqual([x["ids"] for x in bl], [["1_00"], ["2_00", "3_00"]])
        bts = [b("1", "h"), b("2", "s")]                                           # Prosa: wie bisher ein Block
        self.assertEqual(len(S.bloecke_bilden(bts, 2000, 2500)), 1)


class TAnker(unittest.TestCase):
    def test_anker(self):
        from pipeline import s503_vertonung_fish as F
        bt = [{"text": "Szene."}, {"text": "Morgenzimmer in der Wohnung."}, {"text": "Hast du gehört, Lane?"}]
        wh = [{"w": "Szene", "a": 0.1, "b": 0.6}, {"w": "Morgenzimmer", "a": 1.9, "b": 2.6},
              {"w": "in", "a": 2.6, "b": 2.7}, {"w": "der", "a": 2.7, "b": 2.8}, {"w": "Wohnung.", "a": 2.8, "b": 3.3},
              {"w": "Hast", "a": 4.9, "b": 5.1}, {"w": "du", "a": 5.1, "b": 5.2}, {"w": "gehört,", "a": 5.2, "b": 5.5},
              {"w": "Lane?", "a": 5.5, "b": 5.9}]
        g, an = F.anker(bt, [0.4, 1.0], wh)              # MMS_FA: zweite Grenze 3,9 s zu frueh
        self.assertEqual(an["korrigiert"], 2)
        self.assertTrue(1.3 <= g[0] <= 1.9 and 4.3 <= g[1] <= 4.9, g)
        self.assertEqual(an["treffer"], 1.0)
        g2, an2 = F.anker(bt, [1.7, 4.8], wh)            # passt -> unveraendert
        self.assertEqual((g2, an2["korrigiert"]), ([1.7, 4.8], 0))
        _, an3 = F.anker(bt, [1.7, 4.8], wh[:1])          # Whisper hoert fast nichts
        self.assertLess(an3["treffer"], F.ANKER_TREFFER_MIN)


class TAnkerMini(unittest.TestCase):
    def test_mini_block(self):
        from pipeline import s503_vertonung_fish as F
        g, an = F.anker([{"text": "Szene."}], [], [])           # Ueberschrift allein, Whisper hoert nichts
        self.assertEqual((g, an["treffer"]), ([], None))


class TVortrag(unittest.TestCase):
    def test_vortraege(self):
        from pipeline import s120_regie as R
        c = {"1": {"type": "s", "rolle": "regie", "en": "He speaks languidly."},
             "2": {"type": "skip", "rolle": "sprecherkopf", "en": "ALGERNON."},
             "3": {"type": "dl", "en": "I don't know."},
             "4": {"type": "s", "rolle": "regie", "en": "Lane goes out."},
             "5": {"type": "s", "rolle": "regie", "en": "She speaks aside."},
             "6": {"type": "s", "rolle": "regie", "en": "She sits down."},
             "7": {"type": "s", "rolle": "regie", "en": "He speaks."},
             "8": {"type": "dl", "en": "Yes."}}
        v = R.vortraege(c, "en")
        self.assertEqual(v, {"1": {"ziel": "3", "w": "speaking languidly"}, "7": {"ziel": "8", "w": ""}})  # 5: keine Replik danach


class TAbdeckung(unittest.TestCase):
    def test_leerer_sprechtext(self):
        d = {"production": {"sprechtext": {"a": {"en": ""}, "b": {"en": "Hi."}}}}
        self.assertFalse(S._hat_sprechtext(d, "a", {"en": "He speaks."}, "en"))
        self.assertTrue(S._hat_sprechtext(d, "b", {"en": "Hi."}, "en"))
        self.assertTrue(S._hat_sprechtext(d, "c", {"en": "Text."}, "en"))   # ohne 400-Eintrag: Lesetext


class TSchnittWhisper(unittest.TestCase):
    def test_salami(self):
        from pipeline import s503_vertonung_fish as F
        bt = [{"id": "a", "text": "[voicing A: x] Ich weiss ganz genau was ich will."},
              {"id": "b", "text": "[voicing B: y] Cecily, Cecily!"},
              {"id": "c", "text": "Er hat besonderen Nachdruck auf dein Deutsch gelegt."}]
        wh = [{"w": w, "a": a, "b": a + 0.3} for w, a in (("Ich", 0.0), ("weiß", 0.4), ("ganz", 0.8), ("genau", 1.2),
              ("was", 1.6), ("ich", 2.0), ("will.", 2.4), ("Er", 4.0), ("hat", 4.4), ("besonderen", 4.8),
              ("Nachdruck", 5.2), ("auf", 5.6), ("dein", 6.0), ("Deutsch", 6.4), ("gelegt.", 6.8))]
        g, je, tr = F.schnitt_whisper(bt, wh)
        self.assertTrue(F.nicht_gehoert(je["b"]))                  # Fish hat "Cecily, Cecily!" ausgelassen
        self.assertFalse(F.nicht_gehoert(je["a"]) or F.nicht_gehoert(je["c"]))
        self.assertTrue(2.7 <= g[0] <= 4.0 and g[1] >= g[0], g)    # Schnitt in der Luecke, nichts erzwungen
        g2, _, _ = F.schnitt_whisper(bt, [])
        self.assertIsNone(g2)                                      # ohne Whisper -> Rueckfall MMS_FA


class TVortragVerben(unittest.TestCase):
    def test_verben(self):
        from pipeline import s120_regie as R
        c = {"1": {"type": "s", "rolle": "regie", "en": "She calls."}, "2": {"type": "dl", "en": "Cecily!"},
             "3": {"type": "s", "rolle": "regie", "en": "She takes the card and reads it."}, "4": {"type": "dl", "en": "Oh."},
             "5": {"type": "s", "rolle": "regie", "en": "She speaks slowly and seriously."}, "6": {"type": "dl", "en": "No."},
             "7": {"type": "s", "rolle": "regie", "en": "She speaks politely and rises."}, "8": {"type": "dl", "en": "Yes."}}
        v = R.vortraege(c, "en")
        self.assertEqual(v, {"1": {"ziel": "2", "w": "calls"}, "5": {"ziel": "6", "w": "speaking slowly and seriously"}})


class TNachvertonen(unittest.TestCase):
    def test_reparatur(self):
        import os, tempfile, numpy as np
        from pipeline import s503_vertonung_fish as F
        d = tempfile.mkdtemp()
        bt = {"id": "t1_00", "tid": "t1", "fig": "Prism", "text": "[voicing Prism: x] Cecily, Cecily!", "absatz": True,
              "anweisung": "[voicing Prism: x]"}
        plan = {"beitraege": [bt], "bloecke": [{"ids": ["b1"], "tids": ["t1"], "soll": "S"}], "lex": lambda t: t}
        wav = os.path.join(d, "rep.wav")
        F._schreiben(wav, np.zeros(F.SR * 2, dtype=np.float32))
        alt_stapel, alt_wh = F.modal_stapel, F.whisper_holen
        F.modal_stapel = lambda werk, lg, mini, info, runde=0: ({mini[0]["key"]: (wav, [], {})}, {})
        def wh(werk, lg, erg):
            for k, v in erg.items():
                v[2]["whisper"] = [{"w": "Cecily,", "a": 0.2, "b": 0.6}, {"w": "Cecily!", "a": 0.7, "b": 1.1}]
        F.whisper_holen = wh

        class M:
            def __init__(s): s.e = {}
            def setzen(s, k, h, **kw): s.e[k] = kw
            def speichern(s): pass
        m, befund = M(), {"t1": "nicht_gehoert"}
        try:
            n = F.nachvertonen("w", "de", plan, {"stimme": "x"}, m, d, befund)
        finally:
            F.modal_stapel, F.whisper_holen = alt_stapel, alt_wh
        self.assertEqual((n, befund["t1"]), (1, None))
        self.assertEqual(m.e["de/t1"]["q"], "nachvertont")
        self.assertTrue(os.path.exists(os.path.join(d, "t1.wav")))


class TAusruf(unittest.TestCase):
    def test_oh_in_der_luecke(self):
        import numpy as np
        from pipeline import s503_vertonung_fish as F
        sr = F.SR
        x = np.zeros(sr * 8, dtype=np.float32)
        def ton(a, b):
            t = np.arange(int((b - a) * sr)) / sr
            x[int(a * sr):int(a * sr) + len(t)] = 0.3 * np.sin(2 * np.pi * 220 * t)
        ton(0.0, 2.5); ton(3.2, 3.6); ton(4.4, 7.5)                 # Satz A, "Oh!", Satz C
        bt = [{"id": "a", "text": "Ich weiss ganz genau was ich will."}, {"id": "b", "text": "Oh!"},
              {"id": "c", "text": "Er hat besonderen Nachdruck gelegt."}]
        wh = [{"w": w, "a": a, "b": a + 0.3} for w, a in (("Ich", 0.0), ("weiß", 0.4), ("ganz", 0.8), ("genau", 1.2),
              ("was", 1.6), ("ich", 1.9), ("will.", 2.2), ("Er", 4.4), ("hat", 4.8), ("besonderen", 5.2),
              ("Nachdruck", 5.8), ("gelegt.", 6.6))]
        g, je, tr = F.schnitt_whisper(bt, wh, x)
        self.assertTrue(je["b"]["laut"] and not F.nicht_gehoert(je["b"]))
        self.assertTrue(2.5 <= g[0] <= 3.2 and 3.6 <= g[1] <= 4.4, g)   # "Oh!" bekommt seinen Laut
        self.assertEqual(F._wort("Hmm!"), F._wort("Hm"))


class TVerbrauch(unittest.TestCase):
    """Verbrauchsregel (05.12.2026): Echo "Darling!"/"Darling!", Fish spricht nur eines -> zweites nicht gehoert."""
    def _block(self):
        import numpy as np
        from pipeline import s503_vertonung_fish as F
        sr = F.SR
        x = np.zeros(sr * 8, dtype=np.float32)
        def ton(a, b):
            t = np.arange(int((b - a) * sr)) / sr
            x[int(a * sr):int(a * sr) + len(t)] = 0.3 * np.sin(2 * np.pi * 220 * t)
        ton(0.0, 2.5); ton(3.0, 3.6); ton(4.4, 7.5)       # Satz A, ein "Darling" (+ Ausklang), Satz C
        wh = [{"w": w, "a": a, "b": a + 0.3} for w, a in (("Ich", 0.0), ("weiß", 0.4), ("ganz", 0.8), ("genau", 1.2),
              ("was", 1.6), ("ich", 1.9), ("will.", 2.2), ("Darling!", 3.0), ("Er", 4.4), ("hat", 4.8),
              ("besonderen", 5.2), ("Nachdruck", 5.8), ("gelegt.", 6.6))]
        return F, x, wh

    def test_echo_wort_nicht_gehoert(self):
        F, x, wh = self._block()
        bt = [{"id": "a", "text": "Ich weiss ganz genau was ich will."}, {"id": "g", "text": "Darling!"},
              {"id": "l", "text": "Darling!"}, {"id": "c", "text": "Er hat besonderen Nachdruck gelegt."}]
        g, je, tr = F.schnitt_whisper(bt, wh, x)
        self.assertFalse(je["l"]["laut"])                            # Ausklang von Gwendolen ist verbraucht
        self.assertEqual(sum(F.nicht_gehoert(je[i]) for i in ("g", "l")), 1)

    def test_laut_nur_nach_pause(self):
        F, x, wh = self._block()
        wh = [w for w in wh if w["w"] != "Darling!"]
        bt = [{"id": "a", "text": "Ich weiss ganz genau was ich will."}, {"id": "o", "text": "Oh!"},
              {"id": "h", "text": "Hm!"}, {"id": "c", "text": "Er hat besonderen Nachdruck gelegt."}]
        g, je, tr = F.schnitt_whisper(bt, wh, x)
        self.assertTrue(je["o"]["laut"])                             # ein Lautblock nach der Pause
        self.assertTrue(F.nicht_gehoert(je["h"]))                    # zweiter Laut fehlt -> Nachvertonung
        self.assertTrue(F._ist_laut("Ahem!") and not F._ist_laut("Darling!"))


class TEinzelblock(unittest.TestCase):
    def test_szene_ohne_fa_und_whisper(self):
        import os, tempfile, numpy as np
        from pipeline import s503_vertonung_fish as F
        d = tempfile.mkdtemp(); wav = os.path.join(d, "b.wav")
        F._schreiben(wav, np.full(F.SR, 0.1, dtype=np.float32))
        b_ = {"ids": ["h_00"], "tids": ["h"], "beitraege": [{"id": "h_00", "tid": "h", "fig": "Erzaehler", "text": "Szene."}]}
        out, abd = F._schneiden("w", "de", b_, wav, [], d, None)
        self.assertEqual(abd, 1.0)
        self.assertAlmostEqual(out["h"]["dauer"], 1.0, places=2)


class TKonsonant(unittest.TestCase):
    def test_tz_bleibt_beim_satz(self):
        import numpy as np
        from pipeline import s503_vertonung_fish as F
        sr = F.SR
        x = np.zeros(sr * 4, dtype=np.float32)
        t = np.arange(sr) / sr
        x[0:int(1.0 * sr)] = 0.3 * np.sin(2 * np.pi * 200 * t[:int(1.0 * sr)])       # "... Platz"
        x[int(1.07 * sr):int(1.17 * sr)] = 0.02 * np.random.RandomState(0).randn(int(0.1 * sr))   # "tz" nach 70 ms Verschluss
        x[int(1.8 * sr):int(2.4 * sr)] = 0.3 * np.sin(2 * np.pi * 200 * t[:int(0.6 * sr)])       # "Oh!"
        rms, thr = F._klang_rms(x)
        g = F._grenze(x, 0.95, 1.8, "Nimm Platz.", True, rms, thr)
        self.assertTrue(1.17 <= g <= 1.8, g)                                    # Schnitt hinter dem "tz"


class TPausenmitte(unittest.TestCase):
    def test_mitte(self):
        import numpy as np
        from pipeline import s503_vertonung_fish as F
        sr = F.SR
        x = np.zeros(sr * 4, dtype=np.float32)
        t = np.arange(sr * 4) / sr
        x[:int(1.0 * sr)] = 0.3 * np.sin(2 * np.pi * 200 * t[:int(1.0 * sr)])
        x[int(1.05 * sr):int(1.1 * sr)] = 0.3      # kurze Verschlussluecke 1.0-1.05 (zu kurz fuer Pause)
        x[int(2.0 * sr):int(3.0 * sr)] = 0.3 * np.sin(2 * np.pi * 200 * t[:int(1.0 * sr)])
        m = F._pausenmitte(F._pegel(x), 0.9, 2.1)
        self.assertAlmostEqual(m, 1.55, delta=0.03)

    def test_rep_wiederherstellen(self):
        import os, json, tempfile, numpy as np
        from pipeline import s503_vertonung_fish as F
        d = tempfile.mkdtemp()
        alt = F.block_dir
        F.block_dir = lambda werk, lg: d
        try:
            F._schreiben(os.path.join(d, "rep_t1.wav"), np.full(F.SR * 2, 0.1, dtype=np.float32))
            json.dump({"whisper": [{"w": "Oh!", "a": 0.5, "b": 0.9}]}, open(os.path.join(d, "rep_t1.json"), "w"))

            class M:
                def __init__(s): s.e = {"de/t1": {"eingang": "h", "q": "nachvertont", "block": "b"}}
                def get(s, k): return s.e.get(k)
                def setzen(s, k, h, datei=None, **kw): s.e[k] = dict(kw, eingang=h, datei=datei)
            m = M()
            self.assertTrue(F._rep_wiederherstellen("w", "de", "t1", d, m))
            self.assertEqual((m.e["de/t1"]["q"], m.e["de/t1"]["eingang"]), ("nachvertont", "h"))
            self.assertAlmostEqual(m.e["de/t1"]["dauer"], 0.85, places=2)
        finally:
            F.block_dir = alt


class THandschnitt(unittest.TestCase):
    def test_hand(self):
        import os, tempfile
        from pipeline import s503_vertonung_fish as F
        d = tempfile.mkdtemp()
        alt = F.hand_pfad
        F.hand_pfad = lambda werk: os.path.join(d, "h.json")
        try:
            b_ = {"ids": ["b1"], "soll": "S1", "beitraege": [{}, {}, {}]}
            self.assertIsNone(F.hand_grenzen("w", "de", b_))
            F.hand_setzen("w", "de", "b1", "S1", [1.0, 2.5], "ck")
            self.assertEqual(F.hand_grenzen("w", "de", b_), [1.0, 2.5])
            self.assertIsNone(F.hand_grenzen("w", "de", dict(b_, soll="S2")))     # neu vertont -> verfaellt
            self.assertIsNone(F.hand_grenzen("w", "en", b_))
        finally:
            F.hand_pfad = alt


class TZiffern(unittest.TestCase):
    def test_ziffern(self):
        from pipeline import s503_vertonung_fish as F
        w = F._ziffern_als_woerter([{"w": "149", "a": 1.0, "b": 1.5}, {"w": "Pfund", "a": 1.6, "b": 2.0}], "de")
        self.assertEqual([x["w"] for x in w][-1], "Pfund")
        bt = [{"text": "one hundred and forty-nine."}]
        q, span = F.gehoert_im_clip(bt, [{"w": "149.", "a": 0.2, "b": 0.9}], "en")
        try:
            import num2words  # noqa: F401  (nur mit num2words gibt es Zahlwoerter > 100)
            self.assertEqual((q, span), (1.0, (0.2, 0.9)))
        except ImportError:
            pass
        w2 = F._ziffern_als_woerter([{"w": "130", "a": 0, "b": .4}, {"w": ".000", "a": .4, "b": .8}], "de")
        self.assertEqual(w2[0]["b"], .8)


class TEchoRahmen(unittest.TestCase):
    def test_echo(self):
        from pipeline import s503_vertonung_fish as F
        bt = [{"id": "a", "text": "Bitte erlauben Sie, dass ich mich vorstelle."},
              {"id": "b", "text": "Mein Name ist Cecily Cardew."}, {"id": "c", "text": "Cecily Cardew?"},
              {"id": "d", "text": "Was für ein sehr süßer Name!"}]
        ws = "Bitte erlauben Sie, dass ich mich vorstelle. Mein Name ist Cecily Cardew. Was für ein sehr süßer Name.".split()
        wh = [{"w": w, "a": i * 0.4, "b": i * 0.4 + 0.3} for i, w in enumerate(ws)]
        g, je, tr = F.schnitt_whisper(bt, wh)
        self.assertTrue(F.nicht_gehoert(je["c"]))                 # Echo fehlt -> Nachvertonung
        self.assertEqual(je["b"]["treffer"], 1.0)                 # Cecilys Satz vollstaendig

    def test_rahmen(self):
        from pipeline import s503_vertonung_fish as F
        self.assertEqual(F.rahmen_text([{"fig": "Gwendolen", "text": "[voicing x] Cecily Cardew?"}], "de"),
                         "Gwendolen fragt nach:\n\n")
        self.assertEqual(F.rahmen_text([{"fig": "Jack", "text": "Yes."}], "en"), "Jack says:\n\n")
        self.assertEqual(F.rahmen_text([{"fig": F.s430.ERZ, "text": "Er geht."}], "de"), "")


class TFuellung(unittest.TestCase):
    def test_fuellung(self):
        e = S.ERZ
        bts = [{"id": "a_00", "tid": "c002_1_dl", "seg": 0, "fig": "Cecily", "text": "[voicing Cecily] Mein Name ist Cecily Cardew.", "absatz": True},
               {"id": "b_00", "tid": "c002_2_dl", "seg": 0, "fig": "Gwendolen", "text": "Cecily Cardew?", "absatz": True},
               {"id": "c_00", "tid": "c002_3_dl", "seg": 0, "fig": "Gwendolen", "text": "Was für ein Name!", "absatz": True}]
        self.assertEqual(S.echo_fuellung(bts, "de"), 1)
        self.assertEqual([b["tid"] for b in bts], ["c002_1_dl", "c002_2_dl" + S.FUELL, "c002_2_dl", "c002_3_dl"])
        self.assertEqual((bts[1]["fig"], bts[1]["text"]), (e, "Gwendolen fragt nach:"))
        self.assertEqual(S.echo_fuellung(bts, "de"), 0)                     # nicht doppelt

    def test_schnitt_ohne_fuellclip(self):
        import os, tempfile, numpy as np
        from pipeline import s503_vertonung_fish as F
        d = tempfile.mkdtemp(); wav = os.path.join(d, "b.wav")
        F._schreiben(wav, np.full(F.SR * 3, 0.1, dtype=np.float32))
        b_ = {"ids": ["x"], "tids": ["t1", "t2" + S.FUELL, "t2"],
              "beitraege": [{"id": "1", "tid": "t1", "fig": "A", "text": "Hallo."},
                            {"id": "2", "tid": "t2" + S.FUELL, "fig": S.ERZ, "text": "B fragt nach:"},
                            {"id": "3", "tid": "t2", "fig": "B", "text": "Hallo?"}]}
        out, abd = F._schneiden("w", "de", b_, wav, [{"w": "x", "a": 0, "b": 1}] * 0, d, None)
        self.assertNotIn("t2" + S.FUELL, out)
        self.assertFalse(os.path.exists(os.path.join(d, "t2" + S.FUELL + ".wav")))
