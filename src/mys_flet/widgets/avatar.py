"""Аватарка беседы «Центра»: картинка с сервера или буквенный квадрат
(перенос ``mys_ui.widgets.avatar``)."""

from __future__ import annotations

import base64

import flet as ft

from mys_flet import theme


def avatar(data: bytes | None, title: str, size: int) -> ft.Control:
    t = theme.tokens()
    if data:
        return ft.Container(
            width=size, height=size, border=ft.Border.all(2, t["line"]),
            content=ft.Image(src=base64.b64encode(data).decode("ascii"),
                             width=size, height=size, fit=ft.BoxFit.COVER),
        )
    letter = (title.strip()[:1] or "#").upper()
    return ft.Container(
        width=size, height=size, bgcolor=t["surface"], alignment=ft.Alignment.CENTER,
        border=ft.Border.all(2, t["line"]),
        content=ft.Text(letter, color=t["text"], size=max(10, size // 2), weight=ft.FontWeight.W_700),
    )
