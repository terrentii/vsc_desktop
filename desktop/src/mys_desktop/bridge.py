"""Из фонового потока в интерфейс: службы P2P зовут колбэки из своих потоков."""

from __future__ import annotations

import logging
from collections.abc import Callable

import flet as ft

log = logging.getLogger(__name__)


class UiBridge:
    def __init__(self, page: ft.Page):
        self._page = page

    def post(self, fn: Callable[..., None], *args) -> None:
        page = self._page

        async def _run():
            try:
                fn(*args)
            except Exception:
                log.exception("ошибка UI-обработчика %s", getattr(fn, "__name__", fn))
            page.update()

        try:
            page.run_task(_run)
        except RuntimeError:
            pass  # страница уже закрыта — событие некуда доставлять

    def signal(self, fn: Callable[..., None]) -> Callable[..., None]:
        return lambda *args: self.post(fn, *args)
