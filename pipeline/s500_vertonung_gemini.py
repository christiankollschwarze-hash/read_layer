"""STAGE 500 — Vertonung (Umbau Phase 2, GATE_KATALOG.md Zeile 500, 02.11.2026)
Funktion:     Satz-WAVs je bestellter Audiosprache (Hoerbuch/Hoerspiel-Erzaehlerspur) in der Engine der Stufe:
              Basic -> Chatterbox auf Modal (pipeline/s502_vertonung_chatterbox.py), Premium/Drama -> Gemini-TTS
              bzw. bei book.json audio_motor fish -> Fish Drama 3 (pipeline/s503_vertonung_fish.py, Block-Vertonung mit
              Wort-Zeitmarken, Bloecke/Anweisungen aus 430; seit 25.11.2026)
              (hier: Bloecke mit FA-Schnitt am Energietal, Sentinel, Solo-Fallback). Ansage-Knoten aus 400 mit.
Wirkungsweise: Manifest work/500_vertonung.json je Sprache/Satz mit Eingangs-Hash (Sprechtext inkl. Aussprache-
              Lexikon, Engine, Stimme, Modell, Adapter-Version, Stil): nur neue/geaenderte Saetze werden
              vertont (Altfassung/geaenderte Stimme -> automatisch neu). Vor jedem kostenpflichtigen Lauf
              Kostenschaetzung: Somnio im Budget (Regler --budget, Standard 0 $) -> auto, sonst Mensch
              (--kosten-freigeben USD). Satzpruefung je Satz
              (FA: Woerter/Nachklang/Vorlauf/Abbruch; Chatterbox im Modal-Lauf, Gemini per Modal-GPU, Regler --fa modal|cpu) + Dauer je Zeichen
              (Median der Sprache), leer, Clipping; auffaellig -> bis 2x neu (bestes bleibt, Nachklang gekappt).
              Erster Lauf uebernimmt vorhandene WAVs ohne Kosten bei eindeutigem Altbeleg mit gleicher Engine,
              Stimme und Adapter (book.json tts/stimme, gpu_tts/<werk>_<lg>/jobs.json, Alt-500 audio_voice_used).
Eingang:      work/400_regie.json (production.sprechtext/direction/pause_after_ms, ansagen; Gate 400 frei),
              work/casting.json Schema 2 freigegeben (rollen[lg][stufe].erzaehler: gemini_id bzw. referenz; adapter;
              Gate 410 frei), book.json (Bestellung, vertonung_regler), work/aussprache_<lg>.json (Lexikon, frei).
Ausgabe:      fassungen/<lg>/audio/<tag>.wav (Rohfassung, Tempo/Raender/Lautheit erst in 520), work/500_vertonung.json
              (Manifest Schema 1, Schluessel <lg>/<tag>), work/500_pruefung.json (Hoerliste), work/500_kosten.json
              (Freigaben). Altdatei 500_vertonung.json (production-Format) -> 500_vertonung_v1.json.
Gate:         Kosten (Somnio im Budget -> auto, sonst Mensch); Gate 400/410 frei, Casting freigegeben, eine Engine je
              Sprache, Stimme fuer Engine nutzbar, Adapter-Version registriert + freigegeben, Abdeckung + Aktualitaet
              nach Wiederholung, leer = 0, Mock im Live-Lauf = 0, FA-Pruefer verfuegbar -> sonst Stopp; auffaellig
              <= 1 %, Clipping = 0 -> sonst Mensch (Hoerliste); Gemini-Fallback > 10 % der Bloecke, Uebernahme,
              Altfassung ohne Sprechtext -> Hinweis. Probe N -> immer Mensch. Mensch-Freigabe gilt bei gleichem
              ausgabe_hash.
Kosten:       usage_log Stage 500 mit Sprache (Gemini-TTS je Aufruf in tts_client, Modal-GPU in tts_modal_opt).
Regler:       book.json vertonung_regler: --engine LG=gemini|chatterbox, --ex, --cfg, --block-min/
              --block-ideal/--block-max, --valley-ratio, --batch, --fp16 an|aus, --budget, --auffaellig-max,
              --dauer-min/--dauer-max, --versuche; dazu --satz ID (neu), --kapitel c001,c002, --lang, --neu,
              --probe N, --kosten-freigeben [LG=]USD (je Sprache einzeln; ohne LG = Gesamtbetrag),
              --annehmen ID --lang LG --grund TEXT (auffaelligen Satz annehmen, gilt bis neue WAV), --trocken.
Aufruf:       py -3.11 -m pipeline.s500_vertonung_gemini <werk> [Regler] [--wer CK]
Exit: 0 auto, 2 Stopp, 3 Mensch, 1 Fehler.
"""
import argparse
import array
import datetime as dt
import json
import os
import re
import statistics
import sys
import threading
import time
import wave

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from config import config
from pipeline import bestellung, gate, manifest, mock, status, usage_log
from pipeline import s410_casting as s410
from pipeline import s502_vertonung_chatterbox as cb

STAGE = "500"
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ENGINE = s410.ENGINE
LANG_CODE = {"en": "en-US", "de": "de-DE", "fr": "fr-FR", "es": "es-ES", "it": "it-IT"}
REGLER_STD = {"engine": {}, "ex": 0.5, "cfg": 0.5, "block_min": None, "block_ideal": None,
              "block_max": None, "valley_ratio": 0.45, "batch": cb.BATCH_STD, "fp16": False,
              "budget": getattr(config, "BUDGET_500_USD", 0.0), "auffaellig_max": 0.01,
              "dauer_min": 0.6, "dauer_max": 1.6, "versuche": 2, "parallel": 8, "fa": "modal"}
PRUEF_MODAL_MIN = 20         # ab so vielen Saetzen lohnt der Modal-Start (Container + Upload); darunter CPU
PRUEF_MODAL_CHUNK = 150      # Saetze je GPU-Aufruf (Modell wird je Aufruf einmal geladen)
MS_GEMINI = 0.065            # s je Zeichen (Erwartung FA-Pruefer; Dauer-Gate misst den Median der Sprache)
KOSTEN_PUFFER = 1.15         # Wiederholungen/Fallback
FALLBACK_HINWEIS = 0.10
RETRIES = 4
PAUSE = None                 # s zwischen Gemini-Aufrufen (None = config.TTS_DELAY_SECONDS)
UNGEPRUEFT = "ungeprueft"       # verbucht, Satzpruefung noch offen (Abbruch nach dem Vertonen)
RANG = {None: 0, "nachklang": 1, "vorlauf": 2, "dauer": 3, "zu_lang": 3, "verschmiert": 3,
        "nicht_ausrichtbar": 3, "clipping": 3, "zu_kurz": 4, "nicht_gehoert": 4, "leer": 5}
SENTINEL = {"de": "So weit, so gut.", "en": "So far, so good.", "fr": "Jusqu'ici, tout va bien.",
            "es": "Hasta aquí, todo bien.", "it": "Fin qui, tutto bene."}
SENTINEL_ID = "__sentinel__"
BLOCK_WPS, BLOCK_MAX_DUR_FACTOR = 2.5, 2.5
_TERMINAL = ".?!…:;"


# ============================================================ Ablage
def pfad(werk):
    return config.work_path(werk, "500_vertonung")


def audio_dir(werk, lg):
    return os.path.join(config.book_dir(werk), "fassungen", lg, "audio")


def _json(p, leer=None):
    if not os.path.exists(p):
        return leer
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def _manifest(werk, schreiben):
    """Manifest laden; Altdatei (production-Format) beim echten Lauf nach 500_vertonung_v1.json verschieben."""
    p = pfad(werk)
    alt = _json(p)
    if alt is not None and (alt.get("schema") != manifest.SCHEMA or "eintraege" not in alt):
        if not schreiben:
            m = manifest.Manifest.__new__(manifest.Manifest)
            m.book_id, m.name, m.pfad = werk, "500_vertonung", p
            m.basis = os.path.dirname(os.path.dirname(p))
            m.d = {"schema": manifest.SCHEMA, "stage": STAGE, "meta": {}, "eintraege": {}}
            return m, True
        os.replace(p, os.path.join(config.work_dir(werk), "500_vertonung_v1.json"))
        return manifest.Manifest(werk, "500_vertonung", stage=STAGE), True
    return manifest.Manifest(werk, "500_vertonung", stage=STAGE), alt is None


# ============================================================ Einheiten
def _ensure_terminal(t):
    t = (t or "").rstrip()
    tail = t.rstrip("\"”»’'）)]")
    return t if (not t or (tail and tail[-1] in _TERMINAL)) else t + "."


def einheiten(data, lg):
    """[{id, typ, text, style, pause}] in Hoerreihenfolge (Ansagen Anfang, Knoten, Ansagen Ende); alt = ohne Sprechtext."""
    content = data.get("content") or {}
    prod = data.get("production") or {}
    sp, di, pa = (prod.get(k) or {} for k in ("sprechtext", "direction", "pause_after_ms"))
    an = (data.get("ansagen") or {}).get(lg) or []
    out, alt = [], 0

    def ansage(k):
        return {"id": k["id"], "typ": "ansage", "text": (k.get("sprechtext") or k.get("text") or "").strip(),
                "style": k.get("direction") or "", "pause": k.get("pause_after_ms")}
    out += [ansage(k) for k in an if k.get("position") == "anfang"]
    for tid, e in content.items():
        if not isinstance(e, dict) or e.get("type", "s") in config.NO_AUDIO_TYPES:
            continue
        t = (sp.get(tid) or {}).get(lg)
        if t is None and str(e.get(lg) or "").strip():
            from pipeline.sprechtext import sprechtext
            t = sprechtext(str(e[lg]).strip(), lg, e.get("type"))
            alt += 1
        if not (t or "").strip():
            continue
        out.append({"id": tid, "typ": e.get("type", "s"), "text": t.strip(), "style": (di.get(tid) or {}).get(lg) or "",
                    "pause": (pa.get(tid) or {}).get(lg)})
        if ((prod.get("sprache") or {}).get(tid) or {}).get(lg):      # 120 "Original behalten" (Fremdsatz)
            out[-1]["sprache"] = prod["sprache"][tid][lg]
    out += [ansage(k) for k in an if k.get("position") != "anfang"]
    return [u for u in out if u["text"]], alt


def _lexikon(werk, lg):
    try:
        from tools.tts_paket import lexikon, lex_text
        ers = lexikon(config.book_dir(werk), lg)
        return (lambda t: lex_text(t, ers)) if ers else (lambda t: t), len(ers)
    except Exception:
        return (lambda t: t), 0


# ============================================================ Engine / Stimme
def _stufen(b):
    z = {}
    for lg in b.audiosprachen():
        for p in b.produkte_fuer(sprache=lg):
            if p["inhalt"] in s410.AUDIO and p.get("stufe") and p["stufe"] not in z.setdefault(lg, []):
                z[lg].append(p["stufe"])
    return z


def engine_waehlen(stufen, vorgabe=None):
    """-> (engine, stufe, fehler)."""
    eng = sorted({ENGINE[s] for s in stufen if s in ENGINE})
    if vorgabe:
        st = next((s for s in stufen if ENGINE.get(s) == vorgabe), stufen[0] if stufen else None)
        return vorgabe, st, None
    if not eng:
        return None, None, f"keine Audio-Stufe ({', '.join(stufen) or '–'})"
    if len(eng) > 1:
        return None, None, f"zwei Engines ({'/'.join(stufen)}) – Regler --engine setzen"
    return eng[0], next(s for s in stufen if ENGINE.get(s) == eng[0]), None


def stimme(c, lg, stufe, engine):
    """-> (info, fehler). info: stimme, gemini_id, referenz, modell, adapter."""
    bs = (((c or {}).get("rollen") or {}).get(lg) or {}).get(stufe) or {}
    erz = bs.get("erzaehler") or {}
    if not erz.get("stimme"):
        return None, f"kein Erzaehler in rollen[{lg}][{stufe}]"
    info = {"stimme": erz["stimme"], "gemini_id": erz.get("gemini_id"), "referenz": erz.get("referenz"),
            "modell": erz.get("modell"), "adapter": bs.get("adapter"), "quelle": erz.get("quelle")}
    if engine == "gemini" and not info["gemini_id"]:
        return info, f"{erz['stimme']} ohne Gemini-ID"
    if engine == "chatterbox":
        if info["referenz"] is None and erz["stimme"] != s410.CB_STANDARD:
            return info, f"{erz['stimme']} ohne Chatterbox-Referenz"
        if info["referenz"] and not os.path.exists(os.path.join(config.BASE_DIR, info["referenz"])):
            return info, f"Referenz {info['referenz']} fehlt"
    return info, None


def adapter_pruefen(a):
    """Adapter aus casting.json gegen config.LORA_ADAPTER: -> fehler | None."""
    if not a:
        return None
    reg = (getattr(config, "LORA_ADAPTER", {}) or {}).get(a.get("name"))
    if not reg:
        return f"Adapter {a.get('name')} nicht registriert"
    if str(reg.get("version")) != str(a.get("version")):
        return f"Adapter {a.get('name')} v{a.get('version')} nicht verfuegbar (registriert v{reg.get('version')})"
    if not reg.get("freigegeben"):
        return f"Adapter {a.get('name')} v{a.get('version')} nicht freigegeben"
    return None


def altbeleg(werk, lg, roh, alt500):
    """Womit wurde der Altbestand einer Sprache vertont? -> [(engine, stimme, adapter)] aus book.json tts/stimme,
    gpu_tts/<werk>_<lg>/jobs.json (Chatterbox) und Alt-500_vertonung.json (Gemini, audio_voice_used)."""
    out = []
    t = roh.get("tts") if isinstance(roh.get("tts"), dict) else {}
    st = roh.get("stimme")
    st = st.get(lg) if isinstance(st, dict) else st
    if t.get(lg) in ("gemini", "chatterbox") and st:
        out.append((t[lg], st, roh.get("tts_lora") if t[lg] == "chatterbox" else None))
    j = _json(os.path.join(config.BASE_DIR, "gpu_tts", f"{werk}_{lg}", "jobs.json"))
    if j:
        out.append(("chatterbox", j.get("ref") or "chatterbox-standard", j.get("lora")))
    pr = (alt500 or {}).get("production") or {}
    if lg in (pr.get("audio_manifest") or {}) and pr.get("audio_voice_used"):
        out.append(("gemini", pr["audio_voice_used"], None))
    return out


def uebernahme_ok(belege, engine, info):
    """Nur bei eindeutigem Beleg: gleiche Engine, gleiche Stimme (Name bzw. Gemini-ID), gleicher Adapter."""
    if not belege or len({(e, s, a) for e, s, a in belege}) != 1:
        return False
    e, s_, a = belege[0]
    ad = (info.get("adapter") or {}).get("name") if engine == "chatterbox" else None
    return e == engine and s_ in (info["stimme"], info["gemini_id"]) and (a or None) == (ad or None)


def eingang_hash(u, tts_text, engine, info, rg):
    return manifest.hash_obj({"t": tts_text, "e": engine, "s": info["stimme"],
                              "id": info["gemini_id"] if engine == "gemini" else info["referenz"],
                              "m": info.get("modell"), "a": (info.get("adapter") or {}) if engine == "chatterbox" else None,
                              "d": u["style"] if engine == "gemini" else None,
                              "x": [rg["ex"], rg["cfg"]] if engine == "chatterbox" else None})


# ============================================================ Kosten
def kosten(engine, zeichen, heute=None):
    if not zeichen:
        return 0.0
    if engine == "chatterbox":
        usd = zeichen / 100_000 * (getattr(config, "ANGEBOT_USD_100K", {}) or {}).get("hoerbuch_basic", 0.5)
    else:
        m = config.MODELS.get("tts", "gemini-3.8-flash-tts")
        sek = zeichen * MS_GEMINI
        usd = usage_log._usd(m, zeichen // 4 + 1, 0, round(sek * 25), heute or dt.datetime.now(dt.timezone.utc))
        if usd is None:
            usd = zeichen / 100_000 * (getattr(config, "ANGEBOT_USD_100K", {}) or {}).get("hoerbuch_premium", 1.5)
    return round(usd * KOSTEN_PUFFER, 4)


def entscheidungen_pfad(werk):
    return os.path.join(config.work_dir(werk), "500_entscheidungen.json")


def annehmen(werk, lg, ids, wer, grund):
    """Auffaellige Saetze annehmen (Vermerk wer/wann/grund + datei_hash; gilt, solange die WAV gleich bleibt)."""
    if not grund:
        raise ValueError("--annehmen braucht --grund")
    m = manifest.Manifest(werk, "500_vertonung", stage=STAGE)
    d = _json(entscheidungen_pfad(werk), {}) or {}
    for t in ids:
        k = f"{lg}/{t}"
        h = m.datei_hash(k)
        if not h:
            raise ValueError(f"{k}: keine WAV im Manifest")
        d[k] = {"wer": wer, "wann": status.jetzt(), "grund": grund, "datei_hash": h,
                "pruefung": (m.get(k) or {}).get("pruefung")}
    manifest.json_atomar(entscheidungen_pfad(werk), d, indent=1)
    return d


def _freigabe_je_sprache(kf, plan):
    """kf {lg|'*': usd} -> Sprachen, deren Kosten freigegeben sind."""
    if not kf:
        return set()
    if "*" in kf and sum(p["usd"] for p in plan.values()) <= float(kf["*"]):
        return set(plan)
    return {lg for lg, p in plan.items() if lg in kf and p["usd"] <= float(kf[lg])}


def marke_pfad(werk, lg):
    return os.path.join(config.work_dir(werk), "_500", f"lauf_{lg}.json")


def marke_setzen(werk, lg, engine, stimme_, ids):
    """Vor dem kostenpflichtigen Lauf: Start, Engine, Stimme, Saetze. Bricht der Lauf ab, uebernimmt der naechste die
    schon entstandenen WAVs (juenger als Start) ohne neue Kosten und prueft sie nach."""
    os.makedirs(os.path.dirname(marke_pfad(werk, lg)), exist_ok=True)
    manifest.json_atomar(marke_pfad(werk, lg), {"start": time.time(), "engine": engine, "stimme": stimme_,
                                                "ids": sorted(ids), "wann": status.jetzt()})


def marke_weg(werk, lg):
    try:
        os.remove(marke_pfad(werk, lg))
    except OSError:
        pass


def _kosten_protokoll(werk, eintrag):
    p = os.path.join(config.work_dir(werk), "500_kosten.json")
    d = _json(p, {"freigaben": []}) or {"freigaben": []}
    d["freigaben"].append(eintrag)
    manifest.json_atomar(p, d, indent=1)


# ============================================================ WAV-Pruefung (lokal, ohne torch)
_WAV_CACHE = {}     # Pfad -> ((mtime_ns, groesse), info); Monitor 500 liest sonst bei jedem Aufruf alle WAVs (28.11.2026)


def wav_info(p):
    """-> {dauer, leer, clip} (clip = Anteil Vollaussteuerung). Zwischengespeichert je Datei (mtime, Groesse);
    Auswertung per numpy (reines Python brauchte bei ~5500 WAVs ~70 s im Monitor 500)."""
    try:
        st = os.stat(p)
        sig = (st.st_mtime_ns, st.st_size)
    except OSError:
        return {"dauer": 0.0, "leer": True, "clip": 0.0}
    hit = _WAV_CACHE.get(p)
    if hit and hit[0] == sig:
        return dict(hit[1])
    inf = _wav_info_lesen(p)
    _WAV_CACHE[p] = (sig, inf)
    return dict(inf)


def _wav_info_lesen(p):
    try:
        with wave.open(p, "rb") as w:
            n, sr, sw = w.getnframes(), w.getframerate(), w.getsampwidth()
            raw = w.readframes(n)
    except Exception:
        return {"dauer": 0.0, "leer": True, "clip": 0.0}
    dauer = n / float(sr or 1)
    raw = raw[:len(raw) // 2 * 2]
    if sw != 2 or not raw:
        return {"dauer": round(dauer, 3), "leer": dauer < 0.1, "clip": 0.0}
    try:
        import numpy as np
        a = np.frombuffer(raw, dtype="<i2")
        spitze = max(int(a.max()), -int(a.min()))
        clip = (int(np.count_nonzero((a >= 32700) | (a <= -32700))) / len(a)) if spitze >= 32700 else 0.0
    except ImportError:
        a = array.array("h", raw)
        if sys.byteorder == "big":
            a.byteswap()
        spitze = max(max(a), -min(a))
        clip = sum(1 for x in a if x >= 32700 or x <= -32700) / len(a) if spitze >= 32700 else 0.0
    return {"dauer": round(dauer, 3), "leer": dauer < 0.1 or spitze < 100, "clip": round(clip, 5)}


def wav_dauer(p):
    try:
        with wave.open(p, "rb") as w:
            return round(w.getnframes() / float(w.getframerate() or 1), 3)
    except Exception:
        return 0.0


class FaPruefer:
    """Satzpruefung per Forced Alignment (gpu_tts/cb_pruefung.py, MMS_FA) lokal auf der CPU (Gemini-Gleis)."""
    def __init__(self, ms):
        sys.path.insert(0, os.path.join(REPO, "gpu_tts"))
        import cb_pruefung
        cb_pruefung.MS_JE_ZEICHEN = ms
        self.cbp = cb_pruefung
        self.p = cb_pruefung.Pruefer("cpu")

    @staticmethod
    def _laden(p):
        """16-Bit-PCM per wave-Modul (torchaudio.load braucht in neuen Versionen TorchCodec, 15.11.2026)."""
        import numpy as np
        import torch
        with wave.open(p, "rb") as w:
            sr, nch, sw = w.getframerate(), w.getnchannels(), w.getsampwidth()
            roh = w.readframes(w.getnframes())
        if sw != 2:
            raise ValueError(f"{p}: erwarte 16-Bit-PCM, gefunden {sw * 8} Bit")
        x = np.frombuffer(roh, dtype="<i2").astype("float32") / 32768.0
        if nch > 1:
            x = x.reshape(-1, nch).mean(axis=1)
        return torch.from_numpy(x.copy()).unsqueeze(0), sr

    @staticmethod
    def _speichern(p, w, sr):
        import numpy as np
        x = (w.detach().cpu().reshape(-1).clamp(-1, 1).numpy() * 32767).astype("<i2")
        tmp = p + ".tmp"
        with wave.open(tmp, "wb") as o:
            o.setnchannels(1)
            o.setsampwidth(2)
            o.setframerate(int(sr))
            o.writeframes(x.tobytes())
        os.replace(tmp, p)

    def pruefe(self, text, p):
        w, sr = self._laden(p)
        return self.p.pruefe(text, w, sr)

    def kappen(self, p, ende):
        w, sr = self._laden(p)
        self._speichern(p, self.cbp.kappen(w, sr, ende), sr)


def pruefer_fabrik(ms):
    return FaPruefer(ms)


def _wav16_datei(p, ziel):
    """WAV -> 16 kHz mono 16 Bit (Upload fuer die Modal-Pruefung; der Pruefer rechnet ohnehin auf 16 kHz)."""
    import numpy as np
    with wave.open(p, "rb") as w:
        sr, nch, sw = w.getframerate(), w.getnchannels(), w.getsampwidth()
        roh = w.readframes(w.getnframes())
    if sw != 2:
        raise ValueError(f"{p}: erwarte 16-Bit-PCM")
    x = np.frombuffer(roh, dtype="<i2").astype("float32") / 32768.0
    if nch > 1:
        x = x.reshape(-1, nch).mean(axis=1)
    n = int(round(len(x) * 16000 / sr)) if sr != 16000 else len(x)
    y = np.interp(np.linspace(0, len(x) - 1, n), np.arange(len(x)), x) if (len(x) and n != len(x)) else x
    with wave.open(ziel, "wb") as o:
        o.setnchannels(1)
        o.setsampwidth(2)
        o.setframerate(16000)
        o.writeframes((np.clip(y, -1, 1) * 32767).astype("<i2").tobytes())


def pruefen_modal(jobs, werk, lg, ms):
    """jobs [(key, text, pfad)] -> {key: befund|{fehler}} ueber gpu_tts/pruef_modal.py (Modal-GPU)."""
    import tempfile
    sys.path.insert(0, os.path.join(REPO, "gpu_tts"))
    from pruef_modal import app, vol, pruefen
    prefix = f"/s500/{werk}/{lg}/{time.strftime('%Y%m%d%H%M%S')}"
    arbeit, out = [], {}
    with app.run():
        with tempfile.TemporaryDirectory() as tmp:
            with vol.batch_upload(force=True) as b:
                for i, (key, text, p) in enumerate(jobs):
                    lokal, ziel = os.path.join(tmp, f"{i:05d}.wav"), f"{prefix}/{i:05d}.wav"
                    _wav16_datei(p, lokal)
                    b.put_file(lokal, ziel)
                    arbeit.append({"key": key, "wav": ziel, "text": text})
        print(f"[500] {lg}: Satzpruefung Modal – {len(arbeit)} Saetze hochgeladen", flush=True)
        stuecke = [arbeit[i:i + PRUEF_MODAL_CHUNK] for i in range(0, len(arbeit), PRUEF_MODAL_CHUNK)]
        from pipeline import spuren as SP              # Modal-Grenze (10 Jobs, alle Stages)
        for res in SP.modal_map(pruefen, stuecke, kwargs={"ms": ms}):
            out.update(res)
        try:
            vol.remove_file(prefix, recursive=True)
        except Exception:
            pass
    return out


def pruefen_viele(pruefer, jobs, werk, lg, art="modal"):
    """Satzpruefung fuer viele Saetze: Modal-GPU (Regler fa=modal) mit CPU-Rueckfall je fehlendem Satz.
    jobs [(key, text, pfad)] -> {key: befund}. Mock/Testpruefer und kleine Mengen laufen lokal."""
    out = {}
    if art == "modal" and isinstance(pruefer, FaPruefer) and not mock.aktiv() and len(jobs) >= PRUEF_MODAL_MIN:
        t0 = time.time()
        try:
            res = pruefen_modal(jobs, werk, lg, pruefer.cbp.MS_JE_ZEICHEN)
            out = {k: v for k, v in res.items() if isinstance(v, dict) and "fehler" not in v}
            print(f"[500] {lg}: Satzpruefung Modal {len(out)}/{len(jobs)} in {(time.time() - t0) / 60:.1f} min",
                  flush=True)
        except Exception as e:
            print(f"[500] {lg}: Modal-Satzpruefung nicht nutzbar -> CPU: {type(e).__name__}: {str(e)[:120]}",
                  flush=True)
        finally:
            usage_log.log_gpu(werk, STAGE, time.time() - t0, extra={"sprache": lg, "teil": "pruefung"})
    rest = [j for j in jobs if j[0] not in out]
    t0 = time.time()
    for i, (key, text, p) in enumerate(rest, 1):
        out[key] = dict(pruefer.pruefe(text, p))
        if i % 50 == 0 or i == len(rest):
            r = (time.time() - t0) / i * (len(rest) - i)
            print(f"[500] {lg}: Satzpruefung CPU {i}/{len(rest)} (Rest ~{r / 60:.0f} min)", flush=True)
    return out


DAUER_TOL_S = 0.8            # s Zuschlag auf die obere Dauergrenze je Satz
KURZ_DAUER_S = 0.3           # kuerzer = fast leerer Clip
KURZ_S_JE_ZEICHEN = 0.012   # s je Zeichen darunter = unmoeglich schnell (normal ~0,06; Tests: 1-s-Mock-WAVs)


def _grund_lokal(info, text, median, rg):
    if info["leer"]:
        return "leer"
    if info["clip"] > 0.001:
        return "clipping"
    # 30.11.2026: fast leere Clips (Steuerbefehle wie "[Sitting down.]" bei Fish) -> Befund, auch ohne Median
    if len(text.strip()) >= 3 and (info["dauer"] < KURZ_DAUER_S or info["dauer"] / len(text) < KURZ_S_JE_ZEICHEN):
        return "zu_kurz"
    if median and len(text) >= 15:
        q = info["dauer"] / (len(text) * median)
        # 03.12.2026: kurze Saetze haben feste Anlauf-/Ausklangzeit -> obere Grenze + DAUER_TOL_S (sonst Fehlalarm bei Dialog)
        if q < rg["dauer_min"] or info["dauer"] > rg["dauer_max"] * len(text) * median + DAUER_TOL_S:
            return "dauer"
    return None


# ============================================================ Gemini-Engine
def _pause():
    return getattr(config, "TTS_DELAY_SECONDS", 4) if PAUSE is None else PAUSE


def synth(text, style, out, voice, lg):
    """Ein Gemini-TTS-Aufruf -> WAV (tts_client; Kosten loggt tts_client unter usage_log-Kontext)."""
    from pipeline import tts_client
    tts_client.synthesize_wav(text, style, out, voice, LANG_CODE.get(lg, lg))


def _synth_retry(text, style, out, voice, lg, label):
    from pipeline import tts_client
    for i in range(1, RETRIES + 1):
        try:
            synth(text, style, out, voice, lg)
            time.sleep(_pause())
            return True
        except tts_client.QuotaError:
            raise
        except Exception as e:
            if i < RETRIES:
                print(f"    {label}: Fehler ({type(e).__name__}), Versuch {i + 1}")
                time.sleep(i * 3 if _pause() else 0)
            else:
                print(f"    {label}: endgueltig fehlgeschlagen: {str(e)[:120]}")
    return False


def block_style(stile):
    """Stil des ersten Satzes + Aussprachehinweise aller Saetze (3.8: '; '-getrennt), ohne Dopplung."""
    teile = [s.split("; ") for s in stile if s]
    if not teile:
        return ""
    out = [teile[0][0]]
    for t in teile:
        for h in t[1:]:
            if h and h not in out:
                out.append(h)
    return "; ".join(out)


def _bloecke(content_reihe, offen, rg):
    """Plan ueber die ganze Kapitelfolge; Ausfuehrung nur fuer offene Saetze (zusammenhaengende Laeufe >= 2)."""
    from pipeline import block_planner as bp
    bp.BLOCKABLE, bp.PARA_BREAK = {"s", "dl"}, {"p"}
    bp.NO_AUDIO = set(config.NO_AUDIO_TYPES) | {"p"}
    for k, std in (("block_min", "TTS_BLOCK_MIN"), ("block_ideal", "TTS_BLOCK_IDEAL"), ("block_max", "TTS_BLOCK_MAX")):
        setattr(bp, k.upper(), int(rg[k] or getattr(config, std, getattr(bp, k.upper()))))
    out = []
    for seg in bp.plan_tag_blocks(content_reihe):
        ids = seg["tag_ids"]
        if seg["kind"] == "solo":
            out += [("solo", [t]) for t in ids if t in offen]
            continue
        lauf = []
        for t in ids + [None]:
            if t is not None and t in offen:
                lauf.append(t)
                continue
            if len(lauf) >= 2:
                out.append(("block", lauf))
            else:
                out += [("solo", [x]) for x in lauf]
            lauf = []
    return out


def gemini_vertonen(werk, lg, units, offen, voice, rg, adir, text_tts, out, fallback):
    """Fuellt out {tid: {pfad, block, fallback}} und fallback (Liste) laufend (Abbruch behaelt Fertiges). -> Bloecke."""
    from pipeline import audio_fa
    os.makedirs(adir, exist_ok=True)
    u_by = {u["id"]: u for u in units}
    reihe = [(u["id"], u["typ"]) for u in units if u["typ"] != "ansage"]
    plan = [("solo", [u["id"]]) for u in units if u["typ"] == "ansage" and u["id"] in offen]
    plan += _bloecke(reihe, offen, rg)
    n_block = sum(1 for k, _ in plan if k == "block")
    fa_sperre = threading.Lock()          # Blockschnitt (MMS_FA) seriell: RAM, Modell-Laden (Learning 22.10.)
    halt = threading.Event()
    # Fortschritt (TODO 22.11. Punkt 7): Saetze, Gewicht = Zeichen; Gemini-Tageskontingent als Hinweis
    from pipeline import fortschritt, grenzen
    n_par = 1 if mock.aktiv() else max(1, int(rg.get("parallel") or 1))
    gw = {t: len(text_tts.get(t) or "") for _k, ids in plan for t in ids}
    fs = fortschritt.Fortschritt(werk, "500", "Saetze", len(gw), gewicht=sum(gw.values()) or None, spuren=n_par,
                                 schreiben=bool(plan) and not mock.aktiv(), art="gemini")
    if plan:
        print(f"[500] {lg} Gemini: {fs.text_vorab()}", flush=True)
        rest = grenzen.rest_heute("gemini_tts")
        if rest is not None and rest < len(gw):
            print(f"[500] Hinweis: Gemini-Tageskontingent reicht heute noch fuer ~{rest} Anfragen; Rest ab "
                  f"{grenzen.naechster_reset().astimezone().strftime('%d.%m. %H:%M')}", flush=True)

    def solo(t, block=False, fb=None):
        p = os.path.join(adir, f"{t}.wav")
        if mock.aktiv():
            mock.wav(p)
        elif not _synth_retry(_ensure_terminal(text_tts[t]), u_by[t]["style"], p, voice, lg, t):
            return
        out[t] = {"pfad": p, "block": block, "fallback": fb}

    def aufgabe(kind, ids):
        if halt.is_set():
            return
        try:
            _aufgabe(kind, ids)
            fs.plus(len(ids), sum(gw.get(t, 0) for t in ids))
        except BaseException:
            halt.set()                         # z. B. QuotaError: keine weiteren Auftraege starten
            raise

    def _aufgabe(kind, ids):
        if kind == "solo" or mock.aktiv():
            for t in ids:
                solo(t)
            return
        saetze = [{"id": t, "text": _ensure_terminal(text_tts[t])} for t in ids]
        label = f"Block {ids[0]}..{ids[-1]} ({len(ids)})"
        bwav = os.path.join(adir, f"_blockS_{ids[0]}.wav")
        sent = _ensure_terminal(SENTINEL.get(lg, SENTINEL["en"]))
        grund = None
        if not _synth_retry(" ".join(s["text"] for s in saetze) + " " + sent,
                            block_style([u_by[t]["style"] for t in ids]), bwav, voice, lg, label):
            grund = "Block-TTS gescheitert"
        else:
            nw = sum(len(re.findall(r"\w+", s["text"])) for s in saetze)
            ist = wav_info(bwav)["dauer"]
            if ist > max(1.0, nw / BLOCK_WPS) * BLOCK_MAX_DUR_FACTOR:
                grund = f"Block zu lang ({ist:.0f}s)"
        if grund is None:
            try:
                with fa_sperre:
                    rep = audio_fa.fa_cut(bwav, saetze + [{"id": SENTINEL_ID, "text": sent}],
                                          valley_ratio=float(rg["valley_ratio"]))
                bnds, cuts = rep.get("boundaries", []), rep.get("cuts", [])
                if not (rep["net"]["ok"] and len(bnds) == len(ids) == len(cuts)
                        and all(b["status"] == "OK" for b in bnds)):
                    grund = "FLAG " + (",".join(f"{b['after_id']}:{b['reason']}" for b in bnds if b["status"] != "OK")
                                       or "Mengen/Schnitt")
                else:
                    pfade = [os.path.join(adir, f"{t}.wav") for t in ids]
                    st = os.path.join(adir, f"_sentinel_{ids[0]}.wav")
                    with fa_sperre:
                        w = audio_fa.slice_block(bwav, cuts, pfade + [st])
                    _weg(st)
                    if all(ok for _, ok in w[:len(ids)]):
                        for t, p in zip(ids, pfade):
                            out[t] = {"pfad": p, "block": True, "fallback": None}
                    else:
                        grund = "leeres Segment nach Schnitt"
            except Exception as e:
                grund = f"FA-Fehler {type(e).__name__}"
        _weg(bwav)
        if grund:
            print(f"  {label}: Fallback ({grund})")
            fallback.append({"von": ids[0], "bis": ids[-1], "n": len(ids), "grund": grund})
            for t in ids:
                solo(t, fb=grund)
        else:
            print(f"  {label}: ok")

    try:
        if n_par == 1:
            for kind, ids in plan:
                aufgabe(kind, ids)
        else:
            print(f"  {len(plan)} Auftraege, {n_par} parallel")
            from concurrent.futures import ThreadPoolExecutor
            with ThreadPoolExecutor(max_workers=n_par) as ex:
                fut = [ex.submit(aufgabe, kind, ids) for kind, ids in plan]
                fehler = None
                for f in fut:
                    try:
                        f.result()
                    except BaseException as e:    # QuotaError u. a.: Rest nicht mehr starten, Fertiges bleibt
                        halt.set()
                        fehler = fehler or e
                if fehler:
                    raise fehler
    except BaseException:
        if plan:
            fs.ende(ok=False)
        raise
    if plan:
        fs.ende(ok=True)
    return n_block


def _weg(p):
    try:
        if p and os.path.exists(p):
            os.remove(p)
    except OSError:
        pass


def gemini_reparieren(lg, ids, units, voice, adir, text_tts, pruefer, befund):
    """Auffaellige Saetze einzeln neu (Solo); besseres Ergebnis ersetzt. -> Anzahl ersetzt."""
    u_by = {u["id"]: u for u in units}
    n = 0
    for t in ids:
        p = os.path.join(adir, f"{t}.wav")
        tmp = p + ".neu.wav"
        if not _synth_retry(_ensure_terminal(text_tts[t]), u_by[t]["style"], tmp, voice, lg, t + " (neu)"):
            continue
        b = dict(pruefer.pruefe(text_tts[t], tmp)) if pruefer else {"grund": None}
        b["grund"] = b.get("grund") or _grund_lokal(wav_info(tmp), text_tts[t], None, {})
        if RANG.get(b["grund"], 3) < RANG.get(befund[t].get("grund"), 3):
            os.replace(tmp, p)
            befund[t] = b
            n += 1
        else:
            _weg(tmp)
    return n


# ============================================================ Regler
def _regler(roh):
    r = json.loads(json.dumps(REGLER_STD))
    for k, v in (roh.get("vertonung_regler") or {}).items():
        if k in REGLER_STD:
            r[k] = dict(r[k], **v) if isinstance(REGLER_STD[k], dict) and isinstance(v, dict) else v
    return r


def regler_anwenden(rg, aend):
    rg = json.loads(json.dumps(rg))
    for k in REGLER_STD:
        v = aend.get(k)
        if v is None:
            continue
        if isinstance(REGLER_STD[k], dict):
            for kk, vv in v.items():
                if vv in (None, "auto"):
                    rg[k].pop(kk, None)
                else:
                    rg[k][kk] = vv
        else:
            rg[k] = None if v == "auto" else v
    return rg


def _regler_gueltig(rg):
    try:
        bl = [int(rg[k]) for k in ("block_min", "block_ideal", "block_max") if rg[k] is not None]
        return (all(v in ("gemini", "chatterbox") for v in rg["engine"].values())
                and 0 <= float(rg["ex"]) <= 1 and 0 <= float(rg["cfg"]) <= 1
                and all(2 <= v <= 40 for v in bl) and bl == sorted(bl)
                and 0 < float(rg["valley_ratio"]) < 1 and 1 <= int(rg["batch"]) <= 32
                and rg["fp16"] in (True, False) and float(rg["budget"]) >= 0
                and 0 <= float(rg["auffaellig_max"]) <= 1
                and 0 < float(rg["dauer_min"]) < float(rg["dauer_max"])
                and 0 <= int(rg["versuche"]) <= 3 and 1 <= int(rg.get("parallel") or 1) <= 16
                and (rg.get("fa") or "modal") in ("modal", "cpu"))
    except Exception:
        return False


# ============================================================ Lauf
def run(werk, wer=None, regler=None, saetze=None, kapitel=None, nur_lang=None, neu=False, probe=None,
        kosten_freigeben=None, trocken=False, neu_schneiden=False, schnitt_hand=None,
        reparieren=False, nachvertonen_ok=False):
    wer = wer or "pipeline"
    g = gate.Gate(werk, STAGE, ruecksprung="500", wer=wer)
    b = bestellung.lesen(werk)
    from pipeline import kette
    if kette.ist_neu(b.roh):                       # nie beide Wege in dieselben Ordner schreiben
        g.pflicht("weg", False, text="Werk laeuft ueber die neue Audio-Produktion (pipeline.s500_produktion, "
                                     "run.py --only 500) – Altstage 500 gesperrt")
        g.entscheide(schreiben=False)
        return g
    rg = _regler(dict(b.roh))
    if regler and any(v is not None for v in regler.values()):
        rg = regler_anwenden(rg, regler)
        if not trocken:
            b = bestellung.feld_setzen(werk, vertonung_regler=rg)
    stufen = _stufen(b)
    g.metrik("audiosprachen", stufen)
    g.metrik("regler", rg)
    ip = config.work_path(werk, "400_regie")
    ok = g.pflicht("eingang", os.path.exists(ip), ruecksprung="400", text="400_regie.json vorhanden")
    ok = g.pflicht("audio", bool(stufen), ruecksprung="095", text="Audio (Hoerbuch/Hoerspiel) bestellt") and ok
    ok = g.pflicht("regler", _regler_gueltig(rg), wert=rg, text="Regler im Bereich") and ok
    for v in ("400", "410"):
        z = status.zustand(werk, v)
        if trocken:
            g.hinweis(f"gate_{v}", z in status.FREI, text=f"Gate {v}: {z}")
        else:
            ok = g.pflicht(f"gate_{v}", z in status.FREI, wert=z, ruecksprung=v, text=f"Gate {v} frei ({z})") and ok
    c = s410.laden(werk)
    frei = s410.freigegeben(c)
    if trocken and c and c.get("schema") == s410.SCHEMA:
        g.hinweis("casting", frei, text="Casting freigegeben" + ("" if frei else " – nein (Probe)"))
    else:
        ok = g.pflicht("casting", frei, ruecksprung="410", text="casting.json (Schema 2) freigegeben") and ok
    if not ok:
        g.entscheide(schreiben=not trocken)
        return g
    with open(ip, encoding="utf-8") as f:
        data = json.load(f)
    alt500 = _json(pfad(werk)) or {}
    if alt500.get("schema") == manifest.SCHEMA:
        alt500 = _json(os.path.join(config.work_dir(werk), "500_vertonung_v1.json")) or {}
    m, erstlauf = _manifest(werk, not trocken)
    saetze, kap = set(saetze or []), set(kapitel or [])

    # ---- Motor Fish (AP Fish-Regie 25.11.2026): eigene Engine s503 (Block-Vertonung mit Wort-Zeitmarken)
    from pipeline import fish_motor
    fish_lg = [lg for lg in sorted(stufen) if any(fish_motor.engine(b.roh, lg, s_) == "fish" for s_ in stufen[lg])]
    if fish_lg:
        rest = [lg for lg in sorted(stufen) if lg not in fish_lg]
        if rest and not (nur_lang and nur_lang in fish_lg):
            g.pflicht("motor", False, wert={"fish": fish_lg, "sonst": rest}, ruecksprung="095",
                      text=f"Motor je Werk einheitlich – fish {fish_lg}, sonst {rest}: gemischte Motoren noch nicht "
                           f"unterstuetzt (book.json audio_motor angleichen oder --lang)")
            g.entscheide(schreiben=not trocken)
            return g
        from pipeline import s503_vertonung_fish as s503
        return s503.run(werk, g, b, rg, c, data, m, wer, saetze=saetze, kapitel=kap, nur_lang=nur_lang, neu=neu,
                        probe=probe, kosten_freigeben=kosten_freigeben, trocken=trocken, sprachen=fish_lg,
                        neu_schneiden=neu_schneiden, schnitt_hand=schnitt_hand,
                        reparieren=reparieren, nachvertonen_ok=nachvertonen_ok)

    # ---- Planung je Sprache
    plan, je_sprache = {}, {}
    for lg in sorted(stufen):
        engine, stufe, fe = engine_waehlen(stufen[lg], (rg["engine"] or {}).get(lg))
        if not g.pflicht(f"engine_{lg}", fe is None, ruecksprung="095", text=f"{lg}: Engine eindeutig"
                         + (f" – {fe}" if fe else f" ({engine}, Stufe {stufe})")):
            continue
        info, fe = stimme(c, lg, stufe, engine)
        if not g.pflicht(f"stimme_{lg}", fe is None, ruecksprung="410",
                         text=f"{lg}: Stimme fuer {engine} nutzbar" + (f" – {fe}" if fe else f" ({info['stimme']})")):
            continue
        if engine == "chatterbox":
            fe = adapter_pruefen(info["adapter"])
            if not g.pflicht(f"adapter_{lg}", fe is None, wert=info["adapter"], ruecksprung="410",
                             text=f"{lg}: LoRA-Adapter " + (fe or f"{(info['adapter'] or {}).get('name') or 'keiner'} "
                                                                 f"verfuegbar + freigegeben")):
                continue
        units, alt = einheiten(data, lg)
        fremd = [u["id"] for u in units if u.get("sprache")]
        if fremd:                                         # 120 "Original behalten"
            g.hinweis(f"fremdsatz_{lg}", engine != "chatterbox", wert=len(fremd),
                      text=f"{lg}: {len(fremd)} Saetze in Originalsprache ({', '.join(fremd[:3])})" +
                           (" – Chatterbox spricht sie mit dem Modell der Spur; anhoeren (520) oder von Hand"
                            if engine == "chatterbox" else " – Gemini mit Stil-Hinweis zur Sprache"))
        lex, n_lex = _lexikon(werk, lg)
        tts = {u["id"]: lex(u["text"]) for u in units}
        soll = {u["id"]: eingang_hash(u, tts[u["id"]], engine, info, rg) for u in units}
        adir = audio_dir(werk, lg)
        # Erstlauf: vorhandene WAVs uebernehmen (Stimme alt = casting, kein Mock)
        uebern, nicht_uebern = 0, None
        if erstlauf and not neu and not any(k.startswith(f"{lg}/") for k in m.eintraege):
            belege = altbeleg(werk, lg, b.roh, alt500)
            vorh = [u for u in units if os.path.exists(os.path.join(adir, f"{u['id']}.wav"))]
            if vorh and uebernahme_ok(belege, engine, info):
                for u in vorh:
                    p = os.path.join(adir, f"{u['id']}.wav")
                    if os.path.getsize(p) > 0 and not mock.ist_datei(p) and not trocken:
                        m.setzen(f"{lg}/{u['id']}", soll[u["id"]], datei=p, engine=engine, stimme=info["stimme"],
                                 q="uebernommen", pruefung=None, versuche=0, pause_ms=u["pause"], dauer=wav_dauer(p))
                        uebern += 1
                    elif trocken and not mock.ist_datei(p):
                        uebern += 1
            elif vorh:
                nicht_uebern = (len(vorh), "; ".join(f"{e} {s_}" + (f" + {a}" if a else "") for e, s_, a in belege)
                                or "unbekannt")
        # Wiederaufnahme nach Abbruch (Lauf-Marke): WAVs juenger als der Start, gleiche Engine/Stimme -> ungeprueft
        mk, wieder = _json(marke_pfad(werk, lg)), 0
        if mk and mk.get("engine") == engine and mk.get("stimme") == info["stimme"] and not neu:
            ids_mk = set(mk.get("ids") or [u["id"] for u in units])
            for u in units:
                k, pf = f"{lg}/{u['id']}", os.path.join(adir, f"{u['id']}.wav")
                if u["id"] in ids_mk and os.path.exists(pf) and os.path.getmtime(pf) >= float(mk["start"]) - 1 \
                        and os.path.getsize(pf) > 0 and not mock.ist_datei(pf) \
                        and (m.braucht_neu(k, soll[u["id"]]) or not m.datei_aktuell(k)):
                    if not trocken:
                        m.setzen(k, soll[u["id"]], datei=pf, engine=engine, stimme=info["stimme"],
                                 modell=info.get("modell"), adapter=info.get("adapter") if engine == "chatterbox" else None,
                                 q="neu", pruefung=UNGEPRUEFT, versuche=0, pause_ms=u["pause"], dauer=wav_dauer(pf))
                    wieder += 1
            if wieder:
                nicht_uebern = None                      # Altbestand-Hinweis entfaellt: WAVs aus abgebrochenem Lauf
                if not trocken:
                    m.speichern()
        offen = []
        for u in units:
            k = f"{lg}/{u['id']}"
            if trocken and wieder and os.path.exists(os.path.join(adir, f"{u['id']}.wav")) \
                    and u["id"] in set((mk or {}).get("ids") or [x["id"] for x in units]):
                continue
            if trocken and uebern and erstlauf and os.path.exists(os.path.join(adir, f"{u['id']}.wav")):
                continue
            mock_alt = (m.get(k) or {}).get("q") == "mock" and not mock.aktiv()
            if neu or u["id"] in saetze or mock_alt or m.braucht_neu(k, soll[u["id"]]) or not m.datei_aktuell(k):
                if kap and u["id"][:4] not in kap and u["id"] not in saetze:
                    continue
                offen.append(u["id"])
        if nur_lang and lg != nur_lang:
            offen = []
        if probe:
            offen = offen[:int(probe)]
        zeichen = sum(len(tts[t]) for t in offen)
        nach = [u["id"] for u in units if u["id"] not in offen and (m.get(f"{lg}/{u['id']}") or {}).get("pruefung")
                == UNGEPRUEFT and m.datei_aktuell(f"{lg}/{u['id']}")]
        plan[lg] = dict(engine=engine, stufe=stufe, info=info, units=units, tts=tts, soll=soll, adir=adir,
                        offen=offen, zeichen=zeichen, usd=kosten(engine, zeichen), alt=alt,
                        uebern=uebern, nicht_uebern=nicht_uebern, n_lex=n_lex, nach=nach, wieder=wieder)
    usd = round(sum(p["usd"] for p in plan.values()), 4)
    n_offen = sum(len(p["offen"]) for p in plan.values())
    g.metrik("kosten_usd", usd)
    g.metrik("offen", {lg: len(p["offen"]) for lg, p in plan.items()})
    if g.fehler():
        g.entscheide(schreiben=not trocken)
        return g

    # ---- Kostenfreigabe / FA-Pruefer vor dem Lauf
    g.metrik("kosten_je_sprache", {lg: {"engine": p["engine"], "saetze": len(p["offen"]), "zeichen": p["zeichen"],
                                        "usd": p["usd"]} for lg, p in plan.items()})
    gesperrt = set()
    n_nach = sum(len(p["nach"]) for p in plan.values())
    if (n_offen or n_nach) and not mock.aktiv() and not trocken:
        kf = kosten_freigeben if isinstance(kosten_freigeben, dict) else (
            {"*": kosten_freigeben} if kosten_freigeben is not None else {})
        im_budget = b.mandant_art == "somnio" and usd <= float(rg["budget"])
        frei_lg = set(plan) if im_budget else _freigabe_je_sprache(kf, plan)
        # Kleinbetrag (CK 22.11.2026): Schaetzung unter config.KOSTEN_KLEINBETRAG_USD (0,01 $) braucht keine Freigabe
        frei_lg |= {lg for lg, p in plan.items() if p["usd"] < float(getattr(config, "KOSTEN_KLEINBETRAG_USD", 0.01))}
        mit_kosten = {lg for lg, p in plan.items() if p["offen"]}
        gesperrt = mit_kosten - frei_lg - {lg for lg, p in plan.items() if p["nach"]}
        txt = (f"Kostenschaetzung {usd:.2f} $ fuer {n_offen} Saetze ("
               + ", ".join(f"{lg} {p['engine']} {len(p['offen'])} S./{p['zeichen']} Z. ~{p['usd']:.2f} $"
                           for lg, p in plan.items() if p["offen"]) + ")")
        for lg in sorted(gesperrt):
            p = plan[lg]
            g.pruefe(f"kosten_{lg}", False, wert=p["usd"], bei_fehler="mensch", ruecksprung="500",
                     text=f"{lg}: Kosten ~{p['usd']:.2f} $ fuer {len(p['offen'])} Saetze ({p['engine']}) nicht freigegeben"
                          + (f" (ueber Budget {float(rg['budget']):.2f} $)" if b.mandant_art == "somnio"
                             else f" – Mandant {b.mandant_art}")
                          + f" – Freigabe im Cockpit (Monitor 500) bzw. --kosten-freigeben {lg}={p['usd']:.2f}")
        if mit_kosten and gesperrt == mit_kosten:
            g.pruefe("kosten", False, wert=usd, bei_fehler="mensch", ruecksprung="500",
                     text=txt + " – Kostenfreigabe je Sprache noetig")
            g.entscheide(schreiben=True)
            return g
        for lg in gesperrt:
            plan[lg]["offen"], plan[lg]["gesperrt"] = [], True
        g.hinweis("kosten", True, wert=usd, text=txt + (" – im Budget" if im_budget else
                  f" – freigegeben: {', '.join(sorted(mit_kosten - gesperrt))}"))
        if not im_budget:
            for lg in sorted(mit_kosten - gesperrt):
                _kosten_protokoll(werk, {"wann": status.jetzt(), "wer": wer, "sprache": lg, "usd": plan[lg]["usd"],
                                         "grenze": float(kf.get(lg, kf.get("*", 0))), "saetze": len(plan[lg]["offen"])})
        if any(p["engine"] == "gemini" and (p["offen"] or p["nach"]) for p in plan.values()):
            try:
                pruefer_g = pruefer_fabrik(MS_GEMINI)
            except Exception as e:
                g.pflicht("fa_pruefer", False, ruecksprung="500",
                          text=f"FA-Satzpruefung nicht verfuegbar ({type(e).__name__}: {str(e)[:80]}) – torch/torchaudio")
                g.entscheide(schreiben=True)
                return g
        else:
            pruefer_g = None
    else:
        pruefer_g = None
        if trocken and n_offen:
            g.hinweis("kosten", False, wert=usd, text=f"Probe: {n_offen} Saetze wuerden vertont, ~{usd:.2f} $")

    # ---- Vertonung + Pruefung je Sprache
    pruef, ausfall = {}, None
    for lg, p in plan.items():
        engine, info, units, tts, adir = p["engine"], p["info"], p["units"], p["tts"], p["adir"]
        befund, neu_ids, fb, n_bl = {}, {}, [], 0
        if p["nach"] and not trocken and ausfall is None:
            print(f"[500] {lg}: {len(p['nach'])} Saetze aus abgebrochenem Lauf nachpruefen (0 $)")
            for t in p["nach"]:
                neu_ids[t] = {"pfad": os.path.join(adir, f"{t}.wav")}
        if (p["offen"] or p["nach"]) and not trocken and ausfall is None:
            usage_log.set_context(werk, STAGE, sprache=lg)
            if p["offen"]:
                print(f"[500] {lg} ({engine}, {info['stimme']}): {len(p['offen'])} Saetze")
                marke_setzen(werk, lg, engine, info["stimme"], p["offen"])
            try:
                if p["offen"] and engine == "gemini":
                    n_bl = gemini_vertonen(werk, lg, units, set(p["offen"]), info["gemini_id"], rg, adir, tts,
                                           neu_ids, fb)
                elif p["offen"]:
                    neu_ids.update(_cb_runde(werk, lg, p["offen"], tts, info, rg, adir, befund))
            except Exception as e:
                ausfall = f"{lg}: {type(e).__name__}: {str(e)[:160]}"
                print(f"[500] Abbruch {ausfall}")
            # sofort verbuchen (ungeprueft): bricht die Pruefung ab, bleibt bezahltes Audio erhalten
            for t, x in neu_ids.items():
                if t in p["nach"] or not os.path.exists(x["pfad"]):
                    continue
                m.setzen(f"{lg}/{t}", p["soll"][t], datei=x["pfad"], engine=engine, stimme=info["stimme"],
                         modell=info.get("modell"), adapter=info.get("adapter") if engine == "chatterbox" else None,
                         dauer=wav_dauer(x["pfad"]), pruefung=UNGEPRUEFT, versuche=0,
                         q="mock" if mock.aktiv() else ("fallback" if x.get("fallback") else "neu"),
                         block=x.get("block", False), pause_ms=next((u["pause"] for u in units if u["id"] == t), None))
            m.speichern()
            if ausfall is None:
                marke_weg(werk, lg)
            for t, x in neu_ids.items():
                befund.setdefault(t, {"grund": None})
            if p["nach"]:
                alt_q = {t: (m.get(f"{lg}/{t}") or {}) for t in p["nach"]}
            # Satzpruefung: FA (Gemini Modal-GPU mit CPU-Rueckfall; Chatterbox aus Modal) + lokal Dauer/leer/Clipping, bis N x neu
            if engine == "gemini" and pruefer_g and not mock.aktiv():
                erg = pruefen_viele(pruefer_g, [(t, tts[t], neu_ids[t]["pfad"]) for t in neu_ids], werk, lg,
                                    rg.get("fa") or "modal")
                for t in neu_ids:
                    befund[t] = erg[t]
            med = _median(units, tts, m, lg, {t: wav_dauer(x["pfad"]) for t, x in neu_ids.items()})
            for t, x in neu_ids.items():
                befund[t]["grund"] = befund[t].get("grund") or _grund_lokal(wav_info(x["pfad"]), tts[t], med, rg)
            versuche = {t: 0 for t in neu_ids}
            for _ in range(int(rg["versuche"])):
                schlecht = [t for t in neu_ids if befund[t].get("grund") and befund[t]["grund"] != "nachklang"]
                if not schlecht or mock.aktiv() or ausfall:
                    break
                for t in schlecht:
                    versuche[t] += 1
                try:
                    if engine == "gemini":
                        gemini_reparieren(lg, schlecht, units, info["gemini_id"], adir, tts, pruefer_g, befund)
                    else:
                        _cb_runde(werk, lg, schlecht, tts, info, rg, adir, befund, ersetzen_wenn_besser=True)
                except Exception as e:
                    print(f"[500] Wiederholung {lg} abgebrochen: {type(e).__name__}")
                    break
                for t in schlecht:
                    befund[t]["grund"] = befund[t].get("grund") if befund[t].get("grund") not in (
                        "leer", "clipping", "dauer") else None
                    befund[t]["grund"] = befund[t]["grund"] or _grund_lokal(
                        wav_info(neu_ids[t]["pfad"]), tts[t], med, rg)
            for t, x in neu_ids.items():
                b_ = befund[t]
                if engine == "gemini" and pruefer_g and b_.get("grund") == "nachklang" and b_.get("letzt"):
                    pruefer_g.kappen(x["pfad"], b_["letzt"] + 0.12)
                    b_["grund"] = None
                k = f"{lg}/{t}"
                inf = wav_info(x["pfad"])
                vor = (alt_q.get(t) or {}) if p["nach"] else {}
                m.setzen(k, p["soll"][t], datei=x["pfad"], engine=engine, stimme=info["stimme"],
                         modell=info.get("modell"), adapter=info.get("adapter") if engine == "chatterbox" else None,
                         dauer=inf["dauer"], pruefung=b_.get("grund"), versuche=versuche.get(t, 0),
                         q="mock" if mock.aktiv() else (vor.get("q") or ("fallback" if x.get("fallback") else "neu")),
                         block=vor.get("block", x.get("block", False)),
                         pause_ms=next((u["pause"] for u in units if u["id"] == t), None))
            m.speichern()
        pruef[lg] = _gate_sprache(g, m, lg, p, fb, n_bl, rg, trocken, probe, kap, nur_lang)
        je_sprache[lg] = {"engine": engine, "stufe": p["stufe"], "stimme": info["stimme"],
                          "gemini_id": info["gemini_id"] if engine == "gemini" else None,
                          "referenz": info["referenz"] if engine == "chatterbox" else None,
                          "adapter": info["adapter"] if engine == "chatterbox" else None,
                          "einheiten": len(units), "vertont": len(neu_ids), "uebernommen": p["uebern"],
                          "fallback_bloecke": len(fb), "bloecke": n_bl, "lexikon": p["n_lex"]}
    if ausfall:
        g.pflicht("lauf", False, ruecksprung="500", text=f"Vertonung abgebrochen – {ausfall}")
    alle = [f"{lg}/{u['id']}" for lg, p in plan.items() for u in p["units"]]
    n_mock = sum(1 for k in alle if (m.get(k) or {}).get("q") == "mock")
    g.mock(n_mock, ruecksprung="500")
    aus_hash = manifest.hash_obj({k: (m.get(k) or {}).get("datei_hash") for k in alle})
    g.metrik("ausgabe_hash", aus_hash)
    g.metrik("je_sprache", je_sprache)
    if not probe:
        g.freigabe(aus_hash, "Audio unveraendert", ausser=("kosten",))
    if not trocken:
        # 05.12.2026: Lauf mit --lang ergaenzt, statt die andere Sprache zu loeschen (510 prueft je_sprache)
        m.meta.update({"je_sprache": dict(m.meta.get("je_sprache") or {}, **je_sprache), "ausgabe_hash": aus_hash, "regler": rg})
        if plan:
            m.speichern()
        manifest.json_atomar(os.path.join(config.work_dir(werk), "500_pruefung.json"), pruef, indent=1)
    g.entscheide(mensch_immer=bool(probe), mensch_grund=f"Probe {probe} Saetze je Sprache – anhoeren "
                 f"(work/500_pruefung.json), dann Volllauf" if probe else None, schreiben=not trocken)
    g.pruef = pruef
    return g


def _median(units, tts, m, lg, neu):
    """Median s/Zeichen der Sprache (Manifest-Dauern + neue WAVs); None bei < 20 Werten."""
    q = []
    for u in units:
        t = tts[u["id"]]
        d = neu.get(u["id"]) if u["id"] in neu else (m.get(f"{lg}/{u['id']}") or {}).get("dauer")
        if len(t) >= 15 and d:
            q.append(d / len(t))
    return statistics.median(q) if len(q) >= 20 else None


def _cb_runde(werk, lg, ids, tts, info, rg, adir, befund, ersetzen_wenn_besser=False):
    """Ein Modal-Lauf fuer ids -> {tid: {pfad}}; befund aus der Modal-Satzpruefung."""
    tag = time.strftime("%Y%m%d%H%M%S")
    _, daten = cb.paket_bauen(werk, lg, [(t, tts[t]) for t in ids], info["stimme"], info["referenz"],
                              (info["adapter"] or {}).get("name"), ex=float(rg["ex"]), cfg=float(rg["cfg"]), tag=tag)
    if mock.aktiv():
        out = {}
        for t in ids:
            p = os.path.join(adir, f"{t}.wav")
            os.makedirs(adir, exist_ok=True)
            mock.wav(p)
            out[t] = {"pfad": p}
        return out
    mess = cb.modal_lauf(werk, lg, batch=int(rg["batch"]), fp16=bool(rg["fp16"]), tag=tag)
    bef = cb.befund(mess)
    if ersetzen_wenn_besser:
        tmp_dir = os.path.join(config.work_dir(werk), "_500", lg, tag + "_ein")
        neu = cb.einsetzen(werk, lg, daten, tmp_dir)
        for t, p in neu.items():
            alt = (befund.get(t) or {}).get("grund")
            g_neu = bef.get(t) or _grund_lokal(wav_info(p), tts[t], None, rg)
            if RANG.get(g_neu, 3) < RANG.get(alt, 3):
                os.replace(p, os.path.join(adir, f"{t}.wav"))
                befund[t] = {"grund": g_neu}
        import shutil
        shutil.rmtree(tmp_dir, ignore_errors=True)
        return {t: {"pfad": os.path.join(adir, f"{t}.wav")} for t in ids}
    neu = cb.einsetzen(werk, lg, daten, adir)
    for t in neu:
        befund[t] = {"grund": bef.get(t)}
    return {t: {"pfad": p} for t, p in neu.items()}


def _gate_sprache(g, m, lg, p, fb, n_bl, rg, trocken, probe, kap, nur_lang):
    units = p["units"]
    fehlt, veraltet, leer, ausf = [], [], [], []
    for u in units:
        k = f"{lg}/{u['id']}"
        e = m.get(k)
        if not e or not m.datei_aktuell(k):
            fehlt.append(u["id"])
        elif e.get("eingang") != p["soll"][u["id"]]:
            veraltet.append(u["id"])
        elif e.get("pruefung") == "leer":
            leer.append(u["id"])
        elif e.get("pruefung"):
            ausf.append(u["id"])
    n = len(units) or 1
    teil = bool(probe or kap or (nur_lang and nur_lang != lg) or trocken or p.get("gesperrt"))
    ent = _json(entscheidungen_pfad(g.book_id), {}) or {}
    angen = [t for t in ausf if (ent.get(f"{lg}/{t}") or {}).get("datei_hash")
             and ent[f"{lg}/{t}"]["datei_hash"] == m.datei_hash(f"{lg}/{t}")]
    ausf = [t for t in ausf if t not in angen]
    if teil:
        g.hinweis(f"abdeckung_{lg}", not fehlt and not veraltet, wert=len(fehlt) + len(veraltet),
                  text=f"{lg}: {len(fehlt) + len(veraltet)} von {len(units)} Saetzen ohne aktuelles Audio "
                       f"({'Kosten nicht freigegeben' if p.get('gesperrt') else 'Probe' if probe else 'Teillauf' if not trocken else 'Probe trocken'})")
    else:
        g.pflicht(f"abdeckung_{lg}", not fehlt, wert=round(1 - len(fehlt) / n, 4), ruecksprung="500",
                  text=f"{lg}: Abdeckung WAV je Audio-Satz {len(units) - len(fehlt)}/{len(units)}"
                       + (f" – fehlt: {', '.join(fehlt[:3])}" if fehlt else ""))
        g.pflicht(f"aktualitaet_{lg}", not veraltet, wert=len(veraltet), ruecksprung="500",
                  text=f"{lg}: Aktualitaet (Sprechtext 400, Stimme casting, Engine/Adapter)"
                       + (f" – veraltet: {', '.join(veraltet[:3])}" if veraltet else ""))
    g.pflicht(f"leer_{lg}", not leer, wert=len(leer), ruecksprung="500",
              text=f"{lg}: leere WAVs = 0" + (f" – {', '.join(leer[:3])}" if leer else ""))
    clip = [t for t in ausf if (m.get(f"{lg}/{t}") or {}).get("pruefung") == "clipping"]
    g.max(f"clipping_{lg}", len(clip), 0, ruecksprung="500")
    g.max(f"auffaellig_{lg}", round(len(ausf) / n, 4), float(rg["auffaellig_max"]), ruecksprung="500")
    if angen:
        g.hinweis(f"angenommen_{lg}", False, wert=len(angen),
                  text=f"{lg}: {len(angen)} auffaellige Saetze angenommen (Vermerk 500_entscheidungen.json)")
    if p["engine"] == "gemini" and n_bl:
        g.hinweis(f"fallback_{lg}", len(fb) / n_bl <= FALLBACK_HINWEIS, wert=len(fb),
                  text=f"{lg}: {len(fb)}/{n_bl} Bloecke im Solo-Fallback")
    if p["uebern"]:
        g.hinweis(f"uebernommen_{lg}", False, wert=p["uebern"],
                  text=f"{lg}: {p['uebern']} WAVs aus Altbestand uebernommen (Stimme gleich, Text ungeprueft, 0 $)")
    if p["nicht_uebern"]:
        g.hinweis(f"altbestand_{lg}", False, wert=p["nicht_uebern"][0],
                  text=f"{lg}: {p['nicht_uebern'][0]} Alt-WAVs nicht uebernommen (Altbestand: {p['nicht_uebern'][1]} "
                       f"≠ {p['engine']} {p['info']['stimme']}" + (f" + {(p['info']['adapter'] or {}).get('name')}"
                       if p["engine"] == "chatterbox" and p["info"]["adapter"] else "") + ")")
    if p["alt"]:
        g.hinweis(f"sprechtext_{lg}", False, wert=p["alt"], text=f"{lg}: {p['alt']} Knoten ohne Sprechtext 400 "
                  f"(Altfassung) – Sprechtext-Regeln hier angewandt")
    u_by = {u["id"]: u for u in units}

    def zeile(t):
        e = m.get(f"{lg}/{t}") or {}
        return {"id": t, "text": u_by[t]["text"][:300], "grund": e.get("pruefung"), "datei": e.get("datei"),
                "dauer": e.get("dauer"), "versuche": e.get("versuche")}
    return {"engine": p["engine"], "stimme": p["info"]["stimme"], "auffaellig": [zeile(t) for t in ausf],
            "angenommen": [dict(zeile(t), wer=ent[f"{lg}/{t}"].get("wer"), wann=ent[f"{lg}/{t}"].get("wann"),
                                grund_annahme=ent[f"{lg}/{t}"].get("grund")) for t in angen],
            "leer": [zeile(t) for t in leer], "fehlt": fehlt[:200], "veraltet": veraltet[:200],
            "probe": [zeile(t) for t in p["offen"]] if probe else [], "fallback_bloecke": fb}


def fish_weg_setzen(werk, angaben, wer, trocken=False):
    """--fish-weg [LG=]api|modal|auto -> book.json fish_weg (Text oder {lg: weg}); 'auto' fuer alle = Feld entfernen."""
    from pipeline import bestellung, fish_motor
    alt = bestellung.lesen(werk).roh.get("fish_weg")
    neu = dict(alt) if isinstance(alt, dict) else ({"*": alt} if alt in fish_motor.WEGE else {})
    for x in angaben:
        k, v = x.split("=", 1) if "=" in x else ("*", x)
        if v not in fish_motor.WEGE:
            raise ValueError(f"--fish-weg {x}: erlaubt {fish_motor.WEGE}")
        if k == "*":
            neu = {}
        neu[k] = v
    neu = {k: v for k, v in neu.items() if v != "auto" or k != "*"}
    wert = neu.get("*") if list(neu) == ["*"] else (neu or None)
    if trocken:
        print(f"[500] fish_weg (trocken): {wert}")
        return wert
    bestellung.feld_setzen(werk, fish_weg=wert)
    print(f"[500] fish_weg = {wert} (wer {wer})")
    return wert


def main(argv=None):
    ap = argparse.ArgumentParser(description="Stage 500 Vertonung")
    ap.add_argument("werk")
    ap.add_argument("--wer")
    ap.add_argument("--engine", action="append", metavar="LG=gemini|chatterbox|auto")
    for k in ("ex", "cfg", "valley-ratio", "budget", "auffaellig-max", "dauer-min", "dauer-max"):
        ap.add_argument(f"--{k}", type=float)
    for k in ("block-min", "block-ideal", "block-max", "batch", "versuche", "probe", "parallel"):
        ap.add_argument(f"--{k}", type=int)
    ap.add_argument("--fp16", choices=("an", "aus"))
    ap.add_argument("--fa", choices=("modal", "cpu"), help="Satzpruefung Gemini: Modal-GPU (Standard) oder CPU")
    ap.add_argument("--satz", action="append")
    ap.add_argument("--kapitel")
    ap.add_argument("--lang")
    ap.add_argument("--neu", action="store_true")
    ap.add_argument("--schnitt-hand", metavar="DATEI",
                    help="Schnitt-Monitor: JSON {lg, block, grenzen} - Kanten eines Fish-Blocks von Hand, Block neu schneiden")
    ap.add_argument("--neu-schneiden", action="store_true",
                    help="Fish: vorhandene Bloecke mit gespeicherten Whisper-Woertern neu schneiden (ohne Neuvertonung)")
    ap.add_argument("--abschnitte-reparieren", action="store_true",
                    help="Fish: nur nachvertonte Saetze mit falschen Abschnitten neu schneiden (mit --satz: Auswahl); 0 $")
    ap.add_argument("--nachvertonen", action="store_true",
                    help="mit --abschnitte-reparieren: Saetze mit unvollstaendiger Aufnahme neu sprechen lassen (Fish, kostet)")
    ap.add_argument("--kosten-freigeben", action="append", metavar="[LG=]USD")
    ap.add_argument("--annehmen", action="append", metavar="ID")
    ap.add_argument("--grund")
    ap.add_argument("--trocken", action="store_true")
    ap.add_argument("--fish-weg", action="append", metavar="[LG=]api|modal|auto",
                    help="Motor fish: Weg je Sprache in book.json fish_weg setzen (manuelle Uebersteuerung)")
    a = ap.parse_args(argv)
    wer = a.wer or "pipeline"

    def paare(liste, zahl=False):
        if not liste:
            return None
        out = {}
        for x in liste:
            k, v = x.split("=", 1) if "=" in x else ("*", x)
            out[k] = v if v == "auto" or not zahl else float(v)
        return out
    regler = {"engine": paare(a.engine), "ex": a.ex, "cfg": a.cfg,
              "block_min": a.block_min, "block_ideal": a.block_ideal, "block_max": a.block_max,
              "valley_ratio": a.valley_ratio, "batch": a.batch, "fp16": {"an": True, "aus": False}.get(a.fp16),
              "budget": a.budget, "auffaellig_max": a.auffaellig_max, "dauer_min": a.dauer_min,
              "dauer_max": a.dauer_max, "versuche": a.versuche, "parallel": a.parallel,
              "fa": a.fa}
    kf = None
    if a.kosten_freigeben:
        kf = {}
        for x in a.kosten_freigeben:
            k, v = x.split("=", 1) if "=" in x else ("*", x)
            kf[k] = float(v)
    try:
        if (kf or a.annehmen or a.fish_weg or any(v is not None for v in regler.values())) and not a.trocken:
            from pipeline import s080_mandant
            s080_mandant.darf(a.werk, "entscheiden", wer)
        if a.fish_weg:
            fish_weg_setzen(a.werk, a.fish_weg, wer, trocken=a.trocken)
        if a.annehmen:
            if not a.lang:
                raise ValueError("--annehmen braucht --lang")
            if a.trocken:
                raise ValueError("--annehmen nicht mit --trocken")
            annehmen(a.werk, a.lang, a.annehmen, wer, a.grund)
        g = run(a.werk, wer, regler=regler, saetze=a.satz, kapitel=a.kapitel.split(",") if a.kapitel else None,
                nur_lang=a.lang if not a.annehmen or a.satz or a.neu else None, neu=a.neu, probe=a.probe,
                kosten_freigeben=kf, trocken=a.trocken, neu_schneiden=a.neu_schneiden,
                reparieren=a.abschnitte_reparieren, nachvertonen_ok=a.nachvertonen,
                schnitt_hand=json.load(open(a.schnitt_hand, encoding="utf-8")) if a.schnitt_hand else None)
    except gate.GateHalt as e:
        print(e)
        return e.exit_code
    except (ValueError, PermissionError, RuntimeError) as e:
        print(f"[500] Fehler: {e}")
        return 1
    print(g.bericht())
    return gate.EXIT[g.ergebnis["ergebnis"]]


if __name__ == "__main__":
    sys.exit(main())
