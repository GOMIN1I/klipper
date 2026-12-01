/* Дев-фикстура редактора монтажа: фейковый api для index.html?browser=1&editorMock=1 и ui/dev/editor.html.
   Ставит window.__klipperMockApi (редактор берёт его первым) и window.api, если настоящего нет. */
(function () {
  const SRC = (document.currentScript && document.currentScript.src) || location.href;
  const asset = (n) => new URL(n, SRC).href;
  const clone = (o) => JSON.parse(JSON.stringify(o));
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const r2 = (v) => Math.round(v * 100) / 100;

  const PROXY_START = 100;
  const PROXY_DUR = 24;                // mock-proxy.mp4: testsrc2 + синус, 24 с
  const FILE = "/mock/clips/mock-clip.mp4";

  // Пики звука прокси — та же формула, что у aevalsrc в mock-proxy.mp4 (+ немного шума)
  const waveform = [];
  for (let i = 0; i < PROXY_DUR / 0.02; i++) {
    const t = i * 0.02;
    const env = (0.5 + 0.5 * Math.sin(2 * Math.PI * 0.7 * t)) * Math.abs(Math.sin(2 * Math.PI * 3 * t));
    waveform.push(r2(Math.min(1, env * 0.92 + Math.random() * 0.08)));
  }

  const styles = {
    bold_pink: { name: "Жирный розовый", karaoke: false, lines: [
      { css_family: "MontserratBlack", weight: 900, size: 88, tracking: 0.01, case: "upper", fill: "#ffffff", glow: null, glow_r: 0, stroke: "#000000", accent: "#FF3D71" }] },
    neon_2line: { name: "Неон в две строки", karaoke: false, lines: [
      { css_family: "Unbounded", weight: 800, size: 70, tracking: 0.02, case: "upper", fill: "#ffffff", glow: "#ff2d6f", glow_r: 22, stroke: null, accent: "#ffe14d" },
      { css_family: "Unbounded", weight: 500, size: 54, tracking: 0.05, case: "upper", fill: "#ffd1e0", glow: "#ff2d6f", glow_r: 16, stroke: null, accent: "#ffe14d" }] },
    karaoke: { name: "Караоке", karaoke: true, lines: [
      { css_family: "RubikBlack", weight: 900, size: 84, tracking: 0, case: "upper", fill: "#ffffff", glow: null, glow_r: 0, stroke: "#111111", accent: "#FFE600" }] },
    game_tech: { name: "Игровой", karaoke: false, lines: [
      { css_family: "Tektur", weight: 800, size: 76, tracking: 0.03, case: "upper", fill: "#e9fbff", glow: "#2ee6ff", glow_r: 18, stroke: null, accent: "#2ee6ff" },
      { css_family: "Russo One", weight: 400, size: 58, tracking: 0.02, case: "as_is", fill: "#bff6ff", glow: "#2ee6ff", glow_r: 12, stroke: null, accent: "#ffffff" }] },
  };
  const looks = { teal_orange: { name: "Кино: бирюза и оранж" }, clean: { name: "Чистый" }, neon: { name: "Неон" }, bw: { name: "Чёрно-белый" } };
  const presets = [
    { id: "epic", name: "Эпик", desc: "Зумы на пиках, тряска и свечение" },
    { id: "music_cut", name: "Под бит", desc: "Вспышки и зумы в такт музыке" },
    { id: "static", name: "Спокойный", desc: "Без эффектов: только субтитры и музыка" },
  ];
  const T = (id, title, artist, file, dur, bpm, genre, mood, cats, plats, drop) =>
    ({ id, title, artist, url: asset(file), duration: dur, bpm, genre, mood, categories: cats, platforms: plats, drop });
  const tracks = [
    T("m1", "Night Drive", "Kosmo", "mock-beat128.m4a", 40, 128, "phonk", "напряжённое", ["stream", "game"], ["tiktok", "youtube", "vk"], 8),
    T("m2", "Slow Burn", "Aria Vale", "mock-beat100.m4a", 40, 100, "cinematic", "эпичное", ["film", "series"], ["youtube", "instagram"], 12),
    T("m3", "Пульс", "Север", "mock-beat128.m4a", 40, 128, "electro", "энергичное", ["game", "stream", "video"], ["tiktok", "vk"], 4),
    T("m4", "Последний кадр", "Лиза Ветер", "mock-beat100.m4a", 40, 100, "lofi", "грустное", ["film", "series", "video"], ["instagram", "vk"], 0),
    T("m5", "Boss Fight", "8bitHero", "mock-beat128.m4a", 40, 128, "chiptune", "весёлое", ["game"], ["tiktok", "youtube"], 6),
    T("m6", "Плот твист", "Дежавю", "mock-beat100.m4a", 40, 100, "trailer", "тревожное", ["film", "series"], ["tiktok", "youtube", "instagram", "vk"], 16),
    T("m7", "Clip It", "Streamer Beats", "mock-beat128.m4a", 40, 128, "trap", "дерзкое", ["stream"], ["tiktok", "youtube", "instagram", "vk"], 2),
    T("m8", "Утро", "Тихо", "mock-beat100.m4a", 40, 100, "ambient", "спокойное", ["video", "film"], ["instagram", "youtube"], 0),
  ];
  const beatsFor = (tr, start, total) => {
    const p = 60 / tr.bpm, out = [];
    for (let t = 0; t - start <= total; t += p) if (t - start >= 0) out.push(r2(t - start));
    return out;
  };

  const subsRaw = [
    [0.3, 1.9, "Ты вообще видел это?", "bold_pink", [2]],
    [2.0, 3.6, "Он реально прыгнул с крыши", "neon_2line", [2]],
    [3.8, 5.4, "и приземлился прямо в бочку", "karaoke", [4]],
    [6.1, 7.6, "Чат просто взорвался", "game_tech", [2]],
    [7.8, 9.2, "Никто не ожидал такого", "bold_pink", [3]],
    [9.4, 10.9, "Смотри внимательно на руку", "karaoke", [3]],
    [11.2, 12.6, "Вот здесь он всё понял", "neon_2line", [3]],
    [13.0, 14.3, "Три секунды до конца", "game_tech", [0, 1]],
    [14.5, 15.9, "Это была ошибка", "bold_pink", [2]],
    [16.1, 17.4, "Или гениальный план?", "neon_2line", [1]],
    [17.6, 18.8, "Пиши в комменты", "karaoke", [2]],
    [18.9, 19.9, "Подпишись, будет ещё", "game_tech", [0]],
  ];
  function baseEdit() {
    return {
      version: 1, preset: "epic", category: "stream", src: "/Users/mock/Videos/stream-2026-11-30.mp4",
      segments: [{ id: "v1", in: 101, out: 107 }, { id: "v2", in: 108.5, out: 115.5 }, { id: "v3", in: 116, out: 123 }],
      subs: subsRaw.map(([t0, t1, text, style, accent], i) => ({ id: "t" + (i + 1), t0, t1, text, style, accent, manual: i === 4 })),
      fx: [
        { id: "f1", type: "zoom", t0: 0, t1: 1.2, amount: 0.6, manual: false },
        { id: "f2", type: "shake", t0: 4.1, t1: 4.6, amount: 0.7, manual: false },
        { id: "f3", type: "flash", t0: 6.0, t1: 6.25, amount: 0.9, manual: false },
        { id: "f4", type: "glow", t0: 9.0, t1: 11.0, amount: 0.5, manual: false },
        { id: "f5", type: "zoom", t0: 13.0, t1: 14.6, amount: 0.5, manual: true },
        { id: "f6", type: "shake", t0: 17.0, t1: 17.5, amount: 0.5, manual: false },
      ],
      music: { track: "m1", start: 0, volume: 0.55, duck: 0.6, fade_in: 0.4, fade_out: 1.2 },
      orig_volume: 1,
      look: { id: "teal_orange", saturation: 1.15, sharpen: 0.3, grain: 0.15, glow: 0.2, vignette: 0.35 },
      mirror: false, zoom_base: 1.04, speed: 1.0,
    };
  }
  let saved = baseEdit();
  const totalOf = (e) => e.segments.reduce((a, s) => a + (s.out - s.in), 0);

  function fxForPreset(id, edit) {
    const total = totalOf(edit), tr = tracks.find((x) => x.id === edit.music.track) || tracks[0];
    const beats = beatsFor(tr, edit.music.start, total);
    let n = 0;
    const f = (type, t0, t1, amount) => ({ id: "a" + id[0] + ++n, type, t0: r2(t0), t1: r2(Math.min(total, t1)), amount, manual: false });
    if (id === "static") return [];
    if (id === "music_cut") {
      const out = [];
      beats.forEach((b, i) => { if (i % 8 === 0) out.push(f("flash", b, b + 0.2, 0.7)); else if (i % 8 === 4) out.push(f("zoom", b, b + 0.9, 0.45)); });
      return out;
    }
    return [f("zoom", 0, 1.2, 0.65), f("shake", 4.1, 4.6, 0.7), f("glow", 6.0, 7.5, 0.55), f("zoom", 9.4, 10.6, 0.5), f("shake", 13.0, 13.5, 0.6), f("flash", 16.0, 16.25, 0.85), f("glow", 18.0, 19.5, 0.4)];
  }

  function emit(e) {
    if (window.App && typeof window.App.onEvent === "function") window.App.onEvent(e);
    else if (window.KlipperEditor && window.KlipperEditor.onEvent) window.KlipperEditor.onEvent(e);
  }

  const fake = {
    async edit_load(file) {
      await sleep(350);
      const edit = clone(saved);
      const tr = tracks.find((x) => x.id === edit.music.track) || null;
      return {
        clip: { file, title: "Он реально прыгнул с крыши", thumb: "" },
        edit, proxy_url: asset("mock-proxy.mp4"), proxy_start: PROXY_START, waveform,
        presets, styles, looks, music: tr, beats: tr ? beatsFor(tr, edit.music.start, totalOf(edit)) : [],
      };
    },
    async edit_save(file, edit) {
      if (!edit || !edit.segments || !edit.segments.length) return { error: "В клипе не осталось видео" };
      const steps = 12;
      for (let i = 0; i <= steps; i++) {
        emit({ kind: "edit", file, state: "rendering", frac: i / steps, message: i < 4 ? "Склеиваю фрагменты" : i < 9 ? "Рисую субтитры и эффекты" : "Свожу звук" });
        await sleep(200);
      }
      if (/ошибк/i.test((edit.subs || []).map((s) => s.text).join(" ")) && new URLSearchParams(location.search).get("editorMockFail") === "1") {
        emit({ kind: "edit", file, state: "error", message: "Не хватило места на диске" });
        return { error: "Не хватило места на диске. Освободи пару гигабайт и сохрани ещё раз" };
      }
      saved = clone(edit);
      emit({ kind: "edit", file, state: "done", frac: 1 });
      console.info("[editor-mock] сохранено", saved);
      return { clip: { file, title: (saved.subs[0] && saved.subs[0].text) || "Клип", thumb: "" } };
    },
    async edit_preset(file, presetId, keepManual) {
      await sleep(500);
      const cur = clone(saved);
      const edit = clone(cur);
      edit.preset = presetId;
      const manualFx = cur.fx.filter((f) => f.manual), manualSubs = cur.subs.filter((s) => s.manual);
      const autoFx = fxForPreset(presetId, edit);
      edit.fx = keepManual ? autoFx.filter((a) => !manualFx.some((m) => a.t0 < m.t1 && a.t1 > m.t0)).concat(manualFx) : autoFx;
      const styleFor = { epic: null, music_cut: "karaoke", static: "bold_pink" }[presetId];
      edit.subs = subsRaw.map(([t0, t1, text, style, accent], i) => ({ id: "t" + (i + 1), t0, t1, text, style: styleFor || style, accent, manual: false }));
      if (keepManual) edit.subs = edit.subs.map((s) => manualSubs.find((m) => m.id === s.id) || s).concat(manualSubs.filter((m) => !edit.subs.some((s) => s.id === m.id)));
      edit.subs.sort((a, b) => a.t0 - b.t0);
      if (presetId === "static") edit.look = Object.assign({}, edit.look, { id: "clean", grain: 0, glow: 0, vignette: 0.1 });
      const warnings = [];
      if (keepManual && manualFx.length && presetId === "static") warnings.push(`В пресете «Спокойный» нет эффектов — останутся только твои ручные (${manualFx.length}).`);
      if (keepManual && manualFx.length && presetId === "music_cut") warnings.push("Твои ручные эффекты не совпадают с битом — автоэффекты рядом с ними убраны.");
      const tr = tracks.find((x) => x.id === edit.music.track) || null;
      return { edit, warnings, beats: tr ? beatsFor(tr, edit.music.start, totalOf(edit)) : [], music: tr };
    },
    async music_list(o) {
      await sleep(180);
      const q = String((o && o.q) || "").trim().toLowerCase(), cat = (o && o.category) || "", plat = (o && o.platform) || "";
      const items = tracks.filter((t) => (!cat || t.categories.includes(cat)) && (!plat || t.platforms.includes(plat)) &&
        (!q || [t.title, t.artist, t.genre, t.mood].join(" ").toLowerCase().includes(q)));
      return { items: clone(items) };
    },
    async music_pick(category, platform) {
      await sleep(300);
      const ok = tracks.filter((t) => (!category || t.categories.includes(category)) && (!platform || t.platforms.includes(platform)));
      const pool = ok.length ? ok : tracks;
      return clone(pool[Math.floor(Math.random() * pool.length)]);
    },
  };

  window.__klipperMockApi = fake;
  if (!window.pywebview && !window.api) window.api = fake;
  window.__klipperMockFile = FILE;
})();
