"""Redetrennung 420 -> 430/503 -> 511 (13.12.2026): Einschuebe, Grenzvorschlag, Kanten, Wortpruefung, feste Abschnitte.
Testsaetze sind echte Saetze aus Monte Cristo, Thief of Bagdad und Christmas Carol.
cd tests; py -3.11 -m unittest test_redeabschnitte"""
import os
import sys
import unittest

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["READLAYER_KANTEN_FA"] = "aus"
from pipeline import abschnitt_pruefung as AP
from pipeline import kanten as K
from pipeline import redegrenzen as RG
from pipeline import redetrennung as R
from pipeline import s430_fish_regie as s430
from pipeline import s503_vertonung_fish as V
from pipeline import s511_vc_fish as VC

SR = V.SR
# Soll je Satz: {…} = Erzaehler, Rest = Rede
SAETZE = {
    "de": [
        "— Dantès,{ sagte der Reeder, sich zu dem jungen Mann umwendend,} kommt doch her.",
        "« Und nun, wenn Ihr an Bord kommen wollt, Monsieur Morrel,{ sagte Dantès, der die Ungeduld des Reeders sah,} hier kommt Euer Zahlmeister.",
        "— Ich glaube es,{ antwortete M. Morrel,} aber man beschuldigt ihn …",
        "— Nun, so wird man sie verletzen,{ sagte M. de Salvieux.}",
        "— Nein, danke, such nicht; ich brauche keinen,{ sagte der Greis und versuchte, seinen Sohn zurückzuhalten.}",
        "« Zwecklos...{ sagte der Greis,} es ist kein Wein mehr da.",
        "— Wie, sein Essen ablehnen?{ nahm der alte Dantès das Wort auf;} er hatte dich also zum Essen eingeladen?",
        "— Das will heißen,{ nahm Dantès mit einem Lächeln, das seine Unruhe schlecht verbarg, das Wort auf,} dass, wenn ich nicht Kapitän wäre …",
        "— Ah! meiner Treu, in jedem Fall,{ sagte Caderousse, der trank, während er sprach, und auf den der schwere Wein von La Malgue zu wirken begann,} in jedem Fall ist Fernand nicht der Einzige.",
        "— Ja, komm,{ sagte Danglars, entzückt, einen Gefährten für den Rückzug zu finden,} komm, und lassen wir sie.",
        "— Ja,{ sagte der Comte de Salvieux, alter Freund von M. de Saint-Méran und Kammerherr des Comte d'Artois,} ja, aber Sie wissen, dass die Heilige Allianz ihn vertreibt.",
        "— Seht,{ entgegnete der Abbé, der bemerkte, dass der Inspekteur eine Bewegung machte, um sich zurückzuziehen,} es ist nicht nötig, dass wir völlig allein sind.",
        "— Mein Herr,{ sagte er,} was Ihr von mir verlangt, ist unmöglich.",
        "— Oder er wird geträumt haben, dass er sie besaß,{ antwortete der Gefängnisdirektor,} und am nächsten Tag wird er wahnsinnig aufgewacht sein.",
        "— Ja,{ sagte Noirtier, indem er sich gleichgültig umblickte,} ja, wenn dieser Mann nicht gewarnt ist, aber er ist es; und,{ fügte er lächelnd hinzu,} er wird Gesicht und Kleidung wechseln.",
        "„Nun?{ riefen sie mit einer Stimme.}",
        "— Ja, aber, fügte ich hinzu … um Euch aus der Not zu ziehen.",
        "„Sie dachten an zwei Dinge, sagten Sie vorhin?",
        "„Schaffst du es?“{, flüsterte Vogel-des-Unheils.}",
        "„Mein Leben auf dieser Erde ist sehr kurz“{, erwiderte der Geist.}",
    ],
    "en": [
        "“Can you make it?”{ whispered Bird-of-Evil.}",
        "“Hai!{ laughed the Thief of Bagdad;} and the very next moment",
        "“Ah!”{ sighed the Indian, }“yes.”",
        "“He asked me, said nothing, and left.”",
    ],
    "fr": ["— Ah!{ dit Danglars,} vous voilà.", "— Oui,{ répondit Dantès, qui souriait,} je viens."],
    "es": ["—Hola {—dijo Juan—.} ¿Qué tal?"],
    "it": ["— Sì, {— disse il vecchio, }— andiamo."],
}


def soll(s):
    out, rede, t = [], True, ""
    for c in s:
        if c in "{}":
            if t:
                out.append((t, rede))
            t, rede = "", c == "}"
        else:
            t += c
    return out + ([(t, rede)] if t else [])


def ton(d, f=220.0):
    return (0.3 * np.sin(2 * np.pi * f * np.arange(int(d * SR)) / SR)).astype("float32")


def stille(d):
    return np.zeros(int(d * SR), "float32")


class TEinschub(unittest.TestCase):
    def test_saetze(self):
        for lg, L in SAETZE.items():
            for s in L:
                with self.subTest(lg=lg, satz=s):
                    text = s.replace("{", "").replace("}", "")
                    segs, _z, _p = R.trennen(text, lg, None, True, "dl")
                    self.assertEqual("".join(x["t"] for x in segs), text)
                    norm = lambda a: [("".join(t.split()), r) for t, r in a]
                    self.assertEqual(norm([(x["t"], x["rede"]) for x in segs]), norm(soll(s)))

    def test_unklar_markiert(self):
        _s, _z, p = R.trennen("»Nur Mut!« »Hoffnung!{0}".replace("{0}", " sagte, ohne recht zu wissen, was er sagte, der alte Dantès."),
                              "de", None, True, "dl")
        self.assertIn("grenze_unklar", p)

    def test_schliesser_fehlt_erzaehltext_im_lauf(self):
        e = [("a", {"type": "dl", "de": "„Komm, rief er, wir gehen!"}), ("b", {"type": "s", "de": "Und sie eilte zur Tür."}),
             ("c", {"type": "dl", "de": "„Gut.“"})]
        self.assertIn("grenze_unklar", R.kapitel(e, "de")["b"]["pruefen"])


class TGrenzen(unittest.TestCase):
    def test_zeichengenau(self):
        t = "— Ja,  sagte er, gut."
        s = RG.uebernehmen([["R", "— Ja,"], ["E", " sagte er,"], ["R", " gut."]], t)
        self.assertEqual("".join(x["t"] for x in s), t)
        self.assertEqual([x["rede"] for x in s], [True, False, True])
        self.assertIsNone(RG.uebernehmen([["R", "— Ja,"], ["E", " sprach er,"], ["R", " gut."]], t))
        self.assertIsNone(RG.uebernehmen([["R", "— Ja,"]], t))
        self.assertIsNone(RG.uebernehmen("quatsch", t))

    def test_vorschlag_und_ablage(self):
        t = {"a": "Davor.", "b": "Nur Mut, sagte der Alte."}
        z = {"b": {"seg": [{"t": t["b"], "rede": False}], "pruefen": ["grenze_unklar", "ohne_zeichen"]}}
        ab, n = {}, []

        def llm(p):
            n.append(p)
            return {"b": [["R", "Nur Mut,"], ["E", " sagte der Alte."]]}
        self.assertEqual(RG.anwenden(z, "de", t.get, ab), ["b"])
        self.assertEqual(RG.vorschlagen(["b"], z, ["a", "b"], t.get, "German", "de", llm, ab), (1, 1))
        self.assertEqual(RG.anwenden(z, "de", t.get, ab), [])
        self.assertEqual([x["rede"] for x in z["b"]["seg"]], [True, False])
        self.assertIn("grenze_unklar", z["b"]["pruefen"])                    # bleibt auf pruefen

    def test_feste_abschnitte(self):
        t = "„Ja“, sagte er,  „gut.“"
        seg = RG.abschnitte("c001_00001_dl", [{"t": "„Ja“", "s": "A"}, {"t": ", sagte er,  ", "s": "Erzaehler"},
                                              {"t": "„gut.“", "s": "A"}], t)
        self.assertEqual([x["id"] for x in seg], [f"c001_00001_dl_{k:02d}" for k in range(3)])
        self.assertEqual([t[x["c"][0]:x["c"][1]] for x in seg], ["„Ja“", ", sagte er,", "„gut.“"])
        data = {"content": {"c001_00001_dl": {"type": "dl", "de": t}}}
        bts, _ = s430.beitraege_bauen(data, "de", lambda tid: seg, {"A": {}})
        self.assertEqual([(b["id"], b["c"]) for b in bts], [(x["id"], x["c"]) for x in seg])


class TKanten(unittest.TestCase):
    BT = [{"id": "x_00", "tid": "x", "fig": "Scrooge", "text": "“Half past!”"},
          {"id": "x_01", "tid": "x", "fig": "Erzaehler", "text": "said Scrooge."}]

    def test_wortende_zu_frueh(self):
        # Wort klingt bis 0.60, Whisper meldet Ende 0.30 = Anfang des naechsten Worts; Pause 0.60-1.10
        x = np.concatenate([ton(0.6), stille(0.5), ton(0.9, 300)])
        rms, thr = V._klang_rms(x)
        g = V._grenze(x, 0.1, 0.1, "Sicherheit.", True, rms, thr, SR, V._pegel(x))
        self.assertAlmostEqual(g, 0.85, delta=0.03)

    def test_satz_in_abschnitte(self):
        x = np.concatenate([ton(1.0), stille(0.4), ton(0.8, 300), stille(0.3), ton(0.9), stille(0.2)])
        z = [(0.0, 0.4), (0.5, 1.0), (1.4, 1.8), (1.8, 2.2), (2.5, 2.9), (2.95, 3.4)]
        alt, K.ausrichten = K.ausrichten, lambda x_, sr, w: z
        try:
            a, b, k, weg = K.satz_schneiden(x, SR, self.BT, "Scrooge says:", [])
        finally:
            K.ausrichten = alt
        sp = K.spannen(self.BT, a, b, k)
        self.assertEqual(weg, "fa")
        self.assertGreater(a, 1.0)                                            # Rahmen weg
        self.assertAlmostEqual(k[0], 2.35, delta=0.03)                        # Mitte der Pause
        self.assertIsNone(K.spannen_fehler(sp, b - a))
        self.assertAlmostEqual(sum(s["b"] - s["a"] for s in sp), b - a, delta=0.01)

    def test_rahmen_oder_worte_nicht_gesprochen(self):
        """Christmas Carol 13.12.2026: Fish laesst den Rahmen oder Teile des Satzes weg; MMS_FA verteilt die Woerter dann falsch."""
        x = np.concatenate([ton(1.0), stille(0.4), ton(0.8, 300), stille(0.3)])
        ohne = [(0.0, 0.4, .9), (0.5, 1.0, .9), (1.4, 1.7, .8), (1.8, 2.2, .8)]
        alt, K.ausrichten = K.ausrichten, lambda x_, sr, w: ohne if len(w) == 4 else \
            [(0.0, 0.1, .1), (0.1, 0.4, .1), (0.4, 0.6, .2), (0.6, 1.0, .2)] + ohne[2:]
        try:
            a, b, k, _w = K.satz_schneiden(x, SR, self.BT, "Scrooge says:", [])
            self.assertEqual(a, 0.0)                                          # nichts als Rahmen abgeschnitten
            self.assertAlmostEqual(k[0], 1.2, delta=0.03)
            lang = np.concatenate([x, ton(1.0)])                              # Satz ein zweites Mal gesprochen
            self.assertIsNone(K.satz_schneiden(lang, SR, self.BT, "Scrooge says:", []))
            ohne[2:] = [(1.4, 1.7, .2), (1.8, 2.2, .3)]                       # "said Scrooge" fehlt in der Aufnahme
            self.assertIsNone(K.satz_schneiden(x, SR, self.BT, "Scrooge says:", []))
        finally:
            K.ausrichten = alt

    def test_lachen(self):
        bt = [dict(self.BT[0], text="»Ha, ha!«"), dict(self.BT[1], text="lachte Scrooges Neffe.")]
        x = np.concatenate([ton(0.6), stille(0.6), ton(1.1, 300), stille(0.3)])
        alt, K.ausrichten = K.ausrichten, lambda x_, sr, w: [(1.0, 1.1, 0.0), (1.1, 1.2, 0.0), (1.2, 1.5, .9), (1.6, 1.9, .5), (2.0, 2.3, .8)]
        try:
            _a, _b, k, _w = K.satz_schneiden(x, SR, bt, "", [])
            self.assertAlmostEqual(k[0], 0.9, delta=0.05)
            self.assertIsNone(K.satz_schneiden(np.concatenate([stille(1.2), x[int(1.2 * SR):]]), SR, bt, "", []))   # kein Lachen da
        finally:
            K.ausrichten = alt

    def test_ohne_brauchbare_zeiten_nicht_trennen(self):
        w = [{"w": "Scrooge", "a": 0.0, "b": 0.4}, {"w": "says", "a": 0.5, "b": 1.0}, {"w": "Half", "a": 1.6, "b": 2.08},
             {"w": "past", "a": 2.08, "b": 2.08}, {"w": "said", "a": 2.08, "b": 2.08}, {"w": "Scrooge", "a": 2.08, "b": 2.08}]
        self.assertIsNone(K.satz_schneiden(ton(3.4), SR, self.BT, "Scrooge says:", w))

    def test_zu_kurz(self):
        bt = [{"text": "“Bed-curtains!”"}]                                    # Christmas Carol EN c004_00248: 0.65 s
        self.assertTrue(K.zu_kurz(bt, 0.65))
        self.assertFalse(K.zu_kurz(bt, 1.41))

    def test_spannen_fehler(self):
        doppelt = [{"id": "a", "a": 0.0, "b": 2.0}, {"id": "b", "a": 0.0, "b": 2.0}]
        self.assertTrue(K.spannen_fehler(doppelt, 2.0))
        self.assertTrue(K.spannen_fehler([{"id": "a", "a": 0.0, "b": 1.0}], 2.0))
        self.assertIsNone(K.spannen_fehler([{"id": "a", "a": 0.0, "b": 1.0}, {"id": "b", "a": 1.0, "b": 2.0}], 2.0))

    def test_fa_verschiebt_nur_in_pause(self):
        x = np.concatenate([ton(1.0), stille(0.3), ton(0.5, 300), stille(0.4), ton(1.0)])
        bt = [{"id": "a", "tid": "t", "fig": "A", "text": "eins zwei drei"}, {"id": "b", "tid": "t", "fig": "Erzaehler", "text": "vier funf"}]
        w = [{"w": a, "a": t, "b": t + 0.3} for a, t in (("eins", 0.0), ("zwei", 0.5), ("drei", 0.8), ("vier", 2.2), ("funf", 2.6))]
        je = {"a": {"b": 1.0, "treffer": 1.0}, "b": {"a": 2.2, "treffer": 1.0}}
        alt = K.ausrichten, K.verfuegbar
        K.verfuegbar = lambda: True
        K.ausrichten = lambda x_, sr, l: [(0.0, 0.3), (0.5, 0.8), (1.3, 1.8), (2.2, 2.5), (2.6, 2.9)]
        try:
            g, bef = K.pruefen(bt, w, x, SR, [1.15], je, V._pegel(x))          # "drei" liegt hinter der Kante
            self.assertEqual(bef, {"a": "verschoben"})
            self.assertAlmostEqual(g[0], 2.0, delta=0.03)
            K.ausrichten = lambda x_, sr, l: [(0.0, 0.1), (0.1, 0.2), (0.2, 0.5), (0.6, 0.7), (0.7, 0.9)]
            g, bef = K.pruefen(bt, w, x, SR, [1.15], je, V._pegel(x))          # dort keine Pause -> bleibt, unsicher
            self.assertEqual((g, bef), ([1.15], {"a": "unsicher"}))
        finally:
            K.ausrichten, K.verfuegbar = alt


class TReparatur(unittest.TestCase):
    def test_nur_defekte_nachvertonte(self):
        sp = [{"id": "a", "a": 0.0, "b": 2.0}, {"id": "b", "a": 0.0, "b": 2.0}]

        class M(dict):
            def speichern(self):
                pass
        m = M({"de/x": {"q": "nachvertont", "spannen": sp, "dauer": 2.0}, "de/y": {"q": "neu", "spannen": sp, "dauer": 2.0},
               "de/z": {"q": "nachvertont", "spannen": sp, "dauer": 2.0}})
        bt = [dict(b, tid=t) for t in "xyz" for b in TKanten.BT]
        p = {"bloecke": [{"tids": list("xyz"), "beitraege": bt}]}
        ruf, alt, alt_b = [], V._rep_wiederherstellen, V._aus_block
        V._aus_block = lambda w, lg, b_, t, adir, m_: False
        V._rep_wiederherstellen = lambda w, lg, t, adir, m_, teil: ruf.append((t, len(teil))) or t == "x"
        try:
            self.assertEqual(V.abschnitte_reparieren("w", "de", p, m, "d"), ({"z": "abschnitte"}, 1))
            self.assertEqual(ruf, [("x", 2), ("z", 2)])
            ruf.clear()
            V.abschnitte_reparieren("w", "de", p, m, "d", {"x"})
            self.assertEqual(ruf, [("x", 2)])
        finally:
            V._rep_wiederherstellen, V._aus_block = alt, alt_b


class T511(unittest.TestCase):
    RG_ = {"dauer_min": 0.7, "dauer_max": 1.5, "ueberblend_ms": 12, "lautheit": False, "naht_db": 99}

    def test_doppelter_satz_faellt_auf(self):
        x = ton(2.0)
        sp = [{"id": "a", "fig": "A", "a": 0.0, "b": 2.0}, {"id": "b", "fig": "Erzaehler", "a": 0.0, "b": 2.0}]
        self.assertEqual(VC.montage(x, sp, {"a": ton(2.0, 300)}, {}, self.RG_)[1], "gesamtdauer")

    def test_abschnitt_ohne_ton(self):
        """Christmas Carol DE c004_00503_s: Figurenabschnitt nur aus Schlusszeichen."""
        self.assertFalse(VC.hat_ton({"a": 1.33, "b": 1.33}))
        self.assertTrue(VC.hat_ton({"a": 0.0, "b": 0.4}))

    def test_wortpruefung(self):
        gut = [("a", "“Half past!”", "Half past."), ("b", "said Scrooge.", "said Scrooge")]
        self.assertIsNone(AP.urteil(gut, "en")["grund"])
        u = AP.urteil([("a", "“Half past!”", "Half past said"), ("b", "said Scrooge.", "Scrooge")], "en")
        self.assertEqual((u["grund"], u["seite"]), ("wort_seite", [("said", "b", "a")]))
        u = AP.urteil([("a", "“Half past!”", "Half past said Scrooge"), ("b", "said Scrooge.", "Half past said Scrooge")], "en")
        self.assertIsNotNone(u["grund"])
        u = AP.urteil([("a", "“Come in here at once!”", ""), ("b", "said Scrooge.", "said Scrooge")], "en")
        self.assertEqual(u["grund"], "wort_fehlt")


class TWortpruefungFehlalarm(unittest.TestCase):
    """Gehoertes aus Christmas Carol, 13.12.2026 (Whisper small)."""

    def test_schreibweise_ist_kein_fehler(self):
        for lg, t in (("de", [("a", "„Heute nacht!“", "Heute Nacht!"), ("b", "rief Scrooge.", "Riefsgrutsch.")]),
                      ("de", [("a", "„Nun, es ist unmöglich“", "Nun, es ist unmöglich."), ("b", ", sagte Scrooge,", "sagt es Krutsch.")]),
                      ("en", [("a", '"Half-past!"', "Half past."), ("b", "said Scrooge.", "set Scrooge.")]),
                      ("en", [("a", '"Bed-curtains!"', "bed curtains")]),
                      ("en", [("a", '"Thank\'ee,"', "Thank you."), ("b", "said Scrooge.", "said Scrooge.")])):
            self.assertIsNone(AP.urteil(t, lg)["grund"], t)

    def test_echte_fehler_bleiben(self):
        for lg, t in (("de", [("a", "sagte der Geist,", "Zackt!"), ("b", "„nichtsdestoweniger.“", "Nichts desto weniger.")]),
                      ("de", [("a", "»Ha, ha!«", "Neffe."), ("b", "lachte Scrooges Neffe.", "Haha, lachte Scrooge-Sneffe.")]),
                      ("en", [("a", '"Half-past!"', ""), ("b", "said Scrooge.", "set Scrooge.")])):
            self.assertIsNotNone(AP.urteil(t, lg)["grund"], t)


class TKosten(unittest.TestCase):
    def test_teillauf_zaehlt_nur_neue(self):
        from unittest import mock
        sp = [{"id": "x", "fig": "Erzaehler", "a": 0, "b": 1}, {"id": "y", "fig": "Fred", "a": 1, "b": 2}]
        sel = {t: {"spannen": sp} for t in ("a", "b", "c")}
        with mock.patch.object(AP, "pfad", return_value="gibt/es/nicht.json"):
            self.assertEqual(AP.anzahl_offen("w", "de", sel, {"Fred"}, ["a"]), 6)
            self.assertEqual(AP.anzahl_offen("w", "de", sel, {"Fred"}, ["a"], True), 2)


class T710(unittest.TestCase):
    def test_echte_zeiten(self):
        from pipeline import s710_cloud_export as X
        D = X.Daten.__new__(X.Daten)
        D.werk, D.m520 = "w", {}
        D.d400 = {"content": {"a": {"type": "dl", "de": "„Ja!“ sagte er sehr langsam."}}}
        D.d420 = {"sprachen": {"de": {"figuren": [{"figur": "Hassan el-Toork", "name": "Hassan", "id": "h"}]}},
                  "saetze": {"a": {"de": {"seg": [{"t": "„Ja!“", "s": "Hassan el-Toork", "f": "h"},
                                                  {"t": " sagte er sehr langsam.", "s": "Erzaehler"}]}}}}
        D.d530 = {("de", "hoerspiel"): {"a": [{"i": 0, "t0": 0.1, "t1": 1.9}, {"i": 1, "t0": 2.1, "t1": 2.4},
                                              {"i": 2, "t0": 2.4, "t1": 2.6}, {"i": 3, "t0": 2.6, "t1": 3.0},
                                              {"i": 4, "t0": 3.0, "t1": 3.9}]}}
        D.manifest520 = lambda lg: {"hoerspiel/a": {"dauer": 4.0}}
        s = D.hoerspiel_segmente("de", ["a"])["a"]
        self.assertEqual([x["s"] for x in s], ["Hassan", None])
        self.assertAlmostEqual(s[0]["e"], 0.5, delta=0.02)                    # 2.0 von 4.0 s, nach Zeichen waeren es 0,18
        self.assertEqual((s[0]["a"], s[1]["e"]), (0.0, 1.0))


if __name__ == "__main__":
    unittest.main()
