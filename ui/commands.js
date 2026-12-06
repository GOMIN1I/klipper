// Команды: фраза с выпадающими словами → предпросмотр → «Выполнить». Всё считает код, нейросеть не нужна.
// Описание команд приходит с бэкенда (klipper/commands.py): здесь только отрисовка и связка с кнопками.
(function () {
  const esc = (t) => String(t ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const qs = (s, r = document) => r.querySelector(s);
  const qsa = (s, r = document) => [...r.querySelectorAll(s)];
  const PLAT = { tiktok: "ti-brand-tiktok", youtube: "ti-brand-youtube", instagram: "ti-brand-instagram", vk: "ti-brand-vk" };
  const DANGER = new Set(["unqueue", "replan"]);
  const S = { specs: [], history: [], cur: "queue", params: {}, seq: 0, busy: false, done: null, prev: null };

  function toast(t) {
    const el = qs("#toast"); if (!el) return;
    el.textContent = t; el.classList.remove("hidden");
    clearTimeout(toast.t); toast.t = setTimeout(() => el.classList.add("hidden"), 3200);
  }
  async function call(name, ...args) {
    try { return (await api[name](...args)) || {}; }
    catch (e) { console.error(e); return { error: "Программа не ответила. Попробуй ещё раз" }; }
  }
  const spec = () => S.specs.find((s) => s.id === S.cur);
  const params = () => S.params[S.cur];

  function initParams(sp) {
    if (S.params[sp.id]) return;
    const p = {};
    for (const f of sp.fields) {
      const last = (sp.last || {})[f.key];
      const ok = f.text || (f.options || []).some((o) => o.v === last);
      p[f.key] = ok && last !== undefined ? last : (f.options && !f.options.some((o) => o.v === f.default) ? (f.options[0] || {}).v ?? "" : f.default ?? "");
    }
    S.params[sp.id] = p;
  }

  async function open() {
    const r = await call("cmd_catalog");
    if (r.error) { toast(r.error); return; }
    S.specs = r.specs || []; S.history = r.history || [];
    S.params = {}; S.specs.forEach(initParams);
    if (!spec()) S.cur = (S.specs[0] || {}).id;
    S.done = null;
    render();
    refresh();
  }

  // --- отрисовка ------------------------------------------------------------------------------------
  function render() {
    const el = qs("#vCmd");
    el.innerHTML = `
      <div class="v-head"><div><h1>Команды</h1>
        <p>Собери фразу из готовых слов — Клиппер выполнит её сам. Без нейросети и без расхода токенов.</p></div></div>
      <div class="cmd-tabs" role="tablist">${S.specs.map((s) => `
        <button class="cmd-tab ${s.id === S.cur ? "on" : ""}" role="tab" aria-selected="${s.id === S.cur}" data-cmd="${s.id}">
          <span class="cmd-ico"><i class="ti ${s.icon}"></i></span>
          <span class="cmd-tt"><b>${esc(s.title)}</b><small>${esc(s.hint)}</small></span></button>`).join("")}</div>
      <div class="cmd-main">
        <div class="cmd-card" id="cmdBuild"></div>
        <div class="cmd-card cmd-out" id="cmdOut"></div>
      </div>
      <div class="panel cmd-hist" id="cmdHist"></div>`;
    qsa(".cmd-tab", el).forEach((b) => b.onclick = () => { S.cur = b.dataset.cmd; S.done = null; S.prev = null; render(); refresh(); });
    renderSentence();
    renderPreview();
    renderHistory();
  }

  const label = (o) => o.t + (o.n ? ` · ${o.n}` : "");

  function tokenHtml(f, val) {
    if (f.text) {
      const ph = f.placeholder || "";
      return `<span class="tokw link"><span class="tok-size">${esc(val || ph)}</span>
        <input class="tok" type="text" data-k="${f.key}" value="${esc(val)}" placeholder="${esc(ph)}" spellcheck="false" aria-label="${esc(ph)}"></span>
        <button class="tok-paste" data-paste title="Вставить ссылку из буфера"><i class="ti ti-clipboard"></i></button>`;
    }
    const opts = f.options || [];
    const cur = opts.find((o) => o.v === val) || opts[0] || { t: "—" };
    return `<span class="tokw"><span class="tok-size">${esc(label(cur))}</span>
      <select class="tok" data-k="${f.key}" ${opts.length ? "" : "disabled"} aria-label="${esc(label(cur))}">${opts.map((o) => `<option value="${esc(o.v)}" ${o.v === val ? "selected" : ""}>${esc(label(o))}</option>`).join("") || `<option>нет вариантов</option>`}</select></span>`;
  }

  function renderSentence() {
    const sp = spec(); const p = params(); const el = qs("#cmdBuild");
    const byKey = Object.fromEntries(sp.fields.map((f) => [f.key, f]));
    const html = sp.sentence.replace(/\{(\w+)\}/g, (_, k) => byKey[k] ? tokenHtml(byKey[k], p[k]) : "");
    el.innerHTML = `<div class="cmd-label"><i class="ti ${sp.icon}"></i>${esc(sp.title)}</div><p class="cmd-sentence">${html}</p>`;
    qsa("select.tok", el).forEach((s) => s.onchange = () => {
      p[s.dataset.k] = s.value;
      qs(".tok-size", s.parentNode).textContent = s.selectedOptions[0].textContent;
      changed();
    });
    qsa("input.tok", el).forEach((i) => {
      i.oninput = () => { p[i.dataset.k] = i.value; qs(".tok-size", i.parentNode).textContent = i.value || i.placeholder; clearTimeout(i.t); i.t = setTimeout(changed, 350); };
      i.onkeydown = (e) => { if (e.key === "Enter") run(); };
    });
    const paste = qs("[data-paste]", el);
    if (paste) paste.onclick = async () => {
      const r = await call("clipboard_link");
      if (!r.link) { toast("В буфере нет ссылки на видео"); return; }
      const i = qs("input.tok", el); i.value = r.link; i.dispatchEvent(new Event("input"));
    };
  }

  function changed() { S.done = null; refresh(); }

  async function refresh() {
    const my = ++S.seq;
    qs("#cmdOut")?.classList.add("busy");
    const r = await call("cmd_preview", S.cur, params());
    if (my !== S.seq) return;                      // за это время выбрали другое слово — старый ответ не нужен
    S.prev = r;
    qs("#cmdOut")?.classList.remove("busy");
    renderPreview();
  }

  const bars = (days) => {
    const max = Math.max(1, ...days.map((d) => d.n));
    return `<div class="dbars">${days.map((d) => `
      <div class="dbar" title="${esc(d.d)}: ${d.n} · ${d.from}–${d.to}"><b>${d.n}</b><i style="height:${6 + Math.round(d.n / max * 30)}px"></i><span>${esc(d.d)}</span></div>`).join("")}</div>`;
  };

  function renderPreview() {
    const el = qs("#cmdOut"); if (!el) return;
    const r = S.prev; const sp = spec();
    let h = "";
    if (S.done) {
      h += `<div class="cmd-done"><i class="ti ti-circle-check"></i><div><b>${esc(S.done.message)}</b>
        <div class="row" style="gap:8px;margin-top:8px">
          ${["queue", "replan", "unqueue"].includes(S.cur) ? `<button class="small" data-act="pub"><i class="ti ti-send"></i>Открыть очередь</button>` : ""}
          ${S.cur === "cut" ? `<button class="small" data-act="cutview"><i class="ti ti-scissors"></i>Смотреть нарезку</button>` : ""}
          ${S.done.run_id ? `<button class="small" data-act="undo" data-id="${S.done.run_id}"><i class="ti ti-arrow-back-up"></i>Отменить</button>` : ""}</div></div></div>`;
    }
    if (S.done && r && !r.ok && !r.error) { /* после выполнения «нечего делать» — это и есть результат, баннера достаточно */ }
    else if (!r) h += `<div class="cmd-empty"><i class="ti ti-loader-2 spin"></i>Считаю…</div>`;
    else if (r.error) h += `<div class="cmd-empty"><i class="ti ti-alert-triangle"></i>${esc(r.error)}</div>`;
    else if (!r.ok) h += `<div class="cmd-empty"><i class="ti ti-mood-empty"></i><span>${esc(r.empty || "Нечего выполнять")}</span></div>`;
    else {
      h += `<div class="cmd-head">${esc(r.headline || "")}</div>`;
      if ((r.stats || []).length) h += `<div class="cmd-stats">${r.stats.map((s) => `<div><small>${esc(s.k)}</small><b>${esc(s.v)}</b></div>`).join("")}</div>`;
      h += (r.rows || []).map((x) => `<div class="cmd-row">
        <div class="cmd-row-h">${x.platform ? `<span class="platform p-${x.platform}"><i class="ti ${PLAT[x.platform] || ""}"></i></span>` : `<span class="platform p-src"><i class="ti ti-broadcast"></i></span>`}
          <span class="cmd-row-n">${esc(x.name)}</span>${x.n ? `<em>${x.n}</em>` : ""}</div>
        ${x.note ? `<div class="cmd-note">${esc(x.note)}</div>` : ""}${(x.days || []).length ? bars(x.days) : ""}</div>`).join("");
      if ((r.samples || []).length) h += `<div class="cmd-samples">${r.samples.map((c) => `
        <div class="cmd-sm" title="${esc(c.title)}">${c.thumb ? `<img src="${esc(c.thumb)}" alt="">` : ""}<span>${c.score}</span></div>`).join("")}</div>`;
      h += (r.warnings || []).map((w) => `<div class="cmd-warn"><i class="ti ti-alert-circle"></i>${esc(w)}</div>`).join("");
      h += `<div class="cmd-actions"><button class="primary big ${DANGER.has(S.cur) || r.danger ? "danger" : ""}" data-act="run" ${S.busy ? "disabled" : ""}>
        <i class="ti ${sp.icon}"></i>${esc(r.button || sp.button)}</button>
        <button data-act="reset">Сбросить слова</button></div>`;
    }
    el.innerHTML = h;
    qsa("[data-act]", el).forEach((b) => b.onclick = () => act(b.dataset.act, b.dataset.id));
  }

  async function act(a, id) {
    if (a === "run") return run();
    if (a === "reset") { delete S.params[S.cur]; initParams(spec()); S.done = null; renderSentence(); refresh(); return; }
    if (a === "pub") return qs('.rail-btn[data-view="pub"]')?.click();
    if (a === "cutview") return qs('.rail-btn[data-view="cut"]')?.click();
    if (a === "undo") return undo(id);
  }

  const CONFIRM = {
    unqueue: ["Снять публикации с очереди?", "Запланированные публикации отменятся. Потом их можно вернуть кнопкой «Отменить» в истории.", "Снять с очереди"],
    replan: ["Пересобрать очередь?", "Запланированные публикации отменятся и встанут заново по новому ритму. Это можно откатить из истории.", "Пересобрать"],
  };

  async function run() {
    if (S.busy) return;
    const c = CONFIRM[S.cur] || (S.cur === "conveyor" && params().action === "off"
      ? ["Выключить конвейер?", "Новые видео канала больше не будут резаться и публиковаться сами. Уже запланированное останется.", "Выключить"] : null);
    if (c && typeof ask === "function" && !(await ask(c[0], c[1], c[2], "Отмена"))) return;
    S.busy = true; renderPreview();
    const r = await call("cmd_run", S.cur, params());
    S.busy = false;
    if (r.error) { toast(r.error); renderPreview(); return; }
    S.done = { message: r.message, run_id: r.run_id };
    S.history = r.history || S.history;
    toast(r.message);
    renderHistory();
    const my = ++S.seq;
    const pv = await call("cmd_preview", S.cur, params());
    if (my === S.seq) { S.prev = pv; }
    renderPreview();
  }

  async function undo(id) {
    const r = await call("cmd_undo", id);
    if (r.error) { toast(r.error); return; }
    toast(r.message);
    S.history = r.history || S.history;
    S.done = null;
    renderHistory();
    refresh();
  }

  function renderHistory() {
    const el = qs("#cmdHist"); if (!el) return;
    const icon = Object.fromEntries(S.specs.map((s) => [s.id, s.icon]));
    el.innerHTML = `<h2><i class="ti ti-history"></i>Что уже сделано</h2>` + (S.history.length ? S.history.slice(0, 10).map((h) => `
      <div class="cmd-h ${h.undone ? "undone" : ""}"><span class="cmd-ico sm"><i class="ti ${icon[h.cmd] || "ti-bolt"}"></i></span>
        <div class="cmd-h-t"><b>${esc(h.title)}</b><small>${esc(h.text)}${h.undone ? " · отменено" : ""}</small></div>
        <time>${esc(h.when)}</time>
        ${h.undoable ? `<button class="small" data-undo="${h.id}"><i class="ti ti-arrow-back-up"></i>Отменить</button>` : `<span style="width:92px"></span>`}</div>`).join("")
      : `<div class="lbl">Пока ничего не выполняли. Здесь появится список, откуда любую команду можно откатить.</div>`);
    qsa("[data-undo]", el).forEach((b) => b.onclick = () => undo(b.dataset.undo));
  }

  // очередь публикаций поменялась (сработал планировщик, вручную отменили) — предпросмотр устарел
  function onPosts() { clearTimeout(refresh.t); refresh.t = setTimeout(refresh, 600); }

  window.KlipperCmd = { open, onPosts };
})();
