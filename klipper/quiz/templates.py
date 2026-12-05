"""Шаблоны квизов: кадр по времени + звуки.

english — «Как переводится …?»: уровень (A2) сверху, вопрос в чёрной плашке, 3 варианта крупным шрифтом с тенью,
          полоса таймера; после таймера верный вариант загорается зелёным. Фон — город (видео или нарисованный).
ladder  — «лестница» на 5–12 вопросов (проверка знаний): карточка вопроса с кольцом-таймером сверху, ниже список
          вопросов, отвеченные — с зелёной галочкой и ответом, текущий подсвечен.
persona — «тест на …/кто ты»: вопрос и 2–4 варианта крупными строками, таймер, в конце — расшифровка
          («больше А — …»). Правильных ответов нет.

Каждый шаблон: .duration, .frame(t) -> RGBA 1080×1920, .sounds(mix), .thumb_t."""
from __future__ import annotations

import math
import re

from PIL import Image, ImageDraw

from . import draw as D
from . import sound as S

W, H = D.W, D.H
YELLOW = (247, 208, 56, 255)
GREEN = (94, 222, 118, 255)
NAVY_TXT = (27, 29, 58, 255)
TIER = [(126, 226, 204), (247, 208, 56), (219, 116, 66), (132, 86, 210)]
LETTERS = "АБВГ"


def _tier(i: int, n: int) -> tuple:
    """Цвет кружка номера по сложности: первые ~30% — бирюза, до 70% — жёлтый, дальше оранжевый, последний — фиолетовый."""
    if i == n - 1:
        return TIER[3]
    f = i / max(1, n - 1)
    return TIER[0] if f < 0.3 else TIER[1] if f < 0.7 else TIER[2]


def difficulty(i: int, n: int) -> str:
    f = i / max(1, n - 1)
    return "ЛЁГКИЙ" if f < 0.3 else "СРЕДНИЙ" if f < 0.7 else "ЭКСПЕРТ" if i == n - 1 else "СЛОЖНЫЙ"


class Sprite:
    __slots__ = ("img", "x", "y")

    def __init__(self, img: Image.Image, x: float, y: float):
        self.img, self.x, self.y = img, int(x), int(y)

    def put(self, canvas: Image.Image, a: float = 1.0, dx: float = 0, dy: float = 0, s: float = 1.0) -> None:
        if a <= 0.003:
            return
        im = self.img
        x, y = self.x + dx, self.y + dy
        if abs(s - 1) > 0.003:
            nw, nh = max(1, int(im.width * s)), max(1, int(im.height * s))
            x -= (nw - im.width) / 2
            y -= (nh - im.height) / 2
            im = im.resize((nw, nh), Image.BICUBIC)
        _comp(canvas, D.fade(im, a), int(x), int(y))


def _comp(canvas: Image.Image, im: Image.Image, x: int, y: int) -> None:
    # alpha_composite не принимает отрицательные координаты — обрезаем
    if x < 0 or y < 0:
        im = im.crop((max(0, -x), max(0, -y), im.width, im.height))
        x, y = max(0, x), max(0, y)
    if x >= canvas.width or y >= canvas.height:
        return
    canvas.alpha_composite(im, (x, y))


def _sprite_from(draw_fn, box) -> Sprite:
    """Рисуем функцией на холсте размера box (x0,y0,x1,y1) с отступом под тени."""
    x0, y0, x1, y1 = [int(v) for v in box]
    img = Image.new("RGBA", (x1 - x0, y1 - y0), (0, 0, 0, 0))
    draw_fn(img, x0, y0)
    return Sprite(img, x0, y0)


# =============================================================================================================
class English:
    IN, OUT, REVEAL, OUTRO = 0.55, 0.35, 1.8, 2.4

    def __init__(self, spec: dict):
        self.spec = spec
        self.qs = [q for q in spec.get("questions") or [] if q.get("word") and len(q.get("options") or []) >= 2]
        self.T = float(spec.get("timer") or 4.0)
        self.level = str(spec.get("level") or "A2").upper()[:3]
        self.dir = spec.get("direction") or "ru_en"
        self.qd = self.IN + self.T + self.REVEAL + self.OUT
        self.duration = len(self.qs) * self.qd + self.OUTRO
        self.thumb_t = self.IN + self.T * 0.45
        self.breaks = [i * self.qd for i in range(1, len(self.qs))]
        self._badge = self._make_badge()
        self._cache: dict[int, dict] = {}

    # --- спрайты ---
    def _make_badge(self) -> Sprite:
        f = D.font("sans", 104, "semibold")
        tw = D.text_w(self.level, f)
        bw = max(206, tw + 80)
        x0, y0 = 540 - bw / 2, 266

        def fn(img, ox, oy):
            D.rrect(img, (0, 0, bw, 194), 38, fill=(255, 255, 255, 255))
            d = ImageDraw.Draw(img)
            b = f.getbbox(self.level)
            d.text(((bw - (b[2] - b[0])) / 2 - b[0], (194 - (b[3] - b[1])) / 2 - b[1]), self.level, font=f, fill=(17, 17, 17, 255))
        return _sprite_from(fn, (x0, y0, x0 + bw, y0 + 194))

    def _qbox(self, q: dict) -> Sprite:
        if q.get("q"):
            prompt = q["q"].strip()
        else:
            prompt = "Как переводится" if self.dir == "ru_en" else "Что значит"
        word = re.sub(r"\s*\([^)]*\)", "", q["word"]).strip() or q["word"].strip()   # «дорогой (по цене)» → «дорогой»
        f1 = D.font("serif", 68)
        fw, wl = D.fit(word + "?", "serif", "bold", 68, 660, 2, 40)
        p_lines = D.wrap(prompt, f1, 640, 2)
        lh1, lh2 = D.line_h(f1) * 1.02, D.line_h(fw) * 1.02
        h = lh1 * len(p_lines) + lh2 * len(wl) + 46
        w = max([D.text_w(x, f1) for x in p_lines] + [D.text_w(x, fw) for x in wl]) + 78
        w = max(w, 560)
        x0, y0 = 540 - w / 2, 806 - h / 2

        def fn(img, ox, oy):
            D.rrect(img, (0, 0, w, h), 34, fill=(10, 10, 12, 232))
            d = ImageDraw.Draw(img)
            y = 20
            for ln in p_lines:
                d.text(((w - D.text_w(ln, f1)) / 2, y), ln, font=f1, fill=(255, 255, 255, 255))
                y += lh1
            for k, ln in enumerate(wl):
                last = k == len(wl) - 1
                body = ln[:-1] if last and ln.endswith("?") else ln
                tot = D.text_w(ln, fw)
                x = (w - tot) / 2
                d.text((x, y), body, font=fw, fill=(255, 61, 110, 255))
                if last and ln.endswith("?"):
                    d.text((x + D.text_w(body, fw), y), "?", font=fw, fill=(255, 255, 255, 255))
                y += lh2
        return _sprite_from(fn, (x0, y0, x0 + w, y0 + h))

    def _options(self, q: dict) -> list[dict]:
        opts = [str(o).strip() for o in q["options"]][:4]
        n = len(opts)
        labels = [f"{'abcd'[i]}) {o}" for i, o in enumerate(opts)]
        size = 92 if n <= 3 else 80
        f = D.font("serif", size)
        while size > 52 and max(D.text_w(x, f) for x in labels) > 780:
            size -= 4
            f = D.font("serif", size)
        maxw = max(D.text_w(x, f) for x in labels)
        x_left = 540 - maxw / 2
        step = 140 if n <= 3 else 118
        y_first = 988 - (D.line_h(f) / 2)
        out = []
        for i, lab in enumerate(labels):
            y = y_first + i * step
            b = f.getbbox(lab)
            pad = 40
            box = (x_left - pad, y - pad, x_left + b[2] + pad + 90, y + b[3] + pad)

            def mk(col, with_check, lab=lab, b=b):
                def fn(img, ox, oy):
                    D.shadow_text(img, (x_left - ox, y - oy), lab, f, fill=col, blur=9, shadow=(0, 0, 0, 210), offset=(0, 5))
                    if with_check:
                        D.check(ImageDraw.Draw(img), x_left - ox + b[2] + 52, y - oy + (b[1] + b[3]) / 2, 30)
                return _sprite_from(fn, box)
            out.append({"norm": mk((255, 255, 255, 255), False), "ok": mk((88, 226, 108, 255), True)})
        return out

    def _bar(self, frac: float, done: bool) -> Sprite:
        bw, bh = 640, 50
        x0, y0 = 540 - bw / 2, 1426

        def fn(img, ox, oy):
            D.rrect(img, (0, 0, bw, bh), bh // 2, fill=(250, 250, 250, 255), outline=(214, 214, 214, 255), width=3)
            fw = int(max(0, min(1, frac)) * (bw - 10))
            if fw > 6:
                fw = max(fw, bh - 10)
                fill = Image.new("RGBA", (fw, bh - 10), (0, 0, 0, 0))
                fd = ImageDraw.Draw(fill)
                fd.rectangle([0, 0, fw, bh - 10], fill=(72, 196, 74, 255) if not done else (60, 205, 90, 255))
                for sx in range(-bh, fw + bh, 34):                               # косые полоски
                    fd.polygon([(sx, bh - 10), (sx + 16, bh - 10), (sx + 16 + 22, 0), (sx + 22, 0)], fill=(120, 222, 110, 255))
                fd.rectangle([0, 0, fw, 6], fill=(255, 255, 255, 60))
                mask = Image.new("L", fill.size, 0)
                ImageDraw.Draw(mask).rounded_rectangle([0, 0, fw - 1, bh - 11], radius=(bh - 10) // 2, fill=255)
                img.paste(fill, (5, 5), mask)
        return _sprite_from(fn, (x0, y0, x0 + bw, y0 + bh))

    def _get(self, i: int) -> dict:
        if i not in self._cache:
            self._cache = {i: {"q": self._qbox(self.qs[i]), "opts": self._options(self.qs[i])}}
        return self._cache[i]

    def _outro(self) -> Sprite:
        n = len(self.qs)
        f1, f2 = D.font("serif", 64), D.font("serif", 50)
        l1, l2 = "А ты сколько угадал?", f"Пиши в комменты: 0–{n}"
        w = max(D.text_w(l1, f1), D.text_w(l2, f2)) + 90
        h = D.line_h(f1) + D.line_h(f2) + 70

        def fn(img, ox, oy):
            D.rrect(img, (0, 0, w, h), 34, fill=(10, 10, 12, 232))
            d = ImageDraw.Draw(img)
            d.text(((w - D.text_w(l1, f1)) / 2, 24), l1, font=f1, fill=(255, 255, 255, 255))
            d.text(((w - D.text_w(l2, f2)) / 2, 34 + D.line_h(f1)), l2, font=f2, fill=(255, 61, 110, 255))
        return _sprite_from(fn, (540 - w / 2, 900 - h / 2, 540 + w / 2, 900 + h / 2))

    # --- кадр ---
    def frame(self, t: float) -> Image.Image:
        c = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        self._badge.put(c, a=D.ease_out(t / 0.3), s=0.85 + 0.15 * D.ease_back(t / 0.4))
        i = int(t // self.qd)
        if i >= len(self.qs):
            u = t - len(self.qs) * self.qd
            if not hasattr(self, "_out_sp"):
                self._out_sp = self._outro()
            self._out_sp.put(c, a=D.ease_out(u / 0.35), s=0.9 + 0.1 * D.ease_back(u / 0.45))
            return c
        u = t - i * self.qd
        g = self._get(i)
        ans = int(self.qs[i].get("answer", 0) or 0)
        t_rev = self.IN + self.T
        t_out = t_rev + self.REVEAL
        out_a = 1 - D.ease_out((u - t_out) / self.OUT) if u > t_out else 1.0
        out_dy = -30 * D.ease_out((u - t_out) / self.OUT) if u > t_out else 0
        g["q"].put(c, a=min(D.ease_out(u / 0.3), out_a), s=0.9 + 0.1 * D.ease_back(u / 0.4), dy=out_dy)
        for k, o in enumerate(g["opts"]):
            st = 0.14 + 0.09 * k
            a_in = D.ease_out((u - st) / 0.3)
            dy = 36 * (1 - D.ease_out((u - st) / 0.35)) + out_dy
            if u < t_rev:
                o["norm"].put(c, a=min(a_in, out_a), dy=dy)
            elif k == ans:
                x = (u - t_rev) / 0.4
                s = 1 + 0.13 * math.sin(math.pi * min(1, x)) if x < 1 else 1.0
                o["ok"].put(c, a=out_a, s=s, dy=out_dy)
            else:
                o["norm"].put(c, a=out_a * (1 - 0.62 * D.ease_out((u - t_rev) / 0.25)), dy=out_dy)
        frac = 0 if u < self.IN else min(1, (u - self.IN) / self.T)
        bar_a = min(D.ease_out((u - 0.25) / 0.3), out_a)
        self._bar(frac, u >= t_rev).put(c, a=bar_a, dy=out_dy)
        return c

    def sounds(self, mix: S.Mix) -> None:
        pop, ding, wh = S.pop(), S.ding(), S.whoosh()
        for i in range(len(self.qs)):
            s0 = i * self.qd
            if i:
                mix.add(s0 - 0.15, wh, 0.8)
            for k in range(len(self.qs[i]["options"][:4])):
                mix.add(s0 + 0.14 + 0.09 * k, pop, 0.7)
            mix.ticks(s0 + self.IN, self.T, 1.0, 1.0)
            mix.add(s0 + self.IN + self.T, ding, 1.0)
        mix.add(len(self.qs) * self.qd, S.finale(), 0.8)


# =============================================================================================================
def _navy_bg(seed_hue: int = 0) -> Image.Image:
    bg = D.gradient(W, H, [(0, (40, 44, 112)), (0.35, (22, 25, 70)), (0.75, (14, 15, 44)), (1, (9, 10, 30))])
    D.glow(bg, 160, 260, 520, (110, 90, 230), 70)
    D.glow(bg, 980, 1500, 560, (60, 80, 200), 45)
    return bg


class _CardBase:
    """Общее у «лестницы» и «теста на …»: фон, бренд сверху, карточка вопроса с кольцом-таймером."""
    CARD_X0, CARD_X1, CARD_Y0 = 30, 1050, 120
    RING = (936, 0, 80, 16)            # cx, cy (считается), R, толщина

    def __init__(self, spec: dict):
        self.spec = spec
        self.brand = str(spec.get("brand") or "").strip().upper()[:28]
        self.bg = _navy_bg()
        if self.brand:
            d = ImageDraw.Draw(self.bg)
            f = D.font("wide", 44, "black")
            d.text(((W - D.text_w(self.brand, f)) / 2, 40), self.brand, font=f, fill=(255, 255, 255, 235))

    def _card(self, y1: int, pill: str, title: str, title_box: tuple, extra=None, done: bool = False) -> Sprite:
        x0, x1, y0 = self.CARD_X0, self.CARD_X1, self.CARD_Y0

        def fn(img, ox, oy):
            w, h = x1 - x0, y1 - y0
            g = D.gradient(w, h, [(0, (44, 48, 104)), (1, (24, 27, 66))])
            mask = Image.new("L", (w, h), 0)
            ImageDraw.Draw(mask).rounded_rectangle([0, 0, w - 1, h - 1], radius=36, fill=244)
            img.paste(g, (0, 0), mask)
            D.rrect(img, (0, 0, w - 1, h - 1), 36, outline=GREEN if done else YELLOW, width=4)
            d = ImageDraw.Draw(img)
            fp = D.font("wide", 25, "bold")
            pw = D.text_w(pill, fp) + 44
            D.rrect(img, (28, 28, 28 + pw, 80), 26, fill=YELLOW)
            b = fp.getbbox(pill)
            d.text((50, 54 - (b[1] + b[3]) / 2), pill, font=fp, fill=NAVY_TXT)
            tx0, ty0, tw, th = title_box
            f, lines = D.fit(title, "wide", "bold", 52, tw, 3, 28)
            bh = D.block_h(lines, f, 1.1)
            D.text_block(d, lines, f, tx0 - x0, ty0 - y0 + (th - bh) / 2, (255, 255, 255, 255), spacing=1.1)
            if extra:
                extra(img, d, x0, y0)
        return _sprite_from(fn, (x0, y0, x1, y1))

    def _ring(self, c: Image.Image, cy: float, frac: float, label: str, ok: bool = False) -> None:
        cx, _, R, wd = self.RING
        d = ImageDraw.Draw(c, "RGBA")
        d.ellipse([cx - R + 8, cy - R + 8, cx + R - 8, cy + R - 8], fill=(16, 18, 48, 255))
        if ok:
            D.check(d, cx, cy, R - 4, bg=(76, 214, 113, 255))
            return
        D.ring(c, cx, cy, R, wd, frac, YELLOW, (43, 47, 99, 255))
        f = D.font("wide", 66 if len(label) < 3 else 44, "black")
        b = f.getbbox(label)
        d.text((cx - (b[0] + b[2]) / 2, cy - (b[1] + b[3]) / 2), label, font=f, fill=(255, 255, 255, 255))


class Ladder(_CardBase):
    IN, REVEAL, INTRO, OUTRO = 0.4, 1.35, 1.7, 2.6

    def __init__(self, spec: dict):
        super().__init__(spec)
        qs = []
        for q in spec.get("questions") or []:
            q = dict(q)
            opts = [str(o).strip() for o in (q.get("options") or []) if str(o).strip()]
            if opts:
                a = int(q.get("answer", 0) or 0)
                q["a"] = opts[min(a, len(opts) - 1)]
                q["options"] = opts[:3]
                q["answer"] = min(a, len(opts) - 1)
            if str(q.get("q") or "").strip() and str(q.get("a") or "").strip():
                qs.append(q)
        self.qs = qs[:12]
        self.n = len(self.qs)
        self.topic = str(spec.get("topic") or "").strip().upper()
        self.T = float(spec.get("timer") or 3.0)
        self.qd = self.IN + self.T + self.REVEAL
        self.duration = self.INTRO + self.n * self.qd + self.OUTRO
        self.thumb_t = self.INTRO + 2 * self.qd + self.IN + 0.4 if self.n > 2 else self.INTRO + self.IN + 0.4
        self.opts = any(q.get("options") for q in self.qs)
        self.breaks = [self.INTRO + i * self.qd for i in range(1, self.n)]
        self.card_y1 = 600 if self.opts else 430
        self.ring_cy = self.CARD_Y0 + 150
        top = self.card_y1 + 26
        gap = 12
        self.row_h = int(min(106, (1680 - top - gap * (self.n - 1)) / max(1, self.n)))
        self.rows_y = [top + k * (self.row_h + gap) for k in range(self.n)]
        self._bases: dict = {}
        self._cards: dict = {}

    # --- строки «лестницы» ---
    def _row(self, img: Image.Image, k: int, state: str) -> None:
        """state: future | ask | done | done_cur."""
        y0, rh = self.rows_y[k], self.row_h
        target, img = img, Image.new("RGBA", (W, rh + 8), (0, 0, 0, 0))
        try:
            self._row_draw(img, k, state, 4, rh)
        finally:
            target.alpha_composite(img, (0, y0 - 4))

    def _row_draw(self, img: Image.Image, k: int, state: str, y: int, rh: int) -> None:
        cur = state in ("ask", "done_cur")
        D.rrect(img, (30, y, 1050, y + rh), 26, fill=(247, 208, 56, 34) if cur else (255, 255, 255, 13),
                outline=YELLOW if cur else (255, 255, 255, 24), width=4 if cur else 2)
        d = ImageDraw.Draw(img, "RGBA")
        cy = y + rh / 2
        r = min(34, rh * 0.33)
        col = _tier(k, self.n)
        a = 150 if state == "future" else 255
        d.ellipse([96 - r, cy - r, 96 + r, cy + r], fill=(*col, a))
        fn = D.font("wide", int(r * 0.92), "black")
        lab = str(k + 1)
        b = fn.getbbox(lab)
        d.text((96 - (b[0] + b[2]) / 2, cy - (b[1] + b[3]) / 2), lab, font=fn, fill=(*NAVY_TXT[:3], 255) if k < self.n - 1
               else (255, 255, 255, 255))
        if k == self.n - 1:
            _star(d, 96 + r * 0.85, cy - r * 0.85, r * 0.42)
        if state == "future":
            for j in range(3):
                d.ellipse([152 + j * 22, cy - 4, 160 + j * 22, cy + 4], fill=(170, 175, 210, 200))
            return
        q = self.qs[k]
        f, ls = D.fit(q["q"], "wide", "semibold", 29, 520, 2, 19)
        bh = D.block_h(ls, f, 1.08)
        D.text_block(d, ls, f, 150, cy - bh / 2, (255, 255, 255, 255) if cur else (214, 216, 236, 255), spacing=1.08)
        d.line([(692, y + 18), (692, y + rh - 18)], fill=(255, 255, 255, 34), width=2)
        if state == "ask":
            fq = D.font("wide", 46, "black")
            b = fq.getbbox("?")
            d.text((870 - (b[0] + b[2]) / 2, cy - (b[1] + b[3]) / 2), "?", font=fq, fill=YELLOW)
            return
        D.check(d, 734, cy, min(20, rh * 0.2))
        f2, l2 = D.fit(q["a"], "wide", "bold", 31, 262, 2, 18)
        bh = D.block_h(l2, f2, 1.04)
        D.text_block(d, l2, f2, 766, cy - bh / 2, GREEN, spacing=1.04)

    def _base(self, cur: int, revealed: bool) -> Image.Image:
        key = (cur, revealed)
        if key not in self._bases:
            if len(self._bases) > 3:
                self._bases.clear()
            img = self.bg.copy()
            for k in range(self.n):
                if k < cur:
                    st = "done"
                elif k == cur:
                    st = "done_cur" if revealed else "ask"
                else:
                    st = "future"
                self._row(img, k, st)
            self._bases[key] = img
        return self._bases[key]

    def _qcard(self, i: int, revealed: bool) -> Sprite:
        key = (i, revealed)
        if key in self._cards:
            return self._cards[key]
        if len(self._cards) > 4:
            self._cards.clear()
        q = self.qs[i]
        pill = f"ВОПРОС {i + 1} · {difficulty(i, self.n)}" + (f" · {self.topic}" if self.topic else "")
        y0 = self.CARD_Y0
        opts = q.get("options") or []
        if self.opts:
            tbox = (60, y0 + 100, 770, 170)
        else:
            tbox = (60, y0 + 100, 770, 120 if revealed else 190)

        def extra(img, d, ox, oy):
            if opts:
                f = D.font("wide", 32, "semibold")
                for j, o in enumerate(opts):
                    yy = y0 + 290 + j * 64 - oy
                    ok = revealed and j == q.get("answer")
                    dim = revealed and not ok
                    D.rrect(img, (60 - ox, yy, 1020 - ox, yy + 54), 22,
                            fill=(76, 214, 113, 60) if ok else (255, 255, 255, 14 if not dim else 8),
                            outline=GREEN if ok else (255, 255, 255, 36), width=3 if ok else 2)
                    fl = D.font("wide", 26, "black")
                    d.text((84 - ox, yy + 12), "АБВ"[j], font=fl, fill=GREEN if ok else (YELLOW if not dim else (150, 150, 170, 255)))
                    ff, ll = D.fit(o, "wide", "semibold", 30, 860, 1, 18)
                    d.text((128 - ox, yy + 27 - D.line_h(ff) / 2), ll[0], font=ff,
                           fill=GREEN if ok else ((255, 255, 255, 255) if not dim else (150, 152, 175, 255)))
            elif revealed:
                f, ll = D.fit(q["a"], "wide", "black", 50, 700, 1, 26)
                yy = y0 + 230 - oy
                D.check(d, 82 - ox, yy + D.line_h(f) / 2, 22)
                d.text((118 - ox, yy), ll[0], font=f, fill=GREEN)
        sp = self._card(self.card_y1, pill, q["q"], tbox, extra, done=revealed)
        self._cards[key] = sp
        return sp

    def frame(self, t: float) -> Image.Image:
        if t < self.INTRO:
            c = self.bg.copy()
            if not hasattr(self, "_intro_rows"):
                tmp = Image.new("RGBA", (W, H), (0, 0, 0, 0))
                for k in range(self.n):
                    self._row(tmp, k, "future")
                self._intro_rows = [Sprite(tmp.crop((0, y - 3, W, y + self.row_h + 3)), 0, y - 3) for y in self.rows_y]
            for k, sp in enumerate(self._intro_rows):
                x = (t - 0.25 - 0.07 * k) / 0.3
                if x > 0:
                    sp.put(c, a=D.ease_out(x), dx=60 * (1 - D.ease_out(x)))
            if not hasattr(self, "_intro_card"):
                title = str(self.spec.get("hook") or f"Дойдёшь до {self.n} вопроса?")
                pill = "ПРОВЕРКА" + (f" · {self.topic}" if self.topic else "")
                self._intro_card = self._card(self.card_y1, pill, title, (60, self.CARD_Y0 + 100, 770, self.card_y1 - self.CARD_Y0 - 130))
            self._intro_card.put(c, a=D.ease_out(t / 0.35), s=0.94 + 0.06 * D.ease_back(t / 0.45))
            self._ring(c, self.ring_cy, 1.0, str(self.n))
            return c
        u0 = t - self.INTRO
        i = int(u0 // self.qd)
        if i >= self.n:
            c = self._base(self.n, False).copy()
            u = u0 - self.n * self.qd
            if not hasattr(self, "_outro_card"):
                self._outro_card = self._card(self.card_y1, "ФИНИШ", f"Сколько у тебя из {self.n}? Пиши в комменты",
                                              (60, self.CARD_Y0 + 100, 770, self.card_y1 - self.CARD_Y0 - 130), done=True)
            self._outro_card.put(c, a=D.ease_out(u / 0.35), s=0.94 + 0.06 * D.ease_back(u / 0.45))
            self._ring(c, self.ring_cy, 0, "", ok=True)
            return c
        u = u0 - i * self.qd
        t_rev = self.IN + self.T
        rev = u >= t_rev
        c = self._base(i, rev).copy()
        if rev and u - t_rev < 0.25:                         # плавно проявляем ответ в строке
            prev = self._base(i, False)
            c = Image.blend(prev, c, D.ease_out((u - t_rev) / 0.25))
        if i > 0 and u < 0.25:
            c = Image.blend(self._base(i - 1, True), c, D.ease_out(u / 0.25))
        card = self._qcard(i, rev)
        if i > 0 and u < 0.15:                               # прошлая карточка быстро уходит, потом проявляется новая
            self._qcard(i - 1, True).put(c, a=1 - D.ease_out(u / 0.15))
        if u < self.IN:
            x = (u - 0.12) / 0.26
            card.put(c, a=D.ease_out(x), dy=-18 * (1 - D.ease_out(x)))
        else:
            card.put(c, s=1 + (0.025 * math.sin(math.pi * min(1, (u - t_rev) / 0.35)) if rev else 0))
        if rev:
            self._ring(c, self.ring_cy, 0, "", ok=True)
        else:
            left = self.T - max(0.0, u - self.IN)
            self._ring(c, self.ring_cy, max(0, left / self.T), str(max(1, math.ceil(left - 1e-6))))
        return c

    def sounds(self, mix: S.Mix) -> None:
        pop, ding, wh = S.pop(), S.ding(), S.whoosh()
        mix.add(0, wh, 0.7)
        for k in range(self.n):
            mix.add(0.25 + 0.07 * k, pop, 0.35)
        for i in range(self.n):
            s0 = self.INTRO + i * self.qd
            mix.add(s0 - 0.1, wh, 0.7)
            mix.ticks(s0 + self.IN, self.T, 1.0, 1.0)
            mix.add(s0 + self.IN + self.T, ding, 1.0)
        mix.add(self.INTRO + self.n * self.qd, S.finale(), 0.8)


def _star(d, cx, cy, r):
    pts = []
    for k in range(10):
        a = -math.pi / 2 + k * math.pi / 5
        rr = r if k % 2 == 0 else r * 0.45
        pts.append((cx + rr * math.cos(a), cy + rr * math.sin(a)))
    d.polygon(pts, fill=YELLOW)


class Persona(_CardBase):
    """«Тест на …» / «кто ты»: вопросы без правильного ответа и расшифровка в конце."""
    IN, OUT, INTRO, RESULT = 0.5, 0.35, 2.0, 5.5

    def __init__(self, spec: dict):
        super().__init__(spec)
        self.title = str(spec.get("title_screen") or spec.get("test_name") or spec.get("title") or "Тест").strip()
        self.qs = [q for q in spec.get("questions") or [] if q.get("q") and len([o for o in q.get("options") or [] if str(o).strip()]) >= 2]
        self.results = [r for r in spec.get("results") or [] if str(r or "").strip()][:4]
        self.T = float(spec.get("timer") or 4.0)
        self.qd = self.IN + self.T + self.OUT
        self.n = len(self.qs)
        self.duration = self.INTRO + self.n * self.qd + self.RESULT
        self.thumb_t = self.INTRO + self.IN + 0.6
        self.card_y1 = 470
        self.ring_cy = self.CARD_Y0 + 150
        self.breaks = [self.INTRO + i * self.qd for i in range(1, self.n + 1)]
        self._cache: dict = {}

    def _rows(self, items: list[str], tall: bool = False, prefix: str = "") -> list[Sprite]:
        n = len(items)
        top = self.card_y1 + 44
        avail = 1690 - top
        gap = 22
        rh = int(min(230 if tall else 168, (avail - gap * (n - 1)) / max(1, n)))
        out = []
        for k, txt in enumerate(items):
            y = top + k * (rh + gap)

            def fn(img, ox, oy, k=k, txt=txt):
                D.rrect(img, (0, 0, 1020, rh), 30, fill=(255, 255, 255, 16), outline=(255, 255, 255, 30), width=2)
                d = ImageDraw.Draw(img, "RGBA")
                r = 44
                col = TIER[k % 4]
                d.ellipse([34, rh / 2 - r, 34 + 2 * r, rh / 2 + r], fill=(*col, 255))
                fl = D.font("wide", 44, "black")
                lab = LETTERS[k]
                b = fl.getbbox(lab)
                d.text((34 + r - (b[0] + b[2]) / 2, rh / 2 - (b[1] + b[3]) / 2), lab, font=fl, fill=NAVY_TXT if k < 3 else (255, 255, 255, 255))
                t2 = (prefix.format(L=lab) if prefix else "") + txt
                f, ls = D.fit(t2, "wide", "semibold", 40 if not tall else 34, 840, 3, 22)
                bh = D.block_h(ls, f, 1.1)
                D.text_block(d, ls, f, 150, (rh - bh) / 2, (255, 255, 255, 255), spacing=1.1)
            out.append(_sprite_from(fn, (30, y, 1050, y + rh)))
        return out

    def _get(self, i: int) -> dict:
        if i not in self._cache:
            q = self.qs[i]
            opts = [str(o).strip() for o in q["options"] if str(o).strip()][:4]
            self._cache = {i: {"card": self._card(self.card_y1, f"ВОПРОС {i + 1} ИЗ {self.n}", q["q"],
                                                  (60, self.CARD_Y0 + 100, 770, self.card_y1 - self.CARD_Y0 - 130)),
                               "rows": self._rows(opts)}}
        return self._cache[i]

    def frame(self, t: float) -> Image.Image:
        c = self.bg.copy()
        if t < self.INTRO:
            if not hasattr(self, "_intro"):
                self._intro = self._card(self.card_y1, "ЗАПОМИНАЙ СВОИ ОТВЕТЫ", self.title,
                                         (60, self.CARD_Y0 + 100, 770, self.card_y1 - self.CARD_Y0 - 130))
            self._intro.put(c, a=D.ease_out(t / 0.35), s=0.92 + 0.08 * D.ease_back(t / 0.5))
            self._ring(c, self.ring_cy, 1.0, str(self.n))
            return c
        u0 = t - self.INTRO
        i = int(u0 // self.qd)
        if i >= self.n:
            u = u0 - self.n * self.qd
            if not hasattr(self, "_res"):
                self._res = (self._card(self.card_y1, "РЕЗУЛЬТАТ", "Каких ответов у тебя больше?",
                                        (60, self.CARD_Y0 + 100, 770, self.card_y1 - self.CARD_Y0 - 130), done=True),
                             self._rows(self.results, tall=True, prefix="Больше {L} — "))
            card, rows = self._res
            card.put(c, a=D.ease_out(u / 0.35))
            self._ring(c, self.ring_cy, 0, "", ok=True)
            for k, r in enumerate(rows):
                x = (u - 0.3 - 0.25 * k) / 0.4
                r.put(c, a=D.ease_out(x), dx=70 * (1 - D.ease_out(x)))
            return c
        u = u0 - i * self.qd
        g = self._get(i)
        t_out = self.IN + self.T
        oa = 1 - D.ease_out((u - t_out) / self.OUT) if u > t_out else 1.0
        g["card"].put(c, a=min(D.ease_out(u / 0.3), oa))
        for k, r in enumerate(g["rows"]):
            x = (u - 0.12 - 0.08 * k) / 0.32
            r.put(c, a=min(D.ease_out(x), oa), dx=70 * (1 - D.ease_out(x)))
        left = self.T - min(self.T, max(0.0, u - self.IN))
        self._ring(c, self.ring_cy, left / self.T, str(max(1, math.ceil(left - 1e-6))) if left > 0 else "1")
        return c

    def sounds(self, mix: S.Mix) -> None:
        pop, wh = S.pop(), S.whoosh()
        mix.add(0, wh, 0.7)
        for i in range(self.n):
            s0 = self.INTRO + i * self.qd
            mix.add(s0 - 0.1, wh, 0.7)
            for k in range(len(self.qs[i]["options"][:4])):
                mix.add(s0 + 0.12 + 0.08 * k, pop, 0.6)
            mix.ticks(s0 + self.IN, self.T, 1.0, 1.0)
        r0 = self.INTRO + self.n * self.qd
        mix.add(r0, S.finale(), 0.8)
        for k in range(len(self.results)):
            mix.add(r0 + 0.3 + 0.25 * k, pop, 0.6)


TEMPLATES = {"english": English, "ladder": Ladder, "persona": Persona}
