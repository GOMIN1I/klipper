# Музыкальная библиотека: отчёт по анализу папки «FOR SHORTS»

Модуль: `klipper/music.py`. Тесты: `tests/test_music.py` (14 тестов, без сети, < 1 с).
Проверка на настоящей папке шла в изолированную папку данных (`KLIPPER_DATA` во временной папке).
Импортировано 29 треков из 29, повторный импорт пропустил все 29 (дедупликация по SHA-1 содержимого).
Оригиналы не менялись: листинг папки до и после совпал.
Скорость: около 12 с на все 29 треков (декодирование ffmpeg + анализ numpy), повторный анализ около 9 с.

## Где что лежит

| Что | Путь |
|---|---|
| Копии треков | `<DATA>/music/files/<id>.<ext>` (id — первые 12 символов SHA-1 содержимого) |
| Каталог | `<DATA>/music/catalog.json` (список карточек, атомарная запись через временный файл + `os.replace`) |
| Пики волны | `<DATA>/music/waves/<id>.json` (2000 точек, `waveform(n)` прореживает) |
| Статистика выбора | `store().get("music_prefs")` — `{id: {"kept": n, "replaced": n}}` |

`<DATA>` — это `paths.DATA` (на Mac `~/Library/Application Support/Klipper`, на Windows `%APPDATA%\Klipper`).
Хранятся копии, а не ссылки, поэтому библиотека переживёт перенос или удаление исходной папки.

## Как считается (всё из звука)

- **Декодирование:** ffmpeg, моно 22050 Гц float32. В той же команде фильтр `ebur128` даёт интегральную громкость (LUFS) и LRA.
- **Покадровые признаки:** STFT 1024 / шаг 256 (~86 кадров/с), 64 мел-полосы. Огибающая атак — spectral flux (положительная разность лог-мел), отдельно низкочастотная огибающая (бочка). Плюс RMS, спектральный центроид («яркость») и доля баса ниже 150 Гц.
- **Темп:** автокорреляция огибающей; кандидат оценивается суммой автокорреляции на 1–4 периодах, что уточняет темп до сотых BPM. Мягкое априори около 120. Диапазон «сырого» темпа `bpm_raw` — 60–200, показываемый `bpm` свёрнут в 80–160.
- **Октавная неоднозначность:** `alt_ratio` — сила пика автокорреляции на половине периода относительно целого. При ≥ 0.5 или при сыром темпе вне 80–160 ставится `octave_ambiguous: true`, а в `bpm_alt` кладётся двойной или половинный темп.
- **Биты:** динамическое программирование по Эллису (2007), tightness 100. Слабые биты в тишине по краям срезаются. Поправка +11 мс: центрированное окно STFT видит атаку раньше; замерено на щелчках, ошибка после поправки ±3 мс.
- **Сильные доли (`strong_beats`):** каждый 4-й бит. Фазу такта выбирает сила атак на битах (бочка + общая).
- **Дроп (`drop`, `drop_end`):** окно 20 с с наибольшей громкостью и плотностью атак. Начало уточняется по самому резкому подъёму энергии рядом и прилипает к ближайшей сильной доле. Конец ставится там, где энергия проседает, в пределах 15–30 с.
- **Энергия:** `energy_raw` = громкость (LUFS) + плотность атак + яркость + немного темпа. `energy` 0..1 — перцентиль внутри библиотеки, то есть «относительно ваших треков», а не абсолютная шкала. То же для яркости (`brightness_n`).
- **Регулярность (`regularity`, «танцевальность»):** сила пульса + стабильность межбитовых интервалов + насколько атаки на битах сильнее средних.
- **Теги и слова:** теги ffprobe (title/artist/genre/album) и слова имени файла (`keywords`).

## Точность

**Синтетика (тесты):**
- Щелчки 90/120/150 BPM определяются точно, ±0.2 BPM.
- 70 BPM определяется как сырой 70 и показывается как 140.
- Биты на щелчках ложатся с ошибкой < 25 мс (фактически ~3 мс после поправки).
- Сильные доли попадают на акцентированные щелчки.

**Сверка с известными значениями.** Значения из задания («Monkeys ~130», «Sneaky Snitch ~82», «Hotline Bling 135/67») звук не подтвердил. Я проверил автокорреляцию напрямую:
- **Monkeys Spinning Monkeys:** пики строго на лагах 36 / 72 / 144 / 287 кадров, это **143.6 BPM** (альтернатива 71.8). Независимая MIDI-транскрипция (MIDIShow) даёт 144 BPM. Оценщик я не трогал.
- **Sneaky Snitch:** пики на 59.4 / 118.9 кадра, это **86.9 BPM**. Нотная аранжировка на Musicnotes помечена «q = 87».
- **Hotline Bling (Billie Eilish):** это медленная акустическая кавер-версия, поэтому 135 BPM оригинала Drake сюда не относятся. Намерено **112.4** (пики 45.5 / 91.5 кадра, у акустики слабые атаки, уверенность 0.27). Это значение не подтверждено, считайте его приблизительным.
- **Fluffing a Duck:** 122.1, решётка восьмых 244 видна идеально. **Can You Feel My Heart:** сырой 64.0, показывается 128.

**Где темпу верить меньше** (`tempo_confidence` < 0.3, мягкие атаки, вокал, slowed):
- see you again slowed — 0.16
- you lost – Scheming — 0.01; регулярность 0.36, ритм почти не читается
- like him (tiktok version) — 0.10; сырой 164, показывается 82
- Hotline Bling — 0.27
- mrs magic — 0.29
- Sneaky Adventure — 0.27
- ødyzon – sleepless — 0.26

У этих треков биты годятся для лёгких склеек, но не для жёсткого монтажа «в каждый удар».

**Половинный/двойной темп.** У большинства треков сильны восьмые, поэтому флаг ⚠ стоит часто. Это честная неоднозначность, а не ошибка:
- Bedroom — 75 или 151
- BMTH — 64 или 128
- Ravens Rock — 172 или 86
- DVRST Close Eyes — 96 или 192
- IMPXSTR — 90 или 180
- NBSPLV — 90 или 179

Для бразильского фонка (FUNK ABNORMAL, PASSO BEM SOLTO — по 115.7) темп ниже обычных ~130 у фанка, что согласуется с пометкой «Slowed» в названии.

## Классификация: авто и суждение

- **`auto_class`** — автоматическая классификация. Она хранится всегда, правила в `classify_auto()`. Жанровые ярлыки берутся из слов (phonk, funk, slowed, reverb, tiktok, Kevin MacLeod, type beat, background music, sad), а энергия, регулярность, яркость, бас и темп решают настроение, категории и запасной жанр.
- **Суждение:** для 27 из 29 треков я заполнил таблицу `JUDGEMENT` в `music.py`. Это моё решение по посчитанным признакам и знанию этих треков, ключ — имя файла. Поля из неё помечены `field_src[поле] = "judgement"`, у такого трека `auto: false`.
- **Полностью авто:** «alvedon – retire» и «ødyzon – sleepless» — их я не узнал, суждения нет.
- **Правки пользователя** через `update()` помечаются `"user"` и не перетираются при переанализе. `update(id, {"reset": true})` возвращает поля к суждению или авто.
- **Слабое место авто:** жанр по одному звуку определяется плохо. Например, Champagne Coast и The Perfect Girl авто посчитал «phonk/агрессивный», потому что у них громкий мастер, ровный бас и 120–130 BPM. Суждение это исправило.

Последний столбец таблицы — «Что чьё»:
- «всё авто» — суждения нет, всё посчитано автоматически;
- «суждение = авто» — суждение совпало с автоматикой;
- «суждение: …» — какие поля суждение поменяло относительно авто.

BPM, энергия, дроп и биты всегда автоматические.

Площадки:
- фонк и эпик-эдиты → Shorts + TikTok (Shorts любит фонк-эдиты);
- TikTok-тренды, slowed и Kevin MacLeod → TikTok (MacLeod ещё и стрим, вайб goofy);
- грустные и спокойные → стрим `sad_chill` и эдиты фильмов/сериалов.

## Таблица

⚠ — октавная неоднозначность темпа. В скобках — сырой темп, если он отличается от показываемого.

| # | Трек | BPM (сырой) | Энергия | Жанр | Настроение | Категории | Площадки | Универс. | Вайб стрима | Что чьё |
|---|---|---|---|---|---|---|---|---|---|---|
| 1 | [FREE] OLD SCHOOL KANYE WEST TYPE BEAT - HAPPI… | 80 ⚠ | 0.36 | instrumental hip-hop | бодрый | стрим, универс. | Shorts, TikTok | да | sad_chill | суждение: настр., катег. |
| 2 | alvedon - retire (final) | 144 | 0.82 | pop instrumental | бодрый | универс. | Shorts, TikTok | да | — | всё авто |
| 3 | Bedroom - In My Head (Official Audio) | 151 (75) ⚠ | 0.43 | lofi/indie | грустный | фильм, сериал, стрим | Shorts, TikTok | — | sad_chill | суждение: жанр, настр., катег., универс. |
| 4 | Billie Eilish - Hotline Bling (InstrumentalTik… | 112 | 0.32 | lofi/indie | грустный | фильм, сериал, стрим | TikTok | — | sad_chill | суждение: настр. |
| 5 | Bring Me The Horizon - Can You Feel My Heart | 128 (64) ⚠ | 0.79 | rock | эпичный | фильм, сериал, игра | Shorts, TikTok | — | — | суждение: жанр, настр. |
| 6 | Champagne Coast - Instrumental | 121 ⚠ | 0.93 | lofi/indie | спокойный | фильм, сериал, стрим, универс. | Shorts, TikTok | да | sad_chill | суждение: жанр, настр., катег., универс., вайб |
| 7 | CLIMA DO PRIMAVERA | 85 | 0.61 | brazilian phonk / funk | агрессивный | фильм, сериал, игра | Shorts, TikTok | — | — | суждение: жанр |
| 8 | DJ Asul - MATADORA (Lyrics) | 130 | 0.96 | brazilian phonk / funk | агрессивный | фильм, сериал, игра | Shorts, TikTok | — | — | суждение: жанр |
| 9 | DVRST - Close Eyes | 96 ⚠ | 0.64 | phonk | агрессивный | фильм, сериал, игра | Shorts, TikTok | — | — | суждение: жанр, настр., катег., универс. |
| 10 | Fluffing a Duck - Background Music (HD) | 122 ⚠ | 0.18 | comedy background (Kevin MacLeod) | дурашливый/goofy | стрим | TikTok | — | goofy | суждение = авто |
| 11 | FUNK ABNORMAL (Slowed) - DJ V12 | 116 ⚠ | 1.00 | brazilian phonk / funk | агрессивный | фильм, сериал, игра | Shorts, TikTok | — | — | суждение = авто |
| 12 | i was only temporary (Slowed + Reverb) | 101 ⚠ | 0.11 | slowed + reverb | грустный | фильм, сериал, стрим | TikTok | — | sad_chill | суждение = авто |
| 13 | IMPXSTR - GALAXY! | 90 ⚠ | 0.50 | phonk | агрессивный | фильм, сериал, игра | Shorts, TikTok | — | — | суждение: жанр, настр., катег., универс., вайб |
| 14 | Investigations (Kevin MacLeod) - Gaming Backgr… | 95 ⚠ | 0.04 | comedy background (Kevin MacLeod) | дурашливый/goofy | игра, стрим | TikTok | — | goofy | суждение: катег. |
| 15 | Monkeys Spinning Monkeys (Kevin MacLeod) - Bac… | 144 ⚠ | 0.46 | comedy background (Kevin MacLeod) | дурашливый/goofy | стрим | TikTok | — | goofy | суждение = авто |
| 16 | mrs magic - strawberry guy (instrumental slowed) | 118 ⚠ | 0.25 | slowed + reverb | спокойный | фильм, сериал, стрим | TikTok | — | sad_chill | суждение: настр. |
| 17 | NBSPLV - The lost soul down X Lost soul  [ Cha… | 90 ⚠ | 0.39 | phonk | грустный | фильм, сериал, игра, стрим | Shorts, TikTok | — | sad_chill | суждение: жанр, катег., универс. |
| 18 | Nightcrawler (Instrumental) | 124 ⚠ | 0.54 | instrumental hip-hop | эпичный | фильм, сериал, игра | Shorts, TikTok | — | — | суждение: жанр, настр., катег., универс., вайб |
| 19 | PASSO BEM SOLTO (Slowed) | 116 ⚠ | 0.71 | brazilian phonk / funk | агрессивный | фильм, сериал, игра | Shorts, TikTok | — | — | суждение: жанр, настр., катег., площ., универс. |
| 20 | Ravens Rock - Sweet Dreams [Official Audio 202… | 86 (172) ⚠ | 0.86 | rock | эпичный | фильм, сериал, игра | Shorts, TikTok | — | — | суждение: жанр, настр., катег., универс. |
| 21 | Sneaky Adventure - Background Music (HD) | 108 ⚠ | 0.00 | comedy/game background | дурашливый/goofy | стрим | TikTok | — | goofy | суждение = авто |
| 22 | Sneaky Snitch (Kevin MacLeod) - Background Mus… | 87 ⚠ | 0.07 | comedy background (Kevin MacLeod) | дурашливый/goofy | стрим | TikTok | — | goofy | суждение = авто |
| 23 | The Perfect Girl (Instrumental) | 129 ⚠ | 0.75 | darkwave / synth | спокойный | фильм, сериал, стрим, универс. | Shorts, TikTok | да | sad_chill | суждение: жанр, настр., катег., универс., вайб |
| 24 | TIKI TIKI (Slowed) | 138 | 0.89 | brazilian phonk / funk | агрессивный | фильм, сериал, игра | Shorts, TikTok | — | — | суждение: жанр, настр., площ. |
| 25 | tyler see you again slowed | 126 (63) ⚠ | 0.21 | slowed + reverb | спокойный | фильм, сериал, стрим | TikTok | — | sad_chill | суждение: настр. |
| 26 | Wii Music - Gaming Background Music (HD) | 114 ⚠ | 0.14 | comedy/game background | дурашливый/goofy | игра, стрим | TikTok | — | goofy | суждение: катег. |
| 27 | you lost - Scheming (Instrumental Slowed) (son… | 126 (63) ⚠ | 0.68 | slowed + reverb | грустный | фильм, сериал, стрим | Shorts, TikTok | — | sad_chill | суждение: площ. |
| 28 | ødyzon - sleepless | 88 ⚠ | 0.29 | lofi/indie | грустный | фильм, сериал, стрим | Shorts, TikTok | — | sad_chill | всё авто |
| 29 | ☆ like him- tyler,the creator,lola young [tikt… | 82 (164) ⚠ | 0.57 | hip-hop / soul | грустный | фильм, сериал, стрим | TikTok | — | sad_chill | суждение: жанр, настр., катег., универс. |

## Неуверенные места (суждение)

- **NBSPLV – The lost soul down:** назван «phonk» условно — это мрачный атмосферный трек для аниме-эдитов. Ритм очень ровный (рег. 0.92), энергия средняя.
- **The Perfect Girl:** darkwave/synth, жанра нет в базовом списке. Отмечен универсальным, потому что его используют везде.
- **Wii Music и Sneaky Adventure:** в имени файла автор не указан, поэтому жанр «comedy/game background» без пометки Kevin MacLeod.
- **Ravens Rock – Sweet Dreams:** рок/кинематографичная версия. Темп 172 или 86 неоднозначен.
- **Kanye type beat «HAPPINESS»:** настроение «бодрый» — моё суждение по названию и жанру. Автоматика по энергии (0.36) сказала «спокойный».
- **Champagne Coast:** энергия 0.93 высокая, потому что громкий плотный мастер. По ощущению трек спокойный, настроение выставлено суждением.

## API (для интеграции)

```
import_folder(path) -> {"added", "skipped", "tracks": [...], "errors"?}
ensure_default_library() -> то же (ничего не делает, если каталог не пуст или папки нет)
reanalyze(track_id=None) -> {"reanalyzed": n}
catalog(f) -> {"items": [...], "total": n}   # f: q, category, platform, genre, mood, universal,
                                             #    stream_vibe, strict, sort(title|bpm|energy|added)
get(track_id) -> dict | None                 # полная карточка с beats/strong_beats/energy_curve и url
pick(category, platform=None, preset=None, exclude=(), seed=None) -> dict | None   # + pick_score
update(track_id, patch) -> dict              # genre, mood, categories, platforms, universal,
                                             # stream_vibe, title, artist, reset
remove(track_id) -> {"ok": True, "id"}
beats(track_id, start, length) / strong_beats(...) -> [секунды от start]
waveform(track_id, n=400) -> [0..1]
preference_weights() -> {id: множитель}      # 2·(kept+1)/(kept+replaced+2), в пределах 0.2–2.0
record_choice(track_id, kept) -> {"ok", "kept", "replaced"}
```

Все функции ловят исключения: ошибка приходит как `{"error": "Музыка: …"}`, для `get`/`pick` — как `None`, для списков — как `[]`.
