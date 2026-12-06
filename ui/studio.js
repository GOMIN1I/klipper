// Клиппер Студия: разделы Главная, Live, Клипы, Источники, Публикация, Монтаж.
// Подключается после app.js и mac.js; экран «Нарезка» — прежний интерфейс без изменений.
(function () {
  const esc = (t) => String(t ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const qs = (sel, root = document) => root.querySelector(sel);
  const qsa = (sel, root = document) => [...root.querySelectorAll(sel)];
  const PLAT = { tiktok: ["TikTok", "ti-brand-tiktok"], youtube: ["YouTube Shorts", "ti-brand-youtube"],
    instagram: ["Instagram Reels", "ti-brand-instagram"], vk: ["VK Клипы", "ti-brand-vk"] };
  const MODE_NAME = { twitch: "Стрим", video: "Видео", film: "Кино" };
  const STATUS = { new: "ещё не публиковался", planned: "в плане публикации", published: "опубликован", error: "ошибка публикации" };
  const POST_ST = { planned: "в плане", rendering: "готовлю копию", uploading: "загружаю", done: "опубликован", error: "ошибка", cancelled: "отменён" };
  let view = "home";
  const st = { lib: { status: "all", mat: "", mode: "", sort: "new", q: "", source_id: "", min_score: 0 }, sel: new Set(),
    libItems: [], sources: [], presets: [], accounts: [], posts: [], live: [], expanded: new Set() };

  function toast(t) {
    const el = qs("#toast"); el.textContent = t; el.classList.remove("hidden");
    clearTimeout(toast.t); toast.t = setTimeout(() => el.classList.add("hidden"), 2600);
  }
  async function call(name, ...args) {
    try {
      const r = await api[name](...args);
      if (r && r.error) { toast(r.error); }
      return r || {};
    } catch (e) { toast("Программа не ответила. Попробуй ещё раз, а если повторится — перезапусти Клиппер"); console.error(e); return { error: String(e) }; }
  }
  const fmtDur = (s) => { s = Math.max(0, Math.round(s || 0)); const h = Math.floor(s / 3600), m = Math.floor(s % 3600 / 60), x = s % 60;
    return (h ? h + ":" + String(m).padStart(2, "0") : m) + ":" + String(x).padStart(2, "0"); };
  const fmtTime = (ts) => { const d = new Date(ts * 1000); return d.toLocaleTimeString("ru", { hour: "2-digit", minute: "2-digit" }); };
  const fmtDay = (ts) => { const d = new Date(ts * 1000), t = new Date(); const tm = new Date(t); tm.setDate(t.getDate() + 1);
    if (d.toDateString() === t.toDateString()) return "Сегодня"; if (d.toDateString() === tm.toDateString()) return "Завтра";
    return d.toLocaleDateString("ru", { weekday: "long", day: "numeric", month: "long" }); };
  const score = (c) => c.score100 ?? (c.viral && c.viral.score) ?? Math.round(c.score || 0);

  // --- навигация ---------------------------------------------------------------------------------
  function go(v) {
    view = v;
    qs(".shell").classList.toggle("compact", v === "cut");
    qsa(".rail-btn").forEach((b) => b.classList.toggle("on", b.dataset.view === v));
    qsa(".stage > .view").forEach((s) => s.classList.toggle("on", s.dataset.view === v));
    qs(".stage").scrollTop = 0;
    const fn = { home: renderHome, live: loadLive, lib: loadLib, src: loadSrc, pub: loadPub, style: renderStyle, music: loadMusic, sfx: loadSfx, foot: loadFoot, quiz: () => window.KlipperQuiz && KlipperQuiz.open(), cmd: () => window.KlipperCmd && KlipperCmd.open() }[v];
    if (fn) Promise.resolve().then(fn).catch((e) => { console.error(e); toast("Раздел не открылся. Перезапусти Клиппер, если повторится"); });
  }
  qsa(".rail-btn").forEach((b) => b.addEventListener("click", () => go(b.dataset.view)));

  function cutLink(link) {
    go("cut");
    const inp = document.getElementById("source");
    if (inp) { inp.value = link; inp.dispatchEvent(new Event("input")); }
    const b = document.getElementById("go"); if (b && link) b.click();
  }

  // --- Главная -----------------------------------------------------------------------------------
  async function renderHome() {
    const el = qs("#vHome");
    const d = await call("dashboard");
    const c = d.counts || {};
    el.innerHTML = `
      <div class="v-head"><div><h1>Что нарезаем?</h1>
        <p>Запись стрима, видео с YouTube, VK, Rutube, TikTok или файл фильма.</p></div></div>
      <div class="quick-in"><input type="text" id="hLink" placeholder="twitch.tv/videos/…, youtube.com/watch?v=… или путь к файлу"><button class="primary" id="hGo"><i class="ti ti-scissors"></i>Нарезать</button></div>
      ${d.total ? `<div class="todo">
        <button data-go="lib" data-st="new">Ждут публикации: <b>${c.new || 0}</b></button>
        <button data-go="pub">В плане: <b>${(d.upcoming || []).length}</b></button>
        <button data-go="lib">Всего клипов: <b>${d.total}</b></button>
        <button data-go="src">Источников: <b>${d.sources || 0}</b></button></div>` : `<div style="height:18px"></div>`}
      <div class="${(d.live || []).length || (d.upcoming || []).length ? "grid2" : "stack"}">
        <div class="panel"><h2>Свежие клипы</h2>${(d.recent || []).length ? `<div class="strip">${d.recent.map((x) => `
          <div><div class="cc-thumb" data-file="${esc(x.file)}">${x.thumb ? `<img src="${esc(x.thumb)}" alt="">` : ""}<span class="cc-score">${score(x)}</span></div>
          <div class="strip-t">${esc(x.title || (x.meta || {}).title || "")}</div></div>`).join("")}</div>`
          : `<div class="empty"><b>Клипов пока нет</b>Вставь ссылку выше — первые клипы появятся через несколько минут.</div>`}</div>
        <div class="stack">
          ${(d.live || []).length ? `<div class="panel"><h2>Сейчас в эфире</h2>${d.live.map((l) =>
            `<div class="toggle-row"><span><span class="st recording">${esc(l.channel)}</span><small>${fmtDur(l.rec_seconds)} записи, моментов ${(l.moments || []).length}</small></span><button class="small" data-go="live">Открыть</button></div>`).join("")}</div>` : ""}
          ${(d.upcoming || []).length ? `<div class="panel"><h2>Ближайшие публикации</h2>${d.upcoming.map((p) =>
            `<div class="post"><time>${fmtTime(p.due)}</time>${p.thumb ? `<img src="${esc(p.thumb)}" alt="">` : "<span></span>"}<div class="t"><div>${esc(p.title || "")}</div><small>${esc(p.account_name || "")}<span>${fmtDay(p.due)}</span></small></div><span></span></div>`).join("")}</div>`
            : `<div class="lbl" style="padding:4px 2px">Публикаций в плане нет. <button class="small" data-go="pub">Подключить аккаунт</button></div>`}
        </div>
      </div>`;
    qs("#hGo").onclick = () => cutLink(qs("#hLink").value.trim());
    qs("#hLink").onkeydown = (e) => { if (e.key === "Enter") qs("#hGo").click(); };
    qsa("[data-go]", el).forEach((b) => b.onclick = () => { if (b.dataset.st) st.lib.status = b.dataset.st; go(b.dataset.go); });
    qsa(".cc-thumb[data-file]", el).forEach((t) => t.onclick = () => api.open_path(t.dataset.file));
  }

  // --- Клипы (библиотека) --------------------------------------------------------------------------
  async function loadLib() {
    if (!st.sources.length) { const r = await call("src_list"); st.sources = r.items || []; st.presets = r.presets || []; }
    const f = { ...st.lib };
    const r = await call("lib_clips", f);
    st.libItems = r.items || [];
    renderLib(r);
    qs("#railLib").textContent = r.total || "";
  }
  function renderLib(r) {
    if (r.counts) _lastLib = r;
    const el = qs("#vLib");
    const counts = r.counts || {};
    const L = st.lib;
    const chip = (v, t, n) => `<button class="chip ${L.status === v ? "on" : ""}" data-status="${v}">${t}${n != null ? ` <b>${n}</b>` : ""}</button>`;
    el.innerHTML = `
      <div class="v-head"><div><h1>Клипы</h1><p>Название правится прямо в карточке, клик по кадру открывает видео.</p></div>
        <button class="small" id="libFolder"><i class="ti ti-folder"></i>Папка с клипами</button></div>
      <div class="filters">
        <div class="search"><i class="ti ti-search"></i><input type="text" id="libQ" placeholder="Поиск по названию и словам из клипа" value="${esc(L.q)}"></div>
        <select id="libSrc"><option value="">Все источники</option>${st.sources.map((s) => `<option value="${s.id}" ${L.source_id === s.id ? "selected" : ""}>${esc(s.name)}</option>`).join("")}</select>
        <select id="libMode"><option value="">Стримы, видео, кино</option><option value="twitch" ${L.mode === "twitch" ? "selected" : ""}>Только стримы</option><option value="video" ${L.mode === "video" ? "selected" : ""}>Видео и кино</option></select>
        <select id="libMat"><option value="">С матом и без</option><option value="no" ${L.mat === "no" ? "selected" : ""}>Без мата</option><option value="yes" ${L.mat === "yes" ? "selected" : ""}>Только с матом</option></select>
        <select id="libSort"><option value="new">Сначала новые</option><option value="score" ${L.sort === "score" ? "selected" : ""}>Сначала лучшие</option><option value="length" ${L.sort === "length" ? "selected" : ""}>Сначала короткие</option></select>
      </div>
      <div class="filters chips">${chip("all", "Все", r.total)}${chip("new", "Не опубликованы", counts.new)}${chip("planned", "В плане", counts.planned)}${chip("published", "Опубликованы", counts.published)}${chip("error", "С ошибкой", counts.error)}</div>
      <div id="libBulk"></div>
      ${st.libItems.length ? `<div class="cgrid">${st.libItems.map(card).join("")}</div>`
        : `<div class="empty"><b>${r.total ? "Под эти фильтры клипов нет" : "Здесь появятся клипы"}</b>${r.total ? `<button class="small" id="libReset" style="margin:10px auto 0">Сбросить фильтры</button>` : "Нарежь стрим, видео или фильм на экране «Нарезка»."}</div>`}`;
    const reload = () => loadLib();
    qs("#libQ").oninput = (e) => { L.q = e.target.value; clearTimeout(renderLib.t); renderLib.t = setTimeout(reload, 300); };
    qs("#libSrc").onchange = (e) => { L.source_id = e.target.value; reload(); };
    qs("#libMode").onchange = (e) => { L.mode = e.target.value; reload(); };
    qs("#libMat").onchange = (e) => { L.mat = e.target.value; reload(); };
    qs("#libSort").onchange = (e) => { L.sort = e.target.value; reload(); };
    qs("#libFolder").onclick = () => api.open_output(null, "twitch");
    qsa(".chip[data-status]", el).forEach((b) => b.onclick = () => { L.status = b.dataset.status; reload(); });
    if (qs("#libReset")) qs("#libReset").onclick = () => { Object.assign(L, { status: "all", mat: "", mode: "", q: "", source_id: "", min_score: 0 }); reload(); };
    bindCards(el);
    renderBulk();
  }
  function card(c) {
    const sc = score(c);
    const v = c.viral || {};
    const sel = st.sel.has(c.file);
    const posts = c.posts || [];
    const done = posts.filter((p) => p.status === "done");
    const statusText = done.length ? `опубликован: ${done.map((p) => (PLAT[p.platform] || [p.platform])[0]).join(", ")}` : STATUS[c.status] || "";
    const open = st.expanded.has(c.file);
    return `<div class="cc ${sel ? "sel" : ""}" data-file="${esc(c.file)}">
      <div class="cc-thumb" data-act="play">${c.thumb ? `<img src="${esc(c.thumb)}" alt="" loading="lazy">` : ""}
        <button class="cc-score" data-act="viral" title="AI-оценка: ${esc(v.verdict || "")}. Нажми, чтобы увидеть разбор" aria-label="AI-оценка ${sc} из 100, показать разбор" aria-expanded="${open}">${sc}<small>${esc(v.grade || "")}</small></button>
        <button class="cc-check" data-act="sel" aria-label="Выбрать">${sel ? '<i class="ti ti-check"></i>' : ""}</button>
        <div class="cc-tags">${c.mat ? '<span class="tag mat">мат</span>' : ""}${c.live ? '<span class="tag live">live</span>' : ""}<span class="tag">${fmtDur(c.length)}</span></div>
      </div>
      <input class="cc-title" type="text" value="${esc(c.title || (c.meta || {}).title || "")}" data-act="title" aria-label="Название клипа">
      <div class="cc-meta"><span>${esc(c.date || "")}</span><span>${esc(c.source_name || MODE_NAME[c.mode] || "")}</span>${c.montage ? `<span>${esc(c.montage.preset_name || c.montage.preset || "")}</span>` : ""}</div>
      <div class="cc-meta"><span class="st ${esc(c.status)}">${esc(statusText)}</span></div>
      ${open ? `<div class="viral"><b>${esc(v.verdict || "Оценки нет")}</b>
        <div class="viral-bars">${Object.entries(v.parts || {}).map(([k, x]) => `<span>${esc({ hook: "Хук", emotion: "Эмоции", pace: "Темп", chat: "Чат", length: "Длина", ending: "Концовка", speech: "Речь" }[k] || k)}</span><i style="--v:${x}%"></i><span>${x}</span>`).join("")}</div>
        ${(v.tips || []).length ? `<ul>${v.tips.map((t) => `<li>${esc(t)}</li>`).join("")}</ul>` : ""}
        ${(c.uniq_info || []).length ? `<div class="lbl" style="margin-top:6px">Уникализация ${c.uniq_strength || 0}%: ${esc(c.uniq_info.join(", "))}</div>` : ""}</div>` : ""}
      <div class="cc-actions">
        <button class="primary" data-act="pub"><i class="ti ti-send"></i>Опубликовать</button>
        <button data-act="dl" title="Скачать в Загрузки с этим названием" aria-label="Скачать"><i class="ti ti-download"></i></button>
        <button data-act="edit" title="Открыть в редакторе" aria-label="Открыть в редакторе"><i class="ti ti-adjustments-horizontal"></i></button>
        <button data-act="more" title="Другой пресет, переуникализация" aria-label="Ещё действия"><i class="ti ti-dots"></i></button>
      </div></div>`;
  }
  function bindCards(root) {
    qsa(".cc", root).forEach((cc) => {
      const file = cc.dataset.file;
      qsa("[data-act]", cc).forEach((b) => {
        const act = b.dataset.act;
        if (act === "title") {
          const saveT = async () => { const r = await call("lib_clip_update", file, { title: b.value }); if (r.clip) toast("Название сохранено"); };
          b.addEventListener("change", saveT);
          b.addEventListener("keydown", (e) => { if (e.key === "Enter") b.blur(); });
          return;
        }
        b.addEventListener("click", async (e) => {
          e.stopPropagation();
          if (act === "play") api.open_path(file);
          else if (act === "viral") { st.expanded.has(file) ? st.expanded.delete(file) : st.expanded.add(file); renderLib({ ...lastLib(), items: st.libItems }); }
          else if (act === "sel") { st.sel.has(file) ? st.sel.delete(file) : st.sel.add(file); cc.classList.toggle("sel"); b.innerHTML = st.sel.has(file) ? '<i class="ti ti-check"></i>' : ""; renderBulk(); }
          else if (act === "pub") openPublish([file]);
          else if (act === "mat") { const c = st.libItems.find((x) => x.file === file); await call("lib_clip_update", file, { mat: !(c && c.mat) }); loadLib(); }
          else if (act === "dl") { const r = await call("lib_export", file); if (r.ok) toast("Сохранено в Загрузки/Клиппер"); }
          else if (act === "edit") openEditor(file);
          else if (act === "more") moreMenu(file, b);
        });
      });
    });
  }
  let _lastLib = null;
  function lastLib() { return _lastLib || { counts: {}, total: st.libItems.length }; }
  function openEditor(file) {
    if (window.KlipperEditor) window.KlipperEditor.open(file);
    else toast("Редактор ещё не загрузился. Попробуй через пару секунд");
  }
  async function montagePresets() {
    if (!st.mp) st.mp = await call("montage_presets");
    return st.mp;
  }
  function popMenu(anchor, items) {
    qsa(".pop-menu").forEach((m) => m.remove());
    const m = document.createElement("div");
    m.className = "pop-menu"; m.setAttribute("role", "menu");
    m.innerHTML = items.map((it, i) => it.sep ? `<div class="pm-sep">${esc(it.sep)}</div>`
      : `<button role="menuitem" data-i="${i}" ${it.on ? 'aria-checked="true" class="on"' : ""}>${it.icon ? `<i class="ti ${it.icon}"></i>` : ""}${esc(it.label)}</button>`).join("");
    document.body.appendChild(m);
    const r = anchor.getBoundingClientRect();
    m.style.left = Math.min(window.innerWidth - m.offsetWidth - 8, r.left) + "px";
    m.style.top = (r.bottom + m.offsetHeight + 8 > window.innerHeight ? r.top - m.offsetHeight - 6 : r.bottom + 6) + "px";
    qsa("button", m).forEach((b) => b.onclick = () => { m.remove(); items[Number(b.dataset.i)].run(); });
    setTimeout(() => document.addEventListener("click", function off(e) { if (!m.contains(e.target)) { m.remove(); document.removeEventListener("click", off); } }), 0);
    (qs("button", m) || m).focus();
  }
  async function applyPreset(file, pid) {
    toast("Перемонтирую клип…");
    const r = await call("montage_apply", file, pid, true);
    if (r.clip) { toast("Готово: " + ((r.clip.montage || {}).preset_name || "новый пресет")); if (view === "lib") loadLib(); }
  }
  async function moreMenu(file, anchor) {
    const c = st.libItems.find((x) => x.file === file) || {};
    const mp = await montagePresets();
    const cur = (c.montage || {}).preset;
    popMenu(anchor, [
      { label: "Открыть в редакторе", icon: "ti-adjustments-horizontal", run: () => openEditor(file) },
      { sep: "Перемонтировать пресетом" },
      ...(mp.items || []).map((p) => ({ label: p.name, on: p.id === cur, icon: p.id === cur ? "ti-check" : "ti-wand", run: () => applyPreset(file, p.id) })),
      { sep: "Ещё" },
      { label: c.mat ? "Снять пометку «мат»" : "Пометить «мат»", icon: "ti-message-off", run: async () => { await call("lib_clip_update", file, { mat: !c.mat }); loadLib(); } },
      { label: "Переуникализировать", icon: "ti-fingerprint", run: () => reuniqAsk(file, c) },
    ]);
  }
  function reuniqAsk(file, c) {
    ask(`Переуникализировать «${c.title || "клип"}»?`, "Клип пересоберётся с новыми отличиями в картинке, звуке и файле. Это займёт до минуты, название и подпись останутся.",
      "Переуникализировать", "Отмена").then(async (yes) => {
      if (!yes) return;
      toast("Пересобираю клип…");
      const r = await call("lib_reuniq", file);
      if (r.clip) { toast("Готово: новая уникализация"); loadLib(); }
    });
  }
  function renderBulk() {
    const el = qs("#libBulk"); if (!el) return;
    const n = st.sel.size;
    el.innerHTML = n ? `<div class="bulk"><span>Выбрано: ${n}</span>
      <button class="small primary" id="bPub"><i class="ti ti-send"></i>Опубликовать</button>
      <button class="small" id="bMat">Пометить «мат»</button><button class="small" id="bDel"><i class="ti ti-trash"></i>Удалить</button>
      <button class="small" id="bNone">Снять выбор</button></div>` : "";
    if (!n) return;
    qs("#bPub").onclick = () => openPublish([...st.sel]);
    qs("#bNone").onclick = () => { st.sel.clear(); loadLib(); };
    qs("#bMat").onclick = async () => { for (const f of st.sel) await call("lib_clip_update", f, { mat: true }); loadLib(); };
    qs("#bDel").onclick = async () => {
      if (!(await ask(`Удалить выбранные клипы (${n})?`, "Файлы уйдут в корзину, их можно будет вернуть оттуда. Запланированные публикации этих клипов отменятся.", "Удалить клипы", "Отмена"))) return;
      await call("lib_delete", [...st.sel]); st.sel.clear(); loadLib();
    };
  }

  // --- окно «Опубликовать» -------------------------------------------------------------------------
  async function openPublish(files) {
    const r = await call("acc_list");
    const accs = (r.items || []).filter((a) => a.can_upload !== false);
    const m = qs("#pubModal"), card = qs("#pubCard");
    const one = files.length === 1 ? st.libItems.find((x) => x.file === files[0]) : null;
    const mus = one && one.edit && one.edit.music;
    card.innerHTML = `<div class="row between head"><span class="title">${files.length > 1 ? `Опубликовать клипы (${files.length})` : "Опубликовать клип"}</span>
      <button class="icon-btn" id="pmX" aria-label="Закрыть"><i class="ti ti-x"></i></button></div>
      ${accs.length ? accs.map((a) => `<label class="pick-acc"><input type="checkbox" value="${a.id}" ${a.status === "ok" ? "checked" : ""}>
        <span class="platform p-${a.platform}"><i class="ti ${(PLAT[a.platform] || [])[1]}"></i></span>
        <span style="flex:1">${esc(a.name || a.handle || "")}<br><small class="lbl">${esc(a.handle || "")}</small></span><span class="st ${a.status}">${a.status === "ok" ? "вход выполнен" : "нужен вход"}</span></label>`).join("")
        : `<div class="empty"><b>Аккаунтов пока нет</b>Подключи TikTok, YouTube или Instagram в разделе «Публикация».</div>`}
      ${one && one.edit ? `<div class="toggle-row" style="margin-top:8px"><span>Музыка<small>${esc((mus && mus.title) || "без музыки")}</small></span><button class="small" id="pmMusic"><i class="ti ti-music"></i>Сменить трек</button></div>` : ""}
      <div class="field-lbl" style="margin-top:12px">Когда</div>
      <div class="chips"><button class="chip on" data-when="auto">По расписанию аккаунта</button><button class="chip" data-when="now">Сейчас</button><button class="chip" data-when="at">Выбрать время</button></div>
      <input type="datetime-local" id="pmAt" class="hidden" style="margin-top:8px;height:34px">
      <div class="field-lbl" style="margin-top:12px">Подпись</div>
      <textarea id="pmCap" placeholder="Например: он правда это сделал 😳 #стрим #нарезки"></textarea>
      <div class="lbl">Если оставить пустым, подпись соберётся из шаблона аккаунта: название клипа и хэштеги.</div>
      <div class="lbl" style="margin-top:6px">Каждый аккаунт получит свою уникальную копию ролика.</div>
      <div class="row end"><button id="pmNo">Отмена</button><button class="primary" id="pmGo" ${accs.length ? "" : "disabled"}>Запланировать</button></div>`;
    m.classList.remove("hidden");
    let when = "auto";
    qsa(".chip[data-when]", card).forEach((b) => b.onclick = () => {
      when = b.dataset.when; qsa(".chip[data-when]", card).forEach((x) => x.classList.toggle("on", x === b));
      qs("#pmAt").classList.toggle("hidden", when !== "at"); qs("#pmGo").textContent = when === "now" ? "Опубликовать" : "Запланировать";
    });
    const close = () => m.classList.add("hidden");
    qs("#pmX").onclick = close; qs("#pmNo").onclick = close;
    if (qs("#pmMusic")) qs("#pmMusic").onclick = () => musicPicker(one.category || "video", async (t) => {
      toast("Меняю музыку и перемонтирую…");
      const r2 = await call("montage_music", one.file, t.id);
      if (r2.clip) { Object.assign(one, r2.clip); toast("Музыка заменена: " + t.title); openPublish(files); }
    });
    qs("#pmGo").onclick = async () => {
      const ids = qsa(".pick-acc input:checked", card).map((i) => i.value);
      if (!ids.length) { toast("Выбери хотя бы один аккаунт"); return; }
      let w = when;
      if (when === "at") { const v = qs("#pmAt").value; if (!v) { toast("Выбери дату и время"); return; } w = new Date(v).getTime() / 1000; }
      const res = await call("posts_schedule", files, ids, w, qs("#pmCap").value.trim() || null);
      if (!res.error) {
        close(); st.sel.clear();
        toast(when === "now" ? "Отправлено в публикацию" : `Запланировано: ${res.planned || 0}`);
        if (view === "lib") loadLib();
      }
    };
  }

  // --- Музыка ----------------------------------------------------------------------------------------
  const CAT = { film: "Фильмы", series: "Сериалы", game: "Игры", stream: "Стримы", universal: "Универсальные" };
  const PLATS = { shorts: "Shorts", tiktok: "TikTok" };
  let player = null;
  function playTrack(t, btn) {
    if (!player) player = new Audio();
    if (player.dataset.id === t.id && !player.paused) { player.pause(); btn && (btn.innerHTML = '<i class="ti ti-player-play"></i>'); return; }
    qsa("[data-play] i.ti-player-pause").forEach((i) => i.className = "ti ti-player-play");
    player.src = t.url; player.dataset.id = t.id; player.currentTime = t.drop || 0; player.play();
    if (btn) btn.innerHTML = '<i class="ti ti-player-pause"></i>';
  }
  function trackRow(t, pickable) {
    return `<div class="trk" data-id="${esc(t.id)}">
      <button class="small icon-btn" data-play="${esc(t.id)}" aria-label="Послушать ${esc(t.title)}"><i class="ti ti-player-play"></i></button>
      <div class="trk-t"><div>${esc(t.title)}</div><small>${esc(t.artist || "")}</small></div>
      <span class="trk-m">${Math.round(t.bpm || 0) || "?"} BPM</span><span class="trk-m">${esc(t.genre || "")}</span>
      <span class="trk-m">${esc(t.mood || "")}</span>
      <span class="trk-c">${(t.categories || []).map((c) => `<span class="tag">${esc(CAT[c] || c)}</span>`).join("")}${(t.platforms || []).map((c) => `<span class="tag">${esc(PLATS[c] || c)}</span>`).join("")}</span>
      ${pickable ? `<button class="small primary" data-pick="${esc(t.id)}">Выбрать</button>` : ""}</div>`;
  }
  function bindTracks(root, items, onPick) {
    qsa("[data-play]", root).forEach((b) => b.onclick = (e) => { e.stopPropagation(); playTrack(items.find((t) => t.id === b.dataset.play), b); });
    qsa("[data-pick]", root).forEach((b) => b.onclick = () => { if (player) player.pause(); onPick(items.find((t) => t.id === b.dataset.pick)); });
  }
  async function musicPicker(category, onPick) {
    const m = qs("#pubModal"), card = qs("#pubCard");
    const f = { category: category === "video" ? "" : category, platform: "", q: "" };
    const draw = async () => {
      const r = await call("music_list", f);
      const items = r.items || [];
      card.innerHTML = `<div class="row between head"><span class="title">Выбрать музыку</span><button class="icon-btn" id="mpX" aria-label="Закрыть"><i class="ti ti-x"></i></button></div>
        <div class="filters"><div class="search"><i class="ti ti-search"></i><input type="text" id="mpQ" placeholder="phonk, slowed, Kevin MacLeod" value="${esc(f.q)}"></div>
        <select id="mpC"><option value="">Все категории</option>${Object.entries(CAT).map(([k, v]) => `<option value="${k}" ${f.category === k ? "selected" : ""}>${v}</option>`).join("")}</select>
        <select id="mpP"><option value="">Shorts и TikTok</option>${Object.entries(PLATS).map(([k, v]) => `<option value="${k}" ${f.platform === k ? "selected" : ""}>${v}</option>`).join("")}</select>
        <button class="small" id="mpAuto"><i class="ti ti-wand"></i>Подобрать автоматически</button></div>
        <div class="trk-list">${items.map((t) => trackRow(t, true)).join("") || `<div class="empty"><b>Треков не нашлось</b>Сними фильтр или добавь музыку в разделе «Музыка».</div>`}</div>`;
      m.classList.remove("hidden");
      qs("#mpX").onclick = () => { if (player) player.pause(); m.classList.add("hidden"); };
      qs("#mpQ").onchange = (e) => { f.q = e.target.value; draw(); };
      qs("#mpC").onchange = (e) => { f.category = e.target.value; draw(); };
      qs("#mpP").onchange = (e) => { f.platform = e.target.value; draw(); };
      qs("#mpAuto").onclick = async () => { const t = await call("music_pick", category, f.platform || null, null); if (t && t.id) { m.classList.add("hidden"); onPick(t); } };
      bindTracks(card, items, (t) => { m.classList.add("hidden"); onPick(t); });
    };
    draw();
  }
  async function loadMusic() {
    const el = qs("#vMusic");
    const f = st.mf || (st.mf = { q: "", category: "", platform: "" });
    const r = await call("music_list", f);
    const items = r.items || [];
    el.innerHTML = `<div class="v-head"><div><h1>Музыка</h1><p>Треки для монтажа. Пресеты подбирают их сами по категории клипа, здесь можно послушать и поправить разметку.</p></div>
        <button class="small" id="muImport"><i class="ti ti-folder-plus"></i>Добавить папку с музыкой</button></div>
      <div class="filters"><div class="search"><i class="ti ti-search"></i><input type="text" id="muQ" placeholder="phonk, slowed, Kevin MacLeod" value="${esc(f.q)}"></div>
        <select id="muC"><option value="">Все категории</option>${Object.entries(CAT).map(([k, v]) => `<option value="${k}" ${f.category === k ? "selected" : ""}>${v}</option>`).join("")}</select>
        <select id="muP"><option value="">Shorts и TikTok</option>${Object.entries(PLATS).map(([k, v]) => `<option value="${k}" ${f.platform === k ? "selected" : ""}>${v}</option>`).join("")}</select></div>
      <div class="panel trk-list">${items.map((t) => trackRow(t, false)).join("") || `<div class="empty"><b>Музыки пока нет</b>Добавь папку с mp3: программа скопирует треки и сама определит темп, жанр и настроение.</div>`}</div>`;
    qs("#muQ").onchange = (e) => { f.q = e.target.value; loadMusic(); };
    qs("#muC").onchange = (e) => { f.category = e.target.value; loadMusic(); };
    qs("#muP").onchange = (e) => { f.platform = e.target.value; loadMusic(); };
    qs("#muImport").onclick = async () => { toast("Слушаю треки, это займёт пару минут…"); const r2 = await call("music_import"); if (r2.added != null) { toast(`Добавлено треков: ${r2.added}`); loadMusic(); } };
    bindTracks(el, items, () => {});
  }

  // --- Звуки (мем-звуки для нарезок со стримерами) ------------------------------------------------------
  let sfxPlayer = null;
  async function loadSfx() {
    const el = qs("#vSfx");
    const r = await call("sfx_list");
    const items = r.items || [];
    const row = (s) => `<div class="sfx-row${s.on ? "" : " off"}" data-id="${esc(s.id)}">
        <button class="small icon-btn" data-sa="play" aria-label="Послушать «${esc(s.name)}»" title="Послушать"><i class="ti ti-player-play"></i></button>
        <div class="sfx-t"><b>${esc(s.name)}</b><small>${Number(s.len).toFixed(1)} с${s.builtin ? "" : " · свой"}${s.words ? " · слова: " + esc(s.words) : ""}</small></div>
        <div class="toggle-row"><span>Сам ставить в клипы<small>${s.builtin ? "по смыслу фразы" : "по своим словам"}</small></span><button class="switch ${s.auto ? "on" : ""}" role="switch" aria-checked="${!!s.auto}" data-sa="auto" aria-label="Автоматически: ${esc(s.name)}"></button></div>
        <div class="toggle-row"><span>Включён<small>в списке монтажки</small></span><button class="switch ${s.on ? "on" : ""}" role="switch" aria-checked="${!!s.on}" data-sa="on" aria-label="Включён: ${esc(s.name)}"></button></div>
        ${s.builtin ? "" : `<button class="small" data-sa="words" title="Слова, на которые звук ставится сам"><i class="ti ti-tag"></i>Слова</button><button class="small icon-btn" data-sa="del" aria-label="Удалить звук" title="Удалить"><i class="ti ti-trash"></i></button>`}
      </div>`;
    el.innerHTML = `<div class="v-head"><div><h1>Звуки</h1><p>Мем-звуки для нарезок со стримерами. Программа ставит их сама, только когда в речи есть повод: «деньги» — касса, «проиграл» — фейл, «выйди» — get out, удар — бонк. Не больше 4 на клип и не чаще раза в 7 секунд. В монтажке любой звук меняется в один клик: «Добавить эффект» → «Звук».</p></div>
        <div class="row"><button class="small" id="sfxAdd"><i class="ti ti-file-music"></i>Добавить звук</button><button class="small" id="sfxFolder"><i class="ti ti-folder-plus"></i>Добавить папку</button></div></div>
      <div class="panel"><div class="toggle-row"><span>Автозвуки в нарезках со стримерами<small>Пресет «Стример». В фильмах, реакциях и эдитах звуки не ставятся</small></span><button class="switch ${r.auto ? "on" : ""}" role="switch" aria-checked="${!!r.auto}" id="sfxAuto" aria-label="Автозвуки"></button></div></div>
      <div class="panel sfx-list">${items.map(row).join("") || `<div class="empty"><b>Звуков нет</b>Добавь mp3 или папку со звуками.</div>`}</div>`;
    qs("#sfxAuto").onclick = (e) => { const b = e.currentTarget, on = !b.classList.contains("on"); b.classList.toggle("on", on); save({ sfx_auto: on }); };
    qs("#sfxAdd").onclick = async () => { const r2 = await call("sfx_add"); if (r2.ok) { toast("Звук добавлен. Укажи слова, если хочешь, чтобы он ставился сам"); loadSfx(); } };
    qs("#sfxFolder").onclick = async () => { const r2 = await call("sfx_add_folder"); if (r2.ok) { toast(`Добавлено звуков: ${r2.added}`); loadSfx(); } };
    qsa(".sfx-row", el).forEach((rw) => qsa("[data-sa]", rw).forEach((b) => b.onclick = async () => {
      const s = items.find((x) => x.id === rw.dataset.id), act = b.dataset.sa;
      if (act === "play") { if (sfxPlayer) sfxPlayer.pause(); sfxPlayer = new Audio(s.url); sfxPlayer.volume = 0.8; sfxPlayer.play().catch(() => {}); }
      if (act === "auto" || act === "on") { const on = !b.classList.contains("on"); b.classList.toggle("on", on); await call("sfx_set", s.id, act === "on" ? on : null, act === "auto" ? on : null, null); if (act === "on") rw.classList.toggle("off", !on); }
      if (act === "words") {
        const inp = document.createElement("input");
        inp.type = "text"; inp.value = s.words || ""; inp.placeholder = "гол, забил, победа — Enter, чтобы сохранить";
        inp.setAttribute("aria-label", "Слова, на которые звук ставится сам"); inp.style.gridColumn = "2 / -1";
        rw.appendChild(inp); inp.focus(); b.disabled = true;
        inp.onkeydown = async (e) => { if (e.key === "Enter") { await call("sfx_set", s.id, null, !!inp.value.trim(), inp.value); toast("Слова сохранены"); loadSfx(); } if (e.key === "Escape") loadSfx(); };
      }
      if (act === "del" && await ask(`Удалить звук «${s.name}»?`, "Он пропадёт из списка. Клипы, где он уже стоит, при следующем сохранении будут без него.", "Удалить", "Отмена")) { await call("sfx_remove", s.id); loadSfx(); }
    }));
  }

  // --- Футажи (низ кадра для интервью и подкастов, вебка «смотрит вместе») -----------------------------
  async function loadFoot() {
    const el = qs("#vFoot");
    const r = await call("footage_list");
    const kinds = r.kinds || {};
    const HINT = { gameplay: "Идут нижней половиной кадра под интервью, подкасты и шоу (пресет «Подкаст / интервью»). Встроенные анимации программа рисует сама. Свои — паркур, Subway Surfers, GTA-трамплины, Minecraft — добавь файлом или ссылкой на YouTube: возьмётся кусок до 3 минут без звука.",
      react: "Вебка стримера, который «смотрит вместе» (например, Зубарев сидит и смотрит). Ставится верхней половиной над фильмом или сериалом в пресете «Реакция стримера». Добавь ссылку на кусок стрима, где он молча смотрит." };
    const card = (kind, it) => `<div class="ft-card${it.on ? "" : " off"}" data-kind="${kind}" data-id="${esc(it.id)}">
        <div class="ft-th">${it.thumb ? `<img src="${esc(it.thumb)}" alt="">` : `<i class="ti ti-movie"></i>`}</div>
        <div class="ft-b"><b>${esc(it.name)}</b><small>${it.builtin ? "встроенный" : "свой"}</small></div>
        <div class="ft-a"><button class="switch ${it.on ? "on" : ""}" role="switch" aria-checked="${!!it.on}" data-fa="on" aria-label="Использовать «${esc(it.name)}»"></button>
          ${it.builtin ? "" : `<button class="small icon-btn" data-fa="del" aria-label="Удалить футаж" title="Удалить"><i class="ti ti-trash"></i></button>`}</div></div>`;
    el.innerHTML = `<div class="v-head"><div><h1>Футажи</h1><p>Дофаминовые вставки для второго направления: интервью, подкасты, шоу и стример, который смотрит фильм.</p></div></div>
      ${r.building ? `<div class="panel lbl"><i class="ti ti-loader-2"></i> Рисую встроенные футажи (шарики в круге, плинко, неоновая дорога, спираль). Это минута-две, один раз.</div>` : ""}
      ${Object.entries(kinds).map(([kind, k]) => `<div class="panel"><h2>${esc(k.title)}</h2><p class="lbl">${HINT[kind] || ""}</p>
        <div class="quick-in" style="margin:10px 0"><input type="text" data-furl="${kind}" placeholder="Ссылка на YouTube / VK / Twitch-клип"><input type="number" min="0" step="1" data-fstart="${kind}" placeholder="С секунды" style="max-width:110px">
          <button class="primary" data-fadd-url="${kind}"><i class="ti ti-link"></i>Добавить по ссылке</button><button data-fadd="${kind}"><i class="ti ti-file-plus"></i>Файл</button></div>
        <div class="ft-grid">${k.items.map((it) => card(kind, it)).join("") || `<div class="empty"><b>Пока пусто</b>Добавь файл или ссылку.</div>`}</div></div>`).join("")}`;
    qsa("[data-fadd]", el).forEach((b) => b.onclick = async () => { const r2 = await call("footage_add", b.dataset.fadd); if (r2.ok) { toast("Футаж добавлен"); loadFoot(); } });
    qsa("[data-fadd-url]", el).forEach((b) => b.onclick = async () => {
      const kind = b.dataset.faddUrl, url = qs(`[data-furl="${kind}"]`, el).value.trim(), start = Number(qs(`[data-fstart="${kind}"]`, el).value || 0);
      if (!url) { toast("Вставь ссылку"); return; }
      b.disabled = true; toast("Скачиваю кусок до 3 минут…");
      const r2 = await call("footage_add_url", kind, url, start, "");
      b.disabled = false;
      if (r2.ok) { toast("Футаж добавлен"); loadFoot(); }
    });
    qsa(".ft-card", el).forEach((c) => qsa("[data-fa]", c).forEach((b) => b.onclick = async () => {
      if (b.dataset.fa === "on") { const on = !b.classList.contains("on"); b.classList.toggle("on", on); c.classList.toggle("off", !on); await call("footage_set", c.dataset.kind, c.dataset.id, on); }
      if (b.dataset.fa === "del" && await ask("Удалить футаж?", "Файл уйдёт в корзину.", "Удалить", "Отмена")) { await call("footage_remove", c.dataset.kind, c.dataset.id); loadFoot(); }
    }));
    if (r.building) setTimeout(() => { if (view === "foot") loadFoot(); }, 15000);
  }

  // --- Источники -----------------------------------------------------------------------------------
  async function loadSrc() {
    const r = await call("src_list");
    st.sources = r.items || []; st.presets = r.presets || [];
    const a = await call("acc_list"); st.accounts = a.items || [];
    renderSrc();
  }
  function renderSrc() {
    const el = qs("#vSrc");
    const sw = (sid, key, on, label, hint) => `<div class="toggle-row"><span>${label}<small>${hint}</small></span>
      <button class="switch ${on ? "on" : ""}" role="switch" aria-checked="${!!on}" data-sid="${sid}" data-key="${key}" aria-label="${label}"></button></div>`;
    el.innerHTML = `
      <div class="v-head"><div><h1>Источники</h1><p>Карточки появляются сами после нарезки. Можно добавить заранее, чтобы включить автонарезку.</p></div></div>
      <div class="quick-in" style="margin-bottom:16px"><input type="text" id="srcIn" placeholder="Ник стримера, twitch.tv/…, kick.com/…, ссылка на YouTube-канал или папка сериала"><button class="primary" id="srcAdd"><i class="ti ti-plus"></i>Добавить</button></div>
      ${st.sources.length ? `<div class="sgrid">${st.sources.map((s) => {
        const S2 = s.settings || {};
        const linked = st.accounts.filter((a) => !(a.settings || {}).source_ids || !(a.settings.source_ids || []).length || a.settings.source_ids.includes(s.id));
        return `<div class="sc" data-sid="${s.id}">
          <div class="sc-top">${s.avatar ? `<img class="ava" src="${esc(s.avatar)}" alt="">` : `<div class="ava">${esc((s.name || "?")[0].toUpperCase())}</div>`}
            <div style="min-width:0"><div class="sc-name">${esc(s.name)}</div><div class="sc-kind"><span>${esc(s.kind_name)}${s.platform && s.platform !== "file" ? ", " + esc(s.platform) : ""}</span>${s.last ? `<span>нарезка ${esc(s.last)}</span>` : ""}</div></div></div>
          <div class="sc-stats"><div>Клипов <b>${s.clips}</b></div><div>Средняя оценка <b>${s.avg_score || "нет"}</b></div><div>Опубликовано <b>${s.published}</b></div></div>
          <div>
            ${s.kind === "streamer" ? sw(s.id, "watch", S2.watch, "Нарезать после стрима", "Через 5 минут после конца эфира") + sw(s.id, "live_auto", S2.live_auto, "Live-нарезка", "Резать прямо во время стрима, по чату и звуку") : ""}
            ${s.kind === "channel" ? sw(s.id, "autopilot", S2.autopilot, "Автопилот", "Новые видео канала нарезаются сами") : ""}
            <div class="toggle-row"><span>Что это за контент<small>От этого зависят пресет монтажа и музыка</small></span>
              <select data-sid="${s.id}" data-key="category"><option value="">Определить само</option>${Object.entries({ film: "Фильм", series: "Сериал", game: "Игра", stream: "Стрим", video: "Видео" }).map(([k, v]) => `<option value="${k}" ${S2.category === k ? "selected" : ""}>${v}</option>`).join("")}</select></div>
            <div class="toggle-row"><span>Оформление<small>Пресет для клипов этого источника</small></span>
              <select data-sid="${s.id}" data-key="preset_id"><option value="">Как в настройках</option>${st.presets.map((p) => `<option value="${esc(p.id)}" ${S2.preset_id === p.id ? "selected" : ""}>${esc(p.name)}</option>`).join("")}</select></div>
            <div class="lbl" style="padding-top:8px">${linked.length ? "Публикуется в " + esc(linked.map((a) => a.name || a.handle).join(", ")) : "Автопубликация не настроена"}</div>
          </div>
          <div class="sc-actions"><button class="small" data-act="clips"><i class="ti ti-layout-grid"></i>Клипы</button>
            ${["streamer", "channel", "series", "film"].includes(s.kind) ? `<button class="small" data-act="cut"><i class="ti ti-scissors"></i>Нарезать ${s.kind === "streamer" ? "последний стрим" : s.kind === "channel" ? "последнее видео" : "заново"}</button>` : ""}
            ${s.kind === "streamer" ? `<button class="small" data-act="live"><i class="ti ti-broadcast"></i>Live</button>` : ""}
            <button class="small icon-btn" data-act="del" title="Удалить карточку (клипы останутся)" aria-label="Удалить карточку"><i class="ti ti-trash"></i></button></div>
        </div>`; }).join("")}</div>`
        : `<div class="empty"><b>Источников пока нет</b>Добавь ник стримера или ссылку на канал — или просто нарежь что-нибудь, карточка появится сама.</div>`}`;
    qs("#srcAdd").onclick = async () => { const r = await call("src_add", qs("#srcIn").value.trim()); if (r.source) { toast("Добавлено: " + r.source.name); loadSrc(); } };
    qs("#srcIn").onkeydown = (e) => { if (e.key === "Enter") qs("#srcAdd").click(); };
    qsa(".switch[data-sid]", el).forEach((b) => b.onclick = async () => {
      const on = !b.classList.contains("on"); b.classList.toggle("on", on);
      await call("src_update", b.dataset.sid, { settings: { [b.dataset.key]: on } });
    });
    qsa("select[data-sid]", el).forEach((s) => s.onchange = () => call("src_update", s.dataset.sid, { settings: { [s.dataset.key]: s.value } }));
    qsa(".sc", el).forEach((c) => qsa("[data-act]", c).forEach((b) => b.onclick = async () => {
      const sid = c.dataset.sid, s = st.sources.find((x) => x.id === sid);
      if (b.dataset.act === "clips") { st.lib = { ...st.lib, source_id: sid, status: "all" }; go("lib"); }
      if (b.dataset.act === "cut") { const r = await call("src_cut_latest", sid); if (!r.error) { toast("Нарезка запущена"); } }
      if (b.dataset.act === "live") { const r = await call("live_start", s.url || s.name, sid); if (!r.error) go("live"); }
      if (b.dataset.act === "del" && await ask(`Удалить карточку «${s.name}»?`, "Карточка исчезнет вместе с её настройками. Клипы останутся в разделе «Клипы».", "Удалить карточку", "Отмена")) { await call("src_remove", sid); loadSrc(); }
    }));
  }

  // --- Live ---------------------------------------------------------------------------------------
  async function loadLive() { const r = await call("live_list"); st.live = r.sessions || []; renderLive(); }
  function liveSettingsHtml() {
    const r = (k, label, min, max, step, unit) => `<label class="slider-row"><span>${label}</span><input type="range" min="${min}" max="${max}" step="${step}" data-lk="${k}" value="${S[k]}"><b>${S[k]}${unit}</b></label>`;
    return `<div class="panel"><h2>Как резать в эфире</h2>
      ${r("live_sensitivity", "Чувствительность", 1, 10, 1, "")}${r("live_pre", "До момента", 10, 90, 5, " с")}${r("live_post", "После момента", 5, 60, 5, " с")}
      ${r("live_min_gap", "Пауза между клипами", 30, 600, 15, " с")}${r("live_max_per_hour", "Клипов в час, не больше", 1, 40, 1, "")}
      <div class="toggle-row"><span>Сохранять всю запись<small>Иначе хранятся только последние ${S.live_buffer_min} минут</small></span><button class="switch ${S.live_keep_full ? "on" : ""}" data-lsw="live_keep_full" role="switch" aria-label="Сохранять всю запись"></button></div></div>`;
  }
  function renderLive() {
    const el = qs("#vLive");
    const active = st.live.filter((s) => ["connecting", "recording", "offline"].includes(s.state));
    const ended = st.live.filter((s) => !active.includes(s));
    el.innerHTML = `
      <div class="v-head"><div><h1>Live-нарезка</h1><p>Программа смотрит эфир как зритель, читает чат и слушает звук. Клип готов примерно через минуту после яркого момента.</p></div>
        ${ended.length ? `<button class="small" id="lvClear">Убрать завершённые</button>` : ""}</div>
      <div class="quick-in" style="margin-bottom:16px"><input type="text" id="lvIn" placeholder="xqc или kick.com/xqc" aria-label="Ник стримера или ссылка на канал"><button class="primary" id="lvGo"><i class="ti ti-player-record"></i>Подключиться к эфиру</button></div>
      <div class="lv"><div class="stack">${st.live.length ? st.live.map(liveCard).join("") : `<div class="panel empty"><b>Эфиров нет</b>Вставь ник стримера, который сейчас в эфире. Чтобы включалось само — «Источники» → «Live-нарезка».</div>`}</div>
      <div>${liveSettingsHtml()}</div></div>`;
    qs("#lvGo").onclick = async () => { const r = await call("live_start", qs("#lvIn").value.trim()); if (!r.error) loadLive(); };
    qs("#lvIn").onkeydown = (e) => { if (e.key === "Enter") qs("#lvGo").click(); };
    if (qs("#lvClear")) qs("#lvClear").onclick = async () => { const r = await call("live_clear"); st.live = r.sessions || []; renderLive(); };
    qsa("[data-lk]", el).forEach((i) => i.oninput = () => { i.nextElementSibling.textContent = i.value + (i.dataset.lk.match(/pre|post|gap/) ? " с" : ""); });
    qsa("[data-lk]", el).forEach((i) => i.onchange = () => save({ [i.dataset.lk]: Number(i.value) }));
    qsa("[data-lsw]", el).forEach((b) => b.onclick = () => { const on = !b.classList.contains("on"); b.classList.toggle("on", on); save({ [b.dataset.lsw]: on }); });
    qsa("[data-lact]", el).forEach((b) => b.onclick = async () => {
      if (b.dataset.lact === "mark") { await call("live_mark", b.dataset.id); toast("Момент отмечен. Клип будет готов примерно через минуту"); }
      if (b.dataset.lact === "stop") { await call("live_stop", b.dataset.id); loadLive(); }
    });
    st.live.forEach(drawChart);
  }
  const LIVE_ST = { connecting: "подключаюсь", recording: "запись", offline: "эфир прервался, жду", ended: "эфир закончился", error: "ошибка", stopped: "остановлено" };
  const MOM_ST = { waiting: "жду реакцию", cutting: "вырезаю", queued: "клип в работе", skipped: "пропущен", error: "ошибка" };
  function liveCard(s) {
    const on = ["connecting", "recording", "offline"].includes(s.state);
    return `<div class="panel" data-live="${s.id}">
      <div class="lv-head"><span class="platform p-${s.platform === "kick" ? "vk" : "tiktok"}" style="background:${s.platform === "kick" ? "#53fc18" : "#9146ff"}"><i class="ti ti-brand-${s.platform === "kick" ? "kick" : "twitch"}"></i></span>
        <span class="name">${esc(s.channel)}</span><span class="st ${s.state}">${LIVE_ST[s.state] || s.state}</span>
        <span style="flex:1"></span>${on ? `<span class="lv-timer">● ${fmtDur(s.rec_seconds)}</span>` : ""}</div>
      ${s.error ? `<div class="err">${esc(s.error)}</div>` : ""}
      <canvas id="ch_${s.id}" width="800" height="120"></canvas>
      <div class="lv-legend"><span><i style="background:var(--plan)"></i>чат, сообщений в минуту: ${Math.round(s.chat_rate || 0)}${s.chat_ok ? "" : " (чат недоступен)"}</span><span><i style="background:var(--score)"></i>громкость</span><span>запись занимает ${Math.round(s.disk_mb || 0)} МБ</span></div>
      ${on ? `<div class="row" style="margin-top:12px"><button class="primary big-clip" data-lact="mark" data-id="${s.id}"><i class="ti ti-scissors"></i>Вырезать клип сейчас</button><button data-lact="stop" data-id="${s.id}">Остановить</button></div>` : ""}
      <h2 style="margin-top:16px">Моменты эфира<span class="lbl" style="font-weight:400">клипов ${s.clips || 0}</span></h2>
      ${(s.moments || []).length ? s.moments.slice().reverse().map((m) => `<div class="mom"><time>${fmtTime(m.t_wall)}</time><span class="s">${Number(m.score).toFixed(1)}</span><span style="flex:1">${esc(m.reason)}</span><span class="st ${m.status === "queued" ? "planned" : m.status === "error" ? "error" : ""}">${MOM_ST[m.status] || m.status}</span></div>`).join("")
        : `<div class="lbl">Пока тихо. Как только чат оживится, моменты появятся здесь.</div>`}
    </div>`;
  }
  function drawChart(s) {
    const cv = document.getElementById("ch_" + s.id); if (!cv) return;
    const ctx = cv.getContext("2d"), W = cv.width, H = cv.height;
    ctx.clearRect(0, 0, W, H);
    const line = (arr, color, norm) => {
      if (!arr || arr.length < 2) return;
      const mx = norm || Math.max(1, ...arr);
      ctx.beginPath(); ctx.strokeStyle = color; ctx.lineWidth = 2;
      arr.forEach((v, i) => { const x = i / (arr.length - 1) * W, y = H - 8 - (v / mx) * (H - 16); i ? ctx.lineTo(x, y) : ctx.moveTo(x, y); });
      ctx.stroke();
    };
    const css = getComputedStyle(document.documentElement);
    line(s.audio_hist, css.getPropertyValue("--score").trim(), 1);
    line(s.chat_hist, css.getPropertyValue("--plan").trim());
  }

  // --- Публикация --------------------------------------------------------------------------------
  async function loadPub() {
    const [a, p, sr] = await Promise.all([call("acc_list"), call("posts_list"), call("src_list")]);
    st.accounts = a.items || []; st.posts = p.items || []; st.sources = sr.items || [];
    renderPub();
  }
  function renderPub() {
    const el = qs("#vPub");
    const planned = st.posts.filter((p) => ["planned", "rendering", "uploading"].includes(p.status)).sort((a, b) => a.due - b.due);
    const history = st.posts.filter((p) => !planned.includes(p)).slice(0, 40);
    qs("#railPub").textContent = planned.length || "";
    let lastDay = "";
    const postRow = (p) => {
      const day = fmtDay(p.due); const head = day !== lastDay ? `<div class="day">${day}</div>` : ""; lastDay = day;
      return head + `<div class="post"><time>${fmtTime(p.due)}</time>${p.thumb ? `<img src="${esc(p.thumb)}" alt="">` : "<span></span>"}
        <div class="t"><div>${esc(p.title || "")}</div><small><span class="platform p-${p.platform}" style="width:16px;height:16px;font-size:11px"><i class="ti ${(PLAT[p.platform] || [])[1]}"></i></span>${esc(p.account_name || "")}<span class="st ${p.status}">${POST_ST[p.status] || p.status}</span></small>
        ${p.error ? `<small style="color:var(--danger)">${esc(p.error)}</small>` : ""}</div>
        <div class="acts">${p.status === "planned" ? `<button data-pa="now" data-id="${p.id}">Сейчас</button><button data-pa="cancel" data-id="${p.id}">Отменить</button>` : ""}
          ${p.status === "error" ? `<button data-pa="retry" data-id="${p.id}">Повторить</button>` : ""}
          ${p.url ? `<button data-url="${esc(p.url)}" title="Открыть"><i class="ti ti-external-link"></i></button>` : ""}
          ${["done", "error", "cancelled"].includes(p.status) ? `<button data-pa="remove" data-id="${p.id}" title="Убрать из списка"><i class="ti ti-x"></i></button>` : ""}</div></div>`;
    };
    el.innerHTML = `
      <div class="v-head"><div><h1>Публикация</h1><p>Публикует твой браузер: вход в аккаунт нужен один раз. Каждый аккаунт получает свою копию ролика.</p></div></div>
      <div class="pub">
        <div class="panel"><h2>Аккаунты</h2>
          ${st.accounts.map(accHtml).join("") || `<div class="lbl" style="margin-bottom:10px">Аккаунтов пока нет.</div>`}
          <div class="row" style="margin-top:12px"><select id="accPlat">${Object.entries(PLAT).map(([k, v]) => `<option value="${k}">${v[0]}</option>`).join("")}</select>
            <input type="text" id="accName" placeholder="Нарезки 1" aria-label="Название аккаунта" style="height:34px"><button class="small primary" id="accAdd"><i class="ti ti-plus"></i>Добавить</button></div>
        </div>
        <div class="stack"><div class="panel"><h2>Очередь публикаций</h2>
          ${planned.length ? planned.map(postRow).join("") : `<div class="empty"><b>Очередь пуста</b>Выбери клипы в разделе «Клипы» и нажми «Опубликовать» или включи автопубликацию у аккаунта.</div>`}</div>
          ${history.length ? `<div class="panel"><h2>История</h2>${(lastDay = "", history.map(postRow).join(""))}</div>` : ""}</div>
      </div>`;
    qs("#accAdd").onclick = async () => { const r = await call("acc_add", qs("#accPlat").value, qs("#accName").value.trim()); if (!r.error) { qs("#accName").value = ""; loadPub(); } };
    qsa("[data-pa]", el).forEach((b) => b.onclick = async () => { await call("post_action", b.dataset.id, b.dataset.pa); loadPub(); });
    qsa("[data-url]", el).forEach((b) => b.onclick = () => api.open_url(b.dataset.url));
    qsa(".acc", el).forEach(bindAcc);
  }
  function accHtml(a) {
    const s = a.settings || {};
    const open = st.expanded.has("acc_" + a.id);
    return `<div class="acc" data-aid="${a.id}">
      <div class="acc-top"><span class="platform p-${a.platform}"><i class="ti ${(PLAT[a.platform] || [])[1]}"></i></span>
        <span class="acc-name">${esc(a.name || (PLAT[a.platform] || [])[0])}${a.handle ? ` <span class="lbl">${esc(a.handle)}</span>` : ""}</span>
        <span class="st ${a.status}">${a.logging_in ? "жду вход в окне браузера" : a.status === "ok" ? "готов" : a.status === "login" ? "нужен вход" : a.status === "error" ? "ошибка" : "не подключён"}</span></div>
      ${a.beta ? `<div class="lbl" style="margin-top:4px">${a.can_upload === false ? "Пока только вход: загрузка в эту сеть вручную." : "Бета: сайт часто меняется, проверяй первые публикации."}</div>` : ""}
      ${a.last_error ? `<div class="err">${esc(a.last_error)}</div>` : ""}
      <div class="row" style="margin-top:8px;gap:6px"><button class="small ${a.status === "ok" ? "" : "primary"}" data-aa="login">${a.status === "ok" ? "Войти заново" : "Войти"}</button>
        <button class="small" data-aa="set"><i class="ti ti-settings"></i>Расписание</button>
        <span style="flex:1"></span><span class="lbl">Авто</span><button class="switch ${s.auto ? "on" : ""}" data-aa="auto" role="switch" aria-label="Автопубликация"></button></div>
      ${open ? `<div class="acc-set">
        <label>Роликов в день<input type="number" min="1" max="30" data-as="per_day" value="${s.per_day ?? 3}"></label>
        <label>Пауза между, мин<input type="number" min="10" max="1440" data-as="min_gap_min" value="${s.min_gap_min ?? 90}"></label>
        <label class="full">Окна публикации<input type="text" data-as="windows" value="${esc((s.windows || []).join(", "))}" placeholder="11:00-14:00, 18:00-23:30"></label>
        <label>Уникализация копии<select data-as="uniq">${["off", "light", "medium", "hard"].map((k) => `<option value="${k}" ${s.uniq === k ? "selected" : ""}>${{ off: "Выключена", light: "Мягкая", medium: "Средняя", hard: "Жёсткая" }[k]}</option>`).join("")}</select></label>
        <label>Оценка не ниже<input type="number" min="0" max="100" data-as="min_score" value="${s.min_score ?? 0}"></label>
        <div class="full srcpick" data-aid="${a.id}"><span>Какие источники публиковать</span>
          ${st.sources.length ? `<div class="row" style="gap:6px;margin:4px 0"><input type="text" class="sp-q" placeholder="Найти: братишкин…" aria-label="Поиск источника" style="flex:1">
            <button class="small" data-sp="match" title="Отметить всё, что найдено поиском">Отметить найденное</button><button class="small" data-sp="all">Все</button><button class="small" data-sp="none">Сбросить</button></div>
          <div class="sp-list">${st.sources.map((x) => `<label class="sp-it" data-n="${esc((x.name || "").toLowerCase())}"><input type="checkbox" value="${x.id}" ${(s.source_ids || []).includes(x.id) ? "checked" : ""}><span>${esc(x.name)}</span><small>${esc(x.kind_name || "")}${x.clips ? " · " + x.clips + " клипов" : ""}</small></label>`).join("")}</div>`
          : `<div class="lbl">Источников пока нет: они появятся после первой нарезки.</div>`}
          <span class="lbl sp-hint"></span></div>
        <label class="full">Шаблон подписи<textarea data-as="caption_tpl" style="min-height:60px">${esc(s.caption_tpl || "")}</textarea><span class="lbl">{title} {description} {hashtags} {hook}</span></label>
        <label class="full">Свои хэштеги<input type="text" data-as="extra_tags" value="${esc(s.extra_tags || "")}" placeholder="#нарезки #стрим"></label>
        <label class="full" style="flex-direction:row;align-items:center;gap:8px"><input type="checkbox" data-as="skip_mat" ${s.skip_mat ? "checked" : ""}>Пропускать клипы с матом</label>
        <label class="full" style="flex-direction:row;align-items:center;gap:8px"><input type="checkbox" data-as="headless" ${s.headless !== false ? "checked" : ""}>Публиковать в фоне (без окна браузера)</label>
        <div class="full row" style="justify-content:space-between"><button class="small" data-aa="check">Проверить вход</button><button class="small" data-aa="del"><i class="ti ti-trash"></i>Удалить аккаунт</button></div>
      </div>` : ""}</div>`;
  }
  function bindAcc(row) {
    const aid = row.dataset.aid;
    qsa("[data-aa]", row).forEach((b) => b.onclick = async () => {
      const act = b.dataset.aa;
      if (act === "login") { const r = await call("acc_login", aid); if (!r.error) toast("Открылось окно браузера: войди в аккаунт и закрой его"); loadPub(); }
      if (act === "set") { const k = "acc_" + aid; st.expanded.has(k) ? st.expanded.delete(k) : st.expanded.add(k); renderPub(); }
      if (act === "auto") { const on = !b.classList.contains("on"); b.classList.toggle("on", on); await call("acc_update", aid, { settings: { auto: on } }); }
      if (act === "check") { const r = await call("acc_check", aid); toast(r.status === "ok" ? "Вход в порядке" : "Нужно войти заново"); loadPub(); }
      if (act === "del" && await ask("Удалить аккаунт из Клиппера?", "Запланированные публикации в него отменятся, вход в браузере придётся делать заново. Сам аккаунт в соцсети не пострадает.", "Удалить аккаунт", "Отмена")) { await call("acc_remove", aid); loadPub(); }
    });
    const sp = qs(".srcpick", row);
    if (sp) {
      const boxes = () => qsa(".sp-it input", sp);
      const hint = () => { const n = boxes().filter((b) => b.checked).length; qs(".sp-hint", sp).textContent = n ? `Выбрано источников: ${n}` : "Ничего не выбрано — публикуются все источники"; };
      const save = async () => { const r = await call("acc_update", aid, { settings: { source_ids: boxes().filter((b) => b.checked).map((b) => b.value) } }); if (!r.error) toast("Сохранено"); hint(); };
      const vis = () => qsa(".sp-it", sp).filter((l) => l.style.display !== "none");
      const q = qs(".sp-q", sp);
      if (q) q.oninput = () => { const v = q.value.trim().toLowerCase(); qsa(".sp-it", sp).forEach((l) => l.style.display = !v || l.dataset.n.includes(v) ? "" : "none"); };
      boxes().forEach((b) => b.onchange = save);
      qsa("[data-sp]", sp).forEach((b) => b.onclick = () => {
        const m = b.dataset.sp;
        if (m === "none") boxes().forEach((x) => x.checked = false);
        if (m === "all") boxes().forEach((x) => x.checked = true);
        if (m === "match") vis().forEach((l) => qs("input", l).checked = true);
        save();
      });
      hint();
    }
    qsa("[data-as]", row).forEach((i) => i.onchange = async () => {
      const k = i.dataset.as; let v;
      if (i.type === "checkbox") v = i.checked;
      else if (i.multiple) v = [...i.selectedOptions].map((o) => o.value);
      else if (i.type === "number") v = Number(i.value);
      else if (k === "windows") v = i.value.split(",").map((x) => x.trim()).filter(Boolean);
      else v = i.value;
      const r = await call("acc_update", aid, { settings: { [k]: v } });
      if (!r.error) toast("Сохранено");
    });
  }

  // --- Монтаж и уникализация ----------------------------------------------------------------------
  const KNOB_NAMES = { zoom: "Зум кадра", drift: "Дрейф кадра", color: "Цвет", hue: "Оттенок", noise: "Зерно", speed: "Скорость", pitch: "Тон голоса", eq: "Эквалайзер звука", mirror: "Зеркало", tilt: "Наклон", meta: "Чистые метаданные" };
  async function renderStyle() {
    const el = qs("#vStyle");
    const u = await call("uniq_info");
    const prof = S.uq_profile || "medium";
    const lv = u.levels || {};
    const tg = (k, label, hint) => `<div class="toggle-row"><span>${label}<small>${hint}</small></span><button class="switch ${S[k] ? "on" : ""}" data-sk="${k}" role="switch" aria-label="${label}"></button></div>`;
    el.innerHTML = `
      <div class="v-head"><div><h1>Монтаж и уникализация</h1><p>Действует на все новые клипы: стримы, видео, фильмы и сериалы. Для отдельного стримера можно сохранить это в пресет и выбрать его в карточке источника.</p></div>
        <button class="primary" id="stTest"><i class="ti ti-player-play"></i>Собрать пробный клип</button></div>
      <div class="grid2">
        <div class="stack"><div class="panel"><h2>Уникализация</h2>
          <div class="lbl">Каждый клип получает свой набор незаметных отличий в картинке, звуке и файле — площадки не считают его перезаливом. Субтитры и надписи остаются ровными.</div>
          <div class="chips" style="margin:12px 0">${Object.entries(u.profiles || {}).map(([k, v]) => `<button class="chip ${prof === k ? "on" : ""}" data-prof="${k}">${esc(v)}</button>`).join("")}</div>
          <div class="lbl">Отличие от исходника: <b>${u.strength || 0}%</b></div><div class="meter"><div style="width:${u.strength || 0}%"></div></div>
          <div class="fx-list">${(u.example || []).map((x) => `<span>${esc(x)}</span>`).join("") || "<span>ничего не меняется</span>"}</div>
          ${prof === "custom" ? `<div style="margin-top:12px">${Object.keys(KNOB_NAMES).map((k) => `<label class="slider-row"><span>${KNOB_NAMES[k]}</span><input type="range" min="0" max="10" data-knob="${k}" value="${lv[k] || 0}"><b>${lv[k] || 0}</b></label>`).join("")}</div>` : ""}
          <div class="lbl" style="margin-top:10px">При публикации в несколько аккаунтов каждый получает отдельную копию со своими отличиями — уровень задаётся в настройках аккаунта.</div>
        </div></div>
        <div class="stack"><div class="panel"><h2>Дофаминовые вставки</h2>
          <div class="lbl" style="margin-bottom:6px">Срабатывают на самых ярких секундах: смех, крик, всплеск чата, громкий момент.</div>
          ${tg("dp_punch", "Рывок зума", "Резкий наезд камеры в пик момента")}${tg("dp_shake", "Тряска", "Кадр трясёт на крике и ударе")}
          ${tg("dp_flash", "Вспышка", "Белая вспышка на пике")}${tg("dp_emoji", "Эмодзи", "😂 на смехе, 😱 на крике, 🔥 на всплеске чата")}
          ${tg("dp_sfx", "Звуковые эффекты", "Бум, вжух, поп — синтезированы, без авторских прав")}
          ${tg("dp_hook", "Хук-плашка в начале", "Надпись на первых 2,5 секундах. Без своего текста — случайная из готовых")}
          <input type="text" data-st="dp_hook_text" value="${esc(S.dp_hook_text || "")}" placeholder="ЖДИ КОНЦОВКУ 💀" aria-label="Свой текст хука" style="margin:6px 0;width:100%">
          <label class="slider-row"><span>Сила вставок</span><input type="range" min="1" max="10" data-sr="dp_intensity" value="${S.dp_intensity}"><b>${S.dp_intensity}</b></label>
          <label class="slider-row"><span>Громкость эффектов</span><input type="range" min="0" max="100" step="5" data-sr="dp_sfx_volume" value="${S.dp_sfx_volume}"><b>${S.dp_sfx_volume}</b></label>
          <div class="toggle-row"><span>Свои звуки<small>${esc(S.dp_sfx_folder || "Папка с .wav/.mp3 — не выбрана")}</small></span><span><button class="small" data-pick="dp_sfx_folder">Выбрать</button>${S.dp_sfx_folder ? `<button class="small icon-btn" data-clear="dp_sfx_folder"><i class="ti ti-x"></i></button>` : ""}</span></div>
          <div class="toggle-row"><span>Залипательные видео<small>${esc(S.dp_sat_folder || "Папка с видео для нижней половины экрана (раскладка «два видео»)")}</small></span><span><button class="small" data-pick="dp_sat_folder">Выбрать</button>${S.dp_sat_folder ? `<button class="small icon-btn" data-clear="dp_sat_folder"><i class="ti ti-x"></i></button>` : ""}</span></div>
        </div>
        <div class="panel" id="stPrev"><h2>Пробный клип</h2><div class="lbl" id="stPrevT">Нажми «Собрать пробный клип» — 8 секунд с текущими настройками.</div></div></div>
      </div>`;
    qsa("[data-prof]", el).forEach((b) => b.onclick = async () => { await save({ uq_profile: b.dataset.prof }); renderStyle(); });
    qsa("[data-knob]", el).forEach((i) => {
      i.oninput = () => { i.nextElementSibling.textContent = i.value; };
      i.onchange = async () => { await save({ uq_levels: { ...(S.uq_levels || {}), ...lv, [i.dataset.knob]: Number(i.value) } }); renderStyle(); };
    });
    qsa("[data-sk]", el).forEach((b) => b.onclick = () => { const on = !b.classList.contains("on"); b.classList.toggle("on", on); save({ [b.dataset.sk]: on }); });
    qsa("[data-sr]", el).forEach((i) => { i.oninput = () => { i.nextElementSibling.textContent = i.value; }; i.onchange = () => save({ [i.dataset.sr]: Number(i.value) }); });
    qsa("[data-st]", el).forEach((i) => i.onchange = () => save({ [i.dataset.st]: i.value }));
    qsa("[data-pick]", el).forEach((b) => b.onclick = async () => { const p = await api.pick_folder(); const path = typeof p === "string" ? p : (p && (p.path || p[0])); if (path) { await save({ [b.dataset.pick]: path }); renderStyle(); } });
    qsa("[data-clear]", el).forEach((b) => b.onclick = async () => { await save({ [b.dataset.clear]: "" }); renderStyle(); });
    qs("#stTest").onclick = async () => {
      const t = qs("#stPrevT"); t.textContent = "Собираю…";
      const src = (document.getElementById("source") || {}).value || "";
      const r = await call("test_render", S.mode === "twitch" ? "twitch" : "video", src);
      if (r.url) t.outerHTML = `<video class="preview-video" src="${esc(r.url)}" controls autoplay loop></video>`;
      else t.textContent = "Не получилось собрать пробный клип";
    };
  }

  // --- события бэкенда ---------------------------------------------------------------------------
  function railJob(e) {
    const box = qs("#railJob");
    if (e.kind === "progress") { box.classList.remove("hidden"); qs("#railJobT").textContent = e.text || "Нарезка"; qs("#railJobBar").style.width = Math.round((e.frac || 0) * 100) + "%"; }
    if (["done", "stopped", "error"].includes(e.kind)) box.classList.add("hidden");
  }
  function hook() {
    const base = App.onEvent.bind(App);
    App.onEvent = function (e) {
      try {
        railJob(e);
        if (e.kind === "quiz") { if (window.KlipperQuiz) KlipperQuiz.onJob(e.job); return; }
        if (e.kind === "live") {
          st.live = e.sessions || [];
          qs("#railLive").classList.toggle("hidden", !st.live.some((s) => s.state === "recording"));
          if (view === "live") {
            // перерисовываем, только если пользователь не крутит ползунок
            if (!document.activeElement || !document.activeElement.matches("#vLive input")) renderLive();
          }
          return;
        }
        if (e.kind === "posts" && view === "cmd" && window.KlipperCmd) KlipperCmd.onPosts();
        if (e.kind === "posts" && view === "pub") { clearTimeout(hook.p); hook.p = setTimeout(loadPub, 400); return; }
        if (e.kind === "accounts" && view === "pub") { loadPub(); return; }
        if (e.kind === "sources" && view === "src") { loadSrc(); return; }
        if (e.kind === "publish_progress") { toast(e.text); return; }
        if ((e.kind === "done" || e.kind === "clip") && view === "lib") { clearTimeout(hook.l); hook.l = setTimeout(loadLib, 800); }
        if (e.kind === "done" && view === "home") renderHome();
      } catch (err) { console.error(err); }
      return base(e);
    };
  }

  function boot() {
    if (!window.App || !window.S || !window.api) { setTimeout(boot, 120); return; }
    hook();
    const seg = document.getElementById("modeSeg");      // четвёртая вкладка рядом со «Стрим / Видео / Кино»
    if (seg && !seg.querySelector("[data-quiz]")) {
      const b = document.createElement("button");
      b.dataset.quiz = "1"; b.innerHTML = '<i class="ti ti-help-hexagon"></i>Квизы: тесты, английский';
      b.onclick = () => go("quiz");
      seg.appendChild(b);
    }
    go("home");
    call("lib_clips", { limit: 1 }).then((r) => { qs("#railLib").textContent = r.total || ""; });
    call("live_list").then((r) => { st.live = r.sessions || []; qs("#railLive").classList.toggle("hidden", !st.live.some((s) => s.state === "recording")); });
  }
  // S и api объявлены через let в app.js — видны как глобальные имена, но не как window.*
  window.__studioBoot = boot;
  const wait = () => { try { if (typeof S !== "undefined" && S && typeof api !== "undefined" && api) { window.S = S; window.api = api; boot(); return; } } catch (_) {} setTimeout(wait, 120); };
  wait();
})();
