"""Самопроверка и отчёт об ошибке: работают без сети, не роняют программу и не выдают секретов."""
import json
import zipfile

from klipper import report, selfcheck


def test_selfcheck_offline_steps_have_status_and_text(monkeypatch, tmp_path):
    monkeypatch.setattr(selfcheck, "RESULT", tmp_path / "selfcheck.json")
    res = selfcheck.run(net=False)
    ids = [s["id"] for s in res["steps"]]
    assert ids == ["system", "folders", "disk", "ffmpeg", "encode", "fonts", "speech"]
    assert all(s["status"] in ("ok", "warn", "fail") for s in res["steps"])
    assert res["status"] in ("ok", "warn", "fail")
    assert selfcheck.last()["steps"] == res["steps"]
    assert "Самопроверка" in selfcheck.as_text(res)


def test_selfcheck_step_never_raises_and_hides_class_of_user_errors():
    from klipper.jobs import UserError

    def boom():
        raise UserError("Сайт просит войти")

    def crash():
        raise ValueError("сломалось")

    assert selfcheck._step("x", "X", boom)["detail"] == "Сайт просит войти"
    st = selfcheck._step("y", "Y", crash)
    assert st["status"] == "fail" and st["detail"].startswith("ValueError")


def test_report_has_error_with_cause_and_no_secrets(monkeypatch, tmp_path):
    monkeypatch.setattr(report, "LAST_ERROR", tmp_path / "last_error.json")
    monkeypatch.setattr(selfcheck, "RESULT", tmp_path / "selfcheck.json")
    from klipper.store import get as store
    real = store().settings
    monkeypatch.setattr(type(store()), "settings",
                        lambda self: {**real(), "claude_key": "sk-secret", "cookies_browser": "chrome"})
    try:
        try:
            raise OSError("ffmpeg exited with code 4294967274")
        except OSError as e:
            raise RuntimeError("Не получилось скачать видео 🚨") from e
    except RuntimeError as e:
        report.remember_error({"source": "https://www.twitch.tv/videos/1", "mode": "twitch", "span": [14400, 14460]},
                              str(e), e)
    out = report.make("тест", run_check=False, out_dir=tmp_path)
    z = zipfile.ZipFile(out)
    names = set(z.namelist())
    assert {"README.txt", "info.json", "last_error.json"} <= names
    err = json.loads(z.read("last_error.json"))
    assert "4294967274" in err["traceback"]           # исходная причина, а не только «понятный» текст
    assert err["span"] == [14400, 14460]
    info = json.loads(z.read("info.json"))
    assert info["settings"]["claude_key"] == "***" and info["settings"]["cookies_browser"] == "***"
    assert "sk-secret" not in z.read("info.json").decode("utf-8")
    assert "Не получилось скачать видео 🚨" in z.read("README.txt").decode("utf-8")


def test_cli_time_parsing():
    from klipper.cli import _secs
    assert _secs("4:00:00") == 14400 and _secs("1:30") == 90 and _secs("75") == 75 and _secs("") is None
