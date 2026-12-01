import json, os, sys, time, requests
from concurrent.futures import ThreadPoolExecutor
HERE = os.path.dirname(os.path.abspath(__file__))
key = None
for line in open(os.path.join(HERE, "..", "..", ".env"), encoding="utf-8"):
    if line.strip().startswith("FAL.AI_API_KEY="):
        key = line.split("=", 1)[1].strip().strip('"\'')
if not key: sys.exit("Key fehlt")
H = {"Authorization": f"Key {key}", "Content-Type": "application/json"}
P = json.load(open(os.path.join(HERE, "prompts.json"), encoding="utf-8"))
SEC = 60
def run(sz):
    body = {"prompt": P["szenen"][sz]["sfx"], "negative_prompt": P["negativ"], "duration": SEC, "seed": 42, "output_format": "wav"}
    t = time.time()
    try:
        r = requests.post("https://fal.run/fal-ai/stable-audio-3/small/sfx/text-to-audio", headers=H, json=body, timeout=170)
        r.raise_for_status()
        a = r.json()["audio"]
        out = os.path.join(HERE, f"{sz}_sa3sfx_60s.wav")
        open(out, "wb").write(requests.get(a["url"], timeout=120).content)
        return f"OK {sz} {time.time()-t:.0f}s"
    except Exception as e:
        return f"ERR {sz}: {str(e)[:200]}"
with ThreadPoolExecutor(3) as ex:
    for x in ex.map(run, P["szenen"]): print(x, flush=True)
