"""Redetrennung nach Zeichen (AP Figuren-Lektorat, 09.12.2026).

Regel: innen (zwischen Anfuehrungszeichen) = Figur, aussen = Erzaehler. Das Modell in 420 entscheidet nur noch,
WER ein Redestueck spricht, nicht mehr, WO geschnitten wird (vorher sprachen ~3 % der Figurensegmente den
Begleitsatz mit, z. B. "“Can you make it?” whispered Bird-of-Evil." ganz bei Zobeid).

Zeichen: „…“ ‚…‘ »…« «…» “…” ‘…’ "…" ‹…›, franzoesischer Gedankenstrich-Dialog (— / – / -- am Absatzanfang, mit
Einschub "dit-il"), Rede ueber mehrere Saetze (Zustand je Kapitel, Absatzwechsel ohne neues Zeichen beendet die
Rede). Einfache Zeichen nur am Wortanfang/-ende (’ in "don’t" ist Apostroph).
Kennung `p` (pruefen) an Segment bzw. Satz: zitat_im_zitat, brief (qt), ohne_zeichen (dl ohne Zeichen),
rede_offen (Rede am Absatzende nicht geschlossen), einschub (Begleitsatz ohne Schliesser in der Rede erkannt),
grenze_unklar (Regel entscheidet die Grenze nicht sicher -> 420 fragt das Modell, pipeline/einschub).

  trennen(text, lg, zustand=None, absatz_anfang=False, typ=None) -> (segmente, zustand_danach, pruefen[])
     segmente [{t, rede: bool, p?}] – aneinandergereiht exakt = text
  kapitel(eintraege, lg) -> {tid: {"seg": [...], "pruefen": [...]}} fuer Saetze mit Rede oder Pruefkennung
"""
import re

from pipeline import einschub

PAARE = {
    "en": [("“", "”"), ('"', '"'), ("‘", "’"), ("«", "»"), ("‹", "›")],
    "de": [("„", "“"), ("»", "«"), ('"', '"'), ("‚", "‘"), ("“", "”"), ("«", "»"), ("›", "‹")],
    "fr": [("«", "»"), ("“", "”"), ('"', '"'), ("‹", "›"), ("‘", "’")],
    "es": [("«", "»"), ("“", "”"), ('"', '"'), ("‘", "’")],
    "it": [("«", "»"), ("“", "”"), ('"', '"'), ("‘", "’")],
}
EINFACH_AUF = set("‘‚‹›")          # nur am Wortanfang oeffnend
STRICH = ("—", "–", "--", "―")
TYPEN = {"s", "dl", "qt", "vs"}
GRENZE = {"p", "h"}


def paare(lg):
    return PAARE.get((lg or "")[:2], PAARE["en"] + [p for p in PAARE["de"] if p not in PAARE["en"]])


def _wortanfang(text, i):
    return i == 0 or not (text[i - 1].isalnum())


def _wortende(text, i):
    return i + 1 >= len(text) or not text[i + 1].isalpha()


def _scan(text, lg, stapel, ignorieren):
    """-> (grenzen [(pos, 'auf'|'zu', tiefe_vorher)], stapel, auf_pos {pos: index im Stapel})."""
    pp = paare(lg)
    oeffner = {a: z for a, z in pp}
    zu_ohne = {z for _a, z in pp if z in "“”»«"}
    ereignisse, auf_pos = [], []
    stapel = list(stapel)
    for i, c in enumerate(text):
        if i in ignorieren:
            continue
        if stapel and c == stapel[-1][1]:
            if c in "’‘›‹" and not _wortende(text, i):          # Apostroph mitten im Wort
                continue
            ereignisse.append((i, "zu", len(stapel)))
            stapel.pop()
            continue
        if stapel and c not in "’‘›‹‚" and i > 0 and not text[i - 1].isspace():
            # Zeichen passt nicht zum innersten Oeffner: Schliesser einer aeusseren Ebene oder gerades " fuer ein
            # rundes (Quelle „…" / “…") -> bis dorthin schliessen, statt die Rede bis Kapitelende offen zu lassen
            k = next((k for k in range(len(stapel) - 1, -1, -1) if stapel[k][1] == c), None)
            if k is None and c in oeffner and (i + 1 >= len(text) or text[i + 1].isspace() or text[i + 1] in ".,;:!?…")                     and (text[i - 1] in ".,;:!?…-–—" or text[i - 1].isalnum()):
                k = len(stapel) - 1                  # Oeffner in Schliesser-Stellung ("…!« kreischte", "…")
            stellung = c in oeffner and (i + 1 >= len(text) or text[i + 1].isspace() or text[i + 1] in ".,;:!?…")                 and (text[i - 1] in ".,;:!?…-–—" or text[i - 1].isalnum())
            if k is not None and (c not in oeffner or stellung or k < len(stapel) - 1):
                while len(stapel) > k:
                    ereignisse.append((i, "zu", len(stapel)))
                    stapel.pop()
                continue
        if not stapel and c in zu_ohne and i > 0 and (text[i - 1].isalnum() or text[i - 1] in ".,;:!?…") \
                and (i + 1 >= len(text) or text[i + 1].isspace() or text[i + 1] in ".,;:!?…"):
            ereignisse.append((i, "zu_ohne", 0))           # Schliesser ohne Oeffner ("Und nun, meine Herren“, fuhr …")
            continue
        if c in oeffner:
            if c in EINFACH_AUF | {"‘"} and not _wortanfang(text, i):
                continue
            if c == '"' and stapel and any(s[1] == '"' for s in stapel):
                continue
            ereignisse.append((i, "auf", len(stapel)))
            stapel.append((c, oeffner[c], False, i))
            auf_pos.append(i)
    return ereignisse, stapel, auf_pos


def trennen(text, lg, zustand=None, absatz_anfang=False, typ=None):
    """Satz -> (segmente, zustand_danach, pruefen). zustand: None | {"stapel": [[auf, zu]], "strich": bool}."""
    text = text or ""
    zustand = zustand or {}
    pruefen = []
    stapel0 = [(a, z, True, -1) for a, z in zustand.get("stapel") or []]
    strich = bool(zustand.get("strich")) and not absatz_anfang
    kopf = text.lstrip()
    if absatz_anfang and stapel0:
        # neuer Absatz: beginnt er mit demselben Oeffner, laeuft die Rede weiter (englische Mehrabsatz-Rede),
        # sonst ist die Rede beendet (Zeichen fehlte) -> Vorgaenger bekommt "rede_offen" (Aufrufer)
        if kopf[:1] == stapel0[-1][0]:
            i = len(text) - len(kopf)
            ign = {i}
        else:
            stapel0, ign = [], set()
            pruefen.append("rede_offen_vorher")
    elif stapel0 and kopf[:1] and kopf[:1] not in EINFACH_AUF | {"‘"}             and kopf[:1] in {a for a, _ in paare(lg)} and not (kopf[:1] == '"' and stapel0[-1][1] == '"'):
        # Satz beginnt mit einem Oeffner, waehrend noch Rede offen ist (Schliesser fehlte, Absatzgrenze unbekannt):
        # neu anfangen statt zu verschachteln -> Vorgaenger "rede_offen"
        stapel0, ign = [], set()
        pruefen.append("rede_offen_vorher")
    else:
        ign = set()
    if strich and typ not in (None, "dl"):
        strich = False                   # ohne Absatzmarken: Strich-Rede laeuft nur ueber Dialogzeilen weiter
    if not stapel0 and kopf.startswith(STRICH) and (absatz_anfang or typ == "dl"):
        strich = True

    if strich and not stapel0:
        segs, p = _strich(text, lg)
        pruefen += p
        nach = {"stapel": [], "strich": True}
        return _fertig(segs, typ, pruefen), nach, sorted(set(pruefen))

    for _ in range(4):                                          # einfache Oeffner ohne Schluss verwerfen
        ereignisse, stapel, _auf = _scan(text, lg, stapel0, ign)
        lose = [s for s in stapel if not s[2] and s[0] in EINFACH_AUF | {"‘"} and text[:s[3]].strip()]
        if not lose:
            break
        ign |= {s[3] for s in lose}
    segs, start = [], 0
    rede = bool(stapel0)
    tiefe = len(stapel0)
    for pos, art, vorher in ereignisse:
        if art == "zu_ohne":
            segs.append({"t": text[start:pos + 1], "rede": True})
            start = pos + 1
            pruefen.append("grenze_unklar")
            continue
        if art == "auf":
            if tiefe == 0:
                if pos > start:
                    segs.append({"t": text[start:pos], "rede": False})
                start, rede = pos, True
            else:
                pruefen.append("zitat_im_zitat")
            tiefe += 1
        else:
            tiefe -= 1
            if tiefe == 0:
                segs.append({"t": text[start:pos + 1], "rede": True})
                start, rede = pos + 1, False
    if start < len(text):
        segs.append({"t": text[start:], "rede": tiefe > 0})
    segs, p = _einschub(segs, lg)
    pruefen += p
    nach = {"stapel": [[a, z] for a, z, *_ in stapel], "strich": False}
    return _fertig(segs, typ, pruefen), nach, sorted(set(pruefen))


def _strich(text, lg="fr"):
    """Gedankenstrich-Dialog: ganzer Satz Rede, Einschub ("dit-il, ...") Erzaehler."""
    return _einschub([{"t": text, "rede": True, "art": "strich"}], lg)


def _einschub(segs, lg):
    """Franzoesische Setzweise (auch in Uebersetzungen daraus): Einschub "dit Danglars," steht innerhalb der Rede
    ohne Schliesser -> Erzaehler. -> (segmente, pruefen)."""
    out, p = [], []
    for s in segs:
        if not s["rede"]:
            out.append(s)
            continue
        text, start = s["t"], 0
        for a, z, sicher in einschub.finden(text, lg):
            if a > start:
                out.append(dict(s, t=text[start:a]))
            out.append({"t": text[a:z], "rede": False})
            start = z
            p.append("einschub")
            if not sicher:
                p.append("grenze_unklar")
        if start < len(text):
            out.append(dict(s, t=text[start:]))
    return out, p


def _fertig(segs, typ, pruefen):
    """Leere Stuecke weg, reine Leerraum-Stuecke an den Nachbarn haengen, Typ-Kennungen setzen."""
    out = []
    for s in segs:
        if not s["t"]:
            continue
        if not s["t"].strip() and out:
            out[-1]["t"] += s["t"]
            continue
        if out and not out[-1]["t"].strip():
            s = dict(s, t=out.pop()["t"] + s["t"])
        if out and out[-1]["rede"] == s["rede"] and not s["rede"]:
            out[-1]["t"] += s["t"]
            continue
        out.append(dict(s))
    hat_rede = any(s["rede"] for s in out)
    if typ == "qt":
        pruefen.append("brief")
    elif typ == "dl" and not hat_rede:
        pruefen.append("ohne_zeichen")
    return out


def kapitel(eintraege, lg, text_fn=None):
    """eintraege [(tid, e)] in Lesereihenfolge (mit p/h fuer Absatzgrenzen). -> {tid: {seg, pruefen}} nur fuer
    Saetze mit Rede oder Pruefkennung. text_fn(tid, e) liefert den Text der Sprache (Standard e[lg])."""
    text_fn = text_fn or (lambda tid, e: e.get(lg) or "")
    out, zustand, absatz, vorige = {}, {}, True, None
    lauf = []                                              # Saetze ganz in offener Rede seit dem letzten Oeffner
    for tid, e in eintraege:
        typ = e.get("type")
        if typ in GRENZE:
            absatz = True
            continue
        if typ not in TYPEN:
            continue
        t = text_fn(tid, e)
        if not t.strip():
            continue
        segs, zustand, pr = trennen(t, lg, zustand, absatz, typ)
        if "rede_offen_vorher" in pr:
            pr = [x for x in pr if x != "rede_offen_vorher"]
            if vorige:
                v = out.setdefault(vorige[0], {"seg": vorige[1], "pruefen": []})
                if "rede_offen" not in v["pruefen"]:
                    v["pruefen"].append("rede_offen")
                for x in lauf:                             # Schliesser fehlte: Erzaehltext im Lauf? -> Modell
                    if einschub.wie_erzaehlt("".join(s["t"] for s in out[x]["seg"]), lg) \
                            and "grenze_unklar" not in out[x]["pruefen"]:
                        out[x]["pruefen"].append("grenze_unklar")
        absatz = False
        if "ohne_zeichen" in pr:                           # Dialogzeile ohne Zeichen: Modell schlaegt die Grenze vor
            pr = sorted(set(pr) | {"grenze_unklar"})
        if any(s["rede"] for s in segs) or pr:
            out[tid] = {"seg": segs, "pruefen": pr}
        ganz = typ != "dl" and len(segs) == 1 and segs[0]["rede"] and bool(zustand.get("stapel")) \
            and "grenze_unklar" not in pr and not any(c in t for c in einschub.OEFFNER)
        lauf = lauf + [tid] if ganz else lauf if zustand.get("stapel") and not any(not s["rede"] for s in segs) else []
        vorige = (tid, segs)
    return out


def zeichen_widerspruch(seg, regel, erz="Erzaehler"):
    """Gate 420: Figurensegment mit Erzaehltext ausserhalb der Zeichen bzw. Erzaehlersegment mit Anfuehrungszeichen.
    seg = Zuordnung [{t, s, p?}], regel = Zerlegung nach Zeichen [{t, rede}] desselben Satzes (mit Kapitelzustand).
    Verglichen wird Zeichen fuer Zeichen ohne Leerraum; Satzzeichen allein zaehlen nicht. Erzaehlersegmente mit
    Kennung p (z. B. zitat_erzaehler: Titel/Schild in Anfuehrungszeichen) gelten als geprueft. -> Segment-Indizes."""
    flags = []
    for x in regel or []:
        flags += [bool(x["rede"])] * len(re.sub(r"\s+", "", x["t"]))
    bad, pos = [], 0
    for i, x in enumerate(seg or []):
        t = re.sub(r"\s+", "", x.get("t") or "")
        teil = flags[pos:pos + len(t)]
        if len(teil) < len(t):
            return [i]
        figur = x.get("s") != erz
        if figur and any(not f and c.isalnum() for f, c in zip(teil, t)):
            bad.append(i)
        elif not figur and not x.get("p") and any(f and c.isalnum() for f, c in zip(teil, t)):
            bad.append(i)
        pos += len(t)
    return bad


def projizieren(seg, regel, erz="Erzaehler"):
    """Alte Zuordnung (z. B. Lektorat-Korrektur vor 09.12.2026: ganzer Satz einer Figur) auf die Zeichen-Zerlegung
    uebertragen: Grenzen aus regel, WER aus seg (Sprecher am ersten Buchstaben des Regelsegments); ausserhalb der
    Zeichen Erzaehler. -> [{t, s}] (Text exakt wie regel) oder None, wenn die Texte nicht passen."""
    owner = []
    for x in seg or []:
        owner += [x] * len(re.sub(r"\s+", "", x.get("t") or ""))
    out, pos = [], 0
    for r in regel or []:
        n = len(re.sub(r"\s+", "", r["t"]))
        if pos + n > len(owner):
            return None
        quelle = owner[pos] if n else (owner[pos] if pos < len(owner) else {"s": erz})
        pos += n
        if r["rede"] and quelle.get("s") != erz:
            y = {"t": r["t"], "s": quelle["s"]}
            for k in ("f", "p"):
                if quelle.get(k):
                    y[k] = quelle[k]
        else:
            y = {"t": r["t"], "s": erz}
        if out and out[-1]["s"] == y["s"] and out[-1].get("f") == y.get("f"):
            out[-1]["t"] += y["t"]
        else:
            out.append(y)
    return out if pos == len(owner) else None
