"""
READ LAYER — Zentrale Konfiguration
====================================
Alle Parameter, die sich pro Titel, pro Sprache oder pro Lauf aendern,
stehen HIER — niemals hartcodiert in den Modulen.

Von 4 auf 7 Sprachen zu gehen ist eine Aenderung in dieser Datei,
kein Code-Umbau.
"""

import os

# .env-Datei laden (falls vorhanden), damit API-Keys nicht im Code stehen.
# Die .env liegt im Projekt-Wurzelverzeichnis (neben run.py).
try:
    from dotenv import load_dotenv
    _here = os.path.dirname(os.path.abspath(__file__))
    _root = os.path.dirname(_here)
    load_dotenv(os.path.join(_root, ".env"))
except ImportError:
    # python-dotenv nicht installiert -> Keys muessen als Umgebungsvariablen gesetzt sein
    pass

# ============================================================
# PFADE  (AUTOR-ZENTRIERT)
# ============================================================
# Basis ist das readlayer-Wurzelverzeichnis (ein Level ueber config/)
BASE_DIR    = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# Struktur: authors/<autor-slug>/books/<book-slug>/{raw.txt, work/, output/}
#   - Autor = eigene Entitaet (author.json), Werke liegen DARUNTER.
#   - Autor-Ordner = lesbarer Slug (wells-hg); Wikidata-Q-ID nur als Feld in author.json.
#   - index.json (Root) bildet ab: book_slug -> autor_slug  UND  autor_slug -> Q-ID.
# Vorteil: Autor/Werk-Beziehung sauber, App-Suche (alle Werke eines Autors) trivial,
#   Fehler pro Buch analysierbar, Buch/Autor loeschen = ein Ordner.
AUTHORS_DIR = os.path.join(BASE_DIR, "authors")
INDEX_PATH  = os.path.join(BASE_DIR, "daten", "index.json")
LOCAL_TTS_DIR = os.path.join(BASE_DIR, "models")

# OUTPUT_DIR bleibt als Name erhalten (run.py referenziert ihn).
OUTPUT_DIR = AUTHORS_DIR


# ---- Index-Map (zentrale Aufloesung) ------------------------------------
import json as _json

class IndexDefekt(RuntimeError):
    """daten/index.json vorhanden, aber nicht lesbar (Befund 100: frueher still leer -> Index-Verlust)."""


def _load_index() -> dict:
    """index.json laden. Struktur:
       {"books": {"<book_slug>": "<autor_slug>"},
        "authors": {"<autor_slug>": "<Q-ID>"}}
    Defekte Datei -> IndexDefekt (nie still leer, sonst ueberschreibt der naechste Speichervorgang
    den ganzen Index)."""
    if os.path.exists(INDEX_PATH):
        try:
            with open(INDEX_PATH, encoding="utf-8") as f:
                d = _json.load(f)
        except Exception as e:
            raise IndexDefekt(f"{INDEX_PATH} nicht lesbar ({type(e).__name__}: {e})") from e
        if not isinstance(d, dict) or not isinstance(d.get("books"), dict) \
                or not isinstance(d.get("authors"), dict):
            raise IndexDefekt(f"{INDEX_PATH}: Struktur books/authors fehlt")
        return d
    return {"books": {}, "authors": {}}

def _save_index(idx: dict) -> None:
    """Atomar (tmp + os.replace): ein Abbruch hinterlaesst nie einen halben Index."""
    os.makedirs(os.path.dirname(INDEX_PATH), exist_ok=True)
    tmp = f"{INDEX_PATH}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        _json.dump(idx, f, ensure_ascii=False, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, INDEX_PATH)

def author_of(book_id: str) -> str:
    """Liefert den autor_slug zu einem book_slug (aus dem Index)."""
    idx = _load_index()
    a = idx.get("books", {}).get(book_id)
    if not a:
        raise KeyError(
            f"Buch '{book_id}' nicht im Index (index.json). "
            f"Erst anlegen (Anlege-Logik / Stage 08b).")
    return a

def author_dir(author_slug: str) -> str:
    """Wurzelordner eines Autors: authors/<autor-slug>/"""
    return os.path.join(AUTHORS_DIR, author_slug)

USERS_DIR = os.path.join(BASE_DIR, "users")   # private Uploads (TAELLA-User), nie im Katalog

def is_private(book_id: str) -> bool:
    """Privater User-Upload? Index-Eintrag 'user:<uid>' statt autor_slug."""
    try:
        return author_of(book_id).startswith("user:")
    except KeyError:
        return False

def book_dir(book_id: str) -> str:
    """Wurzelordner eines Buchs: authors/<autor>/books/<book_id>/
    Autor wird ueber den Index aufgeloest -> Stages brauchen nur book_id.
    Private Uploads (Index 'user:<uid>') liegen unter users/<uid>/works/<book_id>/ (17.10.2026).
    Sprachweiche (22.10.2026): wer den Werkordner aufloest, bekommt die Sprachrichtung des Werks
    (book.json "originalsprache") in SOURCE_LANGUAGE/TARGET_LANGUAGES gesetzt."""
    idx = _load_index()
    a = idx.get("books", {}).get(book_id)
    if not a:
        a = author_of(book_id)                      # wirft KeyError mit Hinweis
    arch = (idx.get("archiviert") or {}).get(book_id)
    if arch and arch.get("ordner"):                 # archiviert (28.11.2026): Ordner liegt unter archive/werke/
        pfad = os.path.join(BASE_DIR, *arch["ordner"].split("/"))
    else:
        pfad = original_book_dir(book_id, a)
    _werk_sprachen_setzen(book_id, pfad)
    return pfad

# Werk-Archiv (28.11.2026, pipeline/werk_archiv.py): index.json "archiviert": {<book_id>: {datum, wer, grund, ordner, ...}}.
# books[<book_id>] bleibt stehen; book_dir() zeigt fuer archivierte Werke auf den Archivordner.
ARCHIV_WERKE_DIR = os.path.join(BASE_DIR, "archive", "werke")

def archiv_eintrag(book_id: str):
    """Archiv-Eintrag des Werks (dict) oder None."""
    return (_load_index().get("archiviert") or {}).get(book_id)

def original_book_dir(book_id: str, a: str = None) -> str:
    """Regulaerer Werkordner (ohne Archiv-Umleitung): authors/<a>/books/<id> bzw. users/<uid>/works/<id>."""
    a = a or author_of(book_id)
    if a.startswith("user:"):
        return os.path.join(USERS_DIR, a[5:], "works", book_id)
    return os.path.join(author_dir(a), "books", book_id)


# ---- Slug-Bildung -------------------------------------------------------
import re as _re, unicodedata as _ud

def slugify(text: str) -> str:
    """Kleinschreibung, Umlaute/Akzente -> ASCII, nur a-z0-9-, Bindestriche."""
    t = text.strip().lower()
    # deutsche Umlaute bewusst lesbar
    t = (t.replace("ä","ae").replace("ö","oe").replace("ü","ue")
           .replace("ß","ss"))
    # restliche Akzente entfernen (e' -> e)
    t = "".join(c for c in _ud.normalize("NFKD", t) if not _ud.combining(c))
    t = _re.sub(r"[^a-z0-9]+", "-", t).strip("-")
    return t or "unbekannt"

def suggest_author_slug(name_display: str) -> str:
    """Vorschlag: 'H. G. Wells' -> 'wells-hg'. Bei 'Charles Dickens' -> 'dickens-c'.
    NUR Vorschlag -- die Anlege-Logik laesst Ueberschreiben zu."""
    parts = [p for p in _re.split(r"\s+", name_display.strip()) if p]
    if not parts:
        return "unbekannt"
    nachname = parts[-1]
    initialen = "".join(p[0] for p in parts[:-1] if p and p[0].isalpha())
    base = slugify(nachname)
    if initialen:
        base = f"{base}-{slugify(initialen)}"
    return base

def unique_author_slug(name_display: str) -> str:
    """Eindeutiger Slug-Vorschlag (haengt bei Kollision -2, -3 ... an).
    Kollision = Slug existiert im Index, zeigt aber auf ANDERE Q-ID."""
    base = suggest_author_slug(name_display)
    idx = _load_index().get("authors", {})
    if base not in idx:
        return base
    n = 2
    while f"{base}-{n}" in idx:
        n += 1
    return f"{base}-{n}" 


# ============================================================
# SPRACHEN
# ============================================================
# Sprachliste (Katalog 01.11.2026): unterstuetzte Ausgangssprachen, weitere auf Anfrage.
# Sprachpaar und Bestellung stehen NUR in book.json (quellsprache, produkte) und werden ueber
# pipeline/bestellung.py gelesen (b = bestellung.lesen(werk); b.quellsprache, b.zielsprachen, ...).
# SOURCE_LANGUAGE/TARGET_LANGUAGES/ALL_LANGUAGES sind Altschnittstelle: book_dir() setzt sie aus der
# Bestellung des zuletzt aufgeloesten Werks. Stages stellen beim Phase-2-Umbau auf bestellung um.
SPRACHLISTE = ("en", "de", "es", "fr", "it")
SOURCE_LANGUAGE = "en"                        # Altschnittstelle (siehe oben)
TARGET_LANGUAGES = ["de"]
ALL_LANGUAGES = [SOURCE_LANGUAGE] + TARGET_LANGUAGES
_WERK_SPRACHEN_CACHE = {}

def _werk_sprachen_setzen(book_id, pfad):
    """Setzt SOURCE_LANGUAGE/TARGET_LANGUAGES/ALL_LANGUAGES aus der Bestellung (pipeline.bestellung)."""
    global SOURCE_LANGUAGE, TARGET_LANGUAGES, ALL_LANGUAGES
    paar = _WERK_SPRACHEN_CACHE.get(book_id)
    if paar is None:
        paar = ("en", ["de"])
        try:
            from pipeline import bestellung as _b
            b = _b.lesen_ordner(pfad)
            paar = (b.quellsprache, b.zielsprachen or _b.ziel_default(b.quellsprache))
        except (OSError, ValueError):
            pass
        _WERK_SPRACHEN_CACHE[book_id] = paar
    SOURCE_LANGUAGE = paar[0]
    TARGET_LANGUAGES = list(paar[1])
    ALL_LANGUAGES = [SOURCE_LANGUAGE] + TARGET_LANGUAGES

def werk_sprachen(book_id):
    """(quelle, [ziele]) eines Werks; setzt sie zugleich als aktuelle Sprachen."""
    book_dir(book_id)
    return SOURCE_LANGUAGE, list(TARGET_LANGUAGES)

def align_keys():
    """Schluessel im Wort-Alignment (340): Quell-Span, Ziel-Fragment, Ziel-Span.
    EN-Werk: en_span, de, de_span (wie bisher) - DE-Werk: de_span, en, en_span."""
    tgt = TARGET_LANGUAGES[0]
    return f"{SOURCE_LANGUAGE}_span", tgt, f"{tgt}_span"


# Rechte je Werk (CK 22.10.2026): book.json "rechte" = "gemeinfrei" (Default, fehlt das Feld)
# oder "eigene" (eigenes Werk: keine PD-/Todesjahr-Pruefung, keine Wikidata-Abfrage,
# Impressum "Alle Rechte vorbehalten" statt Gemeinfreiheit).
def werk_rechte(book_id):
    """'eigene' | 'gemeinfrei' aus book.json des Werks."""
    try:
        with open(os.path.join(book_dir(book_id), "book.json"), encoding="utf-8") as f:
            r = _json.load(f).get("rechte") or "gemeinfrei"
        if isinstance(r, dict):                     # Bestellung (Phase 2): {art: gemeinfrei|eigene|lizenz|verlag, ...}
            r = r.get("art") or "gemeinfrei"
        r = str(r).strip().lower()
    except (OSError, ValueError, KeyError):
        r = "gemeinfrei"
    return "eigene" if r.startswith("eigen") else "gemeinfrei"

def eigene_rechte(book_id):
    return werk_rechte(book_id) == "eigene"


# ============================================================
# MODELL-ROUTING
# ============================================================
# Welches Modell fuer welche Aufgabe. Austauschbar ohne Code-Aenderung.
# CK 12.10.2026: Gemini nur noch fuer Bild und TTS (inkl. Voice Design); alle Textaufgaben auf DeepSeek.
DEEPSEEK_MAX_OUT = 64000   # Obergrenze max_tokens fuer DeepSeek (17.10.2026: 16000 schnitt das Profil von Peter Pan ab; v4 erlaubt bis 384k)
# CK 26.11.2026: alle DeepSeek-Textaufgaben auf "deepseek-flash" (= V4.1-Flash-1017, Preisliste 26.11.: 0,30/0,006/1,20 $,
# Nebenzeit halb). Alt: v4-pro fuer profiler/pretranslator/translator/caster/modernizer. "deepseek-v4-flash" ist abgekuendigt.
# CK 09.12.2026: "Regie" = Denkarbeit vor der Produktion (Buchverstaendnis, Figuren, Casting, Sprecherzuordnung,
# Ausdrucks-/Regieanweisungen, Klangteppich-Planung) auf Gemini 3.8 Flash; Produktion (Tagging, Uebersetzung,
# Pruefung, Alignment, Modernisierung) bleibt DeepSeek. EU-Modus: Regie-Aufgaben weichen auf REGIE_MODELL_EU aus.
REGIE_MODELL = "gemini-3.8-flash"
REGIE_AUFGABEN = ("profiler", "caster", "ssml", "struktur")
REGIE_MODELL_EU = "lyc/moonshotai/kimi-k3.1-pro"   # CK 12.12.2026: Kimi bei Lyceum (Berlin, EU); vorher deepseek-flash ueber Mistral (Preview = Training erlaubt)
FIGUREN_MODELL_EU = REGIE_MODELL_EU               # 210 Figurentabelle im EU-Modus
REGIE_DENK_BUDGET = 4096                # Gemini-Denkbudget je Aufruf, wenn der Aufrufer keins setzt (kommt zu max_tokens dazu)
MODELS = {
    "tagger":        "deepseek-flash",      # Stage 50: Segmentierung (12.10.2026, vorher gemini-2.5-flash-lite)
    "profiler":      "gemini-3.8-flash",     # 210 Profil/Figuren, 600 Klappentext (Regie, CK 09.12.2026; vorher deepseek-flash)
    "pretranslator": "deepseek-flash",       # Stage 02: Kontext-Vooruebersetzung
    "translator":    "deepseek-flash",       # Stage 03: Satzgenaue Uebersetzung
    "backtranslator": "deepseek-flash",     # Stage 330: Rueckuebersetzung (02.11.2026, vorher translator = pro; CK)
    "validator":     "deepseek-flash",      # Stage 55: Pruefung (12.10.2026, vorher gemini-2.5-flash = Kostenfalle durch Denk-Token)
    "ssml":          "gemini-3.8-flash",    # Stage 56: Audio-Regie (Regie, CK 09.12.2026; vorher deepseek-flash)
    "tts":           "gemini-3.8-flash-tts",   # Stage 40/58: Sprachsynthese (08.10.2026, vorher gemini-2.5-pro-tts)
                                               # Alternative billiger: "gemini-3.8-flash-lite-tts"
    "aligner":       "deepseek-flash",      # Stage 54a: Wort/Phrasen-Alignment (reasoning-frei, robustes JSON)
}

# TTS-Backend (pipeline/tts_client.py):
#   "gemini_api" = Gemini-API / Interactions-Endpoint, Key GEMINI_API_KEY.
#                  PFLICHT fuer gemini-3.8-*-tts (gibt es NICHT in Cloud Text-to-Speech).
#                  Steuerung: wortgetreuer Text + KURZER style (speech_metadata).
#   "cloud_tts"  = alter Weg (Cloud Text-to-Speech, Service-Account) -- nur fuer
#                  gemini-2.5-*-tts / gemini-3.1-flash-tts-preview. Zum Zurueckschalten
#                  BEIDES aendern: TTS_BACKEND = "cloud_tts" und MODELS["tts"] = "gemini-2.5-pro-tts".
TTS_BACKEND = "gemini_api"

# Sprache festigen (12.10.2026, CK: Erzaehlerin kippte in Alice DE ins Franzoesische/Englische).
# Wird jedem Gemini-TTS-Aufruf der Sprache als style vorangestellt (kurz halten).
TTS_SPRACH_STIL = {
    "de": "Native German speaker, standard German (Hochdeutsch) pronunciation throughout.",
    "en": "Native British English speaker.",
}

# DE-Stimme fuer Stage 58, wenn KEINE LibriVox-Aufnahme die Fassung liefert (10.10.2026):
#   "thorsten"    = lokal, Piper de_DE-thorsten-high (s501_vertonung_thorsten), gratis, limitfrei
#   "gemini"      = Gemini-TTS (s500_vertonung_gemini), dramatisiert, kostet
#   spaeter: "kartoffelbox" (Chatterbox-Finetune, MIT) -- noch nicht eingerichtet
TTS_ENGINE_DE = "thorsten"
# Chatterbox-LoRA je Sprache (CK 18.10.2026): mix_v1 = Standard fuer Deutsch (Single Speaker + Erzaehler).
# book.json "tts_lora" uebersteuert je Werk ("aus" = ohne Adapter).
TTS_LORA = {"de": "mix_v1"}
# Registrierte LoRA-Adapter (Phase 2, Stage 410/500): Freigabe durch Admin nach Bewertungsschritt 6.
# 410 haelt Name + Version je Stimme in casting.json; 500 Basic nutzt nur freigegebene Adapter dieser Version.
LORA_ADAPTER = {"mix_v1": {"version": "1", "freigegeben": True, "datei": "gpu_lora/adapter/mix_v1.safetensors"},
                "ramona_v1": {"version": "1", "freigegeben": False, "datei": "gpu_lora/adapter/ramona_v1.safetensors"}}

# Preise fuer den Kostenzaehler (pipeline/usage_log.py), USD je 1 Mio. Token.
# DeepSeek: Spitzenpreise (Nebenzeit rechnet usage_log automatisch zum halben Preis), Stand 10.10.2026.
# Gemini: Developer-API-Preisliste laut CK, Stand 10.10.2026. "ab" = Preiswechsel zum Datum,
# "gross" = Aufschlag ab Schwelle Eingabe-Token je Aufruf. Fehlt ein Modell, werden nur Token gezaehlt.
MODAL_L4_USD_H = 0.80   # Modal L4, reiner GPU-Listenpreis $/h (CPU/RAM extra, s. MODAL_AUFSCHLAG_CHATTERBOX)
MODAL_RAND_S = 10        # s je neuem Container ausserhalb der Messung (Start, Ausklang); Alice Kap. 7, 14.12.2026
MODAL_A10G_USD_H = 1.10  # Modal A10G, GPU-Listenpreis $/h (Modal-Rechnung 28.11.: 1,67 $ ~ 91 min)
# Modal-Rechnung / im Kapitel gemessene GPU-Zeit (zum Preis der zugeteilten GPU) fuer Chatterbox 500:
# Container-Start, Leerlauf bis Abschalten, CPU, RAM. Kalibriert War of the Worlds DE 28.11.2026:
# Modal 1,95 $ (A10G 1,67, L4 0,14, CPU 0,07, RAM 0,07) zu 86,8 + 1,5 min gemessen (~90 % A10G) -> 1,25.
MODAL_AUFSCHLAG_CHATTERBOX = 1.25
MODAL_T4_USD_H = 0.59   # Modal T4 (Pruefaligner 345, bisher PREIS_T4_S 0.000164 $/s)
# Stueckpreise USD je Aufruf (usage_log.log_stueck). None = Preis unbekannt, nur Anzahl gezaehlt.
# Kostenangebot 095 (Selbstkosten-Schaetzung, USD je 100.000 Zeichen Werktext). Text: Mediane aus kosten.jsonl
# (01.11.2026, ~35 Werke). Audio (CK 27./28.11.2026): Produktionslinie Modal = Fish Drama 3 selbst gehostet,
# nur Rechenzeit. Saetze = ERSTER Durchlauf Monte Cristo 1-1 (382.130 Zeichen, 15 Kap., 8,4 h Audio, 49 % Rede,
# 19 VC-Figuren), Nachbesserungen (1,98 $ = ~45 %) nicht eingerechnet. Eine Erzaehlerspur je Sprache – Hoerbuch und
# Hoerspiel teilen sie (CK); 520/530 laufen je Spur (Hoerbuch-Spur, Hoerspiel-Spur).
ANGEBOT_USD_100K = {
    "grund": 0.18,              # 200 Tagger + 210 Profil + 600 Klappentext + 610 Cover
    "modernisierung": 0.07,     # 120 (nur fassung modernisiert)
    "uebersetzung": 1.55,       # je Zielsprache: 300 + 310 + 330
    "anker": 0.11,              # je TAELLA-Zielsprache: 340
    "vertonung": 0.19,          # je Audiosprache: 500 Fish Drama 3, Modal H100 (MC 0,962 $ minus Kaltstart)
    "caster": 0.03,             # je Audiosprache: 410 Stimmenwahl (MC 0,112 $)
    "pruefung": 0.12,           # je Spur: 520 Whisper-Pruefung + Lautheit, Modal L4 (MC 0,454 / 0,335 $)
    "wortzeiten": 0.03,         # je TAELLA-Spur: 530 Forced Alignment (MC 0,122 / 0,086 $)
    "vc": 0.29,                 # je Hoerspiel-Sprache bei 100 % Rede: 510 Chatterbox-VC A10G (MC 0,547 $ bei 49 %)
    "trennung": 0.035,          # je Hoerspiel-Sprache: 540 Trennung, Modal T4 (MC 0,134 $)
    "regie": 0.33,              # je Hoerspiel-Sprache: 420 Sprecherzuordnung + 430 Fish-Regie (MC 1,269 $)
    "hoerbuch_basic": 0.50,     # nur s500_vertonung_gemini (Altlinie Gemini-TTS)
    "hoerbuch_premium": 1.50,   # nur s500_vertonung_gemini (Altlinie Gemini-TTS)
}
ANGEBOT_TEPPICH = {"zeichen_je_szene": 8000, "caster_100k": 0.03}   # Klangteppich (550): Szenen ~ Zeichen / 8000; Clip-Preis TEPPICH["usd_je_clip"], einmal je Werk (gilt fuer alle Sprachen)
ANGEBOT_KALTSTART_USD = 0.23      # je Audiosprache fix: Kaltstart Fish H100 (MC 206 s)
ANGEBOT_REDE_STANDARD = 0.25      # Rede-Anteil, wenn die Hoerspiel-Eignung keinen liefert
ANGEBOT_QWEN_USD_FIGUR = 0.02     # QWEN-Stimmdesign je neue Figur (~4 Kandidaten + Referenz, Modal)
ANGEBOT_FIGUREN_STANDARD = 8      # Figurenzahl, wenn die Hoerspiel-Eignung keine liefert
ANGEBOT_EUR_JE_USD = 0.86   # Anzeige Monitor 095 in € (Wert aus Vertrieb/Pricing-Simulator; von CK bestaetigt 27.11.2026)
STUECKPREISE = {
    "gemini-voice-design": None,   # Voice Design (Stimme anlegen); Muster-TTS laeuft ueber gemini-3.8-flash-tts
    "gcs_upload_gb": 0.0,          # Stage 710: Upload-Eingang kostenlos; Bytes werden fuer Speicher/Abfluss mitgeloggt
    "fish-drama-3": 15.0 / 1e6,    # Fish-API je Byte Text (Listenpreis $15/Mio. Bytes, AP Fish-Regie 25.11.2026)
}
# Fish Audio (AP Fish-Regie 25.11.2026): bis Modal-Hosting ueber die API (.env FISH_AUDIO_API)
FISH_API = "https://api.fish.audio"
FISH_MODELL = "drama-3"
# Standard-Motor fuer Audio, wenn book.json kein audio_motor nennt (CK 28.11.2026: Fish als Default fuer ALLE Stufen;
# Fish auf Modal mit eigenen Gewichten ist bei grossen Laeufen nicht langsamer als Chatterbox, Prosodie-Anweisungen
# kommen nur bei Fish an). "gemini" = klassisch (basic -> Chatterbox, premium/drama -> Gemini).
AUDIO_MOTOR_STANDARD = "fish"
# Weiche Audio-Produktion (Umbau 14.12.2026), wenn book.json kein audio_produktion nennt:
# "alt" = Stages 500 510 520 530, "neu" = eine Stage 500 (pipeline/s500_produktion.py). Wird mit Etappe 6 "neu".
AUDIO_PRODUKTION_STANDARD = "alt"
FISH_USD_JE_MIO_BYTES = 15.0
# AP Fish-Modal 25.11.2026: Weiche fish_weg api|modal|auto (book.json, Standard auto), Self-Hosting gpu_fish/fish_modal.py
FISH_REGIE_PARALLEL = 5          # 430: Kapitel gleichzeitig (Momente)
FISH_MODAL_FREI = True           # CK-Freigabe 25.11.2026 (Pruefblock + Prosodietest SGLang-Omni = fish-speech hoerbar gleich)
FISH_MODAL_AB_ZEICHEN = 25000    # auto: Zeichen je Sprache (Bloecke inkl. Anweisungen) >= Schwelle -> modal
                                 # 15.12.2026 (CK): 60.000 -> 25.000, Gleichstand API/H100 gemessen 20.500-23.500 Zeichen
FISH_MODAL_GPU = "H100"          # Preisannahme (gpu_fish: READLAYER_FISH_GPU, Standard H100,L40S)
FISH_MODAL_RTF = 0.025           # GPU-s je Audio-s ohne Kaltstart, inkl. FA; gemessen Monte-Cristo 1-1 (187 Bl., 8,4 h, 16 parallel): 0,022
FISH_ZEICHEN_JE_AUDIO_S = 13.3   # gesprochene Zeichen (ohne Anweisungen) je Audio-s, gemessen DE Monte-Cristo: 401.318 Z. / 30.268 s
FISH_MODAL_KALTSTART_S = 210     # SGLang-Omni inkl. JIT-Kernel gemessen 175-206 s
FISH_MODAL_AUFSCHLAG = 1.2       # Modal-Rechnung / reine GPU-Zeit (CPU, RAM; Monte-Cristo 1,15 $ zu 0,96 $ GPU)
MODAL_H100_USD_H = 3.95          # Modal-Listenpreis (Schaetzung)
MODAL_L40S_USD_H = 1.95          # Modal-Listenpreis (Schaetzung)
PREISE = {
    "deepseek-v4-pro":       {"in": 1.32, "cache": 0.044, "out": 3.96},
    "mistral-large-2512":    {"in": 0.50, "cache": 0.05, "out": 1.50},   # Mistral Large 3, Listenpreis 26.11.2026 (Cache-Rabatt Annahme)
    "mistral-small-latest":  {"in": 0.15, "cache": 0.015, "out": 0.60},
    "mistral-large-4":       {"in": 0.70, "cache": 0.07, "out": 2.10},   # Mistral Large 4, Preis CK 28.11.2026 (Denk-Token = Output)
    "mistral-large-4-0":     {"in": 0.70, "cache": 0.07, "out": 2.10},
    "mistral-large-latest":  {"in": 0.70, "cache": 0.07, "out": 2.10},
    "deepseek-v4-1-flash-1017": {"in": 0.30, "cache": 0.007, "out": 1.20},  # DeepSeek V4.1 Flash bei Mistral (EU), Preis 28.11.2026
    "deepseek-v4-flash":     {"in": 0.30, "cache": 0.006, "out": 1.20},
    "deepseek-flash":        {"in": 0.30, "cache": 0.006, "out": 1.20},
    "lyc/moonshotai/kimi-k3.1-pro": {"in": 2.00, "cache": 0.20, "out": 10.00},  # Lyceum Listenpreis 12.12.2026 (1,80/0,18/9,00 EUR)
    "or/moonshotai/kimi-k3.1-pro": {"in": 2.00, "cache": 0.50, "out": 10.00},  # Regie (12.12.2026); Listenpreis Verda/Lyceum, OpenRouter meldet echte Kosten
    "gemini-2.5-pro":        {"in": 1.25, "out": 10.00,
                              "gross": {"schwelle": 200000, "in": 2.50, "out": 15.00}},
    "gemini-2.5-flash":      {"in": 0.30, "out": 2.50},      # Audio-Eingabe 1,00 (nicht genutzt)
    "gemini-2.5-flash-lite": {"in": 0.10, "out": 0.40},      # Audio-Eingabe 0,30 (nicht genutzt)
    "gemini-3.8-flash":      {"in": 0.375, "out": 1.875, "ab": {"2027-01-01": {"in": 0.75, "out": 3.75}}},
    "gemini-3.7-flash":      {"in": 0.375, "out": 1.875, "ab": {"2027-01-01": {"in": 0.75, "out": 3.75}}},
    "gemini-3.6-flash":      {"in": 1.35, "out": 6.75, "ab": {"2027-01-01": {"in": 2.70, "out": 13.50}}},
    # Bildausgabe: 30 $ je 1 Mio. Ausgabe-Token = 0,034-0,050 $ je 1K-Bild (1.120-2.000 Token),
    # bestaetigt durch Preisliste 10.10.2026. Fehlgeschlagene/blockierte Anfragen kosten nichts.
    "gemini-2.5-flash-image":{"in": 0.30, "out": 30.00},
    # TTS (Einfuehrungspreis bis 31.12.2026, danach doppelt): 25 Audio-Token/s -> ca. 0,81 $ je Audiostunde
    "gemini-3.8-flash-tts":  {"in": 0.50, "out": 9.00, "ab": {"2027-01-01": {"in": 1.00, "out": 18.00}}},
}

# Ueberlauf (08.10.2026): Ist Googles Tageskontingent leer (Tier 1: 100 Abrufe/Tag
# fuer gemini-3.8-flash-tts), schaltet tts_client fuer den Rest des Laufs auf fal.ai
# um -- gleiches Modell, gleiche Stimmen, aber ca. 3x teurer ($0.045 / 1000 Zeichen).
# "" = kein Ueberlauf (Lauf bricht dann sauber ab).
TTS_OVERFLOW = "fal"

# Blockgroesse fuer Stage 58 (Saetze pro TTS-Abruf). Groesser = weniger Abrufe.
# Vorher 6/8/10. Neu groesser wegen 100-Abrufe-Grenze; an c004 testen.
TTS_BLOCK_MIN, TTS_BLOCK_IDEAL, TTS_BLOCK_MAX = 15, 20, 25

# TTS-Stimme (eine der 30 Gemini-Stimmen, z.B. Kore, Puck, Charon, Zephyr)
TTS_VOICE = "Charon"

# Drosselung zwischen TTS-Calls (Sekunden), um Rate-Limits zu vermeiden.
# Preview-TTS-Modelle haben enge Limits. Bei "quota exceeded" erhoehen.
TTS_DELAY_SECONDS = 6


# ============================================================
# QUALITAETS-SCHWELLEN
# ============================================================
VALIDATION_THRESHOLD = 90   # Mindest-Score (0-100) bei Rueckuebersetzung
FLAG_MAX_ANTEIL      = 0.03  # QF-6: max. Anteil Saetze unter Schwelle (Stage 55), sonst Stopp vor 56
FLAG_ANTEIL_AB_SAETZEN = 300  # QF-6: Anteilsregel erst ab so vielen bewerteten Saetzen (24.10.2026)
FLAG_MAX_KLEIN       = 10    # QF-6: darunter Stopp ab so vielen geflaggten Saetzen
# QF-6: Pruefstopps (54 -> vor 55, 55 -> vor 56) uebergehen mit Umgebungsvariable READLAYER_WEITER=1
MAX_REWORK_PASSES    = 2     # Wie oft ein durchgefallener Chunk nachbearbeitet wird


# ============================================================
# TAG-SCHEMA
# ============================================================
# Format: c<NNN>_<prefix><NNNNN>  — reines ASCII, sortierbar, lesbar
CHAPTER_DIGITS  = 3   # c001 .. c999
SEQUENCE_DIGITS = 5   # 00001 .. 99999

# Gueltige Tag-Typen und ihre Praefixe
TAG_TYPES = {
    "s":    "s",     # narrative sentence (default)
    "h":    "h",     # chapter heading / section title
    "dl":   "dl",    # dialog line (standalone quote)
    "qt":   "qt",    # block quotation, inscription, sign
    "vs":   "vs",    # verse/song stanza (AP 58: Lieder als eigene Knoten, Zeilen mit \n)
    "p":    "p",     # paragraph break (no audio, text = "")
    "fn":   "fn",    # footnote
    "ep":   "ep",    # epigraph
    "tt":   "tt",    # title page element
    "skip": "skip",  # decorative separators, page numbers (no audio)
}
# Typen ohne Audio (werden im TTS-Schritt uebersprungen)
NO_AUDIO_TYPES = ["p", "tt", "skip"]


# ============================================================
# PAUSEN-DRAMATURGIE (Audio-Regie)
# ============================================================
# Dramaturgische Stille NACH einem Tag, in Millisekunden.
# Gehoert NICHT ins Audio selbst (Schnipsel bleiben wortgenau geschnitten),
# sondern ins Manifest — der Player/Zusammenbau fuegt die Stille ein.
# So bleibt maximale Granularitaet fuers Alignment UND steuerbare Dramaturgie.
PAUSE_AFTER_MS = {
    "h":    900,   # nach Ueberschrift: laenger, Erwartung aufbauen
    "s":    350,   # normaler Satz: kurzer Atemzug
    "dl":   450,   # nach Dialogzeile: etwas mehr Raum
    "qt":   600,   # nach Zitat/Inschrift: wirken lassen
    "vs":   700,   # nach Liedstrophe
    "ep":   700,   # nach Epigraph
    "fn":   300,   # Fussnote
    "p":    800,   # Absatzgrenze: deutliche Pause (kein Audio, nur Stille)
    "tt":   500,   # Titelseite
    "skip": 0,     # kein Audio, keine Pause
}
# Satzende-Verfeinerung: zusaetzliche ms je nach Schluss-Satzzeichen
PAUSE_BY_PUNCTUATION = {
    ".": 0,    # Standard (bereits im Typ-Wert enthalten)
    "!": 150,  # Ausruf: etwas nachklingen
    "?": 200,  # Frage: laenger offen lassen
    ":": -100, # Doppelpunkt leitet weiter -> kuerzer
    ";": -50,
    ",": -150, # haengt weiter -> deutlich kuerzer
}


# ============================================================
# MARKUP-KONVENTION (manuelle Vorbereitung)
# ============================================================
# AP 58: Vorbereitungs-Marke fuer Lied-/Versstrophen (tools/pooh_vorbereiten.py) -> s200 setzt Typ vs
VERS_MARKE = "\u3014V\u3015"

MARKERS = {
    "title":    "###TITLE###",
    "author":   "###AUTHOR###",
    "chapter":  "###CHAPTER###",
    "footnote": "###FOOTNOTE###",
    "epigraph": "###EPIGRAPH###",
}


# ============================================================
# COVER / DARSTELLUNG
# ============================================================
# Eine Quelle fuer die Cover-Hintergrundfarbe: Bild-Hintergrund (Stage 21),
# Fallback-Flaeche und Lesbarkeits-Schleier (Stage 30) lesen ALLE hieraus.
COVER_BG = "#faf8f4"   # warmes Weiss -- Source of Truth fuer Bild, Fallback, Schleier


# ============================================================
# LAUF-MODUS
# ============================================================
# "mock"  = simulierte API-Antworten (kein Key noetig, kein Kosten, schnelle Tests)
# "live"  = echte API-Calls (Keys noetig, kostet Geld, echte Qualitaet)
RUN_MODE = "live"

# API-Keys werden NUR im live-Modus gelesen (aus Umgebungsvariablen / .env)
DEEPSEEK_API_KEY = os.environ.get("DEEPSEEK_API_KEY", "").strip()
GEMINI_API_KEY   = os.environ.get("GEMINI_API_KEY", "").strip()
MISTRAL_API_KEY = (os.environ.get("MISTRAL_API_KEY") or "").strip()   # EU-Variante D (26.11.2026)
# EU-Modus (28.11.2026, pipeline/eu_modus.py): True = alle Werke; je Werk book.json "modus": "eu" | "standard".
# DeepSeek-Aufgaben laufen dann ueber Mistral (api.eu.mistral.ai, deepseek-v4-1-flash-1017), Gemini/OpenRouter/Fish-Cloud gesperrt.
EU_MODUS = False
MISTRAL_EU_AUFSCHLAG = 1.1     # Regionaler Endpunkt: Aufschlag laut Drittquellen (Aug. 2026), mit Mistral-Rechnung pruefen
# Modal-Region (Datenfluss-Protokoll + EU-Modus, 28.11.2026). Modal bindet die Region JE FUNKTION im Code (region=, 1,15x),
# nicht im Konto: alle gpu_*/…_modal.py lesen sie aus der Umgebung READLAYER_MODAL_REGION (hier gesetzt, an `modal run`-
# Unterprozesse vererbt). "us" = ohne Bindung (wie bisher, Routing ueber us-east); sonst Modal-Regionsname (z. B. "eu" –
# genauen Namen mit Modal klaeren), danach die deployten Modal-Apps neu bereitstellen. EU-Werke stoppen vor jedem
# Modal-Job, solange hier nicht "eu" steht. Offen bei Modal: Speicherort der Volumes (readlayer-tts, readlayer-fish).
MODAL_REGION = "us"
os.environ["READLAYER_MODAL_REGION"] = MODAL_REGION      # config ist massgeblich
LYCEUM_API_KEY = (os.environ.get("LYCEUM_API_KEY") or os.environ.get("Lyceum_API_KEY") or "").strip()   # Lyceum (Berlin), Modellname "lyc/<anbieter>/<modell>" (12.12.2026)
LYCEUM_URL = "https://api.lyceum.technology/openai/v1/chat/completions"
OPENROUTER_API_KEY = (os.environ.get("OPENROUTER_API_KEY") or os.environ.get("OPEN_ROUTER_API_KEY") or os.environ.get("open_router") or "").strip()   # Modelltests: MODELS-Eintrag "or/<anbieter>/<modell>"
FAL_KEY          = (os.environ.get("FAL_KEY") or os.environ.get("FAL.AI_API_KEY") or "").strip()
GCS_BUCKET       = os.environ.get("GCS_BUCKET", "readlayer-taella-content").strip()
# Stage 710 Auslieferung (AP 710a, 03.11.2026): Standardziel gcs | lokal[:PFAD]; lokal = public/ der TAELLA-App
# CK 23.11.2026: solange es keine Mobile App gibt, ist das Mockup (lokal) das Standardziel (Status/Gate);
# danach AUSLIEFERUNG_ZIEL=gcs und AUSLIEFERUNG_ZUSATZ=lokal (Mockup bleibt Kurationsplattform, bekommt jede Auslieferung mit).
# CK 08.12.2026: ab sofort beides – Standardziel lokal (Mockup, Status) + Zusatz gcs (Cloud/APK) bei jedem Lauf.
AUSLIEFERUNG_ZIEL = os.environ.get("AUSLIEFERUNG_ZIEL", "lokal").strip() or "lokal"
AUSLIEFERUNG_ZUSATZ = [z.strip() for z in os.environ.get("AUSLIEFERUNG_ZUSATZ", "gcs").split(",") if z.strip()]   # weitere Ziele ohne Status
APP_PUBLIC = os.environ.get("APP_PUBLIC", os.path.join(os.path.dirname(BASE_DIR), "taella-app", "public"))
AUSLIEFERUNG_BITRATE = {"taella": "128k", "epub": "64k", "extern": "192k"}   # MP3 je Kanal (Regler --bitrate)
# Stage 710 Kanal Extern (AP 710b): Plattformen fuer das Paket; gemini True = nimmt Gemini-Audio (Premium/Drama) an,
# False = nein, None = Rueckfrage (RECHT_gemini_tts_verwertung.md). Premium/Drama nur bei "extern" in GEMINI_AUDIO_KANAELE.
EXTERN_PLATTFORMEN = {"google_play": {"name": "Google Play Books", "gemini": True},
                      "spotify": {"name": "Spotify (Findaway)", "gemini": None},
                      "acx": {"name": "ACX / Audible", "gemini": False},
                      "apple": {"name": "Apple Books", "gemini": False},
                      "inaudio": {"name": "INaudio", "gemini": False}}


# ============================================================
# HILFSFUNKTIONEN
# ============================================================
def _ensure(d: str) -> str:
    """Ordner anlegen, falls noch nicht vorhanden; Pfad zurueckgeben."""
    os.makedirs(d, exist_ok=True)
    return d

def work_dir(book_id: str) -> str:
    """Zwischenstand-Ordner eines Buchs: books/<book_id>/work/"""
    return _ensure(os.path.join(book_dir(book_id), "work"))

def output_dir(book_id: str) -> str:
    """Ausgabe-Ordner eines Buchs: books/<book_id>/output/"""
    return _ensure(os.path.join(book_dir(book_id), "output"))

def work_path(book_id: str, stage: str) -> str:
    """Pfad fuer einen Zwischenstand: books/<book_id>/work/<stage>.json
    (Signatur unveraendert -> Stages muessen nicht angepasst werden.)"""
    return os.path.join(work_dir(book_id), f"{stage}.json")

def output_path(book_id: str, suffix: str = "final.json") -> str:
    """Pfad fuer finale Auslieferung: books/<book_id>/output/<suffix>"""
    return os.path.join(output_dir(book_id), suffix)

def raw_path(book_id: str, suffix: str = "marked.txt") -> str:
    """Pfad fuer Roh-/Marked-Text: books/<book_id>/raw.txt
    (Suffix-Parameter bleibt fuer Abwaertskompatibilitaet erhalten, wird aber
    ignoriert -- der Rohtext heisst im Buchordner einheitlich 'raw.txt'.)"""
    return os.path.join(_ensure(book_dir(book_id)), "raw.txt")


# ============================================================
# MODUL ALS 'config'-OBJEKT VERFUEGBAR MACHEN
# ============================================================
# Erlaubt das in run.py und den Stages genutzte Muster:  from config import config
# -> "config" verweist dann auf dieses Modul selbst, sodass config.work_path(...) etc.
#    unveraendert funktionieren. (Kein Umbau der Stages noetig.)
import sys as _sys
config = _sys.modules[__name__]


# ============================================================
# CASTING / STIMMEN-ARCHIV (Stage 57, seit 11.10.2026)
# ============================================================
# Register aller designten Stimmen (Samenbank), werkuebergreifend.
STIMMEN_DIR = os.path.join(BASE_DIR, "stimmen_archiv")
# CK 12.12.2026 (Regie-Nagelprobe Dieb von Bagdad): Kimi K3.1 Pro schlaegt Gemini 3.8 Flash bei Figurentabelle (210)
# und Sprecherzuordnung (420) – 21 vs. 19 von 26 strittigen Faellen, 18 s statt 683 s, keine leeren Antworten.
# Profil/Klappentext (profiler) und Audio-Regie (ssml) bleiben auf REGIE_MODELL (ungetestet).
KIMI_REGIE = "or/moonshotai/kimi-k3.1-pro"
MODELS["struktur"] = KIMI_REGIE                # 120 Struktur-Schritt: Titelei/Verzeichnis/Kapitel (16.12.2026, Probelauf Amok + Grimm)
MODELS["caster"] = KIMI_REGIE                  # 410 Casting, 420 Sprecher, 430 Fish-Regie, 550 Klangteppich (vorher Gemini, 09.12.2026)
FIGUREN_MODELL = KIMI_REGIE                    # 210 Figurentabelle ganzes Buch (pipeline/figuren.MODELL)
OPENROUTER_MAX_OUT = 64000                     # Kimi-Figurentabelle schnitt bei 32k ab (Denk- + Ausgabetoken)
CASTING_AKTIV = False          # True = Stage 57 fuer ALLE Werke; sonst nur book.json besetzung_modus
CASTING_AUTO_DESIGN = False    # True = fehlende Stimmen im Pipeline-Lauf automatisch designen
CASTING_SCHWELLE = 70          # Mindest-Passung (0-100) fuer Wiederverwendung aus dem Archiv
CASTING_MIN_F0_ABSTAND = 0.12  # Grundton-Mindestabstand zu Ensemble-Stimmen gleichen Geschlechts
CASTING_MAX_ENSEMBLE = 15      # max. eigene Figurenstimmen je Werk (ohne Erzaehler)
CASTING_MIN_ANTEIL = 2.0       # min. Dialoganteil in % fuer eine eigene Stimme
CASTING_GENRE_ERZAEHLER = {    # Erzaehler je Genre (CK, 11.10.2026)
    "maerchen": "grossmutter_a",
    "abenteuer": "herr_a",
    "krimi": "herr_a",
    "grosses_werk": "herr_b",
}

TTS_PARALLEL = 8               # gleichzeitige Gemini-TTS-Anfragen (Tier 2 seit 11.10.2026)

# AP 62 (29.10.2026): Sprachfeld zentral an Gemini-TTS (an), Hoerspiel-Hybrid als Stufe 510 (nur fuer HYBRID_WERKE).
TTS_SPRACHFELD = True
HYBRID_WERKE = []          # Werk-IDs, fuer die Stufe 510 laeuft (leer = aus)
HYBRID_TESTDIR = ""        # gesetzt = Stufe 510 arbeitet nur in diesem Ordner (Produktion unberuehrt)
HYBRID_SCHNITT = "modal"   # AP 62 Punkt 4: Schnitt-Zeitpunkte auf Modal (gpu_fa/schnitt_modal.py); sonst "cpu"

# ============================================================
# ANBIETERGRENZEN (AP Parallele Spuren 22.11.2026, pipeline/grenzen.py)
# ============================================================
# EIN Zaehler ueber alle gleichzeitig laufenden Stages und Werke (dateibasiert mit Sperre in GRENZEN_DIR).
# "gleichzeitig" = Plaetze (Semaphor), "ttl_s" = Ablauf einer Belegung (abgestuerzter Prozess),
# "rpm_ziel"/"rpd" = Taktgeber + Tageszaehler (Tageswechsel Mitternacht Pazifik = 09:00 MEZ).
# Umgebung READLAYER_GRENZE_<ANBIETER>=N ueberschreibt "gleichzeitig".
GRENZEN_DIR = os.path.join(BASE_DIR, "cache", "grenzen")
GRENZEN = {
    # Modal: Plan-Grenze 10 parallele Jobs (hart). Angeschlossen: 340 Pruefaligner, 500 Chatterbox + Satzpruefung,
    # 510/530 Wortzeiten, 520 Whisper, 540 Messung, 640 (spuren.modal_map / modal_platz).
    "modal":      {"gleichzeitig": 10, "ttl_s": 6 * 3600},
    # DeepSeek: Konto-Grenze 500 (v4-pro) / 2.500 (v4-flash) gleichzeitig, kein Aufpreis.
    # Standard 12 Spuren ueber alles, regelbar. Angeschlossen: api_layer (jeder DeepSeek-Aufruf).
    "deepseek":   {"gleichzeitig": 12, "ttl_s": 900, "konto": {"deepseek-v4-pro": 500, "deepseek-v4-flash": 2500, "deepseek-flash": 2500}},
    # Mistral (EU-Modus, 28.11.2026): Konto 333 Anfragen/min, 10 Mio. Token/min (Header 28.11.). Angeschlossen: api_layer.
    "mistral":    {"gleichzeitig": 24, "ttl_s": 900},
    # Gemini 3.8 Flash TTS, Tier 2 (AI Studio 22.11.2026): 1.000 RPM, 100K TPM, 10.000 RPD.
    # Ziel 500 RPM (Puffer). Angeschlossen: tts_client._gemini_call.
    "gemini_tts": {"rpm_ziel": 500, "rpm": 1000, "rpd": 10000},
}
SPUREN_310 = 12          # Standard gleichzeitige Aufrufe in Stage 310 (book.json uebersetzung_spuren, --spuren)
SPUREN_STANDARD = 12     # alle Stages mit parallelen Spuren (pipeline/spuren.py), je Werk/Stage regelbar
SPUREN = {               # Abweichungen je Stage (Jobs gleichzeitig; Anbietergrenzen gelten zusaetzlich)
    "500": 8,            # Gemini-TTS Bloecke (Takt 500 RPM zentral)
    "510": 8,            # Gemini-TTS Takes
    "650": max(1, (os.cpu_count() or 4) - 1),   # ffmpeg je Kapitel, CPU-Kerne
    "520": max(1, (os.cpu_count() or 4) - 1),   # Schnitt/Tempo (ffmpeg je Satz)/Lautheit je Kapitel, CPU-Kerne
}

# Kostenfreigabe 500/503/510/511 AUS (CK 26.11.2026: "Wand komplett rausnehmen").
# Schaetzungen unter diesem Betrag laufen ohne Freigabe; Rueckbau auf 0.01 = Freigabe wieder an.
KOSTEN_KLEINBETRAG_USD = 1e9

# Segment-Lautheit Stage 520 (pipeline/lautheit.py, AP Lautheit 27.11.2026; Regler pruefung_regler segment_lautheit).
# Offset in dB auf das Segmentziel (-19 LUFS) je Sprechanweisung aus 430 (moment.vortrag / moment.nonverbal);
# Werk ueberschreibt per book.json lautheit_offsets {"vortrag": {"fluestern": -4}}.
LAUTHEIT_OFFSETS = {"vortrag": {"fluestern": -3.0, "leise": -1.5, "normal": 0.0},
                    "nonverbal": {"seufzen": -1.5, "gaehnen": -1.5}}
LAUTHEIT_KALIB_STD = 2.5   # LUFS - aktiver RMS (dB) fuer Kurzsegmente < 3 s ohne Kapitelwert (gemessen Monte Cristo DE, Median 2,54)
# Kapitel-Mastering: leichte Kompression am festen Arbeitspunkt (Kapitel vorher auf vor_lufs), ffmpeg acompressor (RMS)
LAUTHEIT_KOMPRESSOR = {"an": True, "vor_lufs": -23.0, "schwelle_db": -20.0, "ratio": 2.0, "attack_ms": 10.0,
                       "release_ms": 200.0}


# ============================================================
# STAGE 550 KLANGTEPPICH (30.11.2026) - Endpunkt/Modell hier, nicht im Code
# ============================================================
TEPPICH = {
    "endpunkt": "fal-ai/stable-audio-3/small/sfx/text-to-audio",   # fal.ai; spaeter eigene Gewichte auf Modal (EU-Verlagsmodus)
    "sekunden": 60,
    "usd_je_clip": 0.03,
    "negativ": "music, melody, drums, singing, intelligible speech, distortion",
    "key_env": "FAL.AI_API_KEY",                                    # nur Name; Wert nie loggen
    "crossfade_s": 3.0,
    "blende_s": 1.5,
    "pegel_db": -15.0,        # CK 17.12.2026 nach Hoerprobe Amok (vorher -12 vorlaeufig)
    "ducking_db": -8.0,       # CK 17.12.2026 nach Hoerprobe Amok bestaetigt
    "min_szene_s": 60.0,      # kuerzere Szenen werden mit der Vorgaengerszene verbunden (CK 17.12.2026: 60 s = Clip-Laenge)
}
STUECKPREISE["fal-stable-audio-3-small-sfx"] = TEPPICH["usd_je_clip"]    # 550-Clip im Kostenlog (fehlte bis 17.12.2026)
