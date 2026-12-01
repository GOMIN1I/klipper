"""LIVE-режим: смотрим стрим в прямом эфире и режем клипы прямо во время трансляции.

Одна LiveSession на канал, внутри — фоновые потоки:
  * запись: yt-dlp находит HLS эфира, ffmpeg (-c copy) пишет 30-секундные .ts куски (скользящий буфер);
  * чат: Twitch — анонимный IRC, Kick — Pusher websocket (минимальный клиент на stdlib);
  * детектор (каждые ~5 с): всплеск чата против медианы/MAD, хайп-слова, громкость звука;
  * нарезка: через live_post секунд после момента склеиваем нужные куски в mp4 и ставим обычное
    задание в очередь (jobs.runner().start) с chat_times для оценки моментов.

Чистая логика (разбор ссылок, IRC, websocket-кадры, оценка момента, время кусков) — маленькие функции,
их проверяет tests/test_live.py без сети.
"""
from __future__ import annotations

import base64
import bisect
import collections
import json
import logging
import math
import os
import queue
import random
import re
import shutil
import socket
import ssl
import statistics
import struct
import subprocess
import threading
import time
import urllib.parse
import uuid
from pathlib import Path

from . import paths

log = logging.getLogger("klipper.live")

DEFAULTS = {"live_quality": 720, "live_buffer_min": 20, "live_keep_full": False, "live_sensitivity": 6,
            "live_min_gap": 75, "live_max_per_hour": 12, "live_pre": 35, "live_post": 20}

SEGMENT_SECONDS = 30
OFFLINE_END = 180          # канал оффлайн дольше — сессия закончена
STALL_SECONDS = 45         # ffmpeg ничего не пишет столько — перезапуск
WIN = 15.0                 # окно «сейчас» для чата
HIST = 600.0               # окно базовой линии (10 мин)
HOLD = 10.0                # сколько держим кандидата, ища пик
PEAK_LAG = 5.0             # чат реагирует позже события
CHAT_KEEP = 900.0          # храним чат 15 мин
UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/131.0.0.0 Safari/537.36")
PUSHER_URL = ("wss://ws-us2.pusher.com/app/32cbd69e4b950bf97679?protocol=7&client=js"
              "&version=8.4.0-rc2&flash=false")
TERMINAL = ("ended", "error", "stopped")


def _setting(key: str):
    d = DEFAULTS[key]
    try:
        from .store import get as store
        v = store().settings().get(key, d)
    except Exception:  # noqa: BLE001
        v = d
    if v is None:
        return d
    try:
        if isinstance(d, bool):
            return bool(v)
        if isinstance(d, int):
            return int(float(v))
        return float(v)
    except (TypeError, ValueError):
        return d


def _settings_dict() -> dict:
    try:
        from .store import get as store
        return store().settings()
    except Exception:  # noqa: BLE001
        return {}


# --- ссылки ------------------------------------------------------------------------------------
_RESERVED = {"videos", "directory", "p", "settings", "search", "popout", "embed", "downloads", "jobs", "turbo",
             "subscriptions", "inventory", "wallet", "friends", "messages", "login", "signup", "categories",
             "following", "browse", "clips", "category", "api", "dashboard"}


def parse_channel(text: str) -> tuple[str | None, str] | None:
    """'nick' | 'twitch.tv/nick' | 'https://kick.com/nick' -> (platform|None, channel). None — не канал."""
    t = (text or "").strip().strip("\"'").strip()
    if not t:
        return None
    m = re.match(r"^(?:https?://)?(?:www\.|m\.)?(twitch\.tv|kick\.com)/@?([A-Za-z0-9_-]{2,30})/?(?:[?#].*)?$",
                 t, re.I)
    if m:
        site = "twitch" if m.group(1).lower().startswith("twitch") else "kick"
        name = m.group(2).lower()
        if name in _RESERVED:
            return None
        if site == "twitch" and not re.fullmatch(r"[a-z0-9_]{2,25}", name):
            return None
        return site, name
    if re.match(r"^(?:https?://)?(?:www\.|m\.)?(twitch\.tv|kick\.com)/", t, re.I):
        return None                                   # запись, клип и т.п. — не канал
    m = re.fullmatch(r"(twitch|kick)\s*[:/]\s*@?([A-Za-z0-9_-]{2,30})", t, re.I)
    if m:
        return m.group(1).lower(), m.group(2).lower()
    t = t.lstrip("@")
    if re.fullmatch(r"[A-Za-z0-9_]{2,25}", t):
        return None, t.lower()
    return None


def channel_url(platform: str, channel: str) -> str:
    return f"https://kick.com/{channel}" if platform == "kick" else f"https://www.twitch.tv/{channel}"


# --- чат: разбор сообщений ---------------------------------------------------------------------
_LAUGH = re.compile(
    r"(?:\b(?:kekw|kek|lul|lulw|omegalul|lmao+|lmfao|rofl|xd+|icant|кек|лол|ор[уy]+|ржу|ржака|хд+)\b"
    r"|(?:а?ха){2,}|(?:ах){2,}|(?:хе){2,}|(?:ha){3,}|(?:ja){3,}|пх[ах]+|😂|🤣)", re.I)
_HYPE = re.compile(
    r"(?:\b(?:pog|pogchamp|poggers|pogu|wtf|omg|ez|gg|w+|wow|clip\w*|жест[ьи]|жееесть|клип\w*|имба|вау|о+г+о+"
    r"|капец|нифига|ничего себе|офигеть|ебать|сука|бля\w*)\b|!{3,}|🔥|😱|😮)", re.I)
_PLUS = re.compile(r"^\s*(?:\+\s*)+$|^\s*\+1\s*$")
_WHAT = re.compile(r"\?{3,}|^\s*\?+\s*$|^\s*(?:что|шо|чо|what)\s*\?+\s*$", re.I)


def classify_message(text: str) -> str:
    """'' | 'laugh' | 'plus' | 'what' | 'hype'."""
    t = (text or "").strip()
    if not t:
        return ""
    if _PLUS.search(t):
        return "plus"
    if _LAUGH.search(t):
        return "laugh"
    if _WHAT.search(t):
        return "what"
    if _HYPE.search(t):
        return "hype"
    return ""


def parse_irc(line: str) -> dict:
    """Строка IRC -> {tags, prefix, nick, command, params}. Последний параметр после ' :' — текст."""
    line = line.rstrip("\r\n")
    tags: dict = {}
    if line.startswith("@"):
        raw, _, line = line.partition(" ")
        for kv in raw[1:].split(";"):
            k, _, v = kv.partition("=")
            tags[k] = v
    prefix = ""
    if line.startswith(":"):
        prefix, _, line = line[1:].partition(" ")
    trailing = None
    if " :" in line:
        line, _, trailing = line.partition(" :")
    elif line.startswith(":"):
        trailing, line = line[1:], ""
    parts = line.split()
    cmd = parts[0].upper() if parts else ""
    params = parts[1:]
    if trailing is not None:
        params.append(trailing)
    nick = prefix.split("!", 1)[0] if prefix else ""
    return {"tags": tags, "prefix": prefix, "nick": nick, "command": cmd, "params": params}


def irc_privmsg(line: str) -> tuple[str, str] | None:
    """PRIVMSG -> (user, text), иначе None. /me (ACTION) разворачивается в текст."""
    m = parse_irc(line)
    if m["command"] != "PRIVMSG" or len(m["params"]) < 2:
        return None
    text = m["params"][-1]
    if text.startswith("\x01ACTION ") and text.endswith("\x01"):
        text = text[8:-1]
    user = m["tags"].get("display-name") or m["nick"]
    return user, text


def kick_message(raw: str) -> tuple[str, str] | None:
    """Сообщение Pusher с ChatMessageEvent -> (user, text)."""
    try:
        msg = json.loads(raw)
    except (ValueError, TypeError):
        return None
    if not isinstance(msg, dict) or msg.get("event") != "App\\Events\\ChatMessageEvent":
        return None
    data = msg.get("data")
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except ValueError:
            return None
    if not isinstance(data, dict):
        return None
    text = str(data.get("content") or "")
    text = re.sub(r"\[emote:\d+:([^\]]+)\]", r" \1 ", text).strip()
    user = str(((data.get("sender") or {}).get("username")) or "")
    return user, text


# --- websocket (RFC 6455, только то, что нужно) ------------------------------------------------
def ws_encode(payload: bytes | str, opcode: int = 0x1, mask: bool = True, fin: bool = True,
              mask_key: bytes | None = None) -> bytes:
    if isinstance(payload, str):
        payload = payload.encode("utf-8")
    head = bytearray([(0x80 if fin else 0) | (opcode & 0x0F)])
    n = len(payload)
    mbit = 0x80 if mask else 0
    if n < 126:
        head.append(mbit | n)
    elif n < 65536:
        head.append(mbit | 126)
        head += struct.pack("!H", n)
    else:
        head.append(mbit | 127)
        head += struct.pack("!Q", n)
    if mask:
        key = mask_key or os.urandom(4)
        head += key
        payload = bytes(b ^ key[i % 4] for i, b in enumerate(payload))
    return bytes(head) + payload


def ws_decode(buf: bytes) -> tuple[tuple[bool, int, bytes] | None, int]:
    """-> ((fin, opcode, payload), сколько байт съедено) или (None, 0), если кадр ещё не весь."""
    if len(buf) < 2:
        return None, 0
    b0, b1 = buf[0], buf[1]
    fin, opcode = bool(b0 & 0x80), b0 & 0x0F
    masked, n = bool(b1 & 0x80), b1 & 0x7F
    pos = 2
    if n == 126:
        if len(buf) < 4:
            return None, 0
        n = struct.unpack("!H", buf[2:4])[0]
        pos = 4
    elif n == 127:
        if len(buf) < 10:
            return None, 0
        n = struct.unpack("!Q", buf[2:10])[0]
        pos = 10
    key = b""
    if masked:
        if len(buf) < pos + 4:
            return None, 0
        key = buf[pos:pos + 4]
        pos += 4
    if len(buf) < pos + n:
        return None, 0
    data = bytes(buf[pos:pos + n])
    if masked:
        data = bytes(b ^ key[i % 4] for i, b in enumerate(data))
    return (fin, opcode, data), pos + n


class WSClient:
    """Минимальный websocket-клиент: TLS-сокет, рукопожатие, текстовые кадры, ping/pong."""

    def __init__(self, url: str, headers: dict | None = None, timeout: float = 15):
        u = urllib.parse.urlparse(url)
        secure = u.scheme == "wss"
        host, port = u.hostname, u.port or (443 if secure else 80)
        raw = socket.create_connection((host, port), timeout=timeout)
        self.sock = ssl.create_default_context().wrap_socket(raw, server_hostname=host) if secure else raw
        self.buf = b""
        self._frag: list[bytes] = []
        key = base64.b64encode(os.urandom(16)).decode()
        path = (u.path or "/") + ("?" + u.query if u.query else "")
        lines = [f"GET {path} HTTP/1.1", f"Host: {host}", "Upgrade: websocket", "Connection: Upgrade",
                 f"Sec-WebSocket-Key: {key}", "Sec-WebSocket-Version: 13"]
        lines += [f"{k}: {v}" for k, v in (headers or {}).items()]
        self.sock.sendall(("\r\n".join(lines) + "\r\n\r\n").encode())
        resp = b""
        while b"\r\n\r\n" not in resp:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise ConnectionError("websocket: сервер закрыл соединение при рукопожатии")
            resp += chunk
            if len(resp) > 65536:
                raise ConnectionError("websocket: слишком длинный ответ")
        head, _, rest = resp.partition(b"\r\n\r\n")
        status = head.split(b"\r\n", 1)[0].decode("latin-1")
        if " 101" not in status:
            raise ConnectionError("websocket: " + status)
        self.buf = rest

    def send_text(self, text: str):
        self.sock.sendall(ws_encode(text, 0x1))

    def recv_text(self, timeout: float = 1.0) -> str | None:
        """Следующее текстовое сообщение или None по таймауту. ConnectionError — соединение закрыто."""
        deadline = time.time() + timeout
        while True:
            frame, used = ws_decode(self.buf)
            if frame:
                self.buf = self.buf[used:]
                fin, op, data = frame
                if op == 0x9:
                    self.sock.sendall(ws_encode(data, 0xA))
                    continue
                if op == 0xA:
                    continue
                if op == 0x8:
                    raise ConnectionError("websocket закрыт сервером")
                if op in (0x1, 0x2, 0x0):
                    self._frag.append(data)
                    if fin:
                        msg = b"".join(self._frag)
                        self._frag = []
                        return msg.decode("utf-8", "replace")
                continue
            left = deadline - time.time()
            if left <= 0:
                return None
            self.sock.settimeout(left)
            try:
                chunk = self.sock.recv(65536)
            except (socket.timeout, TimeoutError):
                return None
            if not chunk:
                raise ConnectionError("websocket: соединение оборвалось")
            self.buf += chunk

    def close(self):
        try:
            self.sock.sendall(ws_encode(b"", 0x8))
        except Exception:  # noqa: BLE001
            pass
        try:
            self.sock.close()
        except Exception:  # noqa: BLE001
            pass


# --- куски записи: время и выбор ---------------------------------------------------------------
def parse_segment_csv(text: str) -> list[tuple[str, float, float]]:
    out = []
    for line in (text or "").splitlines():
        parts = line.strip().rsplit(",", 2)
        if len(parts) != 3:
            continue
        try:
            out.append((parts[0].strip('"'), float(parts[1]), float(parts[2])))
        except ValueError:
            continue
    return out


def run_anchor(done: list[dict], fallback: float) -> float:
    """Настенное время нулевой секунды записи (одного запуска ffmpeg).
    Готовый кусок закрывается, когда приходит его последний кадр: mtime ≈ wall(end). Первый кусок
    обычно с «запасом» (HLS отдаёт пару старых сегментов разом), поэтому его не берём, если есть другие."""
    vals = [s["mtime"] - s["end"] for s in sorted(done, key=lambda s: s["end"]) if s.get("mtime")]
    if len(vals) > 1:
        vals = vals[1:]
    if not vals:
        return fallback
    return statistics.median(vals[-5:])


def plan_snippet(segs: list[dict], t0: float, t1: float) -> dict | None:
    """Какие куски склеить для отрезка [t0, t1] (настенное время).
    segs: {path, run, wall_start, wall_end}. Берём один запуск записи (между запусками бывают дыры).
    -> {files, offset (сек от начала первого куска), duration, wall_start}."""
    by_run: dict = collections.defaultdict(list)
    for s in segs:
        if s["wall_end"] > t0 and s["wall_start"] < t1 and s["wall_end"] > s["wall_start"]:
            by_run[s["run"]].append(s)
    if not by_run:
        return None

    def overlap(lst):
        return sum(min(t1, s["wall_end"]) - max(t0, s["wall_start"]) for s in lst)

    best = sorted(max(by_run.values(), key=overlap), key=lambda s: s["wall_start"])
    first, last = best[0], best[-1]
    start = max(t0, first["wall_start"])
    end = min(t1, last["wall_end"])
    if end - start < 1:
        return None
    return {"files": [s["path"] for s in best], "offset": round(start - first["wall_start"], 3),
            "duration": round(end - start, 3), "wall_start": start}


def chat_times_for(chat_t: list[float], wall_start: float, duration: float) -> list[float]:
    """Времена сообщений относительно начала отрезка."""
    lo = bisect.bisect_left(chat_t, wall_start)
    hi = bisect.bisect_right(chat_t, wall_start + duration)
    return [round(t - wall_start, 2) for t in chat_t[lo:hi]]


def bins(times: list[float], now: float, n: int = 60, step: float = 10.0) -> list[float]:
    """Сообщений в минуту в n окнах по step секунд, последнее окно кончается в now."""
    out = []
    for i in range(n, 0, -1):
        a, b = now - i * step, now - (i - 1) * step
        cnt = bisect.bisect_right(times, b) - bisect.bisect_right(times, a)
        out.append(round(cnt * 60.0 / step, 1))
    return out


def norm_db(db: float) -> float:
    return max(0.0, min(1.0, (db + 60.0) / 60.0))


# --- детектор ----------------------------------------------------------------------------------
_KIND_REASON = {"laugh": "смех", "plus": "плюсы в чат", "what": "«???» в чате", "hype": "хайп в чате"}


def threshold(sensitivity: float) -> float:
    s = max(1.0, min(10.0, float(sensitivity)))
    return round(10.0 - 0.75 * s, 2)          # 1 → 9.25, 6 → 5.5, 10 → 2.5


def score_moment(now: float, chat: list[tuple[float, str]], audio: list[tuple[float, float]],
                 chat_ok: bool = True, since: float | None = None) -> tuple[float, str, dict]:
    """Оценка «сейчас» 0..10. chat — [(t, kind)] по возрастанию t, audio — [(t, dB)] по секундам."""
    info: dict = {"chat": 0.0, "hype": 0.0, "audio": 0.0, "ratio": 0.0}
    reasons: list[str] = []
    chat_active = False
    times = [c[0] for c in chat]
    if chat_ok and times:
        lo = bisect.bisect_right(times, now - WIN)
        hi = bisect.bisect_right(times, now)
        n = hi - lo
        hist_start = now - WIN - HIST
        if since is not None:
            hist_start = max(hist_start, since)
        counts = []
        k = 1
        while True:
            b_end = now - WIN * k
            b_start = b_end - WIN
            if b_start < hist_start - 1e-6:
                break
            counts.append(bisect.bisect_right(times, b_end) - bisect.bisect_right(times, b_start))
            k += 1
        if len(counts) >= 4:
            med = statistics.median(counts)
            mad = statistics.median([abs(c - med) for c in counts])
            spread = max(1.4826 * mad, math.sqrt(med), 1.0)
            ratio = n / max(med, 1.5)
            z = (n - med) / spread
            info.update(ratio=round(ratio, 2), z=round(z, 2), n=n, median=med)
            chat_active = med >= 0.5 or n >= 6
            if n >= 6 and z >= 2 and ratio >= 1.6:
                info["chat"] = min(6.0, max(0.0, 2 * math.log2(ratio)))
                reasons.append(f"чат взорвался ×{round(ratio)}" if ratio >= 2.5 else f"чат оживился ×{ratio:.1f}")
            if n >= 4:
                cur = collections.Counter(c[1] for c in chat[lo:hi] if c[1])
                b_lo = bisect.bisect_right(times, hist_start)
                base = chat[b_lo:lo]
                frac_now = sum(cur.values()) / n
                frac_base = (sum(1 for c in base if c[1]) / len(base)) if base else 0.0
                excess = frac_now - frac_base
                if excess > 0.08 and cur:
                    info["hype"] = min(2.5, excess * 5)
                    reasons.append(_KIND_REASON[cur.most_common(1)[0][0]])
    if audio:
        a_t = [a[0] for a in audio]
        last = a_t[-1]
        recent = [db for t, db in audio if t > last - 8]
        base = [db for t, db in audio if now - WIN - HIST < t <= last - 8]
        if len(base) >= 60 and recent and last > now - 25:
            med = statistics.median(base)
            top = sorted(recent, reverse=True)[:max(1, len(recent) // 2)]
            diff = sum(top) / len(top) - med
            info["audio_db"] = round(diff, 1)
            info["audio"] = min(3.0, max(0.0, (diff - 2.0) / 2.5))
            if info["audio"] >= 2:
                reasons.append("очень громко")
            elif info["audio"] >= 0.5:
                reasons.append("громкий звук")
    if chat_active:
        total = info["chat"] + info["hype"] + info["audio"]
    else:
        total = info["audio"] * 2.6                  # чата нет — ловим только по звуку
    total = round(max(0.0, min(10.0, total)), 2)
    return total, ", ".join(reasons), info


class Detector:
    """Пороги, удержание кандидата до пика, минимальный зазор и лимит в час."""

    def __init__(self):
        self.cand: dict | None = None
        self.fired: list[float] = []
        self.last_score = 0.0

    def note(self, t: float):
        self.fired.append(t)

    def can_fire(self, now: float, min_gap: float, max_per_hour: int) -> bool:
        if self.fired and now - PEAK_LAG - max(self.fired) < min_gap:
            return False
        return sum(1 for t in self.fired if now - t < 3600) < max_per_hour

    def tick(self, now: float, chat, audio, chat_ok: bool = True, sensitivity: float = 6, min_gap: float = 75,
             max_per_hour: int = 12, since: float | None = None) -> dict | None:
        score, reason, info = score_moment(now, chat, audio, chat_ok, since)
        self.last_score = score
        thr = threshold(sensitivity)
        if self.cand is not None:
            if score > self.cand["score"]:
                self.cand.update(score=score, reason=reason or self.cand["reason"], t=now, info=info)
            if score < thr or now - self.cand["first"] >= HOLD:
                c, self.cand = self.cand, None
                m = {"t_wall": c["t"] - PEAK_LAG, "score": round(c["score"], 1),
                     "reason": c["reason"] or "всплеск", "info": c["info"]}
                self.fired.append(m["t_wall"])
                return m
            return None
        if score >= thr and self.can_fire(now, min_gap, max_per_hour):
            self.cand = {"score": score, "reason": reason, "t": now, "first": now, "info": info}
        return None


# --- ffmpeg-помощники --------------------------------------------------------------------------
def _run(cmd: list[str], timeout: float = 120) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout)


def probe_duration(path: Path) -> float:
    try:
        r = _run([paths.FFPROBE, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)], 30)
        return float(r.stdout.decode().strip().splitlines()[0])
    except Exception:  # noqa: BLE001
        return 0.0


def pcm_levels(path: Path, rate: int = 8000) -> list[float]:
    """Громкость (dBFS) по секундам: звук в 8 кГц моно, RMS на каждую секунду."""
    import numpy as np
    try:
        r = _run([paths.FFMPEG, "-hide_banner", "-loglevel", "error", "-nostdin", "-i", str(path),
                  "-vn", "-sn", "-dn", "-ac", "1", "-ar", str(rate), "-f", "s16le", "-"], 60)
    except Exception:  # noqa: BLE001
        return []
    raw = r.stdout[: len(r.stdout) // 2 * 2]
    a = np.frombuffer(raw, dtype="<i2").astype(np.float32)
    n = len(a) // rate
    if n <= 0:
        return []
    blocks = a[: n * rate].reshape(n, rate)
    rms = np.sqrt(np.mean(blocks * blocks, axis=1))
    return [round(float(x), 2) for x in 20 * np.log10(rms / 32768.0 + 1e-9)]


def _concat_escape(p: str) -> str:
    return "file '" + p.replace("\\", "/").replace("'", "'\\''") + "'"


def build_snippet(plan: dict, out: Path, work: Path) -> None:
    """Склейка кусков (concat, -c copy) и обрезка в mp4; если copy не вышел — перекодирование x264."""
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = None
    if len(plan["files"]) == 1:
        src = Path(plan["files"][0])
    else:
        lst = work / f"concat_{out.stem}.txt"
        lst.write_text("\n".join(_concat_escape(f) for f in plan["files"]) + "\n", encoding="utf-8")
        tmp = work / f"concat_{out.stem}.ts"
        r = _run([paths.FFMPEG, "-hide_banner", "-loglevel", "error", "-nostdin", "-y", "-f", "concat", "-safe", "0",
                  "-i", str(lst), "-map", "0:v:0?", "-map", "0:a:0?", "-c", "copy", "-f", "mpegts", str(tmp)], 180)
        lst.unlink(missing_ok=True)
        if not tmp.exists() or tmp.stat().st_size < 1000:
            raise RuntimeError("не склеились куски записи: " + r.stderr.decode("utf-8", "replace")[-300:])
        src = tmp
    try:
        ss, dur = f"{plan['offset']:.3f}", f"{plan['duration']:.3f}"
        base = [paths.FFMPEG, "-hide_banner", "-loglevel", "error", "-nostdin", "-y", "-ss", ss, "-i", str(src),
                "-t", dur, "-map", "0:v:0?", "-map", "0:a:0?", "-avoid_negative_ts", "make_zero"]
        _run(base + ["-c", "copy", "-movflags", "+faststart", str(out)], 180)
        got = probe_duration(out) if out.exists() else 0.0
        if got < min(5.0, plan["duration"] * 0.5):
            log.info("copy-обрезка не вышла (%.1f с), перекодирую", got)
            r = _run(base + ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-c:a", "aac", "-b:a", "160k",
                             "-movflags", "+faststart", str(out)], 600)
            if not out.exists() or probe_duration(out) < 1:
                raise RuntimeError("не получилось вырезать момент: " + r.stderr.decode("utf-8", "replace")[-300:])
    finally:
        if tmp:
            tmp.unlink(missing_ok=True)


class _Offline(Exception):
    pass


def pusher_url(app_key: str, cluster: str) -> str:
    return (f"wss://ws-{cluster}.pusher.com/app/{app_key}?protocol=7&client=js&version=8.4.0-rc2&flash=false")


def _kick_ws_url(channel_id) -> str:
    """Актуальный ключ/кластер Pusher для чата канала (Kick меняет ключ; так делает и их сайт).
    Если не вышло — старый общеизвестный адрес."""
    import requests
    try:
        body = {"client": {"id": str(uuid.uuid4()), "type": "web"},
                "capabilities": {"accepted_providers": [{"provider": "pusher"}]}}
        r = requests.post(f"https://web.kick.com/api/v1/realtime/channels/{channel_id}/chat/connection", json=body,
                          timeout=15, headers={"User-Agent": UA, "Accept": "application/json",
                                               "Origin": "https://kick.com", "Referer": "https://kick.com/"})
        for c in ((r.json() or {}).get("data") or {}).get("connections") or []:
            cr = c.get("credentials") or {}
            if c.get("provider") == "pusher" and cr.get("app_key") and cr.get("cluster"):
                return pusher_url(cr["app_key"], cr["cluster"])
    except Exception as e:  # noqa: BLE001
        log.info("kick realtime config: %s", e)
    return PUSHER_URL


def _kick_api(slug: str) -> dict:
    import requests
    last = None
    for url in (f"https://kick.com/api/v2/channels/{slug}", f"https://kick.com/api/v1/channels/{slug}"):
        try:
            r = requests.get(url, timeout=15, headers={"User-Agent": UA, "Accept": "application/json",
                                                       "Accept-Language": "en-US,en;q=0.9",
                                                       "Referer": f"https://kick.com/{slug}"})
            if r.status_code == 404:
                raise _Offline("канал не найден на Kick")
            r.raise_for_status()
            return r.json()
        except _Offline:
            raise
        except Exception as e:  # noqa: BLE001
            last = e
    raise ConnectionError(f"Kick не отдал данные канала: {last}")


# --- сессия ------------------------------------------------------------------------------------
class LiveSession:
    def __init__(self, platform: str, channel: str, source_id: str | None = None, platform_known: bool = True):
        self.id = uuid.uuid4().hex[:8]
        self.platform = platform
        self.channel = channel
        self.source_id = source_id
        self.platform_known = threading.Event()
        if platform_known:
            self.platform_known.set()
        self.started = time.time()
        stamp = time.strftime("%Y%m%d-%H%M%S")
        self.root = paths.DATA / "live" / channel
        self.dir = self.root / stamp
        self.clips_dir = self.root / "clips_src"
        self.lock = threading.RLock()
        self.stop_ev = threading.Event()
        self.state = "connecting"
        self.error = ""
        self.chat_ok = False
        self.chat_error = ""
        self.ended_at: float | None = None
        self.proc: subprocess.Popen | None = None
        self.run = 0
        self.run_t0: dict[int, float] = {}
        self.segs: dict[str, dict] = {}
        self.done_seconds = 0.0          # записано всего (включая удалённые из буфера)
        self.chat: collections.deque = collections.deque()   # (t, kind, user, text)
        self.chat_since: float | None = None
        self.audio_seg: dict[str, list[float]] = {}
        self.audio_final: set[str] = set()
        self.moments: list[dict] = []
        self.detector = Detector()
        self.cut_q: queue.Queue = queue.Queue()
        self._chat_close = None
        self._threads: list[threading.Thread] = []
        self._cleaned = False

    # --- общее ---------------------------------------------------------------------------------
    @property
    def terminal(self) -> bool:
        return self.state in TERMINAL

    def start(self):
        self.dir.mkdir(parents=True, exist_ok=True)
        self.clips_dir.mkdir(parents=True, exist_ok=True)
        self._prune_old_clips()
        for name, fn in (("rec", self._record_loop), ("chat", self._chat_loop), ("detect", self._detect_loop),
                         ("cut", self._cut_loop)):
            t = threading.Thread(target=self._guard, args=(name, fn), daemon=True, name=f"live-{name}-{self.channel}")
            self._threads.append(t)
            t.start()

    def _guard(self, name, fn):
        try:
            fn()
        except Exception as e:  # noqa: BLE001
            log.exception("live %s %s", name, self.channel)
            if name in ("rec", "detect"):
                self._finish("error", f"Сбой ({name}): {e}")

    def _set(self, **kw):
        with self.lock:
            changed = any(getattr(self, k) != v for k, v in kw.items())
            for k, v in kw.items():
                setattr(self, k, v)
        if changed:
            _poke()

    def stop(self):
        self._finish("stopped")

    def _finish(self, state: str, error: str = ""):
        with self.lock:
            if self.terminal:
                return
            self.state = state
            if error:
                self.error = error
            self.ended_at = time.time()
            self.stop_ev.set()
            proc = self.proc
            closer = self._chat_close
        log.info("live %s: %s %s", self.channel, state, error)
        _kill(proc)
        if closer:
            try:
                closer()
            except Exception:  # noqa: BLE001
                pass
        _poke(final=True)

    def _prune_old_clips(self):
        try:
            cutoff = time.time() - 7 * 86400
            for f in self.clips_dir.glob("*.mp4"):
                if f.stat().st_mtime < cutoff:
                    f.unlink(missing_ok=True)
        except Exception:  # noqa: BLE001
            log.debug("prune clips_src", exc_info=True)

    # --- запись --------------------------------------------------------------------------------
    def _resolve(self) -> tuple[str, dict]:
        """-> (HLS url, http-заголовки). _Offline — канал не в эфире."""
        q = _setting("live_quality")
        tried_twitch = False
        if self.platform == "twitch" or not self.platform_known.is_set():
            tried_twitch = True
            try:
                url, hdr = self._ydl_url(f"https://www.twitch.tv/{self.channel}", q)
                self._fix_platform("twitch")
                return url, hdr
            except _Offline:
                if self.platform_known.is_set():
                    raise
        # Kick (или ник неизвестной площадки, не найденный на Twitch)
        api_err = None
        data = None
        try:
            data = _kick_api(self.channel)
        except _Offline:
            if tried_twitch and not self.platform_known.is_set():
                raise _Offline("канал не в эфире")
            raise
        except Exception as e:  # noqa: BLE001
            api_err = e
        if data is not None and not data.get("livestream"):
            raise _Offline("канал не в эфире")
        try:
            url, hdr = self._ydl_url(f"https://kick.com/{self.channel}", q)
            self._fix_platform("kick")
            return url, hdr
        except _Offline:
            raise
        except Exception as e:  # noqa: BLE001
            pb = (data or {}).get("playback_url")
            if pb:
                self._fix_platform("kick")
                return pb, {"User-Agent": UA, "Referer": "https://kick.com/", "Origin": "https://kick.com"}
            if api_err is not None and tried_twitch and not self.platform_known.is_set():
                raise _Offline("канал не в эфире") from e
            raise ConnectionError(f"Kick не отдаёт эфир: {e}") from e

    def _fix_platform(self, platform: str):
        if not self.platform_known.is_set():
            with self.lock:
                self.platform = platform
            self.platform_known.set()

    def _ydl_url(self, page: str, q: int) -> tuple[str, dict]:
        import yt_dlp
        from .engine import sources
        opts = sources._ydl_opts(_settings_dict(), skip_download=True, format=f"best[height<={q}]/best")
        try:
            with yt_dlp.YoutubeDL(opts) as y:
                d = y.extract_info(page, download=False)
        except Exception as e:  # noqa: BLE001
            t = str(e).lower()
            if any(x in t for x in ("not currently live", "is offline", "does not exist", "not live",
                                    "no video formats", "404")):
                raise _Offline(str(e)) from e
            raise
        if not d:
            raise _Offline("пустой ответ")
        if d.get("is_live") is False or d.get("live_status") in ("was_live", "not_live", "post_live"):
            raise _Offline("канал не в эфире")
        url = d.get("url")
        hdr = d.get("http_headers") or {}
        if not url and d.get("requested_formats"):
            url = d["requested_formats"][0].get("url")
            hdr = d["requested_formats"][0].get("http_headers") or hdr
        if not url:
            raise ConnectionError("yt-dlp не нашёл поток")
        return url, hdr

    def _record_loop(self):
        backoff = 3.0
        offline_since: float | None = None
        fast_fails = 0
        while not self.stop_ev.is_set():
            try:
                url, hdr = self._resolve()
            except Exception as e:  # noqa: BLE001
                now = time.time()
                offline_since = offline_since or now
                if isinstance(e, _Offline):
                    self._set(state="offline", error="")
                else:
                    log.info("live %s resolve: %s", self.channel, e)
                    from .engine import sources
                    self._set(state="offline", error=sources.friendly(e) if not isinstance(e, ConnectionError)
                              else str(e))
                if now - offline_since > OFFLINE_END:
                    self._finish("ended")
                    return
                self.stop_ev.wait(15 if isinstance(e, _Offline) else min(backoff, 30))
                backoff = min(backoff * 2, 60)
                continue
            offline_since = None
            ok = self._run_ffmpeg(url, hdr)
            if self.stop_ev.is_set():
                break
            if ok > 60:
                backoff, fast_fails = 3.0, 0
                self.stop_ev.wait(1)
            else:
                fast_fails += 1
                if fast_fails >= 3:
                    self._set(error="Запись прерывается, переподключаюсь")
                self.stop_ev.wait(backoff)
                backoff = min(backoff * 2, 60)
        with self.lock:
            proc = self.proc
        _kill(proc)

    def _run_ffmpeg(self, url: str, hdr: dict) -> float:
        """Запускает ffmpeg для одного «прогона» записи. -> сколько секунд он реально писал."""
        with self.lock:
            self.run += 1
            run = self.run
        pattern = self.dir / f"r{run:03d}_%05d.ts"
        lst = self.dir / f"r{run:03d}.csv"
        logf = self.dir / f"r{run:03d}.log"
        cmd = [paths.FFMPEG, "-hide_banner", "-loglevel", "error", "-y"]
        ua = next((v for k, v in hdr.items() if k.lower() == "user-agent"), None)
        if ua:
            cmd += ["-user_agent", ua]
        extra = "".join(f"{k}: {v}\r\n" for k, v in hdr.items()
                        if k.lower() in ("referer", "origin", "cookie", "authorization"))
        if extra:
            cmd += ["-headers", extra]
        cmd += ["-i", url, "-map", "0:v:0?", "-map", "0:a:0?", "-c", "copy",
                "-f", "segment", "-segment_time", str(SEGMENT_SECONDS), "-reset_timestamps", "1",
                "-segment_list", str(lst), "-segment_list_type", "csv", "-segment_format", "mpegts", str(pattern)]
        t0 = time.time()
        with self.lock:
            self.run_t0[run] = t0
        try:
            lf = open(logf, "wb")
        except OSError as e:
            self._finish("error", f"Не могу писать на диск: {e}")
            return 0
        try:
            try:
                proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=lf)
            except FileNotFoundError:
                self._finish("error", "Не найден ffmpeg")
                return 0
            with self.lock:
                self.proc = proc
            self._set(state="recording")
            last_size, last_growth = -1, time.time()
            while proc.poll() is None and not self.stop_ev.is_set():
                self._scan(run, lst)
                cur = self._current_file(run)
                size = cur.stat().st_size if cur and cur.exists() else 0
                if size != last_size:
                    last_size, last_growth = size, time.time()
                elif time.time() - last_growth > STALL_SECONDS:
                    log.info("live %s: запись встала, перезапуск", self.channel)
                    break
                self.stop_ev.wait(2)
            _kill(proc)
        finally:
            lf.close()
        self._scan(run, lst, final=True)
        with self.lock:
            got = any(s["run"] == run for s in self.segs.values())
        if not got:
            tail = ""
            try:
                tail = logf.read_text("utf-8", "replace").strip().splitlines()[-1][:200]
            except Exception:  # noqa: BLE001
                pass
            if tail:
                log.info("live %s ffmpeg: %s", self.channel, tail)
        return (time.time() - t0) if got else 0.0

    def _current_file(self, run: int) -> Path | None:
        files = sorted(self.dir.glob(f"r{run:03d}_*.ts"))
        return files[-1] if files else None

    def _scan(self, run: int, lst: Path, final: bool = False):
        """Обновляет список кусков запуска run: готовые — из csv, текущий — по файлу."""
        try:
            rows = parse_segment_csv(lst.read_text("utf-8", "replace")) if lst.exists() else []
        except OSError:
            rows = []
        files = sorted(self.dir.glob(f"r{run:03d}_*.ts"))
        now = time.time()
        with self.lock:
            listed = set()
            for name, a, b in rows:
                listed.add(name)
                s = self.segs.get(name)
                p = self.dir / name
                if s is None or not s["done"]:
                    try:
                        mt = p.stat().st_mtime
                    except OSError:
                        continue          # уже удалён из буфера
                    if s is None or not s["done"]:
                        self.done_seconds += max(0.0, b - a)
                    self.segs[name] = {"name": name, "path": str(p), "run": run, "start": a, "end": b,
                                       "mtime": mt, "done": True, "wall_start": 0.0, "wall_end": 0.0}
            pending = [f for f in files if f.name not in listed]
            if final and pending:
                # Windows: terminate не даёт ffmpeg дописать список — досчитываем сами.
                done_end = max((s["end"] for s in self.segs.values() if s["run"] == run and s["done"]), default=0.0)
                for f in pending:
                    d = probe_duration(f)
                    if d <= 0:
                        continue
                    self.segs[f.name] = {"name": f.name, "path": str(f), "run": run, "start": done_end,
                                         "end": done_end + d, "mtime": f.stat().st_mtime, "done": True,
                                         "wall_start": 0.0, "wall_end": 0.0}
                    self.done_seconds += d
                    done_end += d
                pending = []
            for k in [k for k, s in self.segs.items() if s["run"] == run and not s["done"]]:
                del self.segs[k]
            done = [s for s in self.segs.values() if s["run"] == run and s["done"]]
            anchor = run_anchor(done, self.run_t0.get(run, now))
            for s in done:
                s["wall_start"], s["wall_end"] = anchor + s["start"], anchor + s["end"]
            if pending:
                f = pending[-1]
                st = max((s["end"] for s in done), default=0.0)
                ws = anchor + st
                self.segs[f.name] = {"name": f.name, "path": str(f), "run": run, "start": st, "end": None,
                                     "mtime": None, "done": False, "wall_start": ws, "wall_end": max(ws, now)}

    # --- чат -----------------------------------------------------------------------------------
    def _on_chat(self, user: str, text: str):
        t = time.time()
        with self.lock:
            if self.chat_since is None:
                self.chat_since = t
            self.chat.append((t, classify_message(text), user[:40], text[:300]))

    def _chat_loop(self):
        while not self.stop_ev.is_set() and not self.platform_known.wait(2):
            pass
        backoff = 5.0
        while not self.stop_ev.is_set():
            t0 = time.time()
            try:
                if self.platform == "kick":
                    self._kick_chat()
                else:
                    self._twitch_chat()
            except Exception as e:  # noqa: BLE001
                if self.stop_ev.is_set():
                    break
                log.info("live %s chat: %s", self.channel, e)
                kick = self.platform == "kick"
                self._set(chat_ok=False, chat_error=("Чат Kick недоступен — ловлю моменты по звуку" if kick
                                                     else "Чат отключился, переподключаюсь"))
                if kick:
                    backoff = max(backoff, 120)
            finally:
                self._chat_close = None
            if time.time() - t0 > 120:
                backoff = 5.0
            self.stop_ev.wait(backoff)
            backoff = min(backoff * 2, 300)
        self._set(chat_ok=False)

    def _twitch_chat(self):
        sock = socket.create_connection(("irc.chat.twitch.tv", 6667), timeout=20)
        self._chat_close = sock.close
        try:
            nick = f"justinfan{random.randint(10000, 99999)}"
            sock.sendall(f"PASS SCHMOOPIIE\r\nNICK {nick}\r\nJOIN #{self.channel}\r\n".encode())
            sock.settimeout(1.0)
            buf = b""
            last_rx = time.time()
            while not self.stop_ev.is_set():
                try:
                    chunk = sock.recv(65536)
                except (socket.timeout, TimeoutError):
                    if time.time() - last_rx > 400:
                        raise ConnectionError("чат молчит слишком долго")
                    continue
                if not chunk:
                    raise ConnectionError("Twitch закрыл соединение чата")
                last_rx = time.time()
                buf += chunk
                while b"\r\n" in buf:
                    raw, buf = buf.split(b"\r\n", 1)
                    line = raw.decode("utf-8", "replace")
                    if line.startswith("PING"):
                        sock.sendall(("PONG" + line[4:] + "\r\n").encode())
                        continue
                    m = parse_irc(line)
                    cmd = m["command"]
                    if cmd == "PRIVMSG":
                        pm = irc_privmsg(line)
                        if pm:
                            self._on_chat(*pm)
                    elif cmd in ("366", "JOIN"):
                        self._set(chat_ok=True, chat_error="")
                    elif cmd == "RECONNECT":
                        raise ConnectionError("Twitch попросил переподключиться")
                    elif cmd == "NOTICE" and "unsuccessful" in (m["params"][-1] if m["params"] else "").lower():
                        raise ConnectionError("Twitch не пустил в чат")
        finally:
            try:
                sock.close()
            except Exception:  # noqa: BLE001
                pass

    def _kick_chat(self):
        data = _kick_api(self.channel)
        room = (data.get("chatroom") or {}).get("id")
        if not room:
            raise ConnectionError("у канала Kick нет чата")
        ws = WSClient(_kick_ws_url(data.get("id") or room), headers={"Origin": "https://kick.com", "User-Agent": UA})
        self._chat_close = ws.close
        try:
            ws.send_text(json.dumps({"event": "pusher:subscribe",
                                     "data": {"auth": "", "channel": f"chatrooms.{room}.v2"}}))
            last_rx = last_ping = time.time()
            while not self.stop_ev.is_set():
                msg = ws.recv_text(1.0)
                now = time.time()
                if msg is None:
                    if now - last_ping > 60:
                        ws.send_text(json.dumps({"event": "pusher:ping", "data": {}}))
                        last_ping = now
                    if now - last_rx > 200:
                        raise ConnectionError("чат Kick молчит слишком долго")
                    continue
                last_rx = now
                km = kick_message(msg)
                if km:
                    self._on_chat(*km)
                    continue
                try:
                    ev = (json.loads(msg) or {}).get("event", "")
                except (ValueError, AttributeError):
                    continue
                if ev == "pusher:ping":
                    ws.send_text(json.dumps({"event": "pusher:pong", "data": {}}))
                elif ev == "pusher_internal:subscription_succeeded":
                    self._set(chat_ok=True, chat_error="")
                elif ev == "pusher:error":
                    raise ConnectionError("Pusher: " + msg[:200])
        finally:
            ws.close()

    # --- детектор, звук, буфер -----------------------------------------------------------------
    def _detect_loop(self):
        while not self.stop_ev.wait(5):
            try:
                self._analyze_audio()
                now = time.time()
                with self.lock:
                    cut = now - CHAT_KEEP
                    while self.chat and self.chat[0][0] < cut:
                        self.chat.popleft()
                    chat = [(c[0], c[1]) for c in self.chat]
                    chat_ok = self.chat_ok or bool(chat and chat[-1][0] > now - 120)
                    since = self.chat_since
                audio = self._audio_series()
                m = self.detector.tick(now, chat, audio, chat_ok, _setting("live_sensitivity"),
                                       _setting("live_min_gap"), _setting("live_max_per_hour"), since)
                if m and self.state == "recording":
                    self._add_moment(m["t_wall"], m["score"], m["reason"])
                self._prune_buffer()
            except Exception:  # noqa: BLE001
                log.exception("live detect %s", self.channel)

    def _analyze_audio(self):
        with self.lock:
            segs = sorted(self.segs.values(), key=lambda s: (s["run"], s["start"]))
            todo = [s for s in segs if s["done"] and s["name"] not in self.audio_final][-3:]
            cur = [s for s in segs if not s["done"]]
        for s in todo + cur:
            lv = pcm_levels(Path(s["path"]))
            with self.lock:
                if s["done"]:
                    self.audio_final.add(s["name"])
                if s["done"] or lv:
                    self.audio_seg[s["name"]] = lv
        with self.lock:
            live_names = set(self.segs)
            for k in [k for k in self.audio_seg if k not in live_names]:
                del self.audio_seg[k]
            self.audio_final &= live_names

    def _audio_series(self) -> list[tuple[float, float]]:
        with self.lock:
            out = []
            for name, lv in self.audio_seg.items():
                s = self.segs.get(name)
                if not s:
                    continue
                out += [(s["wall_start"] + i + 0.5, db) for i, db in enumerate(lv)]
        out.sort()
        return out

    def _prune_buffer(self):
        if _setting("live_keep_full"):
            return
        now = time.time()
        limit = now - _setting("live_buffer_min") * 60
        with self.lock:
            pending = [m["t_wall"] for m in self.moments if m["status"] in ("waiting", "cutting")]
        if pending:
            limit = min(limit, min(pending) - _setting("live_pre") - 15)
        with self.lock:
            old = [s for s in self.segs.values() if s["done"] and s["wall_end"] < limit]
        for s in old:
            try:
                Path(s["path"]).unlink(missing_ok=True)
            except OSError:
                continue          # Windows: файл ещё читается — удалим в следующий раз
            with self.lock:
                self.segs.pop(s["name"], None)
                self.audio_seg.pop(s["name"], None)

    # --- моменты и нарезка ---------------------------------------------------------------------
    def _add_moment(self, t_wall: float, score: float, reason: str) -> dict:
        post = _setting("live_post")
        mom = {"id": uuid.uuid4().hex[:6], "t_wall": round(t_wall, 2), "t_rel": round(t_wall - self.started, 1),
               "score": score, "reason": reason, "status": "waiting", "error": "",
               "clip_at": round(t_wall + post + 5 + 3, 1), "snippet": None}
        with self.lock:
            self.moments.append(mom)
            del self.moments[:-100]
        log.info("live %s: момент %.1f (%s)", self.channel, score, reason)
        self.cut_q.put(mom)
        _poke()
        return mom

    def mark(self) -> dict:
        if self.terminal:
            return {"error": "Сессия уже закончилась"}
        with self.lock:
            has = bool(self.segs)
        if not has:
            return {"error": "Запись ещё не началась — подожди немного"}
        now = time.time()
        self.detector.note(now)
        return dict(self._add_moment(now, 10.0, "вручную"))

    def _cut_loop(self):
        while True:
            try:
                mom = self.cut_q.get(timeout=1)
            except queue.Empty:
                if self.terminal:
                    rec = self._threads[0] if self._threads else None
                    if rec is None or not rec.is_alive():
                        if self.cut_q.empty():
                            break
                continue
            while time.time() < mom["clip_at"] and not self.terminal:
                time.sleep(0.5)
            if self.terminal and self._threads:
                self._threads[0].join(15)          # пусть запись допишет последние куски
            try:
                self._cut(mom)
            except Exception as e:  # noqa: BLE001
                log.exception("live cut %s", self.channel)
                self._moment(mom, status="error", error=str(e)[:200])
            finally:
                self.cut_q.task_done()
        self._cleanup()

    def _moment(self, mom: dict, **kw):
        with self.lock:
            mom.update(kw)
        _poke()

    def _cut(self, mom: dict):
        pre, post = _setting("live_pre"), _setting("live_post")
        t0, t1 = mom["t_wall"] - pre, mom["t_wall"] + post + 5
        with self.lock:
            segs = [dict(s) for s in self.segs.values()]
        now = time.time()
        for s in segs:
            if not s["done"]:
                s["wall_end"] = now
        plan = plan_snippet(segs, t0, t1)
        if not plan:
            self._moment(mom, status="skipped", error="Нет записи на этот момент")
            return
        self._moment(mom, status="cutting")
        out = self.clips_dir / f"{self.channel}_{time.strftime('%Y%m%d-%H%M%S', time.localtime(mom['t_wall']))}" \
                               f"_{mom['id']}.mp4"
        build_snippet(plan, out, self.dir)
        with self.lock:
            chat_t = [c[0] for c in self.chat]
        ct = chat_times_for(chat_t, plan["wall_start"], plan["duration"])
        from .jobs import runner
        res = runner().start(str(out), "twitch", True, None, auto=True, extra={
            "overrides": {"clips": 1, "skip_start_seconds": 0, "skip_end_seconds": 0, "no_repeat": False},
            "chat_times": ct, "source_id": self.source_id, "live": True, "label": f"LIVE {self.channel}"})
        if isinstance(res, dict) and res.get("error"):
            self._moment(mom, status="error", error=str(res["error"]), snippet=str(out))
        else:
            self._moment(mom, status="queued", snippet=str(out))

    def _cleanup(self):
        if self._cleaned:
            return
        self._cleaned = True
        if _setting("live_keep_full"):
            return
        try:
            shutil.rmtree(self.dir, ignore_errors=True)
            with self.lock:
                self.segs.clear()
                self.audio_seg.clear()
        except Exception:  # noqa: BLE001
            log.debug("cleanup", exc_info=True)
        _poke()

    # --- статус --------------------------------------------------------------------------------
    def disk_mb(self) -> float:
        try:
            return round(sum(f.stat().st_size for f in self.dir.glob("*.ts")) / 1e6, 1)
        except OSError:
            return 0.0

    def status(self) -> dict:
        now = time.time()
        audio = self._audio_series()
        with self.lock:
            chat_t = [c[0] for c in self.chat]
            cur = [s for s in self.segs.values() if not s["done"]]
            rec = self.done_seconds + (max(0.0, now - cur[0]["wall_start"]) if cur and not self.terminal else 0)
            ref = self.ended_at or now
            ahist = []
            for i in range(60, 0, -1):
                a, b = ref - i * 10, ref - (i - 1) * 10
                vals = [norm_db(db) for t, db in audio if a < t <= b]
                ahist.append(round(sum(vals) / len(vals), 3) if vals else 0.0)
            moments = [{k: v for k, v in m.items()} for m in self.moments[-30:]]
            return {"id": self.id, "channel": self.channel, "platform": self.platform,
                    "url": channel_url(self.platform, self.channel), "state": self.state, "error": self.error,
                    "started": self.started, "rec_seconds": round(rec, 1), "chat_ok": self.chat_ok,
                    "chat_error": self.chat_error,
                    "chat_rate": float(bisect.bisect_right(chat_t, ref) - bisect.bisect_right(chat_t, ref - 60)),
                    "chat_hist": bins(chat_t, ref), "audio_hist": ahist, "moments": moments,
                    "clips": sum(1 for m in self.moments if m["status"] == "queued"),
                    "score": self.detector.last_score, "threshold": threshold(_setting("live_sensitivity")),
                    "disk_mb": self.disk_mb(), "source_id": self.source_id, "ended": self.ended_at}


def _kill(proc: subprocess.Popen | None):
    if proc is None or proc.poll() is not None:
        return
    try:
        if proc.stdin:
            proc.stdin.write(b"q")
            proc.stdin.flush()
            proc.stdin.close()
        proc.wait(5)
        return
    except Exception:  # noqa: BLE001
        pass
    try:
        proc.terminate()
        proc.wait(5)
    except Exception:  # noqa: BLE001
        try:
            proc.kill()
            proc.wait(5)
        except Exception:  # noqa: BLE001
            pass


# --- менеджер ----------------------------------------------------------------------------------
_lock = threading.RLock()
_sessions: dict[str, LiveSession] = {}
_user_stopped: set[str] = set()
_wake = threading.Event()
_final = threading.Event()
_emitter: threading.Thread | None = None


def _poke(final: bool = False):
    if final:
        _final.set()
    _wake.set()


def _emit_loop():
    last = 0.0
    while True:
        woke = _wake.wait(3)
        _wake.clear()
        if woke and time.time() - last < 0.5:
            time.sleep(0.5)
        try:
            with _lock:
                active = any(not s.terminal or s.cut_q.unfinished_tasks for s in _sessions.values())
            if active or woke or _final.is_set():
                _final.clear()
                from . import events
                events.emit("live", sessions=sessions())
                last = time.time()
        except Exception:  # noqa: BLE001
            log.debug("live emit", exc_info=True)


def _ensure_emitter():
    global _emitter
    with _lock:
        if _emitter is None or not _emitter.is_alive():
            _emitter = threading.Thread(target=_emit_loop, daemon=True, name="live-emit")
            _emitter.start()


def _running(channel: str) -> LiveSession | None:
    with _lock:
        for s in _sessions.values():
            if s.channel == channel and not s.terminal:
                return s
    return None


def start(channel_or_url: str, source_id: str | None = None) -> dict:
    p = parse_channel(channel_or_url)
    if not p:
        return {"error": "Не понимаю, какой это канал. Вставь ник или ссылку вида twitch.tv/ник или kick.com/ник"}
    platform, ch = p
    if not (Path(paths.FFMPEG).exists() or shutil.which(paths.FFMPEG)):
        return {"error": "Не найден ffmpeg — без него запись эфира невозможна"}
    with _lock:
        s = _running(ch)
        if s is not None and (platform is None or s.platform == platform or not s.platform_known.is_set()):
            if source_id and not s.source_id:
                s.source_id = source_id
            return s.status()
        _user_stopped.discard(ch)
        s = LiveSession(platform or "twitch", ch, source_id, platform_known=platform is not None)
        _sessions[s.id] = s
    try:
        s.start()
    except OSError as e:
        with _lock:
            _sessions.pop(s.id, None)
        return {"error": f"Не могу создать папку для записи: {e}"}
    _ensure_emitter()
    _poke()
    return s.status()


def stop(session_id: str) -> dict:
    with _lock:
        s = _sessions.get(session_id)
    if s is None:
        return {"error": "Такой LIVE-сессии нет"}
    if not s.terminal:
        _user_stopped.add(s.channel)
    s.stop()
    return s.status()


def sessions() -> list[dict]:
    with _lock:
        lst = list(_sessions.values())
    return [s.status() for s in lst]


def clear_ended() -> list[dict]:
    with _lock:
        for k in [k for k, s in _sessions.items() if s.terminal]:
            del _sessions[k]
    _poke()
    return sessions()


def mark_moment(session_id: str) -> dict:
    with _lock:
        s = _sessions.get(session_id)
    if s is None:
        return {"error": "Такой LIVE-сессии нет"}
    return s.mark()


def autostart(channels) -> list[dict]:
    """Для наблюдателя (раз в минуту): каналы в эфире без сессии — запускаем.
    channels: [(канал или ссылка, source_id | None)] (можно и просто строки)."""
    from .engine import sources
    out = []
    for item in channels or []:
        try:
            ch, sid = (item, None) if isinstance(item, str) else (item[0], item[1] if len(item) > 1 else None)
            p = parse_channel(ch)
            if not p:
                continue
            platform, name = p
            if _running(name):
                continue
            info = sources.live_status(channel_url(platform, name) if platform else name)
            if name in _user_stopped:
                if not info.get("live"):
                    _user_stopped.discard(name)      # эфир кончился — в следующий раз снова следим
                continue
            if info.get("live"):
                site = info.get("site") or platform or "twitch"
                out.append(start(channel_url(site, name), sid))
        except Exception:  # noqa: BLE001
            log.exception("live autostart %r", item)
    return out
