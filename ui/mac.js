// Клиппер для Mac: вкладка «Кино», GORI Studio, речь/экспорт, горячая вставка, описание клипа.
// Подключается после app.js и только дополняет его (функции app.js — глобальные).

(function () {
  const GORI_ICON = '<i class="ti ti-layout-kanban"></i>';
  let goriInfo = null;

  // --- «Кино»: та же вкладка «Видео», но движок режет по сценам и диалогам ---------------------
  const baseRenderMode = renderMode;
  renderMode = function () {
    baseRenderMode();
    const film = S.mode === "video" && !!S.film;
    document.body.classList.toggle("mode-film", film);
    if (film) {
      $("source").placeholder = "Файл фильма или папка сериала (можно перетащить сюда), либо ссылка";
      $("settingsTab").textContent = "Кино: фильмы, сериалы";
      if (!S.film_rights_hint_shown) {
        save({ film_rights_hint_shown: true });
        ask("Про авторские права",
          "Клипы из чужих фильмов и сериалов можно публиковать только с разрешения правообладателя." +
          (document.body.classList.contains("no-gori") ? "" :
            " В GORI такие клипы попадут с пометкой «Не проверено — не публиковать», пока ты сам её не сменишь."),
          "Понятно", "Закрыть");
      }
    }
  };

  // --- плейлист или канал: выбрать видео галочками, каждое встанет в очередь -------------------
  const baseStartCut = startCut;
  startCut = async function (source, replaceOk = false) {
    const src = (source || "").trim();
    if (/^https?:/.test(src)) {
      const k = await api.source_kind(src);
      if (k && (k.kind === "playlist" || (k.kind === "channel" && k.site === "youtube"))) { openPlaylist(src); return false; }
    }
    return baseStartCut(source, replaceOk);
  };
  async function openPlaylist(url) {
    $("plList").innerHTML = '<div class="lbl">Загружаю список…</div>'; $("plErr").textContent = "";
    $("plModal").classList.remove("hidden");
    const r = await api.playlist_items(url);
    $("plList").innerHTML = "";
    if (!r || r.error || !(r.items || []).length) { $("plErr").textContent = (r && r.error) || "Список пуст"; return; }
    r.items.forEach((it) => {
      const lab = document.createElement("label");
      lab.className = "gori-chan pl-item";
      lab.innerHTML = '<input type="checkbox" checked><span></span>';
      lab.querySelector("span").textContent = it.title + (it.duration ? ` · ${hms(it.duration)}` : "");
      lab.dataset.url = it.url;
      $("plList").appendChild(lab);
    });
  }
  $("plAll").onclick = () => $("plList").querySelectorAll("input").forEach((x) => (x.checked = true));
  $("plNone").onclick = () => $("plList").querySelectorAll("input").forEach((x) => (x.checked = false));
  $("plClose").onclick = $("plNo").onclick = () => $("plModal").classList.add("hidden");
  $("plGo").onclick = async () => {
    const urls = [...$("plList").querySelectorAll(".pl-item")].filter((l) => l.querySelector("input").checked).map((l) => l.dataset.url);
    if (!urls.length) { $("plErr").textContent = "Выбери хотя бы одно видео"; return; }
    $("plModal").classList.add("hidden");
    for (const u of urls) await api.start(u, S.mode, true, null);
    $("note").textContent = `В очередь добавлено видео: ${urls.length}`;
    $("source").value = "";
  };

  // --- события движка ----------------------------------------------------------------------
  const baseOnEvent = App.onEvent.bind(App);
  App.onEvent = function (e) {
    if (e.kind === "clip_link") { showLink(e); return; }
    if (e.kind === "gori") { markGori(e); return; }
    baseOnEvent(e);
  };

  // --- горячая вставка: ссылка из буфера ------------------------------------------------------
  let linkWanted = null;
  function showLink(e) {
    if ($("source").value.trim() === e.link) return;
    linkWanted = e;
    $("linkText").textContent = "В буфере ссылка: " + e.link.replace(/^https?:\/\/(www\.)?/, "").slice(0, 60) + " · Нарезать?";
    $("linkBar").classList.remove("hidden");
  }
  $("linkX").onclick = () => $("linkBar").classList.add("hidden");
  $("linkGo").onclick = async () => {
    $("linkBar").classList.add("hidden");
    if (!linkWanted) return;
    const want = linkWanted.mode;
    if (S.mode !== want) {
      await save({ mode: want, film: false });
      renderSettings();
      const r = await api.last_results(S.mode);
      busyMode = r.busy_mode; showTab(r.last);
    }
    $("source").value = linkWanted.link;
    $("go").click();
  };

  // --- карточка клипа: статус GORI, «Открыть в GORI», описание для публикации -------------------
  const baseClipCard = clipCard;
  clipCard = function (c) {
    const el = baseClipCard(c);
    el.dataset.file = c.file;
    const actions = el.querySelector(".clip-actions");
    const meta = document.createElement("button");
    meta.className = "icon-btn meta"; meta.title = "Заголовок, описание, хэштеги"; meta.setAttribute("aria-label", meta.title);
    meta.innerHTML = '<i class="ti ti-file-description"></i>';
    meta.onclick = () => openMeta(c);
    actions.insertBefore(meta, actions.firstChild);
    const g = document.createElement("button");
    g.className = "icon-btn gori"; g.setAttribute("aria-label", "GORI Studio");
    g.innerHTML = GORI_ICON;
    g.onclick = async () => {
      if (c.gori && c.gori.id) { api.open_url(`http://127.0.0.1:4545/#/p/${c.gori.id}`); return; }
      g.classList.add("busy");
      const r = await api.gori_send(c.file);
      g.classList.remove("busy");
      if (r && r.gori) { c.gori = r.gori; paintGori(g, c.gori); }
      else if (r && r.error) { g.title = r.error; g.classList.add("err"); }
    };
    paintGori(g, c.gori);
    actions.insertBefore(g, actions.firstChild);
    return el;
  };

  function paintGori(btn, st) {
    btn.classList.remove("ok", "wait", "err");
    if (!st) { btn.title = "Отправить в GORI Studio"; return; }
    if (st.id) { btn.classList.add("ok"); btn.title = "Открыть в GORI Studio"; }
    else if (st.state === "queued") { btn.classList.add("wait"); btn.title = "В очереди: уйдёт в GORI, когда он будет открыт"; }
    else if (st.state === "error") { btn.classList.add("err"); btn.title = "Ошибка отправки: " + (st.error || ""); }
  }

  function markGori(e) {
    document.querySelectorAll("#grid .clip").forEach((el) => {
      if (el.dataset.file !== e.file) return;
      const b = el.querySelector(".icon-btn.gori");
      if (b) paintGori(b, e.gori);
    });
    renderGoriState();
  }

  async function openMeta(c) {
    const r = await api.clip_meta(c.file);
    const m = (r && r.meta) || {};
    const rows = [["Надпись", m.top_text], ["Заголовок", m.title], ["Хук", m.hook], ["Описание", m.description],
      ["Хэштеги", (m.hashtags || []).join(" ")], ["Призыв", m.cta]];
    $("metaBody").innerHTML = "";
    rows.forEach(([k, v]) => {
      if (!v) return;
      const row = document.createElement("div");
      row.className = "meta-row";
      row.innerHTML = `<div class="field-lbl">${k}</div><div class="meta-val"></div><button class="icon-btn" title="Скопировать" aria-label="Скопировать"><i class="ti ti-copy"></i></button>`;
      row.querySelector(".meta-val").textContent = v;
      row.querySelector("button").onclick = async () => { await api.copy_text(v); $("metaOk").textContent = `«${k}» скопировано`; };
      $("metaBody").appendChild(row);
    });
    const all = document.createElement("button");
    all.className = "small primary"; all.innerHTML = '<i class="ti ti-copy"></i>Скопировать всё';
    all.onclick = async () => {
      await api.copy_text([m.title, "", m.description, "", (m.hashtags || []).join(" ")].filter((x) => x != null).join("\n"));
      $("metaOk").textContent = "Заголовок, описание и хэштеги скопированы";
    };
    $("metaBody").appendChild(all);
    $("metaOk").textContent = m.source === "claude" ? "Написано Claude" : "";
    $("metaModal").classList.remove("hidden");
  }
  $("metaClose").onclick = () => $("metaModal").classList.add("hidden");

  // --- настройки GORI ---------------------------------------------------------------------
  async function renderGoriState() {
    goriInfo = await api.gori_status();
    const st = $("goriState");
    if (!goriInfo || goriInfo.error) { st.textContent = "Не получилось проверить GORI Studio"; return; }
    const q = goriInfo.queued ? ` · в очереди: ${goriInfo.queued}` : "";
    st.textContent = goriInfo.online ? `GORI Studio открыт${q}` : `GORI Studio не запущен: клипы подождут в очереди${q}`;
    $("goriFlush").disabled = !goriInfo.online || !goriInfo.queued;
  }

  async function renderGoriPick() {
    const r = await api.gori_channels();
    const sel = $("goriBrand");
    sel.innerHTML = "";
    (r.brands || []).forEach((b) => sel.add(new Option(b, b)));
    sel.value = S.gori_brand || (r.brands || [])[0] || "";
    const box = $("goriChans");
    box.innerHTML = "";
    const chosen = new Set(S.gori_channels || []);
    (r.channels || []).filter((c) => !sel.value || c.brand === sel.value).forEach((c) => {
      const lab = document.createElement("label");
      lab.className = "gori-chan";
      lab.innerHTML = `<input type="checkbox"><span></span>`;
      lab.querySelector("span").textContent = c.title;
      const cb = lab.querySelector("input");
      cb.checked = chosen.has(c.id);
      cb.onchange = async () => {
        const now = new Set(S.gori_channels || []);
        if (cb.checked) now.add(c.id); else now.delete(c.id);
        await save({ gori_channels: [...now] });
      };
      box.appendChild(lab);
    });
    if (!box.children.length) box.innerHTML = '<div class="lbl">Каналы появятся, когда GORI Studio будет открыт</div>';
  }
  $("goriBrand").onchange = async () => { await save({ gori_brand: $("goriBrand").value }); renderGoriPick(); };
  $("goriFlush").onclick = async () => { await api.gori_flush(); setTimeout(renderGoriState, 1500); };
  $("goriOpen").onclick = () => openGori();

  // --- вкладка GORI прямо в окне ----------------------------------------------------------
  function openGori() {
    if (goriInfo && !goriInfo.online) { api.open_url("http://127.0.0.1:4545"); return; }
    $("goriFrame").src = "http://127.0.0.1:4545/";
    $("goriModal").classList.remove("hidden");
  }
  $("goriClose").onclick = () => { $("goriModal").classList.add("hidden"); $("goriFrame").src = "about:blank"; };
  const top = document.querySelector(".top-right");
  if (top) {
    const b = document.createElement("button");
    b.className = "icon-btn"; b.id = "goriTop"; b.title = "GORI Studio: пайплайн контента"; b.setAttribute("aria-label", b.title);
    b.innerHTML = GORI_ICON;
    b.onclick = openGori;
    top.insertBefore(b, top.firstChild);
  }

  // --- речь, загрузка, экспорт ------------------------------------------------------------
  const BIG = { medium: "1,5 ГБ", "large-v3-turbo": "1,6 ГБ" };
  function renderMac() {
    $("whisperModel").value = S.whisper_model || "small";
    $("speechLang").value = S.language || "ru";
    $("cookiesBrowser").value = S.cookies_browser || "";
    $("bitrate").value = S.bitrate || "high";
    $("maxHeight").value = String(S.max_height || 1080);
    $("outRes").value = String(S.out_res || "1080");
    if (document.activeElement !== $("nameTpl")) $("nameTpl").value = S.name_template || "";
  }
  $("whisperModel").onchange = async () => {
    const v = $("whisperModel").value;
    if (BIG[v] && !(await api.model_ready(v)).ready) {
      const ok = await ask("Скачать модель?", `Эта модель весит около ${BIG[v]}. Она скачается один раз при следующей нарезке.`, "Скачать");
      if (!ok) { $("whisperModel").value = S.whisper_model || "small"; return; }
    }
    await save({ whisper_model: v });
  };
  $("speechLang").onchange = () => save({ language: $("speechLang").value });
  $("cookiesBrowser").onchange = () => save({ cookies_browser: $("cookiesBrowser").value });
  $("bitrate").onchange = () => save({ bitrate: $("bitrate").value });
  $("maxHeight").onchange = () => save({ max_height: Number($("maxHeight").value) });
  $("outRes").onchange = () => save({ out_res: $("outRes").value });
  $("nameTpl").onchange = () => save({ name_template: $("nameTpl").value.trim() || "{источник}_{дата}_{n}_{score}" });
  $("claudeKeySave").onclick = async () => {
    const r = await api.set_claude_key($("claudeKey").value.trim());
    $("claudeKey").value = "";
    $("claudeKeyState").textContent = r.error || (r.has ? "Ключ сохранён" : "Ключ удалён");
  };

  const baseRenderSettings = renderSettings;
  renderSettings = function () {
    baseRenderSettings();
    renderMac();
    if (page === "general" && !document.body.classList.contains("no-gori")) { renderGoriState(); renderGoriPick(); }
  };

  // --- Windows: без GORI, свои названия -------------------------------------------------------
  async function applyPlatform() {
    const p = await api.platform();
    if (!p || p.error) return;
    window.KLIPPER_PLATFORM = p.platform;
    document.body.classList.toggle("os-win", p.platform === "win");
    document.body.classList.toggle("no-gori", !p.gori);
    if (p.platform !== "win") return;
    const sw = document.getElementById("autostartSw");
    if (sw) {
      sw.setAttribute("aria-label", "Запускать вместе с Windows");
      const span = sw.parentElement.querySelector("span");
      if (span && span.firstChild && span.firstChild.nodeType === 3) span.firstChild.textContent = "Запускать вместе с Windows";
    }
    const safari = document.querySelector('#cookiesBrowser option[value="safari"]');
    if (safari) safari.remove();
    const edge = new Option("Брать cookies из Edge", "edge");
    $("cookiesBrowser").add(edge);
    document.querySelectorAll("#macSec .tipbox").forEach((t) => { t.textContent = t.textContent.replace("Связке ключей macOS", "Диспетчере учётных данных Windows"); });
    const t = document.querySelector("#macSec .sec-title");
    if (t) t.lastChild.textContent = "Речь, загрузка, экспорт";
  }

  window.addEventListener("pywebviewready", () => {
    applyPlatform();
    setTimeout(async () => {
      if (!document.body.classList.contains("no-gori")) renderGoriState();
      const k = await api.claude_key_state();
      $("claudeKeyState").textContent = k && k.has ? "Ключ сохранён" : "";
    }, 300);
  });
})();
