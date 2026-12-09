"""READ LAYER — Upload-Endpunkt fuer die Kuration aus der Android-App (AP Kuration Android, 09.12.2026).
Die APK hat keinen Bucket-Schluessel. Sie fragt hier nach zeitlich begrenzten signierten PUT-URLs, die NUR fuer
kuration_in/<werk_id>/<id>.(jsonl|m4a) gelten. Schutz: App-Token (Header X-Token), Rate-Limit je Geraet und Stunde,
Groessenlimit je Datei (in der signierten URL ueber Content-Length-Bereich nicht erzwingbar -> Limit steht im Vertrag,
Empfehlung: Bucket-Lifecycle fuer kuration_in/ nach 90 Tagen, nach CK-OK).

Einmalig (CK):
  1. Dienstkonto "kuration-upload" mit Rolle "Storage Object Creator" NUR auf bucket readlayer-taella-content,
     Bedingung resource.name.startsWith("projects/_/buckets/readlayer-taella-content/objects/kuration_in/").
     (Signieren braucht keine Leserechte; Objekt-Creator genuegt fuer PUT.)
  2. Modal-Secret:  modal secret create kuration-upload GCS_SA_JSON="$(cat key.json)" KURATION_TOKEN=<Token> GCS_BUCKET=readlayer-taella-content
  3. Deploy:        py -3.11 -m modal deploy gpu_kuration/kuration_modal.py
     -> URL (…modal.run) in taella-app/.env.cloud.local:  VITE_KURATION_URL=<URL ohne /signieren>  VITE_KURATION_TOKEN=<Token>
Kein CORS noetig: die App spricht ueber das native Plugin (HttpURLConnection).
"""
import modal

app = modal.App("readlayer-kuration")
image = modal.Image.debian_slim(python_version="3.11").pip_install("fastapi[standard]", "google-cloud-storage")
limits = modal.Dict.from_name("readlayer-kuration-limits", create_if_missing=True)
geheim = [modal.Secret.from_name("kuration-upload")]

MAX_PRO_STUNDE = 200          # signierte Dateien je Geraet und Stunde
MAX_DATEIEN_PRO_AUFRUF = 4
MAX_BYTES = {"audio/mp4": 3_000_000, "application/x-ndjson": 20_000}
ERLAUBT = {"audio/mp4": ".m4a", "application/x-ndjson": ".jsonl"}


@app.function(image=image, secrets=geheim, timeout=60)
@modal.asgi_app()
def web():
    import datetime as dt
    import hmac
    import json
    import os
    import re
    import time
    from fastapi import FastAPI, Header, HTTPException
    from google.cloud import storage
    from google.oauth2 import service_account

    api = FastAPI()
    cred = service_account.Credentials.from_service_account_info(json.loads(os.environ["GCS_SA_JSON"]))
    client = storage.Client(credentials=cred, project=cred.project_id)
    bucket = client.bucket(os.environ["GCS_BUCKET"])
    token = os.environ["KURATION_TOKEN"]

    @api.post("/signieren")
    def signieren_(daten: dict, x_token: str = Header(None)):
        if not x_token or not hmac.compare_digest(x_token, token):
            raise HTTPException(401, "Token")
        werk = str(daten.get("werk_id", ""))
        geraet = str(daten.get("geraet", ""))[:40]
        dateien = daten.get("dateien") or []
        if not re.fullmatch(r"[A-Za-z0-9._-]{1,120}", werk) or not re.fullmatch(r"[A-Za-z0-9._-]{1,40}", geraet):
            raise HTTPException(400, "werk_id/geraet")
        if not (1 <= len(dateien) <= MAX_DATEIEN_PRO_AUFRUF):
            raise HTTPException(400, "dateien")
        stunde = f"{geraet}:{int(time.time() // 3600)}"
        n = (limits.get(stunde) or 0) + len(dateien)
        if n > MAX_PRO_STUNDE:
            raise HTTPException(429, "Limit")
        limits[stunde] = n
        urls = []
        for d in dateien:
            name, ctype, gr = str(d.get("name", "")), str(d.get("ctype", "")), int(d.get("groesse", 0))
            if ctype not in ERLAUBT or not re.fullmatch(r"[A-Za-z0-9._-]{1,80}" , name) or not name.endswith(ERLAUBT[ctype]):
                raise HTTPException(400, "Datei " + name)
            if gr <= 0 or gr > MAX_BYTES[ctype]:
                raise HTTPException(413, "Groesse " + name)
            blob = bucket.blob(f"kuration_in/{werk}/{name}")
            url = blob.generate_signed_url(version="v4", method="PUT", content_type=ctype,
                                           expiration=dt.timedelta(minutes=15))
            urls.append({"name": name, "url": url, "ctype": ctype})
        return {"urls": urls}

    return api
