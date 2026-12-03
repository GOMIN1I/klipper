/* Клиппер — редактор монтажа (таймлайн в духе Cap). Открывается поверх приложения:
     window.KlipperEditor.open(file)  →  Promise<boolean>
     window.KlipperEditor.close()     →  Promise<boolean> (спросит, если есть несохранённые правки)
   Часть 1 — чистое ядро без DOM (время, привязка, разрезы, история). Его гоняет ui/dev/editor-test.mjs в node.
   Часть 2 — интерфейс. Часть 3 — дев-режим: index.html?browser=1&editorMock=1 (или ui/dev/editor.html)
   подгружает ui/dev/editor-mock.js с фейковым api и сразу открывает тестовый клип. */
(function () {
  "use strict";
  const G = typeof window !== "undefined" ? window : globalThis;

  // ================================================================================================
  // 1. Чистое ядро
  // ================================================================================================
  const EPS = 1e-6;
  const FPS = 30;
  const MIN_BLOCK = 0.1;      // минимальная длина субтитра/эффекта, с
  const MIN_SEG = 0.2;        // минимальная длина фрагмента видео, с
  const PEAK_STEP = 0.02;     // шаг пиков waveform, с
  const clamp = (v, a, b) => Math.min(b, Math.max(a, v));
  const r4 = (v) => Math.round(v * 10000) / 10000;
  const clone = (o) => JSON.parse(JSON.stringify(o));
  const byT0 = (a, b) => a.t0 - b.t0 || a.t1 - b.t1;
  let uidN = 0;
  const uid = (p) => p + Date.now().toString(36).slice(-5) + (++uidN).toString(36) + Math.random().toString(36).slice(2, 5);

  const segDur = (s) => Math.max(0, s.out - s.in);
  function segStarts(segs) { const a = []; let acc = 0; for (const s of segs) { a.push(r4(acc)); acc += segDur(s); } return a; }
  function totalDur(segs) { let acc = 0; for (const s of segs) acc += segDur(s); return r4(acc); }

  // Время таймлайна → {i: индекс фрагмента, off: смещение в нём, src: время исходника, start: начало фрагмента}.
  // На склейке side "start" выбирает следующий фрагмент, "end" — предыдущий.
  function locate(segs, t, side) {
    if (!segs || !segs.length) return null;
    let acc = 0;
    for (let i = 0; i < segs.length; i++) {
      const d = segDur(segs[i]), end = acc + d, last = i === segs.length - 1;
      if (last || (side === "end" ? t <= end + EPS : t < end - EPS)) {
        const off = clamp(t - acc, 0, d);
        return { i, off, src: segs[i].in + off, start: acc };
      }
      acc = end;
    }
    return null;
  }
  const tlToSrc = (segs, t) => { const l = locate(segs, t, "start"); return l ? l.src : 0; };
  function srcToTl(segs, src, i) { return segStarts(segs)[i] + (src - segs[i].in); }

  // После правки фрагментов переносит блоки так, чтобы они остались на тех же кадрах исходника.
  // idxMap[старый индекс] = новый индекс, либо -1, если фрагмент удалён (блоки стягиваются в точку склейки).
  function remapTime(oldSegs, newSegs, idxMap, t, side) {
    const l = locate(oldSegs, t, side);
    if (!l) return 0;
    const starts = segStarts(newSegs);
    const j = idxMap[l.i];
    if (j == null || j < 0) {
      let k = l.i + 1;
      while (k < idxMap.length && (idxMap[k] == null || idxMap[k] < 0)) k++;
      return k < idxMap.length ? starts[idxMap[k]] : totalDur(newSegs);
    }
    const ns = newSegs[j];
    return starts[j] + (clamp(l.src, ns.in, ns.out) - ns.in);
  }
  function remapBlocks(blocks, oldSegs, newSegs, idxMap, minDur) {
    const md = minDur == null ? 0.04 : minDur;
    const out = [];
    for (const b of blocks || []) {
      const t0 = r4(remapTime(oldSegs, newSegs, idxMap, b.t0, "start"));
      const t1 = r4(remapTime(oldSegs, newSegs, idxMap, b.t1, "end"));
      if (t1 - t0 >= md) out.push(Object.assign({}, b, { t0, t1 }));
    }
    return out;
  }
  function withSegments(edit, segs, idxMap) {
    return Object.assign({}, edit, {
      segments: segs,
      subs: remapBlocks(edit.subs, edit.segments, segs, idxMap),
      fx: remapBlocks(edit.fx, edit.segments, segs, idxMap),
    });
  }
  // Подрезка края фрагмента (edge "in" | "out", value — время исходника). Остальное «сдвигается» (ripple).
  function trimSegment(edit, segId, edge, value, lim) {
    const i = edit.segments.findIndex((s) => s.id === segId);
    if (i < 0 || !isFinite(value)) return edit;
    const L = Object.assign({ min: -Infinity, max: Infinity, minDur: MIN_SEG }, lim || {});
    const segs = edit.segments.map((s) => Object.assign({}, s));
    const s = segs[i];
    if (edge === "in") s.in = r4(clamp(value, L.min, s.out - L.minDur));
    else s.out = r4(clamp(value, s.in + L.minDur, L.max));
    return withSegments(edit, segs, edit.segments.map((_, k) => k));
  }
  function deleteSegment(edit, segId) {
    const i = edit.segments.findIndex((s) => s.id === segId);
    if (i < 0 || edit.segments.length < 2) return edit;
    const segs = edit.segments.filter((_, k) => k !== i).map((s) => Object.assign({}, s));
    return withSegments(edit, segs, edit.segments.map((_, k) => (k < i ? k : k === i ? -1 : k - 1)));
  }
  function splitSegmentAt(edit, t, newId, minDur) {
    const md = minDur == null ? MIN_BLOCK : minDur;
    const l = locate(edit.segments, t, "start");
    if (!l) return null;
    const s = edit.segments[l.i];
    if (l.off < md || segDur(s) - l.off < md) return null;
    const a = Object.assign({}, s, { out: r4(l.src) });
    const b = Object.assign({}, s, { id: newId, in: r4(l.src) });
    const segs = edit.segments.slice();
    segs.splice(l.i, 1, a, b);
    return Object.assign({}, edit, { segments: segs });
  }

  // --- субтитры ---
  const words = (text) => String(text == null ? "" : text).trim().split(/\s+/).filter(Boolean);
  function splitSub(sub, t, newId, minDur) {
    const md = minDur == null ? MIN_BLOCK : minDur;
    if (t - sub.t0 < md || sub.t1 - t < md) return null;
    const w = words(sub.text), acc = sub.accent || [];
    const a = Object.assign({}, sub, { t1: r4(t), manual: true });
    const b = Object.assign({}, sub, { id: newId, t0: r4(t), manual: true });
    if (w.length >= 2) {
      const k = clamp(Math.round(((t - sub.t0) / (sub.t1 - sub.t0)) * w.length), 1, w.length - 1);
      a.text = w.slice(0, k).join(" "); b.text = w.slice(k).join(" ");
      a.accent = acc.filter((x) => x < k); b.accent = acc.filter((x) => x >= k).map((x) => x - k);
    } else { a.accent = acc.slice(); b.accent = acc.slice(); }
    return [a, b];
  }
  function splitFx(f, t, newId, minDur) {
    const md = minDur == null ? MIN_BLOCK : minDur;
    if (t - f.t0 < md || f.t1 - t < md) return null;
    return [Object.assign({}, f, { t1: r4(t), manual: true }), Object.assign({}, f, { id: newId, t0: r4(t), manual: true })];
  }
  // Слово, которое сейчас звучит (тайминги равномерно внутри [t0, t1]).
  function karaokeIndex(sub, t) {
    const n = words(sub.text).length;
    if (!n || t < sub.t0 || t >= sub.t1) return -1;
    return clamp(Math.floor(((t - sub.t0) / Math.max(EPS, sub.t1 - sub.t0)) * n), 0, n - 1);
  }
  // Двухстрочный стиль: первая половина слов (с округлением вверх) — строка 1, остальное — строка 2.
  function layoutLines(text, style) {
    const w = words(text).map((x, i) => ({ w: x, i }));
    const two = style && style.lines && style.lines.length > 1 && w.length > 1;
    if (!two) return [w];
    const k = Math.ceil(w.length / 2);
    return [w.slice(0, k), w.slice(k)];
  }
  function applyCase(s, c) {
    if (c === "upper") return String(s).toLocaleUpperCase("ru");
    if (c === "lower") return String(s).toLocaleLowerCase("ru");
    return String(s);
  }

  // --- блоки на таймлайне ---
  function neighborBounds(list, id, total) {
    const me = list.find((x) => x.id === id);
    let lo = 0, hi = total;
    if (!me) return [lo, hi];
    for (const x of list) {
      if (x.id === id) continue;
      if (x.t1 <= me.t0 + EPS) lo = Math.max(lo, x.t1);
      else if (x.t0 >= me.t1 - EPS) hi = Math.min(hi, x.t0);
    }
    return [lo, hi];
  }
  function moveBlock(b, dt, bounds) {
    const len = b.t1 - b.t0;
    const t0 = clamp(b.t0 + dt, bounds[0], bounds[1] - len);
    return { t0: r4(t0), t1: r4(t0 + len) };
  }
  function trimBlock(b, edge, t, bounds, minDur) {
    const md = minDur == null ? MIN_BLOCK : minDur;
    if (edge === "t0") return { t0: r4(clamp(t, bounds[0], b.t1 - md)), t1: b.t1 };
    return { t0: b.t0, t1: r4(clamp(t, b.t0 + md, bounds[1])) };
  }
  // Раскладка пересекающихся блоков (эффекты) по дорожкам.
  function assignLanes(blocks) {
    const sorted = (blocks || []).slice().sort(byT0);
    const ends = [], lane = {};
    for (const b of sorted) {
      let k = ends.findIndex((e) => e <= b.t0 + EPS);
      if (k < 0) { k = ends.length; ends.push(0); }
      ends[k] = b.t1; lane[b.id] = k;
    }
    return { lane, count: Math.max(1, ends.length) };
  }

  // --- привязка ---
  function snapValue(t, targets, thr) {
    let best = null, bd = thr + EPS;
    for (const x of targets) { const d = Math.abs(x - t); if (d < bd) { bd = d; best = x; } }
    return best == null ? { t, hit: null } : { t: best, hit: best };
  }
  function snapMove(t0, t1, targets, thr) {
    const a = snapValue(t0, targets, thr), b = snapValue(t1, targets, thr);
    const da = a.hit == null ? Infinity : Math.abs(a.t - t0), db = b.hit == null ? Infinity : Math.abs(b.t - t1);
    if (da === Infinity && db === Infinity) return { t0, t1, hit: null };
    if (da <= db) return { t0: a.t, t1: a.t + (t1 - t0), hit: a.t };
    return { t0: b.t - (t1 - t0), t1: b.t, hit: b.t };
  }
  function snapTargets(edit, beats, excludeId, extra) {
    const out = [0, totalDur(edit.segments)].concat(segStarts(edit.segments));
    for (const s of edit.subs || []) if (s.id !== excludeId) out.push(s.t0, s.t1);
    for (const f of edit.fx || []) if (f.id !== excludeId) out.push(f.t0, f.t1);
    for (const b of beats || []) out.push(b);
    for (const x of extra || []) if (isFinite(x)) out.push(x);
    return out;
  }
  // Сдвиг музыки: ближайшую долю трека прилепить к склейке/эффекту.
  function snapMusic(start, trackBeats, targets, thr, total) {
    let best = null, bd = thr + EPS;
    for (const b of trackBeats || []) {
      const x = b - start;
      if (x < -thr || x > total + thr) continue;
      for (const c of targets) { const d = Math.abs(x - c); if (d < bd) { bd = d; best = { start: b - c, hit: c }; } }
    }
    return best || { start, hit: null };
  }

  // --- эффекты и звук в превью ---
  function envelope(t, t0, t1, rin, rout) {
    const d = t1 - t0, a = Math.min(rin, d / 2), b = Math.min(rout, d / 2);
    let e = 1;
    if (a > 0 && t - t0 < a) e = (t - t0) / a;
    if (b > 0 && t1 - t < b) e = Math.min(e, (t1 - t) / b);
    return clamp(e, 0, 1);
  }
  const easeOut = (x) => 1 - Math.pow(1 - x, 3);
  function hash01(n) { const x = Math.sin(n * 127.1 + 311.7) * 43758.5453; return x - Math.floor(x); }
  // zoom — множитель масштаба, tx/ty — сдвиг в долях ширины кадра, flash/glow — 0..1
  function fxState(fx, t) {
    const s = { zoom: 1, tx: 0, ty: 0, flash: 0, glow: 0 };
    for (const f of fx || []) {
      if (t < f.t0 || t > f.t1) continue;
      const a = clamp(f.amount == null ? 0.5 : +f.amount, 0, 1);
      if (f.type === "zoom") s.zoom *= 1 + 0.25 * a * easeOut(envelope(t, f.t0, f.t1, 0.35, 0.25));
      else if (f.type === "shake") {
        const e = envelope(t, f.t0, f.t1, 0.06, 0.12), k = Math.floor(t * FPS);
        s.tx += (hash01(k) - 0.5) * 2 * 0.03 * a * e;
        s.ty += (hash01(k + 999) - 0.5) * 2 * 0.03 * a * e;
        s.zoom *= 1 + 0.07 * a * e;   // чтобы при тряске не вылезали чёрные края
      } else if (f.type === "flash") {
        const p = (t - f.t0) / Math.max(EPS, f.t1 - f.t0);
        s.flash = Math.max(s.flash, a * Math.pow(1 - p, 2));
      } else if (f.type === "glow") s.glow = Math.max(s.glow, a * envelope(t, f.t0, f.t1, 0.25, 0.35));
    }
    return s;
  }
  function subPresence(subs, t, ramp) {
    const r = ramp == null ? 0.12 : ramp;
    let v = 0;
    for (const s of subs || []) {
      if (t < s.t0 - r || t > s.t1 + r) continue;
      let e = 1;
      if (t < s.t0) e = 1 - (s.t0 - t) / r; else if (t > s.t1) e = 1 - (t - s.t1) / r;
      v = Math.max(v, e);
    }
    return clamp(v, 0, 1);
  }
  function musicGain(m, t, total, subs) {
    let g = clamp(m.volume == null ? 1 : +m.volume, 0, 1);
    if (m.fade_in > 0 && t < m.fade_in) g *= clamp(t / m.fade_in, 0, 1);
    if (m.fade_out > 0 && t > total - m.fade_out) g *= clamp((total - t) / m.fade_out, 0, 1);
    g *= 1 - clamp(+m.duck || 0, 0, 1) * subPresence(subs, t);
    return clamp(g, 0, 1);
  }

  // --- биты ---
  function bpmGrid(bpm, dur, phase) {
    if (!(bpm > 0)) return [];
    const p = 60 / bpm, out = [];
    for (let t = phase || 0; t <= dur + EPS; t += p) out.push(r4(t));
    return out;
  }
  // Данные биты (время трека) дополняем сеткой по bpm за их пределами.
  function extendBeats(given, bpm, dur) {
    if (!given || !given.length) return bpmGrid(bpm, dur, 0);
    if (!(bpm > 0)) return given.slice();
    const p = 60 / bpm, first = given[0], last = given[given.length - 1];
    const grid = bpmGrid(bpm, dur, ((first % p) + p) % p);
    return grid.filter((b) => b < first - p / 2).concat(given, grid.filter((b) => b > last + p / 2));
  }
  function beatsForTimeline(trackBeats, start, total) {
    const out = [];
    for (const b of trackBeats || []) { const x = r4(b - start); if (x >= -EPS && x <= total + EPS) out.push(x); }
    return out;
  }
  function computePeaks(samples, rate, step) {
    const hop = Math.max(1, Math.round(rate * (step || PEAK_STEP)));
    const n = Math.ceil(samples.length / hop), out = new Float32Array(n);
    let mx = 0;
    for (let i = 0; i < n; i++) {
      let p = 0; const a = i * hop, b = Math.min(samples.length, a + hop);
      for (let j = a; j < b; j++) { const v = Math.abs(samples[j]); if (v > p) p = v; }
      out[i] = p; if (p > mx) mx = p;
    }
    if (mx > 0) for (let i = 0; i < n; i++) out[i] /= mx;
    return out;
  }

  // --- история ---
  class History {
    constructor(limit) { this.limit = limit || 300; this.u = []; this.r = []; this.pending = null; }
    begin(snap) { if (this.pending == null) this.pending = snap; }
    end(snap) {
      if (this.pending == null) return false;
      const p = this.pending; this.pending = null;
      if (p === snap) return false;
      this.u.push(p); if (this.u.length > this.limit) this.u.shift();
      this.r.length = 0;
      return true;
    }
    cancel() { const p = this.pending; this.pending = null; return p; }
    undo(cur) { this.end(cur); if (!this.u.length) return null; this.r.push(cur); return this.u.pop(); }
    redo(cur) { this.end(cur); if (!this.r.length) return null; this.u.push(cur); return this.r.pop(); }
    canUndo() { return this.u.length > 0; }
    canRedo() { return this.r.length > 0; }
    clear() { this.u = []; this.r = []; this.pending = null; }
  }

  // --- данные ---
  function normalize(e, styleIds) {
    e = clone(e || {});
    const st0 = (styleIds && styleIds[0]) || "";
    e.version = e.version || 1;
    e.segments = (e.segments || []).filter((s) => s && +s.out > +s.in)
      .map((s) => Object.assign({}, s, { id: s.id || uid("v"), in: +s.in, out: +s.out }));
    e.subs = (e.subs || []).map((s) => Object.assign({}, s, {
      id: s.id || uid("t"), t0: +s.t0 || 0, t1: +s.t1 || 0, text: String(s.text == null ? "" : s.text),
      style: s.style || st0, accent: Array.isArray(s.accent) ? s.accent.filter((x) => Number.isInteger(x)) : [], manual: !!s.manual,
    })).filter((s) => s.t1 > s.t0).sort(byT0);
    e.fx = (e.fx || []).map((f) => Object.assign({}, f, {
      id: f.id || uid("f"), type: f.type || "zoom", t0: +f.t0 || 0, t1: +f.t1 || 0,
      amount: f.amount == null ? 0.5 : clamp(+f.amount, 0, 1), manual: !!f.manual,
    })).filter((f) => f.t1 > f.t0).sort(byT0);
    e.music = Object.assign({ track: null, start: 0, volume: 0.6, duck: 0.5, fade_in: 0.5, fade_out: 1 }, e.music || {});
    e.orig_volume = e.orig_volume == null ? 1 : +e.orig_volume;
    e.look = Object.assign({ id: "", saturation: 1, sharpen: 0, grain: 0, glow: 0, vignette: 0 }, e.look || {});
    e.mirror = !!e.mirror;
    e.zoom_base = e.zoom_base == null ? 1 : +e.zoom_base;
    if (e.hook) e.hook.text = e.hook.text || "";
    e.speed = e.speed == null ? 1 : +e.speed;
    return e;
  }
  // Ручные блоки текущей (ещё не сохранённой) правки переносятся в результат другого пресета:
  // бэкенд видит только сохранённую версию. Автосубтитры, пересекающиеся с ручными, и автоэффекты того же типа рядом убираются.
  function mergeManual(next, cur) {
    const mSubs = (cur.subs || []).filter((s) => s.manual), mFx = (cur.fx || []).filter((f) => f.manual);
    const sIds = new Set(mSubs.map((s) => s.id)), fIds = new Set(mFx.map((f) => f.id));
    const hit = (a, b) => a.t0 < b.t1 - EPS && a.t1 > b.t0 + EPS;
    return Object.assign({}, next, {
      subs: (next.subs || []).filter((s) => !sIds.has(s.id) && !mSubs.some((m) => hit(s, m))).concat(mSubs.map((s) => Object.assign({}, s))).sort(byT0),
      fx: (next.fx || []).filter((f) => !fIds.has(f.id) && !mFx.some((m) => m.type === f.type && hit(f, m))).concat(mFx.map((f) => Object.assign({}, f))).sort(byT0),
    });
  }
  const countManual = (e) => (e.subs || []).filter((s) => s.manual).length + (e.fx || []).filter((f) => f.manual).length;

  // --- раскладка и формат ---
  function rowLayout(fxLanes) {
    const R = [["ruler", 26], ["seg", 44], ["aud", 40], ["mus", 40], ["sub", 40], ["fx", Math.max(36, (fxLanes || 1) * 22 + 8)]];
    const out = {}; let y = 0;
    for (const [k, h] of R) { out[k] = { y, h }; y += h + 4; }
    out.H = y + 4;
    return out;
  }
  function rulerStep(pps) {
    const steps = [0.1, 0.2, 0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300];
    let step = steps[steps.length - 1];
    for (const s of steps) if (s * pps >= 64) { step = s; break; }
    const div = (step * pps) / 5 >= 8 ? 5 : 2;
    return { step, minor: step / div, div };
  }
  function fmtTime(t, frac) {
    const f = frac == null ? 2 : frac, p = Math.pow(10, f);
    t = Math.round(Math.max(0, t || 0) * p) / p;
    const m = Math.floor(t / 60), s = t - m * 60;
    const ss = f ? s.toFixed(f).padStart(3 + f, "0") : String(Math.floor(s)).padStart(2, "0");
    return m + ":" + ss;
  }

  const core = {
    EPS, FPS, MIN_BLOCK, MIN_SEG, clamp, r4, clone, uid, segDur, segStarts, totalDur, locate, tlToSrc, srcToTl,
    remapTime, remapBlocks, trimSegment, deleteSegment, splitSegmentAt, words, splitSub, splitFx, karaokeIndex,
    layoutLines, applyCase, neighborBounds, moveBlock, trimBlock, assignLanes, snapValue, snapMove, snapTargets,
    snapMusic, envelope, fxState, subPresence, musicGain, bpmGrid, extendBeats, beatsForTimeline, computePeaks,
    History, normalize, countManual, mergeManual, rowLayout, rulerStep, fmtTime,
  };

  if (typeof document === "undefined" || !document.createElement) {
    G.KlipperEditor = { open: async () => false, close: async () => true, onEvent() {}, _test: core };
    return;
  }

  // ================================================================================================
  // 2. Интерфейс
  // ================================================================================================
  const esc = (t) => String(t == null ? "" : t).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const col = (c, d) => (typeof c === "string" && /^(#[0-9a-f]{3,8}|rgba?\([\d\s.,%]+\))$/i.test(c.trim()) ? c.trim() : d);
  const fam = (f) => `'${String(f || "Manrope").replace(/['"\\;<>]/g, "")}', system-ui, sans-serif`;
  const FX_NAME = { zoom: "Зум", shake: "Тряска", flash: "Вспышка", glow: "Свечение", sfx: "Звук" };
  const FX_ICON = { zoom: "ti-zoom-in", shake: "ti-wave-sine", flash: "ti-bolt", glow: "ti-sun", sfx: "ti-volume" };
  const FX_DUR = { zoom: 1.0, shake: 0.5, flash: 0.25, glow: 1.5, sfx: 1.0 };
  const CATS = [["", "Любой контент"], ["film", "Кино"], ["series", "Сериалы"], ["game", "Игры"], ["stream", "Стримы"], ["video", "Видео"]];
  const PLATS = [["", "Любая площадка"], ["tiktok", "TikTok"], ["youtube", "YouTube Shorts"], ["instagram", "Instagram Reels"], ["vk", "VK Клипы"]];
  const FALLBACK_STYLE = { name: "Обычный", karaoke: false, lines: [{ css_family: "Manrope", weight: 800, size: 72, tracking: 0, case: "as_is", fill: "#ffffff", stroke: "#000000" }] };
  const isMac = /Mac|iPhone|iPad/.test((G.navigator && G.navigator.platform) || "");
  const MOD = isMac ? "⌘" : "Ctrl+";

  const E = {
    open: false, ready: false, root: null, el: {}, file: null, opts: {}, clip: null, edit: null, savedJson: "",
    styles: {}, looks: {}, presets: [], tracks: {}, trackBeats: {}, peaks: {}, staticBeats: [], waveform: [],
    proxyStart: 0, proxyDur: 0, videoOk: false, curSeg: 0, t: 0, playing: false, pps: 60, snap: true,
    hist: new History(), sel: null, drag: null, busy: false, modal: null, inline: null, pop: null,
    keepManual: true, mq: { q: "", category: "", platform: "" }, mres: null, mreq: 0, prev: null,
    k: 0.25, fw: 270, fh: 480, subSig: "", kIdx: -2, colors: {}, L: rowLayout(1), raf: 0, lastWall: 0,
    lastPlayTry: 0, bgQueued: false, prevFocus: null, ro: null, ac: null, hooked: false, grainUrl: "",
  };

  function getApi() {
    if (G.__klipperMockApi) return G.__klipperMockApi;
    try { if (typeof api !== "undefined" && api) return api; } catch (_) { /* api объявлен через let в app.js */ }
    return G.api || (G.pywebview && G.pywebview.api) || null;
  }
  async function call(name, ...args) {
    const a = getApi();
    if (!a || typeof a[name] !== "function") return { error: "Эта функция редактора недоступна в текущей версии программы" };
    try {
      const r = await a[name](...args);
      return r == null ? {} : r;
    } catch (e) {
      console.error("[editor]", name, e);
      return { error: "Программа не ответила. Попробуй ещё раз, а если повторится — перезапусти Клиппер" };
    }
  }
  const jsonOf = () => JSON.stringify(E.edit);
  const total = () => totalDur(E.edit.segments);
  const isDirty = () => E.ready && jsonOf() !== E.savedJson;
  const styleOf = (id) => E.styles[id] || E.styles[Object.keys(E.styles)[0]] || FALLBACK_STYLE;
  const selObj = () => {
    const s = E.sel; if (!s || !E.edit) return null;
    if (s.kind === "sub") return E.edit.subs.find((x) => x.id === s.id) || null;
    if (s.kind === "fx") return E.edit.fx.find((x) => x.id === s.id) || null;
    if (s.kind === "seg") return E.edit.segments.find((x) => x.id === s.id) || null;
    if (s.kind === "mus") return E.edit.music;
    return null;
  };
  const segLimits = () => ({ min: E.proxyStart, max: E.proxyStart + (E.proxyDur > 0 ? E.proxyDur : 3600), minDur: MIN_SEG });
  function trackDur(tr) {
    if (!tr) return 0;
    const a = E.el.music;
    if (a && a.dataset.url === tr.url && isFinite(a.duration) && a.duration > 0) return a.duration;
    return +tr.duration || 600;
  }
  function curBeats() {
    const m = E.edit.music, tb = m.track != null ? E.trackBeats[m.track] : null;
    return tb ? beatsForTimeline(tb, m.start, total()) : E.staticBeats;
  }
  function cacheTrack(tr, beatsTl, start) {
    if (!tr || tr.id == null) return;
    E.tracks[tr.id] = tr;
    if (Array.isArray(beatsTl) && beatsTl.length) {
      E.trackBeats[tr.id] = extendBeats(beatsTl.map((b) => r4(b + (+start || 0))), tr.bpm, +tr.duration || 300);
    } else if (!E.trackBeats[tr.id]) {
      if (Array.isArray(tr.beats) && tr.beats.length) E.trackBeats[tr.id] = extendBeats(tr.beats, tr.bpm, +tr.duration || 300);
      else if (tr.bpm) E.trackBeats[tr.id] = bpmGrid(tr.bpm, +tr.duration || 300, 0);
    }
  }

  // ---------------------------------------------------------------- DOM
  function lab(row, icon, name, act) {
    return `<button type="button" class="ke-lab" data-row="${row}" data-act="${act || "lab"}"><i class="ti ${icon}" aria-hidden="true"></i><span>${name}</span></button>`;
  }
  function buildDom() {
    const root = document.createElement("div");
    root.className = "ke";
    root.setAttribute("role", "dialog");
    root.setAttribute("aria-modal", "true");
    root.setAttribute("aria-label", "Монтаж клипа");
    root.tabIndex = -1;
    root.innerHTML = `
<header class="ke-top">
  <button type="button" class="ke-ib" data-act="close" title="Закрыть (Esc)" aria-label="Закрыть редактор"><i class="ti ti-x"></i></button>
  <div class="ke-title"><b data-ref="title">Монтаж</b><span class="ke-dirty hidden" data-ref="dirty">Не сохранено</span></div>
  <div class="ke-sp"></div>
  <div class="ke-pop-wrap">
    <button type="button" class="ke-tb" data-act="presets" data-ref="presetBtn" aria-haspopup="true" aria-expanded="false">
      <i class="ti ti-wand"></i><span>Другой пресет</span><small data-ref="presetName"></small><i class="ti ti-chevron-down"></i></button>
    <div class="ke-pop ke-pop-r hidden" data-ref="presetPop"></div>
  </div>
  <label class="ke-look"><i class="ti ti-palette" aria-hidden="true"></i><span>Цвет</span><select data-ref="lookSel" data-path="edit.look.id" aria-label="Цветовой стиль"></select></label>
  <span class="ke-div"></span>
  <button type="button" class="ke-ib" data-act="undo" data-ref="undo" title="Отменить (${MOD}Z)" aria-label="Отменить"><i class="ti ti-arrow-back-up"></i></button>
  <button type="button" class="ke-ib" data-act="redo" data-ref="redo" title="Вернуть (⇧${MOD}Z)" aria-label="Вернуть"><i class="ti ti-arrow-forward-up"></i></button>
  <button type="button" class="ke-save" data-act="save" data-ref="save" title="Сохранить и пересобрать клип (${MOD}S)"><i class="ti ti-device-floppy"></i>Сохранить</button>
</header>
<div class="ke-main">
  <div class="ke-stage" data-ref="stage">
    <div class="ke-frame" data-ref="frame">
      <div class="ke-cam" data-ref="cam">
        <video data-ref="video" playsinline preload="auto" disablepictureinpicture></video>
        <canvas class="ke-glowc" data-ref="glow" width="90" height="160" aria-hidden="true"></canvas>
      </div>
      <div class="ke-vig" data-ref="vig"></div>
      <div class="ke-grain" data-ref="grain"></div>
      <div class="ke-flash" data-ref="flash"></div>
      <div class="ke-subs" data-ref="subs" title="Двойной щелчок — изменить текст"></div>
      <div class="ke-novideo hidden" data-ref="novideo"><i class="ti ti-movie-off"></i>Превью не загрузилось. Правки всё равно сохранятся</div>
    </div>
  </div>
  <aside class="ke-insp" data-ref="insp" aria-label="Свойства выбранного"></aside>
</div>
<section class="ke-tl" data-ref="tl" aria-label="Таймлайн">
  <div class="ke-tl-resize" data-ref="tlResize" role="separator" aria-orientation="horizontal" aria-label="Высота таймлайна" title="Потяни, чтобы изменить высоту"></div>
  <div class="ke-tlbar">
    <button type="button" class="ke-ib ke-play" data-act="play" data-ref="play" aria-label="Воспроизвести" title="Воспроизвести (пробел)"><i class="ti ti-player-play"></i></button>
    <span class="ke-time" data-ref="time">0:00.00 / 0:00.00</span>
    <span class="ke-div"></span>
    <button type="button" class="ke-tb" data-act="split" title="Разрезать по курсору (S)"><i class="ti ti-scissors"></i><span>Разрезать</span></button>
    <button type="button" class="ke-tb" data-act="addsub" title="Добавить субтитр в позиции курсора (T)"><i class="ti ti-text-plus"></i><span>Добавить субтитр</span></button>
    <div class="ke-pop-wrap">
      <button type="button" class="ke-tb" data-act="fxmenu" data-ref="fxBtn" aria-haspopup="menu" aria-expanded="false" title="Добавить эффект в позиции курсора (E)"><i class="ti ti-sparkles"></i><span>Добавить эффект</span><i class="ti ti-chevron-down"></i></button>
      <div class="ke-pop hidden" data-ref="fxPop" role="menu">
        ${["zoom", "shake", "flash", "glow", "sfx"].map((k) => `<button type="button" role="menuitem" class="ke-pop-item ke-fxi" data-act="addfx" data-type="${k}"><i class="ti ${FX_ICON[k]} ke-c-${k}"></i><span>${FX_NAME[k]}</span></button>`).join("")}
      </div>
    </div>
    <button type="button" class="ke-tb" data-act="del" data-ref="del" title="Удалить выбранное (Delete)"><i class="ti ti-trash"></i><span>Удалить</span></button>
    <div class="ke-sp"></div>
    <button type="button" class="ke-tb" data-act="snap" data-ref="snap" aria-pressed="true" title="Привязка к битам, краям и курсору. Alt при перетаскивании — временно без привязки"><i class="ti ti-magnet"></i><span>Привязка</span></button>
    <span class="ke-div"></span>
    <button type="button" class="ke-ib" data-act="zout" aria-label="Отдалить таймлайн" title="Отдалить (−)"><i class="ti ti-zoom-out"></i></button>
    <input type="range" class="ke-zoom" data-ref="zoom" min="0" max="1000" step="1" aria-label="Масштаб таймлайна">
    <button type="button" class="ke-ib" data-act="zin" aria-label="Приблизить таймлайн" title="Приблизить (+). Также ${MOD.replace("+", "")} + колесо"><i class="ti ti-zoom-in"></i></button>
    <button type="button" class="ke-tb" data-act="fit" title="Показать весь клип"><i class="ti ti-arrows-horizontal"></i><span>Вместить</span></button>
  </div>
  <div class="ke-tlbody" data-ref="tlbody">
    <div class="ke-labels" data-ref="labels">
      <div class="ke-lab ke-lab-ruler" data-row="ruler"></div>
      ${lab("seg", "ti-movie", "Видео")}${lab("aud", "ti-volume", "Звук")}${lab("mus", "ti-music", "Музыка")}${lab("sub", "ti-text-caption", "Субтитры")}${lab("fx", "ti-sparkles", "Эффекты")}
    </div>
    <div class="ke-scroll" data-ref="scroll">
      <div class="ke-content" data-ref="content">
        <div class="ke-stick" data-ref="stick"><canvas data-ref="bg" aria-hidden="true"></canvas></div>
        <div class="ke-rows" data-ref="rows">
          <div class="ke-row" data-row="ruler"></div><div class="ke-row" data-row="seg"></div><div class="ke-row" data-row="aud"></div>
          <div class="ke-row" data-row="mus"></div><div class="ke-row" data-row="sub"></div><div class="ke-row" data-row="fx"></div>
        </div>
        <div class="ke-snapline hidden" data-ref="snapline"></div>
        <div class="ke-ph" data-ref="ph"><i></i></div>
      </div>
    </div>
  </div>
</section>
<audio data-ref="music" preload="auto"></audio>
<div class="ke-state" data-ref="state"><div class="ke-state-c"><i class="ti ti-loader-2 ke-spin"></i><b>Открываю монтаж</b></div></div>
<div class="ke-busy hidden" data-ref="busy" role="alert" aria-live="assertive">
  <div class="ke-busy-c"><b data-ref="busyT">Собираю клип</b><div class="ke-bar"><div data-ref="busyBar"></div></div><small data-ref="busyM"></small></div>
</div>
<div class="ke-toast hidden" data-ref="toast" role="status" aria-live="polite"></div>`;
    E.root = root;
    E.el = {};
    root.querySelectorAll("[data-ref]").forEach((n) => { E.el[n.dataset.ref] = n; });
    E.el.rowEls = {}; root.querySelectorAll(".ke-row").forEach((n) => { E.el.rowEls[n.dataset.row] = n; });
    E.el.labEls = {}; root.querySelectorAll(".ke-lab").forEach((n) => { E.el.labEls[n.dataset.row] = n; });
    document.body.appendChild(root);
    const cs = getComputedStyle(root);
    const v = (n, d) => (cs.getPropertyValue(n) || "").trim() || d;
    E.colors = { card: v("--card", "#1e2128"), soft: v("--soft", "#262a32"), line: v("--line", "#2b3039"), line2: v("--line2", "#3a404b"),
      text2: v("--text2", "#a9afba"), muted: v("--muted", "#8f96a2"), plan: v("--plan", "#6aa6ff"), pub: v("--pub", "#59c98c"),
      score: v("--score", "#F4B740"), panel: v("--panel", "#1a1d23") };
    if (!E.grainUrl) E.grainUrl = makeGrain();
    E.el.grain.style.backgroundImage = E.grainUrl ? `url(${E.grainUrl})` : "";
    wire();
  }
  function makeGrain() {
    try {
      const c = document.createElement("canvas"); c.width = c.height = 128;
      const x = c.getContext("2d"), d = x.createImageData(128, 128);
      for (let i = 0; i < d.data.length; i += 4) { const g = Math.random() * 255; d.data[i] = d.data[i + 1] = d.data[i + 2] = g; d.data[i + 3] = 255; }
      x.putImageData(d, 0, 0);
      return c.toDataURL("image/png");
    } catch (_) { return ""; }
  }

  // ---------------------------------------------------------------- события
  const listeners = [];
  function on(target, type, fn, opt) { target.addEventListener(type, fn, opt); listeners.push([target, type, fn, opt]); }
  function wire() {
    const el = E.el, root = E.root;
    on(root, "click", onClick);
    on(root, "input", onInput);
    on(root, "change", onChange);
    on(root, "pointerdown", (e) => { if (E.pop && !e.target.closest(".ke-pop-wrap")) closePops(); }, true);
    on(G, "keydown", onKey, true);
    on(G, "keyup", (e) => { if (E.open && e.code === "Space" && e.target && e.target.closest && e.target.closest("button") && !E.modal) e.preventDefault(); }, true);
    on(G, "pointermove", (e) => { if (E.drag) E.drag.move(e); });
    on(G, "pointerup", endDrag);
    on(G, "pointercancel", endDrag);
    on(G, "resize", () => { layoutFrame(); renderTimeline(); });
    on(el.rows, "pointerdown", onRowsDown);
    on(el.rows, "pointermove", hoverCursor);
    on(el.rows, "dblclick", (e) => {
      const b = e.target.closest(".ke-blk");
      if (b && b.dataset.kind === "sub") inlineEdit(b.dataset.id, b);
    });
    on(el.scroll, "scroll", queueBg, { passive: true });
    on(el.scroll, "wheel", onWheel, { passive: false });
    on(el.zoom, "input", () => setZoom(zoomFromSlider(+el.zoom.value)));
    on(el.frame, "click", (e) => { if (!e.target.closest(".ke-subs")) togglePlay(); });
    on(el.subs, "click", (e) => { e.stopPropagation(); const id = el.subs.dataset.id; if (id) select({ kind: "sub", id }); });
    on(el.subs, "dblclick", (e) => { e.stopPropagation(); const id = el.subs.dataset.id; if (id) inlineEdit(id, el.subs); });
    on(el.tlResize, "pointerdown", startTlResize);
    const v = el.video;
    on(v, "loadedmetadata", () => {
      E.videoOk = true;
      if (isFinite(v.duration) && v.duration > 0) E.proxyDur = Math.max(E.proxyDur, v.duration);
      el.novideo.classList.add("hidden");
      seekMedia(true);
    });
    on(v, "error", () => { if (v.getAttribute("src")) { E.videoOk = false; el.novideo.classList.remove("hidden"); } });
    on(v, "seeked", () => { if (!E.playing) renderPreview(); });
    on(el.music, "loadedmetadata", () => { if (E.ready) { renderTimeline(); syncMusic(true); } });
    if (G.ResizeObserver) {
      E.ro = new ResizeObserver(() => { layoutFrame(); renderTimeline(); });
      E.ro.observe(el.stage); E.ro.observe(el.scroll);
    }
  }
  function unwire() {
    for (const [t, ty, fn, opt] of listeners) t.removeEventListener(ty, fn, opt);
    listeners.length = 0;
    if (E.ro) { E.ro.disconnect(); E.ro = null; }
  }
  function hookEvents() {
    if (E.hooked) return;
    const A = G.App;
    if (!A || typeof A.onEvent !== "function") return;
    const base = A.onEvent.bind(A);
    A.onEvent = function (e) {
      try { if (e && e.kind === "edit") onEditEvent(e); } catch (err) { console.error(err); }
      try { return base(e); } catch (err) { if (!(e && e.kind === "edit")) throw err; }
    };
    E.hooked = true;
  }
  function onEditEvent(e) {
    if (!E.open || !e || (e.file && E.file && e.file !== E.file) || !E.busy) return;
    if (e.state === "rendering") { setBusyFrac(e.frac == null ? null : +e.frac); if (e.message) E.el.busyM.textContent = e.message; }
    else if (e.state === "done") setBusyFrac(1);
    else if (e.state === "error" && e.message) E.el.busyM.textContent = e.message;
  }

  // ---------------------------------------------------------------- открыть / закрыть
  async function open(file, opts) {
    if (E.open) { const ok = await close(); if (!ok) return false; }
    E.open = true; E.ready = false; E.file = file; E.opts = opts || {};
    E.prevFocus = document.activeElement;
    E.tracks = {}; E.trackBeats = {}; E.peaks = {}; E.staticBeats = []; E.mres = null; E.sel = null; E.t = 0;
    E.playing = false; E.hist.clear(); E.busy = false; E.subSig = ""; E.videoOk = false; E.proxyDur = 0;
    buildDom();
    hookEvents();
    E.root.focus({ preventScroll: true });
    const r = await call("edit_load", file);
    if (!E.open || E.file !== file) return false;
    if (!r || r.error || !r.edit) {
      E.el.state.innerHTML = `<div class="ke-state-c"><i class="ti ti-alert-triangle"></i><b>Монтаж не открылся</b><p>${esc((r && r.error) || "Не удалось прочитать данные клипа")}</p><button type="button" class="ke-save" data-act="close">Закрыть</button></div>`;
      return false;
    }
    init(r);
    return true;
  }
  function init(r) {
    E.clip = r.clip || { file: E.file };
    E.styles = r.styles || {};
    E.looks = r.looks || {};
    E.sfx = Array.isArray(r.sfx) ? r.sfx : [];
    E.presets = r.presets || [];
    E.edit = normalize(r.edit, Object.keys(E.styles));
    E.savedJson = jsonOf();
    E.proxyStart = +r.proxy_start || 0;
    E.waveform = Array.isArray(r.waveform) ? r.waveform : [];
    E.proxyDur = E.waveform.length * PEAK_STEP;
    if (r.music) cacheTrack(r.music, r.beats, E.edit.music.start);
    else E.staticBeats = Array.isArray(r.beats) ? r.beats.slice() : [];
    E.mq = { q: "", category: E.edit.category || "", platform: "" };
    E.el.title.textContent = E.clip.title || String(E.file || "").split(/[\\/]/).pop() || "Клип";
    E.el.lookSel.innerHTML = Object.keys(E.looks).map((id) => `<option value="${esc(id)}">${esc(E.looks[id].name || id)}</option>`).join("");
    E.el.lookSel.closest(".ke-look").classList.toggle("hidden", !Object.keys(E.looks).length);
    E.el.state.classList.add("hidden");
    E.ready = true;
    if (r.proxy_url) E.el.video.src = r.proxy_url; else E.el.novideo.classList.remove("hidden");
    syncMusicSrc();
    layoutFrame();
    E.pps = fitPps();
    renderTimeline();
    renderInspector();
    renderPreview();
    updateChrome();
    E.lastWall = performance.now();
    cancelAnimationFrame(E.raf);
    E.raf = requestAnimationFrame(tick);
  }
  async function close(arg) {
    if (!E.open) return true;
    const force = arg === true || (arg && arg.force);
    if (E.busy) return false;
    if (!force && isDirty()) {
      pause();
      const k = await ask({ title: "Закрыть без сохранения?", text: "В этом клипе есть правки, которые ещё не сохранены.",
        buttons: [{ k: "save", label: "Сохранить и закрыть", primary: true }, { k: "drop", label: "Закрыть без сохранения", danger: true }, { k: "cancel", label: "Остаться" }] });
      if (k === "save") { if (!(await save())) return false; }
      else if (k !== "drop") return false;
    }
    teardown();
    return true;
  }
  function teardown() {
    E.open = false; E.ready = false;
    cancelAnimationFrame(E.raf);
    stopPreview();
    try { E.el.video.pause(); E.el.video.removeAttribute("src"); E.el.video.load(); } catch (_) { /* ignore */ }
    try { E.el.music.pause(); E.el.music.removeAttribute("src"); } catch (_) { /* ignore */ }
    if (E.ac) { try { E.ac.close(); } catch (_) { /* ignore */ } E.ac = null; }
    unwire();
    if (E.root) E.root.remove();
    E.root = null; E.el = {}; E.drag = null; E.modal = null; E.inline = null; E.pop = null;
    try { G.dispatchEvent(new CustomEvent("klipper-editor-closed", { detail: { file: E.file } })); } catch (_) { /* ignore */ }
    if (typeof E.opts.onClose === "function") E.opts.onClose();
    if (E.prevFocus && E.prevFocus.focus) { try { E.prevFocus.focus(); } catch (_) { /* ignore */ } }
  }

  // ---------------------------------------------------------------- правки
  function mutate(fn, o) {
    if (!E.ready || E.busy) return;
    const before = jsonOf();
    E.hist.end(before);
    E.hist.begin(before);
    const r = fn(E.edit);
    if (r && typeof r === "object" && r !== E.edit) E.edit = r;
    E.hist.end(jsonOf());
    changed(o);
  }
  function changed(o) {
    o = o || {};
    const ed = E.edit;
    ed.subs.sort(byT0); ed.fx.sort(byT0);
    if (E.sel && !selObj()) E.sel = null;
    if (E.t > total()) E.t = total();
    syncMusicSrc();
    renderTimeline();
    if (!E.playing) seekMedia(false);
    renderPreview();
    if (o.insp) syncInspector(); else renderInspector();
    updateChrome();
  }
  function select(s) {
    const same = (E.sel && s && E.sel.kind === s.kind && E.sel.id === s.id) || (!E.sel && !s);
    E.sel = s;
    renderTimeline();
    if (!same) renderInspector();
    updateChrome();
  }
  function undo() {
    if (!E.ready || E.busy) return;
    const prev = E.hist.undo(jsonOf());
    if (prev == null) { toast("Отменять нечего"); return; }
    E.edit = JSON.parse(prev); changed();
  }
  function redo() {
    if (!E.ready || E.busy) return;
    const nxt = E.hist.redo(jsonOf());
    if (nxt == null) { toast("Возвращать нечего"); return; }
    E.edit = JSON.parse(nxt); changed();
  }

  function splitAtPlayhead() {
    if (!E.ready) return;
    const ed = E.edit, t = E.t, s = E.sel, b = selObj();
    if (s && (s.kind === "sub" || s.kind === "fx") && b && t > b.t0 && t < b.t1) {
      const key = s.kind === "sub" ? "subs" : "fx";
      const parts = s.kind === "sub" ? splitSub(b, t, uid("t")) : splitFx(b, t, uid("f"));
      if (parts) {
        mutate((e) => { const i = e[key].findIndex((x) => x.id === b.id); e[key].splice(i, 1, parts[0], parts[1]); });
        select({ kind: s.kind, id: parts[1].id });
        return;
      }
    }
    const id = uid("v");
    const r = splitSegmentAt(ed, t, id);
    if (!r) { toast("Здесь нечего разрезать: курсор на склейке или у самого края"); return; }
    mutate(() => r);
    select({ kind: "seg", id });
  }
  function addSub() {
    if (!E.ready) return;
    const ed = E.edit, T = total();
    let t0 = E.t;
    const inside = ed.subs.find((s) => t0 >= s.t0 && t0 < s.t1);
    if (inside) t0 = inside.t1;
    const next = ed.subs.filter((s) => s.t0 >= t0 - EPS).sort(byT0)[0];
    const t1 = Math.min(t0 + 1.5, next ? next.t0 : T, T);
    if (t1 - t0 < 0.3) { toast("Здесь нет места для субтитра — передвинь курсор"); return; }
    const prev = ed.subs.filter((s) => s.t1 <= t0 + EPS).pop();
    const style = (prev && prev.style) || (ed.subs[0] && ed.subs[0].style) || Object.keys(E.styles)[0] || "";
    const sub = { id: uid("t"), t0: r4(t0), t1: r4(t1), text: "Новый субтитр", style, accent: [], manual: true };
    mutate((e) => { e.subs.push(sub); });
    pause();
    E.sel = { kind: "sub", id: sub.id };
    seek(sub.t0 + 0.001);
    renderTimeline(); renderInspector(); updateChrome();
    requestAnimationFrame(() => inlineEdit(sub.id, E.el.subs));
  }
  function addFx(type) {
    closePops();
    if (!E.ready || !FX_NAME[type]) return;
    const T = total(), t0 = clamp(E.t, 0, Math.max(0, T - MIN_BLOCK));
    let len = FX_DUR[type], extra = {};
    if (type === "sfx") {
      const snd = sfxById(E.lastSfx) || E.sfx[0];
      if (!snd) { toast("Звуков нет: добавь их на вкладке «Звуки»"); return; }
      len = snd.len; extra = { sound: snd.id, name: snd.name };
      previewSfx(snd);
    }
    const t1 = Math.min(T, t0 + len);
    const f = Object.assign({ id: uid("f"), type, t0: r4(t0), t1: r4(t1), amount: type === "sfx" ? 0.7 : 0.6, manual: true }, extra);
    mutate((e) => { e.fx.push(f); });
    select({ kind: "fx", id: f.id });
  }
  function deleteSelected() {
    const s = E.sel;
    if (!s) { toast("Сначала выбери блок на таймлайне"); return; }
    if (s.kind === "sub") { mutate((e) => { e.subs = e.subs.filter((x) => x.id !== s.id); }); select(null); }
    else if (s.kind === "fx") { mutate((e) => { e.fx = e.fx.filter((x) => x.id !== s.id); }); select(null); }
    else if (s.kind === "seg") {
      if (E.edit.segments.length < 2) { toast("Это единственный фрагмент — его нельзя удалить"); return; }
      mutate((e) => deleteSegment(e, s.id)); select(null);
    } else if (s.kind === "mus") {
      if (E.edit.music.track == null) return;
      mutate((e) => { e.music.track = null; }); toast("Музыка убрана");
    }
  }

  // ---------------------------------------------------------------- воспроизведение
  function seek(t) {
    if (!E.ready) return;
    E.t = clamp(t, 0, total());
    seekMedia(true);
    renderPreview();
    positionPlayhead();
    updateTime();
  }
  function seekMedia(force) {
    if (!E.ready) return;
    const l = locate(E.edit.segments, E.t, "start");
    if (!l) return;
    E.curSeg = l.i;
    const v = E.el.video, pt = Math.max(0, l.src - E.proxyStart);
    if (E.videoOk && (force || Math.abs(v.currentTime - pt) > 0.03)) { try { v.currentTime = pt; } catch (_) { /* ignore */ } }
    syncMusic(true);
  }
  function play() {
    if (!E.ready || E.playing) return;
    stopPreview();
    if (E.t >= total() - 0.02) E.t = 0;
    E.playing = true;
    E.lastWall = performance.now();
    seekMedia(true);
    if (E.videoOk) {
      E.el.video.play().catch((err) => {
        if (err && err.name === "NotAllowedError" && E.playing) { pause(); toast("Система не дала включить видео. Нажми «Воспроизвести» ещё раз"); }
      });
    }
    updateChrome();
  }
  function pause() {
    if (!E.ready) return;
    E.playing = false;
    try { E.el.video.pause(); E.el.music.pause(); } catch (_) { /* ignore */ }
    updateChrome();
  }
  const togglePlay = () => (E.playing ? pause() : play());
  function syncMusic(force) {
    const a = E.el.music, m = E.edit && E.edit.music, tr = m && m.track != null ? E.tracks[m.track] : null;
    if (!a) return;
    if (!tr || !a.getAttribute("src")) { if (!a.paused) a.pause(); return; }
    const T = total(), want = m.start + E.t, dur = trackDur(tr);
    a.volume = musicGain(m, E.t, T, E.edit.subs);
    const inRange = want >= 0 && want < dur - 0.05;
    if (!E.playing || !inRange) {
      if (!a.paused) a.pause();
      if (force && inRange && a.readyState >= 1) { try { a.currentTime = want; } catch (_) { /* ignore */ } }
      return;
    }
    if (a.paused) { try { a.currentTime = want; } catch (_) { /* ignore */ } a.play().catch(() => {}); }
    else if (Math.abs(a.currentTime - want) > 0.2) { try { a.currentTime = want; } catch (_) { /* ignore */ } }
  }
  function tick(now) {
    if (!E.open) return;
    E.raf = requestAnimationFrame(tick);
    if (!E.ready) return;
    sfxTick();
    if (E.playing) {
      const segs = E.edit.segments, T = total(), starts = segStarts(segs), v = E.el.video;
      const usable = E.videoOk && v.readyState >= 1;
      if (usable) {
        let i = clamp(E.curSeg, 0, segs.length - 1);
        const s = segs[i];
        if (v.paused && !v.seeking && now - E.lastPlayTry > 500) { E.lastPlayTry = now; v.play().catch(() => {}); }
        if (!v.seeking) {
          const src = v.currentTime + E.proxyStart;
          if (src >= s.out - 0.5 / FPS || v.ended) {
            if (i + 1 < segs.length) {
              i += 1; E.curSeg = i; E.t = starts[i];
              try { v.currentTime = Math.max(0, segs[i].in - E.proxyStart); } catch (_) { /* ignore */ }
            } else { E.t = T; pause(); }
          } else if (src >= s.in - 0.25) E.t = clamp(starts[i] + Math.max(0, src - s.in), 0, T);
        }
      } else {
        E.t += ((now - E.lastWall) / 1000) * (E.edit.speed || 1);
        if (E.t >= T) { E.t = T; pause(); }
        const l = locate(segs, E.t, "start"); if (l) E.curSeg = l.i;
      }
      E.lastWall = now;
      syncMusic(false);
      followPlayhead();
      positionPlayhead();
      updateTime();
      renderPreview();
      if (E.el.grain && E.edit.look.grain > 0) E.el.grain.style.backgroundPosition = `${(Math.random() * 128) | 0}px ${(Math.random() * 128) | 0}px`;
    }
  }

  // ---------------------------------------------------------------- превью
  function layoutFrame() {
    if (!E.el.stage) return;
    const r = E.el.stage.getBoundingClientRect();
    const h = Math.max(160, Math.min(r.height - 28, ((r.width - 28) * 16) / 9));
    const w = (h * 9) / 16;
    E.fw = w; E.fh = h; E.k = w / 1080;
    E.el.frame.style.width = w + "px"; E.el.frame.style.height = h + "px";
    E.subSig = "";
    if (E.ready) renderPreview();
  }
  function renderPreview() {
    if (!E.ready) return;
    const ed = E.edit, t = E.t, fs = fxState(ed.fx, t), el = E.el;
    const sc = (ed.zoom_base || 1) * fs.zoom;
    el.cam.style.transform = `translate(${(fs.tx * E.fw).toFixed(2)}px, ${(fs.ty * E.fw).toFixed(2)}px) scale(${sc.toFixed(4)})${ed.mirror ? " scaleX(-1)" : ""}`;
    const L = ed.look;
    el.video.style.filter = `saturate(${clamp(+L.saturation || 0, 0, 3)}) contrast(${(1 + clamp((+L.sharpen || 0) / 1.6, 0, 1) * 0.12).toFixed(3)}) brightness(${(1 + fs.glow * 0.15).toFixed(3)})`;
    const g = clamp((+L.bloom || +L.glow || 0) * 0.6 + fs.glow * 0.75, 0, 1);
    el.glow.style.opacity = g.toFixed(3);
    if (g > 0.01) drawGlow();
    el.flash.style.opacity = fs.flash.toFixed(3);
    el.vig.style.opacity = clamp(+L.vignette || 0, 0, 1);
    el.grain.style.opacity = (clamp((+L.grain || 0) / 12, 0, 1) * 0.35).toFixed(3);
    try { el.video.volume = clamp(+ed.orig_volume, 0, 1); } catch (_) { /* ignore */ }
    renderSubs(t);
  }
  function drawGlow() {
    const v = E.el.video, c = E.el.glow;
    if (!E.videoOk || v.readyState < 2 || !v.videoWidth) return;
    const vw = v.videoWidth, vh = v.videoHeight, tgt = 9 / 16;
    let sw = vw, sh = vh, sx = 0, sy = 0;
    if (vw / vh > tgt) { sw = vh * tgt; sx = (vw - sw) / 2; } else { sh = vw / tgt; sy = (vh - sh) / 2; }
    try { c.getContext("2d").drawImage(v, sx, sy, sw, sh, 0, 0, c.width, c.height); } catch (_) { /* ignore */ }
  }
  function subHtml(sub, style) {
    const lines = layoutLines(sub.text, style), acc = new Set(sub.accent || []), k = E.k;
    return lines.map((ws, li) => {
      const L = style.lines[Math.min(li, style.lines.length - 1)] || {};
      const size = +L.size || 72, fill = col(L.fill, "#ffffff"), accC = col(L.accent, null);
      const kar = col(L.accent, null) || col(L.glow, null) || "#FFE600";
      const css = [`font-family:${fam(L.css_family)}`, `font-weight:${+L.weight || 800}`, `font-size:${(size * k).toFixed(2)}px`,
        `letter-spacing:${+L.tracking || 0}em`, `color:${fill}`];
      const glow = col(L.glow, null);
      if (glow) { const r = (+L.glow_r || 12) * k; css.push(`text-shadow:0 0 ${(r * 0.3).toFixed(2)}px ${glow},0 0 ${(r * 0.65).toFixed(2)}px ${glow},0 0 ${r.toFixed(2)}px ${glow}`); }
      const stroke = col(L.stroke, null);
      if (stroke) css.push(`-webkit-text-stroke:${Math.max(1, size * 0.1 * k).toFixed(2)}px ${stroke}`, "paint-order:stroke fill");
      const spans = ws.map((w) => {
        const c = acc.has(w.i) && accC ? accC : fill;
        return `<span data-i="${w.i}" data-c="${c}" data-k="${kar}" style="color:${c}">${esc(applyCase(w.w, L.case))}</span>`;
      }).join(" ");
      return `<div class="ke-sl" style="${css.join(";")}">${spans}</div>`;
    }).join("");
  }
  function renderSubs(t) {
    const ed = E.edit, el = E.el.subs;
    el.style.top = (((ed.sub_cy || 1920 * 0.48) / 1920) * 100).toFixed(2) + "%";
    let sub = null;
    for (const s of ed.subs) if (t >= s.t0 && t < s.t1) sub = s;
    const style = sub ? styleOf(sub.style) : null;
    const sig = sub ? [sub.id, sub.text, sub.style, (sub.accent || []).join(","), E.k.toFixed(4)].join("|") : "";
    if (sig !== E.subSig) {
      E.subSig = sig; E.kIdx = -2;
      el.innerHTML = sub ? subHtml(sub, style) : "";
      el.dataset.id = sub ? sub.id : "";
    }
    el.classList.toggle("sel", !!(sub && E.sel && E.sel.kind === "sub" && E.sel.id === sub.id));
    if (sub && style && style.karaoke) {
      const ki = karaokeIndex(sub, t);
      if (ki !== E.kIdx) {
        E.kIdx = ki;
        el.querySelectorAll("span[data-i]").forEach((sp) => {
          const cur = +sp.dataset.i === ki;
          sp.style.color = cur ? sp.dataset.k : sp.dataset.c;
          sp.classList.toggle("kcur", cur);
        });
      }
    }
  }

  // ---------------------------------------------------------------- таймлайн
  function fitPps() { const w = (E.el.scroll && E.el.scroll.clientWidth) || 800; return Math.max(2, (w - 48) / Math.max(1, total())); }
  const minPps = () => Math.max(1, fitPps() * 0.6);
  const MAX_PPS = 800;
  function zoomFromSlider(v) { const a = minPps(); return a * Math.pow(MAX_PPS / a, v / 1000); }
  function sliderFromZoom(p) { const a = minPps(); return Math.round((Math.log(p / a) / Math.log(MAX_PPS / a)) * 1000); }
  function setZoom(pps, anchorClientX) {
    if (!E.ready) return;
    const sc = E.el.scroll, r = sc.getBoundingClientRect();
    const ax = anchorClientX != null ? anchorClientX - r.left : sc.clientWidth / 2;
    const tAt = (sc.scrollLeft + ax) / E.pps;
    E.pps = clamp(pps, minPps(), MAX_PPS);
    renderTimeline();
    sc.scrollLeft = Math.max(0, tAt * E.pps - ax);
    drawBg();
  }
  function onWheel(e) {
    if (!E.ready) return;
    if (e.ctrlKey || e.metaKey) {
      e.preventDefault();
      setZoom(E.pps * Math.exp(-e.deltaY * 0.0045), e.clientX);
    } else if (Math.abs(e.deltaY) > Math.abs(e.deltaX) && !e.shiftKey) {
      const b = E.el.tlbody;
      if (b.scrollHeight > b.clientHeight + 2) return;   // дорожек много — колесо листает их вертикально
      e.preventDefault();
      E.el.scroll.scrollLeft += e.deltaY;
    }
  }
  function blkHtml(label, manual, icon) {
    return `${icon ? `<i class="ti ${icon}" aria-hidden="true"></i>` : ""}<span class="ke-bl">${esc(label)}</span>${manual ? `<i class="ti ti-pencil ke-man" aria-label="изменён вручную"></i>` : ""}`;
  }
  function patchRow(row, items) {
    const have = new Map();
    for (const n of row.children) if (n.dataset.id) have.set(n.dataset.id, n);
    for (const it of items) {
      let n = have.get(it.id);
      if (n) have.delete(it.id);
      else { n = document.createElement("div"); n.dataset.id = it.id; row.appendChild(n); }
      n.dataset.kind = it.kind;
      const sel = E.sel && E.sel.kind === it.kind && E.sel.id === it.id;
      n.className = `ke-blk ke-${it.kind}${it.cls ? " " + it.cls : ""}${sel ? " sel" : ""}${it.w < 26 ? " tiny" : ""}`;
      n.style.left = it.x.toFixed(1) + "px";
      n.style.width = Math.max(3, it.w).toFixed(1) + "px";
      if (it.top != null) { n.style.top = it.top + "px"; n.style.height = it.h + "px"; }
      if (n.dataset.sig !== it.html) { n.innerHTML = it.html; n.dataset.sig = it.html; }
      if (it.title != null && n.title !== it.title) n.title = it.title;
    }
    for (const n of have.values()) n.remove();
  }
  function renderTimeline() {
    if (!E.ready || !E.el.scroll) return;
    const ed = E.edit, T = total(), pps = E.pps, el = E.el;
    const lanes = assignLanes(ed.fx);
    const L = rowLayout(lanes.count);
    E.L = L;
    const W = Math.ceil(T * pps) + 160;
    el.content.style.width = W + "px";
    el.content.style.height = L.H + "px";
    el.stick.style.width = el.scroll.clientWidth + "px";
    el.stick.style.height = L.H + "px";
    for (const k of ["ruler", "seg", "aud", "mus", "sub", "fx"]) {
      const r = el.rowEls[k], lb = el.labEls[k];
      r.style.top = L[k].y + "px"; r.style.height = L[k].h + "px";
      if (lb) { lb.style.top = L[k].y + "px"; lb.style.height = L[k].h + "px"; }
    }
    el.labels.style.height = L.H + "px";
    const starts = segStarts(ed.segments);
    patchRow(el.rowEls.seg, ed.segments.map((s, i) => ({
      id: s.id, kind: "seg", x: starts[i] * pps, w: segDur(s) * pps,
      html: blkHtml(`Фрагмент ${i + 1} · ${segDur(s).toFixed(1)} с`, false),
      title: `Фрагмент ${i + 1}: ${fmtTime(s.in)}–${fmtTime(s.out)} исходника. Края можно тянуть`,
    })));
    patchRow(el.rowEls.sub, ed.subs.map((s) => ({
      id: s.id, kind: "sub", x: s.t0 * pps, w: (s.t1 - s.t0) * pps, cls: s.manual ? "man" : "",
      html: blkHtml(s.text || "…", s.manual), title: `${s.text} (${(s.t1 - s.t0).toFixed(2)} с). Двойной щелчок — изменить текст`,
    })));
    patchRow(el.rowEls.fx, ed.fx.map((f) => ({
      id: f.id, kind: "fx", x: f.t0 * pps, w: (f.t1 - f.t0) * pps, top: 4 + (lanes.lane[f.id] || 0) * 22, h: 18,
      cls: `ke-fx-${FX_NAME[f.type] ? f.type : "zoom"}${f.manual ? " man" : ""}`,
      html: blkHtml(f.type === "sfx" ? `♪ ${f.name || "Звук"}` : `${FX_NAME[f.type] || f.type} ${Math.round((f.amount || 0) * 100)}%`, f.manual),
      title: f.type === "sfx" ? `Звук «${f.name || f.sound}»${f.why ? ` на слово «${f.why}»` : ""}. Щёлкни, чтобы заменить` : `${FX_NAME[f.type] || f.type}, сила ${Math.round((f.amount || 0) * 100)}%`,
    })));
    const m = ed.music, tr = m.track != null ? E.tracks[m.track] : null;
    if (tr) {
      const len = Math.max(0, Math.min(T, trackDur(tr) - m.start));
      patchRow(el.rowEls.mus, [{ id: "music", kind: "mus", x: 0, w: len * pps,
        html: blkHtml(`${tr.title || "Трек"}${tr.artist ? " — " + tr.artist : ""}`, false, "ti-music"),
        title: `Тяни, чтобы сдвинуть трек. Сейчас он начинается с ${fmtTime(m.start)}` }]);
    } else {
      patchRow(el.rowEls.mus, [{ id: "addmus", kind: "addmus", x: 4, w: Math.min(200, Math.max(120, T * pps - 8)),
        html: blkHtml("Добавить музыку", false, "ti-plus"), title: "Выбрать трек" }]);
    }
    el.zoom.value = String(sliderFromZoom(E.pps));
    positionPlayhead();
    drawBg();
  }
  function positionPlayhead() {
    if (!E.el.ph) return;
    E.el.ph.style.transform = `translateX(${(E.t * E.pps).toFixed(1)}px)`;
    E.el.ph.style.height = E.L.H + "px";
  }
  function followPlayhead() {
    const sc = E.el.scroll, x = E.t * E.pps, w = sc.clientWidth;
    if (x > sc.scrollLeft + w - 40 || x < sc.scrollLeft) sc.scrollLeft = Math.max(0, x - 60);
  }
  function showSnap(t) {
    const s = E.el.snapline;
    if (t == null) { s.classList.add("hidden"); return; }
    s.classList.remove("hidden");
    s.style.transform = `translateX(${(t * E.pps).toFixed(1)}px)`;
    s.style.height = E.L.H + "px";
  }
  function queueBg() {
    if (E.bgQueued) return;
    E.bgQueued = true;
    requestAnimationFrame(() => { E.bgQueued = false; drawBg(); });
  }
  function drawBg() {
    if (!E.ready || !E.el.bg) return;
    const c = E.el.bg, sc = E.el.scroll, L = E.L, C = E.colors;
    const w = sc.clientWidth, h = L.H, dpr = G.devicePixelRatio || 1;
    if (c.width !== Math.round(w * dpr) || c.height !== Math.round(h * dpr)) {
      c.width = Math.round(w * dpr); c.height = Math.round(h * dpr);
      c.style.width = w + "px"; c.style.height = h + "px";
    }
    const ctx = c.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);
    const pps = E.pps, x0 = sc.scrollLeft, T = total(), tA = x0 / pps, tB = (x0 + w) / pps;
    const X = (t) => t * pps - x0;
    ctx.fillStyle = C.card;
    for (const k of ["seg", "aud", "mus", "sub", "fx"]) ctx.fillRect(0, L[k].y, w, L[k].h);
    const xe = X(T);
    if (xe < w) { ctx.fillStyle = "rgba(0,0,0,0.3)"; ctx.fillRect(Math.max(0, xe), L.ruler.h, w - Math.max(0, xe), h - L.ruler.h); }
    // линейка
    const rs = rulerStep(pps), rh = L.ruler.h;
    ctx.font = "11px system-ui, -apple-system, sans-serif";
    ctx.textBaseline = "top";
    for (let k = Math.max(0, Math.floor(tA / rs.minor)); k * rs.minor <= tB; k++) {
      const tt = k * rs.minor, x = Math.round(X(tt)) + 0.5, major = k % rs.div === 0;
      ctx.fillStyle = major ? C.text2 : C.muted;
      ctx.fillRect(x - 0.5, major ? rh - 9 : rh - 5, 1, major ? 9 : 5);
      if (major) ctx.fillText(fmtTime(tt, rs.step < 1 ? 1 : 0), x + 4, 5);
    }
    ctx.fillStyle = C.line; ctx.fillRect(0, rh - 0.5, w, 1);
    // биты
    const beats = curBeats();
    const tb = E.edit.music.track != null ? E.trackBeats[E.edit.music.track] : null;
    const bar0 = tb && beats.length ? tb.findIndex((b) => Math.abs(b - E.edit.music.start - beats[0]) < 1e-3) : 0;
    for (let i = 0; i < beats.length; i++) {
      const b = beats[i];
      if (b < tA - 0.1 || b > tB + 0.1) continue;
      const x = Math.round(X(b)) + 0.5, strong = (i + Math.max(0, bar0)) % 4 === 0;
      ctx.fillStyle = strong ? "rgba(244,183,64,0.34)" : "rgba(244,183,64,0.14)";
      ctx.fillRect(x - 0.5, rh, 1, h - rh);
      if (strong) { ctx.fillStyle = C.score; ctx.fillRect(x - 1.5, rh - 4, 3, 3); }
    }
    // звук исходника
    const wf = E.waveform, segs = E.edit.segments;
    if (wf.length && segs.length) {
      const yC = L.aud.y + L.aud.h / 2, amp = (L.aud.h / 2 - 4) * (0.25 + 0.75 * clamp(+E.edit.orig_volume || 0, 0, 1));
      ctx.fillStyle = C.plan; ctx.globalAlpha = 0.75;
      const per = 1 / pps, xEnd = Math.min(w, X(T));
      for (let px = Math.max(0, Math.floor(X(0))); px < xEnd; px++) {
        const l = locate(segs, (px + x0) / pps, "start");
        const i0 = Math.floor((l.src - E.proxyStart) / PEAK_STEP), i1 = Math.max(i0, Math.floor((l.src + per - E.proxyStart) / PEAK_STEP));
        let p = 0;
        for (let i = Math.max(0, i0); i <= i1 && i < wf.length; i++) if (wf[i] > p) p = wf[i];
        const hh = Math.max(0.5, p * amp);
        ctx.fillRect(px, yC - hh, 1, hh * 2);
      }
      ctx.globalAlpha = 1;
    }
    // музыка
    const m = E.edit.music, tr = m.track != null ? E.tracks[m.track] : null;
    if (tr) {
      const yC = L.mus.y + L.mus.h / 2, amp = (L.mus.h / 2 - 5) * (0.3 + 0.7 * clamp(+m.volume || 0, 0, 1));
      const len = Math.min(T, trackDur(tr) - m.start), pk = E.peaks[tr.id];
      ctx.fillStyle = C.pub; ctx.globalAlpha = 0.55;
      if (pk && typeof pk !== "string") {
        const per = 1 / pps, xEnd = Math.min(w, X(len));
        for (let px = Math.max(0, Math.floor(X(0))); px < xEnd; px++) {
          const tt = (px + x0) / pps + m.start;
          const i0 = Math.floor(tt / PEAK_STEP), i1 = Math.max(i0, Math.floor((tt + per) / PEAK_STEP));
          let p = 0;
          for (let i = Math.max(0, i0); i <= i1 && i < pk.length; i++) if (pk[i] > p) p = pk[i];
          const hh = Math.max(0.5, p * amp);
          ctx.fillRect(px, yC - hh, 1, hh * 2);
        }
      } else {
        for (let i = 0; i < beats.length; i++) {
          const b = beats[i]; if (b > len || b < tA - 0.1 || b > tB + 0.1) continue;
          const strong = (i + Math.max(0, bar0)) % 4 === 0, hh = amp * (strong ? 0.9 : 0.5);
          ctx.fillRect(Math.round(X(b)) - 1, yC - hh, 3, hh * 2);
        }
      }
      ctx.globalAlpha = 1;
    }
  }

  // ---------------------------------------------------------------- мышь на таймлайне
  function timeAt(clientX) { const r = E.el.content.getBoundingClientRect(); return (clientX - r.left) / E.pps; }
  function edgeMode(blk, clientX) {
    const r = blk.getBoundingClientRect(), ex = Math.min(8, r.width / 3);
    if (clientX - r.left <= ex) return "t0";
    if (r.right - clientX <= ex) return "t1";
    return "move";
  }
  function hoverCursor(e) {
    if (E.drag || !E.ready) return;
    const blk = e.target.closest(".ke-blk");
    let cur = "";
    if (blk) {
      const k = blk.dataset.kind, m = k === "mus" ? "move" : edgeMode(blk, e.clientX);
      if (k === "addmus") cur = "pointer";
      else if (m !== "move" && k !== "mus") cur = "ew-resize";
      else if (k === "sub" || k === "fx" || k === "mus") cur = "grab";
    }
    E.el.rows.style.cursor = cur;
  }
  function onRowsDown(e) {
    if (e.button !== 0 || !E.ready || E.busy || E.modal) return;
    if (E.inline) E.inline.commit();
    const blk = e.target.closest(".ke-blk");
    if (!blk) {
      if (!e.target.closest('[data-row="ruler"]')) select(null);
      startScrub(e);
      return;
    }
    e.preventDefault();
    const kind = blk.dataset.kind, id = blk.dataset.id;
    if (kind === "addmus") { select({ kind: "mus", id: "music" }); return; }
    select({ kind, id });
    let mode = kind === "mus" ? "move" : edgeMode(blk, e.clientX);
    if (kind === "seg" && mode === "move") mode = "none";
    const snap0 = jsonOf();
    E.hist.end(snap0); E.hist.begin(snap0);
    const orig = E.edit;   // во время перетаскивания orig не меняется: каждый шаг строит новый объект от него
    const d = { kind, id, mode, x0: e.clientX, orig, moved: false, targets: [] };
    if (mode !== "none") {
      if (kind === "seg") {
        const i = orig.segments.findIndex((s) => s.id === id), st = segStarts(orig.segments);
        d.targets = curBeats().concat([E.t], st.slice(0, i + 1));
      } else if (kind === "mus") {
        d.targets = segStarts(orig.segments).slice(1).concat(orig.fx.map((f) => f.t0), [E.t]);
      } else d.targets = snapTargets(orig, curBeats(), id, [E.t]);
    }
    E.drag = { move: (ev) => dragMove(d, ev), up: () => dragUp(d) };
    E.el.rows.style.cursor = mode === "move" ? "grabbing" : mode === "none" ? "" : "ew-resize";
  }
  function dragMove(d, ev) {
    const dx = ev.clientX - d.x0;
    if (!d.moved && Math.abs(dx) < 3) return;
    if (d.mode === "none") return;
    d.moved = true;
    const o = d.orig, T = totalDur(o.segments), dt = dx / E.pps, thr = 8 / E.pps, sn = E.snap && !ev.altKey;
    let hit = null, ed = o;
    if (d.kind === "sub" || d.kind === "fx") {
      const key = d.kind === "sub" ? "subs" : "fx", b = o[key].find((x) => x.id === d.id);
      if (!b) return;
      const bounds = d.kind === "sub" ? neighborBounds(o.subs, b.id, T) : [0, T];
      let r;
      if (d.mode === "move") {
        let t0 = b.t0 + dt, t1 = b.t1 + dt;
        if (sn) { const s = snapMove(t0, t1, d.targets, thr); t0 = s.t0; t1 = s.t1; hit = s.hit; }
        r = moveBlock(b, t0 - b.t0, bounds);
      } else {
        let t = (d.mode === "t0" ? b.t0 : b.t1) + dt;
        if (sn) { const s = snapValue(t, d.targets, thr); t = s.t; hit = s.hit; }
        r = trimBlock(b, d.mode, t, bounds);
      }
      if (hit != null && Math.abs(r.t0 - hit) > 1e-3 && Math.abs(r.t1 - hit) > 1e-3) hit = null;
      ed = Object.assign({}, o, { [key]: o[key].map((x) => (x.id === b.id ? Object.assign({}, x, r, { manual: true }) : x)) });
    } else if (d.kind === "seg") {
      const i = o.segments.findIndex((s) => s.id === d.id), s = o.segments[i];
      if (!s) return;
      const st = segStarts(o.segments)[i];
      if (d.mode === "t1") {
        let end = st + segDur(s) + dt;
        if (sn) { const r = snapValue(end, d.targets, thr); end = r.t; hit = r.hit; }
        ed = trimSegment(o, s.id, "out", s.out + (end - st - segDur(s)), segLimits());
        const ns = ed.segments[i];
        if (hit != null && Math.abs(st + segDur(ns) - hit) > 1e-3) hit = null;
      } else ed = trimSegment(o, s.id, "in", s.in + dt, segLimits());
    } else if (d.kind === "mus") {
      const m = o.music, tr = E.tracks[m.track];
      if (!tr) return;
      let start = m.start - dt;
      if (sn) { const r = snapMusic(start, E.trackBeats[m.track], d.targets, thr, T); start = r.start; hit = r.hit; }
      const maxS = Math.max(0, trackDur(tr) - 1), cl = clamp(start, 0, maxS);
      if (cl !== start) hit = null;
      ed = Object.assign({}, o, { music: Object.assign({}, m, { start: r4(cl) }) });
    }
    E.edit = ed;
    showSnap(hit);
    renderTimeline();
    renderPreview();
    syncInspector();
    if (!E.playing) seekMedia(false);
    updateChrome();
  }
  function dragUp(d) {
    showSnap(null);
    E.el.rows.style.cursor = "";
    if (d.moved) { E.hist.end(jsonOf()); changed(); return; }
    E.hist.cancel();
    if (d.kind === "sub" || d.kind === "fx") {
      const b = selObj();
      if (b && (E.t < b.t0 || E.t >= b.t1)) { pause(); seek(b.t0 + 0.001); }
    }
  }
  function endDrag(e) { if (!E.drag) return; const d = E.drag; E.drag = null; d.up(e); }
  function startScrub(e) {
    e.preventDefault();
    const was = E.playing;
    if (was) pause();
    seek(timeAt(e.clientX));
    E.drag = { move: (ev) => seek(timeAt(ev.clientX)), up: () => { if (was) play(); } };
  }
  function startTlResize(e) {
    e.preventDefault();
    const y0 = e.clientY, h0 = E.el.tl.getBoundingClientRect().height;
    E.drag = {
      move: (ev) => { E.root.style.setProperty("--ke-tl-h", clamp(h0 - (ev.clientY - y0), 200, G.innerHeight * 0.7) + "px"); },
      up: () => { layoutFrame(); renderTimeline(); },
    };
  }

  // ---------------------------------------------------------------- инлайн-текст
  function inlineEdit(subId, anchor) {
    if (!E.ready || E.busy) return;
    if (E.inline) E.inline.commit();
    const sub = E.edit.subs.find((s) => s.id === subId);
    if (!sub || !anchor) return;
    pause();
    if (!E.sel || E.sel.id !== subId) select({ kind: "sub", id: subId });
    const r = anchor.getBoundingClientRect(), rr = E.root.getBoundingClientRect();
    const inp = document.createElement("input");
    inp.type = "text"; inp.className = "ke-inline"; inp.value = sub.text;
    inp.setAttribute("aria-label", "Текст субтитра");
    const w = clamp(Math.max(r.width, 260), 200, rr.width - 24);
    inp.style.width = w + "px";
    inp.style.left = clamp(r.left + r.width / 2 - w / 2 - rr.left, 12, rr.width - w - 12) + "px";
    inp.style.top = clamp(r.top + r.height / 2 - 18 - rr.top, 8, rr.height - 48) + "px";
    let done = false;
    const finish = (keep) => {
      if (done) return; done = true;
      const v = inp.value.replace(/\s+/g, " ").trim();
      inp.remove(); E.inline = null;
      if (keep && v && v !== sub.text) {
        mutate((e) => {
          const s = e.subs.find((x) => x.id === subId);
          if (s) { s.text = v; const n = words(v).length; s.accent = (s.accent || []).filter((i) => i < n); s.manual = true; }
        });
      }
      if (E.root) E.root.focus({ preventScroll: true });
    };
    inp.addEventListener("keydown", (ev) => {
      if (ev.key === "Enter") { ev.preventDefault(); finish(true); }
      else if (ev.key === "Escape") { ev.preventDefault(); ev.stopPropagation(); finish(false); }
    });
    inp.addEventListener("blur", () => finish(true));
    E.inline = { commit: () => finish(true), cancel: () => finish(false) };
    E.root.appendChild(inp);
    inp.focus(); inp.select();
  }

  // ---------------------------------------------------------------- инспектор
  let fid = 0;
  function rng(label, path, min, max, step, fmt) {
    const id = "kef" + ++fid;
    return `<div class="ke-f ke-rng"><label for="${id}">${label}</label><output data-out="${path}" data-fmt="${fmt}"></output>
      <input id="${id}" type="range" min="${min}" max="${max}" step="${step}" data-path="${path}"></div>`;
  }
  function num(label, path, min, max, step) {
    const id = "kef" + ++fid;
    return `<div class="ke-f ke-num"><label for="${id}">${label}</label><input id="${id}" type="number" min="${min}" max="${max}" step="${step}" data-path="${path}" inputmode="decimal"></div>`;
  }
  function tog(label, path, note) {
    return `<div class="ke-f ke-tg"><div><span>${label}</span>${note ? `<small>${note}</small>` : ""}</div><button type="button" class="switch" role="switch" aria-checked="false" aria-label="${esc(label)}" data-act="toggle" data-path="${path}"></button></div>`;
  }
  const head = (title, b) => `<div class="ke-ih"><h2>${title}</h2>${b ? (b.manual ? `<span class="ke-badge man"><i class="ti ti-pencil"></i>Изменено вручную</span>` : `<span class="ke-badge">Авто</span>`) : ""}</div>`;
  function focusKey(n) {
    if (!n || !E.el.insp || !E.el.insp.contains(n)) return null;
    if (n.dataset.path) return "p:" + n.dataset.path;
    if (n.dataset.act) return "a:" + n.dataset.act + ":" + (n.dataset.id || n.dataset.i || n.dataset.style || n.dataset.type || "");
    if (n.dataset.ref) return "r:" + n.dataset.ref;
    return null;
  }
  function restoreFocus(k) {
    if (!k) return;
    const cand = E.el.insp.querySelectorAll("[data-path],[data-act],[data-ref]");
    for (const n of cand) if (focusKey(n) === k) { n.focus({ preventScroll: true }); return; }
  }
  function renderInspector() {
    if (!E.ready || !E.el.insp) return;
    const box = E.el.insp, fk = focusKey(document.activeElement), sc = box.scrollTop;
    const s = E.sel, b = selObj();
    let html;
    if (s && s.kind === "sub" && b) html = inspSub(b);
    else if (s && s.kind === "fx" && b) html = inspFx(b);
    else if (s && s.kind === "mus") html = inspMusic();
    else if (s && s.kind === "seg" && b) html = inspSeg(b) + inspVideo(true);
    else html = inspVideo(false);
    box.innerHTML = html;
    syncInspector();
    if (s && s.kind === "mus") { renderTrackList(); if (!E.mres) musicSearch(); }
    box.scrollTop = sc;
    restoreFocus(fk);
  }
  function inspSub(b) {
    const ids = Object.keys(E.styles);
    const styles = ids.map((id) => {
      const st = E.styles[id], L = (st.lines && st.lines[0]) || {};
      const glow = col(L.glow, null);
      const css = `font-family:${fam(L.css_family)};font-weight:${+L.weight || 800};color:${col(L.fill, "#fff")};letter-spacing:${+L.tracking || 0}em${glow ? `;text-shadow:0 0 6px ${glow}` : ""}${col(L.stroke, null) ? `;-webkit-text-stroke:1.5px ${col(L.stroke, "#000")};paint-order:stroke fill` : ""}`;
      const tags = [st.lines && st.lines.length > 1 ? "две строки" : "", st.karaoke ? "караоке" : ""].filter(Boolean).join(" · ");
      return `<button type="button" class="ke-style" data-act="style" data-style="${esc(id)}" aria-pressed="${b.style === id}">
        <span class="ke-style-s" style="${css}">${esc(applyCase(st.name || id, L.case))}</span><small>${tags || "одна строка"}</small></button>`;
    }).join("");
    return `${head("Субтитр", b)}
      <section class="ke-sec"><h3><label for="keSubText">Текст</label></h3>
        <input type="text" id="keSubText" class="ke-text" data-path="sel.text" autocomplete="off" spellcheck="true">
        <p class="ke-note">Двойной щелчок по субтитру в превью или на таймлайне тоже открывает правку.</p></section>
      <section class="ke-sec"><h3>Стиль</h3><div class="ke-styles">${styles || `<p class="ke-note">Стили не пришли от программы.</p>`}</div></section>
      <section class="ke-sec"><h3>Выделить слова</h3><div class="ke-words" data-ref="words">${wordChips(b)}</div>
        <p class="ke-note">Выделенные слова получают акцентный цвет стиля.</p></section>
      <section class="ke-sec"><h3>Время</h3><div class="ke-grid2">${num("Начало, с", "sel.t0", 0, total(), 0.05)}${num("Конец, с", "sel.t1", 0, total(), 0.05)}</div>
        <p class="ke-note">Длина: <output data-out="sel.dur" data-fmt="sec"></output></p></section>
      <div class="ke-btns"><button type="button" class="ke-tb" data-act="split"><i class="ti ti-scissors"></i>Разрезать по курсору</button>
        <button type="button" class="ke-tb ke-danger" data-act="del"><i class="ti ti-trash"></i>Удалить субтитр</button></div>`;
  }
  function wordChips(b) {
    const st = styleOf(b.style), L = (st.lines && st.lines[0]) || {}, acc = new Set(b.accent || []);
    const w = words(b.text);
    if (!w.length) return `<p class="ke-note">Сначала впиши текст.</p>`;
    return w.map((x, i) => `<button type="button" class="ke-word" data-act="acc" data-i="${i}" aria-pressed="${acc.has(i)}">${esc(applyCase(x, L.case))}</button>`).join("");
  }
  const sfxById = (id) => (E.sfx || []).find((x) => x.id === id) || null;
  const sfxAudio = {};
  function previewSfx(snd, vol) {
    if (!snd || !snd.url) return;
    try {
      const a = sfxAudio[snd.id] || (sfxAudio[snd.id] = new Audio(snd.url));
      a.pause(); a.currentTime = 0; a.volume = clamp(vol == null ? 0.8 : vol, 0, 1);
      a.play().catch(() => {});
      clearTimeout(a._stop); a._stop = setTimeout(() => { try { a.pause(); } catch (_) { /* ignore */ } }, Math.max(150, snd.len * 1000));
    } catch (_) { /* ignore */ }
  }
  function sfxTick() {
    if (!E.playing) { E.sfxT = E.t; return; }
    if (E.sfxT == null || E.t < E.sfxT - 0.05 || E.t - E.sfxT > 0.6) { E.sfxT = E.t; return; }   // перемотка — не играем пропущенное
    for (const f of E.edit.fx) {
      if (f.type === "sfx" && f.t0 > E.sfxT && f.t0 <= E.t) previewSfx(sfxById(f.sound), f.amount);
    }
    E.sfxT = E.t;
  }
  function inspSfx(b) {
    const cur = sfxById(b.sound);
    const list = (E.sfx || []).map((x) => `<div class="ke-trk${x.id === b.sound ? " cur" : ""}">
        <button type="button" class="ke-ib" data-act="sfxprev" data-id="${esc(x.id)}" aria-label="Послушать «${esc(x.name)}»"><i class="ti ti-player-play"></i></button>
        <div class="ke-trk-t"><b>${esc(x.name)}</b><small>${x.len.toFixed(1)} с</small></div>
        ${x.id === b.sound ? `<span class="ke-badge man"><i class="ti ti-check"></i>Стоит</span>` : `<button type="button" class="ke-tb ke-sm" data-act="sfxpick" data-id="${esc(x.id)}">Поставить</button>`}</div>`).join("");
    return `${head("Звук", b)}
      ${b.why ? `<p class="ke-note ke-lead">Поставлен автоматически на слово «${esc(b.why)}».</p>` : ""}
      <section class="ke-sec">${rng("Громкость", "sel.amount", 0, 1, 0.01, "pct")}</section>
      <section class="ke-sec"><h3>Время</h3><div class="ke-grid2">${num("Начало, с", "sel.t0", 0, total(), 0.05)}${num("Конец, с", "sel.t1", 0, total(), 0.05)}</div></section>
      <section class="ke-sec"><h3>Заменить звук${cur ? ` (сейчас: ${esc(cur.name)})` : ""}</h3><div class="ke-tlist">${list || `<p class="ke-note">Звуков нет: добавь их на вкладке «Звуки».</p>`}</div></section>
      <div class="ke-btns"><button type="button" class="ke-tb ke-danger" data-act="del"><i class="ti ti-trash"></i>Удалить звук</button></div>`;
  }
  function inspFx(b) {
    if (b.type === "sfx") return inspSfx(b);
    return `${head("Эффект", b)}
      <section class="ke-sec"><h3>Тип</h3><div class="ke-seg4">${["zoom", "shake", "flash", "glow"].map((k) =>
        `<button type="button" data-act="fxtype" data-type="${k}" aria-pressed="${b.type === k}"><i class="ti ${FX_ICON[k]} ke-c-${k}"></i>${FX_NAME[k]}</button>`).join("")}</div></section>
      <section class="ke-sec">${rng("Сила", "sel.amount", 0, 1, 0.01, "pct")}</section>
      <section class="ke-sec"><h3>Время</h3><div class="ke-grid2">${num("Начало, с", "sel.t0", 0, total(), 0.05)}${num("Конец, с", "sel.t1", 0, total(), 0.05)}</div>
        <p class="ke-note">Длина: <output data-out="sel.dur" data-fmt="sec"></output></p></section>
      <div class="ke-btns"><button type="button" class="ke-tb" data-act="split"><i class="ti ti-scissors"></i>Разрезать по курсору</button>
        <button type="button" class="ke-tb ke-danger" data-act="del"><i class="ti ti-trash"></i>Удалить эффект</button></div>`;
  }
  function inspSeg(b) {
    const i = E.edit.segments.findIndex((s) => s.id === b.id), n = E.edit.segments.length, lim = segLimits();
    return `${head(`Фрагмент ${i + 1} из ${n}`)}
      <section class="ke-sec"><h3>Кусок исходника</h3><div class="ke-grid2">${num("Начало, с", "sel.in", lim.min.toFixed(2), lim.max.toFixed(2), 0.05)}${num("Конец, с", "sel.out", lim.min.toFixed(2), lim.max.toFixed(2), 0.05)}</div>
        <p class="ke-note">Длина: <output data-out="sel.dur" data-fmt="sec"></output>. Края можно тянуть мышью на таймлайне, субтитры и эффекты сдвинутся следом.</p></section>
      <div class="ke-btns"><button type="button" class="ke-tb" data-act="split"><i class="ti ti-scissors"></i>Разрезать по курсору</button>
        <button type="button" class="ke-tb ke-danger" data-act="del" ${n < 2 ? "disabled" : ""}><i class="ti ti-trash"></i>Удалить фрагмент</button></div>`;
  }
  function inspVideo(sub) {
    return `${sub ? `<div class="ke-ih ke-ih2"><h2>Весь клип</h2></div>` : head("Весь клип")}
      ${sub ? "" : `<p class="ke-note ke-lead">Выбери блок на таймлайне, чтобы изменить субтитр, эффект или музыку.</p>`}
      ${E.edit.hook ? `<section class="ke-sec"><h3>Надпись сверху</h3>
        <div class="ke-f"><input type="text" maxlength="48" data-path="edit.hook.text" placeholder="Например: Братишкин проверяет баги" aria-label="Надпись сверху"></div>
        <p class="ke-note">2–6 слов о том, что происходит в клипе: зритель решает за секунду, смотреть или листать. Пусто — без надписи. Видно после сохранения.</p></section>` : ""}
      <section class="ke-sec"><h3>Звук</h3>${rng("Громкость исходника", "edit.orig_volume", 0, 1, 0.01, "pct")}</section>
      <section class="ke-sec"><h3>Кадр</h3>${tog("Отразить по горизонтали", "edit.mirror", "Ещё одно отличие от исходника")}
        ${rng("Приближение", "edit.zoom_base", 1, 1.15, 0.005, "x")}${rng("Скорость", "edit.speed", 1, 1.08, 0.005, "x")}
        <p class="ke-note">Длина ролика с учётом скорости: <output data-out="calc.outlen" data-fmt="time"></output></p></section>
      <section class="ke-sec"><h3>Цвет</h3>
        ${rng("Насыщенность", "edit.look.saturation", 0, 2, 0.01, "raw")}${rng("Резкость", "edit.look.sharpen", 0, 1.6, 0.05, "raw")}
        ${rng("Зерно", "edit.look.grain", 0, 12, 1, "raw")}${rng("Свечение", "edit.look.bloom", 0, 0.8, 0.01, "pct")}
        ${rng("Виньетка", "edit.look.vignette", 0, 1, 0.01, "pct")}
        <p class="ke-note">Превью цвета приблизительное, точный вид будет после сохранения.</p></section>`;
  }
  function inspMusic() {
    const m = E.edit.music, tr = m.track != null ? E.tracks[m.track] : null;
    const opt = (list, v) => list.map(([k, n]) => `<option value="${k}"${k === v ? " selected" : ""}>${n}</option>`).join("");
    const cur = tr
      ? `<div class="ke-curtrack"><i class="ti ti-music"></i><div><b>${esc(tr.title || "Трек")}</b><small>${esc(trackMeta(tr))}</small></div>
          <button type="button" class="ke-ib" data-act="mrm" aria-label="Убрать музыку" title="Убрать музыку"><i class="ti ti-music-off"></i></button></div>`
      : `<p class="ke-note ke-lead">Музыки нет. Подбери трек ниже.</p>`;
    return `${head("Музыка")}${cur}
      ${tr ? `<section class="ke-sec"><h3>Громкость</h3>${rng("Громкость музыки", "edit.music.volume", 0, 1, 0.01, "pct")}
        ${rng("Тише под речью", "edit.music.duck", 0, 1, 0.01, "pct")}
        ${rng("Плавное начало", "edit.music.fade_in", 0, 5, 0.1, "sec")}${rng("Плавный конец", "edit.music.fade_out", 0, 5, 0.1, "sec")}</section>
        <section class="ke-sec"><h3>Откуда играет трек</h3>${num("Начало трека, с", "edit.music.start", 0, Math.max(0, trackDur(tr) - 1).toFixed(2), 0.05)}
        <p class="ke-note">Или перетащи зелёный блок на таймлайне — доли прилипают к склейкам.</p></section>` : ""}
      <section class="ke-sec"><h3>Подобрать трек</h3>
        <button type="button" class="ke-tb ke-wide" data-act="mauto"><i class="ti ti-wand"></i>Подобрать автоматически</button>
        <div class="ke-search"><i class="ti ti-search" aria-hidden="true"></i><input type="search" data-ref="mq" placeholder="Название, исполнитель, настроение" aria-label="Поиск музыки" value="${esc(E.mq.q)}"></div>
        <div class="ke-grid2"><select data-ref="mcat" aria-label="Тип контента">${opt(CATS, E.mq.category)}</select><select data-ref="mplat" aria-label="Площадка">${opt(PLATS, E.mq.platform)}</select></div>
        <div class="ke-tracks" data-ref="mlist" aria-live="polite"></div></section>`;
  }
  function trackMeta(tr) {
    return [tr.artist, tr.bpm ? Math.round(tr.bpm) + " BPM" : "", tr.genre, tr.duration ? fmtTime(tr.duration, 0) : ""].filter(Boolean).join(" · ");
  }
  function getPath(path) {
    const ed = E.edit;
    if (path === "calc.outlen") return total() / (ed.speed || 1);
    const parts = path.split(".");
    if (parts[0] === "sel") {
      const b = selObj(); if (!b) return null;
      if (parts[1] === "dur") return E.sel.kind === "seg" ? segDur(b) : b.t1 - b.t0;
      return b[parts[1]];
    }
    let o = ed;
    for (const k of parts.slice(1)) { if (o == null) return null; o = o[k]; }
    return o;
  }
  function setPath(path, raw) {
    const ed = E.edit, parts = path.split("."), T = total();
    if (parts[0] === "sel") {
      const b = selObj(), key = parts[1];
      if (!b) return;
      if (E.sel.kind === "seg") { const v = parseFloat(raw); if (isFinite(v)) E.edit = trimSegment(ed, b.id, key === "in" ? "in" : "out", v, segLimits()); return; }
      if (key === "text") { b.text = String(raw); const n = words(b.text).length; b.accent = (b.accent || []).filter((i) => i < n); }
      else if (key === "t0" || key === "t1" || key === "amount") {
        const v = parseFloat(raw); if (!isFinite(v)) return;
        if (key === "t0") b.t0 = r4(clamp(v, 0, b.t1 - MIN_BLOCK));
        else if (key === "t1") b.t1 = r4(clamp(v, b.t0 + MIN_BLOCK, T));
        else b.amount = clamp(v, 0, 1);
      } else b[key] = raw;
      b.manual = true;
      return;
    }
    let o = ed;
    for (const k of parts.slice(1, -1)) o = o[k];
    const key = parts[parts.length - 1];
    if (typeof o[key] === "boolean") o[key] = raw === true || raw === "true";
    else if (typeof o[key] === "number" || (o[key] == null && key !== "id" && key !== "track")) {
      let v = parseFloat(raw); if (!isFinite(v)) return;
      if (path === "edit.music.start") { const tr = E.tracks[ed.music.track]; v = clamp(v, 0, Math.max(0, trackDur(tr) - 1)); }
      o[key] = v;
    } else o[key] = raw;
  }
  function fmtOut(v, f) {
    if (v == null || !isFinite(v)) return "—";
    if (f === "pct") return Math.round(v * 100) + "%";
    if (f === "sec") return (+v).toFixed(v >= 10 ? 1 : 2).replace(".", ",") + " с";
    if (f === "x") return "×" + (+v).toFixed(3).replace(/0+$/, "").replace(/\.$/, "").replace(".", ",");
    if (f === "time") return fmtTime(v, 1);
    return (+v).toFixed(2).replace(".", ",");
  }
  function syncInspector() {
    if (!E.root || !E.ready) return;
    const act = document.activeElement;
    E.root.querySelectorAll("[data-path]").forEach((n) => {
      const v = getPath(n.dataset.path);
      if (n.classList.contains("switch")) { n.classList.toggle("on", !!v); n.setAttribute("aria-checked", String(!!v)); return; }
      if (n === act && n.type !== "range") return;
      if (n.type === "number") n.value = v == null ? "" : String(r4(+v));
      else n.value = v == null ? "" : String(v);
    });
    E.root.querySelectorAll("[data-out]").forEach((n) => { n.textContent = fmtOut(getPath(n.dataset.out), n.dataset.fmt); });
  }
  function onInput(e) {
    const n = e.target;
    if (!E.ready) return;
    if (n.dataset.ref === "mq") { E.mq.q = n.value; clearTimeout(E.mqT); E.mqT = setTimeout(musicSearch, 260); return; }
    if (!n.dataset.path || n.type === "number" || n.tagName === "SELECT") return;
    if (E.busy) return;
    E.hist.begin(jsonOf());
    setPath(n.dataset.path, n.value);
    if (n.dataset.path === "edit.hook.text") { E.edit.hook.manual = true; E.edit.hook.accent_words = 0; }
    if (n.dataset.path === "sel.text") { const b = selObj(), box = E.el.insp.querySelector('[data-ref="words"]'); if (b && box) box.innerHTML = wordChips(b); }
    changed({ insp: true });
  }
  function onChange(e) {
    const n = e.target;
    if (!E.ready) return;
    if (n.dataset.ref === "mcat") { E.mq.category = n.value; musicSearch(); return; }
    if (n.dataset.ref === "mplat") { E.mq.platform = n.value; musicSearch(); return; }
    if (!n.dataset.path || E.busy) return;
    if (n.type === "number" || n.tagName === "SELECT") {
      E.hist.begin(jsonOf());
      setPath(n.dataset.path, n.value);
      E.hist.end(jsonOf());
      changed({ insp: true });
      if (n.type === "number") n.value = String(r4(+getPath(n.dataset.path)));
      return;
    }
    E.hist.end(jsonOf());
    updateChrome();
  }

  // ---------------------------------------------------------------- музыка
  async function musicSearch() {
    const req = ++E.mreq, list = E.el.insp && E.el.insp.querySelector('[data-ref="mlist"]');
    if (list && !E.mres) list.innerHTML = `<p class="ke-note">Ищу треки…</p>`;
    const r = await call("music_list", { q: E.mq.q, category: E.mq.category, platform: E.mq.platform });
    if (req !== E.mreq || !E.open) return;
    E.mres = r && !r.error ? r.items || [] : [];
    if (r && r.error) toast(r.error);
    renderTrackList();
  }
  function renderTrackList() {
    const list = E.el.insp && E.el.insp.querySelector('[data-ref="mlist"]');
    if (!list || !E.mres) return;
    const cur = E.edit.music.track;
    if (!E.mres.length) { list.innerHTML = `<p class="ke-note">Ничего не нашлось. Попробуй другое слово или «Любая площадка».</p>`; return; }
    list.innerHTML = E.mres.map((tr) => {
      const playing = E.prev && E.prev.id === tr.id;
      const isCur = tr.id === cur;
      return `<div class="ke-trk${isCur ? " cur" : ""}">
        <button type="button" class="ke-ib" data-act="mprev" data-id="${esc(tr.id)}" aria-label="${playing ? "Остановить" : "Послушать"} «${esc(tr.title)}»"><i class="ti ${playing ? "ti-player-stop" : "ti-player-play"}"></i></button>
        <div class="ke-trk-t"><b>${esc(tr.title)}</b><small>${esc(trackMeta(tr))}${tr.mood ? " · " + esc(tr.mood) : ""}</small></div>
        ${isCur ? `<span class="ke-badge man"><i class="ti ti-check"></i>Выбран</span>` : `<button type="button" class="ke-tb ke-sm" data-act="mpick" data-id="${esc(tr.id)}">Выбрать</button>`}</div>`;
    }).join("");
  }
  function pickTrack(tr) {
    if (!tr) return;
    stopPreview();
    cacheTrack(tr);
    mutate((e) => { e.music.track = tr.id; e.music.start = 0; });
    renderTrackList();
    toast(`Музыка: ${tr.title || "трек"}`);
  }
  async function autoPick() {
    const r = await call("music_pick", E.edit.category || E.mq.category || "", E.mq.platform || "", E.edit.preset || "");
    if (!r || r.error || r.id == null) { toast((r && r.error) || "Не получилось подобрать трек"); return; }
    pickTrack(r);
  }
  function previewTrack(id) {
    const tr = (E.mres || []).find((x) => String(x.id) === String(id)) || E.tracks[id];
    if (!tr) return;
    if (E.prev && String(E.prev.id) === String(id)) { stopPreview(); renderTrackList(); return; }
    stopPreview();
    pause();
    const a = new Audio(tr.url);
    a.volume = 0.8;
    a.addEventListener("ended", () => { stopPreview(); renderTrackList(); });
    a.play().catch(() => { toast("Не получилось включить трек"); stopPreview(); renderTrackList(); });
    E.prev = { id: tr.id, a };
    renderTrackList();
  }
  function stopPreview() { if (E.prev) { try { E.prev.a.pause(); } catch (_) { /* ignore */ } E.prev = null; } }
  function syncMusicSrc() {
    const a = E.el.music; if (!a || !E.edit) return;
    const tr = E.edit.music.track != null ? E.tracks[E.edit.music.track] : null, url = (tr && tr.url) || "";
    if (a.dataset.url !== url) {
      a.dataset.url = url; a.pause();
      if (url) { a.src = url; a.load(); } else a.removeAttribute("src");
    }
    if (tr) loadPeaks(tr);
    const sp = E.edit.speed || 1;
    try { a.playbackRate = sp; E.el.video.playbackRate = sp; } catch (_) { /* ignore */ }
  }
  function loadPeaks(tr) {
    if (!tr || !tr.url || E.peaks[tr.id]) return;
    const AC = G.AudioContext || G.webkitAudioContext;
    if (!AC || !G.fetch) { E.peaks[tr.id] = "fail"; return; }
    E.peaks[tr.id] = "loading";
    fetch(tr.url).then((r) => { if (!r.ok) throw new Error(String(r.status)); return r.arrayBuffer(); })
      .then((buf) => new Promise((ok, no) => { E.ac = E.ac || new AC(); E.ac.decodeAudioData(buf, ok, no); }))
      .then((ab) => { E.peaks[tr.id] = computePeaks(ab.getChannelData(0), ab.sampleRate, PEAK_STEP); if (E.ready) drawBg(); })
      .catch(() => { E.peaks[tr.id] = "fail"; });
  }

  // ---------------------------------------------------------------- пресеты, сохранение
  function renderPresetPop() {
    const cur = E.edit.preset, n = countManual(E.edit);
    E.el.presetPop.innerHTML = `<div class="ke-pop-h">Пересобрать монтаж с другим пресетом</div>
      ${E.presets.map((p) => `<button type="button" class="ke-pop-item ke-pi" data-act="preset" data-id="${esc(p.id)}" aria-pressed="${p.id === cur}">
        <b>${esc(p.name || p.id)}${p.id === cur ? ` <span class="ke-badge">Сейчас</span>` : ""}</b>${p.desc ? `<small>${esc(p.desc)}</small>` : ""}</button>`).join("") || `<p class="ke-note">Пресеты не пришли от программы.</p>`}
      <label class="ke-pop-f"><input type="checkbox" data-ref="keep" ${E.keepManual ? "checked" : ""}> Оставить мои ручные правки${n ? ` (${n})` : ""}</label>`;
    const cb = E.el.presetPop.querySelector('[data-ref="keep"]');
    cb.addEventListener("change", () => { E.keepManual = cb.checked; });
  }
  async function applyPreset(id) {
    closePops();
    if (!E.ready || E.busy) return;
    const p = E.presets.find((x) => x.id === id) || { id, name: id };
    const keep = E.keepManual, n = countManual(E.edit);
    pause();
    setBusy(true, "Пересобираю монтаж", `Пресет «${p.name}»`);
    const r = await call("edit_preset", E.file, id, keep, keep ? E.edit : null);
    setBusy(false);
    if (!E.open) return;
    if (!r || r.error || !r.edit) { toast((r && r.error) || "Пресет не применился"); return; }
    const warns = (r.warnings || []).slice();
    if (!keep && n) warns.unshift(`Ручные правки пропадут: ${n}.`);
    if (warns.length) {
      const k = await ask({ title: `Применить пресет «${p.name}»?`, list: warns,
        buttons: [{ k: "ok", label: "Применить пресет", primary: true }, { k: "cancel", label: "Оставить как было" }] });
      if (k !== "ok") return;
    }
    if (r.music) cacheTrack(r.music, r.beats, (r.edit.music && r.edit.music.start) || 0);
    else if (Array.isArray(r.beats)) E.staticBeats = r.beats.slice();
    const cur = E.edit;
    mutate(() => { const next = normalize(r.edit, Object.keys(E.styles)); return keep ? mergeManual(next, cur) : next; });
    toast(`Пресет «${p.name}» применён. Отменить — ${MOD}Z`);
  }
  function setBusy(on, title, msg) {
    E.busy = on;
    if (!E.el.busy) return;
    E.el.busy.classList.toggle("hidden", !on);
    if (on) { E.el.busyT.textContent = title || "Секунду"; E.el.busyM.textContent = msg || ""; setBusyFrac(null); }
    updateChrome();
  }
  function setBusyFrac(f) {
    const bar = E.el.busyBar; if (!bar) return;
    if (f == null || !isFinite(f)) { bar.parentNode.classList.add("ind"); bar.style.width = ""; }
    else { bar.parentNode.classList.remove("ind"); bar.style.width = Math.round(clamp(f, 0, 1) * 100) + "%"; }
  }
  async function save() {
    if (!E.ready || E.busy) return false;
    if (E.inline) E.inline.commit();
    E.hist.end(jsonOf());
    pause();
    stopPreview();
    setBusy(true, "Собираю клип", "Обычно это занимает от 10 секунд до минуты");
    const payload = clone(E.edit);
    const r = await call("edit_save", E.file, payload);
    setBusy(false);
    if (!E.open) return false;
    if (!r || r.error) {
      await ask({ title: "Клип не сохранился", text: (r && r.error) || "Неизвестная ошибка", buttons: [{ k: "ok", label: "Понятно", primary: true }] });
      return false;
    }
    E.savedJson = JSON.stringify(payload);
    if (r.clip) { E.clip = Object.assign({}, E.clip, r.clip); if (r.clip.title) E.el.title.textContent = r.clip.title; }
    updateChrome();
    toast("Клип сохранён");
    try { G.dispatchEvent(new CustomEvent("klipper-editor-saved", { detail: { file: E.file, clip: r.clip || E.clip } })); } catch (_) { /* ignore */ }
    if (typeof E.opts.onSaved === "function") E.opts.onSaved(r.clip || E.clip);
    return true;
  }

  // ---------------------------------------------------------------- шапка, всплывашки, диалоги
  function updateChrome() {
    if (!E.root || !E.ready) return;
    const el = E.el;
    el.dirty.classList.toggle("hidden", !isDirty());
    el.undo.disabled = E.busy || !E.hist.canUndo();
    el.redo.disabled = E.busy || !E.hist.canRedo();
    el.save.disabled = E.busy;
    el.del.disabled = !E.sel;
    el.snap.setAttribute("aria-pressed", String(E.snap));
    el.play.innerHTML = `<i class="ti ${E.playing ? "ti-player-pause" : "ti-player-play"}"></i>`;
    el.play.setAttribute("aria-label", E.playing ? "Пауза" : "Воспроизвести");
    const p = E.presets.find((x) => x.id === E.edit.preset);
    el.presetName.textContent = p ? p.name : E.edit.preset || "";
    if (document.activeElement !== el.lookSel) el.lookSel.value = E.edit.look.id || "";
    updateTime();
  }
  function updateTime() { if (E.el.time && E.ready) E.el.time.textContent = `${fmtTime(E.t)} / ${fmtTime(total())}`; }
  function togglePop(name) {
    const was = E.pop === name;
    closePops();
    if (was) return;
    E.pop = name;
    const pop = name === "fx" ? E.el.fxPop : E.el.presetPop, btn = name === "fx" ? E.el.fxBtn : E.el.presetBtn;
    if (name === "presets") renderPresetPop();
    pop.classList.remove("hidden");
    btn.setAttribute("aria-expanded", "true");
    const first = pop.querySelector("button");
    if (first) first.focus({ preventScroll: true });
  }
  function closePops() {
    if (!E.pop || !E.el.fxPop) { E.pop = null; return false; }
    E.el.fxPop.classList.add("hidden"); E.el.presetPop.classList.add("hidden");
    E.el.fxBtn.setAttribute("aria-expanded", "false"); E.el.presetBtn.setAttribute("aria-expanded", "false");
    E.pop = null;
    return true;
  }
  function ask(o) {
    return new Promise((res) => {
      if (!E.root) { res("cancel"); return; }
      if (E.modal) E.modal.done("cancel");
      const prevFocus = document.activeElement;
      const m = document.createElement("div");
      m.className = "ke-modal";
      m.innerHTML = `<div class="ke-dlg" role="alertdialog" aria-modal="true" aria-labelledby="keDlgT"${o.text ? ' aria-describedby="keDlgX"' : ""}>
        <h2 id="keDlgT">${esc(o.title)}</h2>${o.text ? `<p id="keDlgX">${esc(o.text)}</p>` : ""}
        ${o.list && o.list.length ? `<ul>${o.list.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>` : ""}
        <div class="ke-dlg-b">${o.buttons.map((b) => `<button type="button" data-k="${b.k}" class="${b.primary ? "ke-save" : "ke-tb"}${b.danger ? " ke-danger" : ""}">${esc(b.label)}</button>`).join("")}</div></div>`;
      const done = (k) => {
        if (!E.modal || E.modal.el !== m) return;
        m.remove(); E.modal = null;
        if (prevFocus && prevFocus.focus && document.contains(prevFocus)) prevFocus.focus({ preventScroll: true });
        else if (E.root) E.root.focus({ preventScroll: true });
        res(k);
      };
      m.addEventListener("click", (ev) => { const b = ev.target.closest("[data-k]"); if (b) done(b.dataset.k); else if (ev.target === m) done("cancel"); });
      E.modal = { done, el: m };
      E.root.appendChild(m);
      (m.querySelector(".ke-save") || m.querySelector("button")).focus();
    });
  }
  function toast(t) {
    const el = E.el.toast; if (!el) return;
    el.textContent = t; el.classList.remove("hidden");
    clearTimeout(toast.t); toast.t = setTimeout(() => el.classList.add("hidden"), 2600);
  }

  function onClick(e) {
    const b = e.target.closest("[data-act]");
    if (!b || !E.root || !E.root.contains(b) || b.disabled) return;
    const a = b.dataset.act;
    if (a === "close") { close(); return; }
    if (!E.ready) return;
    switch (a) {
      case "save": save(); break;
      case "undo": undo(); break;
      case "redo": redo(); break;
      case "presets": togglePop("presets"); break;
      case "preset": applyPreset(b.dataset.id); break;
      case "play": togglePlay(); break;
      case "split": splitAtPlayhead(); break;
      case "addsub": addSub(); break;
      case "fxmenu": togglePop("fx"); break;
      case "addfx": addFx(b.dataset.type); break;
      case "del": deleteSelected(); break;
      case "snap": E.snap = !E.snap; updateChrome(); toast(E.snap ? "Привязка включена" : "Привязка выключена"); break;
      case "zin": setZoom(E.pps * 1.5); break;
      case "zout": setZoom(E.pps / 1.5); break;
      case "fit": E.pps = fitPps(); renderTimeline(); E.el.scroll.scrollLeft = 0; drawBg(); break;
      case "lab": {
        const r = b.dataset.row;
        if (r === "mus") select({ kind: "mus", id: "music" });
        else select(null);
        break;
      }
      case "toggle": {
        if (E.busy) break;
        mutate(() => setPath(b.dataset.path, !getPath(b.dataset.path)), { insp: true });
        break;
      }
      case "style": {
        const id = b.dataset.style, sel = selObj();
        if (!sel) break;
        mutate((ed) => { const s = ed.subs.find((x) => x.id === sel.id); if (s) { s.style = id; s.manual = true; } });
        break;
      }
      case "acc": {
        const i = +b.dataset.i, sel = selObj();
        if (!sel) break;
        mutate((ed) => {
          const s = ed.subs.find((x) => x.id === sel.id); if (!s) return;
          const set = new Set(s.accent || []);
          if (set.has(i)) set.delete(i); else set.add(i);
          s.accent = [...set].sort((x, y) => x - y); s.manual = true;
        });
        break;
      }
      case "fxtype": {
        const ty = b.dataset.type, sel = selObj();
        if (!sel) break;
        mutate((ed) => { const f = ed.fx.find((x) => x.id === sel.id); if (f) { f.type = ty; f.manual = true; } });
        break;
      }
      case "sfxprev": previewSfx(sfxById(b.dataset.id)); break;
      case "sfxpick": {
        const snd = sfxById(b.dataset.id), sel = selObj();
        if (!snd || !sel) break;
        E.lastSfx = snd.id;
        previewSfx(snd, sel.amount);
        mutate((ed) => { const f = ed.fx.find((x) => x.id === sel.id); if (f) { f.sound = snd.id; f.name = snd.name; f.t1 = r4(Math.min(total(), f.t0 + snd.len)); f.manual = true; delete f.why; } });
        break;
      }
      case "mrm": mutate((ed) => { ed.music.track = null; }); break;
      case "mauto": autoPick(); break;
      case "mprev": previewTrack(b.dataset.id); break;
      case "mpick": pickTrack((E.mres || []).find((x) => String(x.id) === b.dataset.id)); break;
      default: break;
    }
  }

  function onKey(e) {
    if (!E.open) return;
    const t = e.target && e.target.nodeType === 1 ? e.target : null, mod = e.metaKey || e.ctrlKey;
    if (E.modal) {
      if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); E.modal.done("cancel"); }
      else if (e.key === "Tab") {
        const bs = [...E.modal.el.querySelectorAll("button")], i = bs.indexOf(document.activeElement);
        e.preventDefault(); e.stopPropagation();
        bs[(i + (e.shiftKey ? -1 : 1) + bs.length) % bs.length].focus();
      } else e.stopPropagation();
      return;
    }
    if (E.inline && t && t.classList && t.classList.contains("ke-inline")) return;   // Enter/Esc ловит само поле
    const inEditor = !!(E.root && t && E.root.contains(t));
    const texty = t && t.matches && t.matches('input:not([type=range]):not([type=checkbox]):not([type=button]), textarea, select, [contenteditable=""], [contenteditable="true"]');
    const ranged = t && t.matches && t.matches("input[type=range]");
    const stop = () => { e.preventDefault(); e.stopPropagation(); };
    if (E.busy || !E.ready) { if (mod && e.code === "KeyS") stop(); else if (e.key === "Escape" && !E.ready && !E.busy) { stop(); close(true); } else e.stopPropagation(); return; }
    if (mod && e.code === "KeyS") { stop(); save(); return; }
    if (e.key === "Escape") {
      stop();
      if (closePops()) { (E.el.fxBtn || E.root).focus({ preventScroll: true }); return; }
      if (texty) { t.blur(); E.root.focus({ preventScroll: true }); return; }
      close();
      return;
    }
    if (texty) { if (!inEditor) e.stopPropagation(); return; }
    if (mod && e.code === "KeyZ") { stop(); if (e.shiftKey) redo(); else undo(); return; }
    if (mod && e.code === "KeyY") { stop(); redo(); return; }
    if (mod || e.altKey) { e.stopPropagation(); return; }
    if (ranged && /^Arrow|^Home$|^End$|^Page/.test(e.key)) { e.stopPropagation(); return; }
    if (E.pop && /^Arrow(Up|Down)$/.test(e.key)) {
      const pop = E.pop === "fx" ? E.el.fxPop : E.el.presetPop, bs = [...pop.querySelectorAll("button")], i = bs.indexOf(document.activeElement);
      stop(); if (bs.length) bs[(i + (e.key === "ArrowDown" ? 1 : -1) + bs.length) % bs.length].focus();
      return;
    }
    switch (e.code) {
      case "Space": togglePlay(); break;
      case "KeyS": splitAtPlayhead(); break;
      case "KeyT": addSub(); break;
      case "KeyE": togglePop("fx"); break;
      case "Delete": case "Backspace": deleteSelected(); break;
      case "ArrowLeft": pause(); seek(E.t - (e.shiftKey ? 1 : 1 / FPS)); break;
      case "ArrowRight": pause(); seek(E.t + (e.shiftKey ? 1 : 1 / FPS)); break;
      case "Home": pause(); seek(0); E.el.scroll.scrollLeft = 0; break;
      case "End": pause(); seek(total()); followPlayhead(); break;
      case "Equal": case "NumpadAdd": setZoom(E.pps * 1.5); break;
      case "Minus": case "NumpadSubtract": setZoom(E.pps / 1.5); break;
      default: e.stopPropagation(); return;
    }
    stop();
  }

  G.KlipperEditor = {
    open: (file, opts) => open(file, opts),
    close: (opts) => close(opts),
    isOpen: () => E.open,
    onEvent: onEditEvent,
    _test: core,
    _state: E,
  };

  // ================================================================================================
  // 3. Дев-режим с фейковым api
  // ================================================================================================
  const cs = document.currentScript;
  const base = (cs && cs.src) || G.location.href;
  let mock = false;
  try { mock = new URLSearchParams(G.location.search).get("editorMock") === "1" || !!G.KLIPPER_EDITOR_MOCK; } catch (_) { mock = false; }
  if (mock) {
    const go = () => {
      const s = document.createElement("script");
      s.src = new URL("dev/editor-mock.js", base).href;
      s.onload = () => open("/mock/clips/mock-clip.mp4");
      s.onerror = () => console.error("[editor] не найден ui/dev/editor-mock.js");
      document.head.appendChild(s);
    };
    if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", go); else go();
  }
})();
