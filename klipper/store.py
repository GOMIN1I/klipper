"""SQLite: настройки, история нарезок, пресеты, уже нарезанные интервалы, очередь отправки в GORI."""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from typing import Any

from . import paths, settings

_lock = threading.RLock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS cuts (
  id INTEGER PRIMARY KEY AUTOINCREMENT, mode TEXT, folder TEXT UNIQUE, title TEXT, source TEXT,
  source_key TEXT, created REAL, clips TEXT);
CREATE TABLE IF NOT EXISTS presets (id TEXT PRIMARY KEY, name TEXT, builtin INTEGER, look TEXT, sort REAL);
CREATE TABLE IF NOT EXISTS used (source_key TEXT, start REAL, end REAL);
CREATE TABLE IF NOT EXISTS gori_queue (id INTEGER PRIMARY KEY AUTOINCREMENT, clip TEXT, tries INTEGER DEFAULT 0,
  last_error TEXT, created REAL);
CREATE TABLE IF NOT EXISTS hashes (source_key TEXT, file TEXT, hash TEXT);
"""


class Store:
    def __init__(self, path=paths.DB_PATH):
        self.db = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        with _lock:
            self.db.executescript(SCHEMA)

    def q(self, sql: str, *args) -> list[sqlite3.Row]:
        with _lock:
            return self.db.execute(sql, args).fetchall()

    # --- key/value ---------------------------------------------------------------------------
    def get(self, k: str, default: Any = None) -> Any:
        r = self.q("SELECT v FROM kv WHERE k=?", k)
        return json.loads(r[0]["v"]) if r else default

    def put(self, k: str, v: Any) -> None:
        self.q("INSERT OR REPLACE INTO kv (k, v) VALUES (?, ?)", k, json.dumps(v, ensure_ascii=False))

    # --- settings ----------------------------------------------------------------------------
    def settings(self) -> dict:
        raw = self.get("settings", {})
        if raw and not self.get("mig_clips_25"):
            # 2.5: клипов с видео по умолчанию 15 (лишнее всё равно отсекает порог оценки); старые 6–12 поднимаем один раз
            for k in ("clips", "v_clips"):
                try:
                    if int(raw.get(k) or 0) < settings.DEFAULTS[k]:
                        raw[k] = settings.DEFAULTS[k]
                except (TypeError, ValueError):
                    raw[k] = settings.DEFAULTS[k]
            self.put("settings", raw)
            self.put("mig_clips_25", True)
        return settings.merged(raw)

    def save_settings(self, patch: dict) -> dict:
        s = self.settings()
        s.update(settings.clean_patch(patch))
        self.put("settings", s)
        return s

    def replace_settings(self, s: dict) -> dict:
        self.put("settings", s)
        return self.settings()

    # --- history -----------------------------------------------------------------------------
    def add_cut(self, mode: str, folder: str, title: str, source: str, source_key: str) -> None:
        self.q("INSERT OR REPLACE INTO cuts (mode, folder, title, source, source_key, created, clips) "
               "VALUES (?,?,?,?,?,?,?)", mode, folder, title, source, source_key, time.time(), "[]")

    def set_clips(self, folder: str, clips: list[dict]) -> None:
        self.q("UPDATE cuts SET clips=? WHERE folder=?", json.dumps(clips, ensure_ascii=False), folder)

    def cut(self, folder: str) -> dict | None:
        r = self.q("SELECT * FROM cuts WHERE folder=?", folder)
        return self._row(r[0]) if r else None

    def cuts(self, mode: str | None = None, limit: int = 50) -> list[dict]:
        if mode:
            rows = self.q("SELECT * FROM cuts WHERE mode=? ORDER BY created DESC LIMIT ?", mode, limit)
        else:
            rows = self.q("SELECT * FROM cuts ORDER BY created DESC LIMIT ?", limit)
        return [self._row(r) for r in rows]

    def cuts_of_source(self, source_key: str) -> list[dict]:
        return [self._row(r) for r in self.q("SELECT * FROM cuts WHERE source_key=? ORDER BY created DESC", source_key)]

    def delete_cut(self, folder: str) -> None:
        self.q("DELETE FROM cuts WHERE folder=?", folder)

    @staticmethod
    def _row(r) -> dict:
        d = dict(r)
        d["clips"] = json.loads(d.get("clips") or "[]")
        return d

    def find_clip(self, file: str) -> tuple[dict, dict] | None:
        for cut in self.cuts(limit=500):
            for c in cut["clips"]:
                if c.get("file") == file:
                    return cut, c
        return None

    def update_clip(self, file: str, **fields) -> dict | None:
        hit = self.find_clip(file)
        if not hit:
            return None
        cut, clip = hit
        clip.update(fields)
        self.set_clips(cut["folder"], cut["clips"])
        return clip

    # --- «Не повторять моменты» ------------------------------------------------------------------
    def used(self, source_key: str) -> list[tuple[float, float]]:
        return [(r["start"], r["end"]) for r in self.q("SELECT start, end FROM used WHERE source_key=?", source_key)]

    def add_used(self, source_key: str, start: float, end: float) -> None:
        self.q("INSERT INTO used (source_key, start, end) VALUES (?,?,?)", source_key, start, end)

    # --- presets -----------------------------------------------------------------------------
    def presets(self) -> list[dict]:
        rows = self.q("SELECT * FROM presets ORDER BY builtin DESC, sort, name")
        return [{"id": r["id"], "name": r["name"], "builtin": bool(r["builtin"]), "look": json.loads(r["look"])}
                for r in rows]

    def save_preset(self, pid: str, name: str, look: dict, builtin: bool = False) -> None:
        self.q("INSERT OR REPLACE INTO presets (id, name, builtin, look, sort) VALUES (?,?,?,?,?)",
               pid, name, int(builtin), json.dumps(look, ensure_ascii=False), time.time())

    def delete_preset(self, pid: str) -> None:
        self.q("DELETE FROM presets WHERE id=? AND builtin=0", pid)

    # --- GORI queue --------------------------------------------------------------------------
    def gori_push(self, clip: dict) -> None:
        self.q("INSERT INTO gori_queue (clip, created) VALUES (?, ?)", json.dumps(clip, ensure_ascii=False), time.time())

    def gori_pending(self) -> list[dict]:
        return [{"id": r["id"], "clip": json.loads(r["clip"]), "tries": r["tries"]}
                for r in self.q("SELECT * FROM gori_queue ORDER BY id")]

    def gori_done(self, qid: int) -> None:
        self.q("DELETE FROM gori_queue WHERE id=?", qid)

    def gori_fail(self, qid: int, err: str) -> None:
        self.q("UPDATE gori_queue SET tries=tries+1, last_error=? WHERE id=?", err, qid)

    # --- dedup hashes ------------------------------------------------------------------------
    def hashes(self, source_key: str | None = None) -> list[str]:
        if source_key:
            return [r["hash"] for r in self.q("SELECT hash FROM hashes WHERE source_key=?", source_key)]
        return [r["hash"] for r in self.q("SELECT hash FROM hashes")]

    def drop_hashes(self, source_key: str) -> None:
        self.q("DELETE FROM hashes WHERE source_key=?", source_key)
        self.q("DELETE FROM used WHERE source_key=?", source_key)

    def add_hash(self, source_key: str, file: str, h: str) -> None:
        self.q("INSERT INTO hashes (source_key, file, hash) VALUES (?,?,?)", source_key, file, h)


_store: Store | None = None


def get() -> Store:
    global _store
    if _store is None:
        _store = Store()
    return _store
