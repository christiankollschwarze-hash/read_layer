"""Phase 2, Fundament 6: Kette nach Katalog-Reihenfolge (GATE_KATALOG.md, 01.11.2026).

  bedarf(b, roh)            Menge der Stages, die laut Bestellung (095) laufen; Rest entfaellt
  bedarf_setzen(werk)       -> status.bedarf_setzen (nur bei Aenderung, sonst kein Protokolleintrag)
  VORGAENGER[stage]         direkte Eingaenge laut Katalog (Gate muss frei sein)
  ist_neu(roh)              Audio-Produktion neu (eine Stage 500) statt 500 510 520 530; VORGAENGER_NEU dazu
  wirksame_vorgaenger(...)  Vorgaenger, die entfallen oder (noch) nicht in der Kette laufen,
                            werden durch ihre eigenen Vorgaenger ersetzt (transitiv)
  sprachen(stage, b)        Sprachliste je Stage (None = sprachunabhaengig)
  NACHBAR / mitlaeufer(s)   Stages ohne Mensch-Entscheidung laufen mit ihrer Nachbar-Stage (21.11.2026)

Reihenfolge = status.STAGES. Keine Ausfuehrung hier (das macht run.py).
"""
from config import config
from pipeline import bestellung, status

AUDIO = ("hoerbuch", "hoerspiel")

# Direkte Eingaenge laut Katalogzeilen bzw. Reihenfolge-Kopf. 700 = alle Stages davor (s. unten).
VORGAENGER = {
    "080": [],
    "090": ["080"],
    "095": ["090"],
    "100": ["095"],
    "110": ["100"],
    "150": ["095"],
    "115": ["110", "150"],
    "120": ["115"],
    "190": ["120"],
    "195": ["190"],
    "200": ["195"],
    "210": ["200"],
    "300": ["210"],
    "310": ["300"],
    "320": ["310"],
    "330": ["320"],
    "340": ["330"],
    "400": ["330"],
    "420": ["400", "210"],   # Figuren-Lektorat vor dem Casting (AP 09.12.2026): 210 Figurentabelle -> 420 -> 410
    "410": ["400", "420"],   # 420 entfaellt ohne Hoerspiel -> nur 400
    "430": ["400", "420", "410"],   # Fish-Regie (Motor Fish); 400 seit 14.12.2026: Sprechtext-Korrekturen kamen nie an
    "500": ["400", "410", "430"],
    "510": ["500", "420"],
    "520": ["500", "510"],
    "530": ["520", "340"],
    "540": ["510", "520", "530"],
    "550": ["520"],          # Klangteppich (BETA, nur bei bestelltem Zusatz sound_carpet)
    "600": ["190", "330"],   # bei Uebersetzung nach 330, sonst (330 entfaellt) nach 190
    "610": ["600"],
    "615": ["610", "410"],   # Audio-Variante zusaetzlich nach Freigabe 410
    "620": ["615", "650"],   # Audio-Variante nach 650
    "630": ["615", "330", "650"],
    "640": ["600", "410"],
    "650": ["520", "615", "550"],
    "700": None,             # nach der letzten bestellten Stage: alle Stages davor
    "710": ["700"],
}

# Audio-Produktion neu (14.12.2026): eine Stage 500 ersetzt 500 510 520 530. Nur Werke mit book.json audio_produktion
# "neu"; bis Etappe 6 bleibt die Altkette Standard. Die Zeilen oben bleiben fuer Altwerke unveraendert: an ihnen haengen
# status.eingang (bindet Ausnahmen) und die Frische-Kaskade (run.veraltet) laufender Werke.
VORGAENGER_NEU = {
    "500": ["400", "420", "410", "430", "340"],
    "540": ["500"],
    "550": ["500"],
    "650": ["500", "615", "550"],
}
ERSETZT = ("510", "520", "530")                  # entfallen bei audio_produktion "neu"

# Ab hier arbeitet die Kette je Teil (Sprache x Variante x Kanal, CK 12.12.2026): Ein Stopp oder eine offene
# Entscheidung an einem Teil haelt die Kette nicht an, nur dessen eigene Folgeteile warten (gate.Gate.vorgaenger).
JE_TEIL = ("615", "650", "620", "630", "640", "700", "710")
# Vorgaenger, deren wirksamen Stand die Stage selbst je Teil liest (statt Stopp der ganzen Stage)
TEILWEISE = {"650": ("615",), "620": ("615", "650"), "630": ("615", "650"), "710": ("700",)}

# Nachbar-Stages (CK 21.11.2026): Stages ohne Mensch-Entscheidung bekommen keinen eigenen Monitor. Sie laufen
# mit ihrer Nachbar-Stage (run.py --only/--from <Nachbar> nimmt sie mit); Befunde und Ruecksprung zeigt der
# Monitor der Nachbar-Stage. 630 hat Mensch-Pruefungen (wie 620) und ist deshalb kein Nachbar.
NACHBAR = {"080": "095", "090": "095", "300": "310", "320": "330"}


def _regie_veraltet(werk):
    from pipeline import s430_fish_regie
    return s430_fish_regie.regie_veraltet(werk)


# Vorgaenger, deren Aenderung nicht an der Zeit, sondern am Inhalt gemessen wird (run.veraltet): fn(werk) -> True
# veraltet | False aktuell | None unbekannt (dann gilt die Zeit). 400 aendert sich oft, ohne dass der Sprechtext
# betroffen ist – und umgekehrt darf eine Korrektur nie verloren gehen.
INHALT = {("430", "400"): _regie_veraltet}


def nachbar(stage):
    """Nachbar-Stage, mit der <stage> laeuft (None = eigene Stage mit Monitor)."""
    return NACHBAR.get(status._norm(stage))


def mitlaeufer(stage):
    """Stages, die mit <stage> laufen, in Katalog-Reihenfolge."""
    s = status._norm(stage)
    return [m for m in status.STAGES if NACHBAR.get(m) == s]


def ist_neu(roh):
    """Laeuft das Werk ueber die neue Stage 500 (Audio-Produktion)?"""
    return (roh.get("audio_produktion") or config.AUDIO_PRODUKTION_STANDARD) == "neu"


def laeuft_neu(laeuft):
    """Dasselbe aus der Stage-Menge: 500 laeuft, 520 nicht (in der Altkette laufen immer beide)."""
    return "500" in laeuft and "520" not in laeuft


def vorgaenger(stage, neu=False):
    s = status._norm(stage)
    v = VORGAENGER_NEU[s] if neu and s in VORGAENGER_NEU else VORGAENGER[s]
    if v is None:
        return status.STAGES[:status.STAGES.index(s)]
    return list(v)


def wirksame_vorgaenger(stage, laeuft, in_kette):
    """Vorgaenger, deren Gate geprueft wird. Entfaellt ein Vorgaenger (nicht in laeuft), zaehlt er als
    frei und faellt weg (wie status.ist_frei). Laeuft er, ist aber (noch) nicht in der Kette (nicht in
    in_kette: nicht gebaut/manuell), treten seine Vorgaenger an seine Stelle."""
    laeuft, in_kette = set(laeuft), set(in_kette)
    neu = laeuft_neu(laeuft)
    out, gesehen = [], set()
    stapel = list(reversed(vorgaenger(stage, neu)))
    while stapel:
        v = stapel.pop()
        if v in gesehen or v not in laeuft:
            continue
        gesehen.add(v)
        if v in in_kette:
            out.append(v)
        else:
            stapel.extend(reversed(vorgaenger(v, neu)))
    return sorted(set(out), key=status.STAGES.index)


# ------------------------------------------------------------------ Bedarf aus Bestellung
def eingangsart(roh):
    from pipeline import s090_eingang
    return s090_eingang.eingangsart(roh)[0]


def bedarf(b, roh=None):
    """Stages, die laut Bestellung laufen (Spalte 'Laeuft bei (aus 095)')."""
    roh = roh if roh is not None else b.roh
    P = b.produkte
    q = b.quellsprache
    ziel = [lg for lg in b.zielsprachen]
    audio = [p for p in P if p["inhalt"] in AUDIO]
    hoerspiel = [p for p in P if p["inhalt"] == "hoerspiel"]
    taella = [p for p in P if "taella" in p["kanaele"]]

    s = {"080", "090", "095", "115", "120", "190", "195", "600", "610", "615", "700", "710"}
    if eingangsart(roh) in bestellung.TEXT_EINGANG:      # gutenberg, user_txt
        s |= {"100", "110"}
    else:
        s.add("150")
    # 200: alles ausser reinem Text-EPUB in Ausgangssprache
    if any(not (p["inhalt"] == "text" and set(p["kanaele"]) <= {"epub"} and p["sprache"] == q) for p in P):
        s.add("200")
    if ziel or audio:
        s.add("210")
    if ziel:
        s |= {"300", "310", "320", "330"}
    if any(p["sprache"] in ziel for p in taella):
        s.add("340")
    if audio:
        s |= {"400", "410", "500", "520"}
        from pipeline import fish_motor           # 430: Fish-Regie fuer Hoerspiel UND Hoerbuch mit Motor Fish (28.11.2026)
        if any(fish_motor.engine(roh, p["sprache"], p.get("stufe")) == "fish" for p in audio):
            s.add("430")
    if hoerspiel:
        s |= {"420", "510", "540"}
    if any(p["inhalt"] in AUDIO for p in taella):
        s.add("530")
    if any("sound_carpet" in p["zusatz"] and p["inhalt"] in AUDIO for p in P):
        s.add("550")
    if taella:
        s.add("640")
    if any(p["inhalt"] == "hoerbuch" and ("epub" in p["kanaele"] or (p["stufe"] == "basic" and "extern" in p["kanaele"]))
           for p in P):
        s.add("650")
    if any("epub" in p["kanaele"] and p["sprache"] == q for p in P):
        s.add("620")
    if any("epub" in p["kanaele"] and p["sprache"] in ziel for p in P):
        s.add("630")
    if ist_neu(roh):
        s -= set(ERSETZT)
    if roh.get("geteilt_in"):            # 195: Werk in Teile zerlegt -> weiter nur in den Teilen
        s = {x for x in s if x <= "195"}
    return s


def bedarf_setzen(werk, wer="095"):
    """Bestellung lesen, Bedarf in status.json schreiben (nur bei Aenderung).
    Rueckgabe (bestellung, laeuft, fehler). Bei Fehlern in der Bestellung wird nichts geschrieben."""
    b = bestellung.lesen(werk)
    f = b.fehler()
    if f:
        return b, set(), f
    soll = bedarf(b)
    d = status.laden(werk)
    ist_entf = {s for s in status.STAGES if (d["stages"].get(s) or {}).get("zustand") == "entfaellt"}
    ist_laeuft = {s for s in status.STAGES if s in d["stages"]} - ist_entf
    if not (set(d["stages"]) >= set(status.STAGES) and ist_laeuft == soll):
        status.bedarf_setzen(werk, soll, wer=wer)
    return b, soll, []


# ------------------------------------------------------------------ Sprachen je Stage
def sprachen(stage, b):
    """Sprachliste einer Stage, die je Sprache laeuft; None = einmal je Werk."""
    s = status._norm(stage)
    if s == "500":
        return b.audiosprachen()
    if s == "510":
        return b.audiosprachen("hoerspiel")
    if s == "430":
        from pipeline import s430_fish_regie
        return sorted(s430_fish_regie.ziele(b))
    if s == "530":
        return [lg for lg in b.audiosprachen() if any(p["inhalt"] in AUDIO
                for p in b.produkte_fuer(sprache=lg, kanal="taella"))]
    if s == "550":
        from pipeline import s550_klangteppich
        return sorted(s550_klangteppich.teppich_sprachen(b))
    if s == "630":
        return [lg for lg in b.zielsprachen if b.hat(sprache=lg, kanal="epub")]
    if s == "710":
        return [lg for lg in b.sprachen if b.kanaele(lg)]
    return None
