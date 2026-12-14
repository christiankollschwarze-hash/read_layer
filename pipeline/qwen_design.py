"""410: Stimme fuer eine Figur direkt in der Stage mit Qwen designen (CK 28.11.2026).

Qwen ersetzt Gemini Voice Design als Quelle der Klon-/VC-Referenzen (Gemini-Ausgaben duerfen rechtlich nicht mit
fremden Modellen genutzt werden). Ablauf wie tools/qwen_stimmen.py, aber je Figur und aus dem Cockpit:

  entwerfen:   Design-Prompt (EN) x Seeds -> Qwen3 VoiceDesign spricht den Nordwind-Auszug auf DEUTSCH (Anker),
               derselbe Lauf klont daraus per Qwen3 Base die ENGLISCHE Referenz (gleiche Person, eigene Aufnahme
               je Sprache – CK: eine englische Referenz faerbt die deutsche Aussprache). Ein Modal-Lauf
               (gpu_qwen/qwen_modal.py), Paket je Prompt+Seeds (Resume im Volume readlayer-qwen).
               -> work/_probe/qwen/<figur>/entwurf.json (+ Clips unter gpu_qwen/<paket>/out)
  uebernehmen: gewaehlter Seed -> stimmen_archiv/<g>_<lage>_<nr>/ (klon_de.wav, klon_en.wav, hoerprobe.wav,
               steckbrief.json, casting "hoertest") + stimmen.json, dann 410 mit dieser Stimme fuer die Figur
               (bzw. den Erzaehler in allen Klon/VC-Sprachen) neu pruefen.
  verwerfen:   Entwurf loeschen (Archiv bleibt unberuehrt).

EU-Modus: Modal-Lauf nur, wenn eu_modus.modal_pruefen(werk) es erlaubt; Datenfluss-Vermerk je Lauf; Kosten als
GPU-Zeile (usage_log, Stage 410).

CLI: py -3.11 -m pipeline.qwen_design <werk> entwerfen <FIGUR> --prompt TEXT [--seeds 11,22,33] [--wer CK]
     py -3.11 -m pipeline.qwen_design <werk> uebernehmen <FIGUR> --seed N [--wer CK]
     py -3.11 -m pipeline.qwen_design <werk> verwerfen <FIGUR>
"""
import argparse
import datetime
import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from config import config
from pipeline import manifest, mock, usage_log
from pipeline import voice_registry as vr

STAGE = "410"
ERZAEHLER = "Erzaehler"
SEEDS = [11, 22, 33]
ANKER = "de"                                   # Design spricht Deutsch; Englisch per Base-Klon aus dem DE-Clip
SPRACHEN = {"de": "German", "en": "English"}
PROMPT_MIN, PROMPT_MAX = 20, 1500
# Pflichtzusatz wie in der Qwen-Matrix 26.11. (Studioklang, keine reale Person)
ZUSATZ = ("Natural audiobook voice, believable, never cartoonish. Clean dry studio recording, close microphone, "
          "no reverb, no background noise, no music. An original voice, not imitating any real or famous person.")
# Schaetzung je Lauf (3 Seeds: 3 Design + 3 Klon, Kaltstart inkl.), A10G – nur Anzeige, abgerechnet wird gpu_s.
SCHAETZUNG_USD = float(getattr(config, "QWEN_DESIGN_USD", 0.10))


def _qs():
    """tools/qwen_stimmen.py (Nordwind-Text, Lagen, Werkzeug-/Herkunftsvermerk) – eine Quelle fuer beide Wege."""
    p = os.path.join(config.BASE_DIR, "tools", "qwen_stimmen.py")
    if not os.path.exists(p):
        p = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools", "qwen_stimmen.py")
    spec = importlib.util.spec_from_file_location("_qwen_stimmen", p)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def slug(t):
    return re.sub(r"[^a-z0-9]+", "_", str(t).casefold()).strip("_")[:40] or "x"


def ordner(werk, figur):
    return os.path.join(config.work_dir(werk), "_probe", "qwen", slug(figur))


def lesen(werk, figur):
    p = os.path.join(ordner(werk, figur), "entwurf.json")
    if not os.path.exists(p):
        return None
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def _schreiben(werk, figur, d):
    os.makedirs(ordner(werk, figur), exist_ok=True)
    manifest.json_atomar(os.path.join(ordner(werk, figur), "entwurf.json"), d, indent=1)


def prompt_voll(prompt):
    t = " ".join(str(prompt or "").split())
    if not PROMPT_MIN <= len(t) <= PROMPT_MAX:
        raise ValueError(f"Design-Prompt {PROMPT_MIN}–{PROMPT_MAX} Zeichen (englisch)")
    if "studio recording" not in t.lower():
        t = f"{t} {ZUSATZ}"
    return t


def paket_name(werk, figur, prompt, seeds):
    h = hashlib.sha1(json.dumps([prompt, seeds]).encode("utf-8")).hexdigest()[:8]
    return f"w410_{slug(werk)[:30]}_{slug(figur)[:20]}_{h}"


def key(seed, lg):
    return f"s{seed}_{lg}"


def jobs_bauen(prompt, seeds, qs=None):
    qs = qs or _qs()
    jobs = {"design": [], "klon": [], "embed": True}
    for s in seeds:
        jobs["design"].append({"key": key(s, ANKER), "instruct": prompt, "text": qs.ref_text(ANKER),
                               "language": SPRACHEN[ANKER], "seed": s})
        for lg in SPRACHEN:
            if lg != ANKER:
                jobs["klon"].append({"key": key(s, lg), "ref": key(s, ANKER), "ref_text": qs.ref_text(ANKER),
                                     "text": qs.ref_text(lg), "language": SPRACHEN[lg], "seed": s})
    return jobs


def _modal(werk, paket, jobs, stage=STAGE, zweck="qwen_stimmdesign_410"):
    """Ein Modal-Lauf (EU-Pruefung, Datenfluss, Kosten). -> Pfad des out-Ordners.
    stage=None: Kosten in den gesetzten usage_log-Kontext als eine Summe (Stage 500 neu, Vertonung)."""
    from pipeline import datenfluss, eu_modus
    d = os.path.join(config.BASE_DIR, "gpu_qwen", paket)
    out = os.path.join(d, "out")
    os.makedirs(out, exist_ok=True)
    with open(os.path.join(d, "jobs.json"), "w", encoding="utf-8") as f:
        json.dump(jobs, f, ensure_ascii=False, indent=1)
    if mock.aktiv():
        for j in jobs["design"] + jobs["klon"]:
            mock.wav(os.path.join(out, j["key"] + ".wav"))
        return out
    eu_modus.modal_pruefen(werk)
    datenfluss.vermerken("modal", "modal.com", zweck, modell="Qwen3-TTS 1.7B VoiceDesign+Base",
                         werk=werk, stage=stage or "500")
    ber_p = os.path.join(d, "bericht.txt")
    if os.path.exists(ber_p):                  # alter Bericht wuerde nach einem Abbruch doppelt abgerechnet
        os.remove(ber_p)
    r = subprocess.run([sys.executable, "-m", "modal", "run", "gpu_qwen/qwen_modal.py", "--paket", paket],
                       cwd=config.BASE_DIR)
    ber = open(ber_p, encoding="utf-8").read() if os.path.exists(ber_p) else ""
    m = re.search(r"^WALL ([\d.]+)", ber, re.M)
    g = re.search(r"^GPU (?:NVIDIA )?(\w+)", ber, re.M)
    gpu = {"A10": "A10G"}.get((g.group(1) if g else "A10G").upper(), (g.group(1) if g else "A10G").upper())
    wall, teile = float(m.group(1)) if m else 0.0, re.findall(r"^TEIL (\w+) ([\d.]+) s", ber, re.M)
    if stage is None:
        usage_log.log_gpu(werk, None, wall, gpu=gpu, extra={"art": "qwen-tts", "paket": paket})
        teile, wall = [], 0.0
    for teil, sek in teile:                    # Teile design | referenz (Anlauf zaehlt zum ersten Teil)
        usage_log.log_gpu(werk, STAGE, float(sek), gpu=gpu, extra={"art": "qwen-design", "paket": paket, "teil": teil})
    rest = wall - sum(float(s) for _t, s in teile)
    if stage and (not teile or rest > 1):
        usage_log.log_gpu(werk, STAGE, rest, gpu=gpu, extra={"art": "qwen-design", "paket": paket})
    e = re.search(r"^ECAPA .*?([\d.]+) s", ber, re.M)
    if e:                                      # CPU-Container, Preis wie tools/qwen_stimmen.py (0,2 $/h)
        usage_log.log_gpu(werk, STAGE, float(e.group(1)), gpu="CPU",
                          extra={"art": "ecapa", "paket": paket, "teil": "messung",
                                 "usd": round(float(e.group(1)) / 3600 * 0.2, 6)})
    if r.returncode != 0:
        raise RuntimeError(f"Modal-Lauf Qwen Exit {r.returncode} (gpu_qwen/{paket}/bericht.txt)")
    return out


def _emb(out, k):
    p = os.path.join(out, k + ".emb.json")
    if not os.path.exists(p):
        return None
    with open(p, encoding="utf-8") as f:
        e = json.load(f)
    return e.get("emb") if isinstance(e, dict) else e


def _cos(a, b):
    if not a or not b:
        return None
    import math
    s = sum(x * y for x, y in zip(a, b))
    n = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))
    return round(s / n, 3) if n else None


def _rel(p):
    return os.path.relpath(p, config.BASE_DIR).replace(os.sep, "/")


def _darf(werk, wer):
    """Rechte (080) VOR Kosten bzw. Archiv-Eintrag pruefen (wie 410-Entscheidung)."""
    from pipeline import s080_mandant
    s080_mandant.darf(werk, "entscheiden", wer or "pipeline")


def entwerfen(werk, figur, prompt, seeds=None, wer=None):
    _darf(werk, wer)
    seeds = [int(s) for s in (seeds or SEEDS)]
    if not 1 <= len(seeds) <= 6:
        raise ValueError("1–6 Seeds")
    prompt = prompt_voll(prompt)
    qs = _qs()
    paket = paket_name(werk, figur, prompt, seeds)
    out = _modal(werk, paket, jobs_bauen(prompt, seeds, qs))
    clips, fehlt = [], []
    for s in seeds:
        c = {"seed": s}
        for lg in SPRACHEN:
            p = os.path.join(out, key(s, lg) + ".wav")
            if os.path.exists(p):
                c[lg] = _rel(p)
                c[f"f0_{lg}"] = round(vr.grundton(p), 1) or None
            else:
                fehlt.append(key(s, lg))
        c["de_en"] = _cos(_emb(out, key(s, "de")), _emb(out, key(s, "en")))
        clips.append(c)
    d = {"figur": figur, "prompt": prompt, "seeds": seeds, "paket": paket, "wann": manifest.jetzt(), "wer": wer,
         "clips": clips, "fehlt": fehlt, "uebernommen": None}
    _schreiben(werk, figur, d)
    return d


def _name(g, f0, reg, qs):
    """Ablage wie tools/qwen_stimmen.uebernehmen: <g>_<lage>_<nr> (Kinder k_<nr>), naechste freie Nummer."""
    lage = qs.lage(g, f0) if g != "k" else ""
    basis = f"{g}_{lage}" if lage else g
    nr = 1
    while True:
        n = f"{basis}_{nr:02d}"
        if n not in reg and not os.path.exists(os.path.join(vr.STIMMEN_DIR, n)):
            return n, lage
        nr += 1


def _merkmale_figur(werk, figur):
    """Geschlecht/Alter der Figur aus den 410-Steckbriefen (Ablage, nicht Beschreibung)."""
    from pipeline import s410_casting as s410
    sb = (s410.laden(werk) or {}).get("steckbriefe") or {}
    if figur == ERZAEHLER:
        m = (sb.get("erzaehler") or {}).get("merkmale") or {}
    else:
        m = next((f.get("merkmale") or {} for f in sb.get("figuren") or [] if f.get("name") == figur), {})
    return vr.normalisieren(m) if m else {}


def _exklusiv(werk):
    from pipeline import stimmen_lauf
    return stimmen_lauf.exklusiv(stimmen_lauf.Ctx(werk))


def uebernehmen(werk, figur, seed, wer=None, besetzen=True):
    d = lesen(werk, figur)
    if not d:
        raise ValueError(f"kein Qwen-Entwurf fuer {figur}")
    _darf(werk, wer)
    c = next((x for x in d["clips"] if int(x["seed"]) == int(seed)), None)
    if not c or not all(c.get(lg) for lg in SPRACHEN):
        raise ValueError(f"Seed {seed}: Clips {'/'.join(SPRACHEN)} unvollstaendig – je Sprache eine eigene Referenz noetig")
    out = os.path.join(config.BASE_DIR, "gpu_qwen", d["paket"], "out")
    name = archivieren(werk, figur, seed, {lg: c[lg] for lg in SPRACHEN}, {lg: _emb(out, key(seed, lg)) for lg in SPRACHEN},
                       d["prompt"], d["paket"], wer, **_exklusiv(werk))
    d["uebernommen"] = {"name": name, "seed": int(seed), "wann": manifest.jetzt(), "wer": wer}
    _schreiben(werk, figur, d)
    rc = besetzen_410(werk, figur, name, seed, wer) if besetzen else 0
    return name, rc


def archivieren(werk, figur, seed, clips, embs, prompt, paket, wer=None, anker=ANKER, beschreibung=None, mandant=None,
                proben=None, merkmale=None, nur_werk=None, nur_reihe=None):
    """Gewaehlten Entwurf ins Stimmen-Archiv legen (Monitor-Entwurf und Stimmen-Lauf). clips {lg: Pfad relativ zu BASE},
    embs {lg: ECAPA}; mandant gesetzt (Kundenwerk) -> sichtbarkeit exklusiv:<mandant>. -> Name der Stimme."""
    qs = _qs()
    reg = vr.laden()
    m = vr.normalisieren(merkmale) if merkmale else _merkmale_figur(werk, figur)
    f0_lg = {lg: round(vr.grundton(os.path.join(config.BASE_DIR, p)), 1) or None for lg, p in clips.items()}
    f0 = f0_lg.get(anker) or 0.0
    if m.get("alter") == "kind":
        g = "k"
    elif m.get("geschlecht") in ("m", "w"):
        g = m["geschlecht"]
    else:
        g = "w" if f0 >= 165 else "m"
    name, lage = _name(g, f0, reg, qs)
    ziel = os.path.join(vr.STIMMEN_DIR, name)
    os.makedirs(ziel)
    refs = {}
    for lg, p in clips.items():
        shutil.copyfile(os.path.join(config.BASE_DIR, p), os.path.join(ziel, f"klon_{lg}.wav"))
        refs[lg] = {"datei": f"klon_{lg}.wav", "text": qs.ref_text(lg)}
    shutil.copyfile(os.path.join(ziel, f"klon_{anker}.wav"), os.path.join(ziel, "hoerprobe.wav"))
    for lg, p in (proben or {}).items():       # freigegebene Figurenprobe (Stimmen-Lauf) zum Nachhoeren
        shutil.copyfile(os.path.join(config.BASE_DIR, p), os.path.join(ziel, f"probe_{lg}.wav"))
    heute = str(datetime.date.today())
    gtxt = {"k": "Kind", "m": "maennlich", "w": "weiblich"}[g]
    kurz = f"Qwen-Designstimme {gtxt}, {lage or 'Kind'}, F0 {f0:.0f} Hz - entworfen fuer {figur} ({werk})"
    steck = {
        "id": f"qwen_{name}", "name": name, "status": "kandidat", "rolle_typ": "beides", "casting": "hoertest",
        "sichtbarkeit": f"exklusiv:{mandant}" if mandant else "katalog",
        **({"nur_werk": nur_werk, "nur_reihe": nur_reihe} if nur_werk else {}), "herkunft": "design", "herkunftsvermerk": qs.HERKUNFT, "werkzeug": qs.WERKZEUG,
        "seed": int(seed), "seed_hinweis": "Clip ist massgeblich (Seed je Stapel, nicht bitgenau reproduzierbar)",
        "herkunft_410": {"werk": werk, "figur": figur, "paket": paket, "wer": wer},
        "herkunft_prompt": prompt, "beschreibung": beschreibung or kurz, "kurz": kurz,
        "merkmale": {"geschlecht": "m" if g == "k" and m.get("geschlecht") != "w" else ("w" if g == "k" else g),
                     "tonlage": lage or "hoch", **({"alter": "kind"} if g == "k" else {})},
        **({"entwurf_merkmale": m} if m else {}),     # Absicht aus dem Steckbrief (Katalogsuche), nicht gehoert
        "stimmlage": lage, "grundton_hz": f0, "grundton_en_hz": f0_lg.get("en"), "referenzen": refs,
        "speaker_embedding": {"modell": "speechbrain/spkrec-ecapa-voxceleb",
                              **embs},
        "referenz_weg": {anker: "VoiceDesign", **{lg: f"Base-Klon aus {anker}" for lg in clips if lg != anker}},
        "aehnlichkeit": {"de_en": _cos(embs.get("de"), embs.get("en"))},
        "rechte": {"inhaber": "TAELLA", "laufzeit": None, "werke": [], "sprachen": list(clips),
                   "territorien": ["weltweit"]},
        "mandant": mandant, "werke": [], "language_code": "", "datum": heute, "letzte_nutzung": heute,
        "ttl": "1 Jahr ab letzter Nutzung", "einsatz": f"410 {werk}: {figur}",
    }
    with open(os.path.join(ziel, "steckbrief.json"), "w", encoding="utf-8") as f:
        json.dump(steck, f, ensure_ascii=False, indent=1)
    reg = vr.laden()
    reg[name] = {k: v for k, v in steck.items() if k != "speaker_embedding"}
    vr.speichern(reg)
    return name


def besetzen_410(werk, figur, name, seed, wer=None):
    """410 mit der neuen Stimme neu pruefen: Figur bzw. Erzaehler in allen Klon/VC-Sprachen (Chatterbox, Fish)."""
    from pipeline import s410_casting as s410
    argv = [werk, "--wer", wer or "pipeline", f"--grund=Qwen-Design uebernommen ({name}, Seed {seed})"]
    if figur == ERZAEHLER:
        c = s410.laden(werk) or {}
        lgs = sorted(lg for lg, je in (c.get("rollen") or {}).items()
                     if any(bs.get("engine") in ("chatterbox", "fish") for bs in je.values()))
        if not lgs:
            raise ValueError("keine Klon/VC-Sprache (Chatterbox/Fish) im Casting")
        argv += [f"--erzaehler={lg}={name}" for lg in lgs]
    else:
        argv.append(f"--figur={figur}={name}")
    return s410.main(argv)


def verwerfen(werk, figur):
    shutil.rmtree(ordner(werk, figur), ignore_errors=True)


def main(argv=None):
    ap = argparse.ArgumentParser(description="410: Stimme mit Qwen designen")
    ap.add_argument("werk")
    ap.add_argument("art", choices=("entwerfen", "uebernehmen", "verwerfen"))
    ap.add_argument("figur")
    ap.add_argument("--prompt")
    ap.add_argument("--seeds", default=",".join(map(str, SEEDS)))
    ap.add_argument("--seed", type=int)
    ap.add_argument("--wer")
    a = ap.parse_args(argv)
    try:
        if a.art == "entwerfen":
            d = entwerfen(a.werk, a.figur, a.prompt, [int(x) for x in a.seeds.split(",") if x.strip()], a.wer)
            print(f"[qwen-design] {a.figur}: {len(d['clips'])} Entwuerfe (de + en) -> Monitor 410 anhoeren, "
                  f"einen Seed uebernehmen" + (f"; fehlt: {', '.join(d['fehlt'])}" if d["fehlt"] else ""))
            return 1 if d["fehlt"] and len(d["fehlt"]) == 2 * len(d["clips"]) else 0
        if a.art == "uebernehmen":
            if a.seed is None:
                raise ValueError("--seed fehlt")
            name, rc = uebernehmen(a.werk, a.figur, a.seed, a.wer)
            print(f"[qwen-design] {a.figur}: Seed {a.seed} -> stimmen_archiv/{name}, 410 neu geprueft (Exit {rc})")
            return rc
        verwerfen(a.werk, a.figur)
        print(f"[qwen-design] {a.figur}: Entwurf verworfen")
        return 0
    except Exception as e:
        from pipeline import eu_modus
        if isinstance(e, (ValueError, RuntimeError, PermissionError, eu_modus.EUModusSperre)):
            print(f"[qwen-design] Fehler: {e}")
            return 1
        raise


if __name__ == "__main__":
    sys.exit(main())
