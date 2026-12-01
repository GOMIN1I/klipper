"""Дофаминовые вставки: на самых ярких секундах клипа — рывок зума, тряска, вспышка, эмодзи-стикер,
звуковой эффект; в начале — хук-плашка. Всё считается из тех же сигналов, что и выбор моментов
(смех, крик, громкость, всплеск чата, мат и «сильные» слова).

Звуки синтезируются ffmpeg-ом (без чужих сэмплов и авторских прав), эмодзи рисуются системным шрифтом.
Можно положить свои звуки (.wav/.mp3) в папку и выбрать её в настройках."""
from __future__ import annotations

import logging
import random
from pathlib import Path

import numpy as np

from .. import IS_MAC, IS_WIN, paths

log = logging.getLogger("klipper.dopamine")

SFX_DIR = paths.CACHE / "sfx"
STICKER_DIR = paths.CACHE / "stickers"

EMOJI = {
    "laugh": ["😂", "🤣", "💀", "😭"],
    "scream": ["😱", "🤯", "😨"],
    "loud": ["💥", "🔥", "⚡"],
    "impact": ["💥", "🤯", "🔥"],
    "chat": ["🔥", "👀", "💯"],
    "mat": ["🤬", "😳"],
    "word": ["😳", "👀", "❗"],
}
HOOKS = ["ДОСМОТРИ ДО КОНЦА 😳", "ЖДИ КОНЦОВКУ 💀", "ЭТО НАДО ВИДЕТЬ 👀", "ОН ЭТО СДЕЛАЛ?! 😱", "СМОТРИ ЧТО БУДЕТ 🔥"]

# синтез звуков: (имя, lavfi-источник, длительность)
SYNTH = {
    "boom": "aevalsrc='0.95*sin(2*PI*(55-25*t)*t)*exp(-3.2*t)+0.25*sin(2*PI*110*t)*exp(-9*t)':s=48000:d=1.3",
    "whoosh": "anoisesrc=d=0.55:c=pink:a=0.7:r=48000,highpass=f=700,lowpass=f=6000,"
              "afade=t=in:d=0.3:curve=exp,afade=t=out:st=0.3:d=0.25",
    "pop": "aevalsrc='0.7*sin(2*PI*(900+1400*t)*t)*exp(-28*t)':s=48000:d=0.25",
    "ding": "aevalsrc='0.45*(sin(2*PI*1760*t)+0.5*sin(2*PI*2640*t))*exp(-6*t)':s=48000:d=0.9",
    "riser": "aevalsrc='0.35*sin(2*PI*(300+900*t*t)*t)*min(1,t*2)':s=48000:d=0.9",
}
SFX_FOR = {"laugh": ["pop", "ding"], "scream": ["boom", "whoosh"], "loud": ["boom", "whoosh"],
           "impact": ["boom"], "chat": ["pop", "whoosh"], "mat": ["pop"], "word": ["whoosh", "pop"]}


# --- где вставлять --------------------------------------------------------------------------------
def beats(sig: dict | None, chat: list[float] | None, words: list[list] | None, a: float, b: float,
          max_n: int = 4, min_gap: float = 3.0) -> list[dict]:
    """Сильные точки внутри [a, b] → [{"t": сек от начала клипа, "kind", "power" 0..1}]."""
    cands: list[tuple[float, float, str]] = []
    if sig is not None and len(sig.get("t", [])):
        t = np.asarray(sig["t"], dtype=float)
        sel = (t >= a + 0.8) & (t <= b - 0.8)
        if sel.any():
            for kind in ("laugh", "scream", "loud", "impact"):
                v = np.asarray(sig.get(kind, np.zeros_like(t)), dtype=float)[sel]
                if not len(v):
                    continue
                i = int(np.argmax(v))
                if v[i] > 1.2:
                    cands.append((float(t[sel][i]) - a, float(min(1.0, v[i] / 4)), kind))
                # вторая вершина того же сигнала
                order = np.argsort(v)[::-1][:6]
                for j in order[1:]:
                    if v[j] > 1.8 and abs(t[sel][j] - t[sel][i]) > min_gap:
                        cands.append((float(t[sel][j]) - a, float(min(1.0, v[j] / 4)), kind))
                        break
    if chat:
        ct = np.array([x for x in chat if a <= x <= b], dtype=float)
        if len(ct) >= 6:
            hist, edges = np.histogram(ct, bins=max(1, int((b - a) / 2)))
            i = int(np.argmax(hist))
            if hist[i] >= max(4, 2.5 * np.median(hist) + 1):
                cands.append((float(edges[i]) - a + 2.0, min(1.0, hist[i] / 15), "chat"))
    if words:
        from .scoring import is_mat
        for w in words:
            txt = str(w[2])
            if is_mat(txt) and a + 0.8 <= w[0] <= b - 0.8:
                cands.append((float(w[0]) - a, 0.45, "mat"))
            elif txt.endswith("!") and len(txt) > 3 and a + 0.8 <= w[0] <= b - 0.8:
                cands.append((float(w[0]) - a, 0.35, "word"))
    cands.sort(key=lambda c: -c[1])
    out: list[dict] = []
    for t, pw, kind in cands:
        if all(abs(t - o["t"]) >= min_gap for o in out):
            out.append({"t": round(t, 2), "kind": kind, "power": round(pw, 3)})
        if len(out) >= max_n:
            break
    return sorted(out, key=lambda o: o["t"])


def enabled(s: dict) -> bool:
    return any(s.get(k) for k in ("dp_punch", "dp_shake", "dp_flash", "dp_emoji", "dp_sfx", "dp_hook"))


# --- картинка ---------------------------------------------------------------------------------------
def video_filters(bts: list[dict], s: dict, W: int, H: int, speed: float = 1.0) -> list[str]:
    """Рывок зума и тряска на сильных точках (zoompan), вспышка (drawbox)."""
    if not bts:
        return []
    k = max(1, min(10, int(s.get("dp_intensity", 6)))) / 10
    f: list[str] = []
    zterms, xterms, yterms = [], [], []
    for bt in bts:
        p = bt["t"] / speed
        amp = (0.06 + 0.12 * bt["power"]) * (0.5 + k)
        if s.get("dp_punch"):
            # быстрый наезд 0.12 с и плавный отъезд 0.8 с
            zterms.append(f"{amp:.3f}*(between(it,{p - 0.12:.2f},{p:.2f})*(it-{p - 0.12:.2f})/0.12"
                          f"+between(it,{p:.2f},{p + 0.8:.2f})*(1-(it-{p:.2f})/0.8))")
        if s.get("dp_shake"):
            sh = 10 + 18 * k
            xterms.append(f"{sh:.0f}*sin(it*71)*between(it,{p:.2f},{p + 0.45:.2f})")
            yterms.append(f"{sh * 0.7:.0f}*cos(it*53)*between(it,{p:.2f},{p + 0.45:.2f})")
    if zterms or xterms:
        base = "1.04" if xterms else "1"
        z = base + ("+" + "+".join(zterms) if zterms else "")
        x = "iw/2-(iw/zoom/2)" + ("+" + "+".join(xterms) if xterms else "")
        y = "ih/2-(ih/zoom/2)" + ("+" + "+".join(yterms) if yterms else "")
        f.append(f"zoompan=z='{z}':x='{x}':y='{y}':d=1:s={W}x{H}:fps=30")
    if s.get("dp_flash"):
        en = "+".join(f"between(t,{bt['t'] / speed:.2f},{bt['t'] / speed + 0.09:.2f})" for bt in bts[:3])
        f.append(f"drawbox=x=0:y=0:w=iw:h=ih:color=white@0.55:t=fill:enable='{en}'")
    return f


def _emoji_font():
    from PIL import ImageFont
    cands = []
    if IS_MAC:
        cands = [("/System/Library/Fonts/Apple Color Emoji.ttc", 160)]
    elif IS_WIN:
        cands = [(r"C:\Windows\Fonts\seguiemj.ttf", 136)]
    else:
        cands = [("/usr/share/fonts/truetype/noto/NotoColorEmoji.ttf", 109)]
    for p, size in cands:
        if Path(p).exists():
            try:
                return ImageFont.truetype(p, size), size
            except Exception:  # noqa: BLE001
                continue
    return None, 0


def sticker_png(emoji: str, px: int = 260) -> Path | None:
    """PNG с эмодзи (прозрачный фон), кэш."""
    from PIL import Image, ImageDraw
    STICKER_DIR.mkdir(parents=True, exist_ok=True)
    out = STICKER_DIR / f"{ord(emoji[0]):x}_{px}.png"
    if out.exists():
        return out
    font, size = _emoji_font()
    if font is None:
        return None
    try:
        img = Image.new("RGBA", (int(size * 1.4), int(size * 1.4)), (0, 0, 0, 0))
        ImageDraw.Draw(img).text((size * 0.2, size * 0.2), emoji, font=font, embedded_color=True)
        bb = img.getbbox()
        if not bb:
            return None
        img = img.crop(bb)
        img.thumbnail((px, px), Image.LANCZOS)
        img.save(out)
        return out
    except Exception:  # noqa: BLE001
        log.debug("emoji render failed", exc_info=True)
        return None


def stickers(bts: list[dict], s: dict, seed: int, speed: float = 1.0) -> list[dict]:
    """[{"png", "t", "dur", "x", "y", "size"}] — эмодзи у края кадра, не на лице и не на субтитрах."""
    if not s.get("dp_emoji"):
        return []
    r = random.Random(seed + 3)
    out = []
    for bt in bts:
        em = r.choice(EMOJI.get(bt["kind"], EMOJI["word"]))
        size = int(200 + 120 * bt["power"])
        png = sticker_png(em, size)
        if not png:
            continue
        x = r.choice([60, 1080 - size - 60]) + r.randint(-20, 20)
        y = r.randint(980, 1220)
        out.append({"png": str(png), "t": bt["t"] / speed, "dur": 1.1, "x": x, "y": y, "size": size})
    return out


# --- звук -------------------------------------------------------------------------------------------
def sfx_file(name: str) -> Path | None:
    SFX_DIR.mkdir(parents=True, exist_ok=True)
    out = SFX_DIR / f"{name}.wav"
    if out.exists():
        return out
    from . import media
    try:
        media.ffmpeg("-f", "lavfi", "-i", SYNTH[name], "-ac", "2", "-ar", "48000", str(out))
        return out
    except Exception:  # noqa: BLE001
        log.exception("sfx synth %s", name)
        return None


def _user_sfx(folder: str) -> list[Path]:
    if not folder or not Path(folder).is_dir():
        return []
    return [p for p in Path(folder).iterdir() if p.suffix.lower() in (".wav", ".mp3", ".m4a", ".ogg")]


def sounds(bts: list[dict], s: dict, seed: int, speed: float = 1.0) -> list[dict]:
    """[{"file", "t", "gain"}] — звук на каждую сильную точку."""
    if not s.get("dp_sfx"):
        return []
    r = random.Random(seed + 11)
    own = _user_sfx(s.get("dp_sfx_folder", ""))
    vol = max(0, min(100, int(s.get("dp_sfx_volume", 35)))) / 100
    out = []
    for bt in bts:
        f = r.choice(own) if own else sfx_file(r.choice(SFX_FOR.get(bt["kind"], ["pop"])))
        if f:
            lead = 0.12 if "whoosh" in str(f) or "riser" in str(f) else 0.0
            out.append({"file": str(f), "t": max(0.0, bt["t"] / speed - lead), "gain": round(vol * (0.7 + 0.5 * bt["power"]), 3)})
    return out


def hook_text(s: dict, seed: int, auto_text: str = "") -> str:
    if not s.get("dp_hook"):
        return ""
    t = (s.get("dp_hook_text") or "").strip()
    if t:
        return t
    return random.Random(seed + 5).choice(HOOKS)


def hook_png(text: str, s: dict, work: Path) -> Path | None:
    """Плашка-хук для первых секунд: яркий фон, крупный текст."""
    from PIL import Image, ImageDraw
    from . import text as textmod
    if not text:
        return None
    work.mkdir(parents=True, exist_ok=True)
    out = work / "hook.png"
    layer = Image.new("RGBA", (1080, 420), (0, 0, 0, 0))
    try:
        textmod.draw_block(layer, text.replace(" 😳", "").replace(" 💀", "").replace(" 👀", "").replace(" 😱", "")
                           .replace(" 🔥", ""), s.get("title_font", "montserrat"), 76, 210,
                           stroke=s.get("caption_color", "#E0242B"), stroke_k=0.16)
    except Exception:  # noqa: BLE001
        log.debug("hook text", exc_info=True)
        return None
    bb = layer.getbbox()
    if not bb:
        return None
    pad = 26
    box = Image.new("RGBA", (bb[2] - bb[0] + pad * 2, bb[3] - bb[1] + pad * 2), (0, 0, 0, 0))
    ImageDraw.Draw(box).rounded_rectangle((0, 0, box.width - 1, box.height - 1), radius=28, fill=(255, 214, 0, 235))
    box.alpha_composite(layer.crop(bb), (pad, pad))
    em = next((e for e in ("😳", "💀", "👀", "😱", "🔥") if e in text), None)
    if em:
        st = sticker_png(em, 120)
        if st:
            sp = Image.open(st)
            canvas = Image.new("RGBA", (box.width + sp.width + 10, max(box.height, sp.height)), (0, 0, 0, 0))
            canvas.alpha_composite(box, (0, (canvas.height - box.height) // 2))
            canvas.alpha_composite(sp, (box.width + 10, (canvas.height - sp.height) // 2))
            box = canvas
    box.save(out)
    return out


def plan(sig, chat, words, a: float, b: float, s: dict, seed: int, speed: float = 1.0) -> dict | None:
    """Всё для рендера одного клипа: {"beats", "vf", "stickers", "sfx", "hook"}."""
    if not enabled(s):
        return None
    n = max(1, min(6, int(round(1 + int(s.get("dp_intensity", 6)) / 3))))
    bts = beats(sig, chat, words, a, b, max_n=n)
    return {"beats": bts, "speed": speed, "hook": hook_text(s, seed)}


def from_beats(bts: list[dict], s: dict, seed: int, speed: float, W: int = 1080, H: int = 1920) -> dict:
    return {"vf": video_filters(bts, s, W, H, speed), "stickers": stickers(bts, s, seed, speed),
            "sfx": sounds(bts, s, seed, speed)}
