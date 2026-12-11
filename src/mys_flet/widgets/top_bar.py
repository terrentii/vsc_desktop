"""Панель инструментов: переключатель режима, чип статуса, вход/настройки/блок
(перенос ``mys_ui.widgets.top_bar``)."""

from __future__ import annotations

import flet as ft

from mys_ui.controller import CENTRALIZED, DECENTRALIZED

from mys_flet import theme
from mys_flet.widgets.brutal import BrutalButton


class TopBar:
    def __init__(self, *, on_mode, on_settings, on_lock, on_login):
        t = theme.tokens()
        self._on_mode = on_mode
        self.btn_central = BrutalButton("Центр", small=True, checkable=True,
                                        on_click=lambda: self._select(CENTRALIZED))
        self.btn_p2p = BrutalButton("P2P", small=True, checkable=True,
                                    on_click=lambda: self._select(DECENTRALIZED))
        self.btn_p2p.set_checked(True)
        self.chip = ft.Container(
            visible=False, bgcolor=t["surface"], border=ft.Border.all(1, t["border2"]),
            padding=ft.Padding.symmetric(horizontal=12, vertical=6),
            content=ft.Text("", style=theme.mono(13, color=t["text"], bold=True), no_wrap=True),
        )
        self.btn_login = BrutalButton("Войти в Центр", "primary", small=True, on_click=on_login)
        self.btn_login.set_visible(False)
        self.btn_settings = BrutalButton("Настройки", "minimal", small=True, on_click=on_settings)
        self.btn_lock = BrutalButton("Блокировка", "minimal", small=True, danger=True,
                                     on_click=on_lock)
        self.ctl = ft.Container(
            bgcolor=t["surface2"], border=ft.Border.only(bottom=ft.BorderSide(2, t["line"])),
            padding=ft.Padding.symmetric(horizontal=16, vertical=8),
            content=ft.Row(
                [self.btn_central.ctl, self.btn_p2p.ctl, ft.Container(expand=True), self.chip,
                 self.btn_login.ctl, self.btn_settings.ctl, self.btn_lock.ctl],
                spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER),
        )

    def _select(self, mode: str) -> None:
        self.set_mode(mode)
        self._on_mode(mode)

    def set_mode(self, mode: str) -> None:
        """Отразить режим без колбэка (восстановление сохранённого при старте)."""
        self.btn_p2p.set_checked(mode == DECENTRALIZED)
        self.btn_central.set_checked(mode == CENTRALIZED)

    def update_status(self, mode: str, *, account: str | None) -> None:
        """P2P-чип «анонимно», аккаунт-чип или кнопка «Войти»."""
        self.set_mode(mode)
        text: ft.Text = self.chip.content
        if mode == DECENTRALIZED:
            text.value = "● АНОНИМНО"
            self.chip.visible = True
            self.btn_login.set_visible(False)
        elif account:
            text.value = f"{account} · soufos.ru"
            self.chip.visible = True
            self.btn_login.set_visible(False)
        else:
            self.chip.visible = False
            self.btn_login.set_visible(True)
