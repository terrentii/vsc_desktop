"""Тема и уведомления. Лежат открыто, вне хранилища: тема нужна раньше, чем оно откроется.

Файл и имена ключей те же, что у прежней версии на Qt, поэтому выбор сохраняется."""

from __future__ import annotations

import configparser
import os
import sys

_THEMES = ("dark", "light")


def settings_path() -> str:
    """Путь ini-файла: как у QSettings IniFormat/UserScope на каждой ОС."""
    override = os.environ.get("MYS_PREFS_PATH")  # изоляция в тестах
    if override:
        return override
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or os.path.expanduser("~\\AppData\\Roaming")
    else:
        base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return os.path.join(base, "MYS", "MYS Desktop.ini")


def _read() -> configparser.ConfigParser:
    cp = configparser.ConfigParser(interpolation=None)
    cp.optionxform = str  # регистр ключей как у QSettings
    try:
        cp.read(settings_path(), encoding="utf-8")
    except (configparser.Error, OSError):
        pass  # битый файл — как пустой: значения по умолчанию
    return cp


def _get(key: str) -> str | None:
    return _read().get("ui", key, fallback=None)


def _set(key: str, value: str) -> None:
    cp = _read()
    if not cp.has_section("ui"):
        cp.add_section("ui")
    cp.set("ui", key, value)
    path = settings_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        cp.write(fh, space_around_delimiters=False)
    os.replace(tmp, path)


def load_theme(default: str = "dark") -> str:
    value = _get("theme")
    return value if value in _THEMES else default


def save_theme(mode: str) -> None:
    if mode in _THEMES:
        _set("theme", mode)


def notify() -> bool:
    return _get("notify") != "0"


def save_notify(on: bool) -> None:
    _set("notify", "1" if on else "0")
