"""MMS_FA-Aligner (torchaudio) – gemeinsam fuer 510 (Schnitt), 520 (Raender) und 530 (Wortzeiten), lokal und auf Modal
(gpu_fa/schnitt_modal.py, READLAYER_FA_DEVICE=cuda). Bewusst ohne Pipeline-Importe, damit das Modal-Image schlank bleibt.
(Phase 2, 03.11.2026: aus pipeline/s530_wortzeiten.py herausgeloest.)
"""
import os

import numpy as np


class Aligner:
    """Laedt das Modell EINMAL und richtet dann Schnipsel fuer Schnipsel aus."""

    def __init__(self):
        import torch
        import torchaudio
        from torchaudio.pipelines import MMS_FA as bundle

        self.torch = torch
        self.torchaudio = torchaudio
        # 15.10.2026: READLAYER_FA_DEVICE=cuda (Modal-GPU), sonst CPU wie bisher
        self.dev = os.environ.get("READLAYER_FA_DEVICE", "cpu")
        print(f"[FA] lade MMS_FA ({self.dev}) ...")
        self.model = bundle.get_model().to(self.dev)
        self.tokenizer = bundle.get_tokenizer()
        self.aligner = bundle.get_aligner()
        self.sr = bundle.sample_rate
        # Zeichenvorrat des Modells -- alles andere kann nicht ausgerichtet werden
        try:
            self.zeichen = set(bundle.get_dict().keys())
        except Exception:
            self.zeichen = set("abcdefghijklmnopqrstuvwxyz'")
        print(f"[FA] bereit (Zielrate {self.sr} Hz)")

    def _laden(self, pfad):
        """Liest den Schnipsel direkt mit dem wave-Modul.
        NICHT torchaudio.load verwenden: neuere torchaudio-Versionen leiten das
        auf TorchCodec um und scheitern ohne dieses Zusatzpaket. Die Schnipsel
        aus 500/510/520 sind schlichte 16-Bit-PCM-WAVs -- dafuer genuegt die
        Standardbibliothek. Das Resampling unten ist reine Tensor-Rechnung und
        von der Umleitung nicht betroffen."""
        import wave
        with wave.open(str(pfad), "rb") as w:
            sr = w.getframerate()
            nch = w.getnchannels()
            sw = w.getsampwidth()
            roh = w.readframes(w.getnframes())
        if sw != 2:
            raise ValueError(f"erwarte 16-Bit-PCM, gefunden {sw * 8} Bit")
        x = np.frombuffer(roh, dtype="<i2").astype("float32") / 32768.0
        if nch > 1:
            x = x.reshape(-1, nch).mean(axis=1)
        wav = self.torch.from_numpy(x).unsqueeze(0)
        if sr != self.sr:
            wav = self.torchaudio.functional.resample(wav, sr, self.sr)
        return wav

    fenster = False              # True (Stage 500 neu, ganze Bloecke): lange Aufnahmen in Fenstern rechnen
    FENSTER_S, RAND_S = 20, 2    # der Speicherbedarf waechst sonst quadratisch (3 min = mehrere GB)

    def _emission(self, model, wav, dev):
        n, w = wav.shape[1], self.FENSTER_S * self.sr
        if not self.fenster or n <= 2 * w:
            with self.torch.inference_mode():
                emission, _ = model(wav.to(dev))
            return emission
        # Fenster mit Rand auf beiden Seiten; der Rand gibt dem Modell Zusammenhang und wird verworfen. Ausgerichtet
        # wird danach ueber die ganze Aufnahme, es entsteht also keine Naht im Text.
        r, schritt, teile = self.RAND_S * self.sr, 320, []     # 320 Werte (20 ms) je Rasterpunkt des Modells
        for a in range(0, n - n % w if n % w else n, w):
            letzt = a + 2 * w > n
            a0, b0 = max(0, a - r), n if letzt else a + w + r
            with self.torch.inference_mode():
                em, _ = model(wav[:, a0:b0].to(dev))
            von = (a - a0) // schritt
            teile.append(em[:, von:] if letzt else em[:, von:von + w // schritt])
            if letzt:
                break
        return self.torch.cat(teile, dim=1)

    def _rechnen(self, wav, text):
        """-> (emission, spans). GPU-Speicher voll (28.11.2026: Fish-Modal, SGLang belegt ~79 GB der H100):
        Cache leeren und noch einmal, sonst dieser Schnipsel auf der CPU statt Abbruch des ganzen Laufs."""
        try:
            emission = self._emission(self.model, wav, self.dev)
        except self.torch.cuda.OutOfMemoryError:
            self.torch.cuda.empty_cache()
            try:
                emission = self._emission(self.model, wav, self.dev)
            except self.torch.cuda.OutOfMemoryError:
                self.torch.cuda.empty_cache()
                if getattr(self, "_cpu_model", None) is None:
                    from torchaudio.pipelines import MMS_FA as bundle
                    print("[FA] GPU-Speicher voll -> Rueckfall CPU", flush=True)
                    self._cpu_model = bundle.get_model()       # frisch auf der CPU (Kopie wuerde erst GPU belegen)
                self.oom_cpu = getattr(self, "oom_cpu", 0) + 1
                emission = self._emission(self._cpu_model, wav, "cpu")
        with self.torch.inference_mode():
            # MMS_FA-Aligner liefert direkt die Liste der Wort-Spans (kein Tupel)
            spans = self.aligner(emission[0], self.tokenizer(text))
        if isinstance(spans, tuple):
            spans = spans[0]
        return emission, spans

    def ausrichten(self, pfad, woerter, mit_guete=False):
        """woerter = Liste von Lautwoertern (str). Gibt [(t0,t1)] je Wort zurueck,
        None fuer Woerter, die das Modell nicht darstellen kann."""
        brauchbar = [i for i, w in enumerate(woerter)
                     if w and all(c in self.zeichen for c in w)]
        if not brauchbar:
            return [None] * len(woerter)

        text = [woerter[i] for i in brauchbar]
        wav = self._laden(pfad)
        emission, spans = self._rechnen(wav, text)

        # Zeitachse: Emissionsraster -> Sekunden
        faktor = wav.shape[1] / emission.shape[1]
        ergebnis = [None] * len(woerter)
        for pos, sp in zip(brauchbar, spans):
            t0 = faktor * sp[0].start / self.sr
            t1 = faktor * sp[-1].end / self.sr
            if t1 > t0:
                ergebnis[pos] = (t0, t1)
                if mit_guete:                              # mittlere Trefferwahrscheinlichkeit der Laute (0..1)
                    n = sum(q.end - q.start for q in sp) or 1
                    ergebnis[pos] += (sum(q.score * (q.end - q.start) for q in sp) / n,)
        return ergebnis


_Aligner = Aligner
