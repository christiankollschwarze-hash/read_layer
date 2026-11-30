import wave, array, math, subprocess, sys
SEED = {"1_aufschliessen":1, "2_klinke":1, "3_tuer_oeffnet":1, "4_ball":1}
if len(sys.argv) > 1:   # z.B. 3=2 4=2
    for a in sys.argv[1:]:
        k, v = a.split("="); SEED = {n: (int(v) if n.startswith(k) else s) for n, s in SEED.items()}
def window(path, thr=-42):
    w = wave.open(path); n=w.getnframes(); sr=w.getframerate(); ch=w.getnchannels()
    a = array.array("h", w.readframes(n)); st = sr//100; on=off=None
    for i in range(0, n-st, st):
        seg = a[i*ch:(i+st)*ch]; r = math.sqrt(sum(x*x for x in seg)/len(seg))/32768
        if r > 0 and 20*math.log10(r) > thr:
            if on is None: on = i/sr
            off = (i+st)/sr
    return max(on-0.03, 0), min(off+0.25, n/sr, on+3.2)
clips = {}
for name, s in SEED.items():
    p = f"bausteine/{name}_s{s}.wav"; on, off = window(p)
    out = f"bausteine/{name}_trim.wav"
    subprocess.run(["ffmpeg","-v","error","-y","-ss",str(on),"-t",str(off-on),"-i",p,
        "-af","afade=t=in:d=0.005,afade=t=out:st=%f:d=0.2"%(off-on-0.2),out], check=True)
    clips[name] = off-on; print(name, f"{off-on:.2f}s")
# Zeitplan: Schloss -> Klinke -> Tuer (Ball setzt ein, wenn die Tuer fast offen ist) -> Jingle auf letztem Aufsetzer
t1 = 0.0; t2 = t1 + clips["1_aufschliessen"] + 0.30; t3 = t2 + clips["2_klinke"] + 0.25
t4 = t3 + clips["3_tuer_oeffnet"]*0.75; t5 = t4 + clips["4_ball"]*0.55
ms = lambda t: int(t*1000)
files = ["1_aufschliessen","2_klinke","3_tuer_oeffnet","4_ball"]; starts=[t1,t2,t3,t4]
cmd = ["ffmpeg","-v","error","-y"]
for f in files: cmd += ["-i", f"bausteine/{f}_trim.wav"]
cmd += ["-i","taella_jingle_v4_isoliert.wav"]
fc = "".join(f"[{i}]adelay={ms(s)}|{ms(s)}[a{i}];" for i,s in enumerate(starts))
fc += f"[4]adelay={ms(t5)}|{ms(t5)}[a4];[a0][a1][a2][a3][a4]amix=inputs=5:normalize=0,alimiter=limit=0.89"
cmd += ["-filter_complex", fc, "-c:a","pcm_s16le","taella_intro_komplett.wav"]
subprocess.run(cmd, check=True); print("Start Jingle bei", round(t5,2), "s")
