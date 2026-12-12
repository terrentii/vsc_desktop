"""Тема приложения: цвета из design/tokens.json (через tokens.py) и шрифты."""

from __future__ import annotations

import os

import flet as ft

from mys_desktop import tokens as palette


THEMES = {"dark": palette.DARK, "light": palette.LIGHT}

ASSETS_DIR = os.environ.get("FLET_ASSETS_DIR") or os.path.join(os.path.dirname(__file__), "..", "..", "assets")
FONT_UI = "GOST type B"
FONT_CODE = "Cascadia Mono"
FONT_SPARE = "GOST type A"  # в type B нет €, °, кавычек “” и украинских букв
FONTS = {
    FONT_UI: "fonts/gost-type-b-bold.ttf",
    FONT_CODE: "fonts/cascadia-mono.ttf",
    FONT_SPARE: "fonts/gost-type-a-bold.ttf",
}
WEIGHT = ft.FontWeight.W_400  # файлы шрифтов уже утолщены (design/bold.py): жирность на лету мутная
LOGO, ICON = "mys.png", "mys.ico"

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
    body = ft.TextStyle(font_family=FONT_UI, font_family_fallback=[FONT_SPARE], weight=WEIGHT)
    th = ft.Theme(font_family=FONT_UI, text_theme=ft.TextTheme(body_medium=body, body_large=body), color_scheme_seed=t["fill"], scrollbar_theme=ft.ScrollbarTheme(
        thickness=6, radius=0, thumb_color=t["hairline"], track_visibility=False))
    page.theme = th
    page.dark_theme = th
    page.bgcolor = t["paper"] if page.web else ft.Colors.TRANSPARENT
    page.window.bgcolor = ft.Colors.TRANSPARENT  # за скруглёнными углами виден рабочий стол
    page.padding = 0
    page.spacing = 0


def mounted(control: ft.Control) -> bool:
    """Добавлен ли контрол на страницу (во Flet 1.x ``.page`` иначе бросает)."""
    try:
        return control.page is not None
    except RuntimeError:
        return False


def alpha(color: str, a: float) -> str:
    """Цвет #rrggbb с прозрачностью."""
    return f"#{round(a * 255):02x}{color[-6:]}"
