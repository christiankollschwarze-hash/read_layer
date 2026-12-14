"""Abschluss der neuen Stage 500 (Etappe 5, 14.12.2026): Wortbruecke, Ausgabe-Hash, Mock-Zaehlung.

  text_340(d340, e)            Lesetexte, die von 340 abweichen (Anker zeigten auf falsche Woerter)
  wortbruecke(werk, b, rg)     340-Anker <-> Wortzeiten -> work/500_wortbruecke.json
  anker(br, lg)                [(Zielsprache, Anteil Anker mit Zeit)], an denen lg beteiligt ist
  ausgabe_hash(e, m, spur, zu_wenig)   woran die Mensch-Freigabe und die Frische der Folgestages haengen

Gerechnet wird die Wortbruecke mit der Mechanik der Altkette (s530.bruecke, s535_wortbruecke.py); hier steht nur, woher die
Wortzeiten kommen: aus 500_produktion_<lg>.json statt aus 530_wortzeiten_<lg>.json.
"""
import os

from config import config
from pipeline import manifest, produktion_saetze as S, produktion_vertrag as V


def anker_340(werk):
    return V._json(config.work_path(werk, "340_wortalignment")) or {}


def text_340(d340, e):
    """[tid], deren Lesetext nicht (mehr) der ist, fuer den 340 die Anker gerechnet hat."""
    c, lg = d340.get("content") or {}, e["sprache"]
    return [s["id"] for s in e["saetze"]
            if isinstance(c.get(s["id"]), dict) and lg in c[s["id"]] and str(c[s["id"]][lg] or "").strip() != s["lesetext"]]


def _laden(werk):
    """Lader fuer s530.bruecke: {tid: Wortzeiten} je Sprache x Spur. Eine Sprache zaehlt erst mit fertiger Hoerbuchspur,
    sonst fehlten ihr Zeiten, nur weil sie noch nicht fertig gelaufen ist."""
    manifeste = {}

    def lade(lg, spur):
        if lg not in manifeste:
            manifeste[lg] = V.manifest_laden(werk, lg) if os.path.exists(V.produktion_pfad(werk, lg)) else None
        m = manifeste[lg]
        fertig = (m.meta.get("ausgabe_hash") or {}) if m else {}
        if "hoerbuch" not in fertig or spur not in fertig:
            return None
        return {k.split("/", 1)[1]: x["woerter"] for k, x in m.eintraege.items() if k.startswith(spur + "/")}
    return lade


def wortbruecke(werk, b, rg, d340=None):
    """Rechnet die Bruecke ueber alle fertigen Sprachen neu (dauert Sekunden, kostet nichts). -> {"quelle", "je_ziel"}"""
    from pipeline import s530_wortzeiten as s530
    ziel = V.wortbruecke_pfad(werk)
    tmp = f"{ziel}.{os.getpid()}.tmp"
    try:
        r = s530.bruecke(werk, b, anker_340(werk) if d340 is None else d340,
                         {**rg, "interpolation": s530.REGLER_STD["interpolation"]}, lade=_laden(werk), ziel=tmp)
        if r["je_ziel"]:
            os.replace(tmp, ziel)
        elif os.path.exists(ziel):                             # keine Zielsprache mit Ankern mehr: nichts Altes stehen lassen
            os.remove(ziel)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
    return r


def anker(br, lg):
    return [(z, x["anker_quote"]) for z, x in br["je_ziel"].items() if lg in (z, br["quelle"])]


def ausgabe_hash(e, m, spur, zu_wenig=()):
    """Hash dessen, was die Spur ausliefert: Endfassungen und Wortzeiten in Hoerreihenfolge (Hoerspiel: Figurensaetze aus
    der Hoerspielspur, alle anderen aus der Hoerbuchspur). zu_wenig: Anker-Anteile unter der Schwelle; werden es andere,
    fragt das Gate trotz frueherer Freigabe erneut. None = Endfassung unvollstaendig."""
    fertig = m.meta.get("ausgabe_hash") or {}
    if "hoerbuch" not in fertig or spur not in fertig:
        return None
    eigene = {s["id"] for s in S.saetze_von(e, spur)}
    teile = []
    for s in e["saetze"]:
        x = m.get(f"{spur if s['id'] in eigene else 'hoerbuch'}/{s['id']}")
        teile.append([s["id"], x["datei_hash"], [[w["i"], w["t0"], w["t1"]] for w in x["woerter"]]])
    return manifest.hash_obj([teile, list(zu_wenig)] if zu_wenig else teile)


def mock_saetze(e, m, spur):
    """[tid] mit Platzhalter-Audio aus einem Mock-Lauf."""
    return [s["id"] for s in S.saetze_von(e, spur) if (m.get(f"{spur}/{s['id']}") or {}).get("q") == "mock"]
