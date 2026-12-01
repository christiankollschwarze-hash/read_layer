import subprocess
ms=lambda t:int(t*1000)
R="runde3/"
def run(a): subprocess.run(["ffmpeg","-v","error","-y"]+a,check=True)
# Ball: erste 4 Aufsetzer (0.03/0.45/0.83/1.13 s), danach ausblenden, plus Raumhall
run(["-i",R+"spinopel-bouncy-ball-393212.wav","-af",
     "atrim=0:1.45,afade=t=out:st=1.20:d=0.25,apad=pad_dur=1.0,"
     "aecho=0.8:0.7:45|95|160|250:0.40|0.30|0.20|0.12",R+"ball_hall.wav"])
k2="runde2/k2.wav"   # Klinke 2
lock=R+"yodguard-locked-door-1-540169.wav"
for tag,door,dlen in [("A_langsam",R+"yodguard-door-opening-slowly-3-535462.wav",1.03),
                      ("B_knarzen",R+"soundreality-door-opening-2-455061.wav",2.04)]:
    t1=0; t2=1.03+0.25; t3=t2+1.19+0.10; t4=t3+dlen*0.7; t5=t4+1.13-0.02
    ins=[lock,k2,door,R+"ball_hall.wav","taella_jingle_v4_isoliert.wav"]
    fc="".join(f"[{i}]adelay={ms(t)}|{ms(t)}[a{i}];" for i,t in enumerate([t1,t2,t3,t4,t5]))
    fc+="[a0][a1][a2][a3][a4]amix=inputs=5:normalize=0,alimiter=limit=0.89"
    run(sum([["-i",f] for f in ins],[])+["-filter_complex",fc,"-c:a","pcm_s16le",f"taella_intro_v3_{tag}.wav"])
    print(tag,f"Jingle ab {t5:.2f}s")
