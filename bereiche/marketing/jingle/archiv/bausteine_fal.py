import json, urllib.request, pathlib
env = pathlib.Path(__file__).resolve().parents[3] / ".env"
key = next(l.split("=",1)[1].strip().strip('"\'') for l in env.read_text(encoding="utf-8").splitlines() if l.startswith("FAL.AI_API_KEY="))
P = {
 "1_aufschliessen": ("Sound effect: a metal key is inserted into a door lock and turned, "
    "a solid mechanical lock bolt unlocks with a clear click-clunk. Dry, close mic, quiet room, no music, no voices.", 3),
 "2_klinke": ("Sound effect: a metal door handle is pressed down, a short mechanical latch click and soft spring release. "
    "Dry, close mic, quiet room, no music, no voices.", 2),
 "3_tuer_oeffnet": ("Sound effect: an old wooden door slowly swings open with a long creaking hinge squeak and a low wooden groan. "
    "Quiet room, close mic, no music, no voices.", 4),
 "4_ball": ("Sound effect: a single small rubber ball bouncing on a hard wooden floor in a large empty hall, "
    "four bounces with the gaps between bounces getting shorter, each bounce echoes back from the walls with natural reverb. "
    "No music, no voices.", 4),
}
for name, (prompt, secs) in P.items():
    for seed in (1, 2):
        body = json.dumps({"prompt": prompt, "seconds_total": secs, "num_inference_steps": 8,
                           "guidance_scale": 7, "seed": seed}).encode()
        req = urllib.request.Request("https://fal.run/fal-ai/stable-audio-25/text-to-audio", body,
              {"Authorization": f"Key {key}", "Content-Type": "application/json"})
        try:
            r = json.load(urllib.request.urlopen(req, timeout=150))
            urllib.request.urlretrieve(r["audio"]["url"], f"bausteine/{name}_s{seed}.wav")
            print(name, seed, "ok")
        except Exception as e:
            print(name, seed, "FEHLER", getattr(e, "code", ""), str(e)[:120])
