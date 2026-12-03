from klipper import updater


def test_newer():
    assert updater.newer("2.0.1", "2.0.0")
    assert updater.newer("2.1", "2.0.9")
    assert updater.newer("10.0.0", "9.9.9")
    assert not updater.newer("2.0.0", "2.0.0")
    assert not updater.newer("1.9", "2.0")
    assert updater.newer("v2.0.1", "2.0.0")


def test_version_file():
    assert updater.version() != "0"


def _fresh(monkeypatch, tmp_path, remote="9.9.9", fail=False):
    monkeypatch.setattr(updater, "UPD_DIR", tmp_path)
    monkeypatch.setattr(updater, "repo", lambda: "owner/repo")
    monkeypatch.setattr(updater, "_set", lambda **kw: updater._state.clear() or updater._state.update(kw))
    calls = []

    def fake_remote(rp):
        calls.append(rp)
        if fail:
            raise OSError("offline")
        return remote, "notes"

    monkeypatch.setattr(updater, "_remote_version", fake_remote)
    monkeypatch.setattr(updater, "_download", lambda rp, rv, notes: updater._set(state="ready", version=rv, notes=notes))
    return calls


def test_manual_check_finds_new_version_at_once(monkeypatch, tmp_path):
    _fresh(monkeypatch, tmp_path)
    st = updater.check(force=True)
    assert st["state"] == "ready" and st["version"] == "9.9.9"


def test_manual_check_reports_latest_with_time(monkeypatch, tmp_path):
    _fresh(monkeypatch, tmp_path, remote=updater.version())
    st = updater.check(force=True)
    assert st["state"] == "none" and st["checked"] > 0


def test_manual_check_shows_offline_error_but_background_stays_silent(monkeypatch, tmp_path):
    _fresh(monkeypatch, tmp_path, fail=True)
    assert updater.check(force=True)["state"] == "error"
    assert updater.check(force=False)["state"] == "none"


def test_second_click_during_check_does_not_start_second_download(monkeypatch, tmp_path):
    calls = _fresh(monkeypatch, tmp_path)
    assert updater._busy.acquire(blocking=False)
    try:
        updater.check(force=True)
        assert calls == []
    finally:
        updater._busy.release()
    updater.check(force=True)
    assert len(calls) == 1
