"""Пресеты оформления: встроенные + свои; пресет на стримера."""
from __future__ import annotations

import uuid

from . import settings as st
from .store import get as store

BUILTIN = {
    "classic": ("Классика", {"sub_font": "montserrat", "sub_color": "#FFE000", "sub_position": "center",
                             "top_mode": "auto", "caption_color": "#E0242B", "title_font": "montserrat"}),
    "gta": ("GTA", {"sub_font": "rubik", "sub_color": "#FF4FD8", "sub_position": "center", "top_mode": "auto",
                    "caption_color": "#8E24AA", "title_font": "rubik", "fx_vignette": True, "fx_zoom": True}),
    "calm": ("Спокойный", {"sub_font": "russo", "sub_color": "#2EC5FF", "sub_position": "bottom", "top_mode": "off",
                           "title_font": "russo"}),
    "neon": ("Неон", {"sub_font": "raydis", "sub_color": "#3DDC4B", "sub_position": "center", "top_mode": "auto",
                      "caption_color": "#000000", "title_font": "raydis", "fx_border": True,
                      "fx_border_color": "#3DDC4B", "fx_progress": True}),
}


def _look(s: dict) -> dict:
    keys = set(st.LOOK_KEYS) | {"v_" + k for k in st.PER_TAB if k in st.LOOK_KEYS}
    return {k: s[k] for k in keys if k in s}


def _ensure_builtin():
    have = {p["id"] for p in store().presets()}
    base = st.DEFAULTS
    for pid, (name, patch) in BUILTIN.items():
        if pid not in have:
            look = _look({**base, **patch, **{"v_" + k: v for k, v in patch.items() if k in st.PER_TAB}})
            store().save_preset(pid, name, look, builtin=True)


def state(s: dict) -> dict:
    _ensure_builtin()
    items = store().presets()
    chosen = store().get("preset_chosen", "")
    cur = _look(s)
    same = ""
    for p in items:
        if p["id"] == chosen and all(cur.get(k) == v for k, v in p["look"].items()):
            same = chosen
    return {"items": [{"id": p["id"], "name": p["name"], "builtin": p["builtin"]} for p in items],
            "chosen": chosen, "same": same}


def _reply(s=None):
    s = s or store().settings()
    return {"settings": s, "presets": state(s)}


def new(name: str):
    name = (name or "").strip()[:40]
    if not name:
        return {"error": "Нужно название"}
    if any(p["name"].lower() == name.lower() for p in store().presets()):
        return {"error": "Пресет с таким названием уже есть"}
    pid = "u_" + uuid.uuid4().hex[:8]
    store().save_preset(pid, name, _look(store().settings()))
    store().put("preset_chosen", pid)
    return _reply()


def save(pid: str):
    p = next((x for x in store().presets() if x["id"] == pid and not x["builtin"]), None)
    if not p:
        return {"error": "Встроенный пресет менять нельзя: сохрани как новый"}
    store().save_preset(pid, p["name"], _look(store().settings()))
    return _reply()


def rename(pid: str, name: str):
    p = next((x for x in store().presets() if x["id"] == pid and not x["builtin"]), None)
    if not p:
        return {"error": "Пресет не найден"}
    store().save_preset(pid, name.strip()[:40] or p["name"], p["look"])
    return _reply()


def delete(pid: str):
    store().delete_preset(pid)
    if store().get("preset_chosen") == pid:
        store().put("preset_chosen", "")
    s = store().settings()
    cp = {k: v for k, v in (s.get("channel_presets") or {}).items() if v != pid}
    return _reply(store().save_settings({"channel_presets": cp}))


def apply(pid: str):
    p = next((x for x in store().presets() if x["id"] == pid), None)
    if not p:
        return {"error": "Пресет не найден"}
    s = store().save_settings(p["look"])
    store().put("preset_chosen", pid)
    return _reply(s)


def look_of(pid: str) -> dict | None:
    p = next((x for x in store().presets() if x["id"] == pid), None)
    return p["look"] if p else None


def find(name_or_id: str) -> dict | None:
    _ensure_builtin()
    for p in store().presets():
        if p["id"] == name_or_id or p["name"].lower() == (name_or_id or "").lower():
            return p["look"]
    return None
