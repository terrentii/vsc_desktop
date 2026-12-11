"""Оверлей P2P «собеседник офлайн» / ожидание подключения с обратным отсчётом
(перенос ``mys_ui.widgets.p2p_banner``)."""

from __future__ import annotations

import asyncio

import flet as ft

from mys_flet import theme
from mys_flet.widgets.brutal import BrutalButton


class P2POfflineBanner:
    def __init__(self, *, on_reconnect, on_read_history):
        t = theme.tokens()
        self._remaining = 0
        self._task = None
        self._title = ft.Text("", style=theme.mono(22, color=t["text"], bold=True, caps_spacing=0.08),
                              text_align=ft.TextAlign.CENTER)
        self._subtitle = ft.Text("", size=19, weight=ft.FontWeight.W_600, color=t["text2"], text_align=ft.TextAlign.CENTER)
        self._note = ft.Text("", style=theme.mono(color=t["warn"], bold=True), visible=False,
                             text_align=ft.TextAlign.CENTER)
        self._countdown = ft.Text("", style=theme.mono(64, color=t["accent"], bold=True),
                                  visible=False)
        self._btn = BrutalButton("ВЫЙТИ НА СВЯЗЬ", "danger", on_click=on_reconnect)
        link = ft.Text(spans=[
            ft.TextSpan("прочитать переписку", theme.mono(17, color=t["accent"], bold=True),
                        on_click=lambda _e: on_read_history()),
        ])
        self.ctl = ft.Container(
            expand=True, bgcolor=t["bg"], alignment=ft.Alignment.CENTER,
            padding=ft.Padding.all(32),
            content=ft.Column(
                [self._title, self._subtitle, self._note, self._countdown, self._btn.ctl, link],
                spacing=18, tight=True, width=560,
                horizontal_alignment=ft.CrossAxisAlignment.CENTER),
        )
        self.set_idle()

    def set_idle(self, *, note: str = "") -> None:
        """Показать кнопку «Выйти на связь» (таймер, если шёл, — остановить)."""
        self.stop()
        self._title.value = "СОБЕСЕДНИК ОФЛАЙН"
        self._subtitle.value = ("Нажмите кнопку. Если в ближайшие 5 минут собеседник "
                                "сделает то же самое — разговор возобновится.")
        self._note.value = note
        self._note.visible = bool(note)
        self._countdown.visible = False
        self._btn.set_visible(True)

    def start_countdown(self, seconds: int, *, title: str = "ОЖИДАЕМ СОБЕСЕДНИКА…") -> None:
        """Обратный отсчёт вместо кнопки (идёт попытка подключения)."""
        self._title.value = title
        self._subtitle.value = ("Держим канал открытым — собеседник может подключиться "
                                "в любой момент до конца отсчёта.")
        self._note.visible = False
        self._btn.set_visible(False)
        self._remaining = max(0, int(seconds))
        self._countdown.visible = True
        self._render()
        if self._task is None and theme.mounted(self.ctl):
            self._task = self.ctl.page.run_task(self._tick_loop)

    def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            self._task = None

    async def _tick_loop(self) -> None:
        while self._remaining > 0:
            await asyncio.sleep(1)
            self._remaining -= 1
            self._render()
            if theme.mounted(self._countdown):
                self._countdown.update()
        self._task = None

    def _render(self) -> None:
        m, s = divmod(max(0, self._remaining), 60)
        self._countdown.value = f"{m:01d}:{s:02d}"
