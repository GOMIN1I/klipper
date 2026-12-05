const $ = (id) => document.getElementById(id);
let api = null;
let S = null;          // current settings
let busyMode = null;   // tab whose cut is running now (null: none)
let queueItems = [];   // cuts waiting their turn: {id, label, mode}
// What each tab's running cut has shown so far, to restore it when switching back to that tab.
const live = { twitch: null, video: null };
let lastFolder = null;
let autostart = false;

// Settings both tabs have; the YouTube-video tab keeps its own copy as "v_" + name (clipper/settings.py PER_TAB).
const PER_TAB = ["sliders", "skip_casino", "censor", "sub_position", "sub_color", "sub_font", "sub_size", "sub_shift",
                 "output_dir", "no_repeat", "top_mode", "top_text", "top_size", "top_shift", "caption_color", "title_font",
                 "keywords", "ad_on", "ad_file", "ad_seconds", "ad_speed", "ad_size", "ad_x", "ad_y", "ad_back", "ad_sound",
                 "ad_volume", "ad_label", "ad_when", "ad_after", "fx_hue", "fx_hue_max", "fx_zoom", "fx_zoom_max", "fx_tilt", "fx_tilt_max",
                 "fx_grain", "fx_grain_amount", "fx_vignette", "fx_sharpen", "fx_border", "fx_border_color", "fx_border_width",
                 "fx_progress", "fx_progress_color", "fx_progress_pos", "fx_particles",
                 "anim", "anim_file", "anim_text", "anim_palette", "anim_sound", "anim_logo"];
const K = (name) => (S.mode === "video" && PER_TAB.includes(name) ? "v_" + name : name);
const TAB_NAMES = { twitch: "Стрим: Twitch, Kick", video: "Видео: VK, YouTube" };

const TAGS = { "стрельба": "gun", "смех": "laugh", "чат": "chat", "крик": "shout", "громкость": "shout", "момент": "chat",
               "крики": "shout", "удары": "gun", "слова": "chat", "восклицания": "gun" };

function hms(s) {
  s = Math.floor(s);
  return `${Math.floor(s / 3600)}:${String(Math.floor(s % 3600 / 60)).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}`;
}

function clipsWord(n) {
  if (n % 10 === 1 && n % 100 !== 11) return `${n} клип`;
  if (n % 10 >= 2 && n % 10 <= 4 && (n % 100 < 12 || n % 100 > 14)) return `${n} клипа`;
  return `${n} клипов`;
}

function isBusy() { return busyMode === S.mode; }

// The main button: start; stop the cut of this tab; or queue up behind the other tab's cut.
function renderGo() {
  const here = isBusy(), other = busyMode && !here;
  $("go").textContent = here ? "Остановить" : other ? "В очередь" : "Сделать клипы";
  $("go").classList.toggle("stop", here);
  $("addQueue").classList.toggle("hidden", !here);
}

function renderQueue() {
  $("queue").classList.toggle("hidden", !queueItems.length);
  $("footQueue").classList.toggle("hidden", !queueItems.length);
  $("footQueue").lastElementChild.textContent = `В очереди: ${queueItems.length}`;
  $("queueList").innerHTML = "";
  queueItems.forEach((q) => {
    const row = document.createElement("div");
    row.className = "q-item";
    const m = /^(youtube|twitch|kick|vk)(?:video)?\.(?:com|tv|ru)\//.exec(q.label);
    const icon = m ? "brand-" + m[1] : "movie";
    row.innerHTML = `<i class="ti ti-${icon}"></i><span class="q-label"></span>`
      + (q.mode !== S.mode ? `<span class="q-tab">${TAB_NAMES[q.mode]}</span>` : "")
      + `<button class="icon-btn" title="Убрать из очереди" aria-label="Убрать из очереди"><i class="ti ti-x"></i></button>`;
    row.querySelector(".q-label").textContent = q.label;
    row.querySelector("button").onclick = async () => setQueue(await api.remove_queued(q.id));
    $("queueList").appendChild(row);
  });
}

function setQueue(q) {
  queueItems = q.items;
  busyMode = q.busy_mode;
  renderGo(); renderQueue(); renderResultsHead();
}

// Start a cut of `source` (or put it in the queue); asks first if it would replace clips made before.
async function startCut(source, replaceOk = false) {
  $("err").textContent = ""; $("note").textContent = "";
  const span = rangeSpan();
  if (span === false) { showError("Проверь время отрезка: " + ($("rangeHint").textContent || "оно указано неверно")); return false; }
  const res = await api.start(source, S.mode, replaceOk, span);
  if (res.error) { showError(res.error, !!res.limit); return false; }
  if (res.confirm) {
    const parts = S.mode === "video" && S.v_cut === "parts";
    const ok = await ask("Заменить старые клипы?",
      `Это видео уже нарезано: ${clipsWord(res.confirm)}. Новые клипы заменят их, а старые уйдут в Корзину, оттуда их можно вернуть.`
      + (parts ? "" : " Чтобы оставить старые и добавить к ним новые моменты, включи в настройках «Не повторять моменты»."),
      "Заменить");
    return ok ? startCut(source, true) : false;
  }
  if (res.queued) {
    $("note").textContent = "Добавлено в очередь: нарежется, когда закончится текущая нарезка";
    $("source").value = "";
  }
  return true;
}

function timeLeft(sec) {
  if (sec == null || sec <= 0) return "";
  if (sec < 60) return "меньше минуты";
  const m = Math.round(sec / 60);
  if (m < 60) return `≈ ${m} мин`;
  return `≈ ${Math.floor(m / 60)} ч ${m % 60} мин`;
}

function setProgress(text, frac, eta) {
  $("progress").classList.remove("hidden");
  $("pText").textContent = text;
  if (frac != null) {
    const pct = Math.round(frac * 100);
    const left = frac < 1 ? timeLeft(eta) : "";
    $("pPct").textContent = left ? `${pct}% · осталось ${left}` : `${pct}%`;
    $("pBar").style.width = pct + "%";
  }
}

function clearClips() {
  $("grid").innerHTML = "";
  $("rateSort").classList.add("hidden");
  $("resultsHead").classList.add("hidden");
  $("empty").classList.remove("hidden");
}

const GRADE_TAG = { top: "laugh", ok: "shout", skip: "skip" };
const esc = (t) => String(t ?? "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/"/g, "&quot;");

// Результат самопроверки клипа по чек-листу (engine/qa.py): зелёная галочка или список замечаний.
function qaBadge(c) {
  const q = c.qa;
  if (!q) return "";
  if (q.ok) return ` · <span class="qa ok" title="Клип прошёл чек-лист: название, футаж, кадр, звук, субтитры">✓ проверен</span>`;
  const bad = (q.checks || []).filter((x) => !x.ok).map((x) => `${x.name}: ${x.detail}`).join("\n");
  return ` · <span class="qa bad" title="${esc(bad)}">⚠ ${q.failed.length}</span>`;
}

function clipCard(c) {
  const reason = (c.why || "момент").split(",")[0].trim();
  const rated = c.rating != null;  // «Всё видео по частям»: how worth posting the part is
  const el = document.createElement("div");
  el.className = "clip";
  if (rated) { el.dataset.rating = c.rating; el.dataset.part = c.part || 0; }
  el.dataset.start = c.start ?? c.t ?? 0;
  el.dataset.score = c.score || 0;
  const tip = rated ? `Оценка ${c.rating} из 10: ${c.why}` : "";
  el.innerHTML = `
    <div class="thumb" title="${esc((c.text || "").slice(0, 300))}">
      ${c.thumb ? `<img src="${c.thumb}" alt="">` : ""}
      ${rated ? `<span class="rate ${c.grade}" title="${esc(tip)}">${c.rating}</span>` : ""}
      <div class="play"><i class="ti ti-player-play"></i></div>
    </div>
    <div class="clip-meta">
      ${rated ? `<span class="tag ${GRADE_TAG[c.grade] || "chat"}" title="${esc(tip)}">${esc(c.verdict)}</span>`
              : `<span class="tag ${TAGS[reason] || "chat"}">${reason}</span>`}
      <span class="clip-actions">
        ${c.editable ? `<button class="icon-btn edit" title="Изменить: начало, конец, надписи" aria-label="Изменить клип"><i class="ti ti-pencil"></i></button>` : ""}
        ${c.link ? `<button class="icon-btn link" title="${SITES[c.site]}" aria-label="${SITES[c.site]}"><i class="ti ti-brand-${c.site}"></i></button>` : ""}
        <button class="icon-btn folder" title="Показать в папке" aria-label="Показать в папке"><i class="ti ti-folder"></i></button>
        <button class="icon-btn del" title="Удалить клип" aria-label="Удалить клип"><i class="ti ti-trash"></i></button>
      </span>
    </div>
    <span class="clip-time">${rated && c.part ? `Часть ${c.part} · ` : ""}${hms(c.start ?? c.t)} · ${c.length} с${qaBadge(c)}</span>
    ${rated ? `<span class="clip-why" title="${esc(tip)}">${esc(c.why)}</span>` : ""}`;
  el.querySelector(".thumb").onclick = () => api.open_path(c.file);
  el.querySelector(".folder").onclick = () => api.reveal(c.file);
  if (c.link) el.querySelector(".link").onclick = () => api.open_url(c.link);
  if (c.editable) el.querySelector(".edit").onclick = () => openEdit(c, el);
  el.querySelector(".del").onclick = () => deleteClip(c, el);
  return el;
}

const SITES = { twitch: "Открыть этот момент на Twitch", kick: "Открыть этот момент на Kick",
  youtube: "Открыть этот момент на YouTube", vk: "Открыть этот момент в VK Видео" };

async function deleteClip(c, el) {
  if (!await ask("Удалить клип?", "Файл уйдёт в Корзину, оттуда его можно вернуть. "
                 + "Этот момент программа больше не будет нарезать, если включено «Не повторять моменты».", "Удалить")) return;
  const res = await api.delete_clip(c.file);
  if (res.error) { $("err").textContent = res.error; return; }
  el.remove();
  if (!$("grid").children.length) clearClips();
  refreshHistory();
}

// --- a question with two answers (replaces confirm(), which looks foreign in the window) ---------

let askDone = null;

function ask(title, text, yes, no = "Отмена") {
  $("askTitle").textContent = title;
  $("askText").textContent = text;
  $("askYes").textContent = yes;
  $("askNo").textContent = no;
  $("askModal").classList.remove("hidden");
  $("askYes").focus();
  return new Promise((resolve) => { askDone = resolve; });
}

function answer(v) {
  $("askModal").classList.add("hidden");
  if (askDone) { const f = askDone; askDone = null; f(v); }
}
$("askYes").onclick = () => answer(true);
$("askNo").onclick = () => answer(false);
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && !$("askModal").classList.contains("hidden")) answer(false);
});

// --- updates: the banner under the header + «Обновления» in Settings → Общее --------------------

let upd = { state: "idle" }, updInfo = { enabled: false, version: "", auto: true }, updHidden = "";

function mb(bytes) {
  const v = (bytes || 0) / 1048576;
  return v < 10 ? v.toFixed(1).replace(".", ",") + " МБ" : Math.round(v) + " МБ";
}

function renderUpdate() {
  const s = upd.state, v = upd.version;
  const show = ["downloading", "ready", "full"].includes(s) || (s === "error" && v);
  $("updBar").classList.toggle("hidden", !show || updHidden === s + v);
  $("updBarWrap").classList.toggle("hidden", s !== "downloading");
  $("updNotes").classList.toggle("hidden", !upd.notes);
  $("updGo").classList.toggle("hidden", !["ready", "full", "error"].includes(s));
  $("updIcon").className = "ti upd-icon ti-" + (s === "ready" ? "circle-check" : s === "error" ? "alert-triangle" : "download");
  if (s === "downloading") {
    $("updTitle").textContent = `Скачиваю новую версию ${v}`;
    $("updSub").textContent = `${Math.round((upd.frac || 0) * 100)}% · ${mb(upd.done)} из ${mb(upd.size)} · можно работать дальше`;
    $("updProg").style.width = Math.round((upd.frac || 0) * 100) + "%";
  } else if (s === "ready") {
    $("updTitle").textContent = `Новая версия ${v} готова`;
    $("updSub").textContent = "Установится сама при следующем запуске, или нажми «Перезапустить»";
    $("updGo").textContent = "Перезапустить";
  } else if (s === "full") {
    $("updTitle").textContent = `Вышла версия ${v}`;
    $("updSub").textContent = "Её нужно скачать заново целиком: настройки и клипы останутся";
    $("updGo").textContent = "Скачать";
  } else if (s === "error") {
    $("updTitle").textContent = `Не получилось скачать версию ${v}`;
    $("updSub").textContent = upd.error || "";
    $("updGo").textContent = "Повторить";
  }
  // Settings → Общее
  $("updSw").classList.toggle("on", !!S.update_check);
  $("updVer").textContent = `Сейчас: Клиппер ${updInfo.version}`;
  const fv = $("footVer");
  fv.textContent = !updInfo.version ? "" : `Клиппер ${updInfo.version} · ` + (
    s === "checking" ? "проверяю…"
    : s === "none" ? "последняя версия ✓"
    : s === "downloading" ? `скачиваю ${Math.round((upd.frac || 0) * 100)}%`
    : s === "ready" ? `версия ${v} готова, перезапустить`
    : s === "full" ? `вышла ${v}, скачать`
    : s === "error" ? "ошибка, повторить"
    : "проверить обновления");
  fv.disabled = !updInfo.enabled || s === "checking" || s === "downloading";
  fv.classList.toggle("upd-ready", s === "ready" || s === "full");
  $("updCheck").disabled = !updInfo.enabled || s === "checking" || s === "downloading";
  const st = $("updState");
  st.classList.toggle("err", s === "error");
  st.textContent = !updInfo.enabled ? "Обновления работают в программе, установленной из архива"
    : s === "checking" ? "Проверяю…"
    : s === "none" ? "У тебя последняя версия" + (upd.checked ? `, проверено в ${new Date(upd.checked * 1000).toLocaleTimeString("ru-RU", { hour: "2-digit", minute: "2-digit" })}` : "")
    : s === "downloading" ? `Скачиваю версию ${v}: ${Math.round((upd.frac || 0) * 100)}%`
    : s === "ready" ? `Версия ${v} скачана и установится при следующем запуске`
    : s === "full" ? `Вышла версия ${v}, её нужно скачать заново`
    : s === "error" ? (upd.error || "Ошибка")
    : "";
}

async function initUpdate() {
  updInfo = await api.update_info();
  upd = updInfo.upd || upd;
  renderUpdate();
}

$("updHide").onclick = () => { updHidden = upd.state + upd.version; renderUpdate(); };
$("updNotes").onclick = async () => {
  const ready = upd.state === "ready";
  const go = await ask(`Что нового в версии ${upd.version}`, upd.notes, ready ? "Перезапустить" : "Понятно",
    ready ? "Позже" : "Закрыть");
  if (go && ready) restartForUpdate();
};
$("updGo").onclick = () => {
  if (upd.state === "ready") restartForUpdate();
  else if (upd.state === "full") api.open_url(upd.page);
  else if (upd.state === "error") api.update_check();
};
function checkUpdates() {
  if (upd.state === "ready") return restartForUpdate();
  if (upd.state === "full") return api.open_url(upd.page);
  upd = { state: "checking" };        // сразу показываем «проверяю», не дожидаясь ответа
  renderUpdate();
  return api.update_check().then((r) => { if (r && r.error) { upd = { state: "error", error: r.error }; renderUpdate(); } });
}
$("updCheck").onclick = checkUpdates;
$("footVer").onclick = checkUpdates;
$("updSw").onclick = async () => { await save({ update_check: !S.update_check }); renderUpdate(); };

async function restartForUpdate() {
  if (busyMode || queueItems.length) {
    const ok = await ask("Перезапустить сейчас?",
      "Сейчас идёт нарезка: она остановится, уже готовые клипы сохранятся. Можно не перезапускать: обновление установится само при следующем запуске.",
      "Перезапустить", "Подождать");
    if (!ok) return;
  }
  const r = await api.update_restart();
  if (r.error) { upd = { ...upd, state: "error", error: r.error }; renderUpdate(); }
}

// --- «Сообщить о проблеме»: a report file on the Desktop + the author's contact -------------------

let support = null;

function contactIcon(url) {
  return /t\.me|telegram/i.test(url) ? "brand-telegram" : /discord/i.test(url) ? "brand-discord"
    : /vk\.com/i.test(url) ? "brand-vk" : /^mailto:/i.test(url) ? "mail" : "message-circle";
}

async function openHelp() {
  if (!support) support = await api.support_info();
  const c = support.contact || {};
  $("helpContact").classList.toggle("hidden", !c.label);
  $("helpWhere").textContent = c.label ? "" : " любым удобным способом";
  $("helpLabel").textContent = c.label || "";
  $("helpOpen").querySelector(".ti").className = "ti ti-" + contactIcon(c.url || "");
  $("helpVer").textContent = `Клиппер ${support.version}`;
  $("helpOk").textContent = ""; $("helpErr").textContent = "";
  if (!$("checkList").children.length) {
    const last = await api.selfcheck_last();
    if (last && last.steps) renderCheck(last);
  }
  $("helpModal").classList.remove("hidden");
}

// --- самопроверка: ✅/⚠️/❌ по шагам с подсказкой, что делать -----------------------------------
const CHECK_ICON = { ok: "circle-check", warn: "alert-triangle", fail: "circle-x" };
function renderCheck(res) {
  const ul = $("checkList");
  ul.innerHTML = "";
  for (const st of res.steps || []) {
    const li = document.createElement("li");
    li.className = "st-" + st.status;
    const i = document.createElement("i");
    i.className = "ti ti-" + CHECK_ICON[st.status];
    const d = document.createElement("div");
    const b = document.createElement("b"); b.textContent = st.name + ": ";
    const det = document.createElement("span"); det.className = "det"; det.textContent = st.detail;
    d.append(b, det);
    if (st.fix && st.status !== "ok") {
      const f = document.createElement("span"); f.className = "fix"; f.textContent = "→ " + st.fix; d.append(f);
    }
    li.append(i, d);
    ul.appendChild(li);
  }
  const bad = (res.steps || []).filter((x) => x.status === "fail").length;
  const warn = (res.steps || []).filter((x) => x.status === "warn").length;
  $("checkNow").textContent = res.time ? `Проверено ${res.time}: ` +
    (bad ? `проблем — ${bad}` : warn ? `всё работает, замечаний — ${warn}` : "всё в порядке") : "";
}
$("checkRun").onclick = async () => {
  $("checkRun").disabled = true; $("checkList").innerHTML = ""; $("checkNow").textContent = "Проверяю…";
  const r = await api.selfcheck(true);
  $("checkRun").disabled = false;
  if (r.error) { $("checkNow").textContent = r.error; return; }
  renderCheck(r);
};
$("helpText").onclick = async () => {
  const r = await api.report_text();
  if (r.error) { $("helpErr").textContent = r.error; return; }
  try { await navigator.clipboard.writeText(r.text); $("helpOk").textContent = "Текст скопирован — вставь его в сообщение"; }
  catch { await api.copy_text(r.text); $("helpOk").textContent = "Текст скопирован — вставь его в сообщение"; }
};
$("helpBtn").onclick = openHelp;
$("helpBtn2").onclick = openHelp;
$("helpClose").onclick = () => $("helpModal").classList.add("hidden");
$("helpMake").onclick = async () => {
  $("helpMake").disabled = true; $("helpOk").textContent = "Собираю: проверяю систему, это до минуты…"; $("helpErr").textContent = "";
  const r = await api.make_report($("helpNote").value);
  $("helpMake").disabled = false;
  if (!r.error) { const last = await api.selfcheck_last(); if (last && last.steps) renderCheck(last); }
  $("helpOk").textContent = r.error ? "" : `Готово: «${r.name}» в папке «${r.where}», папка уже открыта`;
  $("helpErr").textContent = r.error || "";
};
$("helpOpen").onclick = () => { if (support.contact.url) api.open_url(support.contact.url); };
$("helpCopy").onclick = async () => {
  const c = support.contact;
  try { await navigator.clipboard.writeText(c.url || c.label); $("helpOk").textContent = "Контакт скопирован"; }
  catch { $("helpOk").textContent = c.url || c.label; }
};

// --- Mac-версия: всё открыто, без ключей и лимитов ---------------------------------------
let lic = { full: true };
function renderLicense() {}
function openKey() {}
function freeNote() {}

// An error the user can't fix: offer the report right under it.
function showError(text, limit = false) {
  $("err").textContent = text;
  if (limit) {
    const b = document.createElement("button");
    b.className = "small primary err-report";
    b.innerHTML = '<i class="ti ti-key"></i>Полная версия';
    b.onclick = openKey;
    $("err").appendChild(b);
  }
  if (!limit) {    // любая ошибка — сразу путь к отчёту, а не только «Что-то пошло не так»
    const b = document.createElement("button");
    b.className = "small err-report";
    b.innerHTML = '<i class="ti ti-lifebuoy"></i>Сообщить о проблеме';
    b.onclick = openHelp;
    $("err").appendChild(b);
  }
}

// --- earlier cuts of this tab ---------------------------------------------------------------

let histSeq = 0;

async function refreshHistory() {
  const seq = ++histSeq;
  const r = await api.history(S.mode);
  if (seq !== histSeq) return;
  histItems = r.items;
  renderResultsHead();
}

let histItems = [];

// The title of the shown clips doubles as the list of earlier cuts of this tab. While a cut runs
// here its new clips fill the grid, so the list waits until it's done.
function renderResultsHead() {
  const sel = $("history"), running = busyMode === S.mode, shown = $("grid").children.length > 0;
  const current = shown && histItems.some((h) => h.folder === lastFolder);
  sel.innerHTML = "";
  if (!current) sel.add(new Option(shown ? $("resultsTitle").textContent : "Предыдущие нарезки…", ""));
  histItems.forEach((h) => sel.add(new Option(`${h.title} · ${clipsWord(h.count)} · ${h.date}`, h.folder)));
  sel.value = current ? lastFolder : "";
  if (sel.options[0] && !sel.options[0].value) sel.options[0].disabled = true;
  const useList = !running && histItems.length > 0 && (histItems.length > 1 || !current);
  sel.classList.toggle("hidden", !useList);
  $("resultsTitle").classList.toggle("hidden", useList);
  $("resultsHead").classList.toggle("hidden", !shown && !useList);
  $("openFolder").classList.toggle("hidden", !shown);
}

$("history").onchange = async () => {
  const r = await api.open_results($("history").value);
  if (r.error) { $("err").textContent = r.error; refreshHistory(); return; }
  showResults(r.last);
  renderResultsHead();
};

function addClip(c) {
  $("empty").classList.add("hidden");
  $("resultsHead").classList.remove("hidden");
  $("grid").appendChild(clipCard(c));
  sortClips();
}

// Clips: the brightest first (rated parts: by rating, moments: by their score) or in the order of the
// stream / video, to post them one after another. Each tab remembers its own choice.
const sortKey = () => (S.mode === "video" ? "v_rate_sort" : "rate_sort");
function sortClips() {
  const grid = $("grid"), cards = [...grid.children];
  $("rateSort").classList.toggle("hidden", cards.length < 2);
  if (cards.length < 2) return;
  const best = S[sortKey()] !== "order";
  document.querySelectorAll("#rateSort button").forEach((b) => b.classList.toggle("on", (b.dataset.sort === "best") === best));
  const start = (e) => Number(e.dataset.start);
  const worth = (e) => Number(e.dataset.rating || e.dataset.score || 0);
  cards.sort((a, b) => best ? worth(b) - worth(a) || start(a) - start(b) : start(a) - start(b));
  cards.forEach((e) => grid.appendChild(e));
}
document.querySelectorAll("#rateSort button").forEach((b) => {
  b.onclick = async () => { await save({ [sortKey()]: b.dataset.sort }); sortClips(); };
});

// Ratings arrive after the last part is cut: redraw the cards with them.
function showRated(clips) {
  $("grid").innerHTML = "";
  clips.forEach(addClip);
}

function showResults(last) {
  clearClips();
  if (!last) return;
  lastFolder = last.folder;
  $("resultsTitle").textContent = last.title;
  last.clips.forEach(addClip);
}

// Main screen of the current tab: its running cut (with the clips made so far) or its last results.
function showTab(last) {
  $("progress").classList.add("hidden");
  const l = live[S.mode];
  if (isBusy()) {
    clearClips();
    if (l) { l.clips.forEach(addClip); setProgress(l.text, l.frac, l.eta); }
    else setProgress("Нарезаю", null);
    if (l && l.clips.length) $("resultsTitle").textContent = "Готовые клипы";
  } else {
    showResults(last);
    if (busyMode) setProgress(`Идёт нарезка во вкладке «${TAB_NAMES[busyMode]}»`, null);
  }
  renderGo(); renderQueue(); refreshHistory();
}

function renderMode() {
  const video = S.mode === "video";
  document.body.classList.toggle("mode-video", video);
  document.querySelectorAll("#modeSeg button").forEach((b) => b.classList.toggle("on", b.dataset.mode === S.mode
    && (b.dataset.mode !== "video" || (b.dataset.film === "1") === !!S.film)));
  $("source").placeholder = video ? "Ссылка на видео VK или YouTube либо файл (можно перетащить сюда)"
                                   : "Ссылка на запись стрима Twitch или Kick либо файл";
  $("settingsTab").textContent = TAB_NAMES[S.mode];
}

function renderHeader() {
  renderMode();
  $("nick").textContent = S.channel;
  $("nickWrap").classList.toggle("hidden", !S.channel);
  $("watchSw").classList.toggle("on", !!S.watch && !!S.channel);
  $("onboard").classList.toggle("hidden", !!S.channel);
}

function renderSettings() {
  $("channel").value = S.channel ? `twitch.tv/${S.channel}` : "";
  document.querySelectorAll("[data-slider]").forEach((r) => {
    r.value = S[K("sliders")][r.dataset.slider];
    r.nextElementSibling.textContent = r.value;
  });
  document.querySelectorAll("[data-num]").forEach((n) => (n.value = S[n.dataset.num]));
  document.querySelectorAll("[data-flag]").forEach((b) => b.classList.toggle("on", !!S[K(b.dataset.flag)]));
  $("autostartSw").classList.toggle("on", autostart);
  drawRange();
  renderVideo();
  renderCaptions();
  renderPicture();
  renderAd();
  renderFrame();
  renderCam();
  renderFx();
  renderPresets();
  renderMore();
  renderBlur();
  renderSubs();
  $("camState").textContent = S.facecam_auto
    ? (S.facecam_set ? "Вебка ищется в каждом клипе; если не найдётся, возьмётся выделенная рамка"
                     : "Вебка ищется в каждом клипе автоматически")
    : (S.facecam_set ? "Вебка выделена вручную" : "Вебка не выделена: программа возьмёт левый верхний угол");
  $("outDir").textContent = S[K("output_dir")];
  renderUpdate();
  renderPage();
  schedulePreview();
  syncLivePlayback();
}

// Settings are split into pages; the preview on the right belongs to «Оформление» only.
let page = "find";

function renderPage() {
  document.querySelectorAll("#pages button").forEach((b) => b.classList.toggle("on", b.dataset.page === page));
  if (!$("setSearch").value.trim()) document.querySelectorAll(".settings-main .sec[data-page]").forEach((sec) =>
    sec.classList.toggle("off-page", sec.dataset.page !== page));
  $("settingsLayout").classList.toggle("look", page === "look");
  if (page === "general" && typeof loadStorage === "function") loadStorage();
  if (typeof syncLivePlayback === "function" && S) syncLivePlayback();
}

document.querySelectorAll("#pages button").forEach((b) => {
  b.onclick = () => {
    if (page === b.dataset.page) return;
    page = b.dataset.page;
    renderSettings();  // the preview measures itself: draw it again now that it is on screen
    window.scrollTo(0, 0);
  };
});

// --- preview: a real frame of the chosen video (YouTube tab) or the layout sketch -------------

let previewTimer = null, previewSeq = 0;

function schedulePreview() {
  scheduleGeo();
  clearTimeout(previewTimer);
  previewTimer = setTimeout(refreshPreview, 350);  // sliders fire often; build one frame when they settle
}

function showSketch(note) {
  $("realWrap").classList.add("hidden");
  $("phone").classList.remove("hidden");
  $("previewNote").textContent = note || (S.mode === "video"
    ? "Вставь ссылку или выбери видео на главном экране, и здесь появится настоящий кадр с твоими настройками"
    : previewNoteText());
}

async function refreshPreview() {
  const source = $("source").value.trim();
  if (S.mode !== "video" || !source) { showSketch(); return; }
  const seq = ++previewSeq;
  $("realPreview").classList.add("loading");
  $("previewNote").textContent = "Обновляю кадр…";
  const r = await api.preview(source);
  if (seq !== previewSeq) return;  // a newer change already asked for a fresher frame
  $("realPreview").classList.remove("loading");
  if (r.img) {
    $("realPreview").src = r.img;
    $("realWrap").classList.remove("hidden");
    $("phone").classList.add("hidden");
    $("previewNote").textContent = "Кадр из твоего видео с текущими настройками";
  } else {
    showSketch(r.error ? "Не получилось собрать кадр: " + r.error : null);
  }
}

const thumbs = {};

const thumbJobs = {};  // asked already: the same picture is never made twice at once

async function getThumb(path) {
  if (thumbs[path]) return thumbs[path];
  thumbJobs[path] = thumbJobs[path] || api.image_thumb(path);
  thumbs[path] = (await thumbJobs[path]).img;
  delete thumbJobs[path];
  return thumbs[path];
}

async function showImageThumb(path) {
  if (!path) { $("vImageThumb").classList.add("hidden"); return; }
  await getThumb(path);
  if (S.v_bottom_image !== path) return;
  $("vImageThumb").src = thumbs[path];
  $("vImageThumb").classList.toggle("hidden", !thumbs[path]);
}

// --- subtitles: position, colour, preview (geometry mirrors clipper/render.py) ----------

const COLORS = [
  ["#FFE000", "Жёлтый"], ["#FF3B30", "Красный"], ["#3DDC4B", "Зелёный"],
  ["#2EC5FF", "Голубой"], ["#FF4FD8", "Розовый"], ["#FF8A00", "Оранжевый"],
];
const SAFE_BOTTOM = 1440;

COLORS.forEach(([hex, name]) => {
  const b = document.createElement("button");
  b.className = "swatch";
  b.style.background = hex;
  b.title = name;
  b.setAttribute("aria-label", name);
  b.dataset.color = hex;
  b.onclick = async () => { await save({ [K("sub_color")]: hex }); renderSubs(); };
  $("swatches").appendChild(b);
});
document.querySelectorAll("#subPos button").forEach((b) => {
  // A preset puts the subtitles back to its own place; the slider then moves them from there.
  b.onclick = async () => { await save({ [K("sub_position")]: b.dataset.pos, [K("sub_shift")]: 0 }); renderSubs(); };
});
$("subShift").oninput = () => { S[K("sub_shift")] = Number($("subShift").value); renderSubs(); };
$("subShift").onchange = () => save({ [K("sub_shift")]: Number($("subShift").value) });

function shiftText(v) {
  if (!v) return "0";
  return (v < 0 ? "▲ " : "▼ ") + Math.round(Math.abs(v) / 1920 * 100) + "%";
}

let subBase = 0;  // where the chosen preset puts the subtitles (px on the 1920 frame), before the shift

// A shift slider spans exactly from the top edge to the bottom edge of the frame for the current
// place and size: past an edge the text can't move (render clamps it), so a fixed ±range left long
// stretches of the slider where nothing happened.
function fitShift(input, base, size, key) {
  const half = Math.floor(size / 2) + 8;
  input.min = Math.ceil((half - base) / 10) * 10;
  input.max = Math.floor((1920 - half - base) / 10) * 10;
  S[key] = Math.min(Number(input.max), Math.max(Number(input.min), S[key] || 0));
  input.value = S[key];
  input.nextElementSibling.textContent = shiftText(S[key]);
}

// Final place of the subtitles, as clipper/render.subtitle_y computes it.
function subY(base) {
  const half = S[K("sub_size")] / 2 + 8;
  return Math.max(half, Math.min(1920 - half, base + (S[K("sub_shift")] || 0)));
}

let FONTS = [];
const DEFAULT_SIZE = 78;

function buildFontPicker(fonts, range) {
  FONTS = fonts;
  for (const [list, key] of [["fontList", "sub_font"], ["vFontList", "title_font"]]) {  // both go through K()
    $(list).innerHTML = "";
    fonts.forEach((f) => {
      const b = document.createElement("button");
      b.className = "font-opt";
      b.dataset.font = f.id;
      b.dataset.key = key;
      b.innerHTML = `<span class="sample" style="font-family:'${f.family}'">Привет</span><span class="fname">${esc(f.name)}</span>`;
      b.onclick = async () => { await save({ [K(key)]: f.id }); renderSubs(); renderCaptions(); };
      if (f.user) {
        const del = document.createElement("span");
        del.className = "font-del"; del.title = "Убрать шрифт"; del.innerHTML = '<i class="ti ti-x"></i>';
        del.onclick = async (e) => {
          e.stopPropagation();
          if (!await ask("Убрать шрифт?", `Шрифт «${f.name}» пропадёт из списков. Где он был выбран, встанет стандартный.`, "Убрать")) return;
          const r = await api.remove_font(f.id);
          S = r.settings; loadUserFonts(r.fonts); buildFontPicker(r.fonts, range); renderSettings();
        };
        b.appendChild(del);
      }
      $(list).appendChild(b);
    });
  }
  $("subSize").min = range[0];
  $("subSize").max = range[1];
}
$("subSize").oninput = () => { S[K("sub_size")] = Number($("subSize").value); renderSubs(); };
$("subSize").onchange = () => save({ [K("sub_size")]: Number($("subSize").value) });

// The webcam's place in the stream tab's layout: from the engine (render.cam_box via api.preview_geo),
// or the old shape-of-the-box rule until it has answered.
function camGeo() {
  if (S.mode === "video" || S.frame !== "cam") return null;
  if (liveGeo && liveGeo.cam) return liveGeo.cam;
  const even = (v) => Math.max(2, Math.floor(v / 2) * 2);
  const h = Math.min(800, Math.max(400, even(1080 * S.facecam.h * 1080 / (S.facecam.w * 1920))));
  return { x: 0, y: 0, w: 1080, h, bottom: false, game_y: h, game_h: 1920 - h, border: h };
}

function renderSubs() {
  const cam = camGeo(), freeTop = cam && !cam.bottom ? cam.h : 0;
  const pos = S[K("sub_position")];
  const subColor = S[K("sub_color")], subSize = S[K("sub_size")];
  if (cam && cam.bottom) {  // as render._subtitle_base: the game on top, the webcam under it
    subBase = pos === "bottom" ? Math.min(SAFE_BOTTOM - 60, cam.border - 90)
      : pos === "center" ? Math.floor((150 + Math.min(cam.border, SAFE_BOTTOM)) / 2) : 150 + 180;
  } else {
    subBase = pos === "bottom" ? SAFE_BOTTOM - 60
      : pos === "center" ? (freeTop ? Math.floor((freeTop + SAFE_BOTTOM) / 2) : 960)
      : (freeTop ? freeTop + 110 : 330);
  }
  if (S.mode === "video") $("phTop").classList.toggle("hidden", S.v_top_mode === "off");
  const cap = S.mode === "video" ? null : placeCaption(cam);
  if (cap) {  // as render.subtitle_y: the preset place steps off the caption instead of covering it
    const [cy, ch] = cap;
    if (cy - ch / 2 < subBase + subSize * 0.6 && cy + ch / 2 > subBase - subSize * 0.6) {
      subBase = cam && cam.bottom ? Math.floor(cy - ch / 2 - subSize * 0.6 - 12) : Math.floor(cy + ch / 2 + subSize * 0.6 + 12);
    }
  }
  const y = subY(subBase);
  const pct = (v) => (v / 1920 * 100) + "%";
  $("phCam").classList.toggle("hidden", !cam);
  if (cam) {
    Object.assign($("phCam").style, { top: pct(cam.y), height: pct(cam.h), left: cam.x / 10.8 + "%", right: (1080 - cam.x - cam.w) / 10.8 + "%" });
  }
  const whole = S.mode !== "video" && S.frame === "fill", band = fillBand();
  $("phGame").style.top = cam ? pct(cam.game_y) : whole ? pct(band) : pct(656);
  $("phGame").style.bottom = cam ? pct(1920 - cam.game_y - cam.game_h) : whole ? pct(band) : pct(656);
  $("phBlur").classList.toggle("hidden", !band);
  if (S.mode !== "video") paintSketch(cam);
  else { bg($("phCam"), ""); bg($("phGame"), ""); $("phGame").style.cursor = ""; }
  $("phSub").style.top = pct(y);
  $("phWord").style.color = subColor;

  const font = FONTS.find((f) => f.id === S[K("sub_font")]) || FONTS[0];
  if (font) {
    // ASS sizes text by full line height; CSS by the em square, hence font.em.
    const scale = $("phone").clientWidth / 1080 || 140 / 1080;
    $("phSub").style.fontFamily = `'${font.family}'`;
    $("phSub").style.fontSize = (subSize * font.em * scale) + "px";
    $("phSub").innerHTML = `ВОТ ЭТО <b id="phWord" style="color:${subColor}">ПОВОРОТ</b>`;
    if ($("phSub").scrollWidth > $("phSub").clientWidth) {  // the app would split it the same way
      $("phSub").innerHTML = `<b id="phWord" style="color:${subColor}">ПОВОРОТ</b>`;
    }
  }
  if (S.mode !== "video") fitShift($("subShift"), subBase, subSize, K("sub_shift"));
  if (S.mode !== "video") {
    const warn = [];
    if (cam && !cam.bottom && y - subSize * 0.55 < cam.h) warn.push("Субтитры заезжают на вебку.");
    if (cam && cam.bottom && y + subSize * 0.55 > cam.y) warn.push("Субтитры заезжают на вебку.");
    if (y + subSize * 0.55 > SAFE_BOTTOM) warn.push("Субтитры заходят в нижнюю зону, где TikTok пишет ник и описание: их может закрыть.");
    showWarn("subWarn", warn);
  }
  $("subSize").value = subSize;
  $("subSizeVal").textContent = Math.round(subSize / DEFAULT_SIZE * 100) + "%";
  document.querySelectorAll(".font-opt").forEach((b) => b.classList.toggle("on", b.dataset.font === S[K(b.dataset.key)]));
  document.querySelectorAll("#subPos button").forEach((b) => b.classList.toggle("on", b.dataset.pos === pos));
  document.querySelectorAll("#swatches .swatch").forEach((b) => b.classList.toggle("on", b.dataset.color === subColor));
  const subsOn = S.mode === "video" ? S.v_subtitles : S.subtitles;
  $("subsBlock").classList.toggle("hidden", !subsOn);
  $("subsOff").classList.toggle("hidden", subsOn);
  $("phSub").style.visibility = subsOn ? "visible" : "hidden";
  if (S.mode === "video") renderFramePreview();
  liveDirty = true;
}

// --- "Ролик" mode: zoomed video between captions (geometry mirrors render.frame_box) -------

const CAPTION_COLORS = [
  ["#E0242B", "Красный"], ["#FF3D71", "Розовый"], ["#000000", "Чёрный"],
  ["#1E6FE0", "Синий"], ["#8E24AA", "Фиолетовый"], ["#F2A100", "Жёлтый"],
];
CAPTION_COLORS.forEach(([hex, name]) => {
  const b = document.createElement("button");
  b.className = "swatch";
  b.style.background = hex;
  b.title = name;
  b.setAttribute("aria-label", name);
  b.dataset.color = hex;
  b.onclick = async () => { await save({ [K("caption_color")]: hex }); renderSettings(); };
  $("vColors").appendChild(b);
});

// The sketch asks the engine (render.frame_layout) where everything goes, so it matches the real clip.
const LAY_KEYS = ["v_top_size", "v_bottom_size", "v_video_shift", "v_top_shift", "v_media_shift", "v_bottom_shift"];
let laySeq = 0;

async function renderFramePreview() {
  const seq = ++laySeq;
  const patch = { _source: $("source").value.trim() };
  for (const k of ["v_zoom", "v_media_size", "v_bottom_text", "v_top_text", "v_top_mode", "v_title_font",
                   "v_bottom_image", ...LAY_KEYS]) patch[k] = S[k];
  if (S.v_split) Object.assign(patch, { v_split: true, v_split_pos: S.v_split_pos, v_split_h: S.v_split_h });
  const f = await api.frame_layout(patch);
  if (seq !== laySeq || !f || f.error) return;
  const pct = (v) => (v / 1920 * 100) + "%";
  $("phSim").classList.toggle("hidden", !f.split);
  if (f.split) { placeSplit(f, pct); return; }
  $("phBottom").classList.remove("hidden");
  const scale = $("phone").clientWidth / 1080 || 140 / 1080;
  const below = f.top + f.height;
  $("phCam").classList.add("hidden");
  $("phGame").style.top = pct(f.top); $("phGame").style.bottom = pct(1920 - below);
  $("phVideo").style.top = pct(f.top); $("phVideo").style.height = pct(f.height);
  $("phImg").classList.toggle("hidden", !f.picture);
  if (f.picture) {
    const [, y, w, h] = f.picture;
    $("phImg").style.top = pct(y);
    $("phImg").style.width = (w / 1080 * 100) + "%";
    $("phImg").style.height = pct(h);
  }
  const title = FONTS.find((x) => x.id === S.v_title_font) || FONTS[0];
  const shadow = `0 0 2px ${S.v_caption_color}, 0 0 2px ${S.v_caption_color}, 0 0 2px ${S.v_caption_color}`;
  for (const [id, text, y, size] of [
    ["phTop", S.v_top_mode === "fixed" ? (S.v_top_text || "надпись сверху") : "надпись из клипа", f.top_y, S.v_top_size],
    ["phBottom", S.v_bottom_text, f.bottom_y, S.v_bottom_size],
  ]) {
    const el = $(id);
    el.textContent = text;
    el.style.top = pct(y);
    el.style.textShadow = shadow;
    if (title) { el.style.fontFamily = `'${title.family}'`; el.style.fontSize = (size * title.em * scale) + "px"; }
  }
  const pos = S[K("sub_position")];
  subBase = f.top + Math.floor(f.height * (pos === "top" ? 0.2 : pos === "center" ? 0.5 : 0.8));
  fitShift($("subShift"), subBase, S.v_sub_size, "v_sub_shift");
  const sy = subY(subBase);
  $("phSub").style.top = pct(sy);
  showWarn("subWarn", sy + S.v_sub_size * 0.55 > SAFE_BOTTOM
    ? ["Субтитры заходят в нижнюю зону, где TikTok пишет ник и описание: их может закрыть."] : []);
  $("layWarn").textContent = f.warn.join(" ");
  $("layWarn").classList.toggle("hidden", !f.warn.length);
}

// «Видео + анимация» on the sketch: the video, the animation's sample run, the caption on the seam.
let simFor = "";
async function placeSplit(f, pct) {
  const [vy, vh] = f.video, [ay, ah] = f.area;
  $("phCam").classList.add("hidden"); $("phImg").classList.add("hidden"); $("phBottom").classList.add("hidden");
  Object.assign($("phVideo").style, { top: pct(vy), height: pct(vh) });
  Object.assign($("phGame").style, { top: pct(ay), bottom: pct(1920 - ay - ah) });
  Object.assign($("phSim").style, { top: pct(ay), height: pct(ah) });
  const el = $("phTop"), title = FONTS.find((x) => x.id === S.v_title_font) || FONTS[0];
  const scale = $("phone").clientWidth / 1080 || 140 / 1080;
  el.classList.toggle("hidden", f.top_y == null);
  if (f.top_y != null) {
    el.textContent = S.v_top_mode === "fixed" ? (S.v_top_text || "надпись сверху") : "надпись из клипа";
    el.style.top = pct(f.top_y);
    el.style.textShadow = `0 0 2px ${S.v_caption_color}, 0 0 2px ${S.v_caption_color}, 0 0 2px ${S.v_caption_color}`;
    if (title) { el.style.fontFamily = `'${title.family}'`; el.style.fontSize = (S.v_top_size * title.em * scale) + "px"; }
  }
  subBase = f.sub_base;
  fitShift($("subShift"), subBase, S.v_sub_size, "v_sub_shift");
  const sy = subY(subBase);
  $("phSub").style.top = pct(sy);
  showWarn("subWarn", sy + S.v_sub_size * 0.55 > SAFE_BOTTOM
    ? ["Субтитры заходят в нижнюю зону, где TikTok пишет ник и описание: их может закрыть."] : []);
  $("layWarn").textContent = f.warn.join(" ");
  $("layWarn").classList.toggle("hidden", !f.warn.length);
  const anim = S.v_anim === "random" ? (SIMS[0] || {}).id : S.v_anim;
  const want = anim + [S.v_anim_palette, S.v_anim_text, S.v_anim_logo, S.v_split_pos, S.v_split_h,
                       S.v_top_mode, S.v_sub_position, S.v_anim_file].join("|");
  if (want === simFor) return;
  simFor = want;
  const v = $("phSim");
  const r = await api.anim_url(anim, "video");
  if (simFor !== want) return;
  if (r && r.url) { v.src = r.url; v.play().catch(() => {}); } else { v.removeAttribute("src"); v.load(); }
}

function layText(input) {
  const v = Number(input.value);
  if (input.dataset.kind === "size") return Math.round(v / DEFAULTS_LAY[input.dataset.lay] * 100) + "%";
  if (!v) return "авто";
  return (v < 0 ? "▲ " : "▼ ") + Math.round(Math.abs(v) / 1920 * 100) + "%";
}

const DEFAULTS_LAY = { v_top_size: 84, v_bottom_size: 64, v_video_shift: 0, v_top_shift: 0, v_media_shift: 0, v_bottom_shift: 0 };

function renderLayout() {
  document.querySelectorAll("[data-lay]").forEach((r) => {
    r.value = S[r.dataset.lay];
    r.nextElementSibling.textContent = layText(r);
  });
  document.querySelector(".lay-media").classList.toggle("hidden", !S.v_bottom_image);
}

document.querySelectorAll("[data-lay]").forEach((r) => {
  r.oninput = () => { S[r.dataset.lay] = Number(r.value); r.nextElementSibling.textContent = layText(r); renderSubs(); };
  r.onchange = () => save({ [r.dataset.lay]: Number(r.value) });
});
$("layReset").onclick = async () => { await save({ ...DEFAULTS_LAY }); renderSettings(); };

// --- top caption: both tabs (keys through K()); on the Twitch layout it sits on the webcam/game border --

let capBase = 0;  // automatic place of the Twitch caption before the user's shift

function renderCaptions() {
  const mode = S[K("top_mode")];
  document.querySelectorAll("#vTopMode button").forEach((b) => b.classList.toggle("on", b.dataset.top === mode));
  $("vTopText").classList.toggle("hidden", mode !== "fixed");
  $("vTopHint").classList.toggle("hidden", mode !== "auto");
  $("vTopText").value = S[K("top_text")] || "";
  if ($("vSpeaker")) $("vSpeaker").value = S[K("speaker_name")] || "";
  // On YouTube the colour and font also serve the bottom caption: they stay.
  document.querySelectorAll(".cap-on").forEach((e) => e.classList.toggle("hidden", mode === "off" && S.mode !== "video"));
  document.querySelectorAll("#vColors .swatch").forEach((b) => b.classList.toggle("on", b.dataset.color === S[K("caption_color")]));
  document.querySelectorAll("[data-tcap]").forEach((r) => {
    r.value = S[r.dataset.tcap];
    r.nextElementSibling.textContent = r.dataset.kind === "size" ? Math.round(S.top_size / 84 * 100) + "%" : shiftText(S.top_shift);
  });
}

// Mirrors render.caption_y; returns [centre, height] on the 1920 frame, or null without a caption.
function placeCaption(cam) {
  const el = $("phTop"), mode = S.top_mode;
  el.classList.toggle("hidden", mode === "off");
  if (mode === "off") { showWarn("capWarn", []); return null; }
  const title = FONTS.find((x) => x.id === S.title_font) || FONTS[0];
  const scale = $("phone").clientWidth / 1080 || 140 / 1080;
  el.textContent = mode === "fixed" ? (S.top_text || "надпись сверху") : "надпись из клипа";
  el.style.textShadow = `0 0 2px ${S.caption_color}, 0 0 2px ${S.caption_color}, 0 0 2px ${S.caption_color}`;
  if (title) { el.style.fontFamily = `'${title.family}'`; el.style.fontSize = (S.top_size * title.em * scale) + "px"; }
  const ch = Math.max(S.top_size, el.offsetHeight / ($("phone").clientHeight || 1) * 1920);
  capBase = cam ? cam.border : S.frame === "fill" ? Math.floor(150 + 24 + ch / 2) : Math.floor(656 - 24 - ch / 2);
  fitShift(document.querySelector("[data-tcap=top_shift]"), capBase, S.top_size, "top_shift");
  const half = S.top_size / 2 + 8;
  const cy = Math.max(half, Math.min(1920 - half, capBase + (S.top_shift || 0)));
  el.style.top = (cy / 1920 * 100) + "%";
  const warn = [];
  if (cy - ch / 2 < 150) warn.push("Надпись залезает под меню TikTok сверху.");
  if (cy + ch / 2 > SAFE_BOTTOM) warn.push("Надпись заходит в нижнюю зону, где TikTok пишет ник и описание.");
  showWarn("capWarn", warn);
  return [cy, ch];
}

document.querySelectorAll("[data-tcap]").forEach((r) => {
  r.oninput = () => { S[r.dataset.tcap] = Number(r.value); renderCaptions(); renderSubs(); };
  r.onchange = () => save({ [r.dataset.tcap]: Number(r.value) });
});

function renderVideo() {
  const split = !!S.v_split;
  document.querySelectorAll("#vSplit button").forEach((b) => b.classList.toggle("on", b.dataset.split === (split ? "1" : "0")));
  document.querySelectorAll("#vSplitPos button").forEach((b) => b.classList.toggle("on", b.dataset.pos === (S.v_split_pos || "top")));
  document.querySelector(".v-zoom-row").classList.toggle("hidden", split);
  document.querySelector(".v-split-row").classList.toggle("hidden", !split);
  $("vSplitH").value = S.v_split_h || 50; $("vSplitHVal").textContent = (S.v_split_h || 50) + "%";
  $("vLaySec").classList.toggle("split-off", split);
  document.querySelectorAll(".split-hide").forEach((e) => e.classList.toggle("hidden", split));
  if (S.mode === "video") renderAnimSec();
  $("vBottomText").value = S.v_bottom_text;
  $("vKeywords").value = S[K("keywords")] || "";
  $("vZoom").value = S.v_zoom;
  $("vZoomVal").textContent = S.v_zoom + "%";
  const img = S.v_bottom_image || "";
  $("vImage").textContent = img ? img.split(/[\\/]/).pop() : "нет";
  $("vClearImage").classList.toggle("hidden", !img);
  $("vMediaSizeRow").classList.toggle("hidden", !img);
  $("vMediaSize").value = S.v_media_size;
  $("vMediaSizeVal").textContent = S.v_media_size + "%";
  showImageThumb(img);
  renderCut();
  renderLayout();
}

document.querySelectorAll("#modeSeg button").forEach((b) => {
  b.onclick = async () => {
    const film = b.dataset.film === "1";
    if (b.dataset.mode === S.mode && !!S.film === film) return;
    await save({ mode: b.dataset.mode, film });
    $("source").value = ""; $("err").textContent = "";
    renderSettings();
    $("note").textContent = "";
    const r = await api.last_results(S.mode);
    busyMode = r.busy_mode;
    showTab(r.last);
  };
});
// «Всё видео по частям»: the whole video cut into consecutive parts instead of the best moments.
function renderCut() {
  const parts = S.v_cut === "parts", byCount = S.v_part_by === "count";
  document.querySelectorAll("#vCutMode button").forEach((b) => b.classList.toggle("on", b.dataset.cut === S.v_cut));
  document.querySelectorAll("#vPartBy button").forEach((b) => b.classList.toggle("on", b.dataset.by === S.v_part_by));
  document.querySelectorAll(".cut-best").forEach((e) => e.classList.toggle("hidden", parts));
  document.querySelectorAll(".cut-parts").forEach((e) => e.classList.toggle("hidden", !parts));
  document.querySelector(".part-length").classList.toggle("hidden", !parts || byCount);
  document.querySelector(".part-count").classList.toggle("hidden", !parts || !byCount);
  $("findSec").classList.toggle("hidden", S.mode === "video" && parts);  // nothing to look for: every part goes
  $("noRepeatOpt").classList.toggle("hidden", S.mode === "video" && parts);  // parts always cover the whole video
  if (parts) refreshPartsHint();
}

let partsSeq = 0;
async function refreshPartsHint() {
  const seq = ++partsSeq;
  const plain = "Видео режется подряд на равные части, каждая заканчивается на паузе в речи, а не посреди слова.";
  $("vPartsHint").textContent = plain;
  const source = $("source").value.trim();
  if (!source) return;
  const span = rangeSpan();
  const r = await api.parts_info(source, span || null);
  if (seq !== partsSeq || r.none) return;
  const mins = (s) => `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
  $("vPartsHint").textContent = `${r.range ? "Отрезок" : "Твоё видео"} ${mins(r.duration)} → получится ${r.parts} ${partsWord(r.parts)} примерно по ${r.length} сек. ` + plain;
}

function partsWord(n) {
  return n % 10 === 1 && n % 100 !== 11 ? "часть"
    : [2, 3, 4].includes(n % 10) && ![12, 13, 14].includes(n % 100) ? "части" : "частей";
}

document.querySelectorAll("#vCutMode button").forEach((b) => {
  b.onclick = async () => { await save({ v_cut: b.dataset.cut }); renderSettings(); };
});
document.querySelectorAll("#vPartBy button").forEach((b) => {
  b.onclick = async () => { await save({ v_part_by: b.dataset.by }); renderSettings(); };
});
document.querySelectorAll("#vTopMode button").forEach((b) => {
  b.onclick = async () => { await save({ [K("top_mode")]: b.dataset.top }); renderSettings(); };
});
document.querySelectorAll("[data-text]").forEach((t) => {
  t.onchange = async () => { await save({ [K(t.dataset.text)]: t.value }); renderSubs(); };
});
document.querySelectorAll("#vSplit button").forEach((b) => {
  b.onclick = async () => { await save({ v_split: b.dataset.split === "1" }); renderSettings(); };
});
document.querySelectorAll("#vSplitPos button").forEach((b) => {
  b.onclick = async () => { await save({ v_split_pos: b.dataset.pos }); renderSettings(); };
});
$("vSplitH").oninput = () => { S.v_split_h = Number($("vSplitH").value); $("vSplitHVal").textContent = S.v_split_h + "%"; renderFramePreview(); };
$("vSplitH").onchange = async () => { await save({ v_split_h: Number($("vSplitH").value) }); simFor = "-"; renderFramePreview(); schedulePreview(); };
$("vZoom").oninput = () => { S.v_zoom = Number($("vZoom").value); $("vZoomVal").textContent = S.v_zoom + "%"; renderSubs(); };
$("vZoom").onchange = () => save({ v_zoom: Number($("vZoom").value) });
$("vMediaSize").oninput = () => {
  S.v_media_size = Number($("vMediaSize").value);
  $("vMediaSizeVal").textContent = S.v_media_size + "%";
  renderSubs();
};
$("vMediaSize").onchange = () => save({ v_media_size: Number($("vMediaSize").value) });
$("vPickImage").onclick = async () => {
  const f = await api.pick_image();
  if (f) { await save({ v_bottom_image: f }); renderSettings(); }
};
$("vClearImage").onclick = async () => { await save({ v_bottom_image: "" }); renderSettings(); };

// --- Twitch tab: picture / GIF anywhere on the frame (geometry mirrors render.free_picture) -------

const IMG_DEFAULTS = { image_size: 40, image_x: 50, image_y: 62 };
const aspects = {};  // visible width / height of each picture, asked from the engine once

function showWarn(id, list) {
  $(id).textContent = list.join(" ");
  $(id).classList.toggle("hidden", !list.length);
}

function imgText(key, v) {
  if (key === "image_x" && v === 50) return "центр";
  return Math.round(v) + "%";
}

function pictureBox() {
  const a = aspects[S.image];
  if (!a) return null;
  const long = 1080 * S.image_size / 100;
  const w = a >= 1 ? long : long * a, h = a >= 1 ? long / a : long;
  return [S.image_x / 100 * 1080 - w / 2, S.image_y / 100 * 1920 - h / 2, w, h];
}

function placePicture() {
  const box = S.image ? pictureBox() : null;
  $("phPic").classList.toggle("hidden", !box || S.mode === "video");
  document.querySelectorAll("[data-img]").forEach((r) => {
    r.value = S[r.dataset.img];
    r.nextElementSibling.textContent = imgText(r.dataset.img, S[r.dataset.img]);
  });
  if (!box) { showWarn("imgWarn", []); return; }
  const [x, y, w, h] = box;
  Object.assign($("phPic").style, { left: x / 1080 * 100 + "%", top: y / 1920 * 100 + "%",
                                    width: w / 1080 * 100 + "%", height: h / 1920 * 100 + "%" });
  const warn = [];
  if (y + h > SAFE_BOTTOM + 4) warn.push("Картинка заходит в нижнюю зону, где TikTok пишет ник и описание.");
  if (y < 150) warn.push("Картинка заходит под меню TikTok сверху.");
  if (x < -1 || y < -1 || x + w > 1081 || y + h > 1921) warn.push("Часть картинки вылезает за край кадра и обрежется.");
  showWarn("imgWarn", warn);
}

async function renderPicture() {
  const img = S.image || "";
  $("imgPath").textContent = img ? img.split(/[\\/]/).pop() : "нет";
  $("clearImg").classList.toggle("hidden", !img);
  $("imgControls").classList.toggle("hidden", !img);
  $("imgThumb").classList.add("hidden");
  placePicture();
  if (!img) return;
  const [thumb, r] = await Promise.all([getThumb(img), img in aspects ? null : api.free_picture({ image: img })]);
  if (r && r.box) aspects[img] = r.box[2] / r.box[3];
  if (S.image !== img) return;
  $("imgThumb").src = $("phPicImg").src = thumb || "";
  $("imgThumb").classList.toggle("hidden", !thumb);
  placePicture();
}

document.querySelectorAll("[data-img]").forEach((r) => {
  r.oninput = () => { S[r.dataset.img] = Number(r.value); placePicture(); };
  r.onchange = () => save({ [r.dataset.img]: Number(r.value) });
});
$("pickImg").onclick = async () => {
  const f = await api.pick_image();
  if (f) { await save({ image: f }); renderPicture(); }
};
$("clearImg").onclick = async () => { await save({ image: "" }); renderPicture(); };
$("imgReset").onclick = async () => { await save({ ...IMG_DEFAULTS }); placePicture(); };

// --- «Реклама в середине клипа»: a banner over a freeze frame (geometry mirrors adbreak.box) --------

const AD_DEFAULTS = { ad_size: 90, ad_x: 50, ad_y: 46 };
let adView = "clip", adSeq = 0, adFor = "", adShown = null;  // adShown: what the engine says about the chosen file

function secText(x) { return String(Math.round(x * 10) / 10).replace(".", ","); }

function adText(key, v) {
  if (key === "ad_seconds") return String(v).replace(".", ",") + " с";
  if (key === "ad_after") return `${Math.round(v)} с`;
  if (key === "ad_speed") return "×" + Number(v).toFixed(1).replace(".", ",");
  if (key === "ad_x") return lookText({ kind: "x" }, v);
  if (key === "ad_min_score") return Number(v) > 0 ? `${Math.round(v)}+` : "во все";
  return Math.round(v) + "%";
}

function placeAd() {
  const file = S[K("ad_file")], on = !!S[K("ad_on")] && !!file && adShown && !adShown.error;
  $("adView").classList.toggle("hidden", !on);
  if (!S[K("ad_on")] || !file) adView = "clip";
  document.querySelectorAll("#adView button").forEach((b) => b.classList.toggle("on", b.dataset.v === adView));
  document.querySelectorAll("#adBack button").forEach((b) => b.classList.toggle("on", b.dataset.back === S[K("ad_back")]));
  const after = S[K("ad_when")] === "after";
  document.querySelectorAll("#adWhen button").forEach((b) => b.classList.toggle("on", (b.dataset.when === "after") === after));
  $("adAfterRow").classList.toggle("hidden", !after);
  document.querySelectorAll("[data-ad]").forEach((r) => {
    r.value = S[K(r.dataset.ad)];
    r.nextElementSibling.textContent = adText(r.dataset.ad, S[K(r.dataset.ad)]);
  });
  const show = on && adView === "ad";
  document.querySelectorAll(".ph-adback").forEach((e) => {
    e.className = "ph-adback " + (show ? S[K("ad_back")] : "hidden");
  });
  document.querySelectorAll(".ph-ad").forEach((e) => {
    e.classList.toggle("hidden", !show);
    if (!show) return;
    const a = adShown.aspect, k = S[K("ad_size")] / 100;  // fits into k of the frame
    const w = Math.min(1080 * k, 1920 * k * a), h = w / a;
    const x = S[K("ad_x")] / 100 * 1080 - w / 2, y = S[K("ad_y")] / 100 * 1920 - h / 2;
    Object.assign(e.style, { left: x / 10.8 + "%", top: y / 19.2 + "%", width: w / 10.8 + "%", height: h / 19.2 + "%" });
    e.querySelector("small").textContent = S[K("ad_label")] || "";
  });
}

async function renderAd() {
  const seq = ++adSeq, file = S[K("ad_file")] || "";
  $("adBody").classList.toggle("off", !S[K("ad_on")]);
  $("adFree").classList.toggle("hidden", !lic || lic.full);
  $("adPath").textContent = file ? file.split(/[\\/]/).pop() : "нет";
  $("adClear").classList.toggle("hidden", !file);
  $("adControls").classList.toggle("hidden", !file);
  $("adThumb").classList.add("hidden");
  if (document.activeElement !== $("adLabel")) $("adLabel").value = S[K("ad_label")] || "";
  if (!file || !S[K("ad_on")]) { adShown = null; placeAd(); return; }
  if (adFor !== S.mode + file) {  // another file: nothing of the previous one stays on screen meanwhile
    adFor = S.mode + file;
    adShown = null;
    $("adState").textContent = "Смотрю файл…";
    showWarn("adWarn", []);
    placeAd();
  }
  const [info, thumb] = await Promise.all([api.ad_info(S.mode), getThumb(file)]);
  if (seq !== adSeq) return;
  adShown = info;
  const bad = !!info.error, video = info.kind === "video";
  $("adThumb").src = thumb || "";
  $("adThumb").classList.toggle("hidden", !thumb);
  document.querySelectorAll(".ph-ad img").forEach((i) => { i.src = thumb || ""; });
  $("adSecondsRow").classList.toggle("hidden", video);
  $("adSpeedRow").classList.toggle("hidden", info.kind === "still");
  $("adSoundRows").classList.toggle("hidden", !info.sound);
  $("adVolRow").classList.toggle("hidden", !S[K("ad_sound")]);
  $("adState").textContent = bad ? "" : `Реклама займёт ${secText(info.length)} с, клип станет на столько же длиннее.`;
  showWarn("adWarn", bad ? [info.error]
    : info.cut ? ["Видео слишком длинное: в клип войдут первые 15 секунд. Обрежь его или включи ускорение."]
    : info.long ? ["Длиннее 4 секунд зрители часто листают дальше. Лучше короче или быстрее."] : []);
  placeAd();
}

document.querySelectorAll("[data-ad]").forEach((r) => {
  r.oninput = () => {
    S[K(r.dataset.ad)] = Number(r.value);
    if (/size|_x|_y/.test(r.dataset.ad)) adView = "ad";  // moving it: show it
    placeAd();
  };
  r.onchange = async () => { await save({ [K(r.dataset.ad)]: Number(r.value) }); renderAd(); };
});
document.querySelectorAll("#adBack button").forEach((b) => {
  b.onclick = async () => { adView = "ad"; await save({ [K("ad_back")]: b.dataset.back }); placeAd(); };
});
document.querySelectorAll("#adWhen button").forEach((b) => {
  b.onclick = async () => { await save({ [K("ad_when")]: b.dataset.when }); placeAd(); };
});
document.querySelectorAll("#adView button").forEach((b) => { b.onclick = () => { adView = b.dataset.v; placeAd(); }; });
$("adPick").onclick = async () => {
  const f = await api.pick_image();
  if (f) { adView = "ad"; await save({ [K("ad_file")]: f }); renderAd(); }
};
$("adClear").onclick = async () => { await save({ [K("ad_file")]: "" }); renderAd(); };
$("adReset").onclick = async () => {
  await save(Object.fromEntries(Object.entries(AD_DEFAULTS).map(([k, v]) => [K(k), v])));
  adView = "ad"; placeAd();
};
$("adLabel").oninput = () => { S[K("ad_label")] = $("adLabel").value; adView = "ad"; placeAd(); };
$("adLabel").onchange = () => save({ [K("ad_label")]: $("adLabel").value.trim() });
$("adBuy").onclick = () => openKey();
$("adApplyAll").onclick = async () => {
  const r = await api.ad_apply_all();
  if (r && r.error) alert(r.error);
};

// The banner on the preview (sketch and real frame alike): drag it, wheel = size.
document.querySelectorAll(".ph-ad").forEach((e) => {
  let drag = null;
  e.addEventListener("pointerdown", (ev) => {
    drag = { x: ev.clientX, y: ev.clientY, sx: S[K("ad_x")], sy: S[K("ad_y")], box: e.parentElement.getBoundingClientRect() };
    e.setPointerCapture(ev.pointerId);
    e.classList.add("dragging");
    ev.preventDefault(); ev.stopPropagation();
  });
  e.addEventListener("pointermove", (ev) => {
    if (!drag) return;
    const to = (v) => Math.round(Math.min(100, Math.max(0, v)));
    S[K("ad_x")] = to(drag.sx + (ev.clientX - drag.x) / drag.box.width * 100);
    S[K("ad_y")] = to(drag.sy + (ev.clientY - drag.y) / drag.box.height * 100);
    if (Math.abs(S[K("ad_x")] - 50) <= 1) S[K("ad_x")] = 50;  // sticks to the centre
    placeAd();
  });
  const end = () => {
    if (!drag) return;
    drag = null;
    e.classList.remove("dragging");
    save({ [K("ad_x")]: S[K("ad_x")], [K("ad_y")]: S[K("ad_y")] });
  };
  e.addEventListener("pointerup", end);
  e.addEventListener("pointercancel", end);
  let wheel = null;
  e.addEventListener("wheel", (ev) => {
    ev.preventDefault();
    S[K("ad_size")] = Math.min(100, Math.max(10, S[K("ad_size")] + (ev.deltaY < 0 ? 2 : -2)));
    placeAd();
    clearTimeout(wheel);
    wheel = setTimeout(() => save({ [K("ad_size")]: S[K("ad_size")] }), 400);
  }, { passive: false });
});

// Dragging on the sketch: the picture anywhere, the subtitles up and down (Twitch tab).
let sketchDrag = null;

$("phPic").addEventListener("mousedown", (e) => {
  sketchDrag = { what: "pic", x: e.clientX, y: e.clientY, sx: S.image_x, sy: S.image_y };
  $("phPic").classList.add("dragging");
  e.preventDefault(); e.stopPropagation();
});
$("phTop").addEventListener("mousedown", (e) => {
  if (S.mode === "video") return;
  sketchDrag = { what: "cap" };
  $("phTop").classList.add("dragging");
  e.preventDefault();
});
$("phSub").addEventListener("mousedown", (e) => {
  if (S.mode === "video") return;
  sketchDrag = { what: "sub" };
  $("phSub").classList.add("dragging");
  e.preventDefault();
});
window.addEventListener("mousemove", (e) => {
  if (!sketchDrag) return;
  const b = $("phone").getBoundingClientRect();
  if (sketchDrag.what === "pic") {
    S.image_x = Math.round(Math.min(100, Math.max(0, sketchDrag.sx + (e.clientX - sketchDrag.x) / b.width * 100)));
    S.image_y = Math.round(Math.min(100, Math.max(0, sketchDrag.sy + (e.clientY - sketchDrag.y) / b.height * 100)));
    placePicture();
  } else if (sketchDrag.what === "cap") {
    const y = (e.clientY - b.top) / b.height * 1920;
    const r = document.querySelector("[data-tcap=top_shift]");
    S.top_shift = Math.max(Number(r.min), Math.min(Number(r.max), Math.round((y - capBase) / 10) * 10));
    renderCaptions(); renderSubs();
  } else {
    const y = (e.clientY - b.top) / b.height * 1920;
    S[K("sub_shift")] = Math.max(Number($("subShift").min), Math.min(Number($("subShift").max),
                                                                     Math.round((y - subBase) / 10) * 10));
    renderSubs();
  }
});
window.addEventListener("mouseup", () => {
  if (!sketchDrag) return;
  const what = sketchDrag.what;
  sketchDrag = null;
  ["phPic", "phSub", "phTop"].forEach((id) => $(id).classList.remove("dragging"));
  save(what === "pic" ? { image_x: S.image_x, image_y: S.image_y }
       : what === "cap" ? { top_shift: S.top_shift } : { [K("sub_shift")]: S[K("sub_shift")] });
});
let wheelTimer = null;
$("phPic").addEventListener("wheel", (e) => {
  e.preventDefault();
  S.image_size = Math.min(100, Math.max(5, S.image_size + (e.deltaY < 0 ? 2 : -2)));
  placePicture();
  clearTimeout(wheelTimer);
  wheelTimer = setTimeout(() => save({ image_size: S.image_size }), 400);
}, { passive: false });

// --- Twitch «Кадр»: webcam on top / game on the whole screen / whole frame, and which piece of the
// stream is taken for the game (geometry mirrors render.game_crop) ---------------------------------

const FRAME_HINTS = {
  cam: "Вебка вырезается и ставится сверху или снизу, рядом игра или анимация.",
  fill: "Для стримов без вебки: кусок стрима на весь экран. Вебку программа не ищет. Можно включить размытые полосы сверху и снизу.",
  blur: "Весь кадр стрима по центру, сверху и снизу размытый фон.",
};
const CROP_DEFAULTS = { crop_x: 50, crop_y: 50, crop_zoom: 0 };
let frameImg = "", frameAspect = 16 / 9;

function setFrameImg(img) {
  if (!img) return;
  const probe = new Image();
  probe.onload = () => {
    frameImg = img;
    frameAspect = probe.naturalWidth / probe.naturalHeight || 16 / 9;
    $("cropImg").src = img;
    renderFrame(); renderSubs();
  };
  probe.src = img;
}

function gameCrop(outW, outH) {  // -> [w, h, x, y] as shares of the stream frame
  const W = 1920, H = 1920 / frameAspect;
  const zoom = Math.min(50, Math.max(0, S.crop_zoom)) / 100;
  let h = H * (1 - zoom), w = h * outW / outH;
  if (w > W) { w = W; h = W * outH / outW; }
  const fx = S.crop_x / 100, fy = S.crop_y / 100;
  return [w / W, h / H, (W - w) * fx / W, (H - h) * fy / H];
}

function fillBand() {  // «Без вебки» with blurred bands: px of each band (as render.fill_band), else 0
  if (S.mode === "video" || S.frame !== "fill" || !S.fill_blur) return 0;
  return Math.floor(1920 * Math.min(25, Math.max(5, S.fill_band || 12)) / 100 / 2) * 2;
}

function cropArea() {  // the frame area the game fills, 1080 x ...
  if (S.frame === "fill") return [1080, 1920 - 2 * fillBand()];
  if (S.frame !== "cam") return [1080, 1920];
  const cam = camGeo();  // null on the video tab, where this section is hidden anyway
  return [1080, cam ? cam.game_h : 1920 - 600];
}

function bg(el, img, box) {  // show the [w, h, x, y] share of the image filling the element
  if (!img) { el.classList.remove("real"); el.style.backgroundImage = ""; return; }
  const [w, h, x, y] = box;
  el.classList.add("real");
  el.style.backgroundImage = `url("${img}")`;
  el.style.backgroundSize = `${100 / w}% ${100 / h}%`;
  el.style.backgroundPosition = `${w < 0.999 ? x / (1 - w) * 100 : 0}% ${h < 0.999 ? y / (1 - h) * 100 : 0}%`;
}

function paintSketch(cam) {
  const fc = S.facecam;
  bg($("phCam"), cam ? frameImg : "", [fc.w, fc.h, fc.x, fc.y]);
  const [ow, oh] = cropArea();
  bg($("phGame"), frameImg, S.frame === "blur" ? [1, 1, 0, 0] : gameCrop(ow, oh));
  bg($("phBlur"), fillBand() ? frameImg : "", gameCrop(ow, oh));
  $("phGame").style.cursor = frameImg && S.frame !== "blur" ? "grab" : "";
}

function cropText(key, v) {
  if (key === "crop_zoom") return v ? "+" + v + "%" : "нет";
  if (Math.abs(v - 50) < 1) return "центр";
  return key === "crop_x" ? (v < 50 ? "← " + (50 - v) : "→ " + (v - 50)) : (v < 50 ? "↑ " + (50 - v) : "↓ " + (v - 50));
}

function renderFrame() {
  const fr = S.frame || "cam";
  const fill = S.game_fill === "anim" ? "anim" : "game";
  document.querySelectorAll("#frameSeg button").forEach((b) =>
    b.classList.toggle("on", b.dataset.frame === fr && (!b.dataset.fill || b.dataset.fill === fill)));
  $("frameHint").textContent = FRAME_HINTS[fr] || "";
  document.querySelector(".frame-cam").classList.toggle("hidden", fr !== "cam");
  // with an animation instead of the game there is no game piece to choose
  document.querySelector(".frame-crop").classList.toggle("hidden", fr === "blur" || (fr === "cam" && S.game_fill === "anim"));
  document.querySelector(".frame-band").classList.toggle("hidden", fr !== "fill");
  $("bandSize").value = S.fill_band || 12;
  $("bandSizeVal").textContent = ($("bandSize").value) + "%";
  document.querySelector(".band-size").classList.toggle("hidden", !S.fill_blur);
  $("cropTitle").textContent = fr === "cam" ? "Какую часть игры брать" : "Какую часть стрима брать";
  document.querySelectorAll("[data-crop]").forEach((r) => {
    r.value = S[r.dataset.crop];
    r.nextElementSibling.textContent = cropText(r.dataset.crop, S[r.dataset.crop]);
  });
  const zoomed = S.crop_zoom > 0;
  document.querySelector("[data-crop=crop_y]").disabled = !zoomed;
  $("cropYRow").classList.toggle("disabled", !zoomed);
  $("cropMap").classList.toggle("has-img", !!frameImg);
  const [ow, oh] = cropArea();
  const [w, h, x, y] = gameCrop(ow, oh);
  Object.assign($("cropWin").style, { left: x * 100 + "%", top: y * 100 + "%", width: w * 100 + "%", height: h * 100 + "%" });
}

document.querySelectorAll("#frameSeg button").forEach((b) => {
  b.onclick = async () => {
    const fill = b.dataset.fill;
    if (S.frame === b.dataset.frame && (!fill || fill === (S.game_fill === "anim" ? "anim" : "game"))) return;
    await save(fill ? { frame: b.dataset.frame, game_fill: fill } : { frame: b.dataset.frame });
    renderSettings();
  };
});
document.querySelectorAll("[data-crop]").forEach((r) => {
  r.oninput = () => { S[r.dataset.crop] = Number(r.value); renderFrame(); renderSubs(); scheduleGeo(); };
  r.onchange = () => save({ [r.dataset.crop]: Number(r.value) });
});
$("bandSize").oninput = () => { S.fill_band = Number($("bandSize").value); renderFrame(); renderSubs(); scheduleGeo(); };
$("bandSize").onchange = () => save({ fill_band: Number($("bandSize").value) });
$("cropReset").onclick = async () => { await save({ ...CROP_DEFAULTS }); renderFrame(); renderSubs(); };
$("cropLoad").onclick = async () => {
  const btn = $("cropLoad");
  btn.disabled = true;
  const label = btn.innerHTML;
  btn.innerHTML = '<i class="ti ti-loader-2"></i>Загружаю кадр…';
  const res = await api.facecam_frame($("source").value, false);
  btn.disabled = false; btn.innerHTML = label;
  if (res.error) { $("cropEmpty").querySelector("span").textContent = res.error; return; }
  setFrameImg(res.img);
  setLive((await api.live_preview()).live); scheduleGeo(); syncLivePlayback();
};

// Dragging the piece: on the stream map (the frame moves with the mouse) or on the phone sketch
// (the picture moves with the mouse, so the piece goes the other way). The wheel zooms on the sketch
// only: over the big map it would steal the page scroll.
let cropDrag = null;
function startCropDrag(e, el, invert) {
  if (S.frame === "blur" || (invert && !frameImg)) return;
  const b = $("cropMap").getBoundingClientRect(), [ow, oh] = cropArea(), [w, h] = gameCrop(ow, oh);
  const ref = el.getBoundingClientRect();
  cropDrag = { x: e.clientX, y: e.clientY, sx: S.crop_x, sy: S.crop_y, el,
               // px of mouse movement per 1 % of the room left (negative: the picture follows the mouse)
               kx: invert ? -(ref.width / w) * (1 - w) / 100 : b.width * (1 - w) / 100,
               ky: invert ? -(ref.height / h) * (1 - h) / 100 : b.height * (1 - h) / 100 };
  el.classList.add("dragging");
  e.preventDefault(); e.stopPropagation();
}
$("cropWin").addEventListener("mousedown", (e) => startCropDrag(e, $("cropWin"), false));
$("phGame").addEventListener("mousedown", (e) => { if (S.mode !== "video") startCropDrag(e, $("phGame"), true); });
window.addEventListener("mousemove", (e) => {
  if (!cropDrag) return;
  const d = cropDrag;
  if (Math.abs(d.kx) > 0.01) S.crop_x = Math.round(Math.min(100, Math.max(0, d.sx + (e.clientX - d.x) / d.kx)));
  if (S.crop_zoom > 0 && Math.abs(d.ky) > 0.01) S.crop_y = Math.round(Math.min(100, Math.max(0, d.sy + (e.clientY - d.y) / d.ky)));
  renderFrame(); renderSubs(); scheduleGeo();
});
window.addEventListener("mouseup", () => {
  if (!cropDrag) return;
  cropDrag.el.classList.remove("dragging");
  cropDrag = null;
  save({ crop_x: S.crop_x, crop_y: S.crop_y });
});
let cropWheelTimer = null;
function cropWheel(e) {
  if (S.mode === "video" || S.frame === "blur") return;
  e.preventDefault();
  S.crop_zoom = Math.min(50, Math.max(0, S.crop_zoom + (e.deltaY < 0 ? 2 : -2)));
  renderFrame(); renderSubs(); scheduleGeo();
  clearTimeout(cropWheelTimer);
  cropWheelTimer = setTimeout(() => save({ crop_zoom: S.crop_zoom }), 400);
}
$("phGame").addEventListener("wheel", (e) => { if (frameImg) cropWheel(e); }, { passive: false });

// --- edit window: the clip on a timeline of the original (its start and end can go a minute either
// way), its captions and its own positions of captions / picture; rebuilt from the original video ---

const EDIT_MIN = 3, EDIT_MAX = 180, EDIT_PAD = 60;  // as pipeline.EDIT_MIN / EDIT_MAX / EDIT_PAD
let editing = null;

// Positions one clip may have of its own (settings.LOOK): name in the clip, the setting it starts from.
const LOOK_SPEC = {
  twitch: [
    { k: "top_shift", set: "top_shift", label: "Надпись", min: -1000, max: 1000, step: 10, kind: "px" },
    { k: "sub_shift", set: "sub_shift", label: "Субтитры", min: -1400, max: 1400, step: 10, kind: "px", need: () => S.subtitles },
    { group: "Картинка или гифка", need: () => S.image },
    { k: "image_size", set: "image_size", label: "Размер", min: 5, max: 100, step: 1, kind: "size", need: () => S.image },
    { k: "image_x", set: "image_x", label: "Левее / правее", min: 0, max: 100, step: 1, kind: "x", need: () => S.image },
    { k: "image_y", set: "image_y", label: "Выше / ниже", min: 0, max: 100, step: 1, kind: "y", need: () => S.image },
  ],
  video: [
    { k: "top_shift", set: "v_top_shift", label: "Надпись сверху", min: -600, max: 600, step: 10, kind: "px" },
    { k: "media_shift", set: "v_media_shift", label: "Картинка", min: -400, max: 400, step: 10, kind: "px", need: () => S.v_bottom_image },
    { k: "bottom_shift", set: "v_bottom_shift", label: "Надпись снизу", min: -400, max: 400, step: 10, kind: "px" },
    { k: "sub_shift", set: "v_sub_shift", label: "Субтитры", min: -1400, max: 1400, step: 10, kind: "px", need: () => S.v_subtitles },
  ],
};

function lookText(spec, v) {
  if (spec.kind === "px") return v ? (v < 0 ? "▲ выше " : "▼ ниже ") + Math.round(Math.abs(v) / 1920 * 100) + "%" : "на месте";
  if (spec.kind === "x") return Math.abs(v - 50) < 1 ? "центр" : (v < 50 ? "← " + (50 - v) : "→ " + (v - 50));
  return Math.round(v) + "%";
}

function edTab() { return S.mode === "video" ? "video" : "twitch"; }
function edLook() {  // the positions this clip will get: the tab's settings with the clip's own on top
  const out = {};
  for (const sp of LOOK_SPEC[edTab()]) if (sp.k) out[sp.k] = editing.own[sp.k] ?? S[sp.set];
  return out;
}
const mmss = (t) => { t = Math.max(0, Math.round(t)); return Math.floor(t / 60) + ":" + String(t % 60).padStart(2, "0"); };
const snap = (t) => Math.round(t * 10) / 10;

function renderLook() {
  const box = $("edLook");
  box.innerHTML = "";
  const look = edLook();
  let hidden = false;
  for (const sp of LOOK_SPEC[edTab()]) {
    if (sp.need && !sp.need()) { hidden = hidden || !!sp.group || sp.k === "media_shift"; continue; }
    if (sp.group) {
      const g = document.createElement("div");
      g.className = "sl-group";
      g.textContent = sp.group;
      box.appendChild(g);
      continue;
    }
    const row = document.createElement("label");
    row.className = "sl";
    row.innerHTML = `<span>${sp.label}</span><input type="range" min="${sp.min}" max="${sp.max}" step="${sp.step}"><b></b>`;
    const input = row.querySelector("input"), val = row.querySelector("b");
    input.value = look[sp.k];
    val.textContent = lookText(sp, Number(input.value));
    input.oninput = () => {
      editing.own[sp.k] = Number(input.value);
      editing.lookDirty = true;
      val.textContent = lookText(sp, Number(input.value));
      requestStill(150);
    };
    box.appendChild(row);
  }
  $("edLookHint").textContent = hidden
    ? "Картинку или гифку добавляют в «Настройки → Оформление», а здесь двигают её в этом клипе." : "";
}

// The clip's own webcam (stream clips cut with the webcam): where, how big, which part of the frame.
const CAM_WAS = { cam_pos: "top", cam_height: 0, cam_width: 1, cam_bands: "blur" };  // clips from before 1.6
function edHasCam(c) { return S.mode !== "video" && (c.frame || {}).layout === "facecam" && !!c.facecam && !(c.frame || {}).split; }
function edCamStart(c) { return { ...CAM_WAS, ...((c.style || {}).cam || {}), box: { ...c.facecam } }; }

function renderEdCam() {
  const ed = editing, on = !!ed && edHasCam(ed.clip);
  $("edCam").classList.toggle("hidden", !on);
  if (!on) return;
  const c = ed.cam;
  document.querySelectorAll("#edCamPos button").forEach((b) => b.classList.toggle("on", b.dataset.pos === c.cam_pos));
  const h = c.cam_height >= 0.2 ? Math.round(c.cam_height * 100) : 19;
  $("edCamH").value = h; $("edCamH").nextElementSibling.textContent = camHeightText(h);
  $("edCamW").value = Math.round(c.cam_width * 100); $("edCamW").nextElementSibling.textContent = Math.round(c.cam_width * 100) + "%";
}
function edCamChanged(delay) { editing.camDirty = true; renderEdCam(); requestStill(delay); }
document.querySelectorAll("#edCamPos button").forEach((b) => {
  b.onclick = () => { if (!editing) return; editing.cam.cam_pos = b.dataset.pos; edCamChanged(0); };
});
$("edCamH").oninput = () => { const v = Number($("edCamH").value); editing.cam.cam_height = v < 20 ? 0 : v / 100; edCamChanged(200); };
$("edCamW").oninput = () => { editing.cam.cam_width = Number($("edCamW").value) / 100; edCamChanged(200); };
$("edCamReset").onclick = () => { if (!editing) return; editing.cam = edCamStart(editing.clip); edCamChanged(0); };
$("edCamPick").onclick = async () => {  // the webcam picker, on this clip's own frame
  const ed = editing;
  if (!ed || !ed.ready) return;
  camFor = "edit";
  $("camTitle").textContent = "Где вебка в этом клипе";
  $("camModal").classList.remove("hidden");
  $("camErr").textContent = ""; $("camImg").removeAttribute("src"); $("camLoading").classList.remove("hidden");
  $("camAuto").innerHTML = '<i class="ti ti-restore"></i>Как было';
  $("camAuto").disabled = false; $("camAutoNote").textContent = "";
  autoRect = { ...ed.clip.facecam };
  rect = null; drawRect();
  const res = await api.edit_frame(ed.clip.file, Math.min(Math.max(ed.p, ed.s), ed.e - 0.2));
  $("camLoading").classList.add("hidden");
  if (res.error) { $("camErr").textContent = res.error; return; }
  $("camImg").onload = () => { rect = { ...ed.cam.box }; drawRect(); };
  $("camImg").src = res.img;
};

$("edLookReset").onclick = () => {
  if (!editing) return;
  editing.own = {};
  editing.lookDirty = true;
  renderLook();
  requestStill(0);
};

// --- subtitles word by word ---------------------------------------------------------------------
// ed.words: {s, e, w (text now), was (text when the window opened)}. Words outside the clip stay in the
// list unseen: they come back with the clip's edges.

function wordIn(ed, x) { return x.e > ed.s && x.s < ed.e; }  // as subs.build_ass
function wordsToSend(ed) {  // an added word left empty is no word
  return ed.wordsDirty ? ed.words.filter((x) => x.w || x.was).map((x) => [x.s, x.e, x.w]) : null;
}

function renderWords() {
  const ed = editing, box = $("edWords");
  box.innerHTML = "";
  ed.wordEls = [];
  ed.wordsKey = ed.s + "|" + ed.e;
  if (!ed.words) return;
  for (const x of ed.words) {
    if (!wordIn(ed, x)) continue;
    const el = document.createElement("span");
    el.className = "ed-w";
    el.contentEditable = "plaintext-only";
    el.spellcheck = false;
    el.dataset.was = x.was || "слово";
    el.textContent = x.w;
    el.classList.toggle("changed", x.w !== x.was);
    el.onfocus = () => {
      ed.wordAt = x.w;  // Escape brings it back
      $("edVideo").pause();
      edSeek(Math.min(x.e, Math.max(x.s, ed.s)) + 0.01);
      requestStill(250);
    };
    el.oninput = () => setWord(x, el);
    el.onblur = () => {  // <br> and spaces left by the typing
      const t = x.w;
      if (el.textContent !== t || el.childElementCount) el.textContent = t;
    };
    el.onkeydown = (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        const next = el.nextElementSibling;
        if (next) focusWord(next); else el.blur();
      } else if (e.key === "Escape") {
        e.stopPropagation();  // only this word, the window stays
        el.textContent = ed.wordAt;
        setWord(x, el);
        el.blur();
      }
    };
    box.appendChild(el);
    ed.wordEls.push([x, el]);
  }
  const off = !S[edTab() === "video" ? "v_subtitles" : "subtitles"];
  $("edWordsHint").textContent = off ? "Субтитры выключены в настройках: слова в клипе не появятся."
    : !ed.words.length ? "Речи в клипе не услышал. Поставь плеер на нужное место и нажми «Добавить слово»."
    : "Щёлкни по слову и исправь. Сотри слово целиком, и его не будет в субтитрах. Enter — следующее слово.";
  markWord();
}

function setWord(x, el) {
  const ed = editing;
  x.w = el.textContent.replace(/\s+/g, " ").trim();
  if (!x.w) el.textContent = "";  // really empty: the struck-out old word shows
  el.classList.toggle("changed", x.w !== x.was);
  ed.wordsDirty = ed.words.some((y) => y.w !== y.was);
  $("edWordsReset").disabled = !ed.wordsDirty;
  markWord();
  requestStill(600);
}

function focusWord(el) {
  el.focus();
  getSelection().selectAllChildren(el);
}

function markWord() {  // the word being said where the player stands
  const ed = editing;
  if (!ed || !ed.wordEls) return;
  if (ed.wordsKey !== ed.s + "|" + ed.e && !edDrag) { renderWords(); return; }  // the clip's edges moved
  let cur = null;
  for (const pair of ed.wordEls) if (pair[0].s <= ed.p + 0.02 && pair[0].w) cur = pair;
  if (cur && ed.p > cur[0].e + 0.6) cur = null;
  const el = cur && cur[1];
  if (el === ed.wordNow) return;
  if (ed.wordNow) ed.wordNow.classList.remove("now");
  ed.wordNow = el;
  if (!el) return;
  el.classList.add("now");
  const box = $("edWords");  // keep it in sight without scrolling the window itself
  if (el.offsetTop < box.scrollTop || el.offsetTop + el.offsetHeight > box.scrollTop + box.clientHeight)
    box.scrollTop = el.offsetTop - 8;
}

$("edWordAdd").onclick = () => {
  const ed = editing;
  if (!ed || !ed.words) return;
  $("edVideo").pause();
  const at = Math.min(Math.max(ed.p, ed.s), ed.e - 0.3);
  // Right where the player stands: the word being said there ends earlier (the recognition often
  // stretches a word over the silence after it); only a word that has just begun is let finish.
  const before = ed.words.filter((x) => x.s <= at).pop();
  let s = at;
  if (before && before.e > at) {
    if (at - before.s > 0.15) before.e = at; else s = Math.min(before.e, before.s + 0.3);
    before.e = Math.min(before.e, s);
  }
  const next = ed.words.find((x) => x.s > s);
  const e = Math.max(s + 0.2, Math.min(s + 0.6, next ? next.s : s + 0.6));
  const x = { s, e, w: "", was: "", s0: s, e0: e };
  ed.words.push(x);
  ed.words.sort((m, n) => m.s - n.s);
  renderWords();
  const made = ed.wordEls.find((p) => p[0] === x);
  if (made) focusWord(made[1]);
};

$("edWordsReset").onclick = () => {
  const ed = editing;
  if (!ed || !ed.words) return;
  ed.words = ed.words.filter((x) => x.was);
  for (const x of ed.words) Object.assign(x, { w: x.was, s: x.s0, e: x.e0 });
  ed.wordsDirty = false;
  $("edWordsReset").disabled = true;
  renderWords();
  requestStill(0);
};

// --- the clip's ad break --------------------------------------------------------------------------
// ed.adOwn: {} (the program picks the place), {off: true} or {at: second of the original}; ed.adInfo:
// what the engine says (null = the tab has no ad on).

let adAsk = 0;
async function loadEdAd() {
  const ed = editing, seq = ++adAsk;
  const r = await api.edit_ad(ed.clip.file, S.mode, ed.s, ed.e, wordsToSend(ed));
  if (editing !== ed || seq !== adAsk) return;
  ed.adInfo = r && !r.none && !r.error ? r : null;
  if (ed.adInfo && !ed.adDirty) ed.adOwn = { ...(r.own || {}) };
  ed.adKey = ed.s + "|" + ed.e;
  renderEdAd();
}

function edAdAt(ed) {  // second of the original the ad stands at, null = none in this clip
  const i = ed.adInfo;
  if (!i || ed.adOwn.off) return null;
  const len = ed.e - ed.s;
  if (ed.adOwn.at != null && len > 2 * i.edge + 1) return Math.min(ed.e - i.edge, Math.max(ed.s + i.edge, ed.adOwn.at));
  return i.at;
}

function renderEdAd() {
  const ed = editing, i = ed && ed.adInfo;
  $("edAd").classList.toggle("hidden", !i);
  if (!i) { $("edAdMark").classList.add("hidden"); return; }
  const at = edAdAt(ed), own = ed.adOwn.at != null;
  $("edAdSw").classList.toggle("on", !ed.adOwn.off);
  $("edAdMark").classList.toggle("hidden", at == null);
  if (at != null) $("edAdMark").style.left = edPct(at);
  $("edAdText").textContent = ed.adOwn.off ? "выключена"
    : at == null ? `нет: клип короче ${i.min} секунд`
    : `на ${mmss(at - ed.s)}, займёт ${secText(i.length)} с` + (own ? "" : " (место выбрано само)");
  $("edAdHere").disabled = !!ed.adOwn.off;
  $("edAdAuto").disabled = !!ed.adOwn.off || !own;
}

function setEdAd(own) {
  editing.adOwn = own;
  editing.adDirty = true;
  renderEdAd();
}
$("edAdSw").onclick = () => { if (editing) setEdAd(editing.adOwn.off ? {} : { off: true }); };
$("edAdHere").onclick = () => {
  const ed = editing;
  if (!ed) return;
  $("edVideo").pause();
  setEdAd({ at: snap(Math.min(ed.e, Math.max(ed.s, ed.p))) });
};
$("edAdAuto").onclick = () => { if (editing) { setEdAd({}); loadEdAd(); } };

// --- timeline -----------------------------------------------------------------------------------

function edPct(t) { const ed = editing; return ((t - ed.a) / (ed.b - ed.a) * 100) + "%"; }

function renderTimeline() {
  const ed = editing, c = ed.clip;
  Object.assign($("edSel").style, { left: edPct(ed.s), width: `calc(${edPct(ed.a + ed.e - ed.s)})` });
  Object.assign($("edOld").style, { left: edPct(c.start), width: `calc(${edPct(ed.a + c.end - c.start)})` });
  $("edHead").style.left = edPct(ed.p);
  $("edClock").textContent = `${mmss(Math.min(Math.max(ed.p, ed.s), ed.e) - ed.s)} / ${mmss(ed.e - ed.s)}`;
  const was = Math.round(c.end - c.start), now = Math.round(ed.e - ed.s);
  const shift = (d) => Math.abs(d) < 0.5 ? "" : ` <small>${d < 0 ? "раньше на " + Math.round(-d) : "позже на " + Math.round(d)} с</small>`;
  $("edTimes").innerHTML = `Начало <b>${hms(ed.s)}</b>${shift(ed.s - c.start)} · Конец <b>${hms(ed.e)}</b>${shift(ed.e - c.end)}`
    + ` · Длина <b>${now} с</b>` + (now !== was ? ` (была ${was} с)` : "")
    + (edAdAt(ed) != null ? ` + ${secText(ed.adInfo.length)} с рекламы` : "")
    + `. Время — место в ${S.mode === "video" ? "исходном видео" : "записи стрима"}.`;
  renderEdAd();
  markWord();
}

function edSeek(t) {
  const ed = editing;
  ed.p = Math.min(ed.b, Math.max(ed.a, t));
  const v = $("edVideo");
  if (ed.ready && v.readyState >= 1) v.currentTime = Math.max(0, ed.p - ed.a);
  if (ed.geo && Math.abs(ed.p - ed.stillAt) > 0.15) stillShown(false);  // the live frame takes over
  renderTimeline();
}

// The frame in the middle of the player: the clip drawn live from the video by the layout's rectangles
// (plus its captions/picture as a transparent layer); when paused, the exact frame rendered by ffmpeg
// (with subtitles) covers it.
function stillShown(on) { $("edStill").classList.toggle("off", !on); }

function edDraw(ed) {
  if (!ed || editing !== ed) return;  // one loop per opening, ends with it
  requestAnimationFrame(() => edDraw(ed));
  const v = $("edVideo"), g = ed.geo, cv = $("edCanvas");
  if (!g || !ed.ready || v.readyState < 2 || (v.paused && !ed.dirty)) return;
  ed.dirty = false;
  const r = cv.getBoundingClientRect(), dpr = window.devicePixelRatio || 1;
  const W = Math.round(r.width * dpr), H = Math.round(r.height * dpr);
  if (!W || !H) return;
  if (cv.width !== W || cv.height !== H) { cv.width = W; cv.height = H; }
  const f = $("edFiller");
  if (g.filler_url && f.dataset.url !== g.filler_url) { f.dataset.url = g.filler_url; f.src = g.filler_url; }
  if (!v.paused && f.getAttribute("src") && f.paused) f.play().catch(() => {});
  if (v.paused && !f.paused) f.pause();
  const len = Math.max(0.1, ed.e - ed.s);
  drawClip(cv.getContext("2d"), W, H, v, g, { filler: f, progress: (ed.p - ed.s) / len });
}
window.addEventListener("resize", () => { if (editing) editing.dirty = true; });
$("edVideo").addEventListener("seeked", () => { if (editing) editing.dirty = true; });
$("edVideo").addEventListener("loadeddata", () => { if (editing) editing.dirty = true; });

let edDrag = null;
$("edTrack").addEventListener("pointerdown", (e) => {
  if (!editing || e.button !== 0) return;
  const ed = editing, r = $("edTrack").getBoundingClientRect();
  const at = (x) => ed.a + Math.min(1, Math.max(0, (x - r.left) / r.width)) * (ed.b - ed.a);
  const h = e.target.closest(".ed-h"), inSel = e.target.closest(".ed-sel");
  const adMark = e.target.closest(".ed-ad-mark");
  edDrag = { mode: adMark ? "ad" : h ? h.dataset.h : inSel ? "move" : "seek", at, t0: at(e.clientX), s0: ed.s, e0: ed.e };
  if (edDrag.mode === "move") $("edSel").classList.add("dragging");
  $("edVideo").pause();
  $("edTrack").setPointerCapture(e.pointerId);
  if (edDrag.mode === "seek") edSeek(snap(edDrag.t0));
  e.preventDefault();
});
$("edTrack").addEventListener("pointermove", (e) => {
  if (!edDrag || !editing) return;
  const ed = editing, d = edDrag, t = d.at(e.clientX);
  if (d.mode === "l") {
    ed.s = snap(Math.min(ed.e - EDIT_MIN, Math.max(ed.a, ed.e - EDIT_MAX, t)));
    edSeek(ed.s);
  } else if (d.mode === "r") {
    ed.e = snap(Math.max(ed.s + EDIT_MIN, Math.min(ed.b, ed.s + EDIT_MAX, t)));
    edSeek(ed.e);
  } else if (d.mode === "move") {
    const len = d.e0 - d.s0;
    ed.s = snap(Math.min(ed.b - len, Math.max(ed.a, d.s0 + t - d.t0)));
    ed.e = snap(ed.s + len);
    edSeek(ed.s);
  } else if (d.mode === "ad") {
    const i = ed.adInfo;
    ed.adOwn = { at: snap(Math.min(ed.e - i.edge, Math.max(ed.s + i.edge, t))) };
    ed.adDirty = true;
    edSeek(ed.adOwn.at);
  } else {
    edSeek(snap(t));
  }
});
function edDragEnd() {
  if (!edDrag) return;
  $("edSel").classList.remove("dragging");
  edDrag = null;
  markWord();
  if (editing && editing.adInfo && editing.adKey !== editing.s + "|" + editing.e) loadEdAd();
  requestStill(0);
}
$("edTrack").addEventListener("pointerup", edDragEnd);
$("edTrack").addEventListener("pointercancel", edDragEnd);

// --- player -------------------------------------------------------------------------------------

function edPlay() {
  const ed = editing, v = $("edVideo");
  if (!ed || !ed.ready) return;
  if (!v.paused) { v.pause(); return; }
  if (ed.p < ed.s - 0.05 || ed.p >= ed.e - 0.1) edSeek(ed.s);
  v.play().catch(() => {});
}

function edTick() {
  const ed = editing, v = $("edVideo");
  if (!ed || v.paused) return;
  ed.p = ed.a + v.currentTime;
  if (ed.p >= ed.e) { v.pause(); ed.p = ed.e; }
  renderTimeline();
  requestAnimationFrame(edTick);
}

$("edVideo").addEventListener("play", () => {
  $("edPlay").innerHTML = '<i class="ti ti-player-pause"></i>';
  if (editing && editing.geo) stillShown(false);
  requestAnimationFrame(edTick);
});
$("edVideo").addEventListener("pause", () => { $("edPlay").innerHTML = '<i class="ti ti-player-play"></i>'; if (editing) requestStill(200); });
$("edVideo").addEventListener("loadedmetadata", () => { if (editing) edSeek(editing.p); });
$("edPlay").onclick = edPlay;
$("edToStart").onclick = () => { if (editing) { $("edVideo").pause(); edSeek(editing.s); requestStill(200); } };
$("edToEnd").onclick = () => { if (editing) { $("edVideo").pause(); edSeek(Math.max(editing.s, editing.e - 3)); requestStill(200); } };
$("edMute").onclick = () => {
  const v = $("edVideo");
  v.muted = !v.muted;
  $("edMute").innerHTML = `<i class="ti ti-volume${v.muted ? "-off" : ""}"></i>`;
};
document.addEventListener("keydown", (e) => {
  if (!editing || $("editModal").classList.contains("hidden")) return;
  if (e.key === "Escape") { closeEdit(); return; }
  if (e.target.closest("textarea, input, .ed-w")) return;
  if (e.key === " ") { e.preventDefault(); edPlay(); }
  else if (e.key === "ArrowLeft" || e.key === "ArrowRight") {
    e.preventDefault();
    $("edVideo").pause();
    edSeek(editing.p + (e.key === "ArrowLeft" ? -1 : 1) * (e.shiftKey ? 5 : 1));
    requestStill(300);
  }
});

// --- the clip's frame as it will be ------------------------------------------------------------

let stillTimer = null, stillSeq = 0;
function requestStill(delay) {
  clearTimeout(stillTimer);
  stillTimer = setTimeout(async () => {
    const ed = editing;
    if (!ed || !ed.ready || !$("edVideo").paused) return;
    const seq = ++stillSeq;
    $("edStillWait").classList.add("on");
    const t = Math.min(Math.max(ed.p, ed.s), ed.e - 0.2);
    const res = await api.edit_still(ed.clip.file, S.mode, edLook(), t, $("editTop").value,
                                     S.mode === "video" ? $("editBottom").value : "", wordsToSend(ed),
                                     edHasCam(ed.clip) ? ed.cam : null);
    if (seq !== stillSeq || editing !== ed) return;
    $("edStillWait").classList.remove("on");
    if (!res || !res.img) return;
    $("edStill").src = res.img;
    $("edLayer").src = res.layer || "";
    if (res.geo) { ed.geo = res.geo; ed.dirty = true; }
    ed.stillAt = t;
    // shown only if it is the frame the player stands on (paused outside the clip: the live one stays)
    stillShown($("edVideo").paused && Math.abs(t - ed.p) < 0.3);
  }, delay);
}
$("editTop").addEventListener("input", () => requestStill(600));
$("editBottom").addEventListener("input", () => requestStill(600));

// --- open / save --------------------------------------------------------------------------------

async function openEdit(c, card) {
  const a = Math.max(0, c.start - EDIT_PAD);
  editing = { clip: c, card, a, b: c.end + EDIT_PAD, s: c.start, e: c.end, p: c.start, ready: false,
              own: { ...(c.look || {}) }, lookDirty: false, geo: null, stillAt: -1, dirty: false,
              words: null, wordEls: null, wordsDirty: false, wordNow: null,
              adOwn: {}, adInfo: null, adDirty: false, adKey: "", cam: edHasCam(c) ? edCamStart(c) : null, camDirty: false };
  const ed = editing, twitch = S.mode !== "video", v = $("edVideo");
  v.pause(); v.removeAttribute("src"); v.load();
  $("edStill").src = c.thumb || "";
  $("edLayer").src = "";
  stillShown(true);
  const cv = $("edCanvas");
  cv.getContext("2d").clearRect(0, 0, cv.width, cv.height);
  requestAnimationFrame(() => edDraw(ed));
  $("edStrip").style.backgroundImage = "";
  $("edLoading").classList.remove("hidden");
  $("edLoadText").textContent = twitch ? "Скачиваю кусок стрима вокруг клипа, это секунд 15–30" : "Готовлю видео";
  $("editTop").value = c.top_text || "";
  $("editBottom").value = c.bottom_text || "";
  $("editBottomWrap").classList.toggle("hidden", twitch);
  $("editHint").textContent = "Тяни края рамки под плеером: клип станет короче или длиннее, до минуты в каждую сторону. "
    + "Пробел — смотреть. Пересоберётся только этот клип, " + (twitch ? "это около минуты." : "это около полуминуты.");
  $("editErr").textContent = "";
  $("editSave").disabled = false;
  $("editSave").textContent = "Пересобрать";
  renderLook();
  renderEdCam();
  $("edWords").innerHTML = "";
  $("edWordsHint").textContent = "";
  $("edWordsReset").disabled = true;
  renderEdAd();
  loadEdAd();
  api.edit_words(c.file).then((r) => {  // at once, the video may still be downloading
    if (editing !== ed || !r || !r.words) return;
    ed.words = r.words.map(([s, e, w]) => ({ s, e, w, was: w, s0: s, e0: e }));
    renderWords();
  });
  renderTimeline();
  $("editModal").classList.remove("hidden");
  $("editModal").querySelector(".edit-card").scrollTop = 0;
  const res = await api.edit_open(c.file, S.mode);
  if (editing !== ed) return;
  if (res.error) { $("edLoadText").textContent = res.error; $("edLoading").querySelector("i").classList.add("hidden"); return; }
  $("edLoading").querySelector("i").classList.remove("hidden");
  Object.assign(ed, { a: res.a, b: res.b, ready: true });
  ed.s = Math.max(ed.a, ed.s); ed.e = Math.min(ed.b, ed.e);
  $("edStrip").style.backgroundImage = `url("${res.strip}")`;
  v.src = res.video;
  v.addEventListener("loadeddata", () => { if (editing === ed) $("edLoading").classList.add("hidden"); }, { once: true });
  renderTimeline();
  requestStill(0);
}

function closeEdit() {
  const v = $("edVideo");
  v.pause(); v.removeAttribute("src"); v.load();
  $("editModal").classList.add("hidden");
  editing = null;
}

$("editSave").onclick = async () => {
  if (!editing) return;
  $("edVideo").pause();
  $("editSave").disabled = true;
  $("editSave").textContent = "Пересобираю…";
  const twitch = S.mode !== "video";
  const ed = editing, c = ed.clip;
  const moved = Math.abs(ed.s - c.start) > 0.05 || Math.abs(ed.e - c.end) > 0.05;
  const res = await api.rerender(c.file, $("editTop").value, twitch ? "" : $("editBottom").value, S.mode,
                                 moved ? ed.s : null, moved ? ed.e : null, ed.lookDirty ? ed.own : null, wordsToSend(ed), ed.adDirty ? ed.adOwn : null,
                                 ed.camDirty ? ed.cam : null);
  if (res.error) {
    if (editing !== ed) return;
    $("editErr").textContent = res.error;
    $("editSave").disabled = false;
    $("editSave").textContent = "Пересобрать";
    return;
  }
  if (ed.card.isConnected) ed.card.replaceWith(clipCard(res.clip));  // even if the window was closed meanwhile
  if (editing === ed) closeEdit();
};
$("editCancel").onclick = closeEdit;
$("editClose").onclick = closeEdit;

async function save(patch) {
  const res = await api.save_settings(patch);
  if (res.settings) { S = res.settings; renderHeader(); schedulePreview(); }
  if (res.presets) { PRESETS = res.presets; renderPresets(); }
  return res;
}

// --- events from Python -----------------------------------------------------

window.App = {
  onEvent(e) {
    if (e.kind === "update") { this.onUpdate(e); return; }
    if (e.kind === "adbreak") {
      setProgress(e.text, e.frac);
      if (e.end) setTimeout(() => $("progress").classList.add("hidden"), 6000);
      return;
    }
    if (e.mode && live[e.mode] !== undefined) {  // remember the running cut of every tab
      if (e.kind === "start") live[e.mode] = { clips: [], text: "Начинаю", frac: 0, eta: null };
      const l = live[e.mode];
      if (l && e.kind === "progress") Object.assign(l, { text: e.text, frac: e.frac, eta: e.eta });
      if (l && e.kind === "clip") l.clips.push(e.clip);
      if (l && e.kind === "rated") l.clips = e.clips;
      if (["done", "stopped", "error"].includes(e.kind)) live[e.mode] = null;
    }
    if (e.kind === "queue") { setQueue(e); return; }
    if (e.kind === "selfcheck_progress") { $("checkNow").textContent = `Проверяю: ${e.name}…`; return; }
    if (e.kind === "selfcheck_fail") {
      const st = (e.steps || []).find((x) => x.status === "fail") || {};
      showError(`Проверка системы нашла проблему — ${st.name}: ${st.detail}` + (st.fix ? `. ${st.fix}` : ""));
      renderCheck(e);
      return;
    }
    if (e.kind === "folder") {  // the standard clip folder is closed to the program: the clips go elsewhere
      S[e.key] = e.path; renderSettings();
      $("folderNote").textContent = "Система не даёт программе сохранять в папку с видео, поэтому клипы " +
        `сохранятся в «${e.path}». Поменять папку: Настройки → Общее.`;
      $("folderNote").classList.remove("hidden");
      return;
    }
    if (e.mode && e.mode !== S.mode) {  // a job of the other tab (e.g. Twitch auto-cut): just a note here
      const tab = TAB_NAMES[e.mode];
      if (e.kind === "progress" || e.kind === "start") setProgress(`Идёт нарезка во вкладке «${tab}»`, null);
      if (e.kind === "done") setProgress(`Во вкладке «${tab}» готово: ${clipsWord(e.count)}`, null);
      if (e.kind === "error" || e.kind === "stopped") $("progress").classList.add("hidden");
      return;  // the button here stays "Сделать клипы": starting simply reports the other job
    }
    if (e.kind === "start") {
      busyMode = S.mode; renderGo();
      clearClips(); $("err").textContent = "";
      $("folderNote").classList.add("hidden");
      setProgress("Начинаю", 0);
      renderResultsHead();
    } else if (e.kind === "progress") {
      setProgress(e.text, e.frac, e.eta);
    } else if (e.kind === "clip") {
      if ($("grid").children.length === 0) $("resultsTitle").textContent = "Готовые клипы";
      addClip(e.clip);
    } else if (e.kind === "rated") {
      showRated(e.clips);
    } else if (e.kind === "done") {
      busyMode = null; renderGo(); lastFolder = e.folder;
      refreshHistory();
      setProgress(e.count ? `Готово · ${clipsWord(e.count)}${e.note ? ". " + e.note : ""}`
        : e.all_used ? "Новых моментов не нашлось: все яркие уже нарезаны раньше. Чтобы нарезать заново, выключи «Не повторять моменты» в настройках"
        : e.note ? e.note
        : "Ярких моментов не нашлось. Попробуй поднять ползунки в настройках", 1);
      if (e.free_short && lic) {
        freeNote(e.parts_total
          ? `Бесплатная версия нарезала первые ${e.count} из ${e.parts_total} частей: ${clipsWord(lic.per_day)} в день.`
          : `Бесплатная версия делает ${clipsWord(lic.per_day)} в день, поэтому клипов меньше, чем в настройках.`);
      }
    } else if (e.kind === "stopped") {
      busyMode = null; renderGo(); setProgress("Остановлено", null); renderResultsHead();
    } else if (e.kind === "error") {
      busyMode = null; renderGo(); $("progress").classList.add("hidden"); showError(e.message, !!e.limit);
      renderResultsHead();
    } else if (e.kind === "watch") {
      $("watchStatus").textContent = e.text || "";
    } else if (e.kind === "dropped") {
      onDropped(e.path, e.paths);
    }
  },
  onUpdate(e) {
    const { kind, ...state } = e;
    upd = state;
    renderUpdate();
  },
};

// --- main screen ------------------------------------------------------------

$("go").onclick = async () => {
  if (isBusy()) {
    if (queueItems.length && !await ask("Остановить нарезку?",
        `Остановится текущая нарезка, и очередь (${queueItems.length}) очистится. Готовые клипы останутся.`, "Остановить")) return;
    api.stop(); setProgress("Останавливаю", null); return;
  }
  startCut($("source").value);
};
$("addQueue").onclick = () => startCut($("source").value);
$("source").addEventListener("keydown", (e) => { if (e.key === "Enter") $("go").click(); });
$("source").addEventListener("input", () => { $("err").textContent = ""; rangeFromLink(); });

// --- «Только отрезок»: clips only from one stretch of the record -----------------------------------
// Each tab keeps its own stretch while the program is open (not saved: it belongs to one record).
const ranges = { twitch: { on: false, from: "", to: "", link: false }, video: { on: false, from: "", to: "", link: false } };

// "1:20:00", "80:00" (m:ss), "1ч20м", "1h20m30s", "90" (minutes) -> seconds; null = empty; NaN = can't read
function parseTime(text) {
  const t = String(text || "").trim().toLowerCase().replace(/\s+/g, "").replace(",", ".");
  if (!t) return null;
  if (/^\d+(\.\d+)?$/.test(t)) return Math.round(parseFloat(t) * 60);
  if (/^\d+(:\d{1,2}){1,2}$/.test(t)) {
    const p = t.split(":").map(Number);
    if (p.slice(1).some((x) => x > 59)) return NaN;
    return p.reduce((s, x) => s * 60 + x, 0);
  }
  const m = /^(?:(\d+)(?:ч|h))?(?:(\d+)(?:м|мин|m))?(?:(\d+)(?:с|сек|s))?$/.exec(t);
  if (m && (m[1] || m[2] || m[3])) return (+(m[1] || 0)) * 3600 + (+(m[2] || 0)) * 60 + (+(m[3] || 0));
  return NaN;
}

function spanLength(sec) {
  const h = Math.floor(sec / 3600), m = Math.floor(sec % 3600 / 60), s = Math.round(sec % 60);
  return h ? `${h} ч${m ? ` ${m} мин` : ""}` : m ? `${m} мин${s ? ` ${s} с` : ""}` : `${s} с`;
}

// [start, end] for api.start (end null = to the end), null = the whole record, false = can't be read
function rangeSpan() {
  const r = ranges[S.mode];
  if (!r.on) return null;
  const a = parseTime(r.from), b = parseTime(r.to);
  if (Number.isNaN(a) || Number.isNaN(b)) return false;
  if (b != null && b - (a || 0) < 30) return false;
  if (!a && b == null) return null;
  return [a || 0, b];
}

function renderRange() {
  drawRange();
  if (S.mode === "video" && S.v_cut === "parts") refreshPartsHint();
}

function drawRange() {
  const r = ranges[S.mode];
  $("rangeSw").classList.toggle("on", r.on);
  $("rangeSw").setAttribute("aria-checked", String(r.on));
  $("rangeFields").classList.toggle("hidden", !r.on);
  if ($("rangeFrom").value !== r.from && document.activeElement !== $("rangeFrom")) $("rangeFrom").value = r.from;
  if ($("rangeTo").value !== r.to && document.activeElement !== $("rangeTo")) $("rangeTo").value = r.to;
  const a = parseTime(r.from), b = parseTime(r.to);
  $("rangeFrom").classList.toggle("bad", r.on && Number.isNaN(a));
  $("rangeTo").classList.toggle("bad", r.on && (Number.isNaN(b) || (b != null && !Number.isNaN(a) && b - (a || 0) < 30)));
  let hint = "";
  if (!r.on) hint = S.mode === "video" ? "клипы из всего видео" : "клипы из всего стрима";
  else if (Number.isNaN(a) || Number.isNaN(b)) hint = "время пиши так: 1:20:00, 1ч20м или 80 (минут)";
  else if (b != null && b <= (a || 0)) hint = "конец должен быть позже начала";
  else if (b != null && b - (a || 0) < 30) hint = "нужно хотя бы 30 секунд";
  else if (!a && b == null) hint = "укажи, с какого места или до какого";
  else hint = (b == null ? `с ${hms(a)} до конца записи` : `${hms(a || 0)} – ${hms(b)} · ${spanLength(b - (a || 0))}`)
    + (r.link ? " · начало взято из ссылки" : "");
  $("rangeHint").textContent = hint;
}

$("rangeSw").onclick = () => {
  const r = ranges[S.mode];
  r.on = !r.on;
  renderRange();
  if (r.on && !r.from) $("rangeFrom").focus();
};
$("rangeLbl").onclick = (e) => { e.preventDefault(); $("rangeSw").click(); };
for (const [id, key] of [["rangeFrom", "from"], ["rangeTo", "to"]]) {
  $(id).addEventListener("input", () => {
    ranges[S.mode][key] = $(id).value;
    if (key === "from") ranges[S.mode].link = false;
    $("err").textContent = "";
    renderRange();
  });
  $(id).addEventListener("change", () => {  // tidy what was typed: 1ч20м -> 1:20:00
    const v = parseTime($(id).value);
    if (v != null && !Number.isNaN(v)) { ranges[S.mode][key] = $(id).value = hms(v); renderRange(); }
  });
  $(id).addEventListener("keydown", (e) => { if (e.key === "Enter") $("go").click(); });
}

// A Twitch / Kick / YouTube link to a moment (…?t=1h20m30s): the stretch starts there.
function rangeFromLink() {
  const m = /[?&#]t=((?:\d+h)?(?:\d+m)?(?:\d+s?)?)(?:&|$)/i.exec($("source").value.trim());
  const r = ranges[S.mode];
  if (!m || !m[1]) {
    if (r.link) { r.link = false; r.from = ""; if (!r.to) r.on = false; renderRange(); }
    return;
  }
  const v = /^\d+$/.test(m[1]) ? Number(m[1]) : parseTime(m[1]);
  if (!v || Number.isNaN(v) || (r.from && !r.link)) return;  // something typed by hand wins
  Object.assign(r, { on: true, from: hms(v), link: true });
  renderRange();
}
$("pickFile").onclick = async () => {
  const f = await api.pick_file();
  if (f) { $("source").value = f; $("err").textContent = ""; }
};
$("openFolder").onclick = () => api.open_output(lastFolder, S.mode);

$("watchSw").onclick = async () => {
  if (!S.channel) { $("onboard").classList.remove("hidden"); $("obChannel").focus(); return; }
  await save({ watch: !S.watch });
};

$("obSave").onclick = async () => {
  $("obErr").textContent = "";
  const res = await save({ channel_input: $("obChannel").value, watch: true });
  if (res.error) $("obErr").textContent = res.error;
  else renderSettings();
};
$("obChannel").addEventListener("keydown", (e) => { if (e.key === "Enter") $("obSave").click(); });

// --- files dragged from Explorer: Python gets the full path (app.Api._on_drop), this page the place ---

const VIDEO_EXT = /\.(mp4|mkv|flv|mov|ts|webm|avi|m4v|wmv)$/i;
const MEDIA_EXT = /\.(png|jpe?g|webp|gif|mp4|mov|webm)$/i;
let dropZone = null;

function zoneAt(target) {
  const z = target && target.closest ? target.closest("[data-drop]") : null;
  return z && z.offsetParent !== null ? z : null;  // only a field that is on screen
}
function markZone(z) {
  document.querySelectorAll(".drop-zone.drop-on").forEach((e) => { if (e !== z) e.classList.remove("drop-on"); });
  if (z) z.classList.add("drop-on");
}
document.addEventListener("dragover", (e) => {
  e.preventDefault();
  const z = zoneAt(e.target) || $("source").parentElement;
  markZone(z);
});
document.addEventListener("dragleave", (e) => { if (!e.relatedTarget) markZone(null); });
document.addEventListener("drop", (e) => {
  e.preventDefault();
  const z = zoneAt(e.target);
  dropZone = z ? z.dataset.drop : "source";
  markZone(null);
});

async function onDropped(path, paths) {
  const zone = dropZone;
  dropZone = null;
  if (zone === "source") {
    const videos = (paths || [path]).filter((p) => VIDEO_EXT.test(p));
    if (videos.length > 1) {  // several files at once: all of them into the queue
      for (const v of videos) await startCut(v);
      return;
    }
    const isFolder = S.film && !/\.[a-z0-9]{2,4}$/i.test(path);  // «Кино»: папка сериала
    if (!VIDEO_EXT.test(path) && !isFolder) { $("err").textContent = "Это не видео. Перетащи файл MP4, MKV, MOV и т.п."; return; }
    $("source").value = path; $("err").textContent = "";
    if (S.mode === "video" && S.v_cut === "parts") refreshPartsHint();
  } else if (zone === "ad_file") {
    if (!MEDIA_EXT.test(path)) return;
    adView = "ad";
    await save({ [K("ad_file")]: path });
    renderAd();
  } else if (zone === "anim_file") {
    if (!/\.(mp4|mov|webm|mkv)$/i.test(path)) return;
    await save({ [K("anim")]: "own", [K("anim_file")]: path });
    fillerFor = "-"; renderAnimSec(); refreshAnimPreview();
  } else if (zone === "anim_logo") {
    if (!/\.(png|jpe?g|webp|gif)$/i.test(path)) return;
    await save({ [K("anim_logo")]: path });
    renderAnimSec(); refreshAnimPreview();
  } else if (zone === "v_bottom_image" || zone === "image") {
    if (!MEDIA_EXT.test(path)) return;
    await save({ [zone]: path });
    if (zone === "image") renderPicture(); else renderSettings();
  }
}

// --- settings ---------------------------------------------------------------

// 1.6.1: all settings open in the centre column instead of the clips; the quick panel and the preview stay.
function showSettings(open, toPage) {
  if (toPage && toPage !== page) page = toPage;
  if (open) clearSearch();
  $("settingsView").classList.toggle("hidden", !open);
  $("mainView").classList.toggle("hidden", open);
  $("gear").classList.toggle("on", open);
  if (open) { renderSettings(); window.scrollTo(0, 0); }
}
$("gear").onclick = () => showSettings($("settingsView").classList.contains("hidden"));
$("closeSettings").onclick = () => showSettings(false);
document.querySelectorAll("[data-open]").forEach((b) => (b.onclick = () => showSettings(true, b.dataset.open)));

$("saveChannel").onclick = async () => {
  $("chErr").textContent = ""; $("chOk").textContent = "";
  const res = await save({ channel_input: $("channel").value });
  if (res.error) $("chErr").textContent = res.error;
  else { $("chOk").textContent = "Сохранено, вводить снова не нужно"; renderSettings(); }
};
$("channel").addEventListener("keydown", (e) => { if (e.key === "Enter") $("saveChannel").click(); });

document.querySelectorAll("[data-slider]").forEach((r) => {
  r.oninput = () => (r.nextElementSibling.textContent = r.value);
  r.onchange = () => save({ [K("sliders")]: { ...S[K("sliders")], [r.dataset.slider]: Number(r.value) } });
});
document.querySelectorAll("[data-num]").forEach((n) => {
  n.onchange = () => {
    const v = Math.round(Number(n.value));
    const ok = Math.min(Number(n.max), Math.max(Number(n.min), isNaN(v) ? S[n.dataset.num] : v));
    n.value = ok;
    save({ [n.dataset.num]: ok }).then(() => { if (S.v_cut === "parts") refreshPartsHint(); });
  };
});
document.querySelectorAll("[data-flag]").forEach((b) => {
  b.onclick = async () => { const key = K(b.dataset.flag); await save({ [key]: !S[key] }); renderSettings(); };
});
$("autostartSw").onclick = async () => {
  autostart = (await api.set_autostart(!autostart)).autostart;
  renderSettings();
};
$("changeOut").onclick = async () => {
  const d = await api.pick_folder(S.mode);
  if (d) { await save({ [K("output_dir")]: d }); renderSettings(); }
};

// --- «Место на диске»: where the program and the models are, move them to another disk -------------

let sto = null, stoAt = 0;
const gbText = (n) => (n / 1e9).toFixed(n < 1e10 ? 1 : 0).replace(".", ",") + " ГБ";
const escHtml = (t) => String(t).replace(/&/g, "&amp;").replace(/</g, "&lt;");

async function loadStorage() {
  if (Date.now() - stoAt < 30000) return;  // folder sizes take a moment: not on every redraw
  stoAt = Date.now();
  sto = await api.storage_info();
  renderStorage();
}

function renderStorage() {
  if (!sto) return;
  if (sto.error) { $("stoText").textContent = "Не получилось посчитать: " + sto.error; return; }
  $("stoText").innerHTML = (sto.program ? `Программа: <b>${escHtml(sto.program)}</b> · ${gbText(sto.program_size)}<br>` : "")
    + `Нейросети и кэш: <b>${escHtml(sto.data)}</b> · ${gbText(sto.data_size)}`;
  const other = sto.disks.filter((d) => !d.current);
  $("stoDisk").innerHTML = other.map((d) => `<option value="${d.disk}" ${d.ok ? "" : "disabled"}>Диск ${d.disk}`
    + `${d.label ? " · " + escHtml(d.label) : ""} — свободно ${gbText(d.free)}${d.ok ? "" : " (мало места)"}</option>`).join("");
  const first = other.find((d) => d.ok);
  if (first) $("stoDisk").value = first.disk;
  const can = !!sto.program && !!first;
  $("stoMove").disabled = !can;
  $("stoDisk").disabled = !can;
  $("stoNote").textContent = !sto.program ? "Перенос работает только в установленной программе."
    : !other.length ? "Других дисков на компьютере нет."
    : !first ? "На других дисках не хватает места." : "";
}

$("stoMove").onclick = async () => {
  const d = sto && sto.disks.find((x) => x.disk === $("stoDisk").value);
  if (!d) return;
  const ok = await ask(`Перенести Клиппер на диск ${d.disk}?`,
    `Клиппер закроется, скопирует программу и нейросети (около ${gbText(d.need - 2 ** 30)}) и откроется с нового места. `
    + "Настройки, ключ и клипы останутся как были, на рабочем столе появится новый ярлык.",
    "Перенести");
  if (!ok) return;
  const r = await api.move_storage(d.disk);
  if (r && r.error) $("stoNote").textContent = r.error;
};

// --- facecam picker: draw a new box, drag it, or pull its corners/sides ---------------

let rect = null, autoRect = null, drag = null;
let camFor = "settings";  // who opened the picker: the settings (the tab's webcam) or the edit window (one clip)
const HANDLES = ["nw", "n", "ne", "e", "se", "s", "sw", "w"];
const CURSORS = { nw: "nwse-resize", se: "nwse-resize", ne: "nesw-resize", sw: "nesw-resize",
                  n: "ns-resize", s: "ns-resize", e: "ew-resize", w: "ew-resize", move: "move", draw: "crosshair" };

HANDLES.forEach((h) => {
  const d = document.createElement("div");
  d.className = "handle h-" + h;
  $("camRect").appendChild(d);
});

function imgPoint(e) {
  const b = $("camImg").getBoundingClientRect();
  return { x: Math.min(1, Math.max(0, (e.clientX - b.left) / b.width)),
           y: Math.min(1, Math.max(0, (e.clientY - b.top) / b.height)), b };
}

function hitTest(p) {
  if (!rect) return "draw";
  const tx = 10 / p.b.width, ty = 10 / p.b.height;  // 10 px grab zone
  const L = rect.x, R = rect.x + rect.w, T = rect.y, B = rect.y + rect.h;
  const nearL = Math.abs(p.x - L) < tx, nearR = Math.abs(p.x - R) < tx;
  const nearT = Math.abs(p.y - T) < ty, nearB = Math.abs(p.y - B) < ty;
  const inX = p.x > L - tx && p.x < R + tx, inY = p.y > T - ty && p.y < B + ty;
  if (nearT && nearL) return "nw";
  if (nearT && nearR) return "ne";
  if (nearB && nearL) return "sw";
  if (nearB && nearR) return "se";
  if (nearT && inX) return "n";
  if (nearB && inX) return "s";
  if (nearL && inY) return "w";
  if (nearR && inY) return "e";
  if (p.x > L && p.x < R && p.y > T && p.y < B) return "move";
  return "draw";
}

function drawRect() {
  const r = $("camRect"), img = $("camImg");
  if (!rect || !img.naturalWidth) { r.style.display = "none"; return; }
  r.style.display = "block";
  r.style.left = rect.x * img.clientWidth + "px";
  r.style.top = rect.y * img.clientHeight + "px";
  r.style.width = rect.w * img.clientWidth + "px";
  r.style.height = rect.h * img.clientHeight + "px";
}

function closeCam() {
  $("camModal").classList.add("hidden");
  camFor = "settings";
  $("camTitle").textContent = "Где твоя вебка";
  $("camAuto").innerHTML = '<i class="ti ti-wand"></i>Найти автоматически';
}

$("pickCam").onclick = async () => {
  $("camModal").classList.remove("hidden");
  $("camErr").textContent = ""; $("camImg").removeAttribute("src"); $("camLoading").classList.remove("hidden");
  $("camAuto").disabled = true; $("camAutoNote").textContent = "";
  rect = null; autoRect = null; drawRect();
  const res = await api.facecam_frame($("source").value);
  $("camLoading").classList.add("hidden");
  if (res.error) { $("camErr").textContent = res.error; return; }
  setFrameImg(res.img);
  api.live_preview().then((r) => { setLive(r.live); scheduleGeo(); });
  autoRect = res.auto;
  $("camAuto").disabled = !autoRect;
  $("camAutoNote").textContent = autoRect ? "" : "На этом куске стрима вебку найти не удалось, выдели её вручную";
  $("camImg").onload = () => { rect = { ...(res.facecam_set || !autoRect ? res.facecam : autoRect) }; drawRect(); };
  $("camImg").src = res.img;
};
$("camAuto").onclick = () => { if (autoRect) { rect = { ...autoRect }; drawRect(); $("camErr").textContent = ""; } };

$("camWrap").addEventListener("mousemove", (e) => {
  if (drag || !$("camImg").naturalWidth) return;
  $("camWrap").style.cursor = CURSORS[hitTest(imgPoint(e))];
});
$("camWrap").addEventListener("mousedown", (e) => {
  if (!$("camImg").naturalWidth) return;
  const p = imgPoint(e);
  drag = { mode: hitTest(p), x: p.x, y: p.y, start: rect ? { ...rect } : null };
  $("camErr").textContent = "";
  e.preventDefault();
});
window.addEventListener("mousemove", (e) => {
  if (!drag) return;
  const p = imgPoint(e), s = drag.start;
  if (drag.mode === "draw") {
    rect = { x: Math.min(drag.x, p.x), y: Math.min(drag.y, p.y), w: Math.abs(p.x - drag.x), h: Math.abs(p.y - drag.y) };
  } else if (drag.mode === "move") {
    rect = { ...s, x: Math.min(1 - s.w, Math.max(0, s.x + p.x - drag.x)),
                   y: Math.min(1 - s.h, Math.max(0, s.y + p.y - drag.y)) };
  } else {
    let L = s.x, R = s.x + s.w, T = s.y, B = s.y + s.h;
    if (drag.mode.includes("w")) L = Math.min(p.x, R - 0.02);
    if (drag.mode.includes("e")) R = Math.max(p.x, L + 0.02);
    if (drag.mode.includes("n")) T = Math.min(p.y, B - 0.02);
    if (drag.mode.includes("s")) B = Math.max(p.y, T + 0.02);
    rect = { x: L, y: T, w: R - L, h: B - T };
  }
  drawRect();
});
window.addEventListener("mouseup", () => (drag = null));
window.addEventListener("resize", drawRect);
$("camSave").onclick = async () => {
  if (!rect || rect.w < 0.05 || rect.h < 0.05) { $("camErr").textContent = "Выдели вебку мышкой: зажми кнопку и протяни рамку"; return; }
  if (camFor === "edit") {  // just this clip: shown in the edit window, saved with «Пересобрать»
    if (editing) { editing.cam.box = { ...rect }; edCamChanged(0); }
    closeCam();
    return;
  }
  const res = await api.save_facecam(rect);
  if (res.error) { $("camErr").textContent = res.error; return; }
  S = res.settings; renderSettings(); closeCam();
};
$("camCancel").onclick = closeCam;
$("camClose").onclick = closeCam;

// =====================================================================================================
// 1.6: liveClip preview, presets, webcam place, «Вместо игры», effects, ad blur, own fonts, test render
// =====================================================================================================

// --- drawing a clip frame from the layout's rectangles (render.geometry): settings preview + edit window ---

function coverRect(sw, sh, dw, dh) {  // the middle part of a sw x sh picture that fills dw x dh
  if (sw / sh > dw / dh) { const w = sh * dw / dh; return [(sw - w) / 2, 0, w, sh]; }
  const h = sw * dh / dw; return [0, (sh - h) / 2, sw, h];
}

// src: <video> or <img> of the stream; g: geometry; o: {filler: <video>, progress: 0..1}
function drawClip(ctx, W, H, src, g, o = {}) {
  const sw = src.videoWidth || src.naturalWidth || 0;
  if (!sw || !g) return;
  const k = sw / g.w, s = W / 1080, sy = H / 1920, fx = g.fx || {};
  ctx.save();
  ctx.filter = "none";
  ctx.fillStyle = "#000";
  ctx.fillRect(0, 0, W, H);
  const zoom = fx.zoom || 0, tilt = fx.tilt || 0;
  if (zoom || tilt) {  // as render.fx_chain: closer, turned about the middle, corners always filled
    const a = Math.abs(tilt) * Math.PI / 180;
    const kk = Math.max(1 + zoom, Math.cos(a) + 1920 / 1080 * Math.sin(a) + 0.004);
    ctx.translate(W / 2, H / 2); ctx.rotate(tilt * Math.PI / 180); ctx.scale(kk, kk); ctx.translate(-W / 2, -H / 2);
  }
  const hue = fx.hue ? ` hue-rotate(${fx.hue}deg)` : "";
  if (g.bg) {
    const m = g.blur * s * 2;  // drawn a bit larger: a blur fades to black at the canvas edges
    ctx.filter = `blur(${g.blur * s}px) brightness(${g.dim})${hue}`;
    ctx.drawImage(src, g.bg[0] * k, g.bg[1] * k, g.bg[2] * k, g.bg[3] * k, -m, -m, W + 2 * m, H + 2 * m);
  }
  for (const [x, y, w, h, dx, dy, dw, dh, blur, dim] of g.under || []) {
    ctx.save();
    ctx.beginPath(); ctx.rect(dx * s, dy * sy, dw * s, dh * sy); ctx.clip();
    const m = blur * s * 2;
    ctx.filter = `blur(${blur * s}px) brightness(${dim})${hue}`;
    ctx.drawImage(src, x * k, y * k, w * k, h * k, dx * s - m, dy * sy - m, dw * s + 2 * m, dh * sy + 2 * m);
    ctx.restore();
  }
  ctx.filter = hue ? hue.trim() : "none";
  for (const [x, y, w, h, dx, dy, dw, dh] of g.pieces)
    ctx.drawImage(src, x * k, y * k, w * k, h * k, dx * s, dy * sy, dw * s, dh * sy);
  const f = o.filler;
  if (g.filler) {
    const [dx, dy, dw, dh] = g.filler;
    if (f && f.readyState >= 2 && f.videoWidth) {
      const [cx, cy, cw, ch] = coverRect(f.videoWidth, f.videoHeight, dw, dh);
      ctx.drawImage(f, cx, cy, cw, ch, dx * s, dy * sy, dw * s, dh * sy);
    } else {
      ctx.fillStyle = "#14102a"; ctx.fillRect(dx * s, dy * sy, dw * s, dh * sy);
    }
  }
  // «Размыть рекламу»: each hidden area of the stream, wherever a piece shows it
  for (const [hx, hy, hw, hh] of g.hide || []) {
    for (const [x, y, w, h, dx, dy, dw, dh] of g.pieces) {
      const ix = Math.max(hx, x), iy = Math.max(hy, y), ix2 = Math.min(hx + hw, x + w), iy2 = Math.min(hy + hh, y + h);
      if (ix2 <= ix || iy2 <= iy) continue;
      const tx = dx + (ix - x) * dw / w, ty = dy + (iy - y) * dh / h, tw = (ix2 - ix) * dw / w, th = (iy2 - iy) * dh / h;
      ctx.save();
      ctx.beginPath(); ctx.rect(tx * s, ty * sy, tw * s, th * sy); ctx.clip();
      ctx.filter = `blur(${Math.max(4, Math.min(tw, th) * s / 5)}px)${hue}`;
      ctx.drawImage(src, ix * k, iy * k, (ix2 - ix) * k, (iy2 - iy) * k, tx * s, ty * sy, tw * s, th * sy);
      ctx.restore();
    }
  }
  ctx.restore();
  ctx.filter = "none";
  if (fx.vignette) {
    const gr = ctx.createRadialGradient(W / 2, H / 2, Math.min(W, H) * 0.35, W / 2, H / 2, Math.hypot(W, H) * 0.62);
    gr.addColorStop(0, "rgba(0,0,0,0)"); gr.addColorStop(1, "rgba(0,0,0,.6)");
    ctx.fillStyle = gr; ctx.fillRect(0, 0, W, H);
  }
  if (fx.border) {
    const t = Math.max(1, fx.border.width * s);
    ctx.fillStyle = fx.border.color;
    ctx.fillRect(0, 0, W, t); ctx.fillRect(0, H - t, W, t); ctx.fillRect(0, 0, t, H); ctx.fillRect(W - t, 0, t, H);
  }
  if (fx.progress && o.progress != null) {
    const t = Math.max(1, 10 * sy);
    ctx.fillStyle = fx.progress.color;
    ctx.fillRect(0, fx.progress.pos === "bottom" ? H - t : 0, W * Math.min(1, o.progress), t);
  }
}

// --- the liveClip preview of the stream tab ----------------------------------------------------------------

let liveClip = null;          // {url, w, h, duration}: the piece of the stream the preview plays
let liveInfo = null;      // what api.preview_geo said: {geo, sub_base, cap_base, filler}
let liveGeo = null;
let liveDirty = true, livePlaying = true, liveImg = null;
let geoSeq = 0, geoTimer = null;
const GEO_KEYS = ["frame", "crop_x", "crop_y", "crop_zoom", "fill_blur", "fill_band", "cam_pos", "cam_height", "cam_width",
                  "cam_bands", "game_fill", "anim", "anim_file", "anim_text", "anim_palette", "anim_logo",
                  "sub_position", "sub_size", "top_size", "top_mode",
                  "title_font", "fx_hue", "fx_hue_max", "fx_zoom", "fx_zoom_max", "fx_tilt", "fx_tilt_max", "fx_vignette",
                  "fx_border", "fx_border_color", "fx_border_width", "fx_progress", "fx_progress_color", "fx_progress_pos",
                  "fx_particles", "fx_grain", "fx_sharpen"];

function scheduleGeo() {
  clearTimeout(geoTimer);
  geoTimer = setTimeout(refreshGeo, 40);
}

async function refreshGeo() {
  if (!api || S.mode === "video") return;
  const seq = ++geoSeq, patch = {};
  for (const k of GEO_KEYS) patch[k] = S[k];
  const r = await api.preview_geo(patch);
  if (seq !== geoSeq || !r || r.error) return;
  liveInfo = r; liveGeo = r.geo;
  liveDirty = true;
  updateFiller(r.filler);
  updateParticles();
  renderSubs();
}

function liveSource() {
  const v = $("liveVideo");
  if (liveClip && v.readyState >= 2 && v.videoWidth) return v;
  if (frameImg) {
    if (!liveImg || liveImg.dataset.src !== frameImg) {
      liveImg = new Image(); liveImg.dataset.src = frameImg; liveImg.src = frameImg;
      liveImg.onload = () => { liveDirty = true; };
    }
    if (liveImg.complete && liveImg.naturalWidth) return liveImg;
  }
  return null;
}

function drawLive() {
  const cv = $("phCanvas"), src = liveSource();
  const on = S && S.mode !== "video" && !!src && !!liveGeo;
  $("phone").classList.toggle("live", on);
  if (!on) { cv.getContext("2d").clearRect(0, 0, cv.width, cv.height); return; }
  const r = cv.getBoundingClientRect(), dpr = window.devicePixelRatio || 1;
  const W = Math.round(r.width * dpr), H = Math.round(r.height * dpr);
  if (!W || !H) return;
  if (cv.width !== W || cv.height !== H) { cv.width = W; cv.height = H; }
  const v = $("liveVideo");
  const progress = src === v && v.duration ? v.currentTime / v.duration : 0.4;
  drawClip(cv.getContext("2d"), W, H, src, liveGeo, { filler: $("phFiller"), progress });
}

function liveLoop() {
  requestAnimationFrame(liveLoop);
  if (document.hidden) return;
  const v = $("liveVideo");
  if (!liveDirty && (v.paused || !liveClip)) return;
  liveDirty = false;
  drawLive();
}

function setLive(l) {
  liveClip = l || null;
  const v = $("liveVideo");
  if (!liveClip) { v.removeAttribute("src"); v.load(); renderLiveBar(); return; }
  if (v.dataset.url !== liveClip.url) {
    v.dataset.url = liveClip.url;
    v.src = liveClip.url;
    v.addEventListener("loadeddata", () => { liveDirty = true; if (livePlaying && livePreviewShown()) v.play().catch(() => {}); }, { once: true });
  }
  if (S && S.mode !== "video") $("previewNote").textContent = previewNoteText();
  renderLiveBar();
}

function livePreviewShown() {
  return !!S && S.mode !== "video" && !document.hidden;  // 1.6.1: the preview column is always on screen
}

function syncLivePlayback() {  // plays only while the preview is on screen
  const v = $("liveVideo"), f = $("phFiller"), p = $("phParticles");
  const go = livePreviewShown() && livePlaying;
  for (const el of [v, f, p]) {
    if (!el.getAttribute("src")) continue;
    if (go) el.play().catch(() => {}); else el.pause();
  }
  liveDirty = true;
}

function renderLiveBar() {
  $("liveBar").classList.toggle("hidden", !liveClip);
  $("livePlay").innerHTML = `<i class="ti ti-player-${livePlaying ? "pause" : "play"}"></i>`;
  $("liveSound").innerHTML = `<i class="ti ti-volume${$("liveVideo").muted ? "-off" : ""}"></i>`;
}

$("liveRestart").onclick = () => {
  for (const id of ["liveVideo", "phFiller", "phParticles"]) { const el = $(id); if (el.getAttribute("src")) el.currentTime = 0; }
  livePlaying = true; syncLivePlayback(); renderLiveBar();
};
$("livePlay").onclick = () => { livePlaying = !livePlaying; syncLivePlayback(); renderLiveBar(); };
$("liveSound").onclick = () => { const v = $("liveVideo"); v.muted = !v.muted; renderLiveBar(); };
$("liveVideo").addEventListener("seeked", () => { liveDirty = true; });

let fillerFor = "";
async function updateFiller(spec) {
  const f = $("phFiller");
  const anim = spec && S.frame === "cam" ? (spec.anim === "random" ? (SIMS[0] || ANIMS[0] || {}).id : spec.anim) : "";
  // a simulation is drawn for the look and the place: any of them changed, a new sample
  const want = anim ? anim + JSON.stringify(spec.opts || {}) + [S.cam_pos, S.cam_height, S.sub_position, S.top_mode, S.top_size] : "";
  if (want === fillerFor) return;
  fillerFor = want;
  if (!want) { f.removeAttribute("src"); f.load(); liveDirty = true; return; }
  if (anim !== "own") $("previewNote").textContent = "Рисую анимацию, это несколько секунд…";
  const r = await api.anim_url(anim, "twitch");
  if (fillerFor !== want) return;
  $("previewNote").textContent = previewNoteText();
  if (!r || !r.url) { f.removeAttribute("src"); f.load(); return; }
  f.src = r.url;
  f.addEventListener("loadeddata", () => { liveDirty = true; syncLivePlayback(); }, { once: true });
}

let particlesFor = "";
async function updateParticles() {
  const p = $("phParticles"), kind = S.mode !== "video" ? S.fx_particles : "off";
  const want = kind && kind !== "off" ? kind : "";
  p.classList.toggle("hidden", !want);
  if (want === particlesFor) return;
  particlesFor = want;
  if (!want) { p.removeAttribute("src"); p.load(); return; }
  const r = await api.particles_url(want);
  if (particlesFor !== want || !r || !r.url) return;
  p.src = r.url;
  p.addEventListener("loadeddata", syncLivePlayback, { once: true });
}

function previewNoteText() {
  if (S.mode === "video") return "";
  return liveClip ? "Клип вживую: двигается, как будет в ролике. Субтитры и картинку можно таскать мышкой"
    : frameImg ? "Схема клипа на кадре стрима. Чтобы увидеть вживую, нажми «Показать кадр со стрима» в разделе «Кадр»"
    : "Схема клипа. Нажми «Показать кадр со стрима» в разделе «Кадр», чтобы увидеть свой стрим вживую";
}

// --- test render -----------------------------------------------------------------------------------

let testFile = "";
$("testRender").onclick = async () => {
  $("testModal").classList.remove("hidden");
  $("testWait").classList.remove("hidden");
  $("testVideo").classList.add("hidden");
  $("testReveal").classList.add("hidden");
  $("testErr").textContent = "";
  const v = $("testVideo");
  v.pause(); v.removeAttribute("src"); v.load();
  $("liveVideo").pause();
  const r = await api.test_render(S.mode, $("source").value.trim());
  if ($("testModal").classList.contains("hidden")) return;
  $("testWait").classList.add("hidden");
  if (!r || r.error) { $("testErr").textContent = (r && r.error) || "Не получилось"; return; }
  testFile = r.file;
  v.src = r.url;
  v.classList.remove("hidden");
  $("testReveal").classList.remove("hidden");
  v.play().catch(() => {});
};
function closeTest() {
  const v = $("testVideo");
  v.pause(); v.removeAttribute("src"); v.load();
  $("testModal").classList.add("hidden");
  syncLivePlayback();
}
$("testClose").onclick = closeTest;
$("testOk").onclick = closeTest;
$("testReveal").onclick = () => { if (testFile) api.reveal(testFile); };

// --- a name for a preset -------------------------------------------------------------------------------

function promptName(title, initial = "") {
  return new Promise((resolve) => {
    $("nameTitle").textContent = title;
    $("nameInput").value = initial;
    $("nameErr").textContent = "";
    $("nameModal").classList.remove("hidden");
    setTimeout(() => { $("nameInput").focus(); $("nameInput").select(); }, 30);
    const done = (v) => { $("nameModal").classList.add("hidden"); $("nameYes").onclick = $("nameNo").onclick = null; resolve(v); };
    $("nameYes").onclick = () => {
      const v = $("nameInput").value.trim();
      if (!v) { $("nameErr").textContent = "Напиши название"; return; }
      done(v);
    };
    $("nameNo").onclick = () => done(null);
  });
}
$("nameInput").addEventListener("keydown", (e) => {
  if (e.key === "Enter") $("nameYes").click();
  if (e.key === "Escape") $("nameNo").click();
});

// --- presets ---------------------------------------------------------------------------------------------

let PRESETS = { items: [], chosen: "", same: "" };

function presetName(id) { const p = PRESETS.items.find((x) => x.id === id); return p ? p.name : ""; }

function channelsKnown() {
  const out = [];
  for (const c of [S.channel, ...(S.watch_more || []), ...Object.keys(S.channel_presets || {})]) {
    if (c && !out.includes(c.toLowerCase())) out.push(c.toLowerCase());
  }
  return out;
}

function presetOptions(sel, value, withNow) {
  sel.innerHTML = "";
  if (withNow) sel.add(new Option("Как сейчас", ""));
  const groups = [["Встроенные", PRESETS.items.filter((p) => p.builtin)], ["Мои", PRESETS.items.filter((p) => !p.builtin)]];
  for (const [label, list] of groups) {
    if (!list.length) continue;
    const g = document.createElement("optgroup");
    g.label = label;
    list.forEach((p) => g.appendChild(new Option(p.name, p.id)));
    sel.appendChild(g);
  }
  sel.value = value || "";
}

function renderPresets() {
  const chosen = PRESETS.chosen, own = PRESETS.items.find((p) => p.id === chosen && !p.builtin);
  presetOptions($("presetSel"), chosen, false);
  if (!PRESETS.items.some((p) => p.id === chosen)) {
    $("presetSel").add(new Option("Свои настройки (без пресета)", ""), 0); $("presetSel").value = "";
  }
  const changed = chosen && PRESETS.same !== chosen;
  $("presetState").textContent = !chosen ? "" : changed ? "изменён" : "как в пресете";
  $("qPreset").innerHTML = $("presetSel").innerHTML;  // the quick panel's copy of the same list
  $("qPreset").value = $("presetSel").value;
  const qOpt = $("qPreset").selectedOptions[0];
  if (changed && qOpt) qOpt.textContent += " · изменён";
  $("presetSave").disabled = !own || !changed;
  $("presetRename").disabled = !own;
  $("presetDel").disabled = !own;
  const box = $("chanPresets");
  box.innerHTML = "";
  const chans = channelsKnown();
  if (!chans.length) {
    box.innerHTML = '<div class="lbl">Каналов пока нет: укажи свой канал или добавь стримеров в «Общее» → «Ещё каналы для автонарезки».</div>';
  }
  chans.forEach((c) => {
    const row = document.createElement("div");
    row.className = "chan-row";
    row.innerHTML = `<span class="chan-name"><i class="ti ti-brand-twitch"></i><span></span></span><select></select>`;
    row.querySelector(".chan-name span").textContent = c;
    const sel = row.querySelector("select");
    presetOptions(sel, (S.channel_presets || {})[c] || "", true);
    sel.onchange = async () => applyPresetsReply(await api.channel_preset(c, sel.value));
    box.appendChild(row);
  });
}

function applyPresetsReply(r) {
  if (!r) return r;
  if (r.error) { ask("Пресет", r.error, "Понятно").then(() => {}); return r; }
  if (r.settings) S = r.settings;
  if (r.presets) PRESETS = r.presets;
  renderSettings();
  return r;
}

$("presetSel").onchange = async () => {
  const id = $("presetSel").value;
  if (!id) return;
  if (PRESETS.chosen && PRESETS.same !== PRESETS.chosen
      && !await ask("Сменить пресет?", "Текущие изменения оформления не сохранены в пресет и пропадут.", "Сменить")) {
    renderPresets(); return;
  }
  applyPresetsReply(await api.preset_apply(id));
};
$("presetNew").onclick = async () => {
  const name = await promptName("Новый пресет", "");
  if (name) applyPresetsReply(await api.preset_new(name));
};
$("presetSave").onclick = async () => applyPresetsReply(await api.preset_save(PRESETS.chosen));
$("presetRename").onclick = async () => {
  const name = await promptName("Новое название", presetName(PRESETS.chosen));
  if (name) applyPresetsReply(await api.preset_rename(PRESETS.chosen, name));
};
$("presetDel").onclick = async () => {
  if (!await ask("Удалить пресет?", `Пресет «${presetName(PRESETS.chosen)}» удалится. Каналы с ним будут нарезаться с текущими настройками.`, "Удалить")) return;
  applyPresetsReply(await api.preset_delete(PRESETS.chosen));
};

// --- more channels (general page) ----------------------------------------------------------------------

function renderMore() {
  const full = !!(lic && lic.full);
  $("moreFree").classList.toggle("hidden", full);
  $("moreList").innerHTML = "";
  (S.watch_more || []).forEach((c) => {
    const row = document.createElement("div");
    row.className = "chan-row";
    row.innerHTML = `<span class="chan-name"><i class="ti ti-brand-twitch"></i><span></span></span>
      <button class="icon-btn" title="Убрать" aria-label="Убрать канал"><i class="ti ti-x"></i></button>`;
    row.querySelector(".chan-name span").textContent = c;
    row.querySelector("button").onclick = async () => applyPresetsReply(await api.remove_channel(c));
    $("moreList").appendChild(row);
  });
}
$("moreAdd").onclick = async () => {
  $("moreErr").textContent = "";
  const r = await api.add_channel($("moreInput").value);
  if (r.error) { $("moreErr").textContent = r.error; return; }
  $("moreInput").value = "";
  applyPresetsReply(r);
};
$("moreInput").addEventListener("keydown", (e) => { if (e.key === "Enter") $("moreAdd").click(); });
$("moreBuy").onclick = () => openKey();

// --- webcam place and size, «Вместо игры» ---------------------------------------------------------------

let ANIMS = [], PARTICLES = [], animThumbs = null;

function camHeightText(v) { return v < 20 ? "авто" : v + "%"; }

function renderCam() {
  document.querySelectorAll("#camPos button").forEach((b) => b.classList.toggle("on", b.dataset.pos === (S.cam_pos || "top")));
  document.querySelectorAll("#camBands button").forEach((b) => b.classList.toggle("on", b.dataset.b === (S.cam_bands || "blur")));
  const h = S.cam_height >= 20 ? S.cam_height : 19;
  $("camHeight").value = h; $("camHeight").nextElementSibling.textContent = camHeightText(h);
  $("camWidth").value = S.cam_width || 100; $("camWidth").nextElementSibling.textContent = (S.cam_width || 100) + "%";
  document.querySelector(".cam-bands-row").classList.toggle("hidden", (S.cam_width || 100) >= 100);
  renderAnimSec();
}

// «Анимация»: where the game would be (stream tab, «Вебка + анимация») or beside the video («Видео + анимация»).
let SIMS = [], PALETTES = {}, FOOT = [];
const animOn = () => (S.mode === "video" ? !!S.v_split : S.frame === "cam" && S.game_fill === "anim");

function animCard(a) {
  const b = document.createElement("button");
  b.className = "anim-opt";
  b.dataset.anim = a.id;
  const icon = a.id === "random" ? "arrows-shuffle" : a.id === "own" ? "movie" : "";
  b.innerHTML = (icon ? `<span class="anim-pic"><i class="ti ti-${icon}"></i></span>` : `<span class="anim-pic"><img alt=""><video muted loop playsinline></video></span>`)
    + `<span>${esc(a.name)}</span>`;
  b.onclick = async () => {
    if (a.id === "own" && !S[K("anim_file")]) {
      const f = await api.pick_video();
      if (!f) return;
      await save({ [K("anim")]: "own", [K("anim_file")]: f });
    } else await save({ [K("anim")]: a.id });
    fillerFor = "-"; renderAnimSec(); refreshAnimPreview();
  };
  if (!icon && (SIMS.some((x) => x.id === a.id) || a.id.startsWith("fg:"))) {  // a simulation or footage moves when the mouse is over it
    const v = b.querySelector("video");
    b.addEventListener("mouseenter", async () => {
      if (!v.getAttribute("src")) {
        const r = await api.anim_url(a.id, S.mode, true);
        if (r && r.url) v.src = r.url;
      }
      b.classList.add("playing"); v.play().catch(() => {});
    });
    b.addEventListener("mouseleave", () => { b.classList.remove("playing"); v.pause(); });
  }
  return b;
}

async function renderAnimSec() {
  const on = animOn();
  $("animSec").classList.toggle("hidden", !on);
  renderQuickAnim();
  if (!on) return;
  const sims = $("simList"), foot = $("animList");
  if (!sims.children.length) {
    SIMS.forEach((a) => sims.appendChild(animCard(a)));
    sims.appendChild(animCard({ id: "random", name: "Каждый раз другая" }));
  }
  // our footage (Subway, Doodle Jump…) lives in the «Футажи» tab: rebuild its cards each time, it may have changed
  FOOT = (await api.anim_groups()) || [];
  foot.innerHTML = "";
  FOOT.forEach((g) => foot.appendChild(animCard({ id: g.id, name: g.name })));
  foot.appendChild(animCard({ id: "own", name: "Своё видео" }));
  const cur = S[K("anim")];
  document.querySelectorAll("#animSec .anim-opt").forEach((b) => b.classList.toggle("on", b.dataset.anim === cur));
  const own = S[K("anim_file")] || "";
  $("animOwnRow").classList.toggle("hidden", cur !== "own");
  $("animOwnPath").textContent = own ? own.split(/[\\/]/).pop() : "нет";
  const sim = SIMS.find((x) => x.id === cur);
  $("simOpts").classList.toggle("hidden", !sim && cur !== "random");
  $("animText").value = S[K("anim_text")] || "";
  $("animText").placeholder = sim ? sim.hook : "Сможет выбраться?";
  document.querySelectorAll("#animPalette button").forEach((b) => b.classList.toggle("on", b.dataset.pal === (S[K("anim_palette")] || "rainbow")));
  const logo = S[K("anim_logo")] || "";
  $("logoPath").textContent = logo ? logo.split(/[\\/]/).pop() : "нет";
  $("logoClear").classList.toggle("hidden", !logo);
  if (logo) { await getThumb(logo); $("logoThumb").src = thumbs[logo] || ""; }
  $("logoThumb").classList.toggle("hidden", !logo || !thumbs[logo]);
  if (!animThumbs || FOOT.some((g) => !animThumbs[g.id])) {
    animThumbs = animThumbs || {};
    animThumbs = await api.anim_thumbs();
    renderQuickAnim();
  }
  document.querySelectorAll("#animSec .anim-opt img").forEach((img) => { img.src = animThumbs[img.closest(".anim-opt").dataset.anim] || ""; });
}

function renderQuickAnim() {  // the chosen animation in the quick panel, one click from its section
  const on = animOn(), cur = S[K("anim")];
  const item = [...SIMS, ...ANIMS, ...FOOT].find((x) => x.id === cur);
  const name = item ? item.name : cur === "random" ? "Каждый раз другая" : cur === "own" ? "Своё видео" : "";
  for (const id of ["qAnim", "qAnimV"]) {
    const el = $(id);
    el.classList.toggle("hidden", !on);
    el.querySelector("b").textContent = name;
    const img = el.querySelector("img");
    img.src = (animThumbs && animThumbs[cur]) || "";
    img.classList.toggle("hidden", !img.getAttribute("src"));
  }
}

function refreshAnimPreview() {  // the right column shows the new choice
  if (S.mode === "video") renderFramePreview(); else scheduleGeo();
  schedulePreview();
}

$("animText").onchange = async () => { await save({ [K("anim_text")]: $("animText").value.trim() }); refreshAnimPreview(); };
$("animHook").onclick = async () => {
  const sim = SIMS.find((x) => x.id === S[K("anim")]) || SIMS[0];
  $("animText").value = sim.hook;
  await save({ [K("anim_text")]: sim.hook });
  refreshAnimPreview();
};
document.querySelectorAll("#animPalette button").forEach((b) => {
  b.onclick = async () => {
    await save({ [K("anim_palette")]: b.dataset.pal });
    // the gallery's moving samples are in the old colours: drop them
    document.querySelectorAll("#simList video").forEach((v) => { v.removeAttribute("src"); v.load(); });
    renderAnimSec(); refreshAnimPreview();
  };
});
$("logoPick").onclick = async () => {
  const f = await api.pick_image();
  if (f) { await save({ [K("anim_logo")]: f }); renderAnimSec(); refreshAnimPreview(); }
};
$("logoClear").onclick = async () => { await save({ [K("anim_logo")]: "" }); renderAnimSec(); refreshAnimPreview(); };

document.querySelectorAll("#camPos button").forEach((b) => {
  b.onclick = async () => { await save({ cam_pos: b.dataset.pos, top_shift: 0, sub_shift: 0 }); renderSettings(); };
});
document.querySelectorAll("#camBands button").forEach((b) => { b.onclick = async () => { await save({ cam_bands: b.dataset.b }); renderCam(); }; });
$("camHeight").oninput = () => {
  const v = Number($("camHeight").value);
  S.cam_height = v < 20 ? 0 : v;
  $("camHeight").nextElementSibling.textContent = camHeightText(v);
  scheduleGeo();
};
$("camHeight").onchange = () => save({ cam_height: S.cam_height });
$("camWidth").oninput = () => {
  S.cam_width = Number($("camWidth").value);
  $("camWidth").nextElementSibling.textContent = S.cam_width + "%";
  document.querySelector(".cam-bands-row").classList.toggle("hidden", S.cam_width >= 100);
  scheduleGeo();
};
$("camWidth").onchange = () => save({ cam_width: S.cam_width });
$("animOwnPick").onclick = async () => {
  const f = await api.pick_video();
  if (f) { await save({ [K("anim")]: "own", [K("anim_file")]: f }); fillerFor = "-"; renderAnimSec(); refreshAnimPreview(); }
};

// --- effects («Уникализация»): both tabs, keys through K() -------------------------------------------------

const FX_COLORS = [["#FFFFFF", "Белый"], ["#FF3D71", "Розовый"], ["#FFD000", "Жёлтый"], ["#3DDC4B", "Зелёный"],
                   ["#2EC5FF", "Голубой"], ["#7C4DFF", "Фиолетовый"], ["#000000", "Чёрный"]];
const FX_OFF = { fx_hue: false, fx_zoom: false, fx_tilt: false, fx_grain: false, fx_vignette: false, fx_sharpen: false,
                 fx_border: false, fx_progress: false, fx_particles: "off" };

function fxText(key, v) {
  v = Number(v);
  if (key === "fx_hue_max") return "±" + v + "°";
  if (key === "fx_zoom_max") return v + "%";
  if (key === "fx_tilt_max") return "±" + String(v).replace(".", ",") + "°";
  if (key === "fx_border_width") return v + " px";
  return String(v);
}

function swatchRow(boxId, key) {
  const box = $(boxId);
  if (!box.children.length) {
    FX_COLORS.forEach(([hex, name]) => {
      const b = document.createElement("button");
      b.className = "swatch"; b.style.background = hex; b.title = name; b.setAttribute("aria-label", name);
      b.dataset.color = hex;
      b.onclick = async () => { await save({ [K(key)]: hex }); renderFx(); };
      box.appendChild(b);
    });
  }
  box.querySelectorAll(".swatch").forEach((b) => b.classList.toggle("on", b.dataset.color === S[K(key)]));
}

function renderFx() {
  document.querySelectorAll("[data-fx]").forEach((r) => {
    r.value = S[K(r.dataset.fx)];
    r.nextElementSibling.textContent = fxText(r.dataset.fx, r.value);
  });
  document.querySelectorAll("#fxSec [data-need]").forEach((e) => e.classList.toggle("hidden", !S[K(e.dataset.need)]));
  swatchRow("borderColors", "fx_border_color");
  swatchRow("progressColors", "fx_progress_color");
  document.querySelectorAll("#progressPos button").forEach((b) => b.classList.toggle("on", b.dataset.p === S[K("fx_progress_pos")]));
  const seg = $("fxParticles");
  if (seg.children.length < 1 + PARTICLES.length) {
    seg.innerHTML = '<button data-pt="off">Нет</button>' + PARTICLES.map((p) => `<button data-pt="${p.id}">${esc(p.name)}</button>`).join("");
    seg.querySelectorAll("button").forEach((b) => { b.onclick = async () => { await save({ [K("fx_particles")]: b.dataset.pt }); renderFx(); }; });
  }
  seg.querySelectorAll("button").forEach((b) => b.classList.toggle("on", b.dataset.pt === (S[K("fx_particles")] || "off")));
}

document.querySelectorAll("[data-fx]").forEach((r) => {
  r.oninput = () => {
    S[K(r.dataset.fx)] = Number(r.value);
    r.nextElementSibling.textContent = fxText(r.dataset.fx, r.value);
    scheduleGeo();
  };
  r.onchange = () => save({ [K(r.dataset.fx)]: Number(r.value) });
});
document.querySelectorAll("#progressPos button").forEach((b) => {
  b.onclick = async () => { await save({ [K("fx_progress_pos")]: b.dataset.p }); renderFx(); };
});
$("fxReset").onclick = async () => {
  await save(Object.fromEntries(Object.entries(FX_OFF).map(([k, v]) => [K(k), v])));
  renderSettings();
};

// --- «Размыть рекламу на стриме» ------------------------------------------------------------------------

let blurKey = "*", blurImgFor = "", blurDraw = null;

function blurAreas() { return ((S.blur_areas || {})[blurKey] || []).map((a) => [...a]); }

function renderBlur() {
  const full = !!(lic && lic.full);
  $("blurFree").classList.toggle("hidden", full);
  const sel = $("blurChan"), keys = ["*", ...channelsKnown(), ...Object.keys(S.blur_areas || {})];
  const uniq = keys.filter((k, i) => keys.indexOf(k) === i);
  sel.innerHTML = "";
  uniq.forEach((k) => {
    const n = ((S.blur_areas || {})[k] || []).length;
    sel.add(new Option((k === "*" ? "Все стримы и файлы" : k) + (n ? ` · ${n}` : ""), k));
  });
  if (!uniq.includes(blurKey)) blurKey = "*";
  sel.value = blurKey;
  drawBlurRects();
}

function drawBlurRects() {
  const map = $("blurMap");
  map.querySelectorAll(".blur-rect").forEach((e) => e.remove());
  map.classList.toggle("has-img", !!$("blurImg").getAttribute("src"));
  const list = blurAreas();
  if (blurDraw) list.push(blurDraw.rect);
  list.forEach((a, i) => {
    const d = document.createElement("div");
    d.className = "blur-rect" + (blurDraw && i === list.length - 1 ? " drawing" : "");
    Object.assign(d.style, { left: a[0] * 100 + "%", top: a[1] * 100 + "%", width: a[2] * 100 + "%", height: a[3] * 100 + "%" });
    if (!(blurDraw && i === list.length - 1)) {
      const x = document.createElement("button");
      x.className = "x"; x.innerHTML = '<i class="ti ti-x"></i>'; x.title = "Убрать"; x.setAttribute("aria-label", "Убрать рамку");
      x.addEventListener("pointerdown", (e) => e.stopPropagation());
      x.onclick = (e) => { e.stopPropagation(); const l = blurAreas(); l.splice(i, 1); saveBlur(l); };
      d.appendChild(x);
    }
    map.appendChild(d);
  });
}

async function saveBlur(list) {
  $("blurErr").textContent = "";
  const r = await api.save_blur(blurKey, list);
  if (r.error) { $("blurErr").textContent = r.error; if (r.limit) openKey(); return; }
  S = r.settings;
  renderBlur();
  scheduleGeo();
}

$("blurChan").onchange = () => { blurKey = $("blurChan").value; blurImgFor = ""; drawBlurRects(); };
async function loadBlurFrame(find) {
  $("blurErr").textContent = "";
  const btn = find ? $("blurFind") : $("blurLoad"), label = btn.innerHTML;
  btn.disabled = true;
  btn.innerHTML = find ? '<i class="ti ti-loader-2 spin"></i>Читаю надписи…' : '<i class="ti ti-loader-2 spin"></i>Загружаю…';
  const r = find ? await api.blur_find(blurKey) : await api.blur_frame(blurKey);
  btn.disabled = false; btn.innerHTML = label;
  if (r.error) { $("blurErr").textContent = r.error; return; }
  if (r.img) { $("blurImg").src = r.img; blurImgFor = blurKey; }
  if (find) {
    if (!r.areas.length) { $("blurErr").textContent = "Рекламы букмекеров и казино на кадрах не нашлось. Если она есть, выдели её мышкой."; drawBlurRects(); return; }
    const list = blurAreas();
    r.areas.forEach((a) => { if (!list.some((b) => Math.abs(b[0] - a[0]) < 0.02 && Math.abs(b[1] - a[1]) < 0.02)) list.push(a); });
    await saveBlur(list);
  } else drawBlurRects();
}
$("blurLoad").onclick = () => loadBlurFrame(false);
$("blurFind").onclick = () => loadBlurFrame(true);
$("blurBuy").onclick = () => openKey();
$("blurMap").addEventListener("pointerdown", (e) => {
  if (!$("blurImg").getAttribute("src") || e.button !== 0) return;
  const b = $("blurMap").getBoundingClientRect();
  const p = (ev) => [Math.min(1, Math.max(0, (ev.clientX - b.left) / b.width)), Math.min(1, Math.max(0, (ev.clientY - b.top) / b.height))];
  const [x0, y0] = p(e);
  blurDraw = { x0, y0, p, rect: [x0, y0, 0, 0] };
  $("blurMap").setPointerCapture(e.pointerId);
  e.preventDefault();
});
$("blurMap").addEventListener("pointermove", (e) => {
  if (!blurDraw) return;
  const [x, y] = blurDraw.p(e);
  blurDraw.rect = [Math.min(x, blurDraw.x0), Math.min(y, blurDraw.y0), Math.abs(x - blurDraw.x0), Math.abs(y - blurDraw.y0)];
  drawBlurRects();
});
function endBlurDraw() {
  if (!blurDraw) return;
  const r = blurDraw.rect;
  blurDraw = null;
  if (r[2] > 0.012 && r[3] > 0.012) saveBlur([...blurAreas(), r.map((v) => Math.round(v * 10000) / 10000)]);
  else drawBlurRects();
}
$("blurMap").addEventListener("pointerup", endBlurDraw);
$("blurMap").addEventListener("pointercancel", endBlurDraw);

// --- own fonts -------------------------------------------------------------------------------------------

function loadUserFonts(fonts) {
  let style = $("userFonts");
  if (!style) { style = document.createElement("style"); style.id = "userFonts"; document.head.appendChild(style); }
  style.textContent = fonts.filter((f) => f.user).map((f) => `@font-face { font-family: '${f.family}'; src: url(${f.url}); }`).join("\n");
}

document.querySelectorAll(".add-font").forEach((b) => {
  b.onclick = async () => {
    $("fontErr").textContent = "";
    const r = await api.add_font();
    if (!r || r.none) return;
    if (r.error) { await ask("Шрифт не подошёл", r.error, "Понятно"); return; }
    loadUserFonts(r.fonts);
    buildFontPicker(r.fonts, [Number($("subSize").min), Number($("subSize").max)]);
    renderSubs(); renderCaptions();
  };
});

// --- start ------------------------------------------------------------------

window.addEventListener("pywebviewready", async () => {
  api = window.pywebview.api;
  const st = await api.init();
  S = st.settings;
  autostart = st.autostart;
  loadUserFonts(st.fonts);
  buildFontPicker(st.fonts, st.size_range);
  PRESETS = st.presets; ANIMS = st.anims; PARTICLES = st.particles; SIMS = st.sims || []; PALETTES = st.palettes || {};
  setLive(st.live);
  requestAnimationFrame(liveLoop);
  api.stream_frame().then((r) => { if (r && r.img) setFrameImg(r.img); });
  renderHeader();
  renderSettings();  // 1.6.1: the quick panel and the preview are on screen from the start
  if (st.watch) $("watchStatus").textContent = st.watch;
  queueItems = st.queue.items;
  busyMode = st.busy_mode;
  showTab(st.last);
  initUpdate();
  initMontagePicker();
});

// Монтаж: пресет выбирается до нарезки (раньше его можно было сменить только в редакторе, когда клип уже готов).
let MONTAGE = null;
async function initMontagePicker() {
  const sel = $("montageSel");
  try { MONTAGE = await api.montage_presets(); } catch (e) { MONTAGE = null; }
  if (!MONTAGE || !MONTAGE.items) { $("montageRow").classList.add("hidden"); return; }
  const auto = Object.entries(MONTAGE.default_for || {}).filter(([c]) => c === "stream" || c === "film")
    .map(([c, id]) => `${MONTAGE.categories[c]} → ${(MONTAGE.items.find((p) => p.id === id) || {}).name || id}`).join(", ");
  sel.innerHTML = "";
  sel.add(new Option("Авто по типу видео", ""));
  MONTAGE.items.forEach((p) => sel.add(new Option(p.name, p.id)));
  sel.add(new Option("Без монтажа", "off"));
  sel.value = MONTAGE.force || "";
  const hint = () => {
    const v = sel.value;
    $("montageHint").textContent = v === "" ? auto + ". Кроме этого пресет можно сменить в редакторе клипа."
      : v === "off" ? "Просто нарезка без музыки, эффектов и склеек."
      : (((MONTAGE.items.find((p) => p.id === v) || {}).desc || "") + " Для остальных типов видео — их пресет по умолчанию.");
  };
  sel.onchange = async () => { await save({ montage_force: sel.value }); hint(); };
  hint();
}


// --- 1.6.1 «Пульт»: quick panel, folding settings sections, settings search ---------------------------

$("qPreset").onchange = () => { $("presetSel").value = $("qPreset").value; $("presetSel").onchange(); };

// A quick-panel button just presses its twin in the full settings and lights up together with it.
document.querySelectorAll("[data-proxy]").forEach((b) => {
  const twin = document.querySelector(b.dataset.proxy);
  if (!twin) return;
  b.onclick = () => twin.click();
  const sync = () => b.classList.toggle("on", twin.classList.contains("on"));
  new MutationObserver(sync).observe(twin, { attributes: true, attributeFilter: ["class"] });
  sync();
});
// A quick-panel row is hidden whenever the settings hide its twin (e.g. «Что искать» in «По частям»).
document.querySelectorAll("[data-mirror]").forEach((row) => {
  const twin = document.querySelector(row.dataset.mirror);
  if (!twin) return;
  const sync = () => row.classList.toggle("mirror-off", twin.classList.contains("hidden"));
  new MutationObserver(sync).observe(twin, { attributes: true, attributeFilter: ["class"] });
  sync();
});

// Sections fold by their title; what is folded is remembered on this PC.
const SECS = [...document.querySelectorAll(".settings-main .sec")];
const secKey = (sec) => sec.dataset.page + ":" + sec.querySelector(".sec-title").textContent.trim().replace(/\s+/g, " ").slice(0, 40);
let folded = null;
try { folded = JSON.parse(localStorage.getItem("klipperFolded") || "null"); } catch (e) { folded = null; }
if (!Array.isArray(folded)) {  // first start: in «Оформление» only the first section of each tab is open
  const look = SECS.filter((x) => x.dataset.page === "look");
  const firstTw = look.find((x) => !x.classList.contains("only-video"));
  const firstVid = look.find((x) => !x.classList.contains("only-twitch"));
  folded = look.filter((x) => x !== firstTw && x !== firstVid).map(secKey);
}
folded = new Set(folded);
SECS.forEach((sec) => {
  sec.classList.toggle("closed", folded.has(secKey(sec)));
  sec.querySelector(".sec-title").addEventListener("click", (e) => {
    if (e.target.closest(".switch, .tip, button, input, select")) return;
    if ($("setSearch").value.trim()) return;  // while searching every match stays open
    const shut = !sec.classList.contains("closed");
    sec.classList.toggle("closed", shut);
    if (shut) folded.add(secKey(sec)); else folded.delete(secKey(sec));
    try { localStorage.setItem("klipperFolded", JSON.stringify([...folded])); } catch (err) { /* optional */ }
    if (!shut) renderSettings();  // sliders and maps measure themselves once they are on screen
  });
});

// Search: shows every section (of any page) whose words match, opened.
function runSearch() {
  const q = $("setSearch").value.trim().toLowerCase();
  $("setSearchX").classList.toggle("hidden", !q);
  $("settingsView").classList.toggle("searching", !!q);
  let any = false;
  SECS.forEach((sec) => {
    if (!q) {
      sec.classList.remove("found");
      sec.classList.toggle("off-page", sec.dataset.page !== page);
      sec.classList.toggle("closed", folded.has(secKey(sec)));
      return;
    }
    const hit = sec.textContent.toLowerCase().includes(q);
    sec.classList.toggle("off-page", !hit);
    sec.classList.toggle("found", hit);
    if (hit) { sec.classList.remove("closed"); if (sec.offsetParent !== null) any = true; }
  });
  $("setEmpty").classList.toggle("hidden", !q || any);
}
function clearSearch() { if ($("setSearch").value) { $("setSearch").value = ""; runSearch(); } }
$("setSearch").addEventListener("input", runSearch);
$("setSearch").addEventListener("keydown", (e) => { if (e.key === "Escape") clearSearch(); });
$("setSearchX").onclick = () => { $("setSearch").value = ""; runSearch(); $("setSearch").focus(); };
document.addEventListener("visibilitychange", () => syncLivePlayback());
