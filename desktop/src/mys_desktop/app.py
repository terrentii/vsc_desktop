"""Запуск: хранилище, вход, переход между «Центром» и P2P."""

from __future__ import annotations

import asyncio
import json
import os
from urllib.parse import urlparse

import flet as ft

from mys_centralized import account
from mys_centralized.models import Session
from mys_decentralized import P2PService
from mys_storage import VaultLocked, WrongPassword

from mys_desktop import keystore, prefs, theme
from mys_desktop.api import SERVER, Api, ApiError
from mys_desktop.center import Center
from mys_desktop.controller import AppController
from mys_desktop.p2p import P2P
from mys_desktop.panels import LoginView, _actions, _labelled
from mys_desktop.ui import Ui, button, c, field, text
from mys_desktop.unlock import UnlockView

RENDEZVOUS = os.environ.get("MYS_RENDEZVOUS_URL", "ws" + SERVER.removeprefix("http") + "/p2p")


def _direct_factory():
    """Прямой канал WebRTC; None — aiortc не установлен, тогда связь идёт через сервер."""
    try:
        from mys_decentralized.webrtc import WebRtcLink
    except ImportError:
        return None
    host = urlparse(RENDEZVOUS).hostname or ""
    ice = [] if host in ("127.0.0.1", "localhost") else [f"stun:{host}:3478"]
    return lambda: WebRtcLink(ice)


def _mesh_factory(vault):
    from mys_mesh import prefs as mesh_prefs
    from mys_mesh.internet import MeshInternet
    from mys_mesh.node import MeshConfig, MeshNode

    p = mesh_prefs.load(vault)
    if not p.enabled:
        return None
    bootstrap = [RENDEZVOUS.rsplit("/", 1)[0] + "/mesh", *p.nodes]

    def make():
        node = MeshNode(MeshConfig(relay=p.relay))
        node.learn_urls(p.peers)
        node.on_peers = lambda _fresh: mesh_prefs.save_peers(vault, node.known_urls)
        return node, MeshInternet(node, lambda: bootstrap)

    return make


def _p2p_factory(vault, *, on_message, on_state_change, on_error):
    return P2PService(vault, RENDEZVOUS, direct_factory=_direct_factory(), mesh_factory=_mesh_factory(vault),
                      on_message=on_message, on_state_change=on_state_change, on_error=on_error)


OPENS = "central.opens"  # сколько раз открывали каждый чат


class App:
    def __init__(self, page: ft.Page, controller: AppController | None = None):
        self.page, self.ui = page, Ui(page)
        self.vault = controller or AppController(p2p_factory=_p2p_factory)
        self.path = self.vault.path
        self.center: Center | None = None
        self.p2p: P2P | None = None
        page.on_close = self._closed
        # Иначе Flet из-за любой ошибки в обработчике закрывает весь экран красной табличкой
        page.session.error = lambda _m: self.ui.toast("Не получилось. Попробуйте ещё раз")
        page.window.on_event = self._window
        # Без системной рамки GNOME не даёт тянуть окно за края
        self._edges = _edges(page) if page.platform == ft.PagePlatform.LINUX and not page.web else []
        page.controls = [ft.Stack([self.ui.frame, *self._edges], expand=True)]

    async def _show(self, ctl: ft.Control, on_key=None, bar: bool = False, shift: float = 0) -> None:
        def swap():
            self.ui.screen.content = ft.Column([self.ui.bar("МЫС"), ctl], spacing=0) if bar else ctl
        self.page.on_keyboard_event = on_key
        await self.ui.change(swap, shift)

    # Хранилище

    async def start(self) -> None:
        key = await asyncio.to_thread(keystore.load, self.path)
        if not self.vault.vault_exists():
            key = keystore.new_key()
            if await asyncio.to_thread(keystore.save, self.path, key):
                await asyncio.to_thread(self.vault.create_vault, key.encode())
                return await self.opened()
        elif key:
            try:
                await asyncio.to_thread(self.vault.unlock, key.encode())
                return await self.opened()
            except (WrongPassword, VaultLocked):
                pass  # хранилище заменили или вернули из копии — спросим пароль
        await self._show(UnlockView(self.ui, self.vault, self._unlocked).ctl, bar=True)

    async def _unlocked(self, password: str, remember: bool) -> None:
        if remember and not await asyncio.to_thread(keystore.save, self.path, password):
            self.ui.toast("Системное хранилище паролей недоступно, пароль придётся вводить")
        await self.opened()

    def vault_panel(self) -> ft.Control:
        asks = keystore.load(self.path) is None
        return ft.Row([button("Открывать без мастер-пароля" if asks else "Спрашивать пароль при запуске",
                              lambda _e: self._drop_master() if asks else self._set_master(), expand=True)])

    def _set_master(self) -> None:
        first, again = field(password=True, can_reveal_password=True, autofocus=True), field(password=True, can_reveal_password=True)

        async def go():
            if len(first.value or "") < 4:
                return self.ui.toast("Нужно хотя бы 4 символа")
            if first.value != again.value:
                return self.ui.toast("Пароли не совпадают")
            old = await asyncio.to_thread(keystore.load, self.path)
            await asyncio.to_thread(self.vault.change_password, (old or "").encode(), first.value.encode())
            await asyncio.to_thread(keystore.forget, self.path)
            self._done("Пароль будет спрашиваться при запуске")
        again.on_submit = self.ui.on(go)
        self.ui.modal("Мастер-пароль", [
            text("Приложение будет спрашивать его при каждом запуске. Если забудете, переписка P2P на этом компьютере пропадёт.", color=c("muted")),
            _labelled("Пароль", first), _labelled("Ещё раз", again), _actions(button("Включить", self.ui.on(go), "primary"))])

    def _drop_master(self) -> None:
        async def go(password):
            key = keystore.new_key()
            if not await asyncio.to_thread(keystore.save, self.path, key):
                return self.ui.toast("Системное хранилище паролей недоступно")
            try:
                await asyncio.to_thread(self.vault.change_password, password.encode(), key.encode())
            except WrongPassword:
                await asyncio.to_thread(keystore.forget, self.path)
                return self.ui.toast("Пароль не подошёл")
            self._done("Приложение будет открываться сразу")
        f = field(password=True, can_reveal_password=True, autofocus=True)

        async def run():
            await go(f.value or "")
        f.on_submit = self.ui.on(run)
        self.ui.modal("Открывать без пароля", [_labelled("Мастер-пароль", f), _actions(button("Готово", self.ui.on(run), "primary"))])

    def _done(self, note: str) -> None:
        for d in list(self.ui.dialogs):
            self.ui.hide(d)
        self.ui.toast(note)

    # Вход

    async def opened(self) -> None:
        s = account.load_session(self.vault.vault)
        if s and s.server_url.rstrip("/") == SERVER:
            await self._enter(s.token)
        else:
            await self._login()

    async def _login(self) -> None:
        await self._show(LoginView(self.ui, Api(), self._signed, self.open_p2p).ctl, bar=True)

    async def _signed(self, out: dict) -> None:
        account.save_session(self.vault.vault, Session(SERVER, out["user"]["username"], out["user"]["id"], out["token"]))
        await self._enter(out["token"])

    async def _enter(self, token: str) -> None:
        self.center = Center(self.ui, Api(token=token), on_logout=self._logout, open_p2p=self.open_p2p, vault_panel=self.vault_panel,
                             opens={int(k): n for k, n in json.loads(self.vault.vault.settings.get(OPENS) or b"{}").items()},
                             save_opens=lambda opens: self.vault.vault.settings.set(OPENS, json.dumps(opens).encode()))
        await self._show(self.center.ctl, self.center.on_key)
        await self._connect()

    async def _connect(self) -> None:
        center = self.center
        while center is self.center:
            try:
                return await center.start()
            except ApiError as e:
                if e.status == 401:
                    self.ui.toast("Вы вышли из аккаунта")
                    return await self._logout(expired=True)
                await asyncio.sleep(4)  # сервера пока нет: строка состояния говорит «Подключение…»

    async def _logout(self, expired: bool = False) -> None:
        center, self.center = self.center, None
        if center:
            if not expired:
                await self.ui.run(center.api, "POST", "/auth/logout")
            account.clear_session(self.vault.vault)
            self.vault.vault.settings.delete(OPENS)
            center.chat.clean_temp()
            await self._login()
            self.page.run_task(center.stop)  # не ждём: выход мог вызвать сам цикл событий, а он тут и останавливается

    # P2P

    async def open_p2p(self) -> None:
        if self.p2p is None:
            self.p2p = P2P(self.ui, self.vault, self.close_p2p)
        else:
            self.p2p.build()  # тему могли сменить
        self.p2p.shown = True
        await self._show(self.p2p.ctl, self.p2p.on_key, shift=-0.06)

    async def close_p2p(self) -> None:
        self.p2p.shown = False
        if self.center:
            await self._show(self.center.ctl, self.center.on_key, shift=0.06)
        else:
            await self._login()

    # Окно

    def _window(self, e: ft.WindowEvent) -> None:
        if e.type in (ft.WindowEventType.MAXIMIZE, ft.WindowEventType.UNMAXIMIZE):
            self.page.window.maximized = e.type == ft.WindowEventType.MAXIMIZE
            self.ui.draw_size()
            for x in self._edges:
                x.visible = not self.page.window.maximized
            self.page.update()
        if e.type not in (ft.WindowEventType.FOCUS, ft.WindowEventType.BLUR):
            return
        focused = e.type == ft.WindowEventType.FOCUS
        if self.p2p:
            self.p2p.focused = focused
        if self.center:
            self.center.focused = focused
            self.center.chat.focus_changed()

    def _closed(self, _e) -> None:
        if self.center:
            self.center.chat.player.stop()
            self.center.chat.clean_temp()
        self.vault.lock()


def _edges(page: ft.Page) -> list[ft.Control]:
    """Невидимые полоски по краям окна, за которые меняют его размер."""
    n, far, edge, cur = 5, 14, ft.WindowResizeEdge, ft.MouseCursor
    spots = [
        (edge.TOP, cur.RESIZE_UP_DOWN, {"left": far, "right": far, "top": 0, "height": n}), (edge.BOTTOM, cur.RESIZE_UP_DOWN, {"left": far, "right": far, "bottom": 0, "height": n}),
        (edge.LEFT, cur.RESIZE_LEFT_RIGHT, {"top": far, "bottom": far, "left": 0, "width": n}), (edge.RIGHT, cur.RESIZE_LEFT_RIGHT, {"top": far, "bottom": far, "right": 0, "width": n}),
        (edge.TOP_LEFT, cur.RESIZE_UP_LEFT_DOWN_RIGHT, {"left": 0, "top": 0, "width": n * 2, "height": n * 2}),
        (edge.TOP_RIGHT, cur.RESIZE_UP_RIGHT_DOWN_LEFT, {"right": 0, "top": 0, "width": n * 2, "height": n}),
        (edge.BOTTOM_LEFT, cur.RESIZE_UP_RIGHT_DOWN_LEFT, {"left": 0, "bottom": 0, "width": n * 2, "height": n * 2}),
        (edge.BOTTOM_RIGHT, cur.RESIZE_UP_LEFT_DOWN_RIGHT, {"right": 0, "bottom": 0, "width": n * 2, "height": n * 2})]

    def strip(side, cursor, place):
        async def pull(_e):
            await page.window.start_resizing(side)
        return ft.GestureDetector(ft.Container(), mouse_cursor=cursor, on_pan_down=pull, **place)
    return [strip(*s) for s in spots]


async def build(page: ft.Page, controller: AppController | None = None) -> App:
    theme.set_mode(prefs.load_theme())
    theme.apply(page)
    page.title = "МЫС"
    if not page.web:
        await page.window.wait_until_ready_to_show()  # раньше размер окна не применяется
    page.window.title_bar_hidden = page.window.title_bar_buttons_hidden = True
    if page.platform == ft.PagePlatform.LINUX:
        page.window.frameless = True  # иначе GNOME рисует вокруг свою тень и рамку с прямыми углами
    page.update()
    await asyncio.sleep(0.1)  # размер задаём, когда рамки уже нет, иначе её высота к нему прибавится
    page.window.width, page.window.height = 1180, 760
    page.window.min_width, page.window.min_height = 900, 560
    page.window.icon = theme.ICON
    app = App(page, controller)
    await app.start()
    return app


def main() -> None:
    ft.run(build, assets_dir=theme.ASSETS_DIR)
