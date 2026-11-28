"""Datenfluss-Protokoll (28.11.2026, CK: Verlagswerke brauchen lückenlose Dokumentation, wohin Daten gelangen).

Jede Übergabe von Werkdaten an einen externen Dienst wird VOR dem Senden vermerkt (auch wenn der Aufruf danach
scheitert): work/datenfluss.jsonl je Werk, ohne Werk-Kontext daten/datenfluss_ohne_werk.jsonl (nichts geht verloren).
Zeile: {zeit, stage, zweck, anbieter, sitz, endpunkt, region, eu, modell, zeichen?}

Angeschlossen: api_layer (DeepSeek, Mistral, OpenRouter, Gemini-Text), tts_client (Gemini-TTS), s610_cover
(Gemini-Bild), voice_registry (Gemini-Stimmdesign), fish_motor (Fish-Cloud), spuren.modal_map / modal_platz (Modal).
Bericht: zusammenfassen(werk) -> je Anbieter/Region/Zweck Aufrufe, Zeitraum, Stages; „nur EU“ ja/nein.
"""
import datetime as dt
import json
import os
import threading
from urllib.parse import urlparse

# Anbieter -> (Firmensitz, Standard-Region der Verarbeitung)
ANBIETER = {
    "deepseek":   ("China (DeepSeek)", "CN"),
    "mistral":    ("Frankreich (Mistral AI)", None),          # Region aus Endpunkt: api.eu.mistral.ai = EU, sonst offen
    "openrouter": ("USA (OpenRouter)", "US"),
    "gemini":     ("USA (Google)", "US"),
    "fish":       ("USA (Fish Audio)", "US"),
    "fal":        ("USA (fal.ai)", "US"),
    "gcs":        ("USA (Google Cloud Storage)", "US"),
    "modal":      ("USA (Modal Labs)", None),                 # Region laut config.MODAL_REGION
}
_lock = threading.Lock()
TEST_OHNE_WERK_SCHREIBEN = False     # Unit-Tests mit Attrappen (kein echter Dienst) schreiben nicht ins echte Sammelprotokoll


def _im_test():
    import sys
    return "unittest" in sys.modules and not TEST_OHNE_WERK_SCHREIBEN


def _cfg():
    from config import config
    return config


def region(anbieter, endpunkt=None):
    if anbieter == "mistral":
        host = urlparse(endpunkt or "").netloc
        return "EU" if host.startswith("api.eu.") else ("US" if host.startswith("api.us.") else "global (ohne Zusage)")
    if anbieter == "modal":
        r = str(getattr(_cfg(), "MODAL_REGION", "") or "").lower()
        return "EU" if r == "eu" else (r.upper() or "unbekannt")
    return ANBIETER.get(anbieter, ("?", "?"))[1]


def vermerken(anbieter, endpunkt=None, zweck=None, modell=None, zeichen=None, werk=None, stage=None,
              gemeldet=None, fehler=None):
    """Eine Übergabe vermerken. Fehler beim Schreiben brechen den Lauf nie ab, werden aber gemeldet.
    gemeldet: vom Anbieter in der Antwort genannte Modellversion (Mistral); fehler: Aufruf gescheitert."""
    try:
        from pipeline import usage_log
        c = usage_log._aktiv()
        werk = werk or c.get("book") or os.environ.get("READLAYER_BOOK") or usage_log._cli_kontext()[0]
        stage = stage or c.get("stage") or usage_log._cli_kontext()[1]
        rg = region(anbieter, endpunkt)
        row = {"zeit": dt.datetime.now(dt.timezone.utc).astimezone().isoformat(timespec="seconds"),
               "stage": stage, "zweck": zweck, "anbieter": anbieter, "sitz": ANBIETER.get(anbieter, ("?",))[0],
               "endpunkt": urlparse(endpunkt).netloc if endpunkt and "://" in endpunkt else endpunkt,
               "region": rg, "eu": rg == "EU" and anbieter in ("mistral", "modal"), "modell": modell}
        if zeichen is not None:
            row["zeichen"] = int(zeichen)
        if gemeldet:
            row["modell_gemeldet"] = str(gemeldet)
        if fehler:
            row["fehler"] = str(fehler)
        if werk:
            p = os.path.join(_cfg().work_dir(werk), "datenfluss.jsonl")
        else:
            if _im_test():
                return
            p = os.path.join(_cfg().BASE_DIR, "daten", "datenfluss_ohne_werk.jsonl")
            os.makedirs(os.path.dirname(p), exist_ok=True)
        with _lock, open(p, "a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    except Exception as e:                                    # pragma: no cover
        print(f"[datenfluss] nicht vermerkt ({type(e).__name__}: {e})")


def zeilen(werk):
    try:
        p = os.path.join(_cfg().work_dir(werk), "datenfluss.jsonl")
        with open(p, encoding="utf-8") as f:
            return [json.loads(z) for z in f if z.strip()]
    except (OSError, ValueError):
        return []


def _aus_kosten(werk, bis=None):
    """Altbestand vor dem Protokoll: aus kosten.jsonl abgeleitet (Modell -> Anbieter)."""
    try:
        p = os.path.join(_cfg().work_dir(werk), "kosten.jsonl")
        with open(p, encoding="utf-8") as f:
            rows = [json.loads(z) for z in f if z.strip()]
    except (OSError, ValueError):
        return []
    out = []
    for r in rows:
        if bis and str(r.get("zeit", "")) >= bis:
            continue
        m = str(r.get("modell") or "")
        if r.get("quelle") == "modal" or m.startswith("modal-"):
            a = "modal"
        elif m.startswith("deepseek") and r.get("region") != "eu":
            a = "deepseek"
        elif m.startswith(("mistral", "magistral", "ministral")) or (m.startswith("deepseek") and r.get("region") == "eu"):
            a = "mistral"
        elif m.startswith("gemini"):
            a = "gemini"
        elif m.startswith("or/") or "/" in m:
            a = "openrouter"
        elif m.startswith("fish"):
            a = "fish"
        else:
            a = "?"
        out.append({"zeit": r.get("zeit"), "stage": r.get("stage"), "zweck": r.get("task"), "anbieter": a,
                    "sitz": ANBIETER.get(a, ("?",))[0], "region": "EU" if r.get("region") == "eu" else
                    ("unbekannt" if a in ("modal", "mistral") else ANBIETER.get(a, ("?", "?"))[1]),
                    "modell": m, "abgeleitet": True})
    return out


def zusammenfassen(werk):
    """-> {gruppen [{anbieter, sitz, region, zwecke, stages, aufrufe, von, bis, abgeleitet}], nur_eu, seit, zeilen}"""
    z = zeilen(werk)
    seit = min((r["zeit"] for r in z), default=None)
    alle = _aus_kosten(werk, seit) + z
    gr = {}
    for r in alle:
        k = (r.get("anbieter"), r.get("region"), bool(r.get("abgeleitet")))
        g = gr.setdefault(k, {"anbieter": k[0], "sitz": r.get("sitz"), "region": k[1], "abgeleitet": k[2],
                              "zwecke": set(), "stages": set(), "modelle": set(), "versionen": set(), "aufrufe": 0,
                              "von": None, "bis": None})
        g["aufrufe"] += 1
        for f, w in (("zwecke", r.get("zweck")), ("stages", r.get("stage")), ("modelle", r.get("modell")),
                     ("versionen", r.get("modell_gemeldet"))):
            if w:
                g[f].add(str(w))
        t = str(r.get("zeit") or "")
        g["von"] = min(g["von"] or t, t)
        g["bis"] = max(g["bis"] or t, t)
    out = []
    for g in sorted(gr.values(), key=lambda x: (x["abgeleitet"], x["anbieter"] or "", x["region"] or "")):
        out.append({**g, "zwecke": sorted(g["zwecke"]), "stages": sorted(g["stages"]), "modelle": sorted(g["modelle"]),
                    "versionen": sorted(g["versionen"])})
    nur_eu = bool(out) and all(g["region"] == "EU" for g in out)
    return {"gruppen": out, "nur_eu": nur_eu, "seit": seit, "zeilen": len(z), "abgeleitet": len(alle) - len(z)}
