"""Тема «МЫС Desktop» для Flet — те же токены, что в ``mys_ui.theme``.

Токены продублированы (а не импортированы), потому что ``mys_ui.theme``
тянет PySide6. Когда Qt-версия будет удалена, источником станет этот файл.
Брутализм: квадратные углы, 2px ink-границы, жёсткая блочная тень без размытия.
"""

from __future__ import annotations

import os

import flet as ft

import mys_ui

DARK = {
    "bg": "#06112a", "surface": "#0d1936", "surface2": "#0a1530", "surface3": "#182547",
    "line": "#f3f3f1", "border2": "#2c354a", "text": "#f3f3f1", "text2": "#b1b4b9",
    "text3": "#737985", "accent": "#4d7bff", "accentSoft": "#141e36", "cobalt": "#4d7bff",
    "ink": "#06112a", "warn": "#ff6b73", "success": "#4ade80", "warning": "#e3b341",
    "barBg": "#0a1530", "barFg": "#f3f3f1", "bubbleThem": "#0d1936",
    "bubbleThemText": "#f3f3f1", "field": "#0d1936", "activeBg": "#4d7bff",
    "activeEdge": "#f3f3f1",
}

LIGHT = {
    "bg": "#f3f3f1", "surface": "#ffffff", "surface2": "#f3f3f1", "surface3": "#e9e9e5",
    "line": "#06112a", "border2": "#d2d3d5", "text": "#06112a", "text2": "#575e6e",
    "text3": "#868b96", "accent": "#0040ff", "accentSoft": "#e6ebfb", "cobalt": "#0040ff",
    "ink": "#06112a", "warn": "#da4453", "success": "#1a7f4f", "warning": "#b8860b",
    "barBg": "#06112a", "barFg": "#f3f3f1", "bubbleThem": "#ffffff",
    "bubbleThemText": "#06112a", "field": "#ffffff", "activeBg": "#06112a",
    "activeEdge": "#0040ff",
}

THEMES = {"dark": DARK, "light": LIGHT}

# Высота шапок колонок (список бесед и чат) — их нижние линии на одном уровне.
HEADER_H = 78

# Ресурсы (шрифты, иконка) лежат в пакете mys_ui — им и остаётся assets_dir.
ASSETS_DIR = os.path.dirname(mys_ui.__file__)
FONT_UI = "GOST type B"
FONT_MONO = "GOST 2.304 type A"
FONTS = {
    FONT_UI: "fonts/gost_2_304-81_type_b.ttf",
    FONT_MONO: "fonts/mipgost.ttf",
}
LOGO = "vsc.ico"

_current = "dark"


def tokens(mode: str | None = None) -> dict:
    return THEMES[mode or _current]


def current_mode() -> str:
    return _current


def set_mode(mode: str) -> None:
    global _current
    if mode in THEMES:
        _current = mode


def apply(page: ft.Page) -> None:
    """Шрифты + цвета страницы под текущую тему."""
    t = tokens()
    page.fonts = FONTS
    page.theme_mode = ft.ThemeMode.DARK if _current == "dark" else ft.ThemeMode.LIGHT
    th = ft.Theme(font_family=FONT_UI, color_scheme_seed=t["accent"])
    page.theme = th
    page.dark_theme = th
    page.bgcolor = t["bg"]
    page.padding = 0
    page.spacing = 0


# Шкала размеров текста, px. Размеры фиксированные: от размеров окна не зависят.
FS_LABEL = 15    # моно-метки, статус, чипы
FS_BODY = 20     # текст сообщений, поля ввода
FS_TITLE = 28    # заголовок открытого чата


def mono(size: int = FS_LABEL, *, color: str | None = None, bold: bool = False,
         caps_spacing: float = 0.0) -> ft.TextStyle:
    """Моно-стиль меток; ``caps_spacing`` — разрядка капса (доля размера)."""
    return ft.TextStyle(
        font_family=FONT_UI, size=size, color=color or tokens()["text2"],
        weight=ft.FontWeight.W_700 if bold else None,
        letter_spacing=size * caps_spacing if caps_spacing else None,
    )


def shadow(dx: int, color: str) -> ft.BoxShadow:
    """Жёсткая блочная тень DS (``Npx Npx 0 0``)."""
    return ft.BoxShadow(spread_radius=0, blur_radius=0, offset=ft.Offset(dx, dx), color=color)


def border(width: float = 2, color: str | None = None) -> ft.Border:
    return ft.Border.all(width, color or tokens()["line"])


def mounted(control: ft.Control) -> bool:
    """Добавлен ли контрол на страницу (во Flet 1.x ``.page`` иначе бросает)."""
    try:
        return control.page is not None
    except RuntimeError:
        return False
