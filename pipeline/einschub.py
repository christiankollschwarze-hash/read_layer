"""Einschub in der Rede ("…, sagte Dantès, der die Ungeduld des Reeders sah, …") -> Erzaehler (13.12.2026, Punkt 4).
Funktion:     Findet innerhalb eines Redestuecks den Begleitsatz und sein ENDE: Hauptsatz mit Redeverb, dazu Nebensaetze,
              Partizipien, Beifuegungen und "zu"-Saetze, die noch zum Erzaehler gehoeren. Text bleibt zeichengenau.
Wirkungsweise: Satz wird an Kommas in Glieder zerlegt (Punkt in Abkuerzungen wie "M. Morrel" trennt nicht). Ein Glied mit
              Anrede/ich-Form ist Rede. Entscheidet die Regel nicht sicher, kommt die Kennung "grenze_unklar": 420 laesst
              dann das Modell die Grenze vorschlagen, der Satz bleibt auf "pruefen".
Sprachen:     de ausfuehrlich; fr, en, es, it mit Redeverben und Nebensatz-Anfaengen (erweiterte Einschuebe = unklar).
Aufrufer:     pipeline/redetrennung._einschub.
"""
import re

ABK = re.compile(r"(?:\b(?:M|MM|Mr|Mrs|Ms|Mme|Mlle|Dr|Prof|St|Ste|Hr|Fr|Frl|Sr|Sra|Srta|Sig|Jr|Nr|bzw|usw|ca|[A-ZÄÖÜ]))\.$")
OEFFNER = "„“”»«\"‚‘›‹"
TRENN = re.compile(r"\.{2,}|[,.;:!?…]|--|[—–―]")

STARK = {
    "de": "sagte|sagten|fragte|fragten|rief|riefen|antwortete|antworteten|erwiderte|erwiderten|entgegnete|versetzte|murmelte|"
          "flüsterte|schrie|schrien|unterbrach|bemerkte|wiederholte|meinte|seufzte|stammelte|stotterte|stöhnte|brummte|"
          "beharrte|beteuerte|artikulierte|hauchte|knurrte|zischte|brüllte|kreischte|wisperte|jammerte|schluchzte|"
          "ergänzte|erkundigte|befahl|erklärte|höhnte|spottete|jubelte|keuchte|krächzte|dachte|lallte|schnaubte",
    "fr": "dit|répondit|reprit|demanda|s['’]écria|cria|murmura|ajouta|continua|répliqua|interrompit|poursuivit|balbutia|"
          "s['’]exclama|observa|insista|répéta|hurla|soupira|lança|pensa|fit",
    "en": "said|says|asked|cried|replied|answered|whispered|murmured|exclaimed|shouted|returned|muttered|growled|sighed|"
          "remarked|added|continued|observed|repeated|gasped|laughed|thought",
    "es": "dijo|dijeron|preguntó|respondió|contestó|exclamó|gritó|murmuró|añadió|replicó|repuso|susurró|continuó|"
          "repitió|interrumpió|pensó|suspiró",
    "it": "disse|dissero|chiese|domandò|rispose|esclamò|gridò|mormorò|aggiunse|replicò|sussurrò|continuò|riprese|"
          "ripeté|interruppe|pensò|sospirò",
}
# Verben, die nur mit Zusatz ein Redeverb sind: Verb -> was im Hauptsatz (oder den Gliedern danach) stehen muss
SCHWACH_DE = {"fuhr": r"\bfort\b", "fügte": r"\b(?:hinzu|bei|an)\b", "nahm": r"\b(?:auf|wieder)\b", "setzte": r"\b(?:hinzu|fort)\b",
              "gab": r"\b(?:zu|zurück)\b", "warf": r"\bein\b", "mischte": r"\bein\b", "wandte": r"\bein\b",
              "machte": None, "sprach": None, "lachte": None, "begann": None, "bat": None, "drängte": None,
              "versuchte": r"\bzu \w+e?n\b"}
SUBJ = {"de": r"(?:er|sie|es|der|die|das|ein|eine|dieser|diese|jener|jene|mir|ihm|ihr|wieder|nun|da|[A-ZÄÖÜ]\w*)\b",
        "en": r"(?:he|she|it|they|the|a|an|his|her|my|[A-Z]\w*)\b"}
ICH = {"de": r"\b(?:ich|wir|fügte ich|sagte ich)\b", "fr": r"-je\b", "en": r"\b(?:I|we)\b", "es": r"$^", "it": r"$^"}
# Anrede oder ich/wir: das Glied ist Rede
PERSON = {
    "de": re.compile(r"\b(?:ich|mich|mir|wir|uns|unser\w*|mein\w*|du|dich|dir|dein\w*|euch|Euch|Euer|Eure\w*|Ihr|Ihre\w*|Ihnen)\b|(?<=\w )Sie\b"),
    "fr": re.compile(r"\b(?:je|j['’]|me|m['’]|moi|nous|vous|votre|vos|mon|ma|mes|tu|toi|ton|ta|tes)\b", re.I),
    "en": re.compile(r"\b(?:I|me|my|we|us|our|you|your|thou|thee|thy)\b"),
    "es": re.compile(r"\b(?:yo|me|mi|mis|nos|nosotros|usted|ustedes|tú|te|tu|tus|vos|os)\b", re.I),
    "it": re.compile(r"\b(?:io|mi|mio|mia|noi|ci|voi|vi|vostro|lei|tu|ti|tuo|tua)\b", re.I),
}
KONJ_DE = re.compile(r"^(?:indem|während|als|ohne|nachdem|wobei|worauf|woraufhin|bevor|ehe|obwohl|obgleich|um|sodass|so\s?dass|"
                     r"wodurch|womit)\b")
REL_DE = re.compile(r"^(?:und\s+)?(?:(?:in|an|auf|aus|bei|mit|von|vor|unter|über|nach|zu|für|durch|hinter|neben|zwischen|"
                    r"gegen|um)\s+)?(?:der|die|das|den|dem|dessen|deren|denen|welche[rsnm]?|was|wo)\b")
ZU_DE = re.compile(r"(?:\bzu\s+\w+e?n|\b\w+zu\w{2,}e?n)$")
PART_DE = re.compile(r"^(?:(?:halb|ganz|noch|sehr|fast|tief|immer|vor\s+\w+)\s+)*(?:\w{2,}end\b|unfähig\b|bereit\b|"
                     r"(?:auf|ab|an|aus|ein|nieder|zurück|vor|hin|um|über|zusammen)?ge\w{3,}(?:t|en)\b|"
                     r"(?:ent|er|ver|be|zer)\w{3,}(?:t|en)\b)")
IMPERATIV_DE = re.compile(r"^(?:geht|gebt|genug|genügt|gewiss|gewiß|gern|gestern|gerade|gehen|geben|erzählt|versucht|erlaubt|"
                          r"verzeiht|entschuldigt|beruhigt|versprecht|verlasst|beeilt|beginnt|bedenkt|begreift|versteht|vergesst|vergeßt|bezahlt|behaltet|bewahrt)\b")
PRAET = (r"(?:\w+(?:te|ten)|war|waren|hatte|hatten|wurde|wurden|\w*(?:rief|hielt|ließ|ließen|stand|standen|ging|gingen|kam|"
         r"kamen|sah|sahen|nahm|nahmen|zog|zogen|warf|warfen|fand|fanden|sprach|lief|fiel|fielen|schien|schienen|begann|"
         r"begannen|blieb|blieben|trug|trank|hob|grub|gruben|griff|schritt|schloss|schloß|saß|lag|lagen|trat|gab|wies|bot|schlug|"
         r"verlor|\w*barg|erhob|hing|las|schrieb|stieg|bog|sank|sprang|riss|riß|goss|goß|log|schob|schwieg|wusste|wußte|tat))")
PRAET_ENDE = re.compile(rf"\b{PRAET}(?:\s+zu\s+\w+en)?$")
PRAET_ANF = re.compile(rf"^(?:und\s+|dann\s+)?{PRAET}\b")
PRAES = re.compile(r"\b(?:ist|sind|bin|bist|seid|hat|habt|habe|haben|wird|werden|kann|könnt|muss|müsst|soll|will|darf|weiß|"
                   r"gibt|sei|scheint|freut|bitte)\b")
INTERJ_DE = re.compile(r"^(?:ja|nein|nun|doch|heda|he|oh|ach|ah|gut|wohl|also|bitte|in der Tat|das heißt|auf mein Wort|meiner Treu|"
                       r"bei Gott|mein Gott|wirklich|gewiss|gewiß|seht|siehst|komm|kommt)\b", re.I)
KONJUNKTIV_DE = re.compile(r"^(?:könnte|möchte|müsste|müßte|sollte|wollte|würde|hätte|wäre|dürfte|bräuchte)(?:n|st|t)?\b")
APPO_DE = re.compile(r"^(?!(?:einen|den|einem|dem)\b)(?:[a-zäöüß]+(?:e|er|es|en)\s+)?[A-ZÄÖÜ]\w+\s+(?:des|der|von|vom|eines|einer)\b")
ADJ_DE = re.compile(r"^(?!(?:einen|den|einem|dem|keinen|jeden|diesen)\b)[a-zäöüß]+(?:e|er|es|en|em)\s+[A-ZÄÖÜ]\w+$")
NEBEN = {
    "fr": re.compile(r"^(?:et\s+)?(?:qui|dont|tandis qu|pendant qu|sans|avec|d['’]une?|tout en|en\s+\w+ant|\w{3,}ant)\b", re.I),
    "en": re.compile(r"^(?:and\s+)?(?:who|whose|whom|which|as|while|with|without|in an?|\w{3,}ing|\w{3,}ed)\b", re.I),
    "es": re.compile(r"^(?:y\s+)?(?:que|quien|cuy[oa]s?|mientras|con|sin|\w{2,}ndo)\b", re.I),
    "it": re.compile(r"^(?:e\s+)?(?:che|cui|mentre|con|senza|\w{2,}ndo)\b", re.I),
}
KLAMMER = {"de": re.compile(rf"\((?:er|sie|es|der|die|das|[A-ZÄÖÜ]\w+)\s(?:[^()]*\s)?{PRAET}\b[^()]*\)")}


def wie_erzaehlt(text, lg):
    """Satz mitten in offener Rede, der nach Erzaehltext aussieht (nur de: Vergangenheit, keine Anrede/ich-Form)."""
    return (lg or "")[:2] == "de" and bool(re.search(rf"\b{PRAET}\b", text)) and not PERSON["de"].search(text) \
        and not PRAES.search(text) and not text.rstrip().endswith(("!", "?"))


def _glieder(text, pos):
    """Ab pos: (anfang, ende_ohne_zeichen, ende_mit_zeichen, zeichen) je Glied; Oeffner oder Klammer beendet."""
    out, a, i = [], pos, pos
    while i < len(text):
        c = text[i]
        if c in OEFFNER and (i == 0 or text[i - 1].isspace() or text[i - 1] in "(—–-"):
            break
        m = TRENN.match(text, i)
        if not m:
            i += 1
            continue
        z = m.group()
        if z == "." and (ABK.search(text[max(0, i - 6):i + 1]) or i + 1 < len(text) and text[i + 1].isalnum()):
            i += 1
            continue
        if z == "." and i + 2 < len(text) and text[i + 1] == " " and text[i + 2].islower() and text[i - 1].isdigit():
            i += 1
            continue
        out.append((a, i, m.end(), z))
        a = i = m.end()
    if text[a:i].strip():
        out.append((a, i, i, ""))
    return out


def _weiter_de(g, vor, offen, zeichen=","):
    """Gehoert das Glied g (nach Komma) noch zum Erzaehler? -> (ja, sicher, satz_offen)."""
    if not g:
        return False, True, False
    if INTERJ_DE.match(g):
        return False, True, False
    if PERSON["de"].search(g) and re.match(r"^(?:deren|dessen|indem|während|als)\b", g):
        return False, False, False
    if PERSON["de"].search(g) or re.match(r"^(?:Sie|Ihr|Herr|Frau|Monsieur|Madame|Sire)\b", g):
        return False, True, False
    ende = bool(PRAET_ENDE.search(g))
    if zeichen in "?!" and not ende and not offen and not ZU_DE.search(g):
        return False, True, False
    if offen:                                             # Nebensatz ohne Verb am Ende: laeuft ueber das Komma weiter
        if PRAES.search(g) and not ende:
            return bool(REL_DE.match(g)), False, True     # eingeschobener Relativsatz im Praesens
        return True, True, not (ende or ZU_DE.search(g))
    if KONJ_DE.match(g):
        return True, True, not (ende or ZU_DE.search(g) or g.startswith("als"))
    if KONJUNKTIV_DE.match(g):
        return False, False, False
    if PRAET_ANF.match(g):
        return True, True, False
    if REL_DE.match(g):
        if ende:
            return True, True, False
        if ZU_DE.search(g) and not PRAES.search(g):
            return True, True, False
        if zeichen != "," and re.search(r"[a-zäöüß]t$", g):   # Verb in der Gegenwart am Ende: eher Rede
            return False, False, False
        if PRAES.search(g) or len(g.split()) < 3:
            return False, False, False
        return True, bool(re.match(r"^(?:dessen|deren|denen|welche)", g)), True
    if g.startswith("und ") and ende and not PRAES.search(g):
        return True, True, False
    if g.startswith(("dass ", "daß ", "wie ", "was ")) and (ende or vor == "neben"):
        return True, vor == "neben" and g[0] == "d", not (ende or g[0] == "w")
    if ZU_DE.search(g) and not PRAES.search(g):
        return True, True, False
    if re.search(r"\w{3,}end$", g) or re.match(r"^sich\b", g):
        return True, True, False
    if PART_DE.match(g) and not IMPERATIV_DE.match(g) and not PRAES.search(g):
        return True, vor == "haupt" and len(g.split()) != 2, False
    if vor == "haupt" and APPO_DE.match(g) and not PRAES.search(g) and not ende:
        return True, True, False
    if vor == "haupt" and ADJ_DE.match(g) and not PRAES.search(g):
        return True, True, False
    return False, not (PRAET_ANF.match(g) or ende), False


def _ende(text, a, lg, schwach):
    """Einschub ab a (erstes Zeichen des Verbs) -> (ende, sicher) oder None (kein Einschub)."""
    gl = _glieder(text, a)
    if not gl:
        return None
    if schwach:
        kopf = text[gl[0][0]:gl[min(2, len(gl) - 1)][1]]
        if not re.search(schwach, kopf):
            return None
    haupt = text[gl[0][0]:gl[0][1]].strip()
    sicher = not re.search(ICH.get(lg, r"$^"), haupt)
    ende, vor, offen = gl[0][2], "haupt", False
    for k in range(len(gl)):
        ende = gl[k][2]
        if gl[k][3] != "," or k + 1 >= len(gl):
            break
        g = text[gl[k + 1][0]:gl[k + 1][1]].strip()
        if lg == "de":
            if schwach and k == 0 and not re.search(schwach, haupt):
                ja, si, offen = True, True, False         # "nahm Dantès, der …, das Wort auf"
            elif schwach and not re.search(schwach, text[gl[0][0]:gl[k][1]]):
                ja, si, offen = True, True, False
            else:
                ja, si, offen = _weiter_de(g, vor, offen, gl[k + 1][3] or ".")
                if re.fullmatch(r"\w+(?: mir| ihm| ihr| ihnen)?", haupt) and k < 3 and not INTERJ_DE.match(g):
                    ja, si = True, False                  # "sagte, ohne …, der alte Dantès": Subjekt folgt erst
        else:
            rx = NEBEN.get(lg)
            ja = bool(rx and rx.match(g)) and not PERSON[lg].search(g)
            si = not ja
        sicher = sicher and si
        if not ja:
            break
        vor = "neben"
    return ende, sicher


def finden(text, lg):
    """-> [(a, z, sicher)] Einschuebe im Redestueck text (aufsteigend, ohne Ueberlappung)."""
    lg = (lg or "")[:2]
    if lg not in STARK:
        return []
    vor = r"(?:(?<=[,!?…;.»«“”\"])|(?<=[,!?…;.]\s[—–―])|(?<=\s[—–―])|(?<=--))"
    starts = []
    subj = SUBJ.get(lg)
    for m in re.finditer(vor + rf"(\s*)({STARK[lg]})\b", text, 0 if lg in ("de", "en") else re.I):
        rest = text[m.end():].lstrip()
        if not m.group(1) and text[m.start() - 1] not in "—–―-":
            continue
        if text[m.start() - 1] == "." and not text[:m.start()].endswith("..") and text[m.start(2)].isupper():
            continue
        if lg == "de" and re.match(r"(?:Sie|Ihr|ihr|du)\b", rest):
            continue
        if lg == "en" and not re.match(subj, rest):
            continue
        starts.append((m.start(1), m.start(2), None))
    if lg == "de":
        for m in re.finditer(vor + rf"(\s+)({'|'.join(SCHWACH_DE)})\s+(?={SUBJ['de']})", text):
            starts.append((m.start(1), m.start(2), SCHWACH_DE[m.group(2)]))
    out, bis = [], 0
    for a, v, schwach in sorted(starts):
        if a < bis or not re.search(r"\w", text[:a]):
            continue
        e = _ende(text, v, lg, schwach)
        if e:
            # Gedankenstrich-Satz (es/it/en: "—dijo Juan—."): Strich und Satzzeichen danach gehoeren zum Einschub
            z = e[0]
            if z < len(text) and text[z - 1] in "—–―" and text[z] in ".,;:":
                z += 1
            if text[a - 1] in "—–―" and a > bis:
                a -= 1
            out.append((a, z, e[1]))
            bis = z
    rx = KLAMMER.get(lg)
    if rx:
        for m in rx.finditer(text):
            if all(m.end() <= a or m.start() >= z for a, z, _ in out):
                out.append((m.start(), m.end(), False))
    return sorted(out)
