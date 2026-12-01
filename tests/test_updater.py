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
