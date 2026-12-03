"""Речь → слова с таймингами. faster-whisper в отдельном процессе, кэш по хэшу аудио.
Если рядом с фильмом есть .srt/.ass или в файле есть дорожка субтитров — берём их (быстрее и точнее)."""
from __future__ import annotations

import json
import logging
import re
import subprocess
import sys
from pathlib import Path

from .. import paths
from . import media

log = logging.getLogger("klipper.transcribe")

MODELS = {"small": "~0,5 ГБ", "medium": "~1,5 ГБ", "large-v3-turbo": "~1,6 ГБ", "base": "~0,15 ГБ", "tiny": "~75 МБ"}


def model_present(name: str) -> bool:
    return any(paths.WHISPER_MODELS.glob(f"models--Systran--faster-whisper-{name}/snapshots/*/model.bin")) or \
        any(paths.WHISPER_MODELS.glob(f"models--*{name}*/snapshots/*/model.bin"))


def transcribe(wav: Path, model: str = "small", lang: str = "ru", ctx=None, frac=(0.0, 1.0)) -> dict:
    """-> {"lang", "segments": [{s,e,text,words:[[s,e,w,p]]}]}"""
    key = media.file_hash(wav, f"{model}|{lang}")
    cache = paths.TRANSCRIPTS / f"{key}.json"
    if cache.exists():
        return json.loads(cache.read_text(encoding="utf-8"))
    if ctx and not model_present(model):
        ctx.progress(f"Скачиваю модель распознавания речи «{model}» ({MODELS.get(model, '')}, один раз)", frac[0])
    tmp = cache.with_suffix(".part")
    cmd = [sys.executable, "-m", "klipper.engine.whisper_worker", str(wav), str(tmp), model, lang or "auto",
           str(paths.WHISPER_MODELS)]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, cwd=str(paths.ROOT), encoding="utf-8", errors="replace")
    try:
        for line in p.stdout:
            if ctx is None:
                continue
            if ctx.cancel.is_set():
                p.kill()
                ctx.check()
            if line.startswith("P "):
                f = float(line[2:])
                ctx.progress("Слушаю речь", frac[0] + (frac[1] - frac[0]) * f)
            elif line.startswith("M ready"):
                ctx.progress("Слушаю речь", frac[0])
        p.wait()
    finally:
        if p.poll() is None:
            p.kill()
    if p.returncode != 0 or not tmp.exists():
        err = (p.stderr.read() or "")[-500:]
        log.error("whisper failed: %s", err)
        from ..jobs import UserError
        if "huggingface" in err.lower() or "connection" in err.lower():
            raise UserError("Не получилось скачать модель распознавания речи. Проверь интернет и попробуй ещё раз")
        raise UserError("Распознавание речи не сработало. Подробности в журнале (Сообщить о проблеме)")
    tmp.rename(cache)
    return json.loads(cache.read_text(encoding="utf-8"))


# --- готовые субтитры ----------------------------------------------------------------------------
TS = re.compile(r"(\d+):(\d{2}):(\d{2})[,.](\d{1,3})")


def _t(m) -> float:
    h, mi, s, ms = m.groups()
    return int(h) * 3600 + int(mi) * 60 + int(s) + int(ms.ljust(3, "0")) / 1000


def _clean(text: str) -> str:
    text = re.sub(r"\{[^}]*\}", "", text)          # ASS-теги
    text = re.sub(r"<[^>]+>", "", text)            # html-теги
    text = text.replace("\\N", " ").replace("\\n", " ")
    return re.sub(r"\s+", " ", text).strip()


def parse_srt(text: str) -> list[tuple[float, float, str]]:
    out = []
    for block in re.split(r"\n\s*\n", text.replace("\r", "")):
        lines = block.strip().split("\n")
        for i, ln in enumerate(lines):
            if "-->" in ln:
                a, b = ln.split("-->")
                ma, mb = TS.search(a), TS.search(b)
                if ma and mb:
                    out.append((_t(ma), _t(mb), _clean(" ".join(lines[i + 1:]))))
                break
    return [c for c in out if c[2]]


def parse_ass(text: str) -> list[tuple[float, float, str]]:
    out = []
    rx = re.compile(r"(\d+):(\d{2}):(\d{2})\.(\d{2})")
    for ln in text.splitlines():
        if not ln.startswith("Dialogue:"):
            continue
        parts = ln.split(",", 9)
        if len(parts) < 10:
            continue
        ma, mb = rx.match(parts[1].strip()), rx.match(parts[2].strip())
        if not ma or not mb:
            continue
        ta = int(ma[1]) * 3600 + int(ma[2]) * 60 + int(ma[3]) + int(ma[4]) / 100
        tb = int(mb[1]) * 3600 + int(mb[2]) * 60 + int(mb[3]) + int(mb[4]) / 100
        t = _clean(parts[9])
        if t:
            out.append((ta, tb, t))
    return sorted(out)


def cues_to_transcript(cues: list[tuple[float, float, str]], lang: str = "") -> dict:
    """Реплики → псевдо-слова: время реплики делим по длине слов."""
    segs = []
    for a, b, text in cues:
        ws = text.split()
        if not ws or b <= a:
            continue
        total = sum(len(w) + 1 for w in ws)
        t = a
        words = []
        for w in ws:
            d = (b - a) * (len(w) + 1) / total
            words.append([round(t, 3), round(t + d, 3), w, 1.0])
            t += d
        segs.append({"s": a, "e": b, "text": text, "words": words})
    return {"lang": lang, "segments": segs, "model": "subs"}


def from_subtitles(video: Path) -> dict | None:
    from . import sources
    side = sources.side_subtitles(video)
    if side:
        raw = side.read_text(encoding="utf-8", errors="replace")
        cues = parse_ass(raw) if side.suffix.lower() in (".ass", ".ssa") else parse_srt(raw)
        if len(cues) > 5:
            return cues_to_transcript(cues)
    tracks = media.subtitle_tracks(video)
    if tracks:
        pick = next((t for t in tracks if t["lang"] in ("rus", "ru")), tracks[0])
        out = paths.TEMP / f"subs_{media.file_hash(video)}.srt"
        if not out.exists():
            try:
                media.ffmpeg("-i", str(video), "-map", f"0:{pick['index']}", "-c:s", "srt", str(out), timeout=300)
            except Exception:  # noqa: BLE001
                return None
        cues = parse_srt(out.read_text(encoding="utf-8", errors="replace"))
        if len(cues) > 5:
            return cues_to_transcript(cues, pick["lang"])
    return None


def words_in(tr: dict, a: float, b: float) -> list[list]:
    out = []
    for s in tr.get("segments", []):
        if s["e"] < a or s["s"] > b:
            continue
        for w in s["words"]:
            if w[1] > a and w[0] < b:
                out.append(w)
    return out


def text_in(tr: dict, a: float, b: float) -> str:
    return " ".join(w[2] for w in words_in(tr, a, b)).strip()
