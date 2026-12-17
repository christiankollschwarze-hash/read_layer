"""READ LAYER - Sprechtext-Regeln (Stage 400; Text/EPUB/App bleiben unveraendert).

Funktion:  Lesetext -> Sprechtext je Sprache (en, de, es, fr, it) plus Abbildung Sprechtext-Span -> Lesetext-Span
           (fuer 530: FA auf dem Sprechtext, Rueckabbildung auf den Lesetext).
Genutzt:   pipeline/s400_regie.py (schreibt production.sprechtext/abbildung), bis zum Umbau 500 auch
           tools/tts_paket.py, tools/teaser_paket.py, tools/overlay_gemini.py, s500_vertonung_gemini.py.

Standard-Regeln (Reihenfolge):
  1 Kursiv-/Fett-Marken _..._ / *...* weg (alle Sprachen)
  2 Ueberschrift (typ h): roemische Nummer am Anfang ("IX. Titel", "XIV", "IV: Titel", "XIV Titel") -> Zahlwort
  3 Schluesselwort + roemisch ("Chapter IV", "CHAPTER IV", "Book/Part/Act/Scene II", "Kapitel IV", "World War II")
    -> Zahlwort (Grundzahl), auch im Fliesstext
  4 Herrschernamen nur mit Namen davor: "Henry VIII" -> "Henry the Eighth" / "Heinrich der Achte" / "Enrique Octavo" /
    "Louis Quatorze"; Pronomen "I" bleibt ("Then I went"). Englisch "I" zaehlt nur nach Herrschername oder -titel
    als Nummer ("Charles I.", "King Zog I,"), sonst ist es das Pronomen ("Not I!", "Only I'll")
  5 DE: Datumsspanne, Datum, Uhrzeit, "ca.", Ordinalzahl vor Zeit-/Zaehlwort ("19. Jahrhunderts")
  6 Jahresspanne "1860-1935" -> "1860 bis/to/a/à/a 1935"
  8 Roemisch (REGELN_V 5, 23.11.2026): Ueberschrift auch nach Trenner ("Sun Tzu: IV. Titel", "Teil 2 – IV");
    Ordnungszahl vor Zeit-/Zaehlwort ("XIX. Jahrhundert" -> "neunzehnten Jahrhundert", fr "XIXe siècle");
    DE-Herrscher gebeugt nach Praeposition/Artikel ("unter Ludwig XIV." -> "unter Ludwig dem Vierzehnten",
    "Zeit Ludwigs XIV." -> "Ludwigs des Vierzehnten")
  7 Abkuerzungen (REGELN_V 4, 22.11.2026; vor Regel 3): Tabelle config/abk_sprech_<lg>.json + book.json abk_sprech
    ("p. 12" -> "page twelve", "pp. 12–14" -> "pages twelve to fourteen", "S. 12 ff." -> "Seite zwölf folgende",
    "ch. IV" -> "chapter four"); mehrdeutige (f., p., ed.) nur mit Bedingung, sonst Befund abk_offen (Gate 400)
Erweiterte Regeln (Stage 400: 1x automatisch bei Sprechtext-Fehler):
  Symbole %, &, § -> Wort; Ordinalzahlen en (1st, 19th); Uhrzeit h:mm; Tausendertrenner; Dezimalzahlen;
  Jahreszahlen 1100-2099 (Jahresform); uebrige Ziffern -> Grundzahl. Zahlwoerter ueber num2words
  (py -3.11 -m pip install num2words); fehlt es, bleiben Ziffern stehen (Gate 400 -> Mensch).
"""
import json
import os
import re

try:
    from num2words import num2words as _n2w
except Exception:                                   # pragma: no cover
    _n2w = None

REGELN_V = 7                                        # 4: Abkuerzungen sprechen (22.11.2026); 5: Roemisch (23.11.2026);
                                                    # 6: "I" nach Namen nur bei Herrschern (14.12.2026);
                                                    # 7: "I" nach Schluesselwort nur als Nummer (17.12.2026)
SPRACHEN = ("en", "de", "es", "fr", "it")

# ============================================================ Zahlwoerter
_W = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100, "D": 500, "M": 1000}
_DE = "null eins zwei drei vier fünf sechs sieben acht neun zehn elf zwölf dreizehn vierzehn fünfzehn sechzehn siebzehn achtzehn neunzehn".split()
_DE10 = {2: "zwanzig", 3: "dreißig", 4: "vierzig", 5: "fünfzig", 6: "sechzig", 7: "siebzig", 8: "achtzig", 9: "neunzig"}
_EN = "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split()
_EN10 = {2: "twenty", 3: "thirty", 4: "forty", 5: "fifty", 6: "sixty", 7: "seventy", 8: "eighty", 9: "ninety"}
_EN_ORD = {1: "first", 2: "second", 3: "third", 5: "fifth", 8: "eighth", 9: "ninth", 12: "twelfth"}
_ROEM_GUELTIG = re.compile(r"^M{0,3}(CM|CD|D?C{0,3})(XC|XL|L?X{0,3})(IX|IV|V?I{0,3})$")
_ROEM_TOKEN = re.compile(r"(?<![\w])([IVXLCDM]+)(?![\w])")


def ist_roemisch(s):
    return bool(s) and bool(_ROEM_GUELTIG.match(s))


def roemisch_zu_int(s):
    n, vor = 0, 0
    for c in reversed(s):
        v = _W[c]
        n += -v if v < vor else v
        vor = max(vor, v)
    return n


def zahlwort(n, lg="de"):
    """Grundzahl als Wort; de/en bis 100 eingebaut, sonst num2words (None, wenn nicht moeglich)."""
    if lg in ("de", "en") and 0 <= n <= 100:
        if n == 100:
            return "hundert" if lg == "de" else "one hundred"
        if n < 20:
            return (_DE if lg == "de" else _EN)[n]
        z, e = divmod(n, 10)
        if lg == "de":
            return _DE10[z] if not e else ("ein" if e == 1 else _DE[e]) + "und" + _DE10[z]
        return _EN10[z] + ("" if not e else "-" + _EN[e])
    return _n2w_sicher(n, lg)


def _n2w_sicher(n, lg, to="cardinal"):
    if _n2w is None or lg not in SPRACHEN:
        return None
    try:
        return _n2w(n, lang=lg, to=to)
    except Exception:
        return None


def ordinalwort(n, lg="de"):
    """Ordnungszahl (Grundform: eighth / achte / octavo / huitième / ottavo)."""
    w = _n2w_sicher(n, lg, "ordinal")
    if w:
        return w
    if lg == "de" and 0 < n < 100:
        return ordinal_de(n, "der")
    if lg == "en" and 0 < n < 20:
        b = _EN_ORD.get(n) or _EN[n] + "th"
        return b.replace("tt", "t") if n == 8 else b
    return None


def _gross(w):
    return w[:1].upper() + w[1:] if w else w


# ============================================================ Spur mit Abbildung
class _Spur:
    """Text mit Herkunft je Zeichen (Lesetext-Span) ueber mehrere Ersetzungsdurchgaenge."""

    def __init__(self, text):
        self.l = text
        self.t = text
        self.h = [(i, i + 1, None) for i in range(len(text))]
        self.blk = 0

    def sub(self, rx, fn):
        out, herk, pos = [], [], 0
        for m in rx.finditer(self.t):
            r = fn(m)
            if r is None:
                continue
            ers = [(m.start(), m.end(), r)] if isinstance(r, str) else sorted(r)
            for a, b, txt in ers:
                if a < pos or (txt == self.t[a:b]):
                    continue
                out.append(self.t[pos:a])
                herk.extend(self.h[pos:a])
                if b > a:
                    os_, oe = min(x[0] for x in self.h[a:b]), max(x[1] for x in self.h[a:b])
                    self.blk += 1
                    out.append(txt)
                    herk.extend([(os_, oe, self.blk)] * len(txt))
                pos = b
        if not out:
            return self
        out.append(self.t[pos:])
        herk.extend(self.h[pos:])
        self.t, self.h = "".join(out), herk
        return self

    def abbildung(self):
        """[[s0, s1, l0, l1], ...] fuer ersetzte Bloecke und Loeschungen (s0 == s1); Rest 1:1 fortlaufend."""
        out, erw, i, n = [], 0, 0, len(self.t)
        while i < n:
            os_, oe, blk = self.h[i]
            if blk is None:
                if os_ > erw:
                    out.append([i, i, erw, os_])
                erw = max(erw, oe)
                i += 1
                continue
            j = i
            while j < n and self.h[j][2] == blk:
                j += 1
            if os_ > erw:
                out.append([i, i, erw, os_])
            out.append([i, j, os_, oe])
            erw = max(erw, oe)
            i = j
        if erw < len(self.l):
            out.append([n, n, erw, len(self.l)])
        return out


def herkunft(abb, n_sprech):
    """Je Sprechtext-Zeichen (l0, l1) im Lesetext, aus der Abbildung rekonstruiert."""
    out, erw, pos = [], 0, 0
    for a, b, c, d in sorted(abb, key=lambda x: (x[0], x[1])):
        while pos < a:
            out.append((erw, erw + 1))
            erw += 1
            pos += 1
        if a == b:
            erw = d
            continue
        out.extend([(c, d)] * (b - a))
        erw = max(erw, d)
        pos = b
    while pos < n_sprech:
        out.append((erw, erw + 1))
        erw += 1
        pos += 1
    return out


def lesespan(abb, s0, s1, n_sprech=None):
    """Sprechtext-Span [s0, s1) -> Lesetext-Span (l0, l1)."""
    h = herkunft(abb, n_sprech if n_sprech is not None else max([s1] + [x[1] for x in abb]))
    teil = h[s0:s1] or h[max(0, s0 - 1):s0]
    if not teil:
        return (0, 0)
    return (min(x[0] for x in teil), max(x[1] for x in teil))


# ============================================================ Standard-Regeln
_KURSIV = re.compile(r"(?<![\w])[_*]+|[_*]+(?![\w])")


def _r_kursiv(sp, lg, typ):
    return sp.sub(_KURSIV, lambda m: "")


_KOPF = re.compile(r"(?:^\s*|[:–—]\s*)([IVXLCDM]+)(?![\w])")      # Anfang oder nach ":"/"–"/"—"


_ALLEIN = re.compile(r"^\s*([IVXLCDMivxlcdm]+)\s*[.:]?\s*$")


def _r_roem_allein(sp, lg, typ):
    """Zeile nur aus roemischer Zahl, auch gemischte Schreibung ("Vii", "xi") – Kapitelnummern (26.11.2026)."""
    if typ not in ("h", "s"):
        return sp

    def f(m):
        roh = m.group(1)
        tok = roh.upper()
        if roh != tok and set(tok) - set("IVX"):
            return None                                 # "Mix", "Dix", "Ci": Woerter, keine Ziffern
        if not ist_roemisch(tok) or (typ != "h" and tok == "I"):
            return None
        n = roemisch_zu_int(tok)
        w = zahlwort(n, lg) if 0 < n <= 3999 else None
        return [(m.start(1), m.end(1), _gross(w))] if w else None
    return sp.sub(_ALLEIN, f)


def _r_ueberschrift(sp, lg, typ):
    if typ != "h":
        return sp

    def f(m):
        tok = m.group(1)
        rest = sp.t[m.end():]
        if not ist_roemisch(tok) or (len(tok) == 1 and tok not in "IVX"):
            return None                                 # "L.", "C.", "M." am Anfang = Initiale
        ok = (rest.strip() == "" or rest[:1] in ".:" or rest.lstrip()[:1] in "-–—"
              or (len(tok) >= 2 and rest[:1].isspace()))
        n = roemisch_zu_int(tok)
        w = zahlwort(n, lg) if ok and 0 < n <= 3999 else None
        return [(m.start(1), m.end(1), _gross(w))] if w else None
    return sp.sub(_KOPF, f)


_SCHLUESSEL = {
    "en": "Chapter|Chap\\.|Ch\\.|Book|Part|Act|Scene|Volume|Vol\\.|Canto|Section|Stave|Letter|Article|Psalm|World War",
    "de": "Kapitel|Kap\\.|Bd\\.|Buch|Teil|Akt|Aufzug|Szene|Auftritt|Band|Gesang|Abschnitt|Brief|Artikel|Psalm",
    "es": "Capítulo|Libro|Parte|Acto|Escena|Tomo|Canto|Carta|Artículo",
    "fr": "Chapitre|Livre|Partie|Acte|Scène|Tome|Chant|Lettre|Article",
    "it": "Capitolo|Libro|Parte|Atto|Scena|Volume|Canto|Lettera|Articolo",
}
_SCHL_RX = re.compile(r"(?<![\w])(?i:(" + "|".join(_SCHLUESSEL.values()) + r"))(\s+)([IVXLCDM]+)(?![\w])")


# Nach "I" ein Hilfs- oder Modalverb -> Pronomen ("Book I will", "Psalm I am"); geschlossene Wortklasse, keine Namen.
_PRONOMEN_I = re.compile(r"['’]\w|\s+(?:am|was|were|have|had|has|will|would|shall|should|can|could|cannot|must|may|"
                         r"might|do|did|dare|need|ought)\b")


def _ist_nummer_i(sp, m):
    """'Schluesselwort I' (17.12.2026): kleines ausgeschriebenes Schluesselwort -> Pronomen ("for my part I have",
    "in this letter I said"); gross oder abgekuerzt ("Chapter I", "vol. I, p. 5") -> Nummer, ausser Kurzform oder
    Hilfsverb folgt ("Chapter I'm", "Book I will")."""
    kw = m.group(1)
    if kw.lower() == "world war":
        return True
    if not kw[:1].isupper() and not kw.endswith("."):
        return False
    return not _PRONOMEN_I.match(sp.t, m.end(3))


def _r_schluessel(sp, lg, typ):
    def f(m):
        tok = m.group(3)
        if not ist_roemisch(tok) or (tok == "I" and not _ist_nummer_i(sp, m)):
            return None
        w = zahlwort(roemisch_zu_int(tok), lg)
        if not w:
            return None
        if m.group(1).isupper() and len(m.group(1)) > 1:
            w = w.upper()
        elif lg == "en":
            w = "-".join(_gross(x) for x in w.split("-"))
        return [(m.start(3), m.end(3), w)]
    return sp.sub(_SCHL_RX, f)


_HERR = re.compile(r"(?<![\w])([A-ZÄÖÜÉÈÀÂÎÔÛÇÑ][\w'’-]{1,})(\s+)([IVXLCDM]+)(?![\w])")
_KEIN_NAME = {x.lower() for x in (
    "The A An And But Or So Then When If As Yes No Oh Now What Where Why How There Here Said Thought Because Until "
    "While Before After Perhaps Maybe Well Still Yet Though Although Since Once Unless Whether Did Do Does Was Were "
    "Am Is Are Had Have Has Could Would Should Must May Might Shall Will Can Let Than That This These Those Who Whom "
    "Which Whose Sir Madam Mr Mrs Miss Dr Lord Lady King Queen Pope Saint St Der Die Das Den Dem Des Ein Eine Und Aber "
    "Dann Als Wenn Ob El La Los Las Le Les Il Lo Gli Un Une Una Uno Y Et E Pero Mais Ma "
    "In Im Aus Von Vom See Siehe Vgl Cf Compare From To Of On At By With Nach Bei Zu Zur Zum").split()}


# Englisch: "I" ist fast immer das Pronomen. Eine Ausschlussliste kann nicht vollstaendig sein ("Not I!", "Only I'll",
# "Quoth I,"), deshalb gilt "I" nur nach einem dieser Namen oder nach "<Titel> <Name>" als Herrschernummer (14.12.2026).
_HERRSCHER_EN = set("""
    charles james george elizabeth mary anne william henry edward richard john robert malcolm duncan kenneth
    louis philippe philip francis françois francois henri jean napoleon
    frederick friedrich wilhelm franz karl heinrich joseph leopold maximilian ferdinand rudolf rudolph otto conrad
    lothair sigismund albert ernest augustus
    nicholas nicolas alexander paul peter catherine ivan michael boris
    gustavus christian valdemar olaf haakon canute casimir ladislaus sigismond stanislaus wenceslaus bela
    alfonso alphonso alphonse sancho pedro juan joanna isabella carlos felipe emmanuel emanuel umberto humbert ercole
    cosimo baldwin
    leo gregory pius clement innocent boniface urban benedict sixtus julius adrian celestine sylvester silvester
    stephen eugenius paschal callixtus honorius
    justinian justin theodosius constantine constantius valentinian alexius andronicus manuel basil
    selim seleem suleiman solyman murad amurath mehmed mahomet mohammed mahmud ahmed achmet mustafa osman othman bayezid
    bajazet kaïkhosru kaïkobad hayton hethum hetum
    ptolemy antiochus seleucus darius xerxes artaxerxes cambyses cyrus chosroes khosrow sapor shapur
    rameses ramses seti thutmose thothmes amenhotep psammetichus cleopatra berenice
    kamehameha
""".split())
_HERRSCHER_TITEL_EN = re.compile(r"(?<![\w])(?:King|Queen|Emperor|Empress|Pope|Tsar|Tsarina|Czar|Czarina|Kaiser|Sultan|"
                                 r"Shah|Pharaoh|Mikado)\s+(?:[A-Z][\w’'-]+\s+)?$", re.I)
_KURZFORM_I = re.compile(r"['’](?!s(?![\w]))\w")                # "I'm", "I’ll", "I'd", "I've" – aber "Charles I's"


def _ist_erster_en(s, m):
    """Englisch: 'Name I' mit Satzzeichen danach -> Herrschernummer (True) oder Pronomen (False)."""
    if _KURZFORM_I.match(s, m.end()):
        return False
    name = m.group(1).lower().strip("'’")
    return name in _ZAEHL or name.split("-")[-1] in _HERRSCHER_EN or bool(_HERRSCHER_TITEL_EN.search(s[:m.start(1)]))


_ZAEHL = {"klasse", "stufe", "grad", "typ", "tafel", "abbildung", "abb", "nr", "nummer", "seite", "zimmer", "raum",
          "class", "grade", "type", "plate", "figure", "fig", "no", "number", "page", "room", "level", "form", "year"}
_DAT = {"unter", "mit", "von", "vom", "bei", "beim", "nach", "zu", "zum", "aus", "seit", "gegenüber", "dem", "einem",
        "vor", "hinter", "neben", "zwischen", "in", "im", "an", "am", "auf", "über", "ab", "samt", "nebst"}
_AKK = {"für", "gegen", "ohne", "um", "durch", "den", "einen", "wider"}
_GEN = {"des", "eines", "während", "wegen", "trotz", "statt", "anstatt", "infolge", "seitens", "anlässlich"}
_TITEL_DE = {"könig", "königs", "kaiser", "kaisers", "papst", "papstes", "zar", "zaren", "herzog", "herzogs", "graf",
             "grafen", "fürst", "fürsten", "prinz", "prinzen", "sankt", "kurfürst", "kurfürsten", "landgraf", "markgraf"}


def _kasus_de(vor, name):
    """Artikel fuer 'Name + roemische Zahl' aus dem Wort davor (Titel werden uebersprungen)."""
    if name[-1:] in "'’":                               # "Franz’ I. Niederlage" (Genitiv-Apostroph)
        return "des"
    k = re.search(r"([A-ZÄÖÜ][\w'’-]+)\s+([IVXLCDM]+)\.?\s*,?\s+(?:und|oder|sowie)\s+$", vor)
    if k and ist_roemisch(k.group(2)):                  # "unter Ludwig XIV. und Heinrich VIII." -> gleicher Fall
        return _kasus_de(vor[:k.start()], k.group(1))
    w = re.findall(r"[\wÄÖÜäöüß]+", vor)[-4:]
    titel = False
    while w and w[-1].lower() in _TITEL_DE:
        w.pop()
        titel = True
    letztes = w[-1] if w else ""
    if letztes.lower() in _DAT:
        return "dem"
    if letztes.lower() in _AKK:
        return "den"
    if letztes.lower() in _GEN:
        return "des"
    # "die Zeit Ludwigs XIV." (Substantiv davor, Name mit Genitiv-s)
    if not titel and name.endswith("s") and letztes[:1].isupper() and letztes.lower() not in _KEIN_NAME:
        return "des"
    return "der"


def _r_herrscher(sp, lg, typ):
    def f(m):
        name, tok = m.group(1), m.group(3)
        if name.lower().strip("'’") in _KEIN_NAME or not ist_roemisch(tok):
            return None
        if tok == "I":
            nach = sp.t[m.end():m.end() + 1]
            if nach and nach not in ".,;:!?)»”\"'’":
                return None
            if lg == "en" and not _ist_erster_en(sp.t, m):
                return None
        if len(tok) == 1 and re.match(r"\.,", sp.t[m.end():]):
            return None                                 # Initiale: "Arnim, Hans V., ..."
        n = roemisch_zu_int(tok)
        if not 0 < n <= 50:
            return None
        if name.lower().rstrip(".") in _ZAEHL:          # "Klasse IV" -> "Klasse vier" (kein Herrscher)
            w = zahlwort(n, lg)
            return [(m.start(3), m.end(3), w)] if w else None
        if lg == "fr":
            w = "Premier" if n == 1 else _gross(zahlwort(n, "fr") or "")
        else:
            o = ordinalwort(n, lg)
            if not o:
                return None
            w = {"en": "the " + _gross(o)}.get(lg, _gross(o))
            if lg == "de":
                art = _kasus_de(sp.t[:m.start(1)], name)
                w = art + " " + _gross(o if art == "der" else ordinal_de(n, art))
        if not w:
            return None
        ende = m.end(3)
        if lg == "de" and (re.match(r"\.\s+[a-zäöüß]", sp.t[ende:]) or (w.startswith("des ") and sp.t[ende:ende + 1] == ".")):
            ende += 1                                   # "Heinrich VIII. war" -> "Heinrich der Achte war"
        return [(m.start(3), ende, w)]
    return sp.sub(_HERR, f)


# --- DE-Regeln (19./22.10.2026)
_ORD_NOMEN = (r"Jahrhundert|Jahrtausend|Jahrzehnt|Januar|Februar|März|April|Mai|Juni|Juli|August|September|Oktober|"
              r"November|Dezember|Geburtstag|Lebensjahr|Kapitel|Akt|Szene|Auflage|Band|Mal|Stock|Stockwerk|Platz|Tag|Woche|Monat")
_ORD = re.compile(r"(?:(\w+)\s+)?\b(\d{1,2})\.\s+(?=(?:" + _ORD_NOMEN + r")\w*\b)")
_ORD_SONDER = {1: "erst", 3: "dritt", 7: "siebt", 8: "acht"}
_ORD_STARK = {"der", "die", "das", "ins", "aufs", "fürs", "durchs", "ans"}
_DAT_SPANNE = re.compile(r"\b(\d{1,2})\.\s*[–-]\s*(\d{1,2})\.\s+(?=(?:" + _ORD_NOMEN + r")\w*\b)")
_DATUM = re.compile(r"\b(\d{1,2})\.(\d{1,2})\.(\d{4})\b")
_UHR = re.compile(r"\b(\d{1,2}):(\d{2})\s*Uhr\b")
_CA = re.compile(r"\bca\.")


def ordinal_de(n, artikel=""):
    stamm = _ORD_SONDER.get(n) or (zahlwort(n, "de") + ("t" if n < 20 else "st"))
    return stamm + ("e" if artikel.lower() in _ORD_STARK else "en")


def _r_de(sp, lg, typ):
    if lg != "de":
        return sp

    def spanne(m):
        a, b = int(m.group(1)), int(m.group(2))
        if not (0 < a < 32 and 0 < b < 32):
            return None
        return [(m.start(1), m.end(2) + 1, f"{ordinal_de(a)} bis {ordinal_de(b)}")]

    def datum(m):
        t, mo = int(m.group(1)), int(m.group(2))
        if not (0 < t < 32 and 0 < mo < 13):
            return None
        return [(m.start(1), m.end(2) + 1, f"{ordinal_de(t)} {ordinal_de(mo)} ")]

    def uhr(m):
        h, mi = int(m.group(1)), int(m.group(2))
        if h > 24 or mi > 59:
            return None
        hw = "ein" if h == 1 else zahlwort(h, "de")
        return f"{hw} Uhr" + (f" {zahlwort(mi, 'de')}" if mi else "")

    def ordz(m):
        n = int(m.group(2))
        if not 0 < n < 100:
            return None
        return [(m.start(2), m.end(2) + 1, ordinal_de(n, m.group(1) or ""))]

    sp.sub(_DAT_SPANNE, spanne).sub(_DATUM, datum).sub(_UHR, uhr).sub(_CA, lambda m: "circa")
    return sp.sub(_ORD, ordz)


_ORD_ROEM = re.compile(r"(?:(\w+)\s+)?(?<![\w])([IVXLCDM]{1,7})\.\s+(?=(?:" + _ORD_NOMEN + r")\w*\b)")
_ORD_ROEM_FR = re.compile(r"(?<![\w])([IVXLCDM]{1,7})(?:e|ème|ᵉ)\s+(?=siècle|millénaire)")


def _r_roem_ordinal(sp, lg, typ):
    """'im XIX. Jahrhundert' -> 'im neunzehnten Jahrhundert'; fr 'XIXe siècle' -> 'dix-neuvième siècle'."""
    if lg == "de":
        def f(m):
            tok = m.group(2)
            if not ist_roemisch(tok) or (len(tok) == 1 and tok not in "IVX"):
                return None
            n = roemisch_zu_int(tok)
            return [(m.start(2), m.end(2) + 1, ordinal_de(n, m.group(1) or ""))] if 0 < n < 100 else None
        return sp.sub(_ORD_ROEM, f)
    if lg == "fr":
        def g(m):
            tok = m.group(1)
            o = ordinalwort(roemisch_zu_int(tok), "fr") if ist_roemisch(tok) else None
            return [(m.start(1), m.end() - 1, o)] if o else None
        return sp.sub(_ORD_ROEM_FR, g)
    return sp


_SPANNE = re.compile(r"\b(\d{3,4})\s*[-–]\s*(\d{3,4})\b")
_BIS = {"de": "bis", "en": "to", "es": "a", "fr": "à", "it": "a"}


def _r_spanne(sp, lg, typ):
    return sp.sub(_SPANNE, lambda m: [(m.end(1), m.start(2), f" {_BIS.get(lg, 'to')} ")])


# Roemische Kapitelverweise vor Paragraf ("VI. § 21", "XIII. §§ 3") -> "Kapitel sechs, § 21" (13.11.2026, the-art-of-war)
_KAP_WORT = {"en": "chapter", "de": "Kapitel", "es": "capítulo", "fr": "chapitre", "it": "capitolo"}
_ROEM_PAR = re.compile(r"(?<![\w])([IVXLCDM]+)\.?(\s*)(?=§)")


def _r_roem_paragraf(sp, lg, typ):
    def f(m):
        tok = m.group(1)
        if not ist_roemisch(tok):
            return None
        w = zahlwort(roemisch_zu_int(tok), lg)
        return [(m.start(1), m.end(0), f"{_KAP_WORT.get(lg, 'chapter')} {w}, ")] if w else None
    return sp.sub(_ROEM_PAR, f)


# Zitierweise "Lun Yu, XV. 1", "Tso Chuan, XXXII, 2", "supra II. 14" -> Grundzahl (ab zwei Zeichen, Zahl folgt)
_ROEM_ZITAT = re.compile(r"(?<![\w])([IVXLCDM]{2,})[.,](?=\s*\d)")


def _r_roem_zitat(sp, lg, typ):
    def f(m):
        tok = m.group(1)
        w = zahlwort(roemisch_zu_int(tok), lg) if ist_roemisch(tok) else None
        return [(m.start(1), m.end(0), w + ",")] if w else None
    return sp.sub(_ROEM_ZITAT, f)


# ============================================================ Abkuerzungen (22.11.2026, REGELN_V 4)
# Tabelle je Sprache config/abk_sprech_<lg>.json, je Werk davor book.json abk_sprech.<lg>
# (Liste [{abk, wort, bedingung?, plural?, zahl_sprechen?}] oder {abk: wort}; wort "" = Abkuerzung bleibt, kein Befund).
_ABK_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "config")
_ABK_CACHE = {}
_ABK_BED = ("immer", "zahl", "nach_zahl", "name")
_ZTOK = r"(\d+|[IVXLCDM]+|[ivxlcdm]+)(?![\w])"
_ABK_ZAHL = re.compile(r"(\s*)" + _ZTOK + r"(?:(\s*[–—-]\s*)" + _ZTOK + r")?")
_ABK_SATZENDE = re.compile(r"[\s\"'”’»›)\]]*")
_ABK_NACH_ZAHL = re.compile(r"(?<![\w])(?:\d+(?:st|nd|rd|th)?|[IVXLCDM]{2,})\s*$")
_ABK_NAME = re.compile(r"\s+[A-ZÄÖÜ][\w’'-]")


def _abk_muster(abk):
    teile = [t.strip() for t in abk.split(".") if t.strip()]
    if not teile:
        return None
    out = []
    for t in teile:
        e = re.escape(t)
        if t[0].islower():
            e = f"[{t[0]}{t[0].upper()}]" + re.escape(t[1:])
        out.append(e)
    return r"(?<![\w.])" + r"\.\s*".join(out) + (r"\." if abk.rstrip().endswith(".") else r"(?![\w])")


def abk_eintraege_lesen(lg):
    """Standardtabelle config/abk_sprech_<lg>.json -> Liste (fehlt -> [])."""
    p = os.path.join(_ABK_DIR, f"abk_sprech_{lg}.json")
    if not os.path.exists(p):
        return []
    with open(p, encoding="utf-8") as f:
        return list((json.load(f) or {}).get("eintraege") or [])


def _abk_norm(roh):
    if isinstance(roh, dict):
        roh = [{"abk": k, "wort": v} for k, v in roh.items()]
    out = []
    for e in roh or []:
        if isinstance(e, dict) and str(e.get("abk") or "").strip():
            e = dict(e)
            e["abk"] = str(e["abk"]).strip()
            e["wort"] = str(e.get("wort") or "").strip()
            if (e.get("bedingung") or "immer") not in _ABK_BED:
                raise ValueError(f"abk_sprech {e['abk']}: Bedingung {e.get('bedingung')!r} unbekannt {_ABK_BED}")
            out.append(e)
    return out


class AbkTabelle:
    """Kompilierte Abkuerzungstabelle einer Sprache (Werk-Eintraege vor Standard)."""

    def __init__(self, eintraege):
        self.alts, teile = {}, []
        for e in eintraege:
            key = e["abk"].replace(" ", "")
            if key not in self.alts:
                rx = _abk_muster(e["abk"])
                if not rx:
                    continue
                self.alts[key] = []
                teile.append((len(key), key, rx))
            self.alts[key].append(e)
        self.namen = {f"a{i}": k for i, (_, k, _) in enumerate(sorted(teile, key=lambda x: -x[0]))}
        rx = {k: r for _, k, r in teile}
        self.rx = re.compile("|".join(f"(?P<{g}>{rx[k]})" for g, k in self.namen.items())) if teile else None


def abk_tabelle(lg, werk=None):
    """werk = book.json abk_sprech (ganz oder nur der Teil der Sprache)."""
    if isinstance(werk, dict) and lg in werk:
        werk = werk[lg]
    elif isinstance(werk, dict) and set(werk) <= set(SPRACHEN):
        werk = None
    wn = _abk_norm(werk)
    key = (lg, json.dumps(wn, sort_keys=True, ensure_ascii=False))
    if key not in _ABK_CACHE:
        _ABK_CACHE[key] = AbkTabelle([dict(e, _q="werk") for e in wn]
                                     + [dict(e, _q="sprache") for e in _abk_norm(abk_eintraege_lesen(lg))])
    return _ABK_CACHE[key]


def _abk_zahl(tok, lg):
    if tok.isdigit():
        return zahlwort(int(tok), lg)
    if not (tok.isupper() or tok.islower()) or len(tok) > 7 or not ist_roemisch(tok.upper()):
        return None
    return zahlwort(roemisch_zu_int(tok.upper()), lg)


def _abk_aufloesen(s, a, e, alts, lg):
    """-> (ende, wort) oder None (keine Alternative passt)."""
    rest, vor = s[e:], s[:a]
    zm = _ABK_ZAHL.match(rest)
    z1 = _abk_zahl(zm.group(2), lg) if zm else None
    z2 = _abk_zahl(zm.group(4), lg) if zm and zm.group(4) else None
    zahl_folgt = bool(z1) and (not zm.group(4) or bool(z2))
    roh_folgt = bool(zm) and (zm.group(2).isdigit() or ist_roemisch(zm.group(2).upper()))
    for alt in alts:
        bed = alt.get("bedingung") or "immer"
        if bed == "zahl" and not roh_folgt:
            continue
        if bed == "nach_zahl" and not _ABK_NACH_ZAHL.search(vor):
            continue
        if bed == "name" and (roh_folgt or not _ABK_NAME.match(rest)):
            continue
        wort, ende = alt["wort"], e
        if not wort:
            return None
        if alt.get("zahl_sprechen") and zahl_folgt:
            if zm.group(4) and alt.get("plural"):
                wort = alt["plural"]
            wort = f"{wort}{zm.group(1) or ' '}{z1}" + (f" {_BIS.get(lg, 'to')} {z2}" if z2 else "")
            ende = e + zm.end()
            letzt = zm.group(4) or zm.group(2)
            if not letzt.isdigit() and s[ende:ende + 1] == "." and not _ABK_SATZENDE.fullmatch(s[ende + 1:]):
                ende += 1                               # "vol. I. p. 426" -> "volume one, page ..."
                wort += ","
        if s[a].isupper() and not alt["abk"][0].isupper():
            wort = _gross(wort)
        if ende == e and _ABK_SATZENDE.fullmatch(rest):
            wort += "."                                 # Abkuerzungspunkt war zugleich Satzende
        return ende, wort
    return None


def _r_abk(sp, lg, typ, tab=None):
    tab = tab if tab is not None else abk_tabelle(lg)
    if not tab.rx:
        return sp

    def f(m):
        r = _abk_aufloesen(m.string, m.start(), m.end(), tab.alts[tab.namen[m.lastgroup]], lg)
        return [(m.start(), r[0], r[1])] if r else None
    return sp.sub(tab.rx, f)


def abk_offen(s, lg="en", tab=None):
    """Gate 400 (Pruefung abkuerzung): Abkuerzungen der Tabelle, die nach den Regeln offen blieben.
    Ausnahmen: Eintrag mit wort "" (bleibt bewusst); einzelner Grossbuchstabe vor Namen = Initiale."""
    tab = tab if tab is not None else abk_tabelle(lg)
    out = []
    for m in (tab.rx.finditer(s or "") if tab.rx else ()):
        alts = tab.alts[tab.namen[m.lastgroup]]
        if not alts[0]["wort"]:
            continue
        tok = m.group(0)
        if re.fullmatch(r"[A-ZÄÖÜ]\.", tok) and _ABK_NAME.match(s[m.end():]):
            continue
        out.append(tok)
    return out


# ------------------------------------------------------------ Lesetext (Stage 120, Teil A2, 22.11.2026)
# Gleiche Tabelle und Bedingungen wie 400; Ziffern/roem. Zahlen bleiben stehen ("ch. 65" -> "chapter 65",
# "pp. 12–14" -> "pages 12–14"). Feld lesetext (und lesetext_plural) je Eintrag, falls abweichend von wort.
def _abk_lesen_wahl(s, a, e, alts):
    """-> ("ersetzt", wort, alt) | ("bleibt", "", alt) | None (keine Alternative passt)."""
    rest, vor = s[e:], s[:a]
    zm = _ABK_ZAHL.match(rest)
    roh_folgt = bool(zm) and (zm.group(2).isdigit() or ist_roemisch(zm.group(2).upper()))
    for alt in alts:
        bed = alt.get("bedingung") or "immer"
        if bed == "zahl" and not roh_folgt:
            continue
        if bed == "nach_zahl" and not _ABK_NACH_ZAHL.search(vor):
            continue
        if bed == "name" and (roh_folgt or not _ABK_NAME.match(rest)):
            continue
        if not alt["wort"]:
            return ("bleibt", "", alt)
        wort = alt.get("lesetext") or alt["wort"]
        if alt.get("zahl_sprechen") and roh_folgt and zm.group(4) and alt.get("plural"):
            wort = alt.get("lesetext_plural") or alt["plural"]
        if s[a].isupper() and not alt["abk"][0].isupper():
            wort = _gross(wort)
        if _ABK_SATZENDE.fullmatch(rest):
            wort += "."                                 # Abkuerzungspunkt war zugleich Satzende
        return ("ersetzt", wort, alt)
    return None


def abk_lesetext(s, lg="en", tab=None, auslassen=(), hand=None):
    """Lesetext: Abkuerzungen ausschreiben. auslassen = [(a, e)] Bereiche ohne Aenderung (z. B. behaltene
    Fremdzitate); hand = {(a, abk_key, n): wort|""} Handentscheidung je Vorkommen (n = Zaehler dieser Abk. im Text).
    -> (neuer_text, stellen [{a, e, abk, n, wort, herkunft}], offen [{a, e, abk, n, vorschlaege}])."""
    tab = tab if tab is not None else abk_tabelle(lg)
    stellen, offen_, out, pos, zaehler = [], [], [], 0, {}
    hand = hand or {}
    for m in (tab.rx.finditer(s or "") if tab.rx else ()):
        a, e = m.start(), m.end()
        key = tab.namen[m.lastgroup]
        n = zaehler.get(key, 0)
        zaehler[key] = n + 1
        if any(x <= a < y for x, y in auslassen):
            continue
        alts = tab.alts[key]
        tok = m.group(0)
        if (key, n) in hand:
            w = hand[(key, n)]
            if w:
                stellen.append({"a": a, "e": e, "abk": tok, "key": key, "n": n, "wort": w, "herkunft": "hand"})
                out += [s[pos:a], w]
                pos = e
            continue
        r = _abk_lesen_wahl(s, a, e, alts)
        if r is None:
            if not alts[0]["wort"] or (re.fullmatch(r"[A-ZÄÖÜ]\.", tok) and _ABK_NAME.match(s[e:])):
                continue
            vs = []
            for x in alts:
                w = x.get("lesetext") or x["wort"]
                if w and w not in vs:
                    vs.append(w)
            offen_.append({"a": a, "e": e, "abk": tok, "key": key, "n": n, "vorschlaege": vs})
            continue
        if r[0] == "bleibt":
            continue
        stellen.append({"a": a, "e": e, "abk": tok, "key": key, "n": n, "wort": r[1],
                        "herkunft": r[2].get("_q") or "sprache"})
        out += [s[pos:a], r[1]]
        pos = e
    if not stellen:
        return s, stellen, offen_
    out.append(s[pos:])
    return "".join(out), stellen, offen_


STANDARD = (_r_kursiv, _r_roem_allein, _r_ueberschrift, _r_roem_paragraf, _r_roem_zitat, _r_abk, _r_schluessel, _r_roem_ordinal,
            _r_herrscher, _r_de,
            _r_spanne)

# ============================================================ Erweiterte Regeln
_SYMBOL = {"%": {"en": "percent", "de": "Prozent", "es": "por ciento", "fr": "pour cent", "it": "per cento"},
           "&": {"en": "and", "de": "und", "es": "y", "fr": "et", "it": "e"},
           "§": {"en": "section", "de": "Paragraf", "es": "párrafo", "fr": "paragraphe", "it": "paragrafo"}}
_KOMMA = {"en": "point", "de": "Komma", "es": "coma", "fr": "virgule", "it": "virgola"}
_RX_PROZ = re.compile(r"\s?%")
_RX_UND = re.compile(r"\s*&\s*")
_RX_PAR = re.compile(r"§+\s*")
_RX_ORD_EN = re.compile(r"\b(\d+)(st|nd|rd|th)\b")
_RX_ZEIT = re.compile(r"\b(\d{1,2}):(\d{2})\b")
_RX_TSD = {"en": re.compile(r"\b\d{1,3}(?:,\d{3})+\b"), "_": re.compile(r"\b\d{1,3}(?:\.\d{3})+\b")}
_RX_DEZ = re.compile(r"\b(\d+)[.,](\d+)\b")
_RX_BEREICH = re.compile(r"\b(\d{1,4})\s*[–-]\s*(\d{1,4})\b")
_RX_JAHR = re.compile(r"\b(1[1-9]\d\d|20\d\d)\b")
_RX_ZAHL = re.compile(r"\d+")
_RX_LEER = re.compile(r"[ \t]{2,}")


def _r_symbole(sp, lg, typ):
    w = {k: v.get(lg, v["en"]) for k, v in _SYMBOL.items()}
    return (sp.sub(_RX_PROZ, lambda m: " " + w["%"]).sub(_RX_UND, lambda m: f" {w['&']} ")
            .sub(_RX_PAR, lambda m: w["§"] + " "))


_MONATE = {
    "en": "January February March April May June July August September October November December",
    "de": "Januar Februar März April Mai Juni Juli August September Oktober November Dezember",
    "es": "enero febrero marzo abril mayo junio julio agosto septiembre octubre noviembre diciembre",
    "fr": "janvier février mars avril mai juin juillet août septembre octobre novembre décembre",
    "it": "gennaio febbraio marzo aprile maggio giugno luglio agosto settembre ottobre novembre dicembre"}
_RX_DATUM = re.compile(r"\b(\d{1,2})\.(\d{1,2})\.(\d{4})\b")


def _r_datum(sp, lg, typ):
    """dd.mm.yyyy in allen Sprachen ausser de (de: Standardregel) -> Tag Monat Jahr."""
    if lg == "de":
        return sp

    def f(m):
        t, mo = int(m.group(1)), int(m.group(2))
        if not (0 < t < 32 and 0 < mo < 13):
            return None
        mon = _MONATE.get(lg, _MONATE["en"]).split()[mo - 1]
        if lg == "en":
            o = ordinalwort(t, "en")
            tag = f"the {o} of {mon}" if o else None
        elif lg == "fr":
            tag = f"{'premier' if t == 1 else zahlwort(t, 'fr')} {mon}"
        elif lg == "es":
            tag = f"{zahlwort(t, 'es')} de {mon} de"
        else:
            tag = f"{'primo' if t == 1 else zahlwort(t, lg)} {mon}"
        return [(m.start(1), m.end(2) + 1, tag + " ")] if tag and "None" not in tag else None
    return sp.sub(_RX_DATUM, f)


def _r_zahlen(sp, lg, typ):
    if lg == "en":
        sp.sub(_RX_ORD_EN, lambda m: ordinalwort(int(m.group(1)), "en"))

    def zeit(m):
        h, mi = int(m.group(1)), int(m.group(2))
        if h > 24 or mi > 59:
            return None
        hw, mw = zahlwort(h, lg), zahlwort(mi, lg)
        if not hw or not mw:
            return None
        if mi == 0:
            return hw + (" o'clock" if lg == "en" else "")
        return f"{hw} {'oh ' if lg == 'en' and mi < 10 else ''}{mw}"
    sp.sub(_RX_ZEIT, zeit)
    sp.sub(_RX_TSD["en" if lg == "en" else "_"], lambda m: zahlwort(int(re.sub(r"\D", "", m.group(0))), lg))

    def dez(m):
        a = zahlwort(int(m.group(1)), lg)
        b = [zahlwort(int(c), lg) for c in m.group(2)]
        if not a or not all(b):
            return None
        return f"{a} {_KOMMA.get(lg, 'point')} {' '.join(b)}"
    sp.sub(_RX_DEZ, dez)
    sp.sub(_RX_BEREICH, lambda m: [(m.end(1), m.start(2), f" {_BIS.get(lg, 'to')} ")])
    sp.sub(_RX_JAHR, lambda m: _n2w_sicher(int(m.group(1)), lg, "year"))
    sp.sub(_RX_ZAHL, lambda m: zahlwort(int(m.group(0)), lg) if len(m.group(0)) <= 9 else None)
    return sp.sub(_RX_LEER, lambda m: " ")


ERWEITERT = (_r_symbole, _r_datum, _r_zahlen)


# ============================================================ Oeffentlich
def sprechtext_abb(text, lg="de", typ=None, erweitert=False, abk=None):
    """-> (sprechtext, abbildung [[s0, s1, l0, l1], ...]). abk: AbkTabelle (None = Standard der Sprache)."""
    if not text:
        return text, []
    sp = _Spur(text)
    for r in STANDARD + (ERWEITERT if erweitert else ()):
        if r is _r_abk:
            r(sp, lg, typ, abk)
        else:
            r(sp, lg, typ)
    return sp.t, sp.abbildung()


def sprechtext(text, lg="de", typ=None, erweitert=False, abk=None):
    """Alle Sprechtext-Regeln in Reihenfolge (hier neue Regeln anhaengen)."""
    return sprechtext_abb(text, lg, typ, erweitert, abk)[0]


def _einzeln(regel):
    def f(text, lg="de", typ="h"):
        return regel(_Spur(text), lg, typ).t if text else text
    return f


ueberschrift = _einzeln(_r_ueberschrift)
kursiv_weg = _einzeln(_r_kursiv)
jahresspannen = _einzeln(_r_spanne)


def ordinalzahlen(text, lg="de"):
    return _Spur(text).sub(_ORD, lambda m: [(m.start(2), m.end(2) + 1, ordinal_de(int(m.group(2)), m.group(1) or ""))]
                           if 0 < int(m.group(2)) < 100 else None).t if text and lg == "de" else text


def datum_uhrzeit(text, lg="de"):
    return _r_de(_Spur(text), lg, None).t if text else text


# ---- Protokoll: Art einer Ersetzung (Monitor 400, 23.11.2026)
ARTEN = {"roemisch": "Römische Zahl", "zahl": "Zahl/Datum/Uhrzeit", "abk": "Abkürzung", "symbol": "Symbol (§ & %)",
         "format": "Formatierung entfernt", "sonst": "Sonstiges", "manuell": "von Hand"}


def aenderungsart(lese, sprech=""):
    """Lesetext-Stelle einer Ersetzung -> Art-Schluessel (ARTEN)."""
    t = (lese or "").strip()
    if not t or (not sprech.strip() and re.fullmatch(r"[_*\s]+", t)):
        return "format"
    if any(ist_roemisch(x) for x in _ROEM_TOKEN.findall(t)) and not re.search(r"[a-zäöüß]{2,}", t):
        return "roemisch"
    if re.search(r"[§&%]", t):
        return "symbol"
    if re.search(r"\d", t):
        return "zahl"
    if "." in t:
        return "abk"
    return "sonst"


def protokoll(lese, sprech, abb):
    """Ersetzungen eines Knotens: [{art, lese, sprech}] aus der Abbildung [[s0, s1, l0, l1], ...]."""
    out = []
    for s0, s1, l0, l1 in abb or []:
        la, sa = lese[l0:l1], sprech[s0:s1]
        if la.strip() == sa.strip():
            continue
        out.append({"art": aenderungsart(la, sa), "lese": la, "sprech": sa})
    return out


# ---- Pruefungen (Gate 400)
def roemisch_offen(s, ueberschrift_=False):
    """Unaufgeloeste roemische Zahlen: Ueberschrift jede (ausser Pronomen I), Fliesstext ab zwei Zeichen."""
    out = []
    m0 = _ALLEIN.match(s or "")
    if m0 and m0.group(1) != m0.group(1).upper() and not set(m0.group(1).upper()) - set("IVX") \
            and ist_roemisch(m0.group(1).upper()) and len(m0.group(1)) >= 2:
        return [m0.group(1)]
    for m in _ROEM_TOKEN.finditer(s or ""):
        tok = m.group(1)
        if not ist_roemisch(tok):
            continue
        if len(tok) >= 2:
            if re.match(r"\s+[A-ZÄÖÜ’'][A-ZÄÖÜ’'-]+\b", s[m.end():]) and \
                    not ist_roemisch(re.match(r"\s+([A-ZÄÖÜ’'-]+)", s[m.end():]).group(1)):
                continue                                # Name in Versalien ("LI CH’UAN")
            out.append(tok)
        elif ueberschrift_ and tok in ("V", "X"):
            nach = s[m.end():].strip()
            if not nach or nach[:1] in ".:-–—":
                out.append(tok)
        elif ueberschrift_ and tok == "I" and s[m.end():m.end() + 1] in (".", ":", ""):
            out.append(tok)
    return out


_RESTE = re.compile(r"[\d§&%]")


def reste(s):
    return _RESTE.findall(s or "")


if __name__ == "__main__":
    for t, lg, ty in [("IX. Der Nimmervogel", "de", "h"), ("CHAPTER IV", "en", "h"), ("Henry VIII was king.", "en", "s"),
                      ("Heinrich VIII. war König.", "de", "s"), ("Then I went home.", "en", "s"),
                      ("World War II ended in 1945 & 50% wept.", "en", "s")]:
        print(t, "->", sprechtext(t, lg, ty), "|", sprechtext(t, lg, ty, erweitert=True))
