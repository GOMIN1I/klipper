"""Настройки: значения по умолчанию, вкладочные копии (v_*), проверка входящих правок."""
from __future__ import annotations

import copy
from typing import Any

from . import paths

# Настройки, которые у вкладки «Видео» свои (как PER_TAB в ui/app.js)
PER_TAB = ["sliders", "skip_casino", "censor", "sub_position", "sub_color", "sub_font", "sub_size", "sub_shift",
           "output_dir", "no_repeat", "top_mode", "top_text", "top_size", "top_shift", "caption_color", "title_font",
           "keywords", "ad_on", "ad_file", "ad_seconds", "ad_speed", "ad_size", "ad_x", "ad_y", "ad_back", "ad_sound",
           "ad_volume", "ad_label", "ad_when", "ad_after", "fx_hue", "fx_hue_max", "fx_zoom", "fx_zoom_max", "fx_tilt",
           "fx_tilt_max", "fx_grain", "fx_grain_amount", "fx_vignette", "fx_sharpen", "fx_border", "fx_border_color",
           "fx_border_width", "fx_progress", "fx_progress_color", "fx_progress_pos", "fx_particles",
           "anim", "anim_file", "anim_text", "anim_palette", "anim_sound", "anim_logo", "speaker_name"]

# Оформление, которое уходит в пресет (всё, что не про источник/программу)
LOOK_KEYS = [k for k in PER_TAB if k not in ("output_dir", "no_repeat", "keywords", "skip_casino", "sliders", "speaker_name")] + [
    "uq_profile", "uq_levels", "dp_punch", "dp_shake", "dp_flash", "dp_emoji", "dp_sfx", "dp_sfx_volume",
    "dp_hook", "dp_hook_text", "dp_intensity", "dp_sat_folder", "dp_sfx_folder",
    "subtitles", "frame", "facecam_auto", "crop_x", "crop_y", "crop_zoom", "fill_blur", "fill_band", "cam_pos",
    "cam_height", "cam_width", "cam_bands", "game_fill", "image", "image_size", "image_x", "image_y",
    "sliders", "clips", "min_length", "length", "skip_casino"]

SLIDERS = {"gun": 5, "laugh": 6, "chat": 7, "scream": 5, "impact": 4, "shout": 5, "react": 5}

COMMON: dict[str, Any] = {
    "speaker_name": "",           # кто говорит в видео (для названия «Отар про …»), если сам не определился
    "sliders": dict(SLIDERS), "skip_casino": True, "censor": False, "no_repeat": False, "keywords": "",
    "sub_position": "center", "sub_color": "#FFE000", "sub_font": "montserrat", "sub_size": 78, "sub_shift": 0,
    "top_mode": "auto", "top_text": "", "top_size": 84, "top_shift": 0, "caption_color": "#E0242B",
    "title_font": "montserrat",
    "ad_on": False, "ad_file": "", "ad_seconds": 3, "ad_speed": 1.0, "ad_size": 90, "ad_x": 50, "ad_y": 46,
    "ad_back": "blur", "ad_sound": True, "ad_volume": 60, "ad_label": "", "ad_when": "middle", "ad_after": 10,
    "fx_hue": False, "fx_hue_max": 12, "fx_zoom": False, "fx_zoom_max": 6, "fx_tilt": False, "fx_tilt_max": 1.0,
    "fx_grain": False, "fx_grain_amount": 8, "fx_vignette": False, "fx_sharpen": False, "fx_border": False,
    "fx_border_color": "#FFFFFF", "fx_border_width": 12, "fx_progress": False, "fx_progress_color": "#FFD000",
    "fx_progress_pos": "bottom", "fx_particles": "off",
    "anim": "random", "anim_file": "", "anim_text": "", "anim_palette": "rainbow", "anim_sound": False, "anim_logo": "",
}

DEFAULTS: dict[str, Any] = {
    # программа
    "mode": "twitch", "channel": "", "watch": False, "watch_more": [], "channel_presets": {},
    "update_check": True, "rate_sort": "best", "v_rate_sort": "best",
    "whisper_model": "small", "language": "ru", "speech_engine": "auto",
    "cookies_browser": "", "clipboard_watch": True,
    "export_square": False, "export_wide": False, "bitrate": "high",
    # качество: высота скачивания, улучшение при увеличении, разрешение готового клипа, чужая реклама, мем-звуки
    "max_height": 1080, "enhance": True, "out_res": "1080", "skip_ads": True, "sfx_auto": True,
    "name_template": "{источник}_{дата}_{n}_{score}",
    "gori_on": False, "gori_url": "http://127.0.0.1:4545", "gori_brand": "GORI", "gori_channels": [],
    "gori_platforms": ["TikTok", "YouTube", "Instagram"], "claude_meta": False,
    # стрим: что искать и сколько
    "smart_pick": True, "min_viral": 75,
    "clips": 15, "min_length": 40, "length": 55, "pre_seconds": 20, "post_seconds": 12, "min_gap_seconds": 90,
    "skip_start_seconds": 180, "skip_end_seconds": 120, "chat_delay_seconds": 5,
    "subtitles": True,
    # кадр стрима
    "frame": "cam", "facecam": {"x": 0.0, "y": 0.0, "w": 0.262, "h": 0.262}, "facecam_auto": True,
    "facecam_set": False, "crop_x": 50, "crop_y": 50, "crop_zoom": 0, "fill_blur": True, "fill_band": 12,
    "cam_pos": "top", "cam_height": 0, "cam_width": 100, "cam_bands": "blur", "game_fill": "game", "stack_cam": True,
    "image": "", "image_size": 40, "image_x": 50, "image_y": 62,
    "blur_areas": {}, "blur_auto": False,
    # вкладка «Видео»
    "v_clips": 15, "v_min_length": 40, "v_length": 55, "v_cut": "best", "v_part_by": "length",
    "v_part_length": 60, "v_parts": 5, "v_rate_parts": True, "v_subtitles": True,
    "v_zoom": 0, "v_split": False, "v_split_pos": "top", "v_split_h": 40, "v_media_size": 60,
    "v_bottom_text": "", "v_bottom_image": "", "v_bottom_size": 64, "v_video_shift": 0,
    "v_media_shift": 0, "v_bottom_shift": 0,
    # уникализация (engine/uniq.py) и дофаминовые вставки (engine/dopamine.py)
    "uq_profile": "medium", "uq_levels": {"zoom": 5, "drift": 4, "color": 5, "hue": 4, "noise": 3, "speed": 5, "pitch": 4,
                                          "eq": 5, "mirror": 0, "tilt": 3, "meta": 10},
    "dp_punch": False, "dp_shake": False, "dp_flash": False, "dp_emoji": True, "dp_sfx": True, "dp_sfx_volume": 35,
    "dp_hook": False, "dp_hook_text": "", "dp_intensity": 6, "dp_sat_folder": "", "dp_sfx_folder": "",
    # live-режим (live.py)
    "live_quality": 720, "live_buffer_min": 20, "live_keep_full": False, "live_sensitivity": 6, "live_min_gap": 75,
    "live_max_per_hour": 12, "live_pre": 35, "live_post": 20,
    "updates_auto": True,
    "ad_min_score": 75,           # реклама в середине — только в клипы с оценкой нейросети от стольки (0 — во все)
    # монтаж (engine/montage.py): "" — пресет подбирается сам по категории, "off" — без монтажа, иначе id пресета
    "montage_force": "", "montage_platform": "",
    # вкладка «Кино»
    "film": False, "film_rights_hint_shown": False, "film_audio_track": 0,
}
for _k, _v in COMMON.items():
    DEFAULTS[_k] = copy.deepcopy(_v)
    DEFAULTS["v_" + _k] = copy.deepcopy(_v)
DEFAULTS["output_dir"] = str(paths.MOVIES / "Стримы")
DEFAULTS["v_output_dir"] = str(paths.MOVIES / "Видео")
DEFAULTS["v_top_mode"] = "auto"
DEFAULTS["v_sub_position"] = "bottom"
DEFAULTS["v_sliders"] = {**SLIDERS, "chat": 0, "gun": 2, "impact": 2}


def merged(saved: dict | None) -> dict:
    s = copy.deepcopy(DEFAULTS)
    for k, v in (saved or {}).items():
        if k in ("sliders", "v_sliders") and isinstance(v, dict):
            s[k] = {**s[k], **v}
        else:
            s[k] = v
    return s


def clean_patch(patch: dict) -> dict:
    """Только известные ключи и типы, совместимые с дефолтом; числа в разумных пределах."""
    out = {}
    for k, v in (patch or {}).items():
        if k.startswith("_") or k not in DEFAULTS:
            continue
        d = DEFAULTS[k]
        if isinstance(d, bool):
            v = bool(v)
        elif isinstance(d, (int, float)) and not isinstance(d, bool):
            try:
                v = float(v)
                if isinstance(d, int) and v.is_integer():
                    v = int(v)
            except (TypeError, ValueError):
                continue
        elif isinstance(d, str):
            v = "" if v is None else str(v)
        out[k] = v
    return out


def tab_key(mode: str, name: str) -> str:
    return ("v_" + name) if mode in ("video", "film") and name in PER_TAB else name


def tab_view(s: dict, mode: str) -> dict:
    """Настройки глазами вкладки: v_* подставлены вместо общих."""
    if mode not in ("video", "film"):
        return dict(s)
    view = dict(s)
    for name in PER_TAB:
        view[name] = s.get("v_" + name, s.get(name))
    for name in ("clips", "min_length", "length", "subtitles", "top_mode", "top_text", "top_size"):
        if "v_" + name in s:
            view[name] = s["v_" + name]
    return view
