import sys, os, io, wave
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "../../..")))
os.chdir(sys.path[0])
for l in open(".env", encoding="utf-8"):
    if "=" in l and not l.lstrip().startswith("#"):
        k, v = l.split("=", 1); os.environ.setdefault(k.strip(), v.strip().strip("\"\x27"))
from pipeline import tts_client
VOICE = "voice_it1p6zf9gj70"   # herr_b
STYLE = ("Warm, deep storyteller voice with an encouraging, inviting, uplifting tone, a gentle smile in the voice. "
         "Brand name spoken clearly, short pause, then the claim with a lift of anticipation, rising warmly on 'books' "
         "and landing softly and fully on 'life', letting the final word ring out. Unhurried, no theatrics.")
TAKES = {"d_Tella_1": "Tella. ... Bringing books to life!", "d_Tella_2": "Tella. ... Bringing books to life!",
         "e_Taella_1": "Ta-ella. ... Bringing books to life!", "e_Taella_2": "Ta-ella. ... Bringing books to life!"}
for name, text in TAKES.items():
    try:
        audio = tts_client._gemini_call(text, STYLE, VOICE, "audio/wav", "en-GB")
        out = f"bereiche/marketing/jingle/claim/claim_herr_b_{name}.wav"
        if audio[:4] != b"RIFF":
            with wave.open(out, "wb") as w:
                w.setnchannels(1); w.setsampwidth(2); w.setframerate(24000); w.writeframes(audio)
        else:
            open(out, "wb").write(audio)
        print(name, "ok", len(audio))
    except Exception as e:
        print(name, "FEHLER", str(e)[:300])
