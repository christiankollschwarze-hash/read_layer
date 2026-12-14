"""Eingriffe des Menschen in die neue Stage 500 (Etappe 5, 14.12.2026). Schreibt work/500_korrekturen.json und
book.json produktion_regler; wirksam wird alles im naechsten Lauf (s500_produktion.run), Aufruf ueber dessen Schalter.

  annehmen          Satz oder Block trotz Befund gut (mit Grund), gilt fuer genau diese Aufnahme
  wortzeiten        Anfang/Ende einzelner Woerter, gilt fuer genau diesen Clip
  grenzen           Schnittgrenzen eines Blocks: zwischen Saetzen und zwischen Redeabschnitten, gilt fuer diese Aufnahme
  regler            Regler je Werk; Standardwerte werden nicht gespeichert
Jeder Eintrag traegt wer und wann.
"""
from pipeline import bestellung, manifest, produktion_saetze as S, produktion_vertrag as V

GLEICH_S = 0.0015                # Grenzen gelten auf die Millisekunde gerundet


def _schreiben(werk, korr):
    if fe := V.form_fehler("korrekturen", korr):
        raise ValueError(f"Korrektur ungueltig: {fe[0]}")
    manifest.json_atomar(V.korrekturen_pfad(werk), korr)


def _wer(wer):
    return {"wer": wer, "wann": manifest.jetzt()}


def _eintrag(m, spur, i):
    x = m.get(f"{spur}/{i}")
    h = (x.get("roh") or {}).get("datei_hash") or x.get("datei_hash") if x else None
    if not h:
        raise ValueError(f"{spur}/{i}: noch keine Aufnahme")
    return x, h


def annehmen(werk, lg, spur, ids, wer, grund):
    """spur hoerbuch | hoerspiel (Saetze) oder block (Bloecke)."""
    grund = " ".join(str(grund or "").split())
    if not grund:
        raise ValueError("Annehmen braucht einen Grund")
    korr, m = S.korrekturen(werk), V.manifest_laden(werk, lg)
    for i in ids:
        korr["annahmen"][f"{lg}/{spur}/{i}"] = {**_wer(wer), "datei_hash": _eintrag(m, spur, i)[1], "grund": grund}
    _schreiben(werk, korr)


def wortzeiten(werk, lg, spur, tid, zeiten, wer):
    """zeiten {Token-Nr: (t0, t1)} in Sekunden ab Clipanfang; ergaenzt fruehere Korrekturen an demselben Clip."""
    korr, m = S.korrekturen(werk), V.manifest_laden(werk, lg)
    x, h = _eintrag(m, spur, tid)
    key = f"{lg}/{spur}/{tid}"
    alt = korr["wortzeiten"].get(key)
    woerter = dict(alt["woerter"]) if alt and alt["datei_hash"] in (h, x.get("datei_hash")) else {}
    for i, (t0, t1) in zeiten.items():
        if not 0 <= t0 < t1 <= x["dauer"] + V.TOLERANZ_S:
            raise ValueError(f"{tid} Wort {i}: {t0}–{t1} s liegt nicht im Satz ({x['dauer']} s)")
        woerter[str(int(i))] = [round(float(t0), 3), round(float(t1), 3)]
    korr["wortzeiten"][key] = {**_wer(wer), "datei_hash": h, "woerter": woerter}
    _schreiben(werk, korr)


def grenzen(werk, e, block, werte, wer):
    """Alle Grenzen eines Blocks in der Reihenfolge von S.grenzen_zeigen. Gespeichert wird nur, was von der Automatik
    abweicht: Satzgrenzen als Ganzes je Block, Abschnittsgrenzen je Satz. Wieder automatisch = Eintrag weg."""
    korr, lg = S.korrekturen(werk), e["sprache"]
    z = S.grenzen_zeigen(e, V.manifest_laden(werk, lg), block, korr)
    werte, auto, st = [round(float(v), 3) for v in werte], z["auto"], z["stuecke"]
    if len(werte) != len(auto):
        raise ValueError(f"Block {block}: {len(werte)} Grenzen statt {len(auto)}")
    if any(b < a for a, b in zip([0.0] + werte, werte)):       # gleich ist erlaubt: stummes Stueck, Laenge 0
        raise ValueError("Grenzen duerfen nicht fallen")
    aussen, innen = [], {}
    for k in range(len(auto)):
        if st[k]["tid"] == st[k + 1]["tid"]:
            innen.setdefault(st[k]["tid"], []).append(k)
        else:
            aussen.append(k)

    def setzen(art, key, idx):
        if any(abs(werte[k] - auto[k]) > GLEICH_S for k in idx):
            korr[art][key] = {**_wer(wer), "eingang": z["eingang"], "grenzen": [werte[k] for k in idx]}
        else:
            korr[art].pop(key, None)
    setzen("schnitt", f"{lg}/{block}", aussen)
    for tid, idx in innen.items():
        setzen("abschnitte", f"{lg}/{tid}", idx)
    _schreiben(werk, korr)


def regler(werk, aenderungen):
    neu = regler_neu(bestellung.lesen(werk).roh, aenderungen)
    bestellung.feld_setzen(werk, produktion_regler=neu)
    return neu


def regler_neu(roh, aenderungen):
    """{regler: wert} oder {"tempo.<stimme|motor>": wert, "motor.<lg>": wert}; None = Standard. -> produktion_regler"""
    from pipeline import s500_produktion as P
    neu = {k: dict(v) if isinstance(v, dict) else v for k, v in (roh.get("produktion_regler") or {}).items()}
    for k, v in aenderungen.items():
        k, _, unter = k.partition(".")
        if k not in P.REGLER_STD or bool(unter) != isinstance(P.REGLER_STD[k], dict):
            raise ValueError(f"unbekannter Regler {k}{'.' + unter if unter else ''}")
        ziel, name = (neu.setdefault(k, {}), unter) if unter else (neu, k)
        if v is None or not unter and v == P.REGLER_STD[k]:
            ziel.pop(name, None)
        else:
            ziel[name] = v
        if unter and not ziel:
            neu.pop(k)
    if fe := P.regler_fehler(P.regler({"produktion_regler": neu})):
        raise ValueError("; ".join(fe))
    return neu
