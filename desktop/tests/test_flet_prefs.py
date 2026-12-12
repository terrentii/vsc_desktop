"""Настройки читаются из того же файла, что у версии на Qt."""

import pytest

from mys_desktop import prefs


@pytest.fixture
def ini(tmp_path, monkeypatch):
    path = tmp_path / "MYS Desktop.ini"
    monkeypatch.setenv("MYS_PREFS_PATH", str(path))
    return path


def test_defaults_without_file(ini):
    assert prefs.load_theme() == "dark"


def test_roundtrip(ini):
    prefs.save_theme("light")
    assert prefs.load_theme() == "light"


def test_reads_qsettings_file(ini):
    ini.write_text("[ui]\ntheme=light\n", encoding="utf-8")
    assert prefs.load_theme() == "light"


def test_ignores_unknown_values(ini):
    ini.write_text("[ui]\ntheme=neon\n", encoding="utf-8")
    assert prefs.load_theme() == "dark"
    prefs.save_theme("neon")  # недопустимое не пишется
    assert "neon" in ini.read_text(encoding="utf-8")  # старое значение не тронуто
    assert prefs.load_theme() == "dark"


def test_broken_file_is_default(ini):
    ini.write_text("не ini вовсе [[[", encoding="utf-8")
    assert prefs.load_theme("light") == "light"
