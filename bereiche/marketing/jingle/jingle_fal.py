import json, sys, urllib.request, pathlib
env = pathlib.Path(__file__).resolve().parents[3] / ".env"
key = next(l.split("=",1)[1].strip().strip('"\'') for l in env.read_text(encoding="utf-8").splitlines() if l.startswith("FAL.AI_API_KEY="))
PROMPT = ("Sonic logo, 6 seconds. A quiet room, a wooden door opens with a soft latch click "
          "and gentle hinge creak. A small rubber ball bounces in on a wooden floor, "
          "four bounces getting faster and quieter, the last bounce lands together with "
          "a single bright marimba note that rings out softly. Dry, close mic, intimate, minimal.")
for seed in range(1, 7):
    body = json.dumps({"prompt": PROMPT, "seconds_total": 8, "num_inference_steps": 8,
                       "guidance_scale": 7, "seed": seed}).encode()
    req = urllib.request.Request("https://fal.run/fal-ai/stable-audio-25/text-to-audio", body,
          {"Authorization": f"Key {key}", "Content-Type": "application/json"})
    try:
        r = json.load(urllib.request.urlopen(req, timeout=150))
        urllib.request.urlretrieve(r["audio"]["url"], f"taella_jingle_kombi_seed{seed}.wav")
        print(seed, "ok")
    except Exception as e:
        print(seed, "FEHLER", type(e).__name__, getattr(e, "code", ""), str(e)[:150]); break
