"""Локальный HTTP-сервер: отдаёт ui/, файлы клипов (с Range — нужно WKWebView для <video>),
а в режиме отладки ещё и /rpc + /events, чтобы тот же Api работал в обычном браузере."""
from __future__ import annotations

import json
import logging
import mimetypes
import os
import queue
import socket
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import paths

log = logging.getLogger("klipper.server")

_listeners: list[queue.Queue] = []
_listeners_lock = threading.Lock()
PORT = 0
_api = None


def media_url(path: str | os.PathLike | None) -> str:
    if not path:
        return ""
    return f"http://127.0.0.1:{PORT}/media?p={urllib.parse.quote(str(path))}"


def broadcast(event: dict) -> None:
    with _listeners_lock:
        for q in list(_listeners):
            q.put(event)


SHIM = """
<script>
// Режим браузера: тот же Api через HTTP (в окне программы его даёт pywebview).
(function () {
  if (window.pywebview) return;
  const call = (name) => async (...args) => {
    const r = await fetch('/rpc/' + name, { method: 'POST', body: JSON.stringify(args) });
    return r.json();
  };
  window.pywebview = { api: new Proxy({}, { get: (_, name) => call(name) }) };
  const es = new EventSource('/events');
  es.onmessage = (m) => { try { window.App && window.App.onEvent(JSON.parse(m.data)); } catch (e) { console.error(e); } };
  window.addEventListener('load', () => window.dispatchEvent(new Event('pywebviewready')));
})();
</script>
"""


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):  # тихо
        pass

    def _send(self, code: int, body: bytes, ctype: str = "application/json; charset=utf-8", extra=None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        if u.path == "/media":
            p = urllib.parse.parse_qs(u.query).get("p", [""])[0]
            return self._file(Path(p))
        if u.path == "/events":
            return self._events()
        rel = u.path.lstrip("/") or "index.html"
        f = (paths.UI_DIR / rel).resolve()
        if paths.UI_DIR.resolve() not in f.parents and f != paths.UI_DIR.resolve():
            return self._send(404, b"{}")
        if rel == "index.html" and urllib.parse.parse_qs(u.query).get("browser"):
            html = f.read_text(encoding="utf-8").replace("<head>", "<head>" + SHIM, 1)
            return self._send(200, html.encode("utf-8"), "text/html; charset=utf-8")
        return self._file(f)

    def do_POST(self):
        u = urllib.parse.urlparse(self.path)
        if not u.path.startswith("/rpc/") or _api is None:
            return self._send(404, b"{}")
        name = u.path[5:]
        n = int(self.headers.get("Content-Length") or 0)
        args = json.loads(self.rfile.read(n) or b"[]")
        fn = getattr(_api, name, None)
        if name.startswith("_") or not callable(fn):
            return self._send(200, json.dumps({"error": f"Нет метода {name}"}).encode())
        try:
            res = fn(*args)
        except Exception as e:  # noqa: BLE001
            log.exception("rpc %s", name)
            res = {"error": f"Что-то пошло не так: {e}"}
        self._send(200, json.dumps(res, ensure_ascii=False, default=str).encode("utf-8"))

    def _file(self, f: Path):
        if not f.is_file():
            return self._send(404, b"{}")
        size = f.stat().st_size
        ctype = mimetypes.guess_type(str(f))[0] or "application/octet-stream"
        if f.suffix.lower() == ".ttf":
            ctype = "font/ttf"
        rng = self.headers.get("Range")
        start, end = 0, size - 1
        code = 200
        if rng and rng.startswith("bytes="):
            a, _, b = rng[6:].partition("-")
            if a:
                start = int(a)
                end = int(b) if b else size - 1
            else:
                start = max(0, size - int(b))
            end = min(end, size - 1)
            code = 206
        length = max(0, end - start + 1)
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", "no-store")
        if code == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.end_headers()
        if self.command == "HEAD":
            return
        with open(f, "rb") as fh:
            fh.seek(start)
            left = length
            try:
                while left > 0:
                    chunk = fh.read(min(1 << 20, left))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    left -= len(chunk)
            except (BrokenPipeError, ConnectionResetError):
                pass

    def _events(self):
        q: queue.Queue = queue.Queue()
        with _listeners_lock:
            _listeners.append(q)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            while True:
                try:
                    ev = q.get(timeout=15)
                    data = json.dumps(ev, ensure_ascii=False, default=str)
                    self.wfile.write(f"data: {data}\n\n".encode("utf-8"))
                except queue.Empty:
                    self.wfile.write(b": ping\n\n")
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            with _listeners_lock:
                _listeners.remove(q)


def start(api=None, port: int = 0) -> int:
    global PORT, _api
    _api = api
    if not port:
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()
    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    srv.daemon_threads = True
    PORT = port
    threading.Thread(target=srv.serve_forever, daemon=True, name="http").start()
    log.info("server on %s", port)
    return port
