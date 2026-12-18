"""STAGE 550 — Klangteppich (Ambient-Spur unter den Szenen, BETA, 30.11.2026; Zusatzoption sound_carpet aus 095)
Funktion:     Optionale eigene Spur mit Ambient-Klang je Szene (Hoerbuch und Hoerspiel). Die Sprachspur bleibt unberuehrt.
Wirkungsweise: 1) Szenen (Text, billig): Kapitel = harte Grenze (Drama: Akt); je Kapitel ein LLM-Aufruf (caster) teilt die
                 Knoten in Szenen (Ortswechsel/Zeitsprung) -> work/550_szenen.json {szenen: [id, kapitel, von_knoten,
                 bis_knoten, ort, tageszeit, stimmung, prompt, seed, clip, an, ...], zeiten: {lg: {id: [start, ende]}}}.
              2) Zeiten: aus den Satzdauern der Endfassung + Pausen (400) je Kapitel (gleiche Zeitbasis wie 650).
                 Endfassung ueber pipeline/endfassung.py: Altkette 520, audio_produktion "neu" 500_produktion_<lg> (17.12.2026).
                 Aendert sich die Endfassung, werden nur Zeiten und Mix neu gebaut; Clips bleiben (Clip-Hash).
              3) Prompt je Szene (EN, ohne Figurennamen/Handlung) + fester Seed -> 60-s-Clip (fal.ai, Endpunkt in config.TEPPICH),
                 work/550_clips/<hash>.wav; Kosten vorab, Freigabe mit --freigabe.
              4) Mix je Kapitel: Clip per Crossfade auf Szenenlaenge loopen, Ein-/Ausblendung an den Szenengrenzen,
                 Ducking unter der Sprache, Pegel-Regler -> fassungen/<lg>/teppich/<spur>/550_teppich_<kapitel>.wav.
Eingang:      Gate 520 frei (neu: Gate 500 je <lg>:<spur>), work/400_regie.json, Endfassung (520_pruefung_<lg> bzw.
              500_produktion_<lg>), bestellte Zusatzoption sound_carpet.
Ausgabe:      work/550_szenen.json, work/550_clips/, work/550_teppich_<lg>.json (Kapitel: datei, dauer, hash, szenen), WAVs.
Gate:         jeder Knoten in genau einer Szene (Stopp), Clip je aktiver Szene (Stopp), Mix-Laenge = Sprachspur (Stopp),
              keine Clipping-Spitzen (Stopp), 520 bzw. 500 frei, Mock im Live-Lauf Stopp; Mensch: Szenenschnitt + Prompts + Hoerprobe,
              Freigabe gilt bei gleichem ausgabe_hash.
Kosten:       usage_log Stage 550 (Stueckpreis je Clip); LLM caster je Kapitel (nur bei geaendertem Eingang).
Regler:       work/550_entscheidungen.json: pegel_db, ducking_db, szene an/aus, Prompt je Szene (manuell), Variante.
Aufruf:       python -m pipeline.s550_klangteppich <werk> [--kosten] [--freigabe] [--szene ID=aus|an] [--prompt ID=TEXT]
                [--neu-clip ID] [--pegel DB] [--ducking DB] [--sprache LG] [--trocken] [--wer CK]
Exit: 0 auto, 2 Stopp, 3 Mensch, 1 Fehler.   Standard aus; ohne bestellten Teppich aendert die Stage nichts.
"""
import argparse
import json
import math
import os
import re
import shutil
import subprocess
import sys
import wave

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from config import config
from pipeline import api_layer, bestellung, endfassung, gate, manifest, mock, status

STAGE = "550"
VERSION = 1
SR = 44100                  # Teppich stereo 44,1 kHz; Zeitbasis (Sekunden) = Sprachspur
PEAK_MAX_DB = -1.0
LAENGE_TOL = 0.05
ANHEBEN_MAX_DB = 24.0       # App-Clip hoechstens so weit anheben (fast stumme Clips nicht zu Rauschen aufblasen)
CLIP_RMS_DB = -23.0         # Clip wird vor dem Pegelregler auf diesen RMS normiert
PROMPT_ENDE = "Steady, loopable. No music, no melody, no drums, no intelligible speech."
# CK 17.12.2026 (Amok): Geraeusch-Elemente mit Musik, Stimme oder Handlung fallen aus dem Prompt (nur Atmosphaere)
STOPP_GERAEUSCH = re.compile(
    r"\b(music\w*|melod\w*|songs?|sing|sings|singing|singers?|sung|choir\w*|chant\w*|band|orchestra\w*|piano\w*|organ|violins?|guitars?|"
    r"fiddles?|drums?|drumming|voices?|vocal\w*|speech|speaking|talk\w*|chatter\w*|whisper\w*|laugh\w*|giggl\w*|"
    r"sob|sobs|sobbing|cry|cries|crying|weep\w*|wail\w*|scream\w*|shout\w*|yell\w*|breath\w*|swallow\w*|cough\w*|"
    r"gasp\w*|groan\w*|moan\w*|slam\w*|gunshots?|shots?|explosions?|knock\w*|toppl\w*|fumbl\w*|grip\w*|flung|"
    r"approaching)\b", re.I)


# ------------------------------------------------------------------ Ablage
def _json(p, leer=None):
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return leer


def pfad_szenen(werk):
    return config.work_path(werk, "550_szenen")


def pfad_entsch(werk):
    return config.work_path(werk, "550_entscheidungen")


def pfad_manifest(werk, lg):
    return config.work_path(werk, f"550_teppich_{lg}")


def clip_dir(werk):
    d = os.path.join(config.work_dir(werk), "550_clips")
    os.makedirs(d, exist_ok=True)
    return d


def ausgabe_dir(werk, lg, spur):
    return os.path.join(config.book_dir(werk), "fassungen", lg, "teppich", spur)


def entscheidungen(werk):
    return _json(pfad_entsch(werk), {}) or {}


def entscheidung_setzen(werk, wer, **kw):
    d = entscheidungen(werk)
    d.setdefault("protokoll", [])
    for k, v in kw.items():
        if v is None:
            d.pop(k, None)
        else:
            d[k] = v
    d["protokoll"].append({"wer": wer, "wann": manifest.jetzt(), **kw})
    manifest.json_atomar(pfad_entsch(werk), d, indent=2)
    return d


def regler(werk):
    t, e = config.TEPPICH, entscheidungen(werk)
    return {"pegel_db": float(e.get("pegel_db", t["pegel_db"])), "ducking_db": float(e.get("ducking_db", t["ducking_db"])),
            "crossfade_s": float(t["crossfade_s"]), "blende_s": float(t["blende_s"])}


# ------------------------------------------------------------------ Bestellung
def teppich_spuren(b):
    """{lg: [spur, ...]} fuer Sprachen mit bestelltem Zusatz sound_carpet. Je Spur (hoerbuch/hoerspiel) eigener Mix,
    weil Dauern und Pausen der Spuren verschieden sind; Szenenschnitt und Clips sind gemeinsam (nur einmal Kosten)."""
    out = {}
    for p in b.produkte:
        if "sound_carpet" in p["zusatz"] and p["inhalt"] in ("hoerbuch", "hoerspiel"):
            sp = out.setdefault(p["sprache"], [])
            if p["inhalt"] not in sp:
                sp.append(p["inhalt"])
    # CK 30.11.2026: Wer ein Hoerspiel bestellt, bekommt den Teppich nur dort; die Erzaehlerspur (Hoerbuch) bleibt ohne Teppich
    return {lg: (["hoerspiel"] if "hoerspiel" in sp else sorted(sp)) for lg, sp in out.items()}


def teppich_sprachen(b):
    """{lg: erste Spur} (Kurzform fuer Abnehmer, die nur die Sprachen brauchen)."""
    return {lg: sp[0] for lg, sp in teppich_spuren(b).items()}


# ------------------------------------------------------------------ Zeiten (aus Endfassung 520/500 + 400)
def _wav_dauer(p):
    with wave.open(p, "rb") as w:
        return w.getnframes() / float(w.getframerate())


def kapitel_zeitachse(werk, lg, spur, d400=None, b=None):
    """-> (OrderedDict kapitel -> [(tid, start_s, ende_s)], fehlende_ids, mock_ids). Zeitbasis wie 650 (ohne Kopf/Schluss).
    Endfassung ueber die Weiche (endfassung.py): 520_pruefung_<lg> oder bei audio_produktion "neu" 500_produktion_<lg>."""
    from pipeline import s500_vertonung_gemini as s500
    d400 = d400 or _json(config.work_path(werk, "400_regie"), {}) or {}
    units, _ = s500.einheiten(d400, lg)
    b = b or bestellung.lesen(werk)
    m5 = endfassung.manifest_end(werk, b, lg)
    kap, fehlt, mocks = {}, [], []
    for u in units:
        if u["typ"] == "ansage":
            continue
        e, p = None, None
        for sp in (spur, "hoerbuch"):
            k = f"{sp}/{u['id']}"
            e = (m5.get(k) if m5 else None) or {}
            if e and m5.datei_aktuell(k):
                p = m5._abs(e["datei"])
                break
        if not p or not os.path.exists(p):
            fehlt.append(u["id"])
            continue
        if mock.ist_datei(p):
            mocks.append(u["id"])
        kap.setdefault(str(u["id"]).split("_")[0], []).append((u["id"], _wav_dauer(p), u.get("pause")))
    out = {}
    for k, teile in kap.items():
        pos, lst = 0.0, []
        for i, (tid, d, pause) in enumerate(teile):
            lst.append((tid, round(pos, 3), round(pos + d, 3)))
            pos += d
            if i < len(teile) - 1 and pause:
                pos += int(pause) / 1000.0
        out[k] = lst
    return out, fehlt, mocks


# ------------------------------------------------------------------ Szenen bilden
SZENEN_PROMPT = """You split ONE chapter of a literary work into SCENES for a background-ambience track.
A new scene starts only at a clear change of PLACE or a clear jump in TIME (day/night, next morning). Dialogue changes
inside one place are NOT scene changes. Prefer few, long scenes (a chapter is often one scene). Never create scenes shorter
than about 8 sentences unless the chapter itself is shorter.
{drama}Sentences are numbered. Return ONLY JSON: {{"scenes": [{{"from": <first number>, "to": <last number>,
"place_en": "<short English place, e.g. 'morning-room in a London flat'>", "daytime_en": "<morning|noon|afternoon|evening|night|unknown>",
"mood_en": "<one or two words>", "sounds_en": "<comma list of 3-6 ambient sound elements typical for this place and time,
NO music, NO speech, NO character names, NO plot>"}}]}}
Scenes must cover all numbers from 1 to {n} in order without gaps or overlaps.

SENTENCES:
{saetze}
"""


def _llm_szenen(prompt):
    return api_layer.call_model("caster", prompt, temperature=0.2, max_tokens=4000)


LLM = _llm_szenen          # in Tests ersetzbar


def _fallback_szene(n):
    return [{"from": 1, "to": n, "place_en": "unspecified place", "daytime_en": "unknown", "mood_en": "calm",
             "sounds_en": "soft room tone, faint distant ambience"}]


def _pruefen(sz, n):
    """Lueckenlos 1..n? -> bereinigte Liste oder None."""
    try:
        sz = sorted(({**s, "from": int(s["from"]), "to": int(s["to"])} for s in sz), key=lambda s: s["from"])
    except (KeyError, TypeError, ValueError):
        return None
    if not sz:
        return None
    pos, out = 1, []
    for s in sz:                       # Luecken/Ueberlappungen deterministisch schliessen (Vorgaenger wird gedehnt)
        if s["from"] > pos and out:
            out[-1]["to"] = s["from"] - 1
        s = {**s, "from": pos if not out else out[-1]["to"] + 1}
        if s["to"] < s["from"]:
            continue
        out.append(s)
        pos = s["to"] + 1
    if not out:
        return None
    out[-1]["to"] = n
    return out


def szenen_fuer_kapitel(werk, kid, knoten, texte, drama, cache):
    """knoten [tid], texte {tid: str} -> Liste Szenen-Rohdaten; Antwort je Kapitel im Cache (Hash des Eingangs)."""
    n = len(knoten)
    zeilen = "\n".join(f"{i + 1}. {str(texte.get(t, ''))[:160]}" for i, t in enumerate(knoten))
    ein = manifest.hash_obj({"v": VERSION, "k": knoten, "z": zeilen, "d": drama})
    if cache.get(kid, {}).get("eingang") == ein:
        return cache[kid]["szenen"]
    if mock.aktiv() or n < 12:
        sz = _fallback_szene(n)
    else:
        drama_txt = ("This is a PLAY: the chapter is an act; stage directions name the place. " if drama else "")
        try:
            roh = LLM(SZENEN_PROMPT.format(drama=drama_txt, n=n, saetze=zeilen))
            sz = _pruefen((api_layer.parse_json(roh) or {}).get("scenes") or [], n) or _fallback_szene(n)
        except Exception:
            sz = _fallback_szene(n)
    cache[kid] = {"eingang": ein, "szenen": sz}
    return sz


def geraeusche_filtern(txt):
    """'a, b, c' -> (behalten 'a, c', gestrichen ['b']) nach STOPP_GERAEUSCH."""
    teile = [t.strip() for t in str(txt or "").strip().rstrip(".").split(",") if t.strip()]
    return ", ".join(t for t in teile if not STOPP_GERAEUSCH.search(t)), [t for t in teile if STOPP_GERAEUSCH.search(t)]


def prompt_bauen(s):
    ort = (s.get("ort") or "unspecified place").strip().rstrip(".")
    zeit = (s.get("tageszeit") or "").strip()
    zeit = "" if zeit in ("", "unknown") else f", {zeit}"
    el, _ = geraeusche_filtern(s.get("geraeusche"))
    return f"{ort[:1].upper() + ort[1:]}{zeit}. Ambient sounds: {el}. {PROMPT_ENDE}" if el else \
        f"{ort[:1].upper() + ort[1:]}{zeit}. {PROMPT_ENDE}"


def seed_fuer(werk, sid):
    return int(manifest.hash_obj([werk, sid])[:8], 16) % 2147483647


def clip_hash(s):
    t = config.TEPPICH
    return manifest.hash_obj({"v": VERSION, "p": s["prompt"], "n": t["negativ"], "s": s["seed"], "sek": t["sekunden"],
                              "ep": t["endpunkt"]})[:16]


def kurze_anhaengen(roh, achse, min_s):
    """Szenen (from/to 1-basiert) kuerzer als min_s Sekunden an die Vorgaengerszene haengen (erste Szene des Kapitels:
    an die Nachfolgerin). Laenge aus der Zeitachse der ersten Teppich-Sprache. -> neue Liste."""
    out = [dict(r) for r in roh]
    def dauer(r):
        return achse[r["to"] - 1][2] - achse[r["from"] - 1][1]
    while len(out) > 1:
        i = next((i for i, r in enumerate(out) if dauer(r) < min_s), None)
        if i is None:
            break
        if i == 0:
            out[1] = {**out[1], "from": out[0]["from"]}
        else:
            out[i - 1] = {**out[i - 1], "to": out[i]["to"]}
        del out[i]
    return out


def szenen_bilden(werk, lg0, zeitachse, d400, drama):
    """Szenenliste (sprachunabhaengig) aus Knoten der ersten Audiosprache; bestehende Szenen behalten Prompt/Seed/an."""
    alt = _json(pfad_szenen(werk), {}) or {}
    cache = dict(alt.get("llm") or {})
    ents = entscheidungen(werk)
    content = d400.get("content") or {}
    alte = {(s["kapitel"], s["von_knoten"], s["bis_knoten"]): s for s in alt.get("szenen") or []}
    aus = []
    for kid, achse in zeitachse.items():
        knoten = [t for t, _, _ in achse]
        texte = {t: (content.get(t) or {}).get(lg0, "") for t in knoten}
        roh = szenen_fuer_kapitel(werk, kid, knoten, texte, drama, cache)
        roh = kurze_anhaengen(roh, achse, float(config.TEPPICH.get("min_szene_s") or 0))
        for i, r in enumerate(roh, 1):
            von, bis = knoten[r["from"] - 1], knoten[r["to"] - 1]
            sid = f"{kid}_s{i:02d}"
            s = {"id": sid, "kapitel": kid, "von_knoten": von, "bis_knoten": bis, "ort": r.get("place_en", ""),
                 "tageszeit": r.get("daytime_en", ""), "stimmung": r.get("mood_en", ""), "geraeusche": r.get("sounds_en", "")}
            a = alte.get((kid, von, bis)) or {}
            s["prompt"] = (ents.get("prompts") or {}).get(sid) or a.get("prompt_manuell") or prompt_bauen(s)
            if (ents.get("prompts") or {}).get(sid):
                s["prompt_manuell"] = s["prompt"]
            gestr = geraeusche_filtern(s["geraeusche"])[1]
            if gestr:
                s["geraeusche_gestrichen"] = gestr
            s["seed"] = a.get("seed") or seed_fuer(werk, sid)
            s["an"] = bool((ents.get("szenen_an") or {}).get(sid, a.get("an", True)))
            s["clip"] = clip_hash(s) + ".wav"
            aus.append(s)
    return {"version": VERSION, "werk": werk, "szenen": aus, "llm": cache}


def zeiten_je_szene(szenen, zeitachse):
    z = {}
    for s in szenen:
        achse = {t: (a, b) for t, a, b in zeitachse.get(s["kapitel"], [])}
        a, b = achse[s["von_knoten"]][0], achse[s["bis_knoten"]][1]
        z[s["id"]] = {"start_s": a, "ende_s": b, "dauer_s": round(b - a, 3)}
    return z


# ------------------------------------------------------------------ Clip erzeugen (fal.ai)
def _fal_key():
    name = config.TEPPICH["key_env"]
    k = (os.environ.get(name) or "").strip()
    if not k:
        env = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".env")
        try:
            for zeile in open(env, encoding="utf-8"):
                if zeile.strip().startswith(name + "="):
                    k = zeile.split("=", 1)[1].strip().strip("\"'")
        except OSError:
            pass
    if not k:
        raise RuntimeError(f"fal.ai-Key fehlt ({name} in .env)")
    return k


def _clip_fal(s, ziel):
    import requests
    t = config.TEPPICH
    body = {"prompt": s["prompt"], "negative_prompt": t["negativ"], "duration": t["sekunden"], "seed": s["seed"],
            "output_format": "wav"}
    r = requests.post(f"https://fal.run/{t['endpunkt']}", headers={"Authorization": f"Key {_fal_key()}"}, json=body, timeout=170)
    r.raise_for_status()
    url = r.json()["audio"]["url"]
    data = requests.get(url, timeout=120).content
    tmp = ziel + ".tmp"
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, ziel)


def _clip_mock(s, ziel):
    mock.wav(ziel, frames=int(config.TEPPICH["sekunden"] * 24000), rate=24000)


ERZEUGER = None            # in Tests ersetzbar: f(szene, ziel)


def clip_erzeugen(werk, s):
    ziel = os.path.join(clip_dir(werk), s["clip"])
    (ERZEUGER or (_clip_mock if mock.aktiv() else _clip_fal))(s, ziel)
    try:
        from pipeline import usage_log
        usage_log.log_stueck("fal-stable-audio-3-small-sfx", 1, book_id=werk, stage=STAGE, extra={"szene": s["id"]})
    except Exception:
        pass
    return ziel


def kosten(werk, szenen):
    fehlend = [s for s in szenen if s["an"] and not os.path.exists(os.path.join(clip_dir(werk), s["clip"]))]
    return fehlend, round(len(fehlend) * float(config.TEPPICH["usd_je_clip"]), 4)


# ------------------------------------------------------------------ Mix
def _dekodieren(p):
    if not shutil.which("ffmpeg"):
        raise RuntimeError("ffmpeg fehlt")
    r = subprocess.run(["ffmpeg", "-v", "error", "-i", p, "-f", "f32le", "-ac", "2", "-ar", str(SR), "-"],
                       capture_output=True)
    if r.returncode:
        raise RuntimeError("Clip nicht lesbar: " + (r.stderr or b"").decode("utf-8", "replace")[:200])
    return np.frombuffer(r.stdout, np.float32).reshape(-1, 2).copy()


def clip_rms_db(p):
    x = _dekodieren(p)
    rms = float(np.sqrt(np.mean(x ** 2))) if len(x) else 0.0
    return -120.0 if rms <= 1e-9 else 20 * math.log10(rms)


def _lade_clip(p):
    """Beliebiges Audio -> float32 stereo SR (ffmpeg), auf RMS CLIP_RMS_DB normiert."""
    x = _dekodieren(p)
    rms = float(np.sqrt(np.mean(x ** 2))) if len(x) else 0.0
    if rms > 1e-6:
        x *= 10 ** (CLIP_RMS_DB / 20) / rms
    return x


def loopen(x, n, xf_s):
    """x (N,2) per Crossfade (cos^2, energieerhaltend) auf n Samples verlaengern."""
    if len(x) >= n and len(x) > 0:
        return x[:n].copy()
    xf = int(min(xf_s * SR, len(x) // 2))
    if xf < 16:                                   # Clip zu kurz fuer Crossfade
        return np.resize(x, (n, 2)).astype(np.float32)
    w = np.linspace(0, math.pi / 2, xf, dtype=np.float32)
    aus_, ein_ = np.cos(w)[:, None] ** 1, np.sin(w)[:, None] ** 1
    y = x.copy()
    while len(y) < n:
        y = np.concatenate([y[:-xf], y[-xf:] * aus_ + x[:xf] * ein_, x[xf:]])
    return y[:n]


def szene_signal(clips, n, rg):
    y = loopen(clips[0] if len(clips) == 1 else np.concatenate(clips), n, rg["crossfade_s"])
    b = int(min(rg["blende_s"] * SR, n // 2))
    if b > 1:
        y[:b] *= np.linspace(0, 1, b, dtype=np.float32)[:, None]
        y[n - b:] *= np.linspace(1, 0, b, dtype=np.float32)[:, None]
    return y


def ducking_kurve(n, sprache, rg):
    """Gain (n,) 1 .. 10^(ducking/20); Sprache = Satzintervalle [start,ende] s, weich (Attack 0,15 s / Release 0,6 s)."""
    soll = np.ones(n, np.float32)
    g = 10 ** (rg["ducking_db"] / 20)
    for a, b in sprache:
        soll[max(0, int(a * SR)):min(n, int(b * SR))] = g
    blk = SR // 1000                                  # Glaetten blockweise (1 ms)
    ziel = soll[::blk]
    ka, kr = 1 - math.exp(-blk / (0.15 * SR)), 1 - math.exp(-blk / (0.6 * SR))
    gl, s = np.empty(len(ziel), np.float32), 1.0
    for i, z in enumerate(ziel):
        s += (ka if z < s else kr) * (z - s)
        gl[i] = s
    out = np.repeat(gl, blk)[:n]
    if len(out) < n:
        out = np.concatenate([out, np.full(n - len(out), out[-1] if len(out) else 1.0, np.float32)])
    return out


def kapitel_mix(werk, achse, szenen, zeiten, rg):
    """achse [(tid, a, b)], szenen (aktive des Kapitels) -> (float32 (n,2), dauer_s)."""
    dauer = achse[-1][2] if achse else 0.0
    n = int(round(dauer * SR))
    y = np.zeros((n, 2), np.float32)
    cache = {}
    for s in szenen:
        z = zeiten[s["id"]]
        a, b = int(round(z["start_s"] * SR)), min(n, int(round(z["ende_s"] * SR)))
        if b <= a:
            continue
        p = os.path.join(clip_dir(werk), s["clip"])
        if p not in cache:
            cache[p] = _lade_clip(p)
        y[a:b] += szene_signal([cache[p]], b - a, rg)
    y *= 10 ** (rg["pegel_db"] / 20)
    y *= ducking_kurve(n, [(a, b) for _, a, b in achse], rg)[:, None]
    return y, dauer


def wav_schreiben(p, y):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + ".tmp"
    with wave.open(tmp, "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes((np.clip(y, -1, 1) * 32767).astype("<i2").tobytes())
    os.replace(tmp, p)


def spitze_db(y):
    m = float(np.max(np.abs(y))) if len(y) else 0.0
    return -120.0 if m <= 1e-9 else round(20 * math.log10(m), 2)


# ------------------------------------------------------------------ Abnehmer (650 mischt ein, 710 liefert als eigene Spur)
def teppich_fuer(werk, lg, b=None, spur=None):
    """{kapitel: {"pfad", "datei_hash", "dauer"}} der Spur (Standard hoerbuch) wenn Teppich bestellt UND Gate 550 frei; sonst {}."""
    b = b or bestellung.lesen(werk)
    sp = teppich_spuren(b).get(lg) or []
    spur = spur or "hoerbuch"          # 650 (Hoerbuch) fragt immer die Hoerbuch-Spur; bei Hoerspiel gibt es dort keinen Teppich
    if spur not in sp or status.zustand(werk, "550", scope=lg) != "frei":
        return {}
    mf = ((_json(pfad_manifest(werk, lg), {}) or {}).get("spuren") or {}).get(spur) or {}
    out = {}
    for kid, e in (mf.get("kapitel") or {}).items():
        p = os.path.join(config.book_dir(werk), e["datei"])
        if os.path.exists(p) and manifest.hash_datei(p) == e.get("datei_hash"):
            out[kid] = {"pfad": p, "datei_hash": e["datei_hash"], "dauer": e["dauer"]}
    return out


def app_daten(werk, lg, b=None):
    """Fuer 710/App: aktive Szenen mit vorhandenem Clip + Regler, wenn Teppich bestellt und Gate 550 frei; sonst None."""
    b = b or bestellung.lesen(werk)
    if lg not in teppich_sprachen(b) or status.zustand(werk, "550", scope=lg) != "frei":
        return None
    doc = _json(pfad_szenen(werk), {}) or {}
    sz = [dict(s) for s in doc.get("szenen") or [] if s.get("an") and os.path.exists(os.path.join(clip_dir(werk), s["clip"]))]
    rg = regler(werk)
    for s in sz:      # App: Wiedergabepegel je Clip, Ziel wie im Mix unter Sprache (Ducking). Die App kann nur daempfen:
        # fehlt einem leisen Clip Pegel, hebt 710 die MP3 um anheben_db an (18.12.2026)
        rms = clip_rms_db(os.path.join(clip_dir(werk), s["clip"]))
        g = round(CLIP_RMS_DB + rg["pegel_db"] + rg["ducking_db"] - rms, 1)
        s["gain_db"], s["anheben_db"] = min(0.0, g), min(ANHEBEN_MAX_DB, max(0.0, g))
    return {"szenen": sz, "regler": rg} if sz else None


def szene_von(szenen, tid):
    """Szenen-ID zu einem Knoten (Kapitelpraefix + Zero-Padding -> Stringvergleich genuegt) oder None."""
    kk = str(tid).split("_")[0]
    for s in szenen:
        if s["kapitel"] == kk and s["von_knoten"] <= tid <= s["bis_knoten"]:
            return s["id"]
    return None


def mono_fuer_mix(pfad, sr):
    """Teppich-WAV -> float32 mono mit Abtastrate sr (ffmpeg), fuer das Einmischen in eine Sprachspur."""
    r = subprocess.run(["ffmpeg", "-v", "error", "-i", pfad, "-f", "f32le", "-ac", "1", "-ar", str(sr), "-"], capture_output=True)
    if r.returncode:
        raise RuntimeError("Teppich nicht lesbar: " + (r.stderr or b"").decode("utf-8", "replace")[:200])
    return np.frombuffer(r.stdout, np.float32).copy()


def einmischen(y, tp, sr):
    """Sprache y (mono float32, Rate sr) + Teppich-Datei tp[\'pfad\'] -> neue Spur gleicher Laenge (Sprache bleibt unveraendert darunter)."""
    t = mono_fuer_mix(tp["pfad"], sr)
    out = y.astype(np.float32).copy()
    n = min(len(out), len(t))
    out[:n] += t[:n]
    return out


# ------------------------------------------------------------------ Lauf
def run(werk, wer=None, nur=None, freigabe=False, nur_kosten=False, trocken=False, neu=False):
    wer = wer or "pipeline"
    b = bestellung.lesen(werk)
    sprachen = teppich_spuren(b)
    if nur:
        sprachen = {lg: s for lg, s in sprachen.items() if lg in nur}
    if not sprachen:
        print(f"[550] {werk}: Klangteppich nicht bestellt – nichts zu tun.")
        return []
    d400 = _json(config.work_path(werk, "400_regie"), {}) or {}
    gates, rg = [], regler(werk)
    stt = status.laden(werk)
    szenen_doc = None
    qs = endfassung.stage(b)               # Stage der Endfassung: '520' (Altkette) oder '500' (neue Audio-Produktion)
    for lg, spuren in sprachen.items():
        g = gate.Gate(werk, STAGE, scope=lg, ruecksprung="550", wer=wer)
        pf = g.hinweis if trocken else g.pflicht
        if endfassung.neu(b):              # 17.12.2026: Gate 500 je <lg>:<spur>
            for spur in spuren:
                (s_, sc), = endfassung.vorgaenger(b, lg, spur)
                z = status.zustand(werk, s_, scope=sc, d=stt)
                pf(f"gate_500_{spur}", z in status.FREI, z, text=f"Gate 500 {sc} frei ({z})",
                   **({} if trocken else {"ruecksprung": "500"}))
        else:
            z520 = status.zustand(werk, "520", scope=lg, d=stt) if (stt["stages"].get("520") or {}).get("teile") \
                else status.zustand(werk, "520", d=stt)
            pf("gate_520", z520 in status.FREI, z520, text=f"Gate 520 frei ({z520})", **({} if trocken else {"ruecksprung": "520"}))
        if g.fehler():
            g.entscheide(schreiben=not trocken)
            gates.append(g)
            continue
        achsen, fehlt, mocks = {}, [], []
        for spur in spuren:
            a_, f_, m_ = kapitel_zeitachse(werk, lg, spur, d400, b=b)
            achsen[spur] = a_
            fehlt += [f"{spur}/{t}" for t in f_]
            mocks += m_
        n = sum(len(v) for a_ in achsen.values() for v in a_.values())
        g.pflicht("abdeckung", n and not fehlt, round(1 - len(fehlt) / (n + len(fehlt)), 4) if n else 0.0, ruecksprung=qs,
                  text=f"Endfassung {qs} fuer {n}/{n + len(fehlt)} Saetze" + (f" – fehlt: {', '.join(fehlt[:5])}" if fehlt else ""))
        g.mock(len(mocks), mocks[:3], ruecksprung="500")
        if g.fehler():
            g.entscheide(schreiben=not trocken)
            gates.append(g)
            continue
        # Szenen (sprachunabhaengig, einmal; Knoten aus der ersten Teppich-Sprache/-Spur)
        achse0 = achsen[spuren[0]]
        if szenen_doc is None:
            drama = any(p["inhalt"] == "hoerspiel" and p["stufe"] == "drama" for p in b.produkte)
            szenen_doc = szenen_bilden(werk, lg, achse0, d400, drama)
            szenen_doc["zeiten"] = {} if trocken else (_json(pfad_szenen(werk), {}) or {}).get("zeiten") or {}
        szenen = szenen_doc["szenen"]
        szenen_doc.setdefault("zeiten", {}).setdefault(lg, {})
        zeiten_sp = {}
        for spur in spuren:
            zeiten_sp[spur] = zeiten_je_szene(szenen, achsen[spur])
            szenen_doc["zeiten"][lg][spur] = zeiten_sp[spur]
        alle = [t for v in achse0.values() for t, _, _ in v]
        zaehl = {t: 0 for t in alle}
        for s in szenen:
            for t, _, _ in achse0[s["kapitel"]]:
                if s["von_knoten"] <= t <= s["bis_knoten"]:
                    zaehl[t] += 1
        falsch = [t for t, c in zaehl.items() if c != 1]
        g.pflicht("knoten_in_genau_einer_szene", not falsch, len(falsch), text=f"Knoten in genau einer Szene (Abweichungen: {len(falsch)})",
                  ruecksprung="550")
        g.metrik("szenen", len(szenen))
        g.metrik("szenen_an", sum(1 for s in szenen if s["an"]))
        g.metrik("spuren", spuren)
        fehlend, usd = kosten(werk, szenen)
        if neu:
            fehlend = [s for s in szenen if s["an"]]
            usd = round(len(fehlend) * float(config.TEPPICH["usd_je_clip"]), 4)
        print(f"[550] {lg} ({'+'.join(spuren)}): {len(szenen)} Szenen, {len(fehlend)} Clips fehlen – {usd:.2f} $ (Stueckpreis {config.TEPPICH['usd_je_clip']} $)")
        g.metrik("kosten_usd", usd)
        if nur_kosten or trocken:
            gates.append(g)
            continue
        if fehlend and not (freigabe or mock.aktiv()):
            g.pruefe("kosten_freigabe", False, usd, 0, "mensch", "550",
                     text=f"Kostenfreigabe noetig: {len(fehlend)} Clips, {usd:.2f} $ – mit --freigabe starten")
        else:
            for s in fehlend:        # Clips gelten fuer alle Sprachen: schon vorhandene werden nicht erneut erzeugt
                if neu or not os.path.exists(os.path.join(clip_dir(werk), s["clip"])):
                    clip_erzeugen(werk, s)
        g.metrik("kosten_werk_usd", round(sum(1 for s in szenen if s["an"] and os.path.exists(os.path.join(clip_dir(werk), s["clip"])))
                                          * float(config.TEPPICH["usd_je_clip"]), 4))
        fehl_clip = [s["id"] for s in szenen if s["an"] and not os.path.exists(os.path.join(clip_dir(werk), s["clip"]))]
        g.pflicht("clip_je_szene", not fehl_clip, len(fehl_clip), ruecksprung="550",
                  text=f"Clip je aktiver Szene vorhanden (fehlt: {', '.join(fehl_clip[:5]) or '–'})")
        if g.fehler():
            manifest.json_atomar(pfad_szenen(werk), szenen_doc, indent=1)
            g.entscheide()
            gates.append(g)
            continue
        # Mix je Spur x Kapitel
        mf = {"version": VERSION, "regler": rg, "spuren": {}}
        alt_m = _json(pfad_manifest(werk, lg), {}) or {}
        laengen_fehl, spitzen, hashes = [], [], []
        for spur in spuren:
            zeiten, achse = zeiten_sp[spur], achsen[spur]
            mf["spuren"][spur] = {"kapitel": {}}
            alt_k = (((alt_m.get("spuren") or {}).get(spur)) or {}).get("kapitel") or {}
            for kid, ach in achse.items():
                aktive = [s for s in szenen if s["kapitel"] == kid and s["an"]]
                ziel = os.path.join(ausgabe_dir(werk, lg, spur), f"550_teppich_{kid}.wav")
                ein = manifest.hash_obj({"v": VERSION, "rg": rg, "ach": [(t, a, b_) for t, a, b_ in ach],
                                         "sz": [(s["id"], s["clip"], zeiten[s["id"]]) for s in aktive]})
                ae = alt_k.get(kid) or {}
                if not aktive:
                    if os.path.exists(ziel):
                        os.remove(ziel)
                    continue
                if ae.get("eingang_hash") == ein and os.path.exists(ziel) and manifest.hash_datei(ziel) == ae.get("datei_hash"):
                    e = ae
                else:
                    y, dauer = kapitel_mix(werk, ach, aktive, zeiten, rg)
                    wav_schreiben(ziel, y)
                    e = {"datei": os.path.relpath(ziel, config.book_dir(werk)).replace("\\", "/"), "dauer": round(dauer, 3),
                         "datei_hash": manifest.hash_datei(ziel), "eingang_hash": ein, "spitze_db": spitze_db(y),
                         "szenen": [{"id": s["id"], **zeiten[s["id"]]} for s in aktive]}
                soll_d = ach[-1][2]
                if abs(_wav_dauer(ziel) - soll_d) > LAENGE_TOL:
                    laengen_fehl.append(f"{spur}/{kid} {_wav_dauer(ziel):.2f}≠{soll_d:.2f}")
                if e["spitze_db"] > PEAK_MAX_DB:
                    spitzen.append(f"{spur}/{kid} {e['spitze_db']} dB")
                hashes.append((spur, kid, e["datei_hash"]))
                mf["spuren"][spur]["kapitel"][kid] = e
        manifest.json_atomar(pfad_manifest(werk, lg), mf, indent=1)
        g.pflicht("mix_laenge", not laengen_fehl, len(laengen_fehl), ruecksprung="550",
                  text=f"Mix-Laenge = Sprachspur +- {LAENGE_TOL} s" + (f" – {', '.join(laengen_fehl[:4])}" if laengen_fehl else ""))
        g.pflicht("clipping", not spitzen, len(spitzen), ruecksprung="550",
                  text=f"keine Spitzen ueber {PEAK_MAX_DB} dBFS" + (f" – {', '.join(spitzen[:4])}" if spitzen else ""))
        ausgabe_hash = manifest.hash_obj({"sz": [(s["id"], s["von_knoten"], s["bis_knoten"], s["prompt"], s["an"]) for s in szenen],
                                          "rg": rg, "k": hashes})
        g.metrik("ausgabe_hash", ausgabe_hash)
        alt = ((stt["stages"].get(STAGE) or {}).get("teile") or {}).get(lg) or {}
        gilt = status.freigabe_gilt(werk, STAGE, ausgabe_hash, lg) or (
            alt.get("zustand") == "frei" and (alt.get("metriken") or {}).get("ausgabe_hash") == ausgabe_hash)
        g.entscheide(mensch_immer=not gilt,
                     mensch_grund="Szenenschnitt + Prompts pruefen, Hoerprobe unter der Sprache, dann freigeben")
        gates.append(g)
    if szenen_doc is not None and not (trocken or nur_kosten):
        manifest.json_atomar(pfad_szenen(werk), szenen_doc, indent=1)
    return gates


def aendern(werk, wer, szene_an=None, prompts=None, pegel=None, ducking=None, neu_clip=None):
    """Regler/Entscheidungen setzen (schreibt nur 550_entscheidungen.json)."""
    e = entscheidungen(werk)
    kw = {}
    if szene_an:
        d = dict(e.get("szenen_an") or {})
        d.update(szene_an)
        kw["szenen_an"] = d
    if prompts:
        d = dict(e.get("prompts") or {})
        d.update(prompts)
        kw["prompts"] = d
    if pegel is not None:
        kw["pegel_db"] = float(pegel)
    if ducking is not None:
        kw["ducking_db"] = float(ducking)
    if kw:
        entscheidung_setzen(werk, wer, **kw)
    if neu_clip:
        doc = _json(pfad_szenen(werk), {}) or {}
        for s in doc.get("szenen") or []:
            if s["id"] in neu_clip:
                s["seed"] = (int(s["seed"]) + 1) % 2147483647
        manifest.json_atomar(pfad_szenen(werk), doc, indent=1)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Stage 550 Klangteppich (BETA)")
    ap.add_argument("werk")
    ap.add_argument("--wer")
    ap.add_argument("--sprache", action="append", metavar="LG")
    ap.add_argument("--kosten", action="store_true", help="nur Kostenschaetzung")
    ap.add_argument("--freigabe", action="store_true", help="Kosten fuer fehlende Clips freigeben")
    ap.add_argument("--szene", action="append", metavar="ID=an|aus")
    ap.add_argument("--prompt", action="append", metavar="ID=TEXT")
    ap.add_argument("--neu-clip", action="append", metavar="ID", help="anderer Seed -> neuer Clip (kostet)")
    ap.add_argument("--neu", action="store_true", help="alle Clips neu erzeugen (kostet)")
    ap.add_argument("--pegel", type=float, metavar="DB")
    ap.add_argument("--ducking", type=float, metavar="DB")
    ap.add_argument("--trocken", action="store_true")
    a = ap.parse_args(argv)
    wer = a.wer or "pipeline"
    try:
        sz = {x.split("=", 1)[0]: x.split("=", 1)[1] == "an" for x in a.szene or []}
        pr = {x.split("=", 1)[0]: x.split("=", 1)[1] for x in a.prompt or []}
        if (sz or pr or a.pegel is not None or a.ducking is not None or a.neu_clip) and not a.trocken:
            from pipeline import s080_mandant
            s080_mandant.darf(a.werk, "entscheiden", wer)
            aendern(a.werk, wer, sz, pr, a.pegel, a.ducking, a.neu_clip)
        gates = run(a.werk, wer, a.sprache, a.freigabe, a.kosten, a.trocken, a.neu)
    except gate.GateHalt as e:
        print(e)
        return e.exit_code
    except (ValueError, PermissionError, RuntimeError) as e:
        print(f"[550] Fehler: {e}")
        return 1
    for g in gates:
        print(f"--- {g.scope}")
        print(g.bericht())
    if a.kosten or a.trocken:
        return 0
    return gate.EXIT[gate.gesamt([g.ergebnis["ergebnis"] for g in gates if g.ergebnis])] if gates else 0


if __name__ == "__main__":
    raise SystemExit(main())
