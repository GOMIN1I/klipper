"""Отдельный процесс для faster-whisper: python -m klipper.engine.whisper_worker in.wav out.json model lang.
Пишет прогресс в stdout строками 'P <доля>'. Отдельный процесс = чистая отмена и нет конфликта av/opencv."""
from __future__ import annotations

import json
import os
import sys


def main():
    wav, out, model_name, lang, root = sys.argv[1:6]
    import wave

    import numpy as np
    from faster_whisper import WhisperModel

    print("M loading", flush=True)
    threads = max(4, (os.cpu_count() or 8) - 2)
    model = WhisperModel(model_name, device="cpu", compute_type="int8", cpu_threads=threads, download_root=root)
    print("M ready", flush=True)
    with wave.open(wav, "rb") as w:
        audio = np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float32) / 32768.0
    total = len(audio) / 16000
    segs, info = model.transcribe(
        audio, language=None if lang in ("", "auto") else lang, word_timestamps=True, vad_filter=True,
        vad_parameters={"min_silence_duration_ms": 400}, beam_size=1, condition_on_previous_text=False,
    )
    res = []
    for s in segs:
        words = [[round(x.start, 3), round(x.end, 3), x.word.strip(), round(x.probability, 3)] for x in (s.words or [])]
        res.append({"s": round(s.start, 3), "e": round(s.end, 3), "text": s.text.strip(), "words": words})
        print(f"P {min(1.0, s.end / max(total, 1e-6)):.4f}", flush=True)
    with open(out, "w", encoding="utf-8") as f:
        json.dump({"lang": info.language, "segments": res, "model": model_name}, f, ensure_ascii=False)
    print("P 1.0", flush=True)


if __name__ == "__main__":
    main()
