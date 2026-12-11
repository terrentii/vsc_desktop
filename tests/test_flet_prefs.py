"""Flet-версия: настройки без Qt пишутся в тот же ini, что и QSettings."""

import pytest

pytest.importorskip("flet")

from mys_flet import prefs  # noqa: E402


@pytest.fixture
def ini(tmp_path, monkeypatch):
    path = tmp_path / "MYS Desktop.ini"
    monkeypatch.setenv("MYS_PREFS_PATH", str(path))
    return path


def test_defaults_without_file(ini):
    assert prefs.load_theme() == "dark"
    assert prefs.load_mode() == "decentralized"


def test_roundtrip(ini):
    prefs.save_theme("light")
    prefs.save_mode("centralized")
    assert prefs.load_theme() == "light"
    assert prefs.load_mode() == "centralized"


def test_reads_qsettings_file(ini):
    # Формат, который пишет QSettings(IniFormat): секция [ui], ключи без пробелов.
    ini.write_text("[ui]\ntheme=light\nmode=centralized\n", encoding="utf-8")
    assert prefs.load_theme() == "light"
    assert prefs.load_mode() == "centralized"


def test_ignores_unknown_values(ini):
    ini.write_text("[ui]\ntheme=neon\nmode=x\n", encoding="utf-8")
    assert prefs.load_theme() == "dark"
    assert prefs.load_mode() == "decentralized"
    prefs.save_theme("neon")  # недопустимое не пишется
    assert "neon" in ini.read_text(encoding="utf-8")  # старое значение не тронуто
    assert prefs.load_theme() == "dark"


def test_broken_file_is_default(ini):
    ini.write_text("не ini вовсе [[[", encoding="utf-8")
    assert prefs.load_theme("light") == "light"
