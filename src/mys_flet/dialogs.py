"""Модальные окна в стиле DS — перенос ``mys_ui.dialogs`` (common/central/phrase).

Во Flet модальные окна не блокируют вызов (нет ``exec()``), поэтому вместо
возвращаемого значения — колбэк результата. Сам текст, поля и кнопки те же.
"""

from __future__ import annotations

from collections.abc import Callable

import flet as ft

from mys_flet import theme
from mys_flet.widgets.brutal import BrutalButton, field, label, warn_box

DEFAULT_SERVER = "https://soufos.ru"


def _dialog(page: ft.Page, title: str, body: list[ft.Control], buttons: list[BrutalButton],
            *, width: int = 430) -> ft.AlertDialog:
    """Каркас: заголовочная полоса + тело + ряд кнопок; квадратные углы, 2px рамка."""
    t = theme.tokens()
    head = ft.Container(
        bgcolor=t["barBg"], padding=ft.Padding.symmetric(horizontal=20, vertical=12),
        border=ft.Border.only(bottom=ft.BorderSide(2, t["line"])),
        content=ft.Text(title.upper(), style=theme.mono(16, color=t["barFg"], bold=True,
                                                        caps_spacing=0.08)),
    )
    content = ft.Container(
        width=width, bgcolor=t["surface"],
        content=ft.Column(
            [head, ft.Container(
                padding=ft.Padding.all(20),
                content=ft.Column(
                    [*body, ft.Row([b.ctl for b in buttons], alignment=ft.MainAxisAlignment.END,
                                   spacing=8)],
                    spacing=8, tight=True,
                    horizontal_alignment=ft.CrossAxisAlignment.STRETCH),
            )],
            spacing=0, tight=True, horizontal_alignment=ft.CrossAxisAlignment.STRETCH),
    )
    return ft.AlertDialog(
        modal=True, content=content, bgcolor=t["surface"],
        content_padding=ft.Padding.all(0), inset_padding=ft.Padding.all(24),
        shape=ft.RoundedRectangleBorder(radius=0, side=ft.BorderSide(2, t["line"])),
        barrier_color=ft.Colors.with_opacity(0.55, t["ink"]),
    )


def _close(page: ft.Page) -> None:
    page.pop_dialog()


def confirm(page: ft.Page, title: str, text: str, on_result: Callable[[bool], None], *,
            ok_label: str = "Да", danger: bool = False) -> None:
    """Вопрос с «Отмена» / подтверждением (замена common.confirm)."""
    def done(ok: bool):
        _close(page)
        on_result(ok)
    dlg = _dialog(page, title, [ft.Text(text, color=theme.tokens()["text"], size=18, weight=ft.FontWeight.W_600),
                                ft.Container(height=4)],
                  [BrutalButton("Отмена", "minimal", on_click=lambda: done(False)),
                   BrutalButton(ok_label, "danger" if danger else "primary",
                                on_click=lambda: done(True))], width=420)
    page.show_dialog(dlg)


def warn(page: ft.Page, title: str, text: str) -> None:
    """Предупреждение с одной кнопкой «Понятно» (замена common.warn)."""
    dlg = _dialog(page, title, [ft.Text(text, color=theme.tokens()["text"], size=18, weight=ft.FontWeight.W_600),
                                ft.Container(height=4)],
                  [BrutalButton("Понятно", "primary", on_click=lambda: _close(page))], width=420)
    page.show_dialog(dlg)


def ask_text(page: ft.Page, title: str, label_text: str, on_result: Callable[[str], None], *,
             text: str = "", ok_label: str = "Создать", multiline: bool = False) -> None:
    """Ввод строки (замена common.ask_text / ask_multiline). Колбэк — только на ОК."""
    def ok():
        _close(page)
        on_result(fld.value or "")
    fld = field(value=text, autofocus=True, multiline=multiline,
                on_submit=None if multiline else ok, size=18 if multiline else 16)
    dlg = _dialog(page, title, [label(label_text), fld, ft.Container(height=4)],
                  [BrutalButton("Отмена", "minimal", on_click=lambda: _close(page)),
                   BrutalButton(ok_label, "primary", on_click=ok)], width=470)
    page.show_dialog(dlg)


def phrase_dialog(page: ft.Page, on_phrase: Callable[[str], None]) -> None:
    """Новый P2P-канал: общая секретная фраза (перенос PhraseDialog)."""
    t = theme.tokens()

    def ok():
        _close(page)
        phrase = (fld.value or "").strip()
        if phrase:
            on_phrase(phrase)
    fld = field(hint="например: северный ветер сорок один", autofocus=True, on_submit=ok)
    body = [
        label("ОБЩАЯ СЕКРЕТНАЯ ФРАЗА"), fld,
        ft.Text("Из фразы выводится ключ (PAKE/CPace) и room_id. "
                "Сервер не видит ни фразу, ни текст.", style=theme.mono(color=t["text2"])),
        ft.Container(height=4),
        warn_box("Передайте фразу собеседнику только по защищённому каналу. "
                 "Неверная фраза или MITM — соединение разрывается с предупреждением."),
        ft.Container(height=8),
    ]
    page.show_dialog(_dialog(page, "Новый P2P-канал", body,
                             [BrutalButton("Отмена", "minimal", on_click=lambda: _close(page)),
                              BrutalButton("Открыть канал", "primary", on_click=ok)], width=470))


def central_login_dialog(page: ft.Page,
                         on_values: Callable[[str, str, str, bool], None], *,
                         default_url: str = DEFAULT_SERVER) -> None:
    """Вход в «Центр» (перенос CentralLoginDialog): сервер, логин, пароль;
    колбэк ``(url, username, password, register)``."""
    server = field(value=default_url)
    username = field(hint="имя пользователя", autofocus=True)
    password = field(hint="••••••••", password=True)

    def done(register: bool):
        _close(page)
        on_values((server.value or "").strip(), (username.value or "").strip(),
                  password.value or "", register)
    password.on_submit = lambda _e: done(False)
    body = []
    for text, fld in (("СЕРВЕР", server), ("ЛОГИН", username), ("ПАРОЛЬ", password)):
        body += [label(text), fld, ft.Container(height=4)]
    btn_login = BrutalButton("Войти", "primary", on_click=lambda: done(False), expand=1)
    btn_register = BrutalButton("Регистрация", "default", on_click=lambda: done(True), expand=1)
    btn_cancel = BrutalButton("Отмена", "minimal", on_click=lambda: _close(page))
    page.show_dialog(_dialog(page, "Вход — Центр", body, [btn_login, btn_register, btn_cancel]))
