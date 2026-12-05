// Квизы: «Английский», «Проверка», «Тест на …». Форма вопросов, живой предпросмотр кадра, привязка к каналам, очередь.
(function () {
  const esc = (t) => String(t ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const qs = (s, r = document) => r.querySelector(s);
  const qsa = (s, r = document) => [...r.querySelectorAll(s)];
  const LIMIT = { english: 6, check: 12, test: 8 };
  const OPTS = { english: 3, check: 3, test: 4 };
  const LET = { english: "abc", check: "АБВ", test: "АБВГ" };
  const PLAT_IC = { tiktok: "ti-brand-tiktok", youtube: "ti-brand-youtube", instagram: "ti-brand-instagram", vk: "ti-brand-vk" };
  const Q = { sec: localStorage.getItem("quiz.sec") || "english", init: null, drafts: {}, jobs: [], t: null, prevT: null, busy: false };

  function toast(t) { const el = qs("#toast"); if (!el) return; el.textContent = t; el.classList.remove("hidden"); clearTimeout(toast.t); toast.t = setTimeout(() => el.classList.add("hidden"), 2600); }
  async function call(name, ...args) {
    try { const r = await api[name](...args); if (r && r.error) toast(r.error); return r || {}; }
    catch (e) { console.error(e); toast("Программа не ответила, попробуй ещё раз"); return { error: String(e) }; }
  }
  const cfg = () => Q.init.settings[Q.sec];
  function draft() {
    if (!Q.drafts[Q.sec]) {
      try { Q.drafts[Q.sec] = JSON.parse(localStorage.getItem("quiz.d." + Q.sec) || "null"); } catch (_) { Q.drafts[Q.sec] = null; }
      if (!Q.drafts[Q.sec]) Q.drafts[Q.sec] = { questions: [blank()], results: ["", "", "", ""], title: "", test_name: "" };
    }
    return Q.drafts[Q.sec];
  }
  function blank() { return Q.sec === "english" ? { word: "", options: ["", "", ""], answer: 0 } : Q.sec === "check" ? { q: "", a: "", options: ["", "", ""], answer: 0 } : { q: "", options: ["", "", "", ""] }; }
  function keep() { localStorage.setItem("quiz.d." + Q.sec, JSON.stringify(draft())); }

  // --- что уйдёт в рендер ---
  function spec() {
    const d = draft(), c = cfg();
    const s = { ...c, title: d.title || "" };
    s.questions = d.questions.map((q) => {
      if (Q.sec === "check" && !c.with_options) return { q: q.q, a: q.a };
      if (Q.sec === "check") { const o = q.options.slice(); if (q.a && !o.some((x) => x.trim())) return { q: q.q, a: q.a }; return { q: q.q, a: o[q.answer] || q.a, options: o, answer: q.answer }; }
      return q;
    });
    if (Q.sec === "test") { s.results = d.results; s.test_name = d.test_name; }
    if (d._key) { s._key = d._key; s._ids = d._ids; }
    return s;
  }

  // --- разметка ---
  async function open() {
    const el = qs("#vQuiz");
    Q.init = await call("quiz_init");
    if (!Q.init.sections) { el.innerHTML = `<div class="empty"><b>Раздел не открылся</b>Перезапусти Клиппер.</div>`; return; }
    Q.jobs = Q.init.jobs || [];
    render();
  }

  function render() {
    const el = qs("#vQuiz"), I = Q.init, sec = Q.sec, c = cfg();
    const accName = (id) => (I.accounts.find((a) => a.id === id) || {}).name;
    el.innerHTML = `
      <div class="v-head"><div><h1>Квизы</h1><p>Видео-тесты для отдельных каналов. Пишешь вопросы или жмёшь «Заполнить» — Клиппер сам рисует, озвучивает таймером и звуком верного ответа и кладёт в «Клипы».</p></div></div>
      <div class="qz-secs">${Object.entries(I.sections).map(([k, s]) => {
        const ch = (I.settings[k].accounts || []).map(accName).filter(Boolean);
        return `<button class="qz-sec${k === sec ? " on" : ""}" data-sec="${k}"><i class="ti ${s.icon}"></i><b>${esc(s.name)}</b><small>${esc(s.desc)}</small>
          <span class="qz-ch">${ch.length ? `<i class="ti ti-link"></i>${esc(ch.join(", "))}` : `<i class="ti ti-link-off"></i>канал не привязан`}</span></button>`;
      }).join("")}</div>
      <div class="qz-body">
        <div class="stack">
          <div class="panel">${look()}</div>
          <div class="panel"><div class="qz-qhead"><h2>Вопросы</h2><div class="qz-tools">
            <button class="small primary" data-q="fill"><i class="ti ti-wand"></i>Заполнить автоматически</button>
            <button class="small" data-q="paste"><i class="ti ti-clipboard-text"></i>Вставить списком</button>
            <button class="small" data-q="clear"><i class="ti ti-eraser"></i>Очистить</button></div></div>
            <div class="qz-paste hidden"><textarea rows="6" placeholder="${esc(pasteHint())}"></textarea>
              <div class="qz-row"><span class="lbl">${esc(pasteHelp())}</span><button class="small primary" data-q="parse">Разобрать</button></div></div>
            <div class="qz-list">${draft().questions.map(qCard).join("")}</div>
            ${draft().questions.length < LIMIT[sec] ? `<button class="qz-add" data-q="add"><i class="ti ti-plus"></i>${draft().questions.length + 1} вопрос</button>` : ""}
          </div>
          ${sec === "test" ? `<div class="panel"><h2>Расшифровка в конце</h2><p class="lbl">Что значит, если у зрителя больше ответов А, Б, В или Г. Нужно минимум два.</p>
            ${draft().results.map((r, i) => `<label class="qz-res"><span class="qz-let t${i}">${"АБВГ"[i]}</span><input type="text" data-res="${i}" value="${esc(r)}" placeholder="Больше ${"АБВГ"[i]} — …"></label>`).join("")}</div>` : ""}
          <div class="panel">${adBlock()}</div>
          <div class="panel"><h2>Канал для публикации</h2>
            ${I.accounts.length ? `<p class="lbl">Видео этого раздела уходят только в отмеченные аккаунты. У каждого раздела — свой канал.</p>
              <div class="qz-accs">${I.accounts.map((a) => `<label class="qz-acc"><input type="checkbox" data-acc="${a.id}" ${(c.accounts || []).includes(a.id) ? "checked" : ""}><i class="ti ${PLAT_IC[a.platform] || "ti-world"}"></i>${esc(a.name)}${a.handle ? ` <small>@${esc(a.handle)}</small>` : ""}</label>`).join("")}</div>
              <div class="toggle-row"><span>Сразу ставить в план публикации<small>По расписанию аккаунта (окна и число видео в день — в «Публикации»)</small></span><button class="switch ${c.autopost ? "on" : ""}" data-sw="autopost" role="switch" aria-checked="${!!c.autopost}" aria-label="Сразу ставить в план"></button></div>`
            : `<div class="empty"><b>Аккаунтов пока нет</b>Подключи TikTok или YouTube в «Публикации», потом вернись и отметь канал для раздела.<br><button class="small" data-q="pub" style="margin-top:10px">Открыть «Публикацию»</button></div>`}
            <label class="qz-f" style="margin-top:12px"><span>Название для публикации</span><input type="text" data-d="title" value="${esc(draft().title)}" placeholder="Само придумается, например: ${esc(autoTitle())}"></label>
          </div>
        </div>
        <div class="qz-side">
          <div class="qz-phone"><img id="qzPrev" alt="Предпросмотр кадра"><div class="qz-prev-empty" id="qzPrevE">Заполни вопрос — здесь появится кадр</div></div>
          <input type="range" id="qzT" min="0" max="60" step="0.1" value="0" aria-label="Момент видео">
          <div class="lbl qz-dur" id="qzDur"></div>
          <button class="primary qz-go" data-q="go"><i class="ti ti-player-play"></i>Сделать видео</button>
          <div class="qz-batch"><span class="lbl">Или пачкой из банка вопросов, без повторов:</span>
            <div class="qz-row"><input type="number" id="qzN" min="1" max="30" value="5"><button data-q="batch"><i class="ti ti-stack-2"></i>Сделать пачку</button></div></div>
          <div class="qz-jobs" id="qzJobs"></div>
        </div>
      </div>`;
    bind(el);
    jobs();
    preview();
  }

  function look() {
    const I = Q.init, c = cfg(), sec = Q.sec;
    const timer = `<label class="qz-f"><span>Таймер на вопрос: <b id="qzTv">${c.timer}</b> с</span><input type="range" min="2" max="8" step="0.5" value="${c.timer}" data-c="timer"></label>`;
    const music = `<div class="toggle-row"><span>Фоновая музыка<small>Тихо, под звуки таймера. Берётся из раздела «Музыка»</small></span><button class="switch ${c.music ? "on" : ""}" data-sw="music" role="switch" aria-checked="${!!c.music}" aria-label="Фоновая музыка"></button></div>`;
    if (sec === "english") return `<h2>Оформление</h2>
      <div class="qz-f"><span>Уровень на экране</span><div class="chips">${I.levels.map((l) => `<button class="chip${c.level === l ? " on" : ""}" data-c="level" data-v="${l}">${l}</button>`).join("")}</div></div>
      <div class="qz-f"><span>Как спрашивать</span><div class="chips">
        <button class="chip${c.direction === "ru_en" ? " on" : ""}" data-c="direction" data-v="ru_en">«Как переводится путешествовать?» → travel</button>
        <button class="chip${c.direction === "en_ru" ? " on" : ""}" data-c="direction" data-v="en_ru">«Что значит travel?» → путешествовать</button></div></div>
      <label class="qz-f"><span>Слов в видео (для «Заполнить» и пачки): 5 слов ≈ 36 с</span><input type="number" min="3" max="7" data-c="count" value="${c.count}"></label>
      ${timer}
      <div class="qz-f"><span>Фон</span><div class="chips">
        <button class="chip${["auto", "photos"].includes(c.bg) ? " on" : ""}" data-c="bg" data-v="auto">Фото городов по кругу</button>
        ${I.videos.length ? `<button class="chip${c.bg === "video" ? " on" : ""}" data-c="bg" data-v="video">Мои видео (${I.videos.length})</button>` : ""}
        <button class="chip${c.bg === "city" ? " on" : ""}" data-c="bg" data-v="city">Нарисованный город</button></div>
        <div class="qz-photos">${I.photos.map((p) => `<div class="qz-ph"><img src="${esc(p.url)}" alt=""><button class="icon-btn" data-ph-del="${esc(p.id)}" aria-label="Убрать фото" title="Убрать"><i class="ti ti-x"></i></button></div>`).join("")}
          <button class="qz-ph add" data-q="photo" aria-label="Добавить фото"><i class="ti ti-photo-plus"></i></button></div>
        <small class="lbl">Каждое следующее видео берёт другое фото, пока не пройдут все. Видео-фоны добавляются в «Футажи → Фон для квизов».</small></div>
      ${music}`;
    if (sec === "check") return `<h2>Оформление</h2>
      <div class="qz-f"><span>Тема (для «Заполнить» и подписи на карточке)</span><div class="chips">${I.topics.check.map((t) => `<button class="chip${c.topic === t.name ? " on" : ""}" data-c="topic" data-v="${esc(t.name)}">${esc(t.name)} <b>${t.count}</b></button>`).join("")}
        <button class="chip${c.topic === "Микс" ? " on" : ""}" data-c="topic" data-v="Микс">Микс</button></div></div>
      <div class="grid2"><label class="qz-f"><span>Надпись сверху (имя канала)</span><input type="text" data-c="brand" value="${esc(c.brand || "")}" maxlength="28"></label>
        <label class="qz-f"><span>Вопросов в видео (8 ≈ 42 с)</span><input type="number" min="3" max="12" data-c="count" value="${c.count}"></label></div>
      ${timer}
      <div class="toggle-row"><span>Показывать 3 варианта ответа<small>Иначе — вопрос, таймер и сразу верный ответ, как в примере</small></span><button class="switch ${c.with_options ? "on" : ""}" data-sw="with_options" role="switch" aria-checked="${!!c.with_options}" aria-label="Варианты ответа"></button></div>
      ${music}`;
    return `<h2>Оформление</h2>
      <label class="qz-f"><span>Название теста (на первом экране)</span><input type="text" data-d="test_name" value="${esc(draft().test_name || "")}" placeholder="Например: Тест на человечность: ты человек или робот?"></label>
      <div class="qz-f"><span>Готовые тесты — нажми, чтобы подставить целиком</span><div class="chips">${I.topics.test.map((t) => `<button class="chip" data-ready="${esc(t.name)}">${esc(t.name)}</button>`).join("")}</div></div>
      <label class="qz-f"><span>Надпись сверху (имя канала)</span><input type="text" data-c="brand" value="${esc(cfg().brand || "")}" maxlength="28"></label>
      ${timer}${music}`;
  }

  function adBlock() {
    const c = cfg(), name = (c.ad_file || "").split(/[\\/]/).pop();
    return `<div class="toggle-row" style="border:0;padding-top:0"><span><b style="font-size:15px">Реклама в середине ролика</b><small>Кадр замирает на стыке вопросов ближе к середине (не раньше 12-й секунды), поверх — твой баннер, потом ролик идёт дальше</small></span>
      <button class="switch ${c.ad_on ? "on" : ""}" data-sw="ad_on" role="switch" aria-checked="${!!c.ad_on}" aria-label="Реклама в середине"></button></div>
      ${c.ad_on ? `<div class="qz-row" style="margin:8px 0"><span class="lbl">${name ? `<i class="ti ti-file"></i> ${esc(name)}` : "Файл не выбран: картинка, гифка или видео"}</span><button class="small" data-q="adpick"><i class="ti ti-upload"></i>${name ? "Заменить" : "Выбрать файл"}</button></div>
      <div class="grid2"><label class="qz-f"><span>Сколько секунд (для картинки): <b>${c.ad_seconds}</b></span><input type="range" min="2" max="10" step="0.5" value="${c.ad_seconds}" data-c="ad_seconds"></label>
        <label class="qz-f"><span>Размер: <b>${c.ad_size}%</b></span><input type="range" min="40" max="100" step="2" value="${c.ad_size}" data-c="ad_size"></label></div>
      <label class="qz-f"><span>Пометка рекламы (необязательно)</span><input type="text" data-c="ad_label" value="${esc(c.ad_label || "")}" maxlength="200" placeholder="Реклама. Рекламодатель, erid: ..."></label>` : ""}`;
  }

  function qCard(q, i) {
    const sec = Q.sec, c = cfg();
    const del = draft().questions.length > 1 ? `<button class="icon-btn" data-qdel="${i}" aria-label="Удалить вопрос" title="Удалить"><i class="ti ti-trash"></i></button>` : "";
    const opts = (n, radio) => `<div class="qz-opts">${Array.from({ length: n }, (_, j) => `<label class="qz-opt${radio && q.answer === j ? " ok" : ""}">
        ${radio ? `<input type="radio" name="ans${i}" data-ans="${i}" value="${j}" ${q.answer === j ? "checked" : ""} aria-label="Верный ответ ${LET[sec][j]}">` : ""}
        <span class="qz-let t${j}">${LET[sec][j]}</span><input type="text" data-qi="${i}" data-o="${j}" value="${esc((q.options || [])[j] || "")}" placeholder="${radio ? (j === 0 ? "вариант (кружок — верный)" : "вариант") : j < 2 ? "вариант" : "вариант (можно пусто)"}"></label>`).join("")}</div>`;
    let body = "";
    if (sec === "english") body = `<input type="text" class="qz-main" data-qi="${i}" data-k="word" value="${esc(q.word)}" placeholder="${c.direction === "en_ru" ? "слово по-английски, например travel" : "слово по-русски, например путешествовать"}">${opts(3, true)}`;
    else if (sec === "check") body = `<input type="text" class="qz-main" data-qi="${i}" data-k="q" value="${esc(q.q)}" placeholder="Вопрос, например: Столица Австралии?">
      ${c.with_options ? opts(3, true) : `<input type="text" class="qz-ans" data-qi="${i}" data-k="a" value="${esc(q.a)}" placeholder="Верный ответ, например: Канберра">`}`;
    else body = `<input type="text" class="qz-main" data-qi="${i}" data-k="q" value="${esc(q.q)}" placeholder="Вопрос, например: Друзья зовут гулять в 2 ночи. Ты:">${opts(4, false)}`;
    return `<div class="qz-q"><div class="qz-qn"><b>${i + 1} вопрос${sec === "check" ? ` <small>${diff(i)}</small>` : ""}</b>${del}</div>${body}</div>`;
  }
  function diff(i) { const n = draft().questions.length, f = i / Math.max(1, n - 1); return f < 0.3 ? "лёгкий" : f < 0.7 ? "средний" : i === n - 1 ? "эксперт" : "сложный"; }
  function pasteHint() {
    return { english: "путешествовать | stay, sleep, *travel\nздание — building\nбыстро — quickly", check: "Столица Австралии? — Канберра\nСамая длинная река? | *Нил | Амазонка | Волга", test: "Друзья зовут гулять в 2 ночи. Ты: | Уже одеваюсь | Сплю | Организую сам\nА: Душа компании\nБ: Мудрый интроверт\nВ: Лидер" }[Q.sec];
  }
  function pasteHelp() {
    return { english: "Строка — вопрос. Звёздочка * отмечает верный. «слово — перевод»: два неверных Клиппер подберёт сам.", check: "«Вопрос — ответ» или «Вопрос | *верный | неверный | неверный».", test: "«Вопрос | вариант | вариант…», строки «А: …» — расшифровка." }[Q.sec];
  }
  function autoTitle() {
    const n = draft().questions.length, c = cfg();
    if (Q.sec === "english") return `Переведёшь ${n} слова, если твой уровень ${c.level}?`;
    if (Q.sec === "check") return `Тест по теме «${c.topic}»: дойдёшь до ${n} вопроса?`;
    return "Тест: " + (draft().test_name || "кто ты?");
  }

  // --- события формы ---
  function bind(el) {
    qsa("[data-sec]", el).forEach((b) => b.onclick = () => { Q.sec = b.dataset.sec; localStorage.setItem("quiz.sec", Q.sec); render(); });
    qsa("[data-c][data-v]", el).forEach((b) => b.onclick = () => setCfg(b.dataset.c, b.dataset.v, true));
    qsa("input[data-c]", el).forEach((inp) => inp.oninput = () => {
      const v = inp.type === "range" || inp.type === "number" ? Number(inp.value) : inp.value;
      if (inp.dataset.c === "timer") qs("#qzTv").textContent = v;
      setCfg(inp.dataset.c, v, inp.dataset.c === "count");
    });
    qsa("[data-sw]", el).forEach((b) => b.onclick = () => setCfg(b.dataset.sw, !cfg()[b.dataset.sw], true));
    qsa("[data-acc]", el).forEach((cb) => cb.onchange = () => {
      const set = new Set(cfg().accounts || []); cb.checked ? set.add(cb.dataset.acc) : set.delete(cb.dataset.acc);
      setCfg("accounts", [...set], false); qsa(".qz-sec.on .qz-ch", el).forEach((x) => x.innerHTML = set.size ? `<i class="ti ti-link"></i>${esc([...set].map((id) => (Q.init.accounts.find((a) => a.id === id) || {}).name).join(", "))}` : `<i class="ti ti-link-off"></i>канал не привязан`);
    });
    qsa("input[data-qi]", el).forEach((inp) => inp.oninput = () => {
      const q = draft().questions[+inp.dataset.qi];
      if (inp.dataset.o !== undefined) { q.options = q.options || []; q.options[+inp.dataset.o] = inp.value; } else q[inp.dataset.k] = inp.value;
      delete draft()._key; changed();
    });
    qsa("input[data-ans]", el).forEach((r) => r.onchange = () => {
      const q = draft().questions[+r.dataset.ans]; q.answer = +r.value;
      qsa(`input[name="ans${r.dataset.ans}"]`, el).forEach((x) => x.closest(".qz-opt").classList.toggle("ok", x.checked)); changed();
    });
    qsa("input[data-res]", el).forEach((inp) => inp.oninput = () => { draft().results[+inp.dataset.res] = inp.value; changed(); });
    qsa("input[data-d]", el).forEach((inp) => inp.oninput = () => { draft()[inp.dataset.d] = inp.value; changed(); });
    qsa("[data-qdel]", el).forEach((b) => b.onclick = () => { draft().questions.splice(+b.dataset.qdel, 1); keep(); render(); });
    qsa("[data-ph-del]", el).forEach((b) => b.onclick = async () => { await call("quiz_photo_remove", b.dataset.phDel); Q.init.photos = Q.init.photos.filter((p) => p.id !== b.dataset.phDel); render(); });
    qsa("[data-ready]", el).forEach((b) => b.onclick = () => fill({ test_name: b.dataset.ready }));
    qsa("[data-q]", el).forEach((b) => b.onclick = () => act(b.dataset.q, b));
    const t = qs("#qzT", el); t.oninput = () => { Q.prevT = +t.value; preview(80); };
  }
  function changed() { keep(); preview(); }
  async function setCfg(k, v, rerender) {
    cfg()[k] = v;
    await call("quiz_save", Q.sec, { [k]: v });
    if (rerender) render(); else preview();
  }
  async function fill(extra = {}) {
    const c = cfg();
    const r = await call("quiz_autofill", Q.sec, { ...c, ...extra });
    if (r.error) return;
    const d = draft();
    d.questions = r.questions.map((q) => Q.sec === "check" ? { q: q.q, a: q.a, options: q.options || [q.a, "", ""], answer: q.answer || 0 } : { ...q, options: (q.options || []).concat(["", "", "", ""]).slice(0, OPTS[Q.sec]) });
    if (r._key) { d._key = r._key; d._ids = r._ids; } else delete d._key;
    if (Q.sec === "test") { d.results = (r.results || []).concat(["", "", "", ""]).slice(0, 4); d.test_name = r.test_name; }
    Q.prevT = null; keep(); render();
    toast("Заполнено из банка. Поправь что хочешь и жми «Сделать видео»");
  }
  async function act(a, b) {
    const el = qs("#vQuiz"), d = draft();
    if (a === "add") { d.questions.push(blank()); keep(); render(); qsa(".qz-main", el).pop()?.focus(); return; }
    if (a === "clear") { d.questions = [blank()]; d.results = ["", "", "", ""]; d.title = ""; delete d._key; keep(); render(); return; }
    if (a === "fill") return fill();
    if (a === "paste") { qs(".qz-paste", el).classList.toggle("hidden"); qs(".qz-paste textarea", el).focus(); return; }
    if (a === "parse") {
      const r = await call("quiz_parse", Q.sec, qs(".qz-paste textarea", el).value);
      if (!r.questions || !r.questions.length) { toast("Не нашёл вопросов. Посмотри пример в поле"); return; }
      d.questions = r.questions.slice(0, LIMIT[Q.sec]).map((q) => Q.sec === "check" ? { q: q.q, a: q.a, options: (q.options || [q.a, "", ""]).concat(["", ""]).slice(0, 3), answer: q.answer || 0 } : { ...q, options: (q.options || []).concat(["", "", "", ""]).slice(0, OPTS[Q.sec]) });
      if (Q.sec === "check" && r.questions.some((q) => q.options)) { cfg().with_options = true; await call("quiz_save", "check", { with_options: true }); }
      if (r.results && r.results.length) d.results = r.results.concat(["", "", "", ""]).slice(0, 4);
      delete d._key; keep(); render(); toast(`Вопросов: ${d.questions.length}`); return;
    }
    if (a === "photo") { const r = await call("quiz_photo_add"); if (r.ok) { Q.init.photos.push(r.photo); render(); } return; }
    if (a === "adpick") { const r = await call("quiz_ad_pick", Q.sec); if (r.settings) { Q.init.settings = r.settings; render(); } return; }
    if (a === "pub") { qs('.rail-btn[data-view="pub"]').click(); return; }
    if (a === "go") {
      b.disabled = true;
      const r = await call("quiz_render", Q.sec, spec());
      b.disabled = false;
      if (r.job) { upsert(r.job); toast("Собираю видео — секунд 10–20"); if (d._key) { delete d._key; keep(); } }
      return;
    }
    if (a === "batch") {
      const n = Math.max(1, Math.min(30, +qs("#qzN", el).value || 1));
      const r = await call("quiz_batch", Q.sec, spec(), n);
      (r.jobs || []).forEach(upsert);
      if (r.jobs && r.jobs.length) toast(`В очереди: ${r.jobs.length}. Каждое со своими вопросами и фоном`);
    }
  }

  // --- предпросмотр ---
  function preview(delay = 450) {
    clearTimeout(Q.t);
    Q.t = setTimeout(async () => {
      const r = await api.quiz_preview(Q.sec, spec(), Q.prevT).catch(() => ({}));
      const img = qs("#qzPrev"), e = qs("#qzPrevE"), dur = qs("#qzDur"), sl = qs("#qzT");
      if (!img) return;
      if (r.image) {
        img.src = r.image; img.classList.add("on"); e.classList.add("hidden");
        sl.max = r.duration; if (Q.prevT === null) sl.value = 0;
        const n = draft().questions.length;
        const warn = r.duration < 30 ? " · коротко: добавь вопрос (нужно 30–45 с)" : r.duration > 46 ? " · длинно: убери вопрос (нужно 30–45 с)" : " · длина в норме";
        dur.textContent = `Длина видео: ${r.duration} с · вопросов: ${n}${warn}`;
      } else { img.classList.remove("on"); e.classList.remove("hidden"); dur.textContent = ""; }
    }, delay);
  }

  // --- очередь ---
  function upsert(j) {
    const i = Q.jobs.findIndex((x) => x.id === j.id);
    if (i >= 0) Q.jobs[i] = j; else Q.jobs.unshift(j);
    jobs();
  }
  function jobs() {
    const box = qs("#qzJobs"); if (!box) return;
    const list = Q.jobs.slice(0, 12);
    box.innerHTML = list.length ? `<h2>Готовые и в работе</h2>` + list.map((j) => `<div class="qz-job ${j.state}">
      ${j.thumb_url && j.state === "done" ? `<img src="${esc(j.thumb_url)}" alt="">` : `<span class="qz-jic"><i class="ti ${j.state === "error" ? "ti-alert-triangle" : "ti-loader-2"}"></i></span>`}
      <div class="qz-jb"><b>${esc(j.title)}</b><small>${esc(Q.init.sections[j.section].name)} · ${j.state === "error" ? esc(j.error || j.text) : esc(j.text)}</small>
        ${j.state === "rendering" || j.state === "queued" ? `<div class="bar"><div style="width:${Math.round((j.progress || 0) * 100)}%"></div></div>` : ""}</div>
      ${j.state === "done" ? `<div class="qz-ja"><button class="small icon-btn" data-open="${esc(j.file)}" aria-label="Открыть видео" title="Открыть"><i class="ti ti-player-play"></i></button><button class="small icon-btn" data-reveal="${esc(j.file)}" aria-label="Показать в папке" title="Показать в папке"><i class="ti ti-folder"></i></button></div>` : ""}
    </div>`).join("") : "";
    qsa("[data-open]", box).forEach((b) => b.onclick = () => api.open_path(b.dataset.open));
    qsa("[data-reveal]", box).forEach((b) => b.onclick = () => api.reveal(b.dataset.reveal));
  }

  function onJob(j) {
    if (!j) return;
    upsert(j);
    if (j.state === "done") { toast("Видео готово: " + j.title); const c = qs("#railLib"); if (c) c.textContent = (+c.textContent || 0) + 1; }
  }
  window.KlipperQuiz = { open, onJob };
})();
