"""Platzhalter-Eingaben (12.12.2026, Resiliente Kette): degenerierte Kapitel und Titel einmal ganz vorn erkennen.

  Titel ohne Buchstaben/Ziffern ("." "***" leer)  -> gilt als "kein Titel": titel() liefert "" (ePub setzt "Kapitel N")
  Kapitel ohne Buchstaben/Ziffern im Text         -> Platzhalter: 190 meldet es als Hinweis, 200 taggt es nicht, alle
                                                     Folgestages haben keine Knoten dafuer. Kapitelnummern bleiben
                                                     (c003 bleibt c003), es entsteht nur eine Luecke.
Massgeblich ist der Stand aus 190 (work/modernized/chapter-N.json). Folgestages vergleichen Kapitelzahlen nur ueber
soll() bzw. kapitel() – keine eigene Erkennung in den Stages.
"""
from pipeline import status


def hat_text(s):
    return any(c.isalnum() for c in str(s or ""))


def titel(t):
    """Kapiteltitel oder "" (Platzhalter/leer)."""
    t = str(t or "").strip()
    return t if hat_text(t) else ""


def ist_platzhalter(absaetze):
    return not any(hat_text(p) for p in absaetze or [])


def kapitel(werk):
    """Nummern der Platzhalter-Kapitel laut Kapiteldateien (190)."""
    from pipeline import s190_vertrag
    return [n for n, c in s190_vertrag.checkpoints(werk)[0] if ist_platzhalter(c.get("paragraphs"))]


def soll(werk, d=None):
    """Kapitelzahl mit Inhalt laut Gate 190 (Kapitel minus Platzhalter); None = 190 ohne Kapitelzahl."""
    m = ((d or status.laden(werk))["stages"].get("190") or {}).get("metriken") or {}
    return None if m.get("kapitel") is None else m["kapitel"] - len(m.get("platzhalter") or [])
