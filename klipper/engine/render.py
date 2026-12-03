"""Рендер клипа: граф ffmpeg из геометрии layout.py, текстовая дорожка из text.py, эффекты, VideoToolbox."""
from __future__ import annotations

import logging
import math
import subprocess
from pathlib import Path

from .. import paths
from . import layout, media

log = logging.getLogger("klipper.render")

FPS = 30
BITRATES = {"high": ("14M", "18M"), "medium": ("6M", "9M"), "small": ("3.5M", "5M")}
_enc: str | None = None
HW_ENCODERS = ["h264_videotoolbox", "h264_nvenc", "h264_qsv", "h264_amf"]


def _try_encoder(name: str) -> bool:
    """Пробуем кодировщик в боевом режиме: 1080×1920, наши параметры. Раньше проба была 320×240 без параметров,
    и на Windows NVENC/AMF/Quick Sync «проходил» пробу, а на настоящем клипе падал (старые драйверы, лимиты)."""
    r = subprocess.run([paths.FFMPEG, "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
                        "testsrc2=s=1080x1920:r=30:d=0.5", "-vf", "format=yuv420p", *_args_for(name, "14M", "18M"),
                        "-f", "mp4", "-movflags", "frag_keyframe+empty_moov", "-"],
                       capture_output=True, timeout=60)
    return r.returncode == 0 and len(r.stdout) > 1000


def encoder() -> str:
    """Аппаратный кодировщик, если есть: VideoToolbox (Mac), NVENC / Quick Sync / AMF (Windows), иначе libx264."""
    global _enc
    if _enc is None:
        _enc = "libx264"
        for name in HW_ENCODERS:
            try:
                if _try_encoder(name):
                    _enc = name
                    break
            except Exception:  # noqa: BLE001
                pass
    return _enc


def encoder_args(bitrate: str = "4M", maxrate: str | None = None) -> list[str]:
    return _args_for(encoder(), bitrate, maxrate)


def _args_for(e: str, bitrate: str = "4M", maxrate: str | None = None) -> list[str]:
    if e == "libx264":
        return ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-profile:v", "high"]
    args = ["-c:v", e, "-b:v", bitrate, "-maxrate", maxrate or bitrate, "-profile:v", "high"]
    if e == "h264_videotoolbox":
        args += ["-realtime", "0"]
    elif e == "h264_nvenc":
        args += ["-preset", "p5"]
    return args


def _vt_available() -> bool:      # совместимость: «есть ли аппаратный кодировщик»
    return encoder() != "libx264"


def _ev(v: float) -> int:
    return max(2, int(round(v / 2)) * 2)


def _box(b, k: float, sw: int, sh: int) -> tuple[int, int, int, int]:
    """Коробка источника (единицы 1920) → пиксели, внутри кадра, чётные размеры."""
    x, y, w, h = (v * k for v in b[:4])
    w = min(_ev(w), sw - (sw % 2))
    h = min(_ev(h), sh - (sh % 2))
    x = int(max(0, min(sw - w, round(x))))
    y = int(max(0, min(sh - h, round(y))))
    return w, h, x, y


def _rgb(h: str) -> str:
    return "0x" + (h or "#FFFFFF").lstrip("#")[:6]


def enhance_pre(ratio: float) -> str:
    """Перед апскейлом: лёгкое шумоподавление, чтобы шум и блоки сжатия не раздувались вместе с картинкой."""
    if ratio < 1.12:
        return ""
    return "hqdn3d=1.6:1.3:4:4," if ratio > 1.7 else "hqdn3d=1.0:0.8:3:3,"


def enhance_post(ratio: float) -> str:
    """После апскейла: адаптивная резкость (CAS) — возвращает детали без ореолов и «вырвиглазного» пересвета."""
    if ratio < 1.12:
        return ""
    return f",cas={min(0.7, 0.28 + 0.22 * (ratio - 1)):.2f}"


def upscale_scale(dw: int, dh: int, ratio: float, enhance: bool) -> str:
    if not enhance or ratio < 1.12:
        return f"scale={dw}:{dh}:flags=bicubic"
    return f"{enhance_pre(ratio)}scale={dw}:{dh}:flags=lanczos{enhance_post(ratio)}"


def _cover_scale(dw: int, dh: int) -> str:
    return f"scale={dw}:{dh}:force_original_aspect_ratio=increase:flags=bicubic,crop={dw}:{dh}"


def build(src: Path, start: float, dur: float, geo: dict, out: Path, *, track: Path | None = None,
          filler: Path | None = None, picture: tuple[str, list[int]] | None = None, particles: Path | None = None,
          size: tuple[int, int] = (1080, 1920), bitrate: str = "high", audio_extra: Path | None = None,
          extra_audio_gain: float = 0.25, video_only_preview: bool = False, uniq: dict | None = None,
          dopa: dict | None = None, enhance: bool = True) -> list[str]:
    """dur — длительность ГОТОВОГО клипа. uniq["speed"] > 1 берёт из источника dur·speed секунд и ускоряет.
    dopa: {"vf": [...], "stickers": [...], "sfx": [...], "hook": png|None} из dopamine.py."""
    from . import uniq as uq
    uniq = uniq or {}
    dopa = dopa or {}
    speed = float(uniq.get("speed", 1.0) or 1.0)
    sw, sh, _ = media.probe_video(src)
    if not sw:
        raise RuntimeError("не читается видео")
    k = sw / geo["w"]
    W, H = size
    inputs: list[list[str]] = [["-ss", f"{start:.3f}", "-t", f"{dur * speed + 0.05:.3f}", "-i", str(src)]]
    vpts = f"setpts=(PTS-STARTPTS)/{speed:.5f},fps={FPS}" if abs(speed - 1) > 1e-4 else f"fps={FPS},setpts=PTS-STARTPTS"
    chains: list[str] = []
    uses = (1 if geo.get("bg") else 0) + len(geo.get("under", [])) + len(geo["pieces"])
    hides = []
    for hb in geo.get("hide", []):
        for p in geo["pieces"]:
            x, y, w, h, dx, dy, dw, dh = p
            ix, iy = max(hb[0], x), max(hb[1], y)
            ix2, iy2 = min(hb[0] + hb[2], x + w), min(hb[1] + hb[3], y + h)
            if ix2 - ix < 4 or iy2 - iy < 4:
                continue
            hides.append(([ix, iy, ix2 - ix, iy2 - iy],
                          [dx + (ix - x) * dw / w, dy + (iy - y) * dh / h, (ix2 - ix) * dw / w, (iy2 - iy) * dh / h]))
    uses += len(hides)
    labels = [f"s{i}" for i in range(max(1, uses))]
    chains.append(f"[0:v]{vpts},format=yuv420p,split={len(labels)}" + "".join(f"[{l}]" for l in labels)
                  if len(labels) > 1 else f"[0:v]{vpts},format=yuv420p[s0]")
    li = 0
    cur = "base"
    if geo.get("bg"):
        w, h, x, y = _box(geo["bg"], k, sw, sh)
        blur = max(4, int(geo.get("blur", 28) / 4))
        dim = geo.get("dim", 0.55)
        chains.append(f"[{labels[li]}]crop={w}:{h}:{x}:{y},scale={W // 4}:{H // 4},boxblur={blur}:2,"
                      f"scale={W}:{H},colorchannelmixer=rr={dim}:gg={dim}:bb={dim}[base]")
        li += 1
    else:
        chains.append(f"color=c=black:s={W}x{H}:r={FPS}:d={dur + 0.1:.3f},format=yuv420p[base]")
    n = 0

    def ov(layer: str, x: float, y: float, extra: str = "") -> None:
        nonlocal cur, n
        n += 1
        nxt = f"c{n}"
        xs = str(int(round(x))) if isinstance(x, (int, float)) else f"'{x}'"
        ys = str(int(round(y))) if isinstance(y, (int, float)) else f"'{y}'"
        chains.append(f"[{cur}][{layer}]overlay=x={xs}:y={ys}{extra}[{nxt}]")
        cur = nxt

    for u in geo.get("under", []):
        w, h, x, y = _box(u, k, sw, sh)
        dx, dy, dw, dh, blur, dim = u[4:10]
        dw, dh = _ev(dw), _ev(dh)
        chains.append(f"[{labels[li]}]crop={w}:{h}:{x}:{y},{_cover_scale(dw, dh)},boxblur={max(4, int(blur / 2))}:2,"
                      f"colorchannelmixer=rr={dim}:gg={dim}:bb={dim}[u{li}]")
        ov(f"u{li}", dx, dy)
        li += 1
    for p in geo["pieces"]:
        w, h, x, y = _box(p, k, sw, sh)
        dx, dy, dw, dh = p[4:8]
        ratio = max(dw / max(1, w), dh / max(1, h))      # во сколько раз кусок растягивается (вебка — сильно)
        chains.append(f"[{labels[li]}]crop={w}:{h}:{x}:{y},{upscale_scale(_ev(dw), _ev(dh), ratio, enhance)}[p{li}]")
        ov(f"p{li}", dx, dy)
        li += 1
    for sbox, dbox in hides:
        w, h, x, y = _box(sbox, k, sw, sh)
        dw, dh = _ev(dbox[2]), _ev(dbox[3])
        r = max(6, int(min(dw, dh) / 5))
        chains.append(f"[{labels[li]}]crop={w}:{h}:{x}:{y},scale={dw}:{dh},boxblur={min(r, min(dw, dh) // 2 - 1)}:3[h{li}]")
        ov(f"h{li}", dbox[0], dbox[1])
        li += 1
    if filler and geo.get("filler"):
        idx = len(inputs)
        inputs.append(["-stream_loop", "-1", "-i", str(filler)])
        dx, dy, dw, dh = geo["filler"]
        chains.append(f"[{idx}:v]fps={FPS},setpts=PTS-STARTPTS,{_cover_scale(_ev(dw), _ev(dh))},format=yuv420p[fill]")
        ov("fill", dx, dy, ":eof_action=repeat")
    fx = geo.get("fx") or {}
    post = uq.video_filters(uniq, W, H) if (W, H) == (1080, 1920) or uniq.get("any_size") else []
    if fx.get("hue"):
        post.append(f"hue=h={fx['hue']}")
    zf = layout.zoom_factor(fx)
    if zf > 1.0001:
        a = fx.get("tilt", 0) * math.pi / 180
        post.append(f"scale={_ev(W * zf)}:{_ev(H * zf)},rotate={a:.5f}:ow={W}:oh={H}:c=black")
    if fx.get("sharpen"):
        post.append("unsharp=5:5:0.7")
    if fx.get("grain"):
        post.append(f"noise=alls={int(fx['grain'])}:allf=t")
    if fx.get("vignette"):
        post.append("vignette=PI/5")
    post += list(dopa.get("vf") or [])
    if post:
        n += 1
        chains.append(f"[{cur}]{','.join(post)}[c{n}]")
        cur = f"c{n}"
    if picture:
        pth, box = picture
        idx = len(inputs)
        kind = media.media_kind(pth)
        if kind == "still":
            inputs.append(["-loop", "1", "-framerate", str(FPS), "-t", f"{dur + 0.1:.3f}", "-i", pth])
        elif kind == "gif":
            inputs.append(["-ignore_loop", "0", "-i", pth])
        else:
            inputs.append(["-stream_loop", "-1", "-i", pth])
        chains.append(f"[{idx}:v]fps={FPS},setpts=PTS-STARTPTS,scale={_ev(box[2])}:{_ev(box[3])},format=rgba[pic]")
        ov("pic", box[0], box[1], ":eof_action=repeat:shortest=0")
    if particles:
        idx = len(inputs)
        inputs.append(["-stream_loop", "-1", "-i", str(particles)])
        chains.append(f"[{idx}:v]fps={FPS},setpts=PTS-STARTPTS,scale={W}:{H},colorkey=0x000000:0.25:0.15[pt]")
        ov("pt", 0, 0, ":eof_action=repeat")
    for i, stk in enumerate(dopa.get("stickers") or []):
        idx = len(inputs)
        d = float(stk.get("dur", 1.1))
        inputs.append(["-loop", "1", "-framerate", str(FPS), "-t", f"{d:.2f}", "-i", stk["png"]])
        t0 = float(stk["t"])
        chains.append(f"[{idx}:v]format=rgba,fade=t=in:st=0:d=0.12:alpha=1,fade=t=out:st={d - 0.25:.2f}:d=0.25:alpha=1,"
                      f"setpts=PTS-STARTPTS+{t0:.3f}/TB[stk{i}]")
        ov(f"stk{i}", stk["x"], f"{stk['y']}-30*max(0,1-(t-{t0:.2f})*6)", ":eof_action=pass")
    if dopa.get("hook"):
        idx = len(inputs)
        hd = float(dopa.get("hook_dur", 2.6))
        inputs.append(["-loop", "1", "-framerate", str(FPS), "-t", f"{hd:.2f}", "-i", str(dopa["hook"])])
        chains.append(f"[{idx}:v]format=rgba,fade=t=out:st={hd - 0.3:.2f}:d=0.3:alpha=1[hook]")
        ov("hook", "(W-w)/2", int(dopa.get("hook_y", 300)), ":eof_action=pass")
    if track:
        idx = len(inputs)
        inputs.append(["-f", "concat", "-safe", "0", "-i", str(track)])
        chains.append(f"[{idx}:v]format=rgba,fps={FPS},setpts=PTS-STARTPTS[txt]")
        ov("txt", 0, 0, ":eof_action=repeat")
    if fx.get("border"):
        b = _ev(fx["border"]["width"])
        n += 1
        chains.append(f"[{cur}]drawbox=x=0:y=0:w=iw:h=ih:t={b}:c={_rgb(fx['border']['color'])}[c{n}]")
        cur = f"c{n}"
    if fx.get("progress"):
        idx_c = f"pb{n}"
        chains.append(f"color=c={_rgb(fx['progress']['color'])}:s={W}x10:r={FPS}:d={dur + 0.1:.3f}[{idx_c}]")
        y = H - 10 if fx["progress"].get("pos") == "bottom" else 0
        ov(idx_c, 0, 0, "")
        chains[-1] = chains[-1].replace("overlay=x=0:y=0", f"overlay=x='-w+w*t/{dur:.3f}':y={y}")
    chains.append(f"[{cur}]format=yuv420p[vout]")
    has_a = media.has_audio(src)
    amap = []
    if has_a and not video_only_preview:
        fade_out = max(0.0, dur - 0.3)
        af = ",".join(["asetpts=PTS-STARTPTS", "aresample=48000", *uq.audio_filters(uniq),
                       "afade=t=in:d=0.12", f"afade=t=out:st={fade_out:.2f}:d=0.3"])
        mix = ["[a0]"]
        parts_a = [f"[0:a]{af}[a0]"]
        if audio_extra:
            idx = len(inputs)
            inputs.append(["-stream_loop", "-1", "-i", str(audio_extra)])
            parts_a.append(f"[{idx}:a]volume={extra_audio_gain}[a1]")
            mix.append("[a1]")
        for i, fx_s in enumerate(dopa.get("sfx") or []):
            idx = len(inputs)
            inputs.append(["-i", str(fx_s["file"])])
            ms = int(max(0.0, float(fx_s["t"])) * 1000)
            parts_a.append(f"[{idx}:a]aresample=48000,aformat=channel_layouts=stereo,adelay={ms}|{ms},"
                           f"volume={float(fx_s.get('gain', 0.35)):.3f}[x{i}]")
            mix.append(f"[x{i}]")
        if len(mix) > 1:
            parts_a.append(f"{''.join(mix)}amix=inputs={len(mix)}:duration=first:normalize=0,alimiter=limit=0.95[aout]")
        else:
            parts_a[0] = parts_a[0].replace("[a0]", "[aout]")
        chains.append(";".join(parts_a))
        amap = ["-map", "[aout]", "-c:a", "aac", "-b:a", "192k", "-ar", "48000"]
    cmd = [paths.FFMPEG, "-hide_banner", "-loglevel", "error", "-nostdin", "-y"]
    for i in inputs:
        cmd += i
    cmd += ["-filter_complex", ";".join(chains), "-map", "[vout]", *amap, "-t", f"{dur:.3f}"]
    vb, vmax = BITRATES.get(bitrate, BITRATES["high"])
    cmd += encoder_args(uq.scale_bitrate(vb, uniq), uq.scale_bitrate(vmax, uniq))
    cmd += ["-pix_fmt", "yuv420p", "-r", str(FPS), "-movflags", "+faststart", "-tag:v", "avc1", *uq.output_args(uniq), str(out)]
    return cmd


class HwEncoderFailed(RuntimeError):
    pass


def run(cmd: list[str], ctx=None, dur: float = 0, label: str = "Собираю клип", frac=(0.0, 1.0)) -> None:
    cmd = cmd[:-1] + ["-progress", "pipe:1", "-stats_period", "0.5", cmd[-1]]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
    try:
        for line in p.stdout:
            if ctx is not None and ctx.cancel.is_set():
                p.kill()
                ctx.check()
            if ctx is not None and line.startswith("out_time_us=") and dur:
                try:
                    f = min(1.0, int(line.split("=")[1]) / 1e6 / dur)
                    ctx.progress(label, frac[0] + (frac[1] - frac[0]) * f)
                except ValueError:
                    pass
        p.wait()
    finally:
        if p.poll() is None:
            p.kill()
    if p.returncode != 0:
        err = p.stderr.read()[-1500:]
        log.error("ffmpeg failed: %s\n%s", " ".join(cmd)[:3000], err)
        global _enc
        if _enc and _enc != "libx264" and _enc in " ".join(cmd):
            log.warning("hardware encoder %s failed, falling back to libx264", _enc)
            _enc = "libx264"
            raise HwEncoderFailed(err[-400:])
        raise RuntimeError("ffmpeg: " + err[-400:])


def render(src: Path, start: float, dur: float, geo: dict, out: Path, ctx=None, frac=(0.0, 1.0), label="Собираю клип",
           **kw) -> Path:
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.stem + ".part.mp4")
    for attempt in range(2):
        cmd = build(src, start, dur, geo, tmp, **kw)
        try:
            run(cmd, ctx, dur, label, frac)
            break
        except HwEncoderFailed:
            if attempt == 0:
                continue      # аппаратный кодировщик не справился — повтор на libx264
            raise
    tmp.replace(out)
    return out


def upscale_file(path: Path, w: int = 1440, h: int = 2560, ctx=None) -> Path:
    """Готовый клип 1080×1920 → 1440×2560 (QHD): lanczos + мягкая адаптивная резкость, звук без перекодирования."""
    sw, sh, _ = media.probe_video(path)
    if not sw or sw >= w:
        return path
    tmp = path.with_name(path.stem + ".qhd.mp4")
    cmd = [paths.FFMPEG, "-hide_banner", "-loglevel", "error", "-nostdin", "-y", "-i", str(path),
           "-vf", f"scale={w}:{h}:flags=lanczos,cas=0.35,format=yuv420p", "-map", "0:v", "-map", "0:a?", "-c:a", "copy",
           *encoder_args("24M", "32M"), "-pix_fmt", "yuv420p", "-movflags", "+faststart", "-tag:v", "avc1", str(tmp)]
    run(cmd, ctx, media.duration(path) or 0, "Повышаю чёткость", (0.0, 1.0))
    tmp.replace(path)
    return path


def thumb(clip: Path, t: float, out: Path) -> Path:
    media.ffmpeg("-ss", f"{max(0, t):.2f}", "-i", str(clip), "-frames:v", "1", "-vf", "scale=360:-2", "-q:v", "4", str(out))
    return out
