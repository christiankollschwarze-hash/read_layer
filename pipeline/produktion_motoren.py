"""Motoren der neuen Stage 500 (Etappe 2, 14.12.2026): Block rein -> WAV raus, fuer alle vier Motoren gleich.

  motor_fuer(e, b, rg)      Motor zum Eingang (Fish API, Fish Modal, Gemini, Chatterbox, Qwen; Testmodus: Attrappe)
    .art                    "einzeln" (API: sprechen je Block, parallel) | "stapel" (Modal: alle wartenden Bloecke in
                            einem Lauf, weil jeder Lauf einen Kaltstart kostet; Ergebnisse kommen am Laufende)
    .pruefen()              Fehlertext, wenn Werkzeug, Schluessel oder Referenz fehlt (vor jeder Ausgabe)
    .kosten(bloecke)        geschaetzte USD (ohne Puffer)
    .sprechen(block, versuch, ziel) -> {"woerter": Vorgabe des Motors|None, "info": {...}}
    .stapel([(block, versuch, ziel)]) -> {block-id: wie sprechen}; fehlende Bloecke fehlen im Ergebnis
  Ausrichter(werk, lg, art) MMS_FA fuer fertige Bloecke: rechnen([(key, wav, lautwoerter)]) -> {key: [(a, b, guete)|None]}

ABBRUCH = Fehler, nach denen kein weiterer Aufruf sinnvoll oder erlaubt ist (Modell-Rueckfall, Kontingent, EU-Sperre).
Chatterbox und Qwen sprechen keine 2.000 Zeichen am Stueck: stuecke() teilt an Satzgrenzen, zusammensetzen() fuegt mit
kurzer Pause wieder zum Block. Alle Aufrufe laufen ueber die bestehenden Wege (fish_motor, s503, s502, s500, qwen_design).
"""
import concurrent.futures as cf
import json
import os
import re
import shutil
import time
import wave

import numpy as np

from config import config
from pipeline import eu_modus, fish_motor, manifest, mock, tts_client, usage_log

SR = 24000
ABBRUCH = (fish_motor.ModellRueckfall, tts_client.QuotaError, eu_modus.EUModusSperre)
STUECK_MAX = {"chatterbox": 280, "qwen": 400}    # Chatterbox teilt ab 280 selbst, aber mitten im Satz
PAUSE_S = {"satz": 0.25, "abschnitt": 0.35}      # zwischen Stuecken desselben bzw. verschiedener Abschnitte
QWEN_RTF, QWEN_ANLAUF_S = 0.41, 90.0             # gemessen 13.12.2026 (A10G, Stapel 8): 698 s Audio in 288 s
ZEICHEN_JE_S = 13.3                              # wie config.FISH_ZEICHEN_JE_AUDIO_S
FA_USD_100K = 0.03                               # config.ANGEBOT_USD_100K["wortzeiten"] (Monte Cristo gemessen)
FA_ANLAUF_S = 60.0                               # Container und Modell laden
HOEREN_ANLAUF_S = 40                             # je Whisper-Container: starten, Modell laden, ausklingen (gemessen 22-24 s)
HOEREN_JE_CONTAINER = 60                         # Saetze; je Container kommt der Anlauf dazu (14.12.2026: 20 -> 60)
FA_ZEICHEN_JE_CONTAINER = 40000                  # rund 45 Minuten Ton; weniger Container, weil jeder Anlauf und Ausklang kostet
HOER_GPUS = 2                                    # 15.12.2026 (CK): je Vertonungsspur 2 GPUs zum Hoeren: Wortzeiten
                                                 # hoechstens so viele Container, Whisper so viele warm ab Fish-Start
FA_CONTAINER_MAX = HOER_GPUS                     # vorher 10; mit laufender Lieferung kommen die Bloecke verteilt
HOEREN_CONTAINER_MAX = 10                        # Whisper ohne warme Container (Nachrunden, kleine Laeufe)
HOER_WARM_MAX = 5                                # 15.12.2026 (CK): warme Whisper-Container nach Satzzahl; mit Fish 1 + FA 2
                                                 # bzw. VC 4 hoechstens 9 von 10 Modal-Plaetzen
HOER_SAETZE_JE_WARM = 400                        # Carol EN 15.12.: 1.940 Saetze auf 2 warmen Containern 10,9 min (Rechenzeit)
WARM_VORLAUF_S = 240                             # bis Modal die L4 zuteilt (gemessen 3-4 min, Alice + Carol 15.12.2026)
NACHLAUF_S_JE_SATZ = 0.2                         # Arbeit zwischen Ende der Vertonung bzw. VC und dem Hoeren (Carol: ~5 min/1.940)
WARM_AB_ANTEIL = 0.75                            # spaet vorwaermen: wenn dieser Anteil der Bloecke fertig ist
FA_LEERLAUF_S = 60                               # so lange haelt Modal einen Container ohne Arbeit offen (Standard)
FA_LOKAL_BLOECKE = 3                             # bis so viele Bloecke: CPU hier (~95 s je Block) statt Modal


def lesen(pfad):
    with wave.open(pfad, "rb") as w:
        sr, nch = w.getframerate(), w.getnchannels()
        x = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").astype("float32") / 32768.0
    return (x.reshape(-1, nch).mean(axis=1) if nch > 1 else x), sr


def schreiben(pfad, x, sr=SR):
    with wave.open(pfad + ".tmp", "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes((np.clip(x, -1, 1) * 32767).astype("<i2").tobytes())
    os.replace(pfad + ".tmp", pfad)


# ============================================================ Stuecke (Chatterbox, Qwen)
_SATZENDE = re.compile(r"(?<=[.!?…:;])[\"”»«“’']*\s+")


def _zerlegen(t, maxlen):
    if len(t) <= maxlen:
        return [t]
    for muster in (_SATZENDE, re.compile(r"(?<=,)\s+"), re.compile(r"\s+")):
        ks = [m for m in muster.finditer(t) if t[:m.start()].strip() and t[m.end():].strip()]
        if ks:
            m = min(ks, key=lambda k: abs(k.end() - len(t) // 2))
            return _zerlegen(t[:m.end()].strip(), maxlen) + _zerlegen(t[m.end():].strip(), maxlen)
    return [t]


def stuecke(block, maxlen):
    """[(text, abschnitt-Nr.)] – nie laenger als maxlen, Grenzen an Abschnitten, Satzenden, zuletzt Kommas/Leerzeichen.
    Kurze Nachbarn desselben Satzes bleiben zusammen (Begleitsatz 'sagte er' klingt allein falsch)."""
    out = []
    for nr, a in enumerate(block["abschnitte"]):
        for t in _zerlegen(a["text"].strip(), maxlen):
            offen = out and not re.search(r"[.!?…][\"”»«“’')]*$", out[-1][0])
            if offen and len(out[-1][0]) + 1 + len(t) <= maxlen:
                out[-1] = (f"{out[-1][0]} {t}", nr)
            elif re.search(r"\w", t):
                out.append((t, nr))
    return out


def zusammensetzen(dateien, nrn, ziel):
    """Stuecke -> Block-WAV. Laengere Pause, wenn ein neuer Abschnitt beginnt."""
    teile, vor = [], None
    for p, nr in zip(dateien, nrn):
        x, sr = lesen(p)
        if sr != SR:
            raise RuntimeError(f"{os.path.basename(p)}: {sr} Hz statt {SR}")
        if vor is not None:
            teile.append(np.zeros(int(PAUSE_S["satz" if nr == vor else "abschnitt"] * SR), dtype="float32"))
        teile.append(x)
        vor = nr
    schreiben(ziel, np.concatenate(teile))


# ============================================================ Motoren
class Motor:
    art, parallel = "einzeln", 1

    def __init__(self, e, b, rg):
        self.e, self.b, self.rg = e, b, rg
        self.werk, self.lg = e["werk"], e["sprache"]
        self.info = e["stimmen"]["erzaehler"]

    def pruefen(self):
        return None

    @staticmethod
    def _zeichen(bloecke):
        return sum(len(x["text"]) for x in bloecke)


class FishApi(Motor):
    @property
    def parallel(self):
        return min(int(self.rg["parallel"]), fish_motor.PARALLEL)

    def pruefen(self):
        try:
            fish_motor.api_key()
            if fish_motor.fish_id(self.info["stimme"], self.lg) or fish_motor.klon_clip(self.info["stimme"], self.lg):
                return None                                    # ohne Fish-Modell legt sprechen() es an (wie 503)
            return f"{self.info['stimme']}: weder Fish-Modell noch klon_{self.lg}.wav im Archiv"
        except Exception as x:
            return f"Fish-API: {str(x)[:120]}"

    def kosten(self, bloecke):
        return sum(fish_motor.kosten_usd(x["text"]) for x in bloecke)

    def sprechen(self, block, versuch, ziel):
        wav, woerter, info = fish_motor.tts_zeitmarken(
            block["text"], fish_motor.fish_id(self.info["stimme"], self.lg, anlegen=True))
        usage_log.log_stueck(f"fish-{fish_motor.MODELL}", anzahl=info["bytes"], extra={"block": block["id"]})
        with open(ziel + ".tmp", "wb") as f:                   # erst buchen, dann schreiben: bezahlt ist bezahlt
            f.write(wav)
        os.replace(ziel + ".tmp", ziel)
        return {"woerter": woerter, "info": {**info, "weg": "api"}}


class FishModal(Motor):
    """Ein H100-Lauf je Stapel. Nachrunden gehen ueber die Fish-API, wenn das erlaubt und billiger ist als der Kaltstart.
    liefert (15.12.2026): fertige Bloecke kommen schon waehrend des Laufs ueber stapel(..., geliefert=)."""
    art = "stapel"
    liefert = True

    def __init__(self, e, b, rg):
        super().__init__(e, b, rg)
        frei = not fish_motor.ist_kundenwerk(b) and not eu_modus.aktiv(b=b)
        self.api = FishApi(e, b, rg) if frei else None

    def pruefen(self):
        if not fish_motor.klon_clip(self.info["stimme"], self.lg):
            return f"{self.info['stimme']}: kein klon_{self.lg}.wav im Archiv"
        return _modal_da()

    def dauer_s(self, bloecke):
        """Geschaetzte Laufzeit des H100 inkl. Kaltstart (so lange halten die Hoer-GPUs warm)."""
        s = fish_motor.modal_schaetzung(self._zeichen(bloecke)) if bloecke else {"gpu_s": 0, "kaltstart_s": 0}
        return s["gpu_s"] + s["kaltstart_s"] if bloecke else 0.0

    def kosten(self, bloecke):
        if not bloecke:
            return 0.0
        s = fish_motor.modal_schaetzung(self._zeichen(bloecke))
        return (s["usd"] + s["kaltstart_usd"]) * float(getattr(config, "FISH_MODAL_AUFSCHLAG", 1.2))

    def stapel(self, liste, geliefert=None):
        """geliefert(block_id, {"woerter", "info"}): Aufnahme liegt schon am Ziel, waehrend der Lauf weitergeht."""
        bl = [x for x, _, _ in liste]
        if self.api and all(v > 0 for _, v, _ in liste) and self.api.kosten(bl) < self.kosten(bl) and not self.api.pruefen():
            return _parallel(self.api, liste, geliefert)
        from pipeline import s503_vertonung_fish as s503
        out = {}
        for v in sorted({v for _, v, _ in liste}):             # Seed und Ablage im Volume gelten je Versuch
            teil = {x["id"]: (x, z) for x, w, z in liste if w == v}
            auftrag = [{"ids": [i], "text": x["text"], "key": i, "soll": manifest.hash_obj([i, x["text"], self.info])[:20]}
                       for i, (x, _) in teil.items()]

            def ab(i, r, teil=teil):
                p, woerter, info = r
                os.replace(p, teil[i][1])
                out[i] = {"woerter": woerter or None, "info": info}
                if geliefert:
                    geliefert(i, out[i])
            erg, _ = s503.modal_stapel(self.werk, self.lg, auftrag, self.info, runde=v, stage=None,
                                       paket=s503.paket_name(self.werk, self.lg) + "_neu",
                                       bdir=_arbeit(self.werk, self.lg, "fish"), **({"geliefert": ab} if geliefert else {}))
            for i, r in erg.items():
                if i not in out:
                    ab(i, r)
                else:
                    out[i]["info"] = r[2]                      # GPU erst am Ende bekannt
        return out


class Gemini(Motor):
    @property
    def parallel(self):
        return int(self.rg["parallel"])

    def pruefen(self):
        return None if self.info.get("gemini_id") else f"{self.info['stimme']} ohne Gemini-ID"

    def kosten(self, bloecke):
        from pipeline import s500_vertonung_gemini as s500
        return s500.kosten("gemini", self._zeichen(bloecke)) / s500.KOSTEN_PUFFER

    def sprechen(self, block, versuch, ziel):
        from pipeline import s500_vertonung_gemini as s500
        if not s500._synth_retry(s500._ensure_terminal(block["text"]), block.get("stil") or "", ziel + ".tmp.wav",
                                 self.info["gemini_id"], self.lg, block["id"]):      # Kosten bucht tts_client
            raise RuntimeError("Gemini-TTS ohne Ergebnis")
        os.replace(ziel + ".tmp.wav", ziel)
        return {"woerter": None, "info": {"weg": "api"}}


class _Stueckweise(Motor):
    art = "stapel"

    def _auftrag(self, liste):
        """{block-id: [(stueck-id, text, abschnitt-Nr.)]}"""
        return {x["id"]: [(f"{x['id']}__{k:02d}", t, nr) for k, (t, nr) in enumerate(stuecke(x, STUECK_MAX[self.name]))]
                for x, _, _ in liste}

    def _fuegen(self, liste, auftrag, pfade):
        out = {}
        for x, _, ziel in liste:
            st = auftrag[x["id"]]
            if st and all(i in pfade for i, _, _ in st):       # ein fehlendes Stueck = Block fehlt (Rueckgabe)
                zusammensetzen([pfade[i] for i, _, _ in st], [nr for _, _, nr in st], ziel)
                out[x["id"]] = {"woerter": None, "info": {"weg": "modal", "stuecke": len(st)}}
        return out


class Chatterbox(_Stueckweise):
    name = "chatterbox"

    def pruefen(self):
        ref = self.info.get("referenz")
        if ref and not os.path.exists(ref if os.path.isabs(ref) else os.path.join(config.BASE_DIR, ref)):
            return f"Referenz {ref} fehlt"
        return _modal_da()

    def kosten(self, bloecke):
        from pipeline import s500_vertonung_gemini as s500
        return s500.kosten("chatterbox", self._zeichen(bloecke)) / s500.KOSTEN_PUFFER

    def stapel(self, liste):
        from pipeline import s502_vertonung_chatterbox as cb
        auftrag = self._auftrag(liste)
        tag = time.strftime("%Y%m%d%H%M%S")                    # neuer Ordner im Volume = neuer Versuch
        _, daten = cb.paket_bauen(self.werk, self.lg, [(i, t) for st in auftrag.values() for i, t, _ in st],
                                  self.info["stimme"], self.info["referenz"], (self.info.get("adapter") or {}).get("name"),
                                  ex=float(self.rg["ex"]), cfg=float(self.rg["cfg"]), tag=tag, teil="synthese")
        cb.modal_lauf(self.werk, self.lg, tag=tag)             # Kosten bucht gpu_tts/tts_modal_opt.py
        adir = _arbeit(self.werk, self.lg, "chatterbox")
        return self._fuegen(liste, auftrag, cb.einsetzen(self.werk, self.lg, daten, adir))


class Qwen(_Stueckweise):
    name = "qwen"

    def _referenz(self):
        clip = fish_motor.klon_clip(self.info["stimme"], self.lg)
        steck = os.path.join(os.path.dirname(clip), "steckbrief.json") if clip else ""
        text = ""
        if os.path.exists(steck):
            with open(steck, encoding="utf-8") as f:
                text = ((json.load(f).get("referenzen") or {}).get(self.lg) or {}).get("text") or ""
        return clip, text or fish_motor.klon_text(self.lg)

    def pruefen(self):
        from pipeline import qwen_design as QD
        clip, text = self._referenz()
        if not clip or not text:
            return f"{self.info['stimme']}: Klon-Clip oder Transkript {self.lg} fehlt"
        return _modal_da() if self.lg in QD.SPRACHEN else f"Qwen: Sprache {self.lg} nicht eingerichtet"

    def kosten(self, bloecke):
        if not bloecke:
            return 0.0
        sek = QWEN_ANLAUF_S + self._zeichen(bloecke) / ZEICHEN_JE_S * QWEN_RTF
        return sek / 3600 * float(config.MODAL_A10G_USD_H)

    def stapel(self, liste):
        from pipeline import qwen_design as QD
        auftrag, (clip, ref_text) = self._auftrag(liste), self._referenz()
        seed = {x["id"]: 11 + v for x, v, _ in liste}
        jobs = [{"key": i, "ref": "ref.wav", "ref_text": ref_text, "text": t, "language": QD.SPRACHEN[self.lg],
                 "seed": seed[b]} for b, st in auftrag.items() for i, t, _ in st]
        paket = f"w500_{QD.slug(self.werk)[:30]}_{self.lg}_{manifest.hash_obj([jobs, manifest.hash_datei(clip)])[:8]}"
        d = os.path.join(config.BASE_DIR, "gpu_qwen", paket)
        os.makedirs(d, exist_ok=True)
        shutil.copyfile(clip, os.path.join(d, "ref.wav"))
        out = QD._modal(self.werk, paket, {"design": [], "klon": jobs, "embed": False}, stage=None, zweck="qwen_500")
        pfade = {j["key"]: p for j in jobs if os.path.exists(p := os.path.join(out, j["key"] + ".wav"))}
        return self._fuegen(liste, auftrag, pfade)


class Attrappe(Motor):
    """Testmodus (RUN_MODE mock): erkennbare Mock-WAV in Sprechlaenge, kostet nichts."""
    parallel = 4

    def kosten(self, bloecke):
        return 0.0

    def sprechen(self, block, versuch, ziel):
        mock.wav(ziel, frames=int(max(1.0, sum(len(a["text"]) for a in block["abschnitte"]) / ZEICHEN_JE_S) * SR))
        return {"woerter": None, "info": {"mock": True}}


def motor_fuer(e, b, rg):
    if mock.aktiv():
        return Attrappe(e, b, rg)
    mo = e["motor"]
    if mo["engine"] == "fish":
        return (FishModal if mo["weg"] == "modal" else FishApi)(e, b, rg)
    return {"gemini": Gemini, "chatterbox": Chatterbox, "qwen": Qwen}[mo["engine"]](e, b, rg)


def _modal_da():
    try:
        import modal  # noqa: F401
        return None
    except Exception as x:
        return f"Modal fehlt ({type(x).__name__})"


def _arbeit(werk, lg, name):
    d = os.path.join(config.work_dir(werk), "_500", lg, f"{name}_neu")
    os.makedirs(d, exist_ok=True)
    return d


def _parallel(motor, liste, geliefert=None):
    ctx = usage_log._aktiv()

    def eins(x):
        usage_log.set_context(ctx["book"], ctx["stage"], **(ctx["extra"] or {}))
        return motor.sprechen(*x)
    out, fehler = {}, None
    with cf.ThreadPoolExecutor(motor.parallel) as ex:
        laeuft = {ex.submit(eins, x): x[0] for x in liste}
        for f in cf.as_completed(laeuft):
            block = laeuft[f]
            try:
                out[block["id"]] = f.result()
                if geliefert:
                    geliefert(block["id"], out[block["id"]])
            except ABBRUCH as x:
                fehler = x
            except Exception as x:
                print(f"[500] {block['id']}: {type(x).__name__}: {str(x)[:120]}", flush=True)
    if fehler and not out:
        raise fehler
    return out


# ============================================================ Wortzeiten (MMS_FA)
def fa_container(zeichen):
    return min(FA_CONTAINER_MAX, max(1, -(-int(zeichen) // FA_ZEICHEN_JE_CONTAINER)))


def warm_zahl(saetze):
    """Warme Whisper-Container fuer so viele Saetze: HOER_GPUS bis HOER_WARM_MAX."""
    return min(HOER_WARM_MAX, max(HOER_GPUS, -(-int(saetze or 0) // HOER_SAETZE_JE_WARM)))


def warm_spaet(saetze):
    """Erst spaeter vorwaermen? Ja, wenn zwischen Ende der Vertonung (bzw. VC) und dem Hoeren mehr Zeit liegt, als
    Modal zum Zuteilen braucht; sonst stehen die Container nur warm herum (Carol EN 15.12.: 36 min L4 Leerlauf)."""
    return int(saetze or 0) * NACHLAUF_S_JE_SATZ > WARM_VORLAUF_S


def hoeren_container(saetze):
    return min(HOEREN_CONTAINER_MAX, max(1, -(-int(saetze) // HOEREN_JE_CONTAINER)))


class Ausrichter:
    """MMS_FA ueber viele kleine Lieferungen: Modal-App bzw. Modell bleiben bis schliessen() offen."""

    def __init__(self, werk, lg, art):
        self.werk, self.lg, self.art = werk, lg, art
        self._app = self._al = self._fertig = None

    def pruefen(self):
        from pipeline import s510_hoerspiel_hybrid as s510
        return None if mock.aktiv() else s510.aligner_pruefen(self.art, False)

    def kosten(self, zeichen):
        if self.art == "cpu" or mock.aktiv() or not zeichen:
            return 0.0
        return fa_container(zeichen) * FA_ANLAUF_S / 3600 * float(config.MODAL_L4_USD_H) + zeichen / 1e5 * FA_USD_100K

    def rechnen(self, jobs):
        if mock.aktiv():
            return {k: _gleichmaessig(p, w) for k, p, w in jobs}
        if self.art == "modal":
            try:
                return self._modal(jobs)
            except ABBRUCH:
                raise
            except Exception as x:
                print(f"[500] FA auf Modal nicht nutzbar -> CPU: {type(x).__name__}: {str(x)[:120]}", flush=True)
                self.art = "cpu"
        if self._al is None:
            from pipeline.fa_mms import Aligner
            self._al = Aligner()
            self._al.fenster = True
        out = {}
        for k, p, w in jobs:
            try:
                out[k] = self._al.ausrichten(p, w, mit_guete=True)
            except Exception as x:                             # Text laenger als Audio: Befund des Blocks, kein Abbruch
                print(f"[500] FA {k}: {type(x).__name__}: {str(x)[:120]}", flush=True)
                out[k] = [None] * len(w)
        return out

    def _modal(self, jobs):
        from gpu_fa import schnitt_modal as F
        from pipeline import spuren as SP
        if self._app is None:
            self._app = F.app.run()
            self._app.__enter__()
        self._leerlauf()
        prefix = f"s500/{self.werk}/{self.lg}/{time.strftime('%Y%m%d%H%M%S')}"
        arbeit, t0 = [], time.time()
        with F.vol.batch_upload(force=True) as v:
            for i, (k, p, w) in enumerate(jobs):
                v.put_file(p, f"/{prefix}/{i:05d}.wav")
                arbeit.append({"key": k, "wav": f"/{prefix}/{i:05d}.wav", "woerter": w, "guete": True})
        out = {}
        n = min(len(arbeit), fa_container(sum(len(x) for a in arbeit for x in a["woerter"])))
        laeufe = []
        for res in SP.modal_map(F.zeiten, SP.modal_stuecke(arbeit, mindest=-(-len(arbeit) // max(1, n)))):
            laeufe.append(res.pop("_lauf", None) or {})
            out.update(res)
        try:
            F.vol.remove_file(f"/{prefix}", recursive=True)
        except Exception:
            pass                                               # Rest im Volume stoert nicht
        ex = {"art": "fa", "bloecke": len(jobs)}
        if usage_log.log_laeufe(None, None, laeufe, ex) is None:       # Zeit nicht gemeldet
            usage_log.log_gpu(None, None, time.time() - t0, gpu="L4", extra=ex)
        self._fertig = (time.time(), max(1, len(laeufe)))
        return out

    def _leerlauf(self):
        """Zeit seit der letzten Lieferung buchen: bis zu FA_LEERLAUF_S je Container bleibt die GPU an und kostet."""
        if self._fertig:
            (t, n), self._fertig = self._fertig, None
            if (s := min(FA_LEERLAUF_S, time.time() - t) * n) >= 1:
                usage_log.log_gpu(self.werk, "500", s, gpu="L4", extra={"sprache": self.lg, "teil": "fa", "art": "fa-leerlauf"})

    def schliessen(self):
        self._leerlauf()
        if self._app is not None:
            app, self._app = self._app, None
            app.__exit__(None, None, None)


class Hoerer:
    """Whisper je Satz (Sprache und Text), ein Buendel je Runde. Unter spuren.lokal_unter() Saetzen rechnet die CPU.
    vorwaermen() (15.12.2026): App oeffnen und HOER_GPUS Container warm halten, waehrend Fish noch spricht; dann hoeren
    alle Runden ohne Warten auf eine GPU. schliessen() gibt Container und Modal-Plaetze frei und bucht den Leerlauf.
    Alle Modal-Schritte laufen in einem eigenen Faden (die offene App gehoert zu ihrem Faden)."""

    def __init__(self, werk, lg, art):
        self.werk, self.lg, self.art = werk, lg, art
        self._ex = self._warm = None                           # Faden; {app, fn, plaetze, n, seit, belegt_s}
        self._start = None

    def warm_kosten(self, sek, n=HOER_GPUS):
        """Leerlauf von n warmen Containern ueber sek Sekunden (Obergrenze: ohne die Rechenzeit darin)."""
        if self.art != "modal" or mock.aktiv() or not sek:
            return 0.0
        return int(n) * float(sek) / 3600 * float(config.MODAL_L4_USD_H)

    def vorwaermen(self, n=HOER_GPUS):
        """Startet im Hintergrund; blockiert nicht. -> True, wenn gestartet."""
        if self.art != "modal" or mock.aktiv() or self._ex is not None:
            return False
        self._ex = cf.ThreadPoolExecutor(1)
        self._start = self._ex.submit(self._oeffnen, n)
        return True

    def _oeffnen(self, n):
        import contextlib
        from gpu_sprache.sprache_modal import app, pruefen
        from pipeline import grenzen, spuren as SP
        st = contextlib.ExitStack()
        try:
            SP._modal_vermerk("whisper_warm", n)
            k = st.enter_context(grenzen.plaetze("modal", n))
            st.enter_context(app.run())
            pruefen.update_autoscaler(min_containers=k, max_containers=k)
            self._warm = {"st": st, "fn": pruefen, "n": k, "seit": time.time(), "belegt_s": 0.0}
            print(f"[500] Whisper {self.lg}: {k} Container warm", flush=True)
        except Exception:
            st.close()
            raise

    def _bereit(self):
        """Warm und nutzbar? Ein gescheitertes Vorwaermen faellt auf den normalen Weg zurueck."""
        if self._start is None:
            return False
        try:
            self._start.result()
        except Exception as x:
            print(f"[500] Whisper warm nicht moeglich -> normal: {type(x).__name__}: {str(x)[:120]}", flush=True)
            self._start = None
            return False
        return self._warm is not None

    def schliessen(self):
        if self._ex is None:
            return
        try:
            if self._bereit():
                self._ex.submit(self._zu).result()
        finally:
            self._ex.shutdown(wait=True)
            self._ex = self._start = self._warm = None

    def _zu(self):
        w = self._warm
        try:
            w["fn"].update_autoscaler(min_containers=0)
        finally:
            w["st"].close()
        leer = max(0.0, w["n"] * (time.time() - w["seit"] - w["belegt_s"]))
        if leer >= 1:
            usage_log.log_gpu(self.werk, "500", leer, gpu="L4", extra={"sprache": self.lg, "teil": "pruefung",
                                                                      "art": "whisper-warm"})

    def pruefen(self):
        from pipeline import s520_audio_pruefung as s520
        return None if mock.aktiv() else "; ".join(s520.werkzeuge_pruefen(None, self.art, False, True)) or None

    def kosten(self, saetze, zeichen):
        from pipeline import spuren as SP
        if self.art == "cpu" or mock.aktiv() or not saetze or SP.lokal(saetze):
            return 0.0
        return hoeren_container(saetze) * HOEREN_ANLAUF_S / 3600 * float(config.MODAL_L4_USD_H) + zeichen / 1e5 * float(config.ANGEBOT_USD_100K["pruefung"])

    def hoeren(self, jobs):
        """jobs [(id, wav, text)] -> {id: {top, p, text, dauer} | {fehler}}"""
        if mock.aktiv():
            return {i: {"top": self.lg, "p": 1.0, "text": t} for i, _, t in jobs}
        from pipeline import s520_audio_pruefung as s520
        if jobs and self._bereit():
            def warm():
                t0 = time.time()
                try:
                    return s520.sprache_modal([(i, p) for i, p, _ in jobs], self.werk, self.lg, stage="500",
                                              teil="pruefung", mindest=-(-len(jobs) // self._warm["n"]),
                                              offen=self._warm["fn"])     # auf alle warmen Container verteilt
                finally:
                    self._warm["belegt_s"] += time.time() - t0     # diese Zeit bucht log_laeufe
            try:
                return self._ex.submit(warm).result()
            except Exception as x:
                print(f"[500] Whisper warm gescheitert -> normal: {type(x).__name__}: {str(x)[:120]}", flush=True)
        return s520.sprache([(i, p) for i, p, _ in jobs], self.werk, self.lg, self.art, stage="500", teil="pruefung",
                            mindest=HOEREN_JE_CONTAINER)


def _gleichmaessig(pfad, woerter):
    with wave.open(pfad, "rb") as w:
        d = w.getnframes() / w.getframerate()
    n = len(woerter) or 1
    return [(d * i / n, d * (i + 0.8) / n, 1.0) for i in range(len(woerter))]
