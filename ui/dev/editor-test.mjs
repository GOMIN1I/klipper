// Тесты чистого ядра редактора: node ui/dev/editor-test.mjs
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import vm from "node:vm";
import assert from "node:assert/strict";

const src = readFileSync(fileURLToPath(new URL("../editor.js", import.meta.url)), "utf8");
const sandbox = { console, Math, JSON, Date, setTimeout, clearTimeout };
sandbox.window = sandbox;   // без document: editor.js отдаёт только ядро
vm.createContext(sandbox);
vm.runInContext(src, sandbox, { filename: "editor.js" });
const K = sandbox.KlipperEditor;
assert.ok(K && K._test, "KlipperEditor._test exported");
const C = K._test;

let passed = 0, failed = 0;
const near = (a, b, eps = 1e-3) => assert.ok(Math.abs(a - b) <= eps, `${a} ≈ ${b}`);
function test(name, fn) {
  try { fn(); passed++; console.log("  ok  " + name); }
  catch (e) { failed++; console.log("  FAIL " + name + "\n       " + (e && e.message)); }
}
const plain = (o) => JSON.parse(JSON.stringify(o));
const SEGS = [{ id: "a", in: 101, out: 107 }, { id: "b", in: 108.5, out: 115.5 }, { id: "c", in: 116, out: 123 }];
const EDIT = () => C.normalize({
  segments: SEGS,
  subs: [
    { id: "s1", t0: 0.5, t1: 2, text: "один два три четыре", style: "x", accent: [1, 3] },
    { id: "s2", t0: 5, t1: 7, text: "через склейку", style: "x" },   // склейка на 6
    { id: "s3", t0: 14, t1: 15, text: "в третьем", style: "x" },
  ],
  fx: [{ id: "f1", type: "zoom", t0: 6.5, t1: 8, amount: 0.5 }, { id: "f2", type: "shake", t0: 7, t1: 7.5, amount: 1 }],
}, ["x"]);

console.log("время и фрагменты");
test("segStarts / totalDur", () => {
  assert.deepEqual(plain(C.segStarts(SEGS)), [0, 6, 13]);
  assert.equal(C.totalDur(SEGS), 20);
});
test("locate: внутри и на склейке", () => {
  const l = C.locate(SEGS, 7, "start");
  assert.equal(l.i, 1); near(l.src, 109.5);
  assert.equal(C.locate(SEGS, 6, "start").i, 1);
  assert.equal(C.locate(SEGS, 6, "end").i, 0);
  near(C.locate(SEGS, 6, "end").src, 107);
  near(C.tlToSrc(SEGS, 0), 101);
  near(C.tlToSrc(SEGS, 20), 123);
  near(C.tlToSrc(SEGS, 25), 123);  // за концом — последний кадр
  near(C.tlToSrc(SEGS, -1), 101);
  near(C.srcToTl(SEGS, 117, 2), 14);
});
test("splitSegmentAt режет и не трогает субтитры", () => {
  const e = EDIT(), r = C.splitSegmentAt(e, 3, "n");
  assert.equal(r.segments.length, 4);
  near(r.segments[0].out, 104); near(r.segments[1].in, 104); assert.equal(r.segments[1].id, "n");
  assert.equal(C.totalDur(r.segments), 20);
  assert.equal(r.subs, e.subs);
  assert.equal(C.splitSegmentAt(e, 6, "n"), null, "на склейке резать нечего");
  assert.equal(C.splitSegmentAt(e, 0.05, "n"), null, "у края резать нечего");
});
test("trimSegment out: ripple сдвигает блоки после фрагмента", () => {
  const e = EDIT(), r = C.trimSegment(e, "a", "out", 106, { min: 100, max: 124 });
  near(r.segments[0].out, 106);
  assert.equal(C.totalDur(r.segments), 19);
  const s3 = r.subs.find((s) => s.id === "s3"); near(s3.t0, 13); near(s3.t1, 14);
  const s2 = r.subs.find((s) => s.id === "s2"); near(s2.t0, 5); near(s2.t1, 6);   // хвост в 1 с внутри 2-го фрагмента сохранился
  const f1 = r.fx.find((f) => f.id === "f1"); near(f1.t0, 5.5);
  assert.equal(e.segments[0].out, 107, "исходник не меняется");
});
test("trimSegment in: блоки остаются на своих кадрах", () => {
  const e = EDIT(), r = C.trimSegment(e, "b", "in", 109.5, { min: 100, max: 124 });
  assert.equal(C.totalDur(r.segments), 19);
  const f1 = r.fx.find((f) => f.id === "f1");   // f1 был 6.5..8 (src 109..110.5) → начало обрезано
  near(f1.t0, 6); near(f1.t1, 7);
  const s2 = r.subs.find((s) => s.id === "s2"); near(s2.t0, 5); near(s2.t1, 6);   // хвост 6..7 (src 108.5..109.5) срезан целиком
});
test("trimSegment уважает пределы и минимальную длину", () => {
  const e = EDIT();
  near(C.trimSegment(e, "a", "in", 50, { min: 100, max: 124 }).segments[0].in, 100);
  near(C.trimSegment(e, "a", "out", 101.05, { min: 100, max: 124, minDur: 0.2 }).segments[0].out, 101.2);
  near(C.trimSegment(e, "c", "out", 200, { min: 100, max: 124 }).segments[2].out, 124);
});
test("deleteSegment стягивает и удаляет блоки", () => {
  const e = EDIT(), r = C.deleteSegment(e, "b");
  assert.equal(r.segments.length, 2);
  assert.equal(C.totalDur(r.segments), 13);
  assert.ok(!r.fx.find((f) => f.id === "f2"), "эффект внутри удалённого фрагмента пропал");
  const s3 = r.subs.find((s) => s.id === "s3"); near(s3.t0, 7); near(s3.t1, 8);
  const s2 = r.subs.find((s) => s.id === "s2"); near(s2.t0, 5); near(s2.t1, 6);
  assert.equal(C.deleteSegment({ ...e, segments: [SEGS[0]] }, "a").segments.length, 1, "последний фрагмент не удаляется");
});

console.log("субтитры и блоки");
test("splitSub делит слова и акценты", () => {
  const s = EDIT().subs[0];   // 0.5..2, 4 слова, акценты 1 и 3
  const [a, b] = C.splitSub(s, 1.25, "n");
  assert.equal(a.text, "один два"); assert.equal(b.text, "три четыре");
  assert.deepEqual(plain(a.accent), [1]); assert.deepEqual(plain(b.accent), [1]);
  near(a.t1, 1.25); near(b.t0, 1.25); assert.equal(b.id, "n"); assert.ok(a.manual && b.manual);
  assert.equal(C.splitSub(s, 0.55, "n"), null);
});
test("karaokeIndex и layoutLines", () => {
  const s = { t0: 0, t1: 4, text: "a b c d" };
  assert.equal(C.karaokeIndex(s, 0), 0); assert.equal(C.karaokeIndex(s, 2.1), 2); assert.equal(C.karaokeIndex(s, 3.99), 3);
  assert.equal(C.karaokeIndex(s, 4), -1);
  const two = { lines: [{}, {}] };
  assert.deepEqual(plain(C.layoutLines("a b c d e", two)).map((l) => l.map((w) => w.w).join(" ")), ["a b c", "d e"]);
  assert.equal(C.layoutLines("a b c", { lines: [{}] }).length, 1);
  assert.equal(C.layoutLines("один", two).length, 1);
  assert.equal(C.applyCase("ёжик", "upper"), "ЁЖИК");
});
test("neighborBounds / moveBlock / trimBlock", () => {
  const e = EDIT();
  assert.deepEqual(plain(C.neighborBounds(e.subs, "s2", 20)), [2, 14]);
  assert.deepEqual(plain(C.moveBlock({ t0: 5, t1: 7 }, 10, [2, 14])), { t0: 12, t1: 14 });
  assert.deepEqual(plain(C.moveBlock({ t0: 5, t1: 7 }, -10, [2, 14])), { t0: 2, t1: 4 });
  assert.deepEqual(plain(C.trimBlock({ t0: 5, t1: 7 }, "t0", 6.95, [2, 14])), { t0: 6.9, t1: 7 });
  assert.deepEqual(plain(C.trimBlock({ t0: 5, t1: 7 }, "t1", 30, [2, 14])), { t0: 5, t1: 14 });
});
test("assignLanes раскладывает пересечения", () => {
  const r = C.assignLanes(EDIT().fx);
  assert.equal(r.count, 2); assert.equal(r.lane.f1, 0); assert.equal(r.lane.f2, 1);
  assert.equal(C.assignLanes([]).count, 1);
});

console.log("привязка");
test("snapValue / snapMove", () => {
  assert.deepEqual(plain(C.snapValue(1.04, [0, 1, 2], 0.05)), { t: 1, hit: 1 });
  assert.deepEqual(plain(C.snapValue(1.2, [0, 1, 2], 0.05)), { t: 1.2, hit: null });
  const m = C.snapMove(0.97, 1.47, [1.5, 3], 0.05);   // ближе правый край
  near(m.t0, 1); near(m.t1, 1.5); assert.equal(m.hit, 1.5);
  const n = C.snapMove(2.98, 3.48, [1.5, 3], 0.05);
  near(n.t0, 3); assert.equal(n.hit, 3);
});
test("snapTargets исключает сам блок", () => {
  const t = C.snapTargets(EDIT(), [0.47], "s1", [3.3]);
  assert.ok(!t.includes(0.5) && !t.includes(2));
  for (const x of [0, 20, 6, 13, 5, 7, 6.5, 0.47, 3.3]) assert.ok(t.includes(x), "есть " + x);
});
test("snapMusic прилепляет долю к склейке", () => {
  const beats = C.bpmGrid(128, 40, 0);   // шаг 0.46875
  const r = C.snapMusic(0.3, beats, [6], 0.1, 20);
  // доля 6.5625 - 0.3 = 6.2625 далеко; доля 6.09375 - 0.3 = 5.79 → нет; ищем ближайшую
  if (r.hit != null) { assert.equal(r.hit, 6); assert.ok(beats.some((b) => Math.abs(b - r.start - 6) < 1e-6)); }
  const r2 = C.snapMusic(0.07, beats, [6], 0.1, 20);   // 6.09375 - 0.07 = 6.02 → прилипнет, start = 0.09375
  assert.equal(r2.hit, 6); near(r2.start, 0.09375);
});

console.log("эффекты и звук");
test("fxState: зум, вспышка, свечение, тряска", () => {
  const fx = [{ type: "zoom", t0: 0, t1: 1, amount: 1 }, { type: "flash", t0: 2, t1: 2.5, amount: 1 }, { type: "glow", t0: 3, t1: 5, amount: 0.8 }, { type: "shake", t0: 6, t1: 7, amount: 1 }];
  near(C.fxState(fx, 0).zoom, 1); near(C.fxState(fx, 0.5).zoom, 1.25); near(C.fxState(fx, 1.5).zoom, 1);
  near(C.fxState(fx, 2).flash, 1); near(C.fxState(fx, 2.25).flash, 0.25); near(C.fxState(fx, 2.6).flash, 0);
  near(C.fxState(fx, 4).glow, 0.8);
  const sh = C.fxState(fx, 6.5); assert.ok(Math.abs(sh.tx) <= 0.03 && Math.abs(sh.ty) <= 0.03 && sh.zoom > 1);
  assert.deepEqual(plain(C.fxState(fx, 6.5)), plain(sh), "тряска детерминирована");
});
test("musicGain: фейды и приглушение под речью", () => {
  const m = { volume: 0.8, duck: 0.5, fade_in: 1, fade_out: 2 }, subs = [{ t0: 5, t1: 6 }];
  near(C.musicGain(m, 0.5, 20, []), 0.4);
  near(C.musicGain(m, 3, 20, subs), 0.8);
  near(C.musicGain(m, 5.5, 20, subs), 0.4);
  near(C.musicGain(m, 19, 20, []), 0.4);
  near(C.musicGain(m, 20, 20, []), 0);
});
test("биты: сетка, продление, перевод в таймлайн", () => {
  const g = C.bpmGrid(120, 4, 0); assert.deepEqual(plain(g), [0, 0.5, 1, 1.5, 2, 2.5, 3, 3.5, 4]);
  const ext = C.extendBeats([2.1, 2.6, 3.1], 120, 5);
  assert.ok(ext.includes(0.1) && ext.includes(2.1) && ext.includes(4.6) && !ext.includes(2.5));
  assert.deepEqual(plain(C.beatsForTimeline([0.5, 1, 1.5, 9], 1, 5)), [0, 0.5]);
});
test("computePeaks нормирует", () => {
  const p = C.computePeaks([0, 0.5, -1, 0.25, 0.1, 0], 2, 1);
  assert.equal(p.length, 3); near(p[0], 0.5); near(p[1], 1); near(p[2], 0.1);
});

console.log("история");
test("History: begin/end, undo/redo, схлопывание", () => {
  const h = new C.History(3);
  h.begin("A"); assert.equal(h.end("B"), true);
  h.begin("B"); assert.equal(h.end("B"), false, "без изменений запись не создаётся");
  h.begin("B"); h.begin("X"); h.end("C");   // повторный begin не перезаписывает
  assert.equal(h.undo("C"), "B"); assert.equal(h.undo("B"), "A"); assert.equal(h.undo("A"), null);
  assert.equal(h.redo("A"), "B"); assert.equal(h.redo("B"), "C"); assert.equal(h.redo("C"), null);
  h.begin("C"); h.end("D"); assert.equal(h.canRedo(), false, "новая правка стирает redo");
  h.begin("D"); h.end("E"); h.begin("E"); h.end("F"); h.begin("F"); h.end("G");
  assert.equal(h.u.length, 3, "лимит");
  h.begin("G"); assert.equal(h.undo("H"), "G", "undo фиксирует незавершённую правку");
  h.begin("Q"); assert.equal(h.cancel(), "Q"); assert.equal(h.pending, null);
});

test("mergeManual переносит ручные блоки в новый пресет", () => {
  const cur = { subs: [{ id: "a", t0: 0, t1: 1, manual: false }, { id: "m", t0: 2, t1: 3, text: "моё", manual: true }],
    fx: [{ id: "z", type: "zoom", t0: 5, t1: 6, manual: true }] };
  const next = { preset: "x", subs: [{ id: "a", t0: 0, t1: 1 }, { id: "b", t0: 2.5, t1: 3.5 }, { id: "c", t0: 4, t1: 5 }],
    fx: [{ id: "q", type: "zoom", t0: 5.5, t1: 7 }, { id: "w", type: "flash", t0: 5.5, t1: 5.7 }] };
  const r = C.mergeManual(next, cur);
  assert.deepEqual(r.subs.map((s) => s.id), ["a", "m", "c"]);
  assert.deepEqual(r.fx.map((f) => f.id), ["z", "w"]);
  assert.equal(r.preset, "x");
});

console.log("данные и формат");
test("normalize заполняет умолчания и сортирует", () => {
  const e = C.normalize({ segments: [{ in: 1, out: 2 }, { in: 5, out: 4 }], subs: [{ t0: 3, t1: 4, text: 7 }, { t0: 1, t1: 2, text: "a" }], fx: [{ t0: 0, t1: 1 }] }, ["st"]);
  assert.equal(e.segments.length, 1); assert.ok(e.segments[0].id);
  assert.deepEqual(e.subs.map((s) => s.t0), [1, 3]); assert.equal(e.subs[1].text, "7"); assert.equal(e.subs[0].style, "st");
  assert.equal(e.fx[0].type, "zoom"); assert.equal(e.fx[0].amount, 0.5);
  assert.equal(e.music.track, null); assert.equal(e.speed, 1); assert.equal(e.zoom_base, 1); assert.equal(e.look.saturation, 1);
  assert.equal(C.countManual({ subs: [{ manual: true }], fx: [{ manual: true }, {}] }), 2);
});
test("fmtTime / rulerStep / rowLayout", () => {
  assert.equal(C.fmtTime(5.2), "0:05.20"); assert.equal(C.fmtTime(65.999), "1:06.00"); assert.equal(C.fmtTime(3.4, 0), "0:03");
  assert.equal(C.rulerStep(50).step, 2); assert.equal(C.rulerStep(700).step, 0.1);
  const L = C.rowLayout(3); assert.equal(L.fx.h, 74); assert.ok(L.H > L.fx.y + L.fx.h);
});

console.log(`\n${passed} прошло, ${failed} упало`);
process.exit(failed ? 1 : 0);
