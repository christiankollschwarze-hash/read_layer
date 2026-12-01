import wave, array, math, subprocess
def window(path, thr=-42, maxlen=3.2, tail=0.25):
    w = wave.open(path); n=w.getnframes(); sr=w.getframerate(); ch=w.getnchannels()
    a = array.array("h", w.readframes(n)); st=sr//100; on=off=None
    for i in range(0, n-st, st):
        seg=a[i*ch:(i+st)*ch]; r=math.sqrt(sum(x*x for x in seg)/len(seg))/32768
        if r>0 and 20*math.log10(r)>thr:
            if on is None: on=i/sr
            off=(i+st)/sr
    if on is None: return 0, n/sr
    return max(on-0.02,0), min(off+tail, n/sr, on+maxlen)
def trim(src, dst, **kw):
    on, off = window(src, **kw); d = off-on
    subprocess.run(["ffmpeg","-v","error","-y","-ss",str(on),"-t",str(d),"-i",src,
        "-af",f"afade=t=in:d=0.004,afade=t=out:st={max(d-0.15,0)}:d=0.15","-ar","44100","-ac","2",dst], check=True)
    return d
ms = lambda t: int(t*1000)
# Ball: 4 Aufsetzer, Abstaende 0.55/0.40/0.28 s, je leiser, dazu Raumhall
HITS = [(0.00,0),(0.55,-3),(0.95,-6),(1.23,-10)]
for s in (11,12,13):
    hd = trim(f"runde2/4_ballhit_s{s}.wav", f"runde2/ballhit_{s}_trim.wav", maxlen=0.30, tail=0.08)
    cmd=["ffmpeg","-v","error","-y"]+sum([["-i",f"runde2/ballhit_{s}_trim.wav"] for _ in HITS],[])
    fc="".join(f"[{i}]volume={g}dB,adelay={ms(t)}|{ms(t)}[h{i}];" for i,(t,g) in enumerate(HITS))
    fc+="".join(f"[h{i}]" for i in range(len(HITS)))+f"amix=inputs={len(HITS)}:normalize=0,apad=pad_dur=1.2,"
    fc+="aecho=0.8:0.6:60|130|220|340:0.45|0.32|0.22|0.14"
    subprocess.run(cmd+["-filter_complex",fc,f"runde2/ball_{s}.wav"],check=True)
# Komplett-Versionen: Schluessel s, Klinke 2 (alt), Tuer s, Ball s, Jingle
for s in (11,12,13):
    d1=trim(f"runde2/1_schluessel_s{s}.wav","runde2/k1.wav",maxlen=1.8)
    d2=trim("bausteine/2_klinke_s2.wav","runde2/k2.wav")
    d3=trim(f"runde2/3_tuer_s{s}.wav","runde2/k3.wav",maxlen=2.8)
    t1=0; t2=d1+0.35; t3=t2+d2+0.2; t4=t3+d3*0.8; t5=t4+1.23+0.05   # Jingle auf letztem Aufsetzer
    ins=["runde2/k1.wav","runde2/k2.wav","runde2/k3.wav",f"runde2/ball_{s}.wav","taella_jingle_v4_isoliert.wav"]
    cmd=["ffmpeg","-v","error","-y"]+sum([["-i",f] for f in ins],[])
    fc="".join(f"[{i}]adelay={ms(t)}|{ms(t)}[a{i}];" for i,t in enumerate([t1,t2,t3,t4,t5]))
    fc+="[a0][a1][a2][a3][a4]amix=inputs=5:normalize=0,alimiter=limit=0.89"
    subprocess.run(cmd+["-filter_complex",fc,"-c:a","pcm_s16le",f"taella_intro_v2_s{s}.wav"],check=True)
    print(s, f"Schluessel {d1:.2f}s, Tuer {d3:.2f}s, Jingle ab {t5:.2f}s")
