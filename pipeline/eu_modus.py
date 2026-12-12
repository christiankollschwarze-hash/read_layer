"""EU-Modus (28.11.2026, CK): Verarbeitung ohne US-/China-Anbieter.

Schalter
  config.EU_MODUS = True        -> alle Werke
  book.json "modus": "eu"       -> nur dieses Werk ("standard" bzw. fehlt -> config.EU_MODUS)
Wirkung
  Text-LLM:  DeepSeek-Modelle laufen über Mistral (EU-Endpunkt api.eu.mistral.ai, dasselbe offene Modell
             deepseek-v4-1-flash-1017, Benchmark 28.11.: gleiche Ausgabe); Mistral-Modelle über den EU-Endpunkt;
             alles andere (Gemini, OpenRouter) -> Fehler EUModusSperre.
  Stimme:    Gemini-TTS / Gemini-Stimmregister gesperrt; Fish nur über Modal (nicht über die Fish-Cloud-API).
  Bild:      Gemini-Bild (610 Cover) gesperrt -> Cover hochladen (Monitor 610).
  GPU:       Modal-Jobs -> EU-Region stellt CK im Modal-Konto ein (nicht hier).
Werk-Erkennung: usage_log-Kontext (set_context je Stage/Spur), sonst READLAYER_BOOK / CLI-Argument.
"""
import json
import os

EU_MODELL = "deepseek-v4-1-flash-1017"          # DeepSeek V4.1 Flash bei Mistral (offene Gewichte)
MISTRAL_EU_URL = "https://api.eu.mistral.ai/v1/chat/completions"
_cache = {}


class EUModusSperre(EnvironmentError):
    """Anbieter im EU-Modus nicht zulässig."""


def _cfg():
    from config import config
    return config


def werk_modus(werk):
    """book.json "modus" des Werks ('eu' | 'standard' | None), mit Cache nach Änderungszeit."""
    if not werk:
        return None
    try:
        p = os.path.join(_cfg().book_dir(werk), "book.json")
        mt = os.path.getmtime(p)
    except Exception:
        return None
    c = _cache.get(werk)
    if c and c[0] == mt:
        return c[1]
    try:
        with open(p, encoding="utf-8") as f:
            m = (json.load(f).get("modus") or None)
    except (OSError, ValueError):
        m = None
    _cache[werk] = (mt, m)
    return m


def aktuelles_werk():
    try:
        from pipeline import usage_log
        w = usage_log._aktiv().get("book")
        if w:
            return w
        return os.environ.get("READLAYER_BOOK") or usage_log._cli_kontext()[0]
    except Exception:
        return None


def aktiv(werk=None, b=None):
    """EU-Modus für das Werk (Argument, Bestellung b oder aktueller Kontext)?"""
    if b is not None:
        m = (getattr(b, "roh", None) or {}).get("modus")
    else:
        m = werk_modus(werk or aktuelles_werk())
    if m == "eu":
        return True
    if m == "standard":
        return False
    return bool(getattr(_cfg(), "EU_MODUS", False))


def text_modell(model, werk=None):
    """-> (modell, eu) für die API. Im EU-Modus DeepSeek -> Mistral-EU, Mistral -> EU-Endpunkt, sonst Sperre."""
    if not aktiv(werk):
        return model, False
    if model.startswith("mistral/"):
        model = model.split("/", 1)[1]
    if model.startswith("deepseek"):
        if model not in (EU_MODELL, "deepseek-flash", "deepseek-v4-flash"):
            print(f"    [EU-Modus] {model} gibt es bei Mistral nicht – {EU_MODELL} wird verwendet")
        return EU_MODELL, True
    if model.startswith(("mistral-", "magistral-", "ministral-")):
        return model, True
    if model.startswith("lyc/"):                 # Lyceum (Berlin, EU-Rechenzentren), 12.12.2026
        return model, False
    raise EUModusSperre(f"EU-Modus: Modell {model!r} läuft bei einem US-/China-Anbieter – im EU-Modus gesperrt "
                        f"(Werk {werk or aktuelles_werk()}; book.json 'modus' oder config.EU_MODUS)")


def modal_pruefen(werk=None, b=None):
    """Modal ist ein US-Unternehmen; EU-Werk nur, wenn die Modal-Region als EU eingestellt ist (config.MODAL_REGION)."""
    if aktiv(werk, b) and str(getattr(_cfg(), "MODAL_REGION", "") or "").lower() != "eu":
        raise EUModusSperre("EU-Modus: Modal laeuft laut config.MODAL_REGION nicht in der EU – im Modal-Konto die "
                            "EU-Region einstellen und config.MODAL_REGION = \"eu\" setzen (sonst gehen Werkdaten in die USA)")


def sperre(dienst, werk=None, b=None, ersatz=""):
    """Wirft EUModusSperre, wenn der EU-Modus aktiv ist (für Gemini-TTS/-Bild, Fish-Cloud …)."""
    if aktiv(werk, b):
        raise EUModusSperre(f"EU-Modus: {dienst} ist ein US-/China-Dienst und gesperrt" + (f" – {ersatz}" if ersatz else ""))
