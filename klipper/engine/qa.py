"""Самопроверка готовых клипов по чек-листу (klipper/playbook.json).

Проверяет не «что мы собирались сделать», а то, что реально получилось: берёт кадры из готового mp4 и сверяет с
настройками пользователя и записью EDIT. Если выбор пользователя не дошёл до картинки — это видно сразу.
    python -m klipper.cli check <папка с клипами | --last>
"""
from __future__ import annotations

import json
import logging
import re
import subprocess
import tempfile
import time
from pathlib import Path

import numpy as np

from .. import paths
from . import headline, media

log = logging.getLogger("klipper.qa")
PLAYBOOK = Path(__file__).resolve().parent.parent / "playbook.json"
NO_HOOK_PRESETS = ("epic", "music_cut", "react")      # у них названия нет по дизайну (docs/TITLE_AND_LAYOUT_RULES.md)


def playbook() -> dict:
    try:
        return json.loads(PLAYBOOK.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"checklist": [], "title_examples": {}, "commands": {}}


def _frame(path: Path, t: float, size=(270, 480)):
    """Кадр клипа → numpy (h, w, 3) uint8 или None."""
    from PIL import Image
    with tempfile.TemporaryDirectory() as d:
        out = Path(d) / "f.png"
        r = subprocess.run([paths.FFMPEG, "-hide_banner", "-loglevel", "error", "-nostdin", "-y", "-ss", f"{t:.2f}",
                            "-i", str(path), "-frames:v", "1", "-vf", f"scale={size[0]}:{size[1]}", str(out)],
                           capture_output=True, timeout=60)
        if r.returncode != 0 or not out.exists():
            return None
        return np.asarray(Image.open(out).convert("RGB"))


def _mean_volume(path: Path) -> float | None:
    r = subprocess.run([paths.FFMPEG, "-hide_banner", "-nostdin", "-t", "12", "-i", str(path), "-vn", "-af",
                        "volumedetect", "-f", "null", "-"], capture_output=True, timeout=60)
    m = re.search(r"mean_volume:\s*(-?[\d.]+) dB", r.stderr.decode("utf-8", "replace"))
    return float(m.group(1)) if m else None


def _corr(a: np.ndarray, b: np.ndarray) -> float:
    """Похожесть двух областей (по яркости, после уменьшения): 1 — одно и то же, около 0 — разное."""
    from PIL import Image

    def prep(x):
        g = Image.fromarray(x).convert("L").resize((32, 32))
        v = np.asarray(g, dtype=np.float32).ravel()
        return (v - v.mean()) / (v.std() + 1e-6)

    return float(np.dot(prep(a), prep(b)) / 1024.0)


def _item(cid: str, name: str, ok: bool, detail: str = "", fix: str = "") -> dict:
    return {"id": cid, "name": name, "ok": bool(ok), "detail": detail, "fix": "" if ok else fix}


def wants_footage(clip: dict, settings: dict | None) -> bool:
    plan = ((clip.get("edit") or {}).get("plan") or {})
    s = settings or {}
    return bool(plan.get("footage") or plan.get("user_footage")
                or (clip.get("mode") in ("video", "film") and s.get("v_split") and not (clip.get("edit") or {}).get("plan")))


def check_clip(clip: dict, settings: dict | None = None) -> dict:
    """-> {"ok": bool, "checks": [...], "failed": [id...], "at": ts}. Быстро: 3 кадра + пара вызовов ffprobe/ffmpeg."""
    s = settings or {}
    f = Path(clip.get("file") or "")
    edit = clip.get("edit") or {}
    checks: list[dict] = []
    if not f.exists() or f.stat().st_size < 200_000:
        checks.append(_item("file", "Файл целый", False, "файла нет или он пустой", "перерендерить клип"))
        return {"ok": False, "checks": checks, "failed": ["file"], "at": time.time()}
    w, h, dur = media.probe_video(f)
    ok_file = h > 0 and abs(w / h - 9 / 16) < 0.02 and 15 <= dur <= 95
    checks.append(_item("file", "Файл целый", ok_file, f"{w}×{h}, {dur:.0f} с", "кадр должен быть 9:16, длина 15–95 с"))
    vol = _mean_volume(f) if media.has_audio(f) else None
    checks.append(_item("audio", "Звук есть", vol is not None and vol > -60,
                        "нет звука" if vol is None else f"средняя громкость {vol:.0f} дБ", "проверить источник звука"))
    t1, t2, t3 = min(1.6, dur * 0.1), dur * 0.5, dur * 0.5 + 1.0
    fa, fb, fc = _frame(f, t1), _frame(f, t2), _frame(f, t3)
    if fa is None or fb is None or fc is None:
        checks.append(_item("layout", "Кадры читаются", False, "не удалось достать кадры", "перерендерить клип"))
        return {"ok": False, "checks": checks, "failed": [c["id"] for c in checks if not c["ok"]], "at": time.time()}
    H = fb.shape[0]
    # --- название -------------------------------------------------------------------------------------
    preset = (edit.get("preset") or (clip.get("montage") or {}).get("preset") or "")
    expect_title = bool(edit) and preset not in NO_HOOK_PRESETS and s.get("top_mode", "auto") != "off" \
        and ("hook" in edit or not edit.get("plan"))
    if edit and preset not in NO_HOOK_PRESETS:
        text = ((edit.get("hook") or {}).get("text") or "").strip()
        speech = " ".join(str(x[2]) for x in (clip.get("words") or []))
        if s.get("top_mode", "auto") == "off":
            checks.append(_item("title", "Название на экране", True, "выключено в настройках"))
        else:
            ok_txt, why = headline.title_ok(text, speech)
            band = fa[int(H * 0.09):int(H * 0.19), int(fa.shape[1] * 0.1):int(fa.shape[1] * 0.9)]
            white = float((band.min(axis=2) > 225).mean())
            plate = white > 0.2
            checks.append(_item("title", "Название на экране", ok_txt and plate,
                                f"«{text}»" + ("" if ok_txt else f" — {why}") + ("" if plate else " — плашки в кадре не видно"),
                                "headline.make → titles.fallback_hook; перерисовать плашку"))
    elif expect_title:
        checks.append(_item("title", "Название на экране", False, "в EDIT нет названия", "перерисовать плашку"))
    # --- нет дубля лица ---------------------------------------------------------------------------------
    top, bot = fb[int(H * 0.22):int(H * 0.47)], fb[int(H * 0.55):int(H * 0.80)]
    dup = _corr(top, bot)
    checks.append(_item("layout", "Нет дубля лица", dup < 0.82, f"сходство верха и низа {dup:.2f}",
                        "кадр «видео + футаж» или одно видео на весь кадр"))
    # --- футаж ---------------------------------------------------------------------------------------------
    if wants_footage(clip, s):
        moving = float(np.abs(fb[int(H * 0.55):].astype(np.int16) - fc[int(H * 0.55):].astype(np.int16)).mean())
        plan = edit.get("plan") or {}
        ok_f = bool(plan.get("footage")) and dup < 0.82 and moving > 1.5
        why = []
        if not plan.get("footage"):
            why.append("в EDIT кадр не «футаж»")
        if moving <= 1.5:
            why.append("низ кадра не движется")
        checks.append(_item("footage", "Футаж, который выбрал пользователь", ok_f,
                            "; ".join(why) or f"нижняя половина движется ({moving:.1f}), выбрано: {s.get('anim') or plan.get('anim') or 'авто'}",
                            "montage.user_choice: выбор пользователя сильнее пресета"))
    # --- субтитры ------------------------------------------------------------------------------------------
    if edit and clip.get("words") and s.get("v_subtitles", s.get("subtitles", True)):
        checks.append(_item("subs", "Субтитры на месте", bool(edit.get("subs")), f"{len(edit.get('subs') or [])} слов(а) в EDIT",
                            "не менять оформление; проверить, что речь распознана"))
    failed = [c["id"] for c in checks if not c["ok"]]
    return {"ok": not failed, "checks": checks, "failed": failed, "at": time.time()}


def summary(res: dict) -> str:
    lines = []
    for c in res["checks"]:
        mark = "✓" if c["ok"] else "✗"
        lines.append(f"  {mark} {c['name']}: {c['detail']}" + ("" if c["ok"] else f"   → {c['fix']}"))
    return "\n".join(lines)


def check_files(folder: Path, settings: dict | None = None) -> list[tuple[str, dict]]:
    """По папке с клипами: берёт сохранённые записи клипов из базы (с EDIT) и проверяет каждый."""
    from ..store import get as store
    cut = store().cut(str(folder)) or {}
    out = []
    for c in cut.get("clips") or []:
        out.append((Path(c["file"]).name, check_clip(c, settings)))
    return out
