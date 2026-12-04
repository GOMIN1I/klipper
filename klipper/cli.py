"""Клиппер без окна.
  klipper analyze <ссылка|файл>               — моменты и транскрипт, без рендера
  klipper "<ссылка|файл>" --clips 8 --preset gta --gori   — нарезать
  klipper film <файл|папка сериала> --clips 6 — режим «Кино»
  klipper selfcheck [--no-net] [--json]       — самопроверка (ffmpeg, кодировщик, речь, сеть, скачивание)
  klipper report [комментарий]                — собрать отчёт об ошибке (zip на рабочий стол)
  klipper "<ссылка>" --from 4:00:00 --to 4:03:00 — только отрезок (как «Только отрезок» в окне)
"""
from __future__ import annotations

import argparse
from pathlib import Path
import json
import sys
import time

from . import paths


def _ctx(job):
    from .jobs import Ctx
    return Ctx(job, emit=False)


def cmd_analyze(a):
    from .engine import analysis, curate, scoring
    from .store import get as store
    s = store().settings()
    mode = "twitch" if "twitch.tv" in a.source or "kick.com" in a.source else "video"
    from . import settings as st
    s = st.tab_view(s, mode)
    t0 = time.time()
    ctx = _ctx({"mode": mode})
    meta = analysis.resolve(a.source, s, ctx)
    an = analysis.analyze(meta, s, ctx, need_speech=not a.no_speech)
    hints = analysis.hints(meta)
    total, parts = scoring.interest(an["sig"], an["chat"], an["tr"], s, mode, hints)
    s = {**s, "clips": a.clips or s["clips"]}
    moments, _, info = curate.pick(total, parts, meta["duration"], s, an, hints, mode=mode)
    if info.get("note"):
        print(info["note"])
    print()
    words = sum(len(x["words"]) for x in (an["tr"] or {}).get("segments", []))
    print(f"Видео: {meta['title']} · {meta['duration']:.0f} с · слов: {words} · чат: {len(an['chat'])} · "
          f"{time.time() - t0:.1f} с")
    for m in moments:
        print(f"  {m['start']:7.1f}–{m['end']:7.1f}  score {m['score']:5.2f}  AI {m.get('viral_pre', '-')}  [{m['why']}]  {m['text'][:90]}")
    if a.json:
        print(json.dumps({"meta": meta, "moments": moments}, ensure_ascii=False, indent=1))


def cmd_cut(a, mode=None):
    from .engine import pipeline
    from .store import get as store
    from . import presets
    s = store().settings()
    if a.preset:
        look = presets.find(a.preset)
        if look is None:
            print(f"Пресет «{a.preset}» не найден", file=sys.stderr)
            return 2
    else:
        look = None
    if mode is None:
        mode = "twitch" if ("twitch.tv" in a.source or "kick.com" in a.source) else "video"
    over = {"film": mode == "film"}      # не зависеть от последней вкладки в приложении
    if look:
        over.update(look)
    if a.clips:
        over["clips" if mode == "twitch" else "v_clips"] = a.clips
    if a.montage:                    # auto — сам подбирает, off — без монтажа, иначе id пресета (podcast, streamer…)
        over["montage_force"] = "" if a.montage == "auto" else a.montage
    if a.speaker:                    # кто говорит (для названия «Отар про …»), если не видно из названия видео
        over["v_speaker_name"] = a.speaker
    if a.footage:                    # «видео + футаж внизу»: fg:subway-surfers, fg:doodle-jump, random…
        over.update({"v_split": True, "v_anim": a.footage})
    if a.height:
        over["max_height"] = a.height
    if a.gori:
        over["gori_on"] = True
    if a.square:
        over["export_square"] = True
    if a.wide:
        over["export_wide"] = True
    from .engine import sources
    span = [_secs(a.start), _secs(a.end)] if (a.start or a.end) else None
    job = {"id": "cli", "source": a.source, "mode": mode, "span": span, "replace": True,
           "label": sources.label(a.source), "key": sources.source_key(a.source), "kind": sources.classify(a.source),
           "overrides": over, "auto": False}
    ctx = _ctx(job)
    t0 = time.time()
    from .jobs import Cancelled, UserError
    try:
        res = pipeline.run(job, ctx)
    except UserError as e:
        from . import report
        report.remember_error(job, str(e), e)
        print("\n" + str(e), file=sys.stderr)
        return 1
    except (KeyboardInterrupt, Cancelled):
        print("\nОстановлено", file=sys.stderr)
        return 130
    except Exception as e:  # noqa: BLE001 — стек в отчёт, и падаем как раньше
        from . import report
        report.remember_error(job, f"Что-то пошло не так: {e}", e)
        raise
    print(f"\nГотово за {time.time() - t0:.0f} с: {len(ctx.clips)} клипов → {res.get('folder')}")
    for c in ctx.clips:
        print("  ", c["file"])
    return 0


def _secs(t: str) -> float | None:
    if not t:
        return None
    x = 0.0
    for part in str(t).split(":"):
        x = x * 60 + float(part)
    return x


def cmd_selfcheck(argv) -> int:
    from . import selfcheck
    ap = argparse.ArgumentParser(prog="klipper selfcheck")
    ap.add_argument("--no-net", action="store_true", help="без проверки сайтов и скачивания")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    res = selfcheck.run(net=not a.no_net, progress=lambda name, f: print(f"… {name}", file=sys.stderr, flush=True))
    print(json.dumps(res, ensure_ascii=False, indent=1) if a.json else selfcheck.as_text(res))
    return 1 if res["status"] == "fail" else 0


def cmd_check(argv) -> int:
    """Самопроверка готовых клипов по чек-листу: python -m klipper.cli check <папка | --last>"""
    from .engine import qa
    from .store import get as store
    ap = argparse.ArgumentParser(prog="klipper check")
    ap.add_argument("folder", nargs="?", default="")
    ap.add_argument("--last", action="store_true", help="последняя нарезка")
    a = ap.parse_args(argv)
    folder = a.folder
    if a.last or not folder:
        cuts = store().cuts()
        if not cuts:
            print("нарезок ещё нет")
            return 1
        folder = cuts[0]["folder"]
    s = store().settings()
    bad = 0
    print(f"Проверка: {folder}")
    for name, res in qa.check_files(Path(folder), s):
        print(("✓ " if res["ok"] else "✗ ") + name)
        if not res["ok"]:
            bad += 1
            print(qa.summary(res))
    print(f"\n{'Всё по чек-листу' if not bad else f'Не прошли проверку: {bad}'}")
    return 1 if bad else 0


def cmd_playbook(argv) -> int:
    from .engine import qa
    pb = qa.playbook()
    print(pb.get("about", ""), "\n")
    for c in pb["checklist"]:
        print(f"[{c['id']}] {c['name']}\n    правило: {c['rule']}\n    если не так: {c['fix']}")
    print("\nФормат названия по типу видео:")
    for k, f in pb.get("title_formats", {}).items():
        print(f"  [{k}] {f['when']}: {f['format']}" + (f"  — напр.: {'; '.join(f.get('examples', [])[:2])}" if f.get("examples") else ""))
    ex = pb.get("title_examples", {})
    print("\nХорошие названия:\n  " + "\n  ".join(ex.get("good", [])))
    print("\nПлохие названия:\n  " + "\n  ".join(f"{b['text']}  ({b['why']})" for b in ex.get("bad", [])))
    print("\nРецепт:", ex.get("recipe", ""))
    print("\nКоманды:\n  " + "\n  ".join(f"{k}: {v}" for k, v in pb.get("commands", {}).items()))
    return 0


def main(argv=None):
    paths.setup_logging()
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] == "check":
        return cmd_check(argv[1:])
    if argv and argv[0] == "playbook":
        return cmd_playbook(argv[1:])
    if argv and argv[0] == "selfcheck":
        return cmd_selfcheck(argv[1:])
    if argv and argv[0] == "report":
        from . import report
        out = report.make(" ".join(argv[1:]))
        print(report.summary_text())
        print(f"\nОтчёт: {out}")
        return 0
    if argv and argv[0] in ("analyze", "film", "cut"):
        sub = argv.pop(0)
    else:
        sub = "cut"
    ap = argparse.ArgumentParser(prog="klipper", description="Клиппер: нарезка видео в вертикальные клипы")
    ap.add_argument("source", help="ссылка или путь к файлу/папке")
    ap.add_argument("--clips", type=int, default=0)
    ap.add_argument("--preset", default="")
    ap.add_argument("--montage", default="", help="пресет монтажа: auto | off | podcast | streamer …")
    ap.add_argument("--speaker", default="", help="кто говорит в видео: «Отар Кушанашвили»")
    ap.add_argument("--footage", default="", help="футаж внизу: fg:subway-surfers | fg:doodle-jump | random")
    ap.add_argument("--gori", action="store_true", help="отправить клипы в GORI Studio")
    ap.add_argument("--square", action="store_true", help="дополнительно 1:1")
    ap.add_argument("--wide", action="store_true", help="дополнительно 16:9")
    ap.add_argument("--height", type=int, default=0, help="макс. высота скачиваемого видео, напр. 720")
    ap.add_argument("--no-speech", action="store_true")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--from", dest="start", default="", help="начало отрезка: 4:00:00 или секунды")
    ap.add_argument("--to", dest="end", default="", help="конец отрезка")
    a = ap.parse_args(argv)
    if sub == "analyze":
        return cmd_analyze(a) or 0
    if sub == "film":
        return cmd_cut(a, mode="film")
    return cmd_cut(a)


if __name__ == "__main__":
    sys.exit(main())
