"""Источники: определение типа ссылки, загрузка через yt-dlp, локальные файлы, чат Twitch/Kick, статус стрима."""
from __future__ import annotations

import hashlib
import json
import logging
import re
import subprocess
import time
import urllib.parse
import urllib.request
from pathlib import Path

from .. import paths

log = logging.getLogger("klipper.sources")

VIDEO_EXT = {".mp4", ".mkv", ".mov", ".avi", ".webm", ".m4v", ".ts", ".flv", ".wmv", ".mpg", ".mpeg"}
SUB_EXT = (".srt", ".ass", ".ssa", ".vtt")

PATTERNS = [
    ("twitch_vod", r"twitch\.tv/(?:videos/|\w+/v/)(\d+)"),
    ("twitch_clip", r"(?:clips\.twitch\.tv/|twitch\.tv/\w+/clip/)([\w-]+)"),
    ("twitch_channel", r"twitch\.tv/([A-Za-z0-9_]{2,25})/?(?:\?.*)?$"),
    ("kick_vod", r"kick\.com/(?:[\w-]+/)?videos?/([\w-]+)"),
    ("kick_channel", r"kick\.com/([\w-]{2,30})/?(?:\?.*)?$"),
    ("youtube_playlist", r"youtube\.com/(?:playlist\?list=|@[\w.-]+/videos|channel/[\w-]+/videos|c/[\w-]+/videos)"),
    ("youtube", r"(?:youtube\.com/(?:watch\?v=|shorts/|live/)|youtu\.be/)([\w-]{6,})"),
    ("vk", r"(?:vk\.com|vkvideo\.ru|vk\.ru)/(?:video|clip|playlist|video_ext)"),
    ("rutube", r"rutube\.ru/(?:video|shorts|play/embed)/"),
    ("tiktok", r"tiktok\.com/"),
]


def classify(text: str) -> dict:
    t = (text or "").strip().strip('"').strip("'")
    if not t:
        return {"kind": "unknown"}
    if t.startswith("file://"):
        t = urllib.parse.unquote(t[7:])
    if t.startswith(("/", "~", "\\\\")) or re.match(r"^[A-Za-z]:[\\/]", t):     # Mac/Linux, C:\..., \\server
        p = Path(t).expanduser()
        if p.is_dir():
            vids = sorted(x for x in p.iterdir() if x.suffix.lower() in VIDEO_EXT)
            return {"kind": "folder", "exists": True, "files": [str(v) for v in vids], "site": ""}
        return {"kind": "file", "exists": p.is_file(), "site": ""}
    if not re.match(r"^(https?://)?[\w.-]+\.[a-z]{2,}(/|$)", t, re.I):
        return {"kind": "unknown"}
    for kind, rx in PATTERNS:
        if re.search(rx, t, re.I):
            site = kind.split("_")[0]
            if kind.endswith("_channel"):
                return {"kind": "channel", "site": site}
            if kind == "youtube_playlist" or "list=" in t and "watch?v=" not in t:
                return {"kind": "playlist", "site": site}
            if kind in ("twitch_vod", "kick_vod"):
                return {"kind": "stream", "site": site}
            return {"kind": "video", "site": site}
    return {"kind": "video", "site": "other"}   # всё прочее — пусть пробует yt-dlp


def channel_name(text: str) -> str:
    t = (text or "").strip()
    m = re.search(r"(?:twitch\.tv|kick\.com)/([A-Za-z0-9_-]{2,30})", t)
    if m:
        return m.group(1)
    return t if re.fullmatch(r"[A-Za-z0-9_]{2,25}", t) else ""


def source_key(source: str) -> str:
    c = classify(source)
    if c["kind"] in ("file",):
        p = Path(source).expanduser()
        try:
            st = p.stat()
            return f"file:{p.name}:{st.st_size}"
        except OSError:
            return "file:" + str(p)
    u = source.strip()
    m = re.search(r"twitch\.tv/videos/(\d+)", u)
    if m:
        return "twitch:" + m.group(1)
    m = re.search(r"(?:v=|youtu\.be/|shorts/|live/)([\w-]{11})", u)
    if m:
        return "youtube:" + m.group(1)
    u = re.sub(r"[?&](t|si|feature|utm_\w+)=[^&]*", "", u)
    return "url:" + u


def label(source: str) -> str:
    c = classify(source)
    if c["kind"] in ("file", "folder"):
        return Path(source).expanduser().name
    return re.sub(r"^https?://(www\.|m\.)?", "", source.strip())[:80]


def slug(text: str) -> str:
    s = re.sub(r"[^\w\-. ]+", "", text, flags=re.U).strip().replace(" ", "_")
    return s[:60] or "video"


# --- yt-dlp ------------------------------------------------------------------------------------
class _Quiet:
    def debug(self, m): log.debug(m)
    def info(self, m): log.debug(m)
    def warning(self, m): log.debug(m)
    def error(self, m): log.info(m)


def _ydl_opts(s: dict | None = None, **extra) -> dict:
    o = {"quiet": True, "no_warnings": True, "noprogress": True, "logger": _Quiet(), "socket_timeout": 30, "retries": 5,
         "fragment_retries": 10, "concurrent_fragment_downloads": 8}
    if Path(paths.FFMPEG).is_file():    # свой ffmpeg программы: yt-dlp сам ищет только в PATH (Windows, запуск из Finder)
        o["ffmpeg_location"] = str(Path(paths.FFMPEG).parent)
    browser = (s or {}).get("cookies_browser")
    if browser:
        o["cookiesfrombrowser"] = (browser,)
    o.update(extra)
    return o


def friendly(e: Exception) -> str:
    t = str(e)
    tl = t.lower()
    if "sign in" in tl or "login" in tl or "cookies" in tl:
        return ("Сайт просит войти. Открой это видео в Safari или Chrome под своим аккаунтом и включи "
                "в настройках «Брать cookies из браузера»")
    if "private" in tl or "unavailable" in tl or "removed" in tl or "404" in tl:
        return "Видео недоступно: оно удалено, скрыто или ссылка неверная"
    if "geo" in tl or "country" in tl:
        return "Видео недоступно в твоей стране. Попробуй с VPN"
    if "timed out" in tl or "connection" in tl or "network" in tl or "resolve" in tl:
        return "Нет связи с сайтом. Проверь интернет (YouTube у некоторых открывается только с VPN)"
    if "unsupported url" in tl:
        return "Этот сайт не поддерживается"
    return "Не получилось скачать видео: " + re.sub(r"\x1b\[[0-9;]*m", "", t).replace("ERROR: ", "")[:200]


def info(url: str, s: dict | None = None, **opts) -> dict:
    import yt_dlp
    with yt_dlp.YoutubeDL(_ydl_opts(s, skip_download=True, extract_flat="in_playlist", **opts)) as y:
        return y.extract_info(url, download=False)


def playlist(url: str, s: dict | None = None, limit: int | None = None) -> list[dict]:
    d = info(url, s, **({"playlistend": int(limit)} if limit else {}))
    out = []
    for e in d.get("entries") or []:
        if not e:
            continue
        u = e.get("url") or e.get("webpage_url") or ""
        if u and not u.startswith("http"):
            u = f"https://www.youtube.com/watch?v={e.get('id')}"
        out.append({"url": u, "title": e.get("title") or u, "duration": e.get("duration"),
                    "live": (e.get("live_status") or "") in ("is_live", "is_upcoming")})
    return out[:limit] if limit else out


_YT_CHANNEL = re.compile(r"youtube\.com/(@[\w.-]+|channel/[\w-]+|c/[\w-]+|user/[\w-]+)(?:/(\w+))?/?(?:[?#].*)?$", re.I)


def feed_url(url: str, s: dict | None = None) -> str:
    """Список видео канала. Дали ссылку на канал — берём вкладку «Видео»; дали ссылку на одно видео (так источник
    часто создаётся после первой нарезки) — находим канал этого видео. Не YouTube — как есть."""
    u = (url or "").strip()
    m = _YT_CHANNEL.search(u)
    if m:
        return f"https://www.youtube.com/{m.group(1)}/videos"
    if "youtube.com" in u or "youtu.be" in u:
        d = info(u, s, playlistend=1)
        ch = d.get("channel_url") or d.get("uploader_url") or ""
        m = _YT_CHANNEL.search(ch)
        if m:
            return f"https://www.youtube.com/{m.group(1)}/videos"
    return u


_TC = re.compile(r"^[\s>\-–—•▶►●*]*[\[(]?((?:\d{1,2}:)?\d{1,2}:\d{2})[\])]?\s*[-–—:.)]*\s*(.*)$")


def parse_timecodes(text: str) -> list[dict]:
    """Таймкоды из описания видео («12:34 Название» построчно) -> [{"s": секунды, "title": ...}]. Нужно ≥3 по возрастанию."""
    out: list[dict] = []
    for line in (text or "").splitlines():
        m = _TC.match(line)
        if not m:
            continue
        parts = [int(x) for x in m.group(1).split(":")]
        sec = parts[-1] + parts[-2] * 60 + (parts[-3] * 3600 if len(parts) == 3 else 0)
        if out and sec <= out[-1]["s"]:
            continue
        out.append({"s": float(sec), "title": m.group(2).strip()[:80]})
    return out if len(out) >= 3 else []


def extras_of(d: dict) -> dict:
    """Что YouTube знает о видео и бесплатно отдаёт: главы/таймкоды автора и «самые пересматриваемые места»."""
    heat = []
    for h in d.get("heatmap") or []:
        try:
            heat.append([float(h["start_time"]), float(h["end_time"]), float(h["value"])])
        except (KeyError, TypeError, ValueError):
            continue
    chapters = []
    for c in d.get("chapters") or []:
        try:
            chapters.append({"s": float(c["start_time"]), "title": str(c.get("title") or "")[:80]})
        except (KeyError, TypeError, ValueError):
            continue
    if len(chapters) < 3:
        chapters = parse_timecodes(d.get("description") or "")
    return {"heatmap": heat, "chapters": chapters}


def fetch_extras(url: str, s: dict | None = None) -> dict:
    """То же без скачивания (для видео, скачанных раньше). Кэш на диске; при любой ошибке — пусто."""
    cache = paths.CACHE / ("extras_" + hashlib.md5(url.encode()).hexdigest()[:16] + ".json")
    try:
        if cache.exists():
            return json.loads(cache.read_text(encoding="utf-8"))
        import yt_dlp
        with yt_dlp.YoutubeDL(_ydl_opts(s, skip_download=True)) as y:
            d = y.extract_info(url, download=False)
        ex = extras_of(d or {})
        cache.write_text(json.dumps(ex), encoding="utf-8")
        return ex
    except Exception as e:  # noqa: BLE001
        log.info("extras unavailable: %s", e)
        return {}


def _format(max_height: int) -> str:
    """До 1080p берём H.264 (быстро режется), выше — что есть (на YouTube 1440p/4K бывают только VP9/AV1)."""
    h = int(max_height or 1080)
    if h <= 1080:
        return f"bv*[height<={h}][vcodec^=avc1]+ba[ext=m4a]/bv*[height<={h}]+ba/b[height<={h}]/b"
    return f"bv*[height<={h}]+ba[ext=m4a]/bv*[height<={h}]+ba/b[height<={h}]/b"


def _hls_section(url: str, s: dict, section: tuple[float, float], max_height: int, folder: Path, ctx=None) -> dict | None:
    """Отрезок записи из HLS-плейлиста (Twitch) без ffmpeg в сети: нужные куски качаем сами (requests, системный
    прокси, повторы), ffmpeg только склеивает локальный файл. Раньше отрезок тянул сам ffmpeg по сети, и на Windows
    он падал (код 429496…: обрыв/прокси). None — формат не HLS, пусть качает yt-dlp как обычно."""
    import concurrent.futures as cf
    import urllib.parse as up
    import requests
    import yt_dlp
    from . import media
    with yt_dlp.YoutubeDL(_ydl_opts(s, skip_download=True)) as y:
        d = y.extract_info(url, download=False)
    fmts = [f for f in d.get("formats") or [] if "m3u8" in str(f.get("protocol") or "")
            and f.get("vcodec") != "none" and (f.get("height") or 0) <= max_height]
    if not fmts:
        return None
    f = max(fmts, key=lambda f: ((f.get("height") or 0), f.get("tbr") or 0))
    hdr = {**(d.get("http_headers") or {}), **(f.get("http_headers") or {})}
    sess = requests.Session()

    def get(u: str) -> bytes:
        last = None
        for i in range(6):
            try:
                r = sess.get(u, headers=hdr, timeout=(15, 60))
                r.raise_for_status()
                return r.content
            except Exception as e:  # noqa: BLE001
                last = e
                time.sleep(1 + i * 2)
        raise last

    text = get(f["url"]).decode("utf-8", "replace")
    a, b = section
    t, dur, segs, init = 0.0, 0.0, [], None
    for ln in text.splitlines():
        ln = ln.strip()
        if ln.startswith("#EXTINF:"):
            dur = float(ln[8:].split(",")[0] or 0)
        elif ln.startswith("#EXT-X-MAP:"):
            m = re.search(r'URI="([^"]+)"', ln)
            init = up.urljoin(f["url"], m.group(1)) if m else None
        elif ln and not ln.startswith("#"):
            if t + dur > a and t < b:
                segs.append((t, up.urljoin(f["url"], ln)))
            t += dur
    if not segs:
        return None
    t0 = segs[0][0]
    parts: list[bytes | None] = [None] * len(segs)
    done = 0
    with cf.ThreadPoolExecutor(8) as ex:
        futs = {ex.submit(get, u): i for i, (_, u) in enumerate(segs)}
        for fu in cf.as_completed(futs):
            parts[futs[fu]] = fu.result()
            done += 1
            if ctx is not None:
                ctx.progress("Скачиваю видео", 0.3 * done / len(segs))
    raw = folder / "video.part.ts"
    with open(raw, "wb") as fh:
        if init:
            fh.write(get(init))
        for p_ in parts:
            fh.write(p_)
    out = folder / "video.mp4"
    media.ffmpeg("-ss", f"{max(0.0, a - t0):.3f}", "-i", str(raw), "-t", f"{b - a:.3f}", "-c", "copy",
                 "-bsf:a", "aac_adtstoasc", "-movflags", "+faststart", str(out))
    raw.unlink(missing_ok=True)
    return d


def download(url: str, s: dict, ctx=None, section: tuple[float, float] | None = None, max_height: int = 1080) -> dict:
    """Скачивает видео в кэш (повторно не качает). -> {path, title, duration, uploader, id, chat}"""
    import yt_dlp
    key = hashlib.md5((url + str(section) + str(max_height)).encode()).hexdigest()[:16]
    folder = paths.DOWNLOADS / key
    folder.mkdir(parents=True, exist_ok=True)
    meta_f = folder / "meta.json"
    if meta_f.exists():
        meta = json.loads(meta_f.read_text(encoding="utf-8"))
        if Path(meta["path"]).exists():
            return meta

    def hook(d):
        if ctx is None:
            return
        if d.get("status") == "downloading":
            tot = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            frac = (d.get("downloaded_bytes", 0) / tot) if tot else None
            ctx.progress("Скачиваю видео", None if frac is None else min(0.99, frac) * 0.3)

    opts = _ydl_opts(s, outtmpl=str(folder / "video.%(ext)s"), progress_hooks=[hook], retries=15,
                     http_chunk_size=10 * 1024 * 1024,      # короткими запросами: YouTube реже рвёт соединение
                     extractor_retries=5,
                     format=_format(max_height),
                     merge_output_format="mp4", writesubtitles=False)
    d = None
    if section:
        try:
            d = _hls_section(url, s, section, max_height, folder, ctx)
        except Exception as e:  # noqa: BLE001
            log.warning("отрезок HLS своим способом не вышел (%s), качаю через yt-dlp", e)
            for p_ in folder.glob("video.*"):
                p_.unlink(missing_ok=True)
            d = None
    if section and d is None:
        from yt_dlp.utils import download_range_func
        opts["download_ranges"] = download_range_func(None, [section])
        opts["force_keyframes_at_cuts"] = False
    if d is None:
        try:
            with yt_dlp.YoutubeDL(opts) as y:
                d = y.extract_info(url, download=True)
        except Exception as e:  # noqa: BLE001
            if not section:
                from ..jobs import UserError
                raise UserError(friendly(e)) from e
            # последний запасной путь: всю запись встроенным загрузчиком yt-dlp (без ffmpeg в сети), отрезок — локально
            log.warning("отрезок через ffmpeg не скачался (%s), качаю запись целиком и режу у себя", e)
            for p_ in folder.glob("video*"):
                p_.unlink(missing_ok=True)
            full = {k: v for k, v in opts.items() if k not in ("download_ranges", "force_keyframes_at_cuts")}
            full.update(hls_prefer_native=True, outtmpl=str(folder / "full.%(ext)s"))
            try:
                with yt_dlp.YoutubeDL(full) as y:
                    d = y.extract_info(url, download=True)
                src = next(p_ for p_ in folder.glob("full.*") if p_.suffix not in (".part", ".ytdl"))
                from . import media
                media.ffmpeg("-ss", f"{section[0]:.3f}", "-i", str(src), "-t", f"{section[1] - section[0]:.3f}",
                             "-c", "copy", "-movflags", "+faststart", str(folder / "video.mp4"))
                src.unlink(missing_ok=True)
            except Exception as e2:  # noqa: BLE001
                from ..jobs import UserError
                raise UserError(friendly(e2)) from e2
    files = [p for p in folder.glob("video.*") if p.suffix not in (".part", ".ytdl", ".json")]
    if not files:
        from ..jobs import UserError
        raise UserError("Видео не скачалось: сайт ничего не отдал")
    meta = {"path": str(files[0]), "title": d.get("title") or "video", "duration": d.get("duration"),
            "uploader": d.get("uploader") or d.get("channel") or "", "id": d.get("id"),
            "extractor": (d.get("extractor_key") or "").lower(), "webpage_url": d.get("webpage_url") or url,
            "upload_date": d.get("upload_date") or "", "description": (d.get("description") or "")[:1500], **extras_of(d)}
    meta_f.write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
    return meta


def quick_duration(source: str) -> float | None:
    c = classify(source)
    if c["kind"] == "file" and c.get("exists"):
        from . import media
        return media.duration(Path(source).expanduser())
    if c["kind"] in ("video", "stream"):
        try:
            return float(info(source).get("duration") or 0) or None
        except Exception:  # noqa: BLE001
            return None
    return None


def side_subtitles(video: Path) -> Path | None:
    for ext in SUB_EXT:
        for cand in (video.with_suffix(ext), *video.parent.glob(video.stem + ".*" + ext)):
            if cand.exists():
                return cand
    return None


# --- Twitch: чат записи, статус канала ---------------------------------------------------------
GQL = "https://gql.twitch.tv/gql"
CLIENT_ID = "kimne78kx3ncx6brgo4mv6wki5h1ko"   # публичный id веб-плеера Twitch, как у любого зрителя


def _gql(body, tries: int = 3) -> dict | list:
    import requests
    last = None
    for i in range(tries):
        try:
            r = requests.post(GQL, data=json.dumps(body), timeout=(10, 30),
                              headers={"Client-ID": CLIENT_ID, "Content-Type": "text/plain;charset=UTF-8",
                                       "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)"})
            return r.json()
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(1 + i * 2)
    raise last


def twitch_chat(vod_id: str, duration: float, ctx=None) -> list[float]:
    """Времена (сек) сообщений чата записи. Пусто, если Twitch не отдал — нарезка идёт без чата."""
    cache = paths.CACHE / f"chat_twitch_{vod_id}.json"
    if cache.exists():
        return json.loads(cache.read_text(encoding="utf-8"))
    times: list[float] = []
    cursor = None
    offset = 0
    try:
        for _ in range(20000):
            v = {"videoID": vod_id}
            if cursor:
                v["cursor"] = cursor
            else:
                v["contentOffsetSeconds"] = offset
            body = {"operationName": "VideoCommentsByOffsetOrCursor", "variables": v,
                    "extensions": {"persistedQuery": {"version": 1, "sha256Hash":
                                   "b70a3591ff0f4e0313d126c6a1502d79a1c02baebb288227c582044aa76adf6a"}}}
            d = _gql(body)
            d = d[0] if isinstance(d, list) else d
            if d.get("errors"):
                break
            com = (((d.get("data") or {}).get("video") or {}).get("comments")) or {}
            edges = com.get("edges") or []
            for e in edges:
                t = (e.get("node") or {}).get("contentOffsetSeconds")
                if t is not None:
                    times.append(float(t))
            if ctx and duration and times:
                ctx.progress("Читаю чат стрима", 0.3 + 0.1 * min(1.0, times[-1] / duration))
            if not com.get("pageInfo", {}).get("hasNextPage") or not edges:
                break
            cursor = edges[-1].get("cursor")
            if not cursor:
                break
    except Exception as e:  # noqa: BLE001
        log.info("twitch chat unavailable: %s", e)
    if times:
        cache.write_text(json.dumps(times), encoding="utf-8")
    return times


def live_status(channel: str) -> dict:
    ch = channel_name(channel) or channel
    gql_ok = False
    try:
        q = {"query": 'query{user(login:"%s"){stream{id type viewersCount}}}' % ch}
        d = _gql(q)
        if isinstance(d, dict) and "data" in d and not d.get("errors"):
            gql_ok = True
            if ((d.get("data") or {}).get("user") or {}).get("stream"):
                return {"live": True, "site": "twitch"}
    except Exception:  # noqa: BLE001
        pass
    if not gql_ok:      # Twitch не пустил в GQL — спрашиваем как плеер, через yt-dlp
        try:
            import yt_dlp
            with yt_dlp.YoutubeDL(_ydl_opts(None, skip_download=True)) as y:
                d = y.extract_info(f"https://www.twitch.tv/{ch}", download=False)
            if d and d.get("is_live"):
                return {"live": True, "site": "twitch"}
        except Exception:  # noqa: BLE001
            pass
    try:
        req = urllib.request.Request(f"https://kick.com/api/v2/channels/{ch}",
                                     headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=15) as r:
            d = json.loads(r.read())
        if d.get("livestream"):
            return {"live": True, "site": "kick"}
    except Exception:  # noqa: BLE001
        pass
    return {"live": False}


def latest_vod(channel: str) -> str | None:
    ch = channel_name(channel) or channel
    try:
        import yt_dlp
        with yt_dlp.YoutubeDL(_ydl_opts(None, extract_flat="in_playlist", playlistend=1, skip_download=True)) as y:
            d = y.extract_info(f"https://www.twitch.tv/{ch}/videos?filter=archives&sort=time", download=False)
        ents = [e for e in (d.get("entries") or []) if e]
        if ents:
            vid = str(ents[0].get("id") or "").lstrip("v")
            if vid:
                return f"https://www.twitch.tv/videos/{vid}"
    except Exception:  # noqa: BLE001
        pass
    try:
        req = urllib.request.Request(f"https://kick.com/api/v2/channels/{ch}/videos",
                                     headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=15) as r:
            vids = json.loads(r.read())
        if vids:
            uuid_ = (vids[0].get("video") or {}).get("uuid")
            if uuid_:
                return f"https://kick.com/{ch}/videos/{uuid_}"
    except Exception:  # noqa: BLE001
        pass
    return None


def moment_link(meta: dict, t: float) -> tuple[str, str]:
    """Ссылка на момент в исходнике и сайт для иконки."""
    u = meta.get("webpage_url") or ""
    t = int(t)
    if "twitch.tv" in u:
        return f"{u.split('?')[0]}?t={t // 3600}h{t % 3600 // 60}m{t % 60}s", "twitch"
    if "youtube.com" in u or "youtu.be" in u:
        return f"{u.split('&t=')[0]}{'&' if '?' in u else '?'}t={t}s", "youtube"
    if "vk" in u:
        return u, "vk"
    if "kick.com" in u:
        return u, "kick"
    return "", ""


def run(cmd: list[str], timeout: float | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, encoding="utf-8", errors="replace")


def now() -> float:
    return time.time()
