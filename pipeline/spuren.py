"""READ LAYER — Parallele Spuren je Stage (AP Parallele Spuren, 22.11.2026; Muster aus 310)
=========================================================================================
Trennbare Jobs einer Stage (Kapitel x Sprache, Satz, Clip, Datei) laufen gleichzeitig. Jeder Job sichert sein
Ergebnis selbst (Checkpoint) -> Wiederaufnahme nach Abbruch; die Stage fuehrt die Ergebnisse danach in fester
Reihenfolge zusammen (feste IDs), Gate und Ausgabeformat bleiben unveraendert.
Anbietergrenzen gelten zusaetzlich zentral (pipeline/grenzen.py: DeepSeek, Gemini-TTS, Modal).

  n = spuren.anzahl(b.roh, "uebersetzung_spuren", spuren)         # Regler je Werk > config.SPUREN[stage] > 12
  erg, info = spuren.parallel(werk, "300", jobs, fn, n, einheit="Kapitel", gewicht=[...])
  spuren.metriken(g, info)                                          # spuren, laufzeit_s, http_429, erwartet_s

Fehler in einem Job brechen den Lauf ab (noch nicht gestartete Jobs entfallen, gestartete laufen zu Ende und sind
gesichert) und werden weitergereicht – wie im seriellen Lauf. Jobs, die selbst Fehler abfangen, liefern ihr
Ergebnis normal zurueck. spuren=1 laeuft ohne Threads (gleiches Verhalten wie vorher).
Zaehler je Job lokal fuehren und nach dem Lauf summieren (kein gemeinsames dict += aus Threads).
"""
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from config import config
from pipeline import fortschritt, grenzen

STANDARD = 12


def anzahl(roh=None, feld=None, wert=None, stage=None):
    """Spurenzahl: Argument > book.json-Feld > config.SPUREN[stage] > config.SPUREN_STANDARD (12)."""
    for v in (wert, (roh or {}).get(feld) if feld else None,
              (getattr(config, "SPUREN", {}) or {}).get(str(stage)) if stage else None,
              getattr(config, "SPUREN_STANDARD", STANDARD)):
        if v not in (None, "", 0):
            try:
                return max(1, min(64, int(v)))
            except (TypeError, ValueError):
                continue
    return STANDARD


def lokal_unter():
    """Kleinlaeufe unter dieser Satzzahl laufen lokal auf CPU statt Modal (Kaltstart ~3-4 min). config.MODAL_LOKAL_UNTER,
    Standard 20 (CK 08.12.2026: 'unter 20 -> lokal' wie die Sprachpruefung 640); 0 = immer Modal."""
    try:
        return max(0, int(getattr(config, "MODAL_LOKAL_UNTER", 20)))
    except (TypeError, ValueError):
        return 20


def lokal(n):
    return 0 < n < lokal_unter()


# Container-Sekunden je Satz (gemessen Thief 07.12.2026: FA 3220 Saetze 9,1 min, Whisper ~45 Saetze ~5 min fast nur
# Anlauf) und fester Aufschlag fuer Anlauf/Hochfahren (Image, Modell laden) – CK 08.12.2026
MODAL_S_JE_SATZ = {"fa": 1.0, "whisper": 1.5}
MODAL_ANLAUF_S = 240


def modal_schaetzung(n, art, plaetze=None):
    """Erwartete Minuten fuer n Saetze einer Modal-Phase: Anlauf (config.MODAL_ANLAUF_S) + n x s/Satz / Plaetze.
    Kleinlauf lokal -> nur n x s/Satz (CPU-Wert grob x 3)."""
    s_je = float((getattr(config, "MODAL_S_JE_SATZ", None) or MODAL_S_JE_SATZ).get(art, 1.0))
    if lokal(n):
        return round(n * s_je * 3 / 60, 1)
    p = max(1, int(plaetze or min(len(modal_stuecke(list(range(n)))) or 1, 10)))
    return round((float(getattr(config, "MODAL_ANLAUF_S", MODAL_ANLAUF_S)) + n * s_je / p) / 60, 1)


def ram_frei():
    """Freier Arbeitsspeicher in Bytes (Windows GlobalMemoryStatusEx, Linux /proc/meminfo); unbekannt -> None."""
    try:
        if os.name == "nt":
            import ctypes

            class _MS(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
            m = _MS()
            m.dwLength = ctypes.sizeof(_MS)
            return int(m.ullAvailPhys) if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)) else None
        with open("/proc/meminfo") as f:
            for z in f:
                if z.startswith("MemAvailable:"):
                    return int(z.split()[1]) * 1024
    except Exception:
        return None
    return None


def anzahl_ram(n, bytes_je_job, anteil=0.6, frei=None):
    """Spurenzahl n gedeckelt auf den freien RAM (CK 08.12.2026, Thief 650 ArrayMemoryError):
    floor(frei * anteil / bytes_je_job), mindestens 1. -> (n, grund oder None)."""
    frei = ram_frei() if frei is None else frei
    if not frei or not bytes_je_job:
        return n, None
    k = max(1, int(frei * anteil // bytes_je_job))
    if k >= n:
        return n, None
    return k, f"RAM: {frei / 1e9:.1f} GB frei, ~{bytes_je_job / 1e9:.2f} GB je Job -> {k} statt {n} Spuren"


def parallel(werk, stage, jobs, fn, n, einheit="Kapitel", gewicht=None, fortschritt_an=True, text=True):
    """-> (Ergebnisse in Reihenfolge der jobs, info). gewicht: Liste je Job (z. B. Zeichen) fuer die Schaetzung."""
    jobs = list(jobs)
    n = max(1, int(n or 1))
    gw = list(gewicht) if gewicht is not None else [0] * len(jobs)
    fs = fortschritt.Fortschritt(werk, stage, einheit, len(jobs), gewicht=sum(gw) or None, spuren=n,
                                 schreiben=bool(fortschritt_an and jobs and werk))
    if jobs and text:
        print(f"[{stage}] {fs.text_vorab()}")
    vor = sum(grenzen.zaehler().values())
    t0 = time.time()
    erg = [None] * len(jobs)
    try:
        if n == 1 or len(jobs) <= 1:
            for i, j in enumerate(jobs):
                erg[i] = fn(j)
                fs.plus(1, gw[i])
        else:
            with ThreadPoolExecutor(max_workers=min(n, len(jobs)), thread_name_prefix=f"s{stage}") as ex:
                futs = [ex.submit(fn, j) for j in jobs]
                fehler = None
                for i, f in enumerate(futs):
                    try:
                        erg[i] = f.result()
                        fs.plus(1, gw[i])
                    except BaseException as e:
                        fehler = fehler or e
                        for f2 in futs:
                            f2.cancel()
                if fehler:
                    raise fehler
    except BaseException:
        fs.ende(ok=False)
        raise
    dauer = fs.ende(ok=True) if jobs else time.time() - t0
    info = {"spuren": n, "jobs": len(jobs), "laufzeit_s": round(dauer, 1),
            "http_429": sum(grenzen.zaehler().values()) - vor,
            "erwartet_s": None if fs.erwartet is None else round(fs.erwartet)}
    return erg, info


def metriken(g, info, praefix=""):
    if not g or not info:
        return
    for k in ("spuren", "laufzeit_s", "http_429", "erwartet_s"):
        if info.get(k) is not None:
            g.metrik(praefix + k, info[k])
    if info.get("jobs") is not None:
        g.metrik(praefix + "jobs_parallel", info["jobs"])


def summe(ziel, *teile):
    """Zaehler-dicts der Jobs aufaddieren (in-place in ziel)."""
    for t in teile:
        for k, v in (t or {}).items():
            if isinstance(v, (int, float)):
                ziel[k] = ziel.get(k, 0) + v
    return ziel


def modal_stuecke(liste, mindest=20):
    """Liste -> hoechstens so viele etwa gleich grosse Stuecke, wie die Modal-Grenze Plaetze hat (eine Welle statt
    vieler; 28.11.2026: 520 mit 60er/40er-Stuecken = 6-9 Wellen, je Welle Kaltstart + Modell-Laden). Reihenfolge bleibt."""
    liste = list(liste)
    if not liste:
        return []
    k = max(1, min(int(grenzen.wert("modal", "gleichzeitig", 10) or 10), -(-len(liste) // max(1, mindest))))
    g, rest = divmod(len(liste), k)
    out, i = [], 0
    for n in range(k):
        j = i + g + (1 if n < rest else 0)
        out.append(liste[i:j])
        i = j
    return out


def modal_map(fn, eingaben, kwargs=None):
    """Ersatz fuer fn.map(eingaben, kwargs=...) unter der Modal-Grenze (config.GRENZEN modal, ueber alle
    Stages/Werke): Wellen von hoechstens so vielen Aufrufen, wie gerade Plaetze frei sind. Reihenfolge bleibt."""
    eingaben = list(eingaben)
    i = 0
    _modal_vermerk(getattr(fn, "__name__", None) or str(getattr(fn, "tag", "") or "modal_map"), len(eingaben))
    while i < len(eingaben):
        with grenzen.plaetze("modal", len(eingaben) - i) as m:
            welle = eingaben[i:i + m]
            for r in (fn.map(welle, kwargs=kwargs) if kwargs else fn.map(welle)):
                yield r
        i += m


def _modal_vermerk(zweck, anzahl=1):
    """EU-Pruefung + Datenfluss-Vermerk vor jedem Modal-Job (28.11.2026)."""
    from pipeline import datenfluss, eu_modus
    eu_modus.modal_pruefen()
    datenfluss.vermerken("modal", "modal.com", zweck, f"{anzahl} Aufrufe" if anzahl != 1 else None)


def modal_platz(zweck="modal_job"):
    """Ein Modal-Job (modal run / .remote) unter der Modal-Grenze. Vermerkt den Datenfluss (Modal-Region)."""
    _modal_vermerk(zweck)
    return grenzen.platz("modal")


def modal_plaetze(wunsch, zweck="modal_job"):
    """Ein Modal-Job, der bis zu `wunsch` Container (GPUs) startet: belegt so viele Plaetze, wie frei sind (mindestens
    einen, blockiert bis dahin). yield -> bewilligte Anzahl; der Aufrufer startet hoechstens so viele Container."""
    _modal_vermerk(zweck, max(1, int(wunsch or 1)))
    return grenzen.plaetze("modal", wunsch)
