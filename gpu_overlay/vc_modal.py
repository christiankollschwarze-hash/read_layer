"""READ LAYER — Chatterbox-VC fuer Stage 510 (Motor Fish, AP Fish-Regie 25.11.2026) auf Modal.
Kern: gpu_overlay/overlay_gpu.py (ChatterboxVC, Lautheit an die Quelle). Anders als overlay_modal.py wird nur das
eine Paket hochgeladen (als Zip), nicht der ganze Ordner gpu_overlay/.
Aufruf (aus pipeline/s511_vc_fish.py):  py -3.11 -m modal run gpu_overlay/vc_modal.py --paket <werk>_<lg>_510 [--teile N]
Parallel (05.12.2026): --teile N verteilt die Beitraege nach Audiodauer auf N Container (vc.map); Bericht: WALL =
Summe der GPU-Sekunden (Kosten), ZEIT = laengster Teil.
Paket: gpu_overlay/<paket>/{jobs.json, src/<id>.wav, ref/<stimme>.wav} -> gpu_overlay/<paket>/ergebnis.zip
(vc/<id>.wav, bericht.txt). GPU-Fallback L4 -> A10G -> L40S.
"""
import io
import os
import zipfile
from pathlib import Path

import modal

import os as _os_region
# Modal-Region (28.11.2026, config.MODAL_REGION -> READLAYER_MODAL_REGION): "us"/leer = ohne Bindung (wie bisher),
# sonst region=<Wert> je Funktion (Modal-Aufschlag 1,15x). Datenfluss-Protokoll/EU-Modus: pipeline/datenfluss.py.
_REGION = (_os_region.environ.get("READLAYER_MODAL_REGION") or "").strip()
REGION_KW = {"region": _REGION} if _REGION and _REGION.lower() != "us" else {}
HIER = Path(__file__).resolve().parent


def _hf_token():
    tok = os.environ.get("HF_TOKEN", "")
    env = HIER.parent / ".env"
    if not tok and env.exists():
        for z in env.read_text(encoding="utf-8").splitlines():
            if z.strip().startswith("HF_TOKEN="):
                tok = z.split("=", 1)[1].strip().strip('"')
    return tok


app = modal.App("readlayer-vc-510")
image = (
    modal.Image.debian_slim(python_version="3.11")
    .apt_install("ffmpeg", "libsndfile1")
    .pip_install("chatterbox-tts", "huggingface_hub", "safetensors")
    .add_local_file(str(HIER / "overlay_gpu.py"), remote_path="/code/overlay_gpu.py")
)


@app.function(image=image, gpu=["L4", "A10G", "L40S"], timeout=2 * 3600,
              secrets=[modal.Secret.from_dict({"HF_TOKEN": _hf_token()})], **REGION_KW)
def vc(paket_zip: bytes) -> bytes:
    import shutil, subprocess, time
    d = "/tmp/paket"
    shutil.rmtree(d, ignore_errors=True)
    zipfile.ZipFile(io.BytesIO(paket_zip)).extractall(d)
    os.makedirs("/out", exist_ok=True)
    t0 = time.time()
    r = subprocess.run(["python", "/code/overlay_gpu.py", d], check=False)
    if r.returncode:
        print(f"FEHLER: overlay_gpu.py Exit {r.returncode} - Teil unvollstaendig", flush=True)
    with open("/out/bericht.txt", "a", encoding="utf-8") as f:
        f.write(f"WALL {time.time() - t0:.1f} s\n")
    shutil.make_archive("/tmp/ergebnis", "zip", "/out")
    return open("/tmp/ergebnis.zip", "rb").read()


def teilen(jobs, gewicht, n):
    """jobs in n zusammenhaengende Teile mit etwa gleicher Audiodauer (gewicht je job) -> [[job, ...], ...]."""
    n = max(1, min(int(n), len(jobs)))
    ges = sum(gewicht) or 1
    teile, akt, summe = [], [], 0.0
    for j, g in zip(jobs, gewicht):
        akt.append(j)
        summe += g
        if len(teile) < n - 1 and summe >= ges * (len(teile) + 1) / n:
            teile.append(akt)
            akt = []
    if akt:
        teile.append(akt)
    return teile


def bericht_zusammen(texte):
    """Berichte der Teil-Container -> ein Bericht. WALL = Summe (abgerechnete GPU-Sekunden), ZEIT = laengster Teil."""
    import re
    jobs = audio = vcs = wall = zeit = 0.0
    gpus, rest = [], []
    for t in texte:
        m = re.search(r"Jobs: (\d+) \| Audio gesamt ([\d.]+) s \| VC ([\d.]+) s", t)
        if m:
            jobs += int(m.group(1)); audio += float(m.group(2)); vcs += float(m.group(3))
        g = re.search(r"GPU ([^\n|]+)", t)
        if g:
            gpus.append(g.group(1).strip())
        w = re.search(r"WALL ([\d.]+) s", t)
        if w:
            wall += float(w.group(1)); zeit = max(zeit, float(w.group(1)))
        rest += [z for z in t.splitlines() if z.startswith(("VC ", "TTS "))]
    kopf = (f"Jobs: {int(jobs)} | Audio gesamt {audio:.0f} s | VC {vcs:.0f} s (RTF {vcs / max(audio, 1):.2f}) | "
            f"Teile {len(texte)} | GPU {', '.join(sorted(set(gpus))) or '?'}")
    return "\n".join([kopf] + rest + [f"WALL {wall:.1f} s", f"ZEIT {zeit:.1f} s"]) + "\n"


@app.local_entrypoint()
def main(paket: str, teile: int = 1):
    """(05.12.2026, CK) teile > 1: Figurenbeitraege auf mehrere Container verteilen (gleiche Kosten, kuerzere Laufzeit)."""
    import json
    q = HIER / paket
    meta = json.loads((q / "jobs.json").read_text(encoding="utf-8"))
    jobs = meta["jobs"]
    jobs_alle, erg = jobs, []
    for versuch in (1, 2):                                 # 13.12.2026: Ausfall eines Containers blieb unbemerkt
        erg += _lauf(q, meta, jobs, teile if versuch == 1 else 1)
        da = {os.path.basename(n)[:-4] for daten in erg for n in zipfile.ZipFile(io.BytesIO(daten)).namelist()
              if n.startswith("vc/") and n.endswith(".wav")}
        jobs = [j for j in jobs_alle if j["id"] not in da]
        if not jobs:
            break
        print(f"Modal-VC: {len(jobs)} von {len(jobs_alle)} Beitraegen fehlen nach Versuch {versuch}", flush=True)
    out, berichte, namen = io.BytesIO(), [], set()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zo:
        for daten in erg:
            zi = zipfile.ZipFile(io.BytesIO(daten))
            for n in zi.namelist():
                if n == "bericht.txt":
                    berichte.append(zi.read(n).decode("utf-8", "replace"))
                elif not n.endswith("/") and n not in namen:
                    namen.add(n)
                    zo.writestr(n, zi.read(n))
        zo.writestr("bericht.txt", bericht_zusammen(berichte) if len(berichte) > 1 else (berichte or [""])[0])
    ziel = q / "ergebnis.zip"
    ziel.write_bytes(out.getvalue())
    print(f"Heruntergeladen: {ziel} ({len(out.getvalue()) // 1024} KB)")


def _lauf(q, meta, jobs, teile):
    """Ein Durchgang: jobs auf teile Container verteilt -> [ergebnis-zip, ...]."""
    import json
    gew = [(q / "src" / f"{j['id']}.wav").stat().st_size if (q / "src" / f"{j['id']}.wav").exists() else 1
           for j in jobs]
    pakete = []
    for tj in teilen(jobs, gew, teile):
        bio = io.BytesIO()
        with zipfile.ZipFile(bio, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("jobs.json", json.dumps(dict(meta, jobs=tj), ensure_ascii=False))
            for j in tj:
                z.write(q / "src" / f"{j['id']}.wav", f"src/{j['id']}.wav")
            for st in sorted({j["stimme"] for j in tj}):
                z.write(q / "ref" / f"{st}.wav", f"ref/{st}.wav")
        pakete.append(bio.getvalue())
    print(f"Modal-VC: {len(jobs)} Beitraege in {len(pakete)} Container(n)", flush=True)
    return list(vc.map(pakete)) if len(pakete) > 1 else [vc.remote(pakete[0])]
