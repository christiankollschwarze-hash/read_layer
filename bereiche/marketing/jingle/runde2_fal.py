import json, urllib.request, pathlib
env = pathlib.Path(__file__).resolve().parents[3] / ".env"
key = next(l.split("=",1)[1].strip().strip('"\'') for l in env.read_text(encoding="utf-8").splitlines() if l.startswith("FAL.AI_API_KEY="))
P = {
 "1_schluessel": ("Foley sound effect, isolated: a brass key slides into a front door cylinder lock and turns twice, "
    "two crisp metallic clicks of the lock bolt retracting. Close mic, dry, silent background, no music.", 2),
 "3_tuer": ("Foley sound effect, isolated: a heavy old wooden door slowly opens, one long high-pitched squeaky hinge creak "
    "rising in pitch, with a low wooden groan. Close mic, silent background, no music.", 3),
 "4_ballhit": ("Foley sound effect, isolated: one single hit of a small rubber bouncy ball on a hard wooden floor, "
    "a short hollow bright 'pock' sound, nothing else. Close mic, dry, silent background, no music.", 1),
}
for name, (prompt, secs) in P.items():
    for seed in (11, 12, 13):
        body = json.dumps({"prompt": prompt, "seconds_total": secs, "num_inference_steps": 8,
                           "guidance_scale": 9, "seed": seed}).encode()
        req = urllib.request.Request("https://fal.run/fal-ai/stable-audio-25/text-to-audio", body,
              {"Authorization": f"Key {key}", "Content-Type": "application/json"})
        try:
            r = json.load(urllib.request.urlopen(req, timeout=150))
            urllib.request.urlretrieve(r["audio"]["url"], f"runde2/{name}_s{seed}.wav"); print(name, seed, "ok")
        except Exception as e:
            print(name, seed, "FEHLER", getattr(e, "code", ""), str(e)[:120])
