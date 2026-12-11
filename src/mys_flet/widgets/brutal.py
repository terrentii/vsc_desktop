"""Брутализм-контролы DS МЫС на Flet: кнопка, поле ввода, плашка-предупреждение.

Перенос ``mys_ui.widgets.brutal``: квадратные углы, 2px ink-граница, жёсткая
смещённая тень, при нажатии кнопка «вдавливается» (сдвиг 2px, тень 4→2px, 90 мс).
Варианты как в Qt-версии: primary — кобальт; ink — чернильная заливка;
danger — warn; default — surface; minimal — без тени, тонкая граница.

Каждый класс — тонкая обёртка: сам Flet-контрол лежит в ``.ctl``.
"""

from __future__ import annotations

from collections.abc import Callable

import flet as ft

from mys_flet import theme

CONTROL_H = 48      # общая высота кнопок и полей (вместе с 4px тенью)
_SHADOW = 4
_PRESS_MS = 90


class BrutalButton:
    def __init__(self, text: str, variant: str = "default", *, small: bool = False,
                 danger: bool = False, shadow: str = "line",
                 on_click: Callable[[], None] | None = None,
                 checkable: bool = False, tooltip: str | None = None,
                 expand: bool | int | None = None, width: int | None = None):
        self._variant = variant
        self._danger = danger
        self._shadow_tok = shadow
        self._small = small
        self.checkable = checkable
        self.checked = False
        self.on_click = on_click
        s = self._shadow()
        self._label = ft.Text(text, size=16 if small else 18, weight=ft.FontWeight.W_700,
                              no_wrap=True)
        self._face = ft.Container(
            content=self._label,
            # alignment растягивает контейнер на всё место — только для заданной ширины
            alignment=ft.Alignment.CENTER if (width or expand) else None,
            padding=ft.Padding.symmetric(horizontal=0 if width else (12 if small else 20),
                                         vertical=0 if (width or expand) else (5 if small else 10)),
            height=(36 if small else CONTROL_H) - s,
            margin=ft.Margin.only(right=s, bottom=s),
            animate=ft.Animation(_PRESS_MS, ft.AnimationCurve.EASE_OUT),
            animate_margin=ft.Animation(_PRESS_MS, ft.AnimationCurve.EASE_OUT),
            width=(width - s) if width else None,
        )
        self.ctl = ft.GestureDetector(
            content=self._face,
            mouse_cursor=ft.MouseCursor.CLICK,
            on_tap_down=lambda _e: self._press(True),
            on_tap_up=lambda _e: self._press(False),
            on_tap_cancel=lambda _e: self._press(False),
            on_tap=lambda _e: self._clicked(),
            on_enter=lambda _e: self._hover(True),
            on_exit=lambda _e: self._hover(False),
            expand=expand,
        )
        if tooltip:
            self._face.tooltip = tooltip
        self._hovered = False
        self._paint()

    # --- состояние ---------------------------------------------------------

    def _shadow(self) -> int:
        return 0 if self._variant == "minimal" else (3 if self._small else _SHADOW)

    def _colors(self, t: dict):
        """(лицо, текст, граница, тень) — как ``BrutalButton._colors`` в Qt."""
        if (self.checkable and self.checked) or self._variant == "primary":
            return t["accent"], "#ffffff", t["ink"], t["line"]
        if self._variant == "ink":
            return t["line"], t["bg"], t["line"], t.get(self._shadow_tok, t["line"])
        if self._variant == "danger":
            return t["warn"], "#ffffff", t["line"], t["line"]
        if self._danger:
            return t["surface"], t["warn"], t["warn"], t["warn"]
        if self._variant == "minimal":
            face = t["line"] if self._hovered else t["surface"]
            fg = t["bg"] if self._hovered else t["text"]
            return face, fg, t["border2"] if not self._hovered else t["line"], t["line"]
        return t["surface"], t["text"], t["line"], t.get(self._shadow_tok, t["line"])

    def _paint(self, pressed: bool = False) -> None:
        t = theme.tokens()
        face, fg, border, shadow_col = self._colors(t)
        if self._hovered and self._variant not in ("minimal",) and not (self.checkable and self.checked):
            face = t["surface3"] if face == t["surface"] else face
        s = self._shadow()
        d = min(2, s) if pressed else 0
        self._face.bgcolor = face
        self._face.border = ft.Border.all(2 if self._variant != "minimal" else 1, border)
        self._label.color = fg
        self._face.margin = ft.Margin.only(left=d, top=d, right=s - d, bottom=s - d)
        self._face.shadow = theme.shadow(s - d, shadow_col) if s - d > 0 else None

    def _refresh(self, pressed: bool = False) -> None:
        self._paint(pressed)
        if theme.mounted(self._face):
            self._face.update()

    def _press(self, down: bool) -> None:
        if not self.ctl.disabled:
            self._refresh(pressed=down)

    def _hover(self, on: bool) -> None:
        self._hovered = on
        self._refresh()

    def _clicked(self) -> None:
        if self.ctl.disabled:
            return
        if self.on_click is not None:
            self.on_click()

    # --- API как у Qt-кнопки -------------------------------------------------

    @property
    def text(self) -> str:
        return self._label.value

    def set_text(self, text: str) -> None:
        self._label.value = text
        self._refresh()

    def set_checked(self, checked: bool) -> None:
        self.checked = checked
        self._refresh()

    def set_visible(self, visible: bool) -> None:
        self.ctl.visible = visible

    def set_enabled(self, enabled: bool) -> None:
        self.ctl.disabled = not enabled
        self._face.opacity = 1.0 if enabled else 0.5


def field(*, hint: str = "", value: str = "", password: bool = False,
          on_submit: Callable[[], None] | None = None, autofocus: bool = False,
          size: int = 18, multiline: bool = False, expand: bool | int | None = None,
          on_change=None) -> ft.TextField:
    """Поле ввода DS: 2px ink-рамка, квадратные углы, фокус — кобальтовая рамка
    (в Qt — кобальтовая смещённая тень; у TextField тени нет, рамка ближе всего)."""
    t = theme.tokens()
    return ft.TextField(
        value=value, hint_text=hint, password=password, autofocus=autofocus,
        multiline=multiline, min_lines=1, max_lines=6 if multiline else 1,
        shift_enter=multiline, expand=expand,
        text_size=size, text_style=ft.TextStyle(weight=ft.FontWeight.W_600), color=t["text"], bgcolor=t["field"], filled=True, fill_color=t["field"],
        border=ft.OutlineInputBorder(border_radius=0), border_width=2,
        border_color=t["line"], focused_border_color=t["accent"], focused_border_width=2,
        cursor_color=t["accent"], selection_color=t["accent"],
        hint_style=ft.TextStyle(color=t["text3"], size=size),
        content_padding=ft.Padding.symmetric(horizontal=14, vertical=12),
        on_submit=(lambda _e: on_submit()) if on_submit else None,
        on_change=on_change,
    )


def label(text: str) -> ft.Text:
    """Метка поля (FieldLabel): моно-капс, text2."""
    return ft.Text(text, style=theme.mono(bold=True))


def warn_box(text: str) -> ft.Container:
    """Плашка-предупреждение (WarnBox): иконка + пояснение на accentSoft."""
    t = theme.tokens()
    return ft.Container(
        bgcolor=t["accentSoft"], border=ft.Border.all(1, t["border2"]),
        padding=ft.Padding.symmetric(horizontal=16, vertical=12),
        content=ft.Row(
            [ft.Icon(ft.Icons.WARNING_AMBER_ROUNDED, color=t["warning"], size=22),
             ft.Text(text, color=t["text2"], size=17, weight=ft.FontWeight.W_600, expand=True)],
            spacing=12, vertical_alignment=ft.CrossAxisAlignment.START,
        ),
    )
