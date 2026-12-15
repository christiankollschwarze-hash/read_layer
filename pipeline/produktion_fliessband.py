"""Fliessband der neuen Stage 500 (Etappe 2, 14.12.2026): Synthese -> Tempo -> Wortzeiten -> Blockpruefung -> Rueckgabe.

Jeder Block laeuft fuer sich durch: Sobald eine Aufnahme da ist, wird sie gesichert, auf Tempo gebracht, ausgerichtet
(MMS_FA) und geprueft, waehrend andere Bloecke noch gesprochen werden. Ein schlechter Block geht sofort zurueck in die
Warteschlange; nach 1 + 'versuche' Aufnahmen bleibt die beste stehen und der Block kommt auf die Hoerliste.
Modal-Motoren (Fish Modal, Chatterbox, Qwen) sprechen je Lauf alle Bloecke; Rueckgaben sammeln sich dort zu einem
zweiten Lauf (ein Kaltstart statt vieler). Motoren mit 'liefert' (Fish Modal, 15.12.2026) geben jeden fertigen Block
schon waehrend des Laufs heraus: Tempo, Wortzeiten und Pruefung laufen dann neben der GPU, nicht erst danach.

  planen(e, m, rg, tempo)   was ist zu tun: neu sprechen | nur Tempo/Wortzeiten | fertig | Hoerliste
  tempo_fuer(e, rg)         Faktor je Stimme vor Motor, sonst Tempo des Chatterbox-Adapters, sonst 1,0
  messen(...) / befund(...) Messwerte einer Aufnahme; daraus mit den Reglern der Befund (Regler aendern = kein neues Audio)
  Fliessband(...).laufen()  -> Ergebnis (dict)

Grundsaetze:
- Bezahlte Aufnahmen gehen nicht verloren: Eintrag im Manifest, bevor Tempo/Wortzeiten laufen. Bricht der Lauf ab,
  holt der naechste nur nach, was fehlt.
- Neu gesprochen wird nur bei anderem block_hash, neu ausgerichtet nur bei anderem zeiten_hash.
- Bremse: scheitert nach BREMSE_AB Bloecken mehr als die Haelfte der ersten Aufnahmen, ist etwas Grundsaetzliches falsch
  -> keine weiteren Wiederholungen. 'grenze' (freigegebener Betrag) wird durch Wiederholungen nie ueberschritten.
"""
import concurrent.futures as cf
import json
import os
import queue
import re
from collections import deque

import numpy as np

from config import config
from pipeline import manifest, mock, produktion_vertrag as V, usage_log
from pipeline import produktion_motoren as M

BREMSE_AB, BREMSE_ANTEIL = 6, 0.5
FEHLER_REIHE = 5                 # so viele Motor-Fehler in Folge ohne Erfolg: Abbruch (Dienst gestoert)
GUETE_MIN = 0.5                  # wie kanten.GUETE_MIN: gesprochener Text 0,59-1,0, fehlender 0,0-0,33
KURZ_WOERTER = 8                 # darunter (Ueberschrift, Ansage) zaehlen einzelne Woerter nicht als Anteil
FREMD_MIN_S = 0.8                # so lange Laut ausserhalb jedes Worts = zusaetzlich Gesprochenes
FREMD_MAX_S = 3.0                # zusammen hoechstens; geeicht 14.12.2026: neun gute Bloecke 0,0 s, 10 % doppelt 10-14 s
WORT_LANG_S, WORT_LANG_JE = 0.8, 0.16   # laengere Woerter (s bzw. s je Buchstabe) hat MMS_FA ueber Fremdes gedehnt
TEMPO_MAX, TEMPO_MIN = 24.0, 5.0 # Buchstaben/s wie s503.TEMPO_MAX; normales Sprechen ~11-15
SCHNELL_AB = 3                   # so viele Abschnitte ueber TEMPO_MAX = Zeiten verrutscht (wie s503)
LEER_DB = -55.0
SATZ_BUCHST, SATZ_FEHLT = 20, 0.35   # ganzer Satz ungehoert: so wenig seiner Buchstaben sicher


def tempo_fuer(e, rg):
    """Tempo-Faktor der Erzaehlerstimme (atempo auf den Block, vor den Wortzeiten)."""
    t, erz, engine = rg.get("tempo") or {}, e["stimmen"]["erzaehler"], e["motor"]["engine"]
    for k in (erz.get("stimme"), engine):
        if k in t:
            return float(t[k])
    if engine == "chatterbox":
        from pipeline import s502_vertonung_chatterbox as cb
        return float(cb.lora_werte((erz.get("adapter") or {}).get("name"))[1])
    return 1.0


def lautwoerter(block):
    """[(spannen-id, Wort im gesprochenen Text, Lautwort)] in Sprechreihenfolge."""
    from pipeline.s535_wortbruecke import lautwoerter as lw
    return [(a["id"], a["text"][x["c0"]:x["c1"]], x["w"]) for a in block["abschnitte"] for x in lw(a["text"])]


# ============================================================ Blockpruefung
def _buchst(t):
    return len(re.sub(r"[\W\d_]+", "", t or ""))


def _fremdlaut(x, sr, zeiten):
    """Sekunden Laut (Laeufe >= FREMD_MIN_S) ausserhalb aller Wortzeiten: doppelt oder zusaetzlich Gesprochenes."""
    n = int(0.02 * sr)
    if len(x) < n:
        return 0.0
    db = 10 * np.log10(np.mean(x[:len(x) // n * n].reshape(-1, n) ** 2, axis=1) + 1e-12)
    laut = db > max(np.percentile(db, 95) - 25, LEER_DB)
    for a, b in zeiten:
        laut[max(0, int((a - 0.1) / 0.02)):int((b + 0.1) / 0.02) + 1] = False
    summe = lauf = stille = 0
    for l in list(laut) + [False] * 16:                        # Luecken bis 0,3 s gehoeren zum selben Lauf
        if l:
            lauf, stille = lauf + 1, 0
        elif lauf:
            stille += 1
            if stille > 15:
                summe += lauf if lauf * 0.02 >= FREMD_MIN_S else 0
                lauf = stille = 0
    return summe * 0.02


def messen(pfad, block, woerter, zeiten, vorgabe, tempo, rg):
    """Messwerte einer Aufnahme (nach Tempo). zeiten: [(a, b, guete)|None] je Lautwort; vorgabe: Woerter des Motors.

    gehoert: Anteil der Buchstaben, deren Wort MMS_FA sicher hoert (fehlender Text wird mit schlechter Guete irgendwo
    hingelegt). fremd: Laut ausserhalb aller Woerter, umgerechnet in Buchstaben; ueberlange Woerter zaehlen nicht als
    gesprochen, denn MMS_FA dehnt sie ueber doppelt oder zusaetzlich Gesprochenes. Beides zusammen ist die Abdeckung, auch
    ohne Wortzeiten des Motors. Nennt der Motor eigene Woerter (Fish-API), zaehlen sie zusaetzlich."""
    x, sr = M.lesen(pfad)
    dauer = len(x) / sr
    ok = [(w, z) for w, z in zip(woerter, zeiten) if z]
    soll = sum(len(w[2]) for w in woerter) or 1
    sicher = [(w, z) for w, z in ok if len(z) < 3 or z[2] >= GUETE_MIN]
    spanne = {}
    for w, z in ok:
        s = spanne.setdefault(w[0], [z[0], z[1], 0])
        s[1], s[2] = max(s[1], z[1]), s[2] + len(w[2])
    echt = [(w, z) for w, z in ok if (z[1] - z[0]) * tempo <= max(WORT_LANG_S, WORT_LANG_JE * len(w[2]))]
    sprech = sum(z[1] - z[0] for _, z in echt)
    fremd = _fremdlaut(x, sr, [z[:2] for _, z in echt])
    je_s = sum(len(w[2]) for w, _ in echt) / sprech if sprech else 0.0
    vor = sum(_buchst(w["w"]) for w in vorgabe) if vorgabe else None
    soll_vor = sum(_buchst(a["text"]) for a in block["abschnitte"]) or 1
    folge = [z for _, z in ok]
    return {
        "dauer": round(dauer, 3), "woerter": len(woerter), "mit_zeit": len(ok),
        "unsicher": len(ok) - len(sicher),
        "unplausibel": sum(1 for z in folge if not rg["wortdauer_min"] <= (z[1] - z[0]) * tempo <= rg["wortdauer_max"]),
        "gehoert": round(sum(len(w[2]) for w, _ in sicher) / soll, 3), "fremd_s": round(fremd, 2),
        "fremd": round(fremd * je_s / soll, 3), "vorgabe": None if vor is None else round(vor / soll_vor, 3),
        "monoton": all(a[1] <= b[0] + 1e-6 and a[0] < a[1] for a, b in zip(folge, folge[1:] + [(1e9, 1e9)])),
        "ende": round(folge[-1][1], 3) if folge else 0.0,
        "tempo_bps": round(soll / dauer / tempo, 1) if dauer else 0.0,                  # Buchstaben/s vor Tempo
        "schnell": sum(1 for a, b, n in spanne.values() if n >= 20 and n / max(b - a, 1e-3) / tempo > TEMPO_MAX),
        "pegel_db": round(float(10 * np.log10(np.mean(x ** 2) + 1e-12)) if len(x) else -120.0, 1),
        "mock": mock.ist_datei(pfad),
    }


def saetze_fehlen(woerter, zeiten, satz_von):
    """[tid] ganzer Saetze, die MMS_FA nirgends sicher hoert. In einem Block von 2 Minuten faellt ein fehlender Satz bei der
    Abdeckung nicht auf. Nur Saetze ab SATZ_BUCHST Buchstaben; kuerzere beurteilt die Satzpruefung (Whisper)."""
    je = {}
    for w, z in zip(woerter, zeiten):
        if t := satz_von.get(w[0]):
            s = je.setdefault(t, [0, 0])
            s[0] += len(w[2])
            s[1] += len(w[2]) if z and (len(z) < 3 or z[2] >= GUETE_MIN) else 0
    return [t for t, (n, ok) in je.items() if n >= SATZ_BUCHST and ok / n < SATZ_FEHLT]


def abdeckung(me):
    """Ist/Soll des Blocks: der Wert, der am weitesten von 1 abweicht."""
    werte = [me["gehoert"], 1 + me["fremd"]] + ([me["vorgabe"]] if me["vorgabe"] is not None else [])
    return max(werte, key=lambda v: abs(v - 1))


def befund(me, rg):
    """Messwerte + Regler -> Befund (Schema befund_block); [] = in Ordnung."""
    if not me["mock"] and (me["dauer"] < 0.2 or me["pegel_db"] < LEER_DB):
        return ["leer"]
    if not me["woerter"]:                                      # nur Zahlen/Zeichen: nichts auszurichten
        return []
    out, kurz = [], me["woerter"] < KURZ_WOERTER
    ab = abdeckung(me)
    if me["fremd_s"] > FREMD_MAX_S:
        out.append("abdeckung")
    elif kurz:
        if me["unsicher"] + me["woerter"] - me["mit_zeit"] > me["woerter"] / 2:
            out.append("abdeckung")
    elif not rg["abdeckung_min"] <= ab <= rg["abdeckung_max"]:
        out.append("abdeckung")
    if not me["mit_zeit"]:
        return out + ["ohne_zeiten"]
    if me["mit_zeit"] / me["woerter"] < rg["lautwoerter_min"] and me["woerter"] - me["mit_zeit"] > 1:
        out.append("lautwoerter")
    if me.get("saetze_fehlen") and not out:
        out.append("satz")
    if not me["monoton"]:
        out.append("monoton")
    if not me["mock"] and (me["ende"] > me["dauer"] + V.TOLERANZ_S or me["schnell"] >= SCHNELL_AB
                           or me["tempo_bps"] > TEMPO_MAX or (not kurz and me["tempo_bps"] < TEMPO_MIN)):
        out.append("dauer")
    return out


def _note(x):
    """Rang einer Aufnahme (kleiner = besser)."""
    return ("leer" in x["befund"], len(x["befund"]), abs((x["abdeckung"] if x["abdeckung"] is not None else 0.0) - 1))


# ============================================================ Plan
def planen(e, m, rg, tempo, neu=(), angenommen=()):
    """{block-id: (was, versuch)} mit was = synthese | zeiten | hoerliste | fertig. angenommen: Bloecke, deren Befund ein
    Mensch angenommen hat; sie werden nicht noch einmal vertont."""
    out, max_n = {}, 1 + int(rg["versuche"])
    for b in e["bloecke"]:
        k = f"block/{b['id']}"
        x = m.get(k)
        frisch = not x or x.get("eingang") != V.block_hash(e, b, rg) or b["id"] in neu or not m.datei_aktuell(k)
        if frisch or (x["q"] == "mock" and not mock.aktiv()):
            out[b["id"]] = ("synthese", 0)
            continue
        z = x.get("zeiten") or {}
        da = [z.get("datei"), x.get("klang") or x["datei"]]
        if z.get("eingang") != V.zeiten_hash(x["datei_hash"], b, tempo) or not all(d and os.path.exists(m._abs(d)) for d in da):
            out[b["id"]] = ("zeiten", x["versuche"])
        elif not befund(x["messung"], rg) and not x.get("satzbefund"):
            out[b["id"]] = ("fertig", x["versuche"])
        elif not befund(x["messung"], rg):                     # Block gut, einzelne Saetze nicht: Rest steht als Satz auf der Liste
            out[b["id"]] = ("synthese" if x["versuche"] < max_n else "fertig", x["versuche"])
        else:
            out[b["id"]] = ("synthese" if x["versuche"] < max_n and b["id"] not in angenommen else "hoerliste", x["versuche"])
    return out


# ============================================================ Lauf
class Fliessband:
    def __init__(self, e, m, rg, motor, aligner, tempo, plan, grenze=None, melden=None, ist=None):
        self.e, self.m, self.rg, self.motor, self.al = e, m, rg, motor, aligner
        self.tempo, self.plan, self.grenze = tempo, plan, grenze
        self.melden = melden or (lambda block: None)
        self.ist = ist or (lambda: 0.0)                        # in diesem Lauf gebuchte Synthese, zaehlt, wenn sie ueber der Schaetzung liegt
        self.lg, self.werk = e["sprache"], e["werk"]
        self.bl = {b["id"]: b for b in e["bloecke"]}
        self.satz_von = {x["id"]: s["id"] for s in e["saetze"] for x in s["spannen"]}
        self.max_n = 1 + int(rg["versuche"])
        self.dir = V.block_dir(self.werk, self.lg)
        self.hoer, self.usd, self.abbruch = {}, 0.0, None
        self.erst = {"gut": 0, "schlecht": 0}                  # nur erste Aufnahmen (Bremse)
        self.reihe, self.zurueck, self.gebremst = 0, 0, None
        self.synthesen = 0
        self._post, self._geliefert = queue.Queue(), set()     # Lieferungen aus dem laufenden Stapel (Faden -> hier)

    # ---- Hilfen
    def _key(self, i):
        return f"block/{i}"

    def _stamm(self, i, versuch):
        return os.path.join(self.dir, f"{i}.{V.block_hash(self.e, self.bl[i], self.rg)[-8:]}.v{versuch + 1}")

    def _faden(self, teil, fn, *a):
        """Kostenkontext gilt je Thread."""
        usage_log.set_context(self.werk, "500", sprache=self.lg, teil=teil)
        return fn(*a)

    # ---- 1 Synthese
    def _sprechen(self, i, versuch):
        os.makedirs(self.dir, exist_ok=True)
        return {i: self.motor.sprechen(self.bl[i], versuch, self._stamm(i, versuch) + ".wav")}

    def _stapel(self, liste):
        os.makedirs(self.dir, exist_ok=True)
        auftrag = [(self.bl[i], v, self._stamm(i, v) + ".wav") for i, v in liste]
        if getattr(self.motor, "liefert", False) is not True:
            return self.motor.stapel(auftrag)
        v_von = dict(liste)
        return self.motor.stapel(auftrag, geliefert=lambda i, r: self._post.put((i, v_von[i], r)))

    def _abholen(self, tempo_warte):
        """Lieferungen aus dem laufenden Stapel sichern und zu Tempo/Wortzeiten geben (nur im Hauptfaden)."""
        while True:
            try:
                i, v, r = self._post.get_nowait()
            except queue.Empty:
                return
            if (i, v) not in self._geliefert:
                self._geliefert.add((i, v))
                self.reihe = 0
                self._aufnahme(i, v, r)
                tempo_warte.append(i)

    def _aufnahme(self, i, versuch, r):
        """Aufnahme sofort sichern (ohne Wortzeiten); eine gepruefte Vorgaengerin bleibt als 'ersatz' stehen."""
        b, st, alt = self.bl[i], self._stamm(i, versuch), self.m.get(self._key(i))
        soll, erz = V.block_hash(self.e, b, self.rg), self.e["stimmen"]["erzaehler"]
        ersatz = {k: v for k, v in alt.items() if k != "ersatz"} if alt and alt["eingang"] == soll and versuch else None
        manifest.json_atomar(st + ".json", {"woerter": [], "vorgabe": r.get("woerter"), "info": r.get("info") or {}})
        x, sr = M.lesen(st + ".wav")
        self.m.setzen(self._key(i), soll, datei=st + ".wav", engine=self.e["motor"]["engine"], modell=erz.get("modell"),
                      stimme=erz["stimme"], weg=(r.get("info") or {}).get("weg") or self.e["motor"]["weg"],
                      kapitel=b["kapitel"], ids=b["ids"], q="mock" if mock.aktiv() else "neu", versuche=versuch + 1,
                      tempo=1.0, dauer=round(len(x) / sr, 3), klang=None, zeiten=None, messung=None, abdeckung=None,
                      befund=["ohne_zeiten"], **({"ersatz": ersatz} if ersatz else {}))
        self.m.speichern()

    # ---- 2 Tempo, 3 Wortzeiten, 4 Pruefung
    def _tempo(self, i):
        from pipeline import s502_vertonung_chatterbox as cb
        roh = self.m._abs(self.m.get(self._key(i))["datei"])
        if abs(self.tempo - 1) < 1e-6:
            return i, roh
        ziel = roh[:-4] + ".tempo.wav"
        cb.atempo(roh, ziel + ".tmp.wav", self.tempo)
        os.replace(ziel + ".tmp.wav", ziel)
        return i, ziel

    def _zeiten(self, liste):
        jobs = [(i, p, [w[2] for w in lautwoerter(self.bl[i])]) for i, p in liste]
        erg = self.al.rechnen([j for j in jobs if j[2]])
        return [(i, p, erg.get(i) or [None] * len(w)) for i, p, w in jobs]

    def _pruefen(self, i, p, zeiten):
        b, jp = self.bl[i], self.m._abs(self.m.get(self._key(i))["datei"])[:-4] + ".json"
        ww = lautwoerter(b)
        with open(jp, encoding="utf-8") as f:
            d = json.load(f)
        me = messen(p, b, ww, zeiten, d.get("vorgabe"), self.tempo, self.rg)
        me["saetze_fehlen"] = saetze_fehlen(ww, zeiten, self.satz_von)
        d["woerter"] = [{"id": w[0], "w": w[1], "t0": round(z[0], 3), "t1": round(z[1], 3),
                         "g": round(z[2], 3) if len(z) > 2 else None} if z else
                        {"id": w[0], "w": w[1], "t0": None, "t1": None, "g": None} for w, z in zip(ww, zeiten)]
        manifest.json_atomar(jp, d)
        return i, p, jp, me

    def _eintragen(self, i, p, jp, me):
        """Pruefergebnis ins Manifest; von zwei Aufnahmen bleibt die bessere. -> Befund"""
        x = self.m.get(self._key(i))
        x.update(tempo=self.tempo, dauer=me["dauer"], klang=self.m._rel(p) if p != self.m._abs(x["datei"]) else None,
                 zeiten={"datei": self.m._rel(jp), "eingang": V.zeiten_hash(x["datei_hash"], self.bl[i], self.tempo)},
                 messung=me, abdeckung=round(abdeckung(me), 3), befund=befund(me, self.rg))
        alt = x.pop("ersatz", None)
        if alt and alt.get("messung") and os.path.exists(self.m._abs(alt["datei"])):
            alt["befund"] = befund(alt["messung"], self.rg)
            if alt.get("satzbefund") and not alt["befund"] and not x["befund"]:
                x["ersatz"] = alt                              # beide Bloecke gut: die Satzpruefung waehlt
            elif _note(alt) <= _note(x):
                n = x["versuche"]
                self.m.eintraege[self._key(i)] = x = {**alt, "versuche": n}
        self.m.speichern()
        return x["befund"]

    # ---- 5 Rueckgabe
    def _zurueck(self, i, versuch, grund, warte):
        """Noch ein Versuch oder Hoerliste. versuch = Nummer der naechsten Aufnahme."""
        nochmal = versuch < self.max_n and not self.abbruch and not self.gebremst
        if nochmal and self.grenze is not None and max(self.usd, self.ist()) + self.motor.kosten([self.bl[i]]) > self.grenze + 1e-6:
            self.gebremst = f"freigegebener Betrag {self.grenze:.2f} $ erreicht"
            nochmal = False
        if nochmal:
            self.zurueck += 1
            warte.append((i, versuch))
        else:
            self.hoer[i] = grund
            self.melden(self.bl[i])

    def _bremse(self):
        s, g = self.erst["schlecht"], self.erst["gut"]
        if not self.gebremst and s + g >= BREMSE_AB and s / (s + g) > BREMSE_ANTEIL:
            self.gebremst = f"{s} von {s + g} ersten Aufnahmen fehlerhaft – Ursache suchen, keine Wiederholungen"

    def _fehlschlag(self, i, versuch, text, warte):
        """Motor lieferte nichts: zaehlt als Versuch, eine fruehere Aufnahme bleibt."""
        print(f"[500] {self.lg} Block {i}: {text}", flush=True)
        x = self.m.get(self._key(i))
        if x and x["eingang"] == V.block_hash(self.e, self.bl[i], self.rg):
            x["versuche"] = versuch + 1
        self._zurueck(i, versuch + 1, ["fehler"], warte)

    def laufen(self):
        warte = deque((i, v) for i, (w, v) in self.plan.items() if w == "synthese")
        zeiten_warte = []
        tempo_warte = deque(i for i, (w, _) in self.plan.items() if w == "zeiten")
        for i, (w, _) in self.plan.items():
            if w == "hoerliste":
                self.hoer[i] = befund(self.m.get(self._key(i))["messung"], self.rg)
        stapel = self.motor.art == "stapel"
        n_syn = 1 if stapel else max(1, int(self.motor.parallel))
        syn, lokal, fa = (cf.ThreadPoolExecutor(n) for n in (n_syn, max(1, min(6, (os.cpu_count() or 2) - 1)), 1))
        laeuft = {}                                            # future -> (art, Auftrag)

        def zahl(art):
            return sum(1 for a, _ in laeuft.values() if a == art)
        try:
            while True:
                if self.abbruch:
                    warte.clear()                              # nichts Neues mehr, Laufendes und Bezahltes zu Ende bringen
                if stapel:
                    if warte and not laeuft and not tempo_warte and not zeiten_warte:
                        liste = list(warte)
                        warte.clear()
                        self.usd += self.motor.kosten([self.bl[i] for i, _ in liste])
                        self.synthesen += len(liste)
                        laeuft[syn.submit(self._faden, "synthese", self._stapel, liste)] = ("syn", liste)
                else:
                    while warte and zahl("syn") < n_syn:
                        i, v = warte.popleft()
                        if v and self.gebremst:                # wartete schon, als die Bremse zog
                            self.hoer[i] = (self.m.get(self._key(i)) or {}).get("befund") or ["fehler"]
                            self.melden(self.bl[i])
                            continue
                        self.usd += self.motor.kosten([self.bl[i]])
                        self.synthesen += 1
                        laeuft[syn.submit(self._faden, "synthese", self._sprechen, i, v)] = ("syn", [(i, v)])
                while tempo_warte:
                    i = tempo_warte.popleft()
                    laeuft[lokal.submit(self._tempo, i)] = ("tempo", i)
                if zeiten_warte and not zahl("fa"):
                    laeuft[fa.submit(self._faden, "fa", self._zeiten, list(zeiten_warte))] = ("fa", None)
                    zeiten_warte.clear()
                if not laeuft:
                    break
                takt = 0.5 if stapel and zahl("syn") and getattr(self.motor, "liefert", False) is True else None
                erledigt = cf.wait(laeuft, timeout=takt, return_when=cf.FIRST_COMPLETED)[0]
                self._abholen(tempo_warte)
                for f in erledigt:
                    art, was = laeuft.pop(f)
                    if art == "syn":
                        self._synthese_fertig(f, was, stapel, warte, tempo_warte)
                    elif f.exception():                        # Tempo/FA/Pruefung: Aufnahme ist gesichert, Rest spaeter
                        self.abbruch = self.abbruch or f"{art}: {type(f.exception()).__name__}: {str(f.exception())[:200]}"
                    elif art == "tempo":
                        zeiten_warte.append(f.result())
                    elif art == "fa":
                        for i, p, z in f.result():
                            laeuft[lokal.submit(self._pruefen, i, p, z)] = ("pruefen", i)
                    else:
                        self._geprueft(*f.result(), warte)
        finally:
            try:
                fa.submit(self.al.schliessen).result()
            finally:
                for x in (syn, lokal, fa):
                    x.shutdown(wait=True)
                self.m.speichern()
        if not self.abbruch:
            aufraeumen(self.m, self.e)
        return self.ergebnis()

    def _synthese_fertig(self, f, auftrag, stapel, warte, tempo_warte):
        fehler = f.exception()
        if fehler and (stapel or isinstance(fehler, M.ABBRUCH)):
            self.abbruch = self.abbruch or f"{type(fehler).__name__}: {str(fehler)[:200]}"
            return
        erg = {} if fehler else f.result()
        for i, v in auftrag:
            if (i, v) in self._geliefert:                      # schon waehrend des Laufs angekommen
                continue
            if i in erg:
                self.reihe = 0
                self._aufnahme(i, v, erg[i])
                tempo_warte.append(i)
                continue
            self.reihe += 1
            if not stapel and self.reihe >= FEHLER_REIHE:
                self.abbruch = self.abbruch or f"{self.reihe} Motor-Fehler in Folge, zuletzt {type(fehler).__name__}: {str(fehler)[:120]}"
            self._fehlschlag(i, v, f"{type(fehler).__name__}: {str(fehler)[:120]}" if fehler else "vom Motor nicht geliefert", warte)

    def _geprueft(self, i, p, jp, me, warte):
        n = self.m.get(self._key(i))["versuche"]
        grund = self._eintragen(i, p, jp, me)
        if n == 1:
            self.erst["schlecht" if grund else "gut"] += 1
            self._bremse()
        if grund:
            self._zurueck(i, n, grund, warte)
        else:
            self.hoer.pop(i, None)
            self.melden(self.bl[i])

    def ergebnis(self):
        ein = {i: self.m.get(self._key(i)) for i in self.bl}
        soll = {i: V.block_hash(self.e, b, self.rg) for i, b in self.bl.items()}
        fertig = [i for i, x in ein.items() if x and x["eingang"] == soll[i] and not x["befund"]]
        me = [ein[i]["messung"] for i in fertig]
        ww = sum(x["woerter"] for x in me) or 1
        return {"bloecke": len(self.bl), "fertig": len(fertig), "hoerliste": self.hoer,
                "offen": [i for i in self.bl if i not in fertig and i not in self.hoer],
                "synthesen": self.synthesen, "zurueck": self.zurueck, "usd_geschaetzt": round(self.usd, 4),
                "gebremst": self.gebremst, "abbruch": self.abbruch, "tempo": self.tempo,
                "audio_s": round(sum(x["dauer"] for x in ein.values() if x), 1),
                "lautwoerter": round(sum(x["mit_zeit"] for x in me) / ww, 4),
                "unplausibel": round(sum(x["unplausibel"] for x in me) / ww, 4)}


def aufraeumen(m, e):
    """Eintraege entfallener Bloecke und Dateien, auf die kein Eintrag mehr zeigt."""
    da, ordner = {b["id"] for b in e["bloecke"]}, V.block_dir(e["werk"], e["sprache"])
    for k in [k for k in m.eintraege if k.startswith("block/") and k[6:] not in da]:
        m.entfernen(k)
    m.speichern()
    if not os.path.isdir(ordner):
        return
    behalten = {os.path.basename(y["datei"])[:-4] for k, x in m.eintraege.items() if k.startswith("block/")
                for y in (x, x.get("ersatz")) if y}
    for n in os.listdir(ordner):
        if re.sub(r"(\.tempo)?\.(wav|json)$", "", n) not in behalten:
            os.remove(os.path.join(ordner, n))


# ============================================================ Hoerliste
def hoerliste_schreiben(werk, e, m, hoer, angenommen=()):
    """Blockeintraege dieser Sprache ersetzen, alles andere bleibt. angenommen: ids laut 500_korrekturen.json."""
    pfad, lg = V.hoerliste_pfad(werk), e["sprache"]
    d = {"schema": 1, "werk": werk, "eintraege": []}
    if os.path.exists(pfad):
        with open(pfad, encoding="utf-8") as f:
            d = json.load(f)
    alt = any(x["art"] == "block" and x["sprache"] == lg for x in d["eintraege"])
    neu = []
    for b in e["bloecke"]:
        if b["id"] not in hoer:
            continue
        x = m.get(f"block/{b['id']}") or {}
        neu.append({"art": "block", "sprache": lg, "spur": "hoerbuch", "id": b["id"], "block": b["id"],
                    "befund": list(hoer[b["id"]]), "text": " ".join(a["text"] for a in b["abschnitte"]),
                    "roh": x.get("klang") or x.get("datei"), "datei_hash": x.get("datei_hash"), "versuche": x.get("versuche", 0),
                    "stand": "angenommen" if b["id"] in angenommen else "offen"})
    d["eintraege"] = [x for x in d["eintraege"] if not (x["art"] == "block" and x["sprache"] == lg)] + neu
    d["stand"] = manifest.jetzt()
    if neu or alt:
        manifest.json_atomar(pfad, d)
    return [x for x in neu if x["stand"] == "offen"]
