"""Stage 120 Modernisierung.  py -3.11 -m unittest tests.test_s120"""
import contextlib, io, json, os, re, sys, tempfile, textwrap, unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from config import config
from pipeline import status as S
from pipeline import s120_modernisierung as M

REG = {"standard": "CK", "nutzer": {"CK": {"rolle": "admin"}}, "mandanten": {}}
SATZ = ("Mr. Holloway walked slowly along the old road toward Dunmore, thinking of the letter that "
        "Margaret had sent him from London in the spring. ")


def roh(contents=True, extra=""):
    t = "The Project Gutenberg eBook of Test\n\n*** START OF THE PROJECT GUTENBERG EBOOK TEST ***\n\nTEST\n\n"
    if contents:
        t += "CONTENTS\n\n CHAPTER I.  The Road\n\n CHAPTER II.  The Letter\n\n\n\n"
    for n in ("I", "II"):
        t += f"CHAPTER {n}.\n\n" + "\n\n".join(textwrap.fill(SATZ * 2 + f"Part {i}.", 70)
                                               for i in range(4)) + "\n\n"
    t += extra + "*** END OF THE PROJECT GUTENBERG EBOOK TEST ***\nlicense text\n"
    return t


class T(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        r = self.tmp.name
        self.dir = os.path.join(r, "werk")
        os.makedirs(os.path.join(self.dir, "work"))
        self.alt = (config.book_dir, config.work_dir, config.RUN_MODE, M._call_model, config.author_of)
        config.book_dir = lambda b: self.dir
        config.work_dir = lambda b: os.path.join(self.dir, "work")
        config.author_of = lambda b: "x"
        config.RUN_MODE = "live"
        self.aufrufe = 0
        self.wandel = lambda n, s: s.replace("slowly", "slow")
        self.weglassen = set()

        def fake(prompt, modell=None, temperatur=None):
            self.aufrufe += 1
            aus = []
            for m in re.finditer(r"^\[(\d+)\] (.*)$", prompt, re.M):
                n = int(m.group(1))
                if n in self.weglassen:
                    continue
                aus.append(f"[{n}] {self.wandel(n, m.group(2))}")
            return "\n".join(aus)
        M._call_model = fake
        reg = os.path.join(r, "rollen.json")
        with open(reg, "w") as f:
            json.dump(REG, f)
        os.environ["READLAYER_ROLLEN"] = reg
        os.environ.pop("READLAYER_NUTZER", None)

    def tearDown(self):
        config.book_dir, config.work_dir, config.RUN_MODE, M._call_model, config.author_of = self.alt
        os.environ.pop("READLAYER_ROLLEN", None)
        self.tmp.cleanup()

    def werk(self, text=None, **kw):
        with open(os.path.join(self.dir, "raw.txt"), "w", encoding="utf-8") as f:   # wie die Pipeline liest
            f.write(roh() if text is None else text)
        b = {"book_slug": "w", "quelle": "gutenberg", "quellsprache": "en", "fassung": "modernisiert",
             "mandant": "somnio", "titel_original": "Test",
             "rechte": {"art": "gemeinfrei", "bearbeitung": True}}
        b.update(kw)
        with open(os.path.join(self.dir, "book.json"), "w") as f:
            json.dump(b, f)

    def lauf(self, **kw):
        with contextlib.redirect_stdout(io.StringIO()):
            return M.run("w", **kw)

    def kap(self, n, orig=False):
        p = os.path.join(self.dir, "work", "modernized", f"chapter-{n}{'.original' if orig else ''}.json")
        with open(p, encoding="utf-8") as f:
            return json.load(f)

    def gate(self):
        return S.laden("w")["stages"]["120"]

    def test_auto_und_resume(self):
        self.werk()
        self.assertEqual(self.lauf(), "auto")
        k = self.kap(1)
        self.assertIn("slow along", k["paragraphs"][0])
        self.assertNotIn("slowly", k["paragraphs"][0])
        self.assertTrue(k["quelle_hash"])
        self.assertIn("slowly", self.kap(1, orig=True)["paragraphs"][0])
        raw = open(os.path.join(self.dir, "raw_modernized.txt")).read()
        self.assertEqual(raw.count("###CHAPTER###"), 2)
        self.assertEqual(len(self.gate()["metriken"]["stichprobe"]), 5)
        n = self.aufrufe
        self.assertEqual(self.lauf(), "auto")
        self.assertEqual(self.aufrufe, n)

    def test_luecke_nachgefordert(self):
        self.werk()
        erst = {"n": 0}
        orig = M._call_model

        def einmal(prompt, modell=None, temperatur=None):
            erst["n"] += 1
            self.weglassen = {1} if erst["n"] == 1 else set()
            return orig(prompt, modell, temperatur)
        M._call_model = einmal
        self.assertEqual(self.lauf(), "auto")
        self.assertEqual(self.kap(1)["fehlend"], [])

    def test_luecke_bleibt_stopp(self):
        self.werk()
        self.weglassen = {2}
        self.assertEqual(self.lauf(), "stopp")
        self.assertEqual(self.kap(1)["fehlend"], [2])
        self.weglassen = set()
        self.assertEqual(self.lauf(), "auto")          # Resume fordert nur die Luecke nach
        self.assertEqual(self.kap(1)["fehlend"], [])

    def test_ohne_inhaltsverzeichnis_mensch_vor_llm(self):
        self.werk(roh(contents=False))
        self.assertEqual(self.lauf(), "mensch")
        self.assertEqual(self.aufrufe, 0)
        self.assertFalse(os.path.exists(os.path.join(self.dir, "raw_modernized.txt")))
        self.assertEqual(self.lauf(kapitel_ok=True), "mensch")     # 28.11.2026: Bestaetigen startet kein LLM
        self.assertEqual(self.aufrufe, 0)
        self.assertEqual(self.lauf(), "auto")                      # Modernisierung eigens gestartet
        self.assertEqual(self.lauf(), "auto")

    def test_laenge_mensch(self):
        self.werk()
        self.wandel = lambda n, s: s + " " + s
        self.assertEqual(self.lauf(), "mensch")

    def test_eigennamen_mensch(self):
        self.werk()
        self.wandel = lambda n, s: s.replace("Margaret", "she").replace("Dunmore", "town").replace("London", "town")
        self.assertEqual(self.lauf(), "mensch")

    def test_lizenzrest_stopp(self):
        self.werk(roh().replace("CHAPTER II.\n\n", "CHAPTER II.\n\nThis eBook is from Project Gutenberg and "
                                "may be copied freely under the terms of the license. " * 2 + "\n\n"))
        self.assertEqual(self.lauf(), "stopp")
        self.assertEqual(self.gate()["gate"]["ruecksprung"], "100")

    def test_original_ohne_llm(self):
        self.werk(fassung="original")
        self.assertEqual(self.lauf(), "auto")
        self.assertEqual(self.aufrufe, 0)
        self.assertIn("slowly", self.kap(1)["paragraphs"][0])
        self.assertEqual(self.kap(1)["fassung"], "original")

    def test_epub_original_bleibt(self):
        self.werk(quelle="user_epub", mandant="user:x",
                  rechte={"art": "eigene", "bearbeitung": True})
        d = os.path.join(self.dir, "work", "modernized")
        os.makedirs(d)
        for i in (1, 2):
            with open(os.path.join(d, f"chapter-{i}.json"), "w") as f:
                json.dump({"title": f"Chapter {i}", "paragraphs": [SATZ * 2] * 3}, f)
        with open(os.path.join(self.dir, "work", "ingest_bericht.json"), "w") as f:
            json.dump({"kapitel": [{"nr": 1, "titel": "Chapter 1"}, {"nr": 2, "titel": "Chapter 2"}]}, f)
        self.assertEqual(self.lauf(), "auto")
        self.assertIn("slow along", self.kap(2)["paragraphs"][0])
        self.assertIn("slowly", self.kap(2, orig=True)["paragraphs"][0])
        self.assertEqual(self.lauf(), "auto")          # Original wird aus .original.json gelesen

    def test_altbestand_abweichend_mensch(self):
        self.werk()
        d = os.path.join(self.dir, "work", "modernized")
        os.makedirs(d)
        for i in (1, 2, 3):
            with open(os.path.join(d, f"chapter-{i}.json"), "w") as f:
                json.dump({"title": "Alt", "paragraphs": ["alt"]}, f)
        self.assertEqual(self.lauf(), "mensch")
        self.assertEqual(self.aufrufe, 0)
        self.assertEqual(self.kap(1)["title"], "Alt")
        self.assertEqual(self.lauf(force=True), "auto")
        self.assertFalse(os.path.exists(os.path.join(d, "chapter-3.json")))

    def test_altbestand_uebernommen(self):
        self.werk()
        self.assertEqual(self.lauf(), "auto")
        d = os.path.join(self.dir, "work", "modernized")
        for i in (1, 2):                                  # alter Stand: ohne quelle_hash
            k = self.kap(i)
            k["paragraphs"][3] = self.kap(i, orig=True)["paragraphs"][3]   # still eingesetztes Original
            with open(os.path.join(d, f"chapter-{i}.json"), "w") as f:
                json.dump({"title": k["title"], "paragraphs": k["paragraphs"]}, f)
        n = self.aufrufe
        self.assertEqual(self.lauf(), "auto")
        self.assertEqual(self.aufrufe - n, 2)            # nur die zwei unveraenderten Absaetze
        self.assertEqual(self.gate()["metriken"]["altbestand_uebernommen"], 2)
        self.assertEqual(self.kap(1)["param"], M.ALT_PARAM)

    def test_monitor_120(self):
        from cockpit import werk_api as W
        self.werk()
        d = W._m120_daten("w")
        self.assertEqual(len(d["kapitel"]), 2)
        self.assertFalse(d["kapitel"][0]["vorhanden"])
        self.lauf()
        d = W._m120_daten("w")
        self.assertTrue(d["kapitel"][0]["vorhanden"] and d["kapitel"][0]["aktuell"])
        self.assertEqual(d["param"]["staerke"], "sanft")
        t = W.monitor_teil("w", "120", {"k": "1"})
        self.assertIn("slowly", t["paare"][0]["original"])
        self.assertIn("slow along", t["paare"][0]["neu"])
        self.assertIn("fehler", W.monitor_teil("w", "120", {"k": "9"}))
        a = W._m120_argv("w", {"kapitel_ok": True, "kapitel": [2], "absatz": ["1:2"],
                               "absatz_text": {"1:3": "Neu\n text"}, "staerke": "mittel"}, "CK")
        self.assertEqual(a[6:], ["--kapitel-ok", "--staerke=mittel", "--kapitel=2", "--absatz=1:2",
                                 "--absatz-text=1:3=Neu text"])
        with self.assertRaises(ValueError):
            W._m120_argv("w", {"absatz": ["x"]}, "CK")

    def test_absatz_manuell(self):
        self.werk()
        self.lauf()
        self.assertEqual(self.lauf(absatz_text=["1:2=Margaret walked to Dunmore and London, as told." * 3]), "mensch")
        self.assertEqual(self.kap(1)["manuell"], [1])
        self.assertTrue(self.kap(1)["paragraphs"][1].startswith("Margaret walked"))

    # ---- Kapitelansicht (28.11.2026)
    @staticmethod
    def roh_zweizeilig():
        """Wie War of the Worlds: Teil-Ueberschriften, Verzeichnis einzeilig, im Text 'I.' + Titel getrennt."""
        t = "The Project Gutenberg eBook of Test\n\n*** START OF THE PROJECT GUTENBERG EBOOK TEST ***\n\nTEST\n\n"
        t += ("CONTENTS\n\n BOOK ONE.—THE ROAD\n\n I. THE ROAD NORTH.\n\n II. THE LETTER.\n\n"
              " BOOK TWO.—THE CITY\n\n I. UNDER FOOT.\n\n\n\n\n\n")
        t += "BOOK ONE\n\nTHE ROAD\n\n"
        for n, titel in (("I.", "THE ROAD NORTH."), ("II.", "THE LETTER.")):
            t += f"{n}\n\n{titel}\n\n" + "\n\n".join(textwrap.fill(SATZ * 2 + f"Part {i}.", 70) for i in range(3)) + "\n\n"
        t += "BOOK TWO\n\nTHE CITY\n\nI.\n\nUNDER FOOT.\n\n"
        t += "“REMARKABLE STORY FROM DUNMORE,”\n\n" + textwrap.fill(SATZ * 3, 70) + "\n\n"
        t += "\n\n".join(textwrap.fill(SATZ * 2 + f"Part {i}.", 70) for i in range(3)) + "\n\n"
        return t + "*** END OF THE PROJECT GUTENBERG EBOOK TEST ***\nlicense text\n"

    def werk_zweizeilig(self):
        self.werk(fassung="original")
        with open(os.path.join(self.dir, "raw.txt"), "w", encoding="utf-8") as f:
            f.write(self.roh_zweizeilig())

    def test_kapitel_zweizeilige_ueberschriften(self):
        self.werk_zweizeilig()
        tk = M.text_kapitel("w")
        self.assertEqual([t for t, _p in tk["kap"]], ["I. the Road North.", "Ii. the Letter.", "I. Under Foot."])
        self.assertEqual(len(tk["gruppen"]), 2)                         # BOOK ONE / BOOK TWO = Teil-Ueberschriften
        self.assertEqual(len(tk["ref"]), 3)
        self.assertTrue(M.ist_gruppe("BOOK ONE.—THE ROAD") and M.ist_gruppe("PART II") and not M.ist_gruppe("I. THE ROAD"))
        pos = M.positionen(tk["bloecke"], tk["kap"])
        self.assertEqual(M.kap_aus_positionen(tk["bloecke"], pos), tk["kap"])      # Positionen <-> Kapitel
        self.assertEqual(tk["bloecke"][pos[1]["kopf"]], "II.")
        self.assertEqual(self.lauf(), "auto")                            # 3 = 3, alle Titel getroffen

    def test_kapitel_von_hand(self):
        self.werk_zweizeilig()
        tk = M.text_kapitel("w")
        pos = M.positionen(tk["bloecke"], tk["kap"])
        i = next(j for j, x in enumerate(tk["bloecke"]) if x.startswith("“REMARKABLE"))
        neu = [dict(c) for c in pos]                                    # falsches Kapitel einfuegen (wie WotW)
        neu.append({"titel": "Remarkable", "kopf": i + 1, "ab": i + 1, "bis": neu[2]["bis"]})
        neu[2]["bis"] = i
        with self.assertRaises(ValueError):
            M.kap_aus_positionen(tk["bloecke"], [neu[1], neu[0]])        # Reihenfolge falsch
        self.assertEqual(self.lauf(kapitel_hand={"kapitel": neu, "gruppen": tk["gruppen"]}, grund="Test"), "auto")
        tk2 = M.text_kapitel("w")
        self.assertEqual(tk2["herkunft"], "raw.txt (von Hand)")
        self.assertEqual(len(tk2["kap"]), 4)
        self.assertTrue(M.kapitel_bestaetigt("w", tk2["kap"]))           # von Hand = bestaetigt
        self.assertEqual([p["aktion"] for p in S.laden("w")["protokoll"] if p.get("aktion", "").startswith("kapitel")],
                         ["kapitel"])
        with open(os.path.join(self.dir, "raw.txt"), "w", encoding="utf-8") as f:   # Text geaendert -> Hand verworfen
            f.write(self.roh_zweizeilig().replace("Part 0.", "Part zero."))
        tk3 = M.text_kapitel("w")
        self.assertTrue(tk3["hand_veraltet"])
        self.assertEqual(tk3["herkunft"], "raw.txt")
        self.lauf()
        self.assertIn("passen nicht mehr", " ".join(self.gate().get("hinweise") or []))
        self.lauf(kapitel_auto=True)
        self.assertIsNone(M.kapitel_hand_lesen("w"))

    def test_nur_kapitel_aktion_ohne_llm(self):
        self.werk()                                                     # modernisiert, noch nichts erzeugt
        self.assertEqual(self.lauf(kapitel_ok=True), "mensch")         # bestaetigen startet keine Modernisierung
        self.assertEqual(self.aufrufe, 0)
        self.assertIn("Modernisierung starten", " ".join(self.gate()["gate"]["gruende"]))
        self.assertEqual(self.lauf(), "auto")                           # eigener Lauf modernisiert
        self.assertGreater(self.aufrufe, 0)
        n = self.aufrufe
        self.assertEqual(self.lauf(kapitel_ok=True), "auto")           # alles da -> normal weiter, kein LLM
        self.assertEqual(self.aufrufe, n)

    def test_titel_umbenennen_ohne_neumodernisierung(self):
        """Befund CK 28.11.2026: 21 Titel 'Ii.' -> 'II.' umbenannt -> galten als nicht modernisiert (Kosten)."""
        self.werk()
        self.assertEqual(self.lauf(), "auto")
        n, alt_text = self.aufrufe, self.kap(1)["paragraphs"]
        tk = M.text_kapitel("w")
        pos = M.positionen(tk["bloecke"], tk["kap"])
        pos[0]["titel"] = "CHAPTER I. The Road (neu)"
        self.assertEqual(self.lauf(kapitel_hand={"kapitel": pos}, grund="Titel"), "auto")   # kein Halt "starten"
        self.assertEqual(self.aufrufe, n)                                # kein LLM-Aufruf
        self.assertEqual(self.kap(1)["title"], "CHAPTER I. The Road (neu)")
        self.assertEqual(self.kap(1)["paragraphs"], alt_text)            # modernisierter Text bleibt
        with open(os.path.join(self.dir, "raw_modernized.txt"), encoding="utf-8") as f:
            self.assertIn("The Road (neu)", f.read())
        from cockpit import werk_api as W
        self.assertTrue(all(k["aktuell"] for k in W._m120_daten("w")["kapitel"]))

    def test_kapitel_hand_nur_text_quelle(self):
        self.werk(quelle="user_epub", mandant="user:x")
        with self.assertRaises(ValueError):
            self.lauf(kapitel_auto=True)

    def test_monitor_zuordnung(self):
        from cockpit import werk_api as W
        self.werk_zweizeilig()
        d = W._m120_daten("w")
        st = d["struktur"]
        self.assertEqual((st["n_ref"], st["n_kap"], st["passt"]), (3, 3, True))
        self.assertEqual([z["art"] for z in st["zeilen"]], ["gruppe", "paar", "paar", "gruppe", "paar"])
        self.assertTrue(d["kapitel_gate_ok"])
        pos = [dict(c) for c in st["positionen"]]
        pos[0]["bis"] = pos[1]["bis"]                                     # Kapitel II "vergessen"
        del pos[1]
        v = W._m120_teil("w", {"art": "vorschau", "pos": json.dumps(pos)})
        self.assertEqual((v["n_kap"], v["fehlt"], v["passt"]), (2, 1, False))
        self.assertEqual([z["art"] for z in v["zeilen"]][1:3], ["paar", "fehlt"])
        b = W._m120_teil("w", {"art": "bloecke", "suche": "under foot"})
        self.assertTrue(any(x["text"] == "UNDER FOOT." for x in b["bloecke"]))
        a = W._m120_argv("w", {"kapitel_hand": {"kapitel": st["positionen"], "grund": "g"}}, "CK")
        self.assertTrue(any(x.startswith("--kapitel-datei=") for x in a))
        self.assertIn("--kapitel-auto", W._m120_argv("w", {"kapitel_auto": True}, "CK"))

    def test_vergleich_segmente(self):
        from cockpit import werk_api as W
        faelle = [("He shew'd me the connexion to-day, and very kindly.", "He showed me the connection today, and kindly."),
                  ("Thou art here.", "You are here."), ("a b c", "a b c d"), ("old word here", "here"),
                  ("Same text.", "Same text."), ("  Leerraum  am Rand ", "Leerraum am Rand")]
        for alt, neu in faelle:
            sg = W._m120_segmente(alt, neu)
            self.assertEqual("".join(x[0] for x in sg), neu)          # zusammengesetzt = modernisierter Text
        sg = W._m120_segmente(faelle[0][0], faelle[0][1])
        self.assertIn(["showed", "shew'd"], sg)
        self.assertIn(["kindly.", "very kindly."], sg)                  # Loeschung haengt am Nachbarwort
        self.assertIn(["connection today,", "connexion to-day,"], sg)   # nur Leerraum dazwischen -> eine Passage
        self.assertTrue(all(x[1] is None for x in W._m120_segmente("Same text.", "Same text.")))

    def test_text_editor(self):
        """Monitor 120 Text-Editor (28.11.2026): Absatz-Datei + Grund -> manuell, Sicherung, Protokoll, Signatur."""
        from cockpit import werk_api as W
        self.werk()
        self.lauf()
        sig = S.laden("w")["stages"]["120"]["signatur"]
        with self.assertRaises(ValueError):                     # Grund ist Pflicht
            W._m120_argv("w", {"editor": {"texte": {"1:2": "x"}}}, "CK")
        with self.assertRaises(ValueError):                     # leerer Absatz
            W._m120_argv("w", {"editor": {"grund": "g", "texte": {"1:2": " "}}}, "CK")
        neu = "Margaret walked to Dunmore and London in the spring, as she had told him. " * 3
        a = W._m120_argv("w", {"editor": {"grund": "Tippfehler", "texte": {"1:2": neu + "\n"}}}, "CK")
        pf = next(x for x in a if x.startswith("--absatz-datei=")).split("=", 1)[1]
        self.assertEqual(json.load(open(pf, encoding="utf-8")), {"1:2": neu.strip()})
        self.assertIn("--grund=Tippfehler", a)
        with contextlib.redirect_stdout(io.StringIO()):
            M.main(["w", "--wer", "CK"] + a[6:])
        self.assertEqual(self.kap(1)["manuell"], [1])
        rm = open(os.path.join(self.dir, "raw_modernized.txt"), encoding="utf-8").read()
        self.assertIn(neu.strip(), rm)
        sd = os.path.join(self.dir, "work", "sicherung")
        self.assertEqual(len([f for f in os.listdir(sd) if f.startswith("120_raw_modernized_")]), 1)
        d = S.laden("w")
        p = [x for x in d["protokoll"] if x.get("aktion") == "text"]
        self.assertEqual((p[-1]["wer"], p[-1]["grund"], p[-1]["stage"]), ("CK", "Tippfehler", "120"))
        st = d["stages"]["120"]
        self.assertIn("text_manuell_hash", st["metriken"])
        self.assertNotEqual(st["signatur"], sig)                # Folgestages ab 190 veraltet
        sig2 = st["signatur"]
        self.lauf()                                             # Neulauf ohne Aenderung: Text + Signatur bleiben
        self.assertEqual(open(os.path.join(self.dir, "raw_modernized.txt"), encoding="utf-8").read(), rm)
        self.assertEqual(S.laden("w")["stages"]["120"]["signatur"], sig2)

    def test_text_editor_ohne_120_vermerk(self):
        """raw_modernized.txt von 150 geschrieben (kein quelle_hash), Inhalt == Kapitelstand -> Editor speichert."""
        self.werk()
        self.lauf()
        os.remove(os.path.join(self.dir, "work", "120_kapitel.json"))
        self.lauf(kapitel_ok=True)                               # Vermerk wird uebernommen, nicht 'fremd'
        neu = "Margaret walked to Dunmore and London in the spring, as she had told him. " * 3
        self.lauf(absatz_text=["1:2=" + neu.strip()], grund="Test")
        with open(os.path.join(self.dir, "raw_modernized.txt"), encoding="utf-8") as f:
            self.assertIn(neu.strip(), f.read())
        os.remove(os.path.join(self.dir, "work", "120_kapitel.json"))
        with open(os.path.join(self.dir, "raw_modernized.txt"), "a", encoding="utf-8") as f:
            f.write("ROSALIND.\n")                               # wirklich fremd geaendert -> bleibt geschuetzt
        self.assertEqual(self.lauf(kapitel_ok=True), "mensch")

    def test_text_editor_fremd_schon_eingesetzt(self):
        """Editor speichert den Endtext: Uebertragung steht schon im Absatz -> nicht 'nicht einsetzbar'."""
        z = {"id": "z1", "entscheidung": "uebertragen", "uebertragung": ["Know thyself."], "kapitel": 1,
             "stellen": [{"absatz": 0, "text": "Gnothi seauton."}]}
        neu, fehlt = M.fremd_mod.anwenden([("K", ["He said: Know thyself. Then he left."])], {"zitate": [z]})
        self.assertEqual((fehlt, neu[0][1][0]), ([], "He said: Know thyself. Then he left."))
        _n, fehlt = M.fremd_mod.anwenden([("K", ["He said nothing."])], {"zitate": [z]})
        self.assertEqual(fehlt, ["z1"])

    def test_text_editor_original_bleibt(self):
        self.werk(fassung="original")
        self.lauf()
        self.lauf(absatz_text=["1:2=Handtext im Original."], grund="Korrektur")
        self.assertEqual(self.kap(1)["paragraphs"][1], "Handtext im Original.")
        self.lauf()
        self.assertEqual(self.kap(1)["paragraphs"][1], "Handtext im Original.")
        self.assertEqual(self.kap(1)["manuell"], [1])

    def test_fremd_geaenderte_quelle_bleibt(self):
        self.werk()
        self.lauf()
        p = os.path.join(self.dir, "raw_modernized.txt")
        with open(p, "a") as f:
            f.write("ROSALIND.\n")                       # z. B. drama_vorbereiten
        self.assertEqual(self.lauf(), "mensch")
        self.assertTrue(open(p).read().endswith("ROSALIND.\n"))
        self.assertEqual(self.lauf(force=True), "auto")
        self.assertFalse(open(p).read().endswith("ROSALIND.\n"))

    # ---- Modernisierungsstufe je Werk (28.11.2026): Prompt, Sperre bei Wechsel, Probe, Monitor
    def test_fremde_quelle_zwei_wege(self):
        """12.12.2026: behalten = freigeben (haelt bei unveraenderten Texten), neu = --quelle neu (ohne LLM, mit Sicherung)."""
        from pipeline import status as St
        self.werk()
        self.lauf()
        p = os.path.join(self.dir, "raw_modernized.txt")
        neu = open(p, encoding="utf-8").read()
        with open(p, "a", encoding="utf-8") as f:
            f.write("Fremder Satz.\n")
        fremd = open(p, encoding="utf-8").read()
        self.assertEqual(self.lauf(), "mensch")
        St.entscheiden("w", "120", "frei", "CK", "Fassung stimmt")
        self.assertEqual(self.lauf(), "auto")                                     # fragt nicht noch einmal
        self.assertEqual(open(p, encoding="utf-8").read(), fremd)
        with open(p, "a", encoding="utf-8") as f:
            f.write("Noch einer.\n")
        self.assertEqual(self.lauf(), "mensch")                                   # Text geaendert -> neue Frage
        with self.assertRaises(ValueError):
            self.lauf(quelle="neu")
        self.assertEqual(self.lauf(quelle="neu", grund="120 gilt"), "auto")
        self.assertEqual(open(p, encoding="utf-8").read(), neu)
        self.assertEqual(len(os.listdir(os.path.join(self.dir, "work", "sicherung"))), 1)

    def test_prompt_je_stufe(self):
        for lg in ("en", "de", "fr"):
            ps = {st: M._sys({"staerke": st, "sprache": lg}) for st in ("sanft", "mittel", "progressiv")}
            self.assertEqual(len(set(ps.values())), 3, lg)
        self.assertIn("contemporary novel", M._sys({"staerke": "progressiv"}))
        self.assertEqual(M._param("progressiv", None, None, None)["prompt_v"], 5)
        self.assertEqual(M._param("sanft", None, None, None)["prompt_v"], M.PROMPT_V)
        self.assertIn("Redewendung", M._sys({"staerke": "progressiv", "sprache": "de"}))
        self.assertIn("Sprechweise", M._sys({"staerke": "progressiv", "sprache": "de"}))
        self.assertEqual(M._sys({"staerke": "sanft"}), M.SYS["sanft"])      # bisheriger Prompt unveraendert

    def test_stufe_aus_book_json_wirkt_auf_prompt(self):
        prompts = []
        alt = M._call_model
        def merk(prompt, modell=None, temperatur=None):
            prompts.append(prompt)
            return alt(prompt, modell, temperatur)
        M._call_model = merk
        self.werk(modernisierung_stufe="progressiv")
        self.assertEqual(self.lauf(), "auto")
        self.assertEqual(self.kap(1)["param"]["staerke"], "progressiv")
        self.assertTrue(prompts and all(p.startswith(M.SYS["progressiv"]) for p in prompts))

    def test_wechsel_sperrt_ohne_llm_und_force_erzeugt_neu(self):
        self.werk()
        self.assertEqual(self.lauf(), "auto")
        n = self.aufrufe
        self.werk(modernisierung_stufe="progressiv")
        self.assertEqual(self.lauf(), "mensch")
        self.assertEqual(self.aufrufe, n)                                   # kein LLM-Aufruf
        self.assertEqual(self.kap(1)["param"]["staerke"], "sanft")          # nichts geschrieben
        g = self.gate()
        self.assertIn("geaendert (sanft -> progressiv)", " ".join(g["gate"]["gruende"]))
        from cockpit import werk_api as W
        d = W._m120_daten("w")
        self.assertEqual((d["stufe"]["aktuell"], d["stufe"]["veraltet"]), ("progressiv", 2))
        self.assertEqual(d["stufe"]["veraltet_von"], ["sanft"])
        self.assertEqual(d["stufe"]["stufen"], ["original", "sanft", "mittel", "progressiv"])
        self.assertEqual(self.lauf(force=True), "auto")
        self.assertGreater(self.aufrufe, n)
        self.assertEqual(self.kap(2)["param"]["staerke"], "progressiv")
        self.assertEqual(W._m120_daten("w")["stufe"]["veraltet"], 0)

    def test_modell_aus_book_json_und_wechsel(self):
        self.werk()
        self.assertEqual(self.lauf(), "auto")
        n = self.aufrufe
        self.werk(modernisierung_modell="gemini-3.8-flash")
        self.assertEqual(M.stufe_veraltet("w", 2, "sanft", "gemini-3.8-flash"), {1: "sanft · deepseek-flash",
                                                                               2: "sanft · deepseek-flash"})
        self.assertEqual(M.stufe_veraltet("w", 2, "sanft"), {})      # ohne Modellvergleich wie bisher
        self.assertEqual(self.lauf(), "mensch")
        self.assertEqual(self.aufrufe, n)
        self.assertIn("sanft · gemini-3.8-flash", " ".join(self.gate()["gate"]["gruende"]))
        from cockpit import werk_api as W
        d = W._m120_daten("w")
        self.assertEqual((d["stufe"]["modell"], d["stufe"]["veraltet"]), ("gemini-3.8-flash", 2))
        self.assertIn("gemini-3.8-flash", d["stufe"]["modelle"])
        self.assertFalse(d["stufe"]["eu"])
        self.assertEqual(self.lauf(force=True), "auto")
        self.assertEqual(self.kap(1)["param"]["modell"], "gemini-3.8-flash")
        self.assertGreater(M._kosten(100000, "gemini-3.8-flash"), M._kosten(100000))
        a = W._m120_argv("w", {"probe": 1, "probe_modell": "gemini-3.8-flash"}, "CK")
        self.assertEqual(a[6:], ["--probe=1", "--modell=gemini-3.8-flash"])

    def test_probe_ohne_kapitel_und_gate(self):
        self.werk()
        self.assertEqual(self.lauf(probe=1), "mensch")
        self.assertFalse(os.path.exists(os.path.join(self.dir, "work", "modernized", "chapter-1.json")))
        self.assertFalse(os.path.exists(os.path.join(self.dir, "raw_modernized.txt")))
        self.assertNotIn("120", S.laden("w")["stages"])
        pr = M.probe_lesen("w")
        self.assertEqual(pr["k"], 1)
        self.assertEqual(sorted(pr["stufen"]), ["mittel", "progressiv", "sanft"])
        self.assertIn("slow along", pr["stufen"]["progressiv"]["paragraphs"][0])
        n = self.aufrufe
        self.assertEqual(self.lauf(probe=1, probe_stufen=["progressiv"]), "mensch")
        self.assertEqual(self.aufrufe, n)                                   # wiederverwendet
        with self.assertRaises(ValueError):
            self.lauf(probe=9)
        from cockpit import werk_api as W
        d = W._m120_daten("w")
        self.assertEqual(d["stufe"]["probe"]["k"], 1)
        a = W._m120_argv("w", {"probe": 2, "probe_stufen": ["sanft", "progressiv"], "force": True}, "CK")
        self.assertEqual(a[6:], ["--probe=2", "--probe-stufe=sanft", "--probe-stufe=progressiv"])
        with self.assertRaises(ValueError):
            W._m120_argv("w", {"probe": 1, "probe_stufen": ["stark"]}, "CK")


class Referenz(unittest.TestCase):
    """Kapitel entlang des Inhaltsverzeichnisses (the-art-of-war, 04.11.2026)."""
    ABS = textwrap.fill(SATZ * 2, 70)

    def text(self):
        t = ("CONTENTS\n\nINTRODUCTION\nSun Wu and his Book\nThe Commentators\nChapter I. Laying plans\n"
             "Chapter II Manoeuvring\n\n\n\n")
        t += "INTRODUCTION\n\nSun Wu and his Book\n\n" + self.ABS + "\n\nThe Commentators\n\n" + self.ABS
        t += "\n\nChapter I. LAYING PLANS\n\n" + self.ABS + "\n\nChapter II. MANOEUVERING\n\n" + self.ABS + "\n"
        return t

    def test_sammelueberschrift_und_schreibvariante(self):
        from pipeline import kapiteltext as E
        t = self.text()
        ref = M.inhaltsverzeichnis(t)
        self.assertEqual(len(ref), 5)
        kap, gl = M.kapitel_nach_referenz(E._rewrap(t), ref)
        self.assertEqual(gl, ["INTRODUCTION"])
        self.assertEqual(len(kap), 4)
        self.assertTrue(kap[0][0].lower().startswith("sun wu"))
        self.assertTrue(all(p for _t, p in kap))


class Vorspann(unittest.TestCase):
    """Front-Matter-Stripper: nur Titelblock weg, kurze Erzaehlsaetze bleiben (Yellow Wallpaper)."""
    def test_kurzer_erster_absatz_bleibt(self):
        from pipeline import kapiteltext as E
        P = ["The Yellow Wallpaper", "By Charlotte Perkins Gilman", "It is very rare.", "x" * 300]
        self.assertEqual(E.strip_leading_front_matter(P, "The Yellow Wallpaper", "C")[0], "It is very rare.")

    def test_vermerke_und_einzelnes_by(self):
        from pipeline import kapiteltext as E
        P = ["The Cask", "by", "Edgar Allan Poe", "Translated by Nobody", "I had put up with it."]
        self.assertEqual(E.strip_leading_front_matter(P, "The Cask", "Edgar Allan Poe"), ["I had put up with it."])

    def test_ohne_bestaetigung_nichts(self):
        from pipeline import kapiteltext as E
        P = ["Some Heading", "Real text."]
        self.assertEqual(E.strip_leading_front_matter(P, "Other", "X"), P)

if __name__ == "__main__":
    unittest.main()
