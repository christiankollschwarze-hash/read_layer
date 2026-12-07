"""Demo-Spiegel (AP Android-APK, 07.12.2026): Mock-up-Werke aus taella-app/public/demo in die Cloud.

Fuer Werke, die (noch) kein 710-Paket haben. Bewusst ohne Gate 700 (Testversion, Freigabe CK 06.12.2026).
Je Werk:
  - WAV -> MP3 (ffmpeg, Standard 96k mono), Zwischenstand cache/demo_cloud/<slug>/ (Wiederanlauf)
  - manifest_<lg>.json: audio_path .wav -> .mp3; Hoerspiel je Satz audio_hs_path (.mp3), sonst nichts geaendert
  - Upload nach gs://<bucket>/werke/<werk_id>/ (nur was fehlt oder sich in der Groesse unterscheidet)
  - Katalogeintrag in werke/catalog.json (pfad, status "sichtbar", herkunft "demo"); 710-Eintraege bleiben unberuehrt

Aufruf:  py -3.11 tools/demo_nach_cloud.py SLUG [SLUG ...] [--bitrate 96k] [--dry]
         py -3.11 tools/demo_nach_cloud.py --regal UID SLUG   ("Mein Regal" eines Testnutzers aus public/privat/<uid>/
                  -> werke/_regal/<uid>/<slug>/ + werke/_regal/<uid>/katalog.json; oeffentlich, nur Testdaten)
         py -3.11 tools/demo_nach_cloud.py --alle   (alle Demo-Werke mit Audio, ohne 710-Werke)
Braucht GOOGLE_APPLICATION_CREDENTIALS und ffmpeg im PATH.
"""
import argparse
import concurrent.futures as cf
import json
import os
import shutil
import subprocess
import sys
import time

HIER = os.path.dirname(os.path.abspath(__file__))
BASE = os.path.dirname(HIER)
sys.path.insert(0, BASE)
from config import config  # noqa: E402

DEMO = os.path.join(config.APP_PUBLIC, "demo")
CACHE = os.path.join(BASE, "cache", "demo_cloud")
KATALOG = "werke/catalog.json"
NICHT_KOPIEREN = (".wav", ".bak", ".tmp")


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def ffmpeg():
    f = shutil.which("ffmpeg")
    if not f:
        sys.exit("ffmpeg nicht gefunden (PATH).")
    return f


def mp3(ff, quelle, ziel, bitrate):
    if os.path.exists(ziel) and os.path.getmtime(ziel) >= os.path.getmtime(quelle) and os.path.getsize(ziel) > 0:
        return False
    os.makedirs(os.path.dirname(ziel), exist_ok=True)
    tmp = ziel + ".part"
    r = subprocess.run([ff, "-nostdin", "-loglevel", "error", "-y", "-i", quelle, "-ac", "1",
                        "-codec:a", "libmp3lame", "-b:a", bitrate, "-f", "mp3", tmp], capture_output=True)
    if r.returncode:
        raise RuntimeError(f"ffmpeg {quelle}: {r.stderr.decode(errors='replace')[-300:]}")
    os.replace(tmp, ziel)
    return True


def werk_id_von(eintrag):
    if eintrag.get("werk_id"):
        return eintrag["werk_id"]
    s = eintrag["slug"]
    try:
        a = config.author_of(s)
        return f"{a}_{s}" if a and not a.startswith("user:") else s
    except Exception:
        return s


def manifest_umbauen(m, lg):
    """audio_path *.wav -> *.mp3; Hoerspiel (Schema 1, fester .wav-Pfad) -> audio_hs_path je Satz."""
    hs = set(m.get("hoerspiel_saetze") or []) if m.get("hoerspiel") else set()
    for s in m.get("saetze") or []:
        p = s.get("audio_path")
        if p and p.lower().endswith(".wav"):
            s["audio_path"] = p[:-4] + ".mp3"
        if s.get("tag_id") in hs and not s.get("audio_hs_path"):
            s["audio_hs_path"] = f"audio_hoerspiel/{lg}/{s.get('basis_tag') or s['tag_id']}.mp3"
    return m


def paket_bauen(slug, bitrate, ff, jobs, quelle=None):
    """Lokales Paket in CACHE/<slug>: MP3 + umgebaute Manifeste + uebrige Dateien. Liefert {rel: pfad}."""
    q = quelle or os.path.join(DEMO, slug)
    z = os.path.join(CACHE, slug)
    dateien, wavs = {}, []
    for wurzel, _, files in os.walk(q):
        for f in files:
            voll = os.path.join(wurzel, f)
            rel = os.path.relpath(voll, q).replace("\\", "/")
            if f.lower().endswith(".wav"):
                ziel = os.path.join(z, rel[:-4] + ".mp3")
                wavs.append((voll, ziel))
                dateien[rel[:-4] + ".mp3"] = ziel
            elif f.startswith("manifest_") and f.endswith(".json"):
                lg = f[len("manifest_"):-5]
                m = manifest_umbauen(json.load(open(voll, encoding="utf-8")), lg)
                ziel = os.path.join(z, rel)
                os.makedirs(os.path.dirname(ziel), exist_ok=True)
                json.dump(m, open(ziel, "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
                dateien[rel] = ziel
            elif not f.lower().endswith(NICHT_KOPIEREN):
                dateien[rel] = voll
    neu = 0
    with cf.ThreadPoolExecutor(jobs) as ex:
        for i, n in enumerate(ex.map(lambda w: mp3(ff, w[0], w[1], bitrate), wavs), 1):
            neu += n
            if i % 500 == 0:
                log(f"  {slug}: MP3 {i}/{len(wavs)}")
    log(f"  {slug}: {len(wavs)} MP3 ({neu} neu), {len(dateien)} Dateien im Paket")
    return dateien


TYPEN = {".mp3": "audio/mpeg", ".json": "application/json", ".jpg": "image/jpeg", ".png": "image/png",
         ".svg": "image/svg+xml", ".epub": "application/epub+zip", ".txt": "text/plain; charset=utf-8"}


def hochladen(bucket, werk_id, dateien, jobs, dry, pre=None):
    pre = pre or f"werke/{werk_id}/"
    da = {b.name[len(pre):]: b.size for b in bucket.list_blobs(prefix=pre)}
    offen = [(r, p) for r, p in dateien.items() if da.get(r) != os.path.getsize(p) or r.startswith("manifest_")]
    log(f"  {werk_id}: {len(offen)} von {len(dateien)} Dateien hochzuladen ({len(da)} schon im Bucket)")
    if dry or not offen:
        return len(offen)

    def eins(rp):
        r, p = rp
        b = bucket.blob(pre + r)
        b.cache_control = "no-cache" if r.endswith(".json") else "public, max-age=86400"
        for v in range(3):
            try:
                b.upload_from_filename(p, content_type=TYPEN.get(os.path.splitext(r)[1].lower(), "application/octet-stream"))
                return
            except Exception:
                if v == 2:
                    raise
                time.sleep(2 * (v + 1))
    with cf.ThreadPoolExecutor(jobs) as ex:
        for i, _ in enumerate(ex.map(eins, offen), 1):
            if i % 500 == 0:
                log(f"  {werk_id}: Upload {i}/{len(offen)}")
    return len(offen)


def katalog_setzen(bucket, eintraege, dry, pfad=KATALOG):
    from google.api_core.exceptions import PreconditionFailed
    for versuch in range(3):
        b = bucket.blob(pfad)
        if b.exists():
            b.reload()
            kat = json.loads(b.download_as_text())
            gen = b.generation
        else:
            kat, gen = {"werke": []}, 0
        werke = kat.get("werke") or []
        for e in eintraege:
            alt = next((w for w in werke if w.get("werk_id") == e["werk_id"]), None)
            if alt and alt.get("schema") == 2 and alt.get("herkunft") != "demo":
                log(f"  Katalog: {e['werk_id']} ist ein 710-Werk, bleibt unveraendert")
                continue
            werke = [w for w in werke if w.get("werk_id") != e["werk_id"]] + [e]
        werke.sort(key=lambda w: (w.get("autor") or "", w.get("slug") or w.get("werk_id") or ""))
        kat["werke"], kat["aktualisiert"] = werke, time.strftime("%Y-%m-%dT%H:%M:%S")
        if dry:
            log(f"  Katalog (dry): {len(werke)} Werke")
            return
        try:
            b.cache_control = "no-cache"
            b.upload_from_string(json.dumps(kat, ensure_ascii=False, indent=1), content_type="application/json",
                                 if_generation_match=gen)
            log(f"  Katalog: {len(werke)} Werke")
            return
        except PreconditionFailed:
            log("  Katalog geaendert, neuer Versuch")
    sys.exit("Katalog nicht geschrieben (dreimal Konflikt).")


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("slugs", nargs="*")
    ap.add_argument("--alle", action="store_true")
    ap.add_argument("--regal", metavar="UID", help="Werke aus public/privat/<UID>/ nach werke/_regal/<UID>/")
    ap.add_argument("--bitrate", default="96k")
    ap.add_argument("--jobs", type=int, default=6)
    ap.add_argument("--dry", action="store_true")
    a = ap.parse_args()

    wurzel = os.path.join(config.APP_PUBLIC, "privat", a.regal) if a.regal else DEMO
    kat_pfad = f"werke/_regal/{a.regal}/katalog.json" if a.regal else KATALOG
    lokal = json.load(open(os.path.join(wurzel, "katalog.json"), encoding="utf-8"))["werke"]
    nach_slug = {w["slug"]: w for w in lokal}
    if a.alle:
        a.slugs = [w["slug"] for w in lokal if w.get("audio_im_demo") and any((w.get("audio_vorhanden") or {}).values())]
    if not a.slugs:
        sys.exit("Kein Werk angegeben (SLUG ... oder --alle).")

    from google.cloud import storage
    bucket = storage.Client().bucket(config.GCS_BUCKET)
    ff = ffmpeg()
    eintraege, fehler = [], []
    for slug in a.slugs:
        e = nach_slug.get(slug)
        if not e or not os.path.isdir(os.path.join(wurzel, slug)):
            log(f"{slug}: nicht in {wurzel} – uebersprungen")
            fehler.append(slug)
            continue
        m0 = json.load(open(os.path.join(wurzel, slug, f"manifest_{(e.get('sprachen') or ['en'])[0]}.json"), encoding="utf-8"))
        if int(m0.get("schema") or 1) >= 2:
            log(f"{slug}: 710-Paket (Schema 2) – gehoert ueber s710 in die Cloud, uebersprungen")
            continue
        wid = (e.get("werk_id") or slug) if a.regal else werk_id_von(e)
        pre = f"werke/_regal/{a.regal}/{slug}/" if a.regal else f"werke/{wid}/"
        log(f"== {slug} -> {pre}")
        try:
            dateien = paket_bauen(slug, a.bitrate, ff, a.jobs, os.path.join(wurzel, slug))
            hochladen(bucket, wid, dateien, a.jobs * 2, a.dry, pre)
        except Exception as ex:
            log(f"  FEHLER {slug}: {ex}")
            fehler.append(slug)
            continue
        neu = {**e, "werk_id": wid, "pfad": pre, "status": "sichtbar", "herkunft": "demo",
               "audio_im_demo": True, "aktualisiert": time.strftime("%Y-%m-%dT%H:%M:%S")}
        neu.pop("epub", None)
        eintraege.append(neu)
    if eintraege:
        katalog_setzen(bucket, eintraege, a.dry, kat_pfad)
    log("FERTIG" + (f" – mit Fehlern: {', '.join(fehler)}" if fehler else ""))
    return 1 if fehler else 0


if __name__ == "__main__":
    sys.exit(main())
