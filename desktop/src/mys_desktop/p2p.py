"""P2P: каналы по общей фразе. Переписка хранится только на этом компьютере."""

from __future__ import annotations

import asyncio
import mimetypes
import os
import threading
import time
from datetime import datetime

import flet as ft

from mys_crypto import phrase as phrases
from mys_decentralized import WeakPhrase, filetransfer
from mys_decentralized.errors import PAKEError, PeerUnavailable, RendezvousError, TransportError
from mys_desktop import prefs, theme
from mys_desktop.bridge import UiBridge
from mys_desktop.fmt import day_name, hm, size
from mys_desktop.message import Render
from mys_desktop.ui import block, button, c, edge, field, heading, icon, only, refresh, text

WAIT = 300  # сколько ждём собеседника, секунд
PATHS = {"direct": "напрямую", "mesh": "через узлы", "relay": "через сервер"}


def explain(e: Exception) -> str:
    if isinstance(e, PAKEError):
        return "Вход не прошёл проверку. Попробуйте ещё раз"
    if isinstance(e, (PeerUnavailable, TimeoutError)):
        return "Собеседник не вышел на связь"
    if isinstance(e, (RendezvousError, OSError)):
        return "Нет связи с сервером"
    if isinstance(e, TransportError):
        return "Связь оборвалась. Попробуйте ещё раз"
    return "Не получилось. Создайте канал заново с той же фразой"


class P2P:
    def __init__(self, ui, vault, on_back):
        self.ui, self.page, self.vault, self._back = ui, ui.page, vault, on_back
        self.app, self.focused, self.shown = self, True, False
        self.current: int | None = None
        self._route: dict[int, str] = {}  # у кого есть связь и какая
        self._until: dict[int, float] = {}
        self._error: dict[int, str] = {}
        self._fresh: set[int] = set()
        self._strangers: set[int] = set()  # фраза верна, но собеседника не узнали
        self._drafts: dict[int, str] = {}
        self._nodes: dict[tuple, ft.Control] = {}
        self._input: ft.TextField | None = None
        self._bridge = UiBridge(self.page)
        self._render = Render(self)
        self.ctl = ft.Container(expand=True, bgcolor=c("paper"))
        vault.add_p2p_observer(on_message=self._bridge.signal(self._arrived), on_state_change=self._bridge.signal(self._state), on_error=None)
        self.build()

    @property
    def width(self) -> float:
        return max(360, (self.page.width or 1180) - 310 - 48)

    async def launch(self, url: str) -> None:
        await self.ui.urls.launch_url(url)

    # Экран

    def build(self) -> None:
        """Собрать заново: при запуске и после смены темы."""
        self._nodes.clear()
        self._rows = ft.ListView(expand=True, spacing=0, padding=0)
        self._head = ft.Container(height=62, padding=ft.Padding.only(left=18, right=12), border=only(bottom=True), bgcolor=c("paper"))
        self._feed = ft.ListView(expand=True, reverse=True, spacing=0, padding=ft.Padding.only(left=24, right=24, top=8, bottom=16), build_controls_on_demand=False)
        self._input = field("Сообщение…", self._input.value if self._input else "", on_submit=self.ui.on(self._send), multiline=True, min_lines=1, max_lines=10, shift_enter=True, expand=True)
        self._foot = ft.Container(border=only(top=True), bgcolor=c("paper"), padding=ft.Padding.only(left=18, right=18, top=12, bottom=14))
        self._clock = text("", 26, c("blue"))
        self._pane = ft.Container(expand=True, bgcolor=c("sheet"), alignment=ft.Alignment.CENTER)
        bar = self.ui.bar("МЫС P2P", button("Назад", self.ui.on(self._back), "bar", ic="back", small=True))
        side = ft.Container(ft.Column([
            ft.Container(ft.Row([heading("Каналы")]), height=50, padding=ft.Padding.symmetric(horizontal=16), border=only(bottom=True)),
            self._rows,
            ft.Container(ft.Row([button("Новый канал", lambda _e: self._new(), "primary", ic="plus", expand=True)]),
                         padding=ft.Padding.only(left=12, right=12, top=12, bottom=14), bgcolor=c("paper-2"), border=only(top=True)),
        ], spacing=0), width=310, border=only(right=True), bgcolor=c("paper"))
        self.ctl.bgcolor = c("paper")
        self.ctl.content = ft.Column([bar, ft.Row([side, self._pane], spacing=0, expand=True, vertical_alignment=ft.CrossAxisAlignment.STRETCH)], spacing=0)
        self.draw()

    def draw(self) -> None:
        self._draw_list()
        self._draw_pane()

    def _draw_messages(self) -> None:
        """Только сообщения: если пересобрать и поле ввода, из него пропадёт курсор."""
        self._draw_list()
        if self.current is not None:
            self._draw_feed()
            refresh(self._feed)

    def _title(self, row: dict) -> str:
        return row["title"] or f"Канал {row['id']}"

    def _draw_list(self) -> None:
        rows = [self._row(r) for r in self.vault.list_conversations()]
        self._rows.controls = rows or [ft.Container(text("Каналов пока нет", 16, c("muted")), padding=16)]
        refresh(self._rows)

    def _row(self, r: dict) -> ft.Control:
        cid, on = r["id"], r["id"] == self.current
        soft = "#ccf3f3f1" if on else c("muted")
        note = "Не узнали собеседника" if cid in self._strangers else "На связи" if cid in self._route else "Ждём собеседника" if cid in self._until else "Не на связи"
        top = [text(self._title(r), 17, c("bar-ink") if on else None, one=True, expand=True)]
        if cid in self._route:
            top.append(ft.Container(width=8, height=8, bgcolor="#3ccf62" if on else c("green")))
        bottom = [text(note, 15, soft, one=True, expand=True)]
        if cid in self._fresh:
            bottom.append(ft.Container(text("новое", 13, "#ffffff", spacing=0.04), bgcolor=c("fill"), padding=ft.Padding.symmetric(horizontal=6)))
        line = ft.Container(ft.Column([ft.Row(top, height=24), ft.Row(bottom, height=21)], spacing=0, tight=True), bgcolor=c("active") if on else None,
                            padding=ft.Padding.only(left=16, right=14, top=8, bottom=8), border=only(width=1, color=c("hairline-2"), bottom=True),
                            on_click=lambda _e: self._open(cid))
        return ft.GestureDetector(line, on_secondary_tap_down=lambda e: self._menu(r, e.global_position))

    def _draw_pane(self) -> None:
        row = next((r for r in self.vault.list_conversations() if r["id"] == self.current), None)
        if row is None:
            self._pane.content = ft.Column([
                ft.Image(src=theme.LOGO, width=72, height=72), text("Выберите канал", 26, caps=True, spacing=0.02),
                text("Договоритесь с собеседником о фразе и оба введите её в «Новый канал».\nПереписка остаётся только на ваших компьютерах, сервер её не видит.",
                     color=c("muted"), text_align=ft.TextAlign.CENTER)],
                spacing=12, alignment=ft.MainAxisAlignment.CENTER, horizontal_alignment=ft.CrossAxisAlignment.CENTER)
            return refresh(self._pane)
        route = self._route.get(self.current)
        more = ft.GestureDetector(ft.Container(icon("more"), width=40, height=40, alignment=ft.Alignment.CENTER, tooltip="Ещё"),
                                  on_tap_down=lambda e: self._menu(row, ft.Offset(e.global_position.x - 220, 112)))
        self._head.content = ft.Row([text(self._title(row), 19, one=True, expand=True), text("На связи " + PATHS[route] if route else "", 15, c("green")), more], spacing=12)
        self._draw_foot()
        self._draw_feed()
        self._pane.content = ft.Column([self._head, self._feed, self._foot], spacing=0, horizontal_alignment=ft.CrossAxisAlignment.STRETCH)
        refresh(self._pane)

    def _draw_foot(self) -> None:
        cid = self.current
        row = self.vault.vault.conversations.get(cid)
        if cid in self._strangers:
            self._foot.content = ft.Column([
                text("Не узнали собеседника", 18, c("warn")),
                text("Он ввёл верную фразу, но раньше был другой телефон или компьютер. Если он сменил устройство или переустановил МЫС, продолжайте. Если нет, фразу мог узнать кто-то ещё.", 15, c("muted")),
                ft.Row([button("Отключиться", self.ui.on(self._refuse, cid), "plain"), button("Продолжить", self.ui.on(self._accept, cid), "primary")],
                       alignment=ft.MainAxisAlignment.END, spacing=12),
            ], spacing=8, tight=True)
        elif cid in self._route:
            self._foot.content = ft.Row([
                ft.Container(icon("clip", 80 / 3), width=46, height=46, bgcolor=c("sheet"), border=edge(), alignment=ft.Alignment.CENTER, tooltip="Прикрепить", on_click=self.ui.on(self._attach)),
                self._input,
                ft.Container(icon("send", 20, "#ffffff"), width=46, height=46, bgcolor=c("fill"), border=edge(), shadow=block(), margin=ft.Margin.only(right=4),
                             alignment=ft.Alignment.CENTER, tooltip="Отправить", on_click=self.ui.on(self._send)),
            ], spacing=10, vertical_alignment=ft.CrossAxisAlignment.END)
        elif cid in self._until:
            self._tick_text()
            self._foot.content = ft.Row([ft.Column([text("Ждём собеседника", 18), text("Он должен открыть этот канал у себя и тоже выйти на связь", 15, c("muted"))],
                                                   spacing=2, tight=True, expand=True), self._clock], spacing=16)
        elif row["p2p_version"] < 2:
            self._foot.content = ft.Row([ft.Column([text("Шифрование обновилось", 18),
                                                    text("Введите фразу ещё раз, и собеседник пусть сделает то же. Переписка останется", 15, c("muted"))], spacing=2, tight=True, expand=True),
                                         button("Ввести фразу", lambda _e: self._renew(cid), "primary")], spacing=16)
        else:
            self._foot.content = ft.Row([ft.Column([text(self._error.get(cid, "Собеседник не на связи"), 18, c("warn") if cid in self._error else None),
                                                    text("Нажмите одновременно с ним, ждать будем 5 минут", 15, c("muted"))], spacing=2, tight=True, expand=True),
                                         button("Выйти на связь", lambda _e: self._connect(cid), "primary")], spacing=16)

    def _draw_feed(self) -> None:
        out, day = [], None
        for m in self.vault.list_messages(self.current):
            at = datetime.fromtimestamp(m["sent_at"] or m["received_at"] or 0)
            if at.date() != day:
                day = at.date()
                out.append(ft.Container(text(day_name(at), 14, c("muted")), alignment=ft.Alignment.CENTER, padding=12))
            key = (m["id"], m["status"])
            if key not in self._nodes:
                self._nodes[key] = self._bubble(m, at)
            out.append(self._nodes[key])
        self._feed.controls = out[::-1]

    def _bubble(self, m: dict, at: datetime) -> ft.Control:
        own = m["direction"] == "out"
        if m["kind"] in ("file", "image"):
            body, name = m["body"] or b"", m["filename"] or "Файл"
            save = self.ui.on(self._save, name, body)
            if body and (m["mime_type"] or "") in ("image/png", "image/jpeg", "image/webp", "image/gif"):
                parts = [ft.Container(ft.Image(src=body, width=420, fit=ft.BoxFit.FIT_WIDTH), border=edge(1), on_click=save, tooltip="Сохранить")]
            else:
                parts = [ft.Container(ft.Row([icon("file", 24), ft.Column([text(name, 17, one=True, width=240), text(size(len(body)), 14, c("muted"))], spacing=0, tight=True)],
                                             spacing=12, tight=True), on_click=save, tooltip="Сохранить")]
        else:
            parts = self._render.body((m["body"] or b"").decode("utf-8", "replace"))
        # «local»: старые версии сохраняли сообщение без связи, собеседнику оно не уходило
        lost = own and m["status"] in ("local", "failed")
        parts.append(ft.Row([text("Не отправлено" if lost else "Отправляется…" if m["status"] == "pending" else hm(at), 14, c("warn" if lost else "muted"))], alignment=ft.MainAxisAlignment.END, tight=True))
        box = ft.Container(ft.Column(parts, spacing=4, tight=True, horizontal_alignment=ft.CrossAxisAlignment.END if own else ft.CrossAxisAlignment.START),
                           max_width=min(600, self.width * 0.74), bgcolor=c("mine") if own else c("paper"), border=edge(),
                           shadow=block(4, c("blue" if own else "ink")), padding=ft.Padding.symmetric(horizontal=14, vertical=9),
                           margin=ft.Margin.only(top=5, bottom=5, right=4))
        return ft.Row([box], alignment=ft.MainAxisAlignment.END if own else ft.MainAxisAlignment.START, wrap=True)

    # Каналы

    def _open(self, cid: int | None) -> None:
        if self.current is not None:
            self._drafts[self.current] = self._input.value or ""
        self.current = cid
        self._input.value = self._drafts.get(cid, "")
        self._fresh.discard(cid)
        self.draw()

    def _menu(self, r: dict, at) -> None:
        async def rename(name):
            self.vault.rename_conversation(r["id"], name)
            self.draw()

        async def delete():
            if await self.ui.confirm("Удалить канал?", hint="Переписка пропадёт с этого компьютера. У собеседника останется."):
                await asyncio.to_thread(self.vault.delete_conversation, r["id"])
                self._route.pop(r["id"], None)
                self._until.pop(r["id"], None)
                self._strangers.discard(r["id"])
                if self.current == r["id"]:
                    self.current = None
                self.draw()
        self.ui.menu(at.x, at.y, [
            ("edit", "Переименовать", lambda: self.ui.ask("Название канала", rename, value=r["title"] or "", hint="Видно только вам", limit=64)),
            ("trash", "Удалить", delete, "danger")])

    def _new(self) -> None:
        async def go():
            phrase = (f.value or "").strip()
            if not phrase:
                return
            try:
                cid = await asyncio.to_thread(self.vault.p2p_resolve_conversation, phrase)
            except WeakPhrase:
                note.value = f"Фраза короче {phrases.MIN_OWN} знаков, её легко подобрать. Добавьте слов"
                return refresh(note)
            close()
            self._open(cid)
            self._connect(cid)

        def invent(_e):
            f.value, note.value = phrases.generate(), ""
            refresh(f)
            refresh(note)
        f = field("Общая фраза", autofocus=True, on_submit=self.ui.on(go), multiline=True, min_lines=1, max_lines=4, shift_enter=True)
        note = text("", 15, c("warn"))
        close = self.ui.modal("Новый канал", [
            text("Собеседник вводит у себя такую же фразу. Надёжнее всего та, которую придумает приложение. Передайте её лично, а не в чате.", color=c("muted")),
            f, note, ft.Row([button("Придумать фразу", invent, "plain"), button("Выйти на связь", self.ui.on(go), "primary")], alignment=ft.MainAxisAlignment.END, spacing=12)])

    def _renew(self, cid: int) -> None:
        async def go():
            phrase = (f.value or "").strip()
            if not phrase:
                return
            if not await asyncio.to_thread(self.vault.p2p_renew, cid, phrase):
                note.value = "Это другая фраза. Введите ту же, что и раньше"
                return refresh(note)
            close()
            self._connect(cid)
        f = field("Фраза этого канала", autofocus=True, on_submit=self.ui.on(go), multiline=True, min_lines=1, max_lines=4, shift_enter=True)
        note = text("", 15, c("warn"))
        close = self.ui.modal("Шифрование обновилось", [
            text("Введите фразу ещё раз точно так же, как раньше, и собеседник пусть сделает то же. Переписка останется.", color=c("muted")),
            f, note, ft.Row([button("Выйти на связь", self.ui.on(go), "primary")], alignment=ft.MainAxisAlignment.END)])

    async def _accept(self, cid: int) -> None:
        await asyncio.to_thread(self.vault.p2p_accept_peer, cid)

    async def _refuse(self, cid: int) -> None:
        await asyncio.to_thread(self.vault.p2p_stop, cid)

    # Связь

    def _connect(self, cid: int) -> None:
        if cid in self._until or cid in self._route or cid in self._strangers:
            return
        self._error.pop(cid, None)
        self._until[cid] = time.monotonic() + WAIT

        def work():
            try:
                self.vault.p2p_reconnect(cid, timeout=WAIT)
                self._bridge.post(self._connected, cid, None)
            except Exception as e:
                self._bridge.post(self._connected, cid, e)
        # daemon: ожидание собеседника не должно мешать закрыть приложение
        threading.Thread(target=work, daemon=True).start()
        self.page.run_task(self._tick, cid)
        self.draw()

    def _connected(self, cid: int, error: Exception | None) -> None:
        self._until.pop(cid, None)
        if error:
            self._route.pop(cid, None)
            self._error[cid] = explain(error)
        self.draw()

    def _tick_text(self) -> None:
        left = max(0, round(self._until.get(self.current, 0) - time.monotonic()))
        self._clock.value = f"{left // 60}:{left % 60:02d}"

    async def _tick(self, cid: int) -> None:
        while cid in self._until:
            if cid == self.current:
                self._tick_text()
                refresh(self._clock)
            await asyncio.sleep(1)

    def _state(self, cid: int, state: str) -> None:
        self._strangers.discard(cid)
        if state == "stranger":
            self._strangers.add(cid)
        elif state == "disconnected":
            self._route.pop(cid, None)
        else:
            self._route[cid] = state if state in PATHS else self._route.get(cid, "relay")
        self.draw()

    async def _arrived_note(self, cid: int) -> None:
        row = next((r for r in self.vault.list_conversations() if r["id"] == cid), None)
        if row and prefs.notify():
            await self.ui.notify(-cid, self._title(row), "Новое сообщение")

    def _arrived(self, cid: int) -> None:
        if not (self.shown and self.focused):
            self.page.run_task(self._arrived_note, cid)
        if cid != self.current:
            self._fresh.add(cid)
        self._draw_messages()

    # Сообщения

    async def _send(self) -> None:
        value, cid = (self._input.value or "").strip(), self.current
        if not value or cid not in self._route:
            return
        self._input.value = ""
        refresh(self._input)
        try:
            await asyncio.to_thread(self.vault.send_message, cid, value)
        except Exception:
            self._input.value = value
            refresh(self._input)
            raise
        self._draw_messages()
        await self._input.focus()

    async def _attach(self) -> None:
        cid = self.current
        for f in await self.ui.files.pick_files(allow_multiple=True) or []:
            if os.path.getsize(f.path) > filetransfer.MAX_FILE_SIZE:
                self.ui.toast(f"{f.name}: в P2P можно отправить файл до 50 МБ")
                continue
            self.ui.toast("Отправляем файл…")
            with open(f.path, "rb") as fh:
                data = fh.read()
            await asyncio.to_thread(self.vault.send_file, cid, f.name, mimetypes.guess_type(f.name)[0] or "application/octet-stream", data)
            self.draw()

    async def _save(self, name: str, body: bytes) -> None:
        target = await self.ui.files.save_file(file_name=name)
        if target:
            with open(target, "wb") as fh:
                fh.write(body)
            self.ui.toast("Сохранено")

    def on_key(self, e: ft.KeyboardEvent) -> None:
        if e.key == "Escape" and not self.ui.close_menu() and not self.ui.dialogs:
            self._open(None) if self.current is not None else self.page.run_task(self._back)
