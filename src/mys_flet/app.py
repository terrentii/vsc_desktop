"""Точка входа Flet-версии: окно, тема, маршрутизация вход ↔ главное
(перенос ``mys_ui.app``). Фабрики сервисов — те же, что в Qt-версии."""

from __future__ import annotations

import os
from urllib.parse import urlparse

import flet as ft

from mys_centralized import CentralizedService
from mys_decentralized import P2PService
from mys_ui.controller import AppController

from mys_flet import prefs, theme
from mys_flet.views.main import MainView
from mys_flet.views.unlock import UnlockView

# Rendezvous-эндпоинт P2P: один порт с веб-сервером, wss:// (см. CLAUDE.md).
_RENDEZVOUS_URL = os.environ.get("MYS_RENDEZVOUS_URL", "wss://soufos.ru/p2p")


def _central_factory(vault, *, on_message, on_state_change, on_error, on_room_event=None):
    return CentralizedService(vault, on_message=on_message, on_state_change=on_state_change,
                              on_error=on_error, on_room_event=on_room_event)


def _direct_factory():
    """Фабрика прямого канала WebRTC; None — aiortc не установлен (только relay)."""
    try:
        from mys_decentralized.webrtc import WebRtcLink
    except ImportError:
        return None
    host = urlparse(_RENDEZVOUS_URL).hostname or ""
    ice = [] if host in ("127.0.0.1", "localhost") else [f"stun:{host}:3478"]
    return lambda: WebRtcLink(ice)


def _mesh_factory(vault):
    """Mesh-узел + связь с публичными узлами; None — mesh выключен в настройках."""
    from mys_mesh import prefs as mesh_prefs
    from mys_mesh.internet import MeshInternet
    from mys_mesh.node import MeshConfig, MeshNode

    p = mesh_prefs.load(vault)
    if not p.enabled:
        return None
    bootstrap = [_RENDEZVOUS_URL.rsplit("/", 1)[0] + "/mesh", *p.nodes]

    def make():
        node = MeshNode(MeshConfig(relay=p.relay))
        node.learn_urls(p.peers)
        node.on_peers = lambda _fresh: mesh_prefs.save_peers(vault, node.known_urls)
        return node, MeshInternet(node, lambda: bootstrap)

    return make


def _p2p_factory(vault, *, on_message, on_state_change, on_error):
    return P2PService(vault, _RENDEZVOUS_URL, direct_factory=_direct_factory(),
                      mesh_factory=_mesh_factory(vault), on_message=on_message,
                      on_state_change=on_state_change, on_error=on_error)


class AppShell:
    """Окно приложения: переключение вход ↔ главное."""

    def __init__(self, page: ft.Page, controller: AppController):
        self.page = page
        self._c = controller
        self.view = None
        self._show_unlock()

    def _swap(self, view) -> None:
        self.view = view
        view.ctl.opacity = 0
        view.ctl.animate_opacity = ft.Animation(260, ft.AnimationCurve.EASE_OUT)
        self.page.controls = [view.ctl]
        self.page.update()
        if hasattr(view, "mount"):
            view.mount()
        view.ctl.opacity = 1  # вход ↔ главное окно — мягкое проявление
        self.page.update()

    def _show_unlock(self) -> None:
        self.page.on_keyboard_event = None
        self._swap(UnlockView(self._c, on_unlocked=self._show_main))

    def _show_main(self) -> None:
        self._swap(MainView(self.page, self._c, on_lock=self._on_lock))

    def _on_lock(self) -> None:
        self._c.lock()
        self._show_unlock()


def build(page: ft.Page, controller: AppController | None = None) -> AppShell:
    """Собрать приложение на странице (отдельно от main — для тестов)."""
    theme.set_mode(prefs.load_theme())  # тема сохраняется между запусками
    page.title = "МЫС Desktop"
    theme.apply(page)
    page.window.width, page.window.height = 1180, 760
    page.window.min_width, page.window.min_height = 900, 560
    page.window.icon = theme.LOGO
    controller = controller or AppController(central_factory=_central_factory,
                                             p2p_factory=_p2p_factory)

    def on_close(_e):
        controller.lock()  # остановить фоновые сервисы и закрыть vault
    page.on_close = on_close
    return AppShell(page, controller)


def main() -> None:
    ft.run(build, assets_dir=theme.ASSETS_DIR)
