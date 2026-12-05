"""Сборка видео квиза: кадры шаблона (RGBA) поверх фона + синтезированные звуки (+ тихая музыка) → mp4 1080×1920."""
from __future__ import annotations

import logging
import random
import subprocess
import tempfile
from pathlib import Path

from .. import paths
from . import bg as BG
from . import draw as D
from . import sound as S
from .templates import TEMPLATES

log = logging.getLogger("klipper.quiz")


def build(spec: dict):
    fmt = spec.get("format") or "english"
    if fmt not in TEMPLATES:
        raise ValueError(f"Неизвестный формат квиза: {fmt}")
    tpl = TEMPLATES[fmt](spec)
    n = len(tpl.qs)
    if n == 0:
        raise ValueError("Заполни хотя бы один вопрос: текст, варианты и верный ответ")
    if fmt == "persona" and len(tpl.results) < 2:
        raise ValueError("Для теста нужна расшифровка: что значит «больше А», «больше Б»…")
    return tpl


def _music(spec: dict, seed: int) -> Path | None:
    if not spec.get("music", True):
        return None
    try:
        from .. import music
        items = (music.catalog({}) or {}).get("items") or []
        if not items:                       # каталог пуст — подтягиваем музыку из папки пользователя
            music.ensure_default_library()
            items = (music.catalog({}) or {}).get("items") or []
    except Exception:  # noqa: BLE001
        return None
    want = spec.get("music_id")
    pool = [t for t in items if t.get("id") == want] if want and want != "auto" else []
    if not pool:
        calm = [t for t in items if (t.get("energy") or 0.5) <= 0.65]
        pool = calm or items
    for t in random.Random(seed).sample(pool, min(len(pool), 6)):
        p = Path(t.get("path") or "")
        if p.exists():
            return p
    return None


def render(spec: dict, out: Path, progress=None, seed: int | None = None) -> dict:
    """Рендерит квиз в out. progress(frac 0..1, текст). Возвращает {file, thumb, duration, music}."""
    seed = seed if seed is not None else random.randint(1, 10 ** 6)
    tpl = build(spec)
    dur = tpl.duration
    fps = D.FPS
    out.parent.mkdir(parents=True, exist_ok=True)
    tmpd = Path(tempfile.mkdtemp(prefix="quiz_", dir=paths.TEMP))
    wav = tmpd / "sfx.wav"
    mix = S.Mix(dur)
    tpl.sounds(mix)
    mix.write(wav)
    mus = _music(spec, seed)

    cmd = [paths.FFMPEG, "-hide_banner", "-loglevel", "error", "-nostdin", "-y"]
    dark = "drawbox=x=0:y=0:w=iw:h=ih:c=black@0.42:t=fill"
    if spec.get("format", "english") == "english":
        kind, src = BG.pick(spec, seed)
        if kind == "video":
            cmd += ["-stream_loop", "-1", "-i", str(src)]
            vf = f"[0:v]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,fps={fps},setsar=1,eq=saturation=1.05,{dark}[bg]"
        else:
            cmd += ["-loop", "1", "-framerate", str(fps), "-i", str(src)]
            vf = (f"[0:v]scale=1188:2112,crop=1080:1920:x='(iw-ow)*(0.15+0.7*t/{dur:.2f})':y='(ih-oh)*(0.6-0.4*t/{dur:.2f})',"
                  f"setsar=1,drawbox=x=0:y=0:w=iw:h=ih:c=black@{0.33 if src.parent != BG.photos_dir() else 0.47}:t=fill[bg]")
    else:
        cmd += ["-f", "lavfi", "-i", f"color=c=black:s=1080x1920:r={fps}"]
        vf = "[0:v]null[bg]"
    cmd += ["-f", "rawvideo", "-pix_fmt", "rgba", "-s", "1080x1920", "-r", str(fps), "-i", "-", "-i", str(wav)]
    af = "[2:a]aformat=sample_rates=44100:channel_layouts=stereo,lowpass=f=6000,volume=0.8[s]"
    if mus:
        cmd += ["-stream_loop", "-1", "-i", str(mus)]
        vol = float(spec.get("music_volume") or 0.24)
        af += (f";[3:a]aformat=sample_rates=44100:channel_layouts=stereo,volume={vol:.3f},"
               f"afade=t=in:d=0.6,afade=t=out:st={max(0, dur - 1.6):.2f}:d=1.5[m];[s][m]amix=inputs=2:normalize=0:duration=first,loudnorm=I=-15:TP=-2:LRA=9[a]")
    else:
        af += ";[s]loudnorm=I=-15:TP=-2:LRA=9[a]"
    cmd += ["-filter_complex", f"{vf};[bg][1:v]overlay=0:0:format=auto,format=yuv420p[v];{af}",
            "-map", "[v]", "-map", "[a]", "-t", f"{dur:.3f}", "-r", str(fps),
            "-c:v", "libx264", "-preset", "medium", "-crf", "19", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(out)]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    total = int(dur * fps)
    try:
        for k in range(total):
            fr = tpl.frame(k / fps)
            if fr.mode != "RGBA":
                fr = fr.convert("RGBA")
            proc.stdin.write(fr.tobytes())
            if progress and k % 15 == 0:
                progress(k / total, "Рисую кадры")
        proc.stdin.close()
    except BrokenPipeError:
        pass
    err = proc.stderr.read().decode("utf-8", "replace")
    if proc.wait() != 0:
        raise RuntimeError("ffmpeg: " + err[-600:])
    thumb = out.with_suffix(".jpg")
    subprocess.run([paths.FFMPEG, "-hide_banner", "-loglevel", "error", "-y", "-ss", f"{tpl.thumb_t:.2f}", "-i", str(out),
                    "-frames:v", "1", "-q:v", "3", str(thumb)], capture_output=True)
    ad_at = None
    if spec.get("ad_on") and spec.get("ad_file") and Path(spec["ad_file"]).exists():
        if progress:
            progress(0.97, "Вставляю рекламу")
        ad_at = ad_point(tpl)
        if ad_at is not None:
            dur = insert_ad(out, spec, ad_at, tmpd)
    for p in tmpd.iterdir():
        p.unlink(missing_ok=True)
    tmpd.rmdir()
    if progress:
        progress(1.0, "Готово")
    return {"file": str(out), "thumb": str(thumb), "duration": round(dur, 2), "music": mus.name if mus else "", "ad_at": ad_at}


def ad_point(tpl, min_t: float = 12.0) -> float | None:
    """Стык вопросов ближе всего к середине ролика, не раньше min_t секунд и не в последние 8 секунд."""
    ok = [b for b in getattr(tpl, "breaks", []) if min_t <= b <= tpl.duration - 8]
    if not ok:
        return None
    return min(ok, key=lambda b: abs(b - tpl.duration / 2))


def _ad_layer(spec: dict, tmpd: Path) -> Path | None:
    """Подпись рекламы («Реклама. …, erid») картинкой — рисуем шрифтом Клиппера, без зависимостей ffmpeg."""
    from PIL import Image, ImageDraw
    lab = str(spec.get("ad_label") or "").strip()
    if not lab:
        return None
    f = D.font("sans", 30, "semibold")
    lines = D.wrap(lab, f, 960, 2)
    h = int(D.block_h(lines, f) + 24)
    im = Image.new("RGBA", (1080, h), (0, 0, 0, 0))
    D.text_block(ImageDraw.Draw(im), lines, f, 540, 12, (255, 255, 255, 210), align="center")
    p = tmpd / "adlabel.png"
    im.save(p)
    return p


def insert_ad(out: Path, spec: dict, at: float, tmpd: Path) -> float:
    """Кадр в точке at замирает (слегка затемнён), поверх — реклама на ad_seconds секунд (видео — своей длины, до 15 с),
    потом ролик идёт дальше. Возвращает новую длину."""
    from ..engine import media
    ad = Path(spec["ad_file"])
    kind = media.media_kind(str(ad))
    if kind == "still":
        dur_ad = max(1.0, min(10.0, float(spec.get("ad_seconds") or 4)))
        ad_in = ["-loop", "1", "-framerate", "30", "-t", f"{dur_ad:.2f}", "-i", str(ad)]
    else:
        dur_ad = max(1.0, min(15.0, media.duration(str(ad)) or float(spec.get("ad_seconds") or 4)))
        ad_in = ["-t", f"{dur_ad:.2f}", "-i", str(ad)]
    has_aud = kind == "video" and media.has_audio(str(ad))
    size = max(30, min(100, int(spec.get("ad_size") or 86))) / 100
    w = int(1080 * size) // 2 * 2
    y = max(0, min(100, float(spec.get("ad_y") or 46))) / 100
    label = _ad_layer(spec, tmpd)
    src = tmpd / "noad.mp4"
    out.replace(src)
    total = media.duration(str(src))
    cmd = [paths.FFMPEG, "-hide_banner", "-loglevel", "error", "-nostdin", "-y", "-i", str(src), *ad_in]
    if label:
        cmd += ["-loop", "1", "-framerate", "30", "-t", f"{dur_ad:.2f}", "-i", str(label)]
    fc = (f"[0:v]split=3[v0][v1][v2];[v0]trim=0:{at:.3f},setpts=PTS-STARTPTS[a];"
          f"[v1]trim={at:.3f}:{at + 0.04:.3f},setpts=PTS-STARTPTS,tpad=stop_mode=clone:stop_duration={dur_ad:.2f},"
          f"trim=0:{dur_ad:.3f},drawbox=x=0:y=0:w=iw:h=ih:c=black@0.55:t=fill,boxblur=6[fz];"
          f"[1:v]scale={w}:-2,format=rgba,fade=t=in:d=0.25:alpha=1,setpts=PTS-STARTPTS[ad];"
          f"[fz][ad]overlay=x=(W-w)/2:y=(H-h)*{y:.3f}:shortest=0:eof_action=pass[fa];")
    if label:
        fc += "[fa][2:v]overlay=x=0:y=H-h-330[fb];"
    else:
        fc += "[fa]null[fb];"
    fc += (f"[v2]trim={at:.3f},setpts=PTS-STARTPTS[b];[a][fb][b]concat=n=3:v=1:a=0,fps=30,format=yuv420p[v];"
           f"[0:a]asplit=2[x0][x1];[x0]atrim=0:{at:.3f},asetpts=PTS-STARTPTS,afade=t=out:st={max(0, at - 0.3):.2f}:d=0.3[aa];"
           f"[x1]atrim={at:.3f},asetpts=PTS-STARTPTS,afade=t=in:d=0.3[ab];")
    vol = max(5, min(100, int(spec.get("ad_volume") or 60))) / 100
    if has_aud:
        fc += f"[1:a]aformat=sample_rates=44100:channel_layouts=stereo,volume={vol:.2f},apad,atrim=0:{dur_ad:.3f}[am];"
    else:
        fc += f"anullsrc=r=44100:cl=stereo,atrim=0:{dur_ad:.3f}[am];"
    fc += "[aa][am][ab]concat=n=3:v=0:a=1[aout]"
    cmd += ["-filter_complex", fc, "-map", "[v]", "-map", "[aout]", "-c:v", "libx264", "-preset", "medium", "-crf", "19",
            "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(out)]
    r = subprocess.run(cmd, capture_output=True)
    if r.returncode != 0:
        src.replace(out)                   # реклама не встала — оставляем ролик без неё, но не ломаем
        log.warning("quiz ad: %s", r.stderr.decode("utf-8", "replace")[-400:])
        return total
    return total + dur_ad


def preview(spec: dict, t: float | None = None) -> "Image.Image":
    """Один кадр (по умолчанию — момент для обложки) с фоном, для предпросмотра в окне раздела."""
    from PIL import Image, ImageEnhance
    tpl = build(spec)
    t = tpl.thumb_t if t is None else max(0.0, min(tpl.duration - 0.05, float(t)))
    fr = tpl.frame(t)
    if spec.get("format", "english") != "english":
        return fr.convert("RGB")
    want = str(spec.get("bg") or "auto")
    if want in ("auto", "photos") and BG.photos():
        kind, src = "image", BG.photos()[0]
    elif want in ("auto", "photos"):
        kind, src = "image", BG.city(1)
    else:
        kind, src = BG.pick(spec, 1)
    if kind == "video":
        tmp = paths.TEMP / "quiz_prev_bg.jpg"
        subprocess.run([paths.FFMPEG, "-hide_banner", "-loglevel", "error", "-y", "-ss", "1", "-i", str(src), "-frames:v", "1",
                        "-vf", "scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920", str(tmp)], capture_output=True)
        bgi = Image.open(tmp).convert("RGBA")
    else:
        bgi = Image.open(src).convert("RGBA").resize((1188, 2112)).crop((54, 96, 1134, 2016))
    bgi = ImageEnhance.Brightness(bgi).enhance(0.55)
    bgi.alpha_composite(fr)
    return bgi.convert("RGB")
