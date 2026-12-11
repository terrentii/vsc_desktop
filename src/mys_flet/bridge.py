"""Мост «фоновый поток → UI» — замена Qt-сигналов с QueuedConnection.

Колбэки сервисов (``mys_centralized``/``mys_decentralized``) приходят из их
фоновых потоков. В Qt их маршалили в UI-поток через ``Signal.emit``; во Flet то
же делает ``page.run_task``: обработчик выполняется на event loop страницы, после
чего страница обновляется одним патчем.
"""

from __future__ import annotations

import logging
from collections.abc import Callable

import flet as ft

log = logging.getLogger(__name__)


class UiBridge:
    def __init__(self, page: ft.Page):
        self._page = page

    def post(self, fn: Callable[..., None], *args) -> None:
        """Вызвать ``fn(*args)`` в UI-контексте страницы (из любого потока)."""
        page = self._page

        async def _run():
            try:
                fn(*args)
            except Exception:  # как в Qt: ошибка слота не роняет приложение
                log.exception("ошибка UI-обработчика %s", getattr(fn, "__name__", fn))
            page.update()

        try:
            page.run_task(_run)
        except RuntimeError:
            pass  # страница уже закрыта — событие некуда доставлять

    def signal(self, fn: Callable[..., None]) -> Callable[..., None]:
        """Обёртка-«сигнал»: вызов из любого потока → ``fn`` в UI-контексте."""
        return lambda *args: self.post(fn, *args)
