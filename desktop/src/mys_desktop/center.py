"""«Центр»: кто вошёл, комнаты, события сервера, рамка окна и список чатов."""

from __future__ import annotations

import asyncio
import contextlib
import re
from collections import OrderedDict
from collections.abc import Callable

import flet as ft

from mys_desktop import panels, prefs, theme
from mys_desktop.api import SERVER, Api, ApiError
from mys_desktop.chat import Chat
from mys_desktop.fmt import short_time, snippet, when
from mys_desktop.recent import KEEP, Recent
from mys_desktop.ui import Ui, button, c, edge, field, heading, icon, icon_button, only, refresh, text

ABOUT = "https://about.soufos.ru"
CACHE = 96 * 2 ** 20  # картинки держим только в памяти: на диск переписка без шифрования не попадает


async def load(api: Api) -> tuple[dict, list[dict]]:
    who, rooms = await asyncio.gather(api("GET", "/me"), api("GET", "/rooms"))
    return who, rooms["rooms"]


class Center:
    """Состояние, общее для списка, чата и окон."""

    def __init__(self, ui: Ui, api: Api, first: asyncio.Task | None = None, *, on_logout: Callable, open_p2p: Callable, vault_panel: Callable, opens: dict[int, int], save_opens: Callable):
        self.ui, self.api, self.page = ui, api, ui.page
        self.on_logout, self.open_p2p, self.vault_panel = on_logout, open_p2p, vault_panel
        self.me, self.name, self.avatar = "", None, 0
        self.rooms: dict[int, dict] = {}
        self.current: int | None = None
        self.drafts: dict[int, str] = {}
        self.recent, self._save_opens = Recent(opens), save_opens
        self.focused = True
        self._typing: dict[int, asyncio.TimerHandle] = {}
        self._cache: OrderedDict[str, bytes] = OrderedDict()
        self._loading: dict[str, asyncio.Task] = {}
        self._gate = asyncio.Semaphore(6)
        self._online = False
        self._tasks: set[asyncio.Task] = set()
        self._scope: int | None = None
        self._found: list[dict] | None = None
        self._archive_open = False
        self._next = None
        self._query = 0
        self.ctl = ft.Container(expand=True)
        self.chat = Chat(self)
        if first and first.done() and not first.exception():
            self._greet(*first.result())
        self._first = first
        self._build()

    # Запуск

    def _greet(self, who: dict, rooms: list[dict]) -> None:
        self.me, self.name, self.avatar = who["login"], who["name"], who["avatar_rev"]
        self.rooms = {r["id"]: r for r in rooms}

    async def start(self) -> None:
        first, self._first = self._first, None
        if not self.me:
            self._greet(*await (first or load(self.api)))
            self.draw_list()
            self.draw_badge()
        if self.current is None:
            self.chat.rebuild()
        self.spawn(self._listen())
        self.spawn(self._warm())

    def spawn(self, coro) -> asyncio.Task:
        t = asyncio.ensure_future(coro)
        self._tasks.add(t)
        t.add_done_callback(self._tasks.discard)
        return t

    async def stop(self) -> None:
        for t in [*self._tasks, *self._loading.values()]:
            t.cancel()
        self.chat.composer.stop_audio()
        await self.api.close()

    async def load_rooms(self) -> None:
        rooms = (await self.api("GET", "/rooms"))["rooms"]
        self.rooms = {r["id"]: r for r in rooms}
        if self.current is not None and self.current not in self.rooms:
            self.chat.close()
        self.draw_list()

    async def _warm(self) -> None:
        """Заранее взять последние сообщения популярных чатов."""
        async def one(room_id: int):
            with contextlib.suppress(ApiError):  # не вышло — чат просто откроется чуть медленнее
                async with self._gate:
                    page = await self.api("GET", f"/rooms/{room_id}/messages", params={"latest": 1, "limit": KEEP})
                self.remember(room_id, page["messages"])
        await asyncio.gather(*map(one, self.recent.top(self._ids())))

    def _ids(self) -> list[int]:
        return [r["id"] for r in self.sorted()]

    def remember(self, room_id: int, msgs: list[dict]) -> None:
        self.recent.put(room_id, msgs, self._ids())

    def opened(self, room_id: int) -> None:
        self.recent.opens[room_id] = self.recent.opens.get(room_id, 0) + 1
        self._save_opens(self.recent.opens)

    # Комнаты

    @property
    def room(self) -> dict | None:
        return self.rooms.get(self.current)

    @staticmethod
    def title(r: dict) -> str:
        return "Избранное" if r["is_direct"] else r["title"] or r["name"] or r["peer"] or f"Комната {r['code']}"

    @staticmethod
    def name_of(login: str, r: dict | None) -> str:
        return (r or {}).get("names", {}).get(login) or login

    def invited(self, r: dict) -> bool:
        return r["pending_invite"] and r["dialog_proposed_by"] != self.me

    def archived(self, r: dict) -> bool:
        """Лежит в архиве: в списке под отдельной строкой, без уведомлений. Приглашения видны всегда."""
        return bool(r.get("archived")) and not self.invited(r)

    @staticmethod
    def can_pin(r: dict) -> bool:
        return r["is_dialog"] or r["role"] == "godfather"

    def sorted(self) -> list[dict]:
        rooms = sorted(self.rooms.values(), key=lambda r: r["updated_at"], reverse=True)
        return sorted(rooms, key=lambda r: (not self.invited(r), self.archived(r), not r["pinned"]))

    def put(self, view: dict) -> None:
        self.rooms[view["id"]] = self.rooms.get(view["id"], {}) | view
        self.draw_list()
        if view["id"] == self.current:
            self.chat.draw_header()

    async def enter(self, view: dict) -> None:
        self.put(view)
        await self.chat.open(view["id"])

    def gone(self, room_id: int) -> None:
        self.rooms.pop(room_id, None)
        self.recent.forget(room_id)
        self.drafts.pop(room_id, None)
        if self.current == room_id:
            self.chat.close()
        self.draw_list()

    # Картинки

    async def fetch(self, path: str) -> bytes:
        """Файл с сервера из памяти или по сети; одновременные запросы одного файла сливаются."""
        if path in self._cache:
            self._cache.move_to_end(path)
            return self._cache[path]
        if path not in self._loading:
            async def load():
                try:
                    async with self._gate:
                        data = await self.api.get_bytes(path)
                    self._cache[path] = data
                    while sum(map(len, self._cache.values())) > CACHE and len(self._cache) > 1:
                        self._cache.popitem(last=False)
                    return data
                finally:
                    self._loading.pop(path, None)
            self._loading[path] = asyncio.ensure_future(load())
        return await asyncio.shield(self._loading[path])

    def fill(self, box: ft.Container, path: str, make: Callable[[bytes], ft.Control], failed: Callable[[], ft.Control] | None = None) -> None:
        """Поставить в box картинку: сразу, если она уже есть, иначе когда загрузится."""
        if path in self._cache:
            box.content = make(self._cache[path])
            return

        async def go():
            try:
                box.content = make(await self.fetch(path))
            except ApiError as e:
                if not failed or e.code == "offline":
                    return
                box.content = failed()
            refresh(box)
        self.spawn(go())

    def _av(self, letter: str, path: str | None, size: int) -> ft.Container:
        box = ft.Container(text((letter or "?")[0].upper(), size * 0.47, spacing=0), width=size, height=size, bgcolor=c("paper"),
                           border=edge(1 if size < 30 else 1.5), alignment=ft.Alignment.CENTER, clip_behavior=ft.ClipBehavior.HARD_EDGE)
        if path:
            self.fill(box, path, lambda b: ft.Image(src=b, width=size, height=size, fit=ft.BoxFit.COVER, gapless_playback=True))
        return box

    def room_avatar(self, r: dict, size: int = 38) -> ft.Container:
        return self._av(self.title(r), r["avatar_rev"] and f"/rooms/{r['id']}/avatar?rev={r['avatar_rev']}", size)

    def face(self, login: str, rev: int | None, size: int = 38, name: str | None = None) -> ft.Container:
        return self._av(name or login, rev and f"/users/{login}/avatar?rev={rev}", size)

    # Рамка окна

    def _build(self) -> None:
        self._badge = ft.Container()
        self._status = ft.Row(spacing=9, tight=True)
        self._rows = ft.ListView(expand=True, spacing=0, padding=0)
        self._count = text("00", 14, c("muted"), caps=True)
        self._search = field("Поиск", on_submit=self.ui.on(self._open_first), border=ft.InputBorder.NONE, expand=True,
                             content_padding=ft.Padding.symmetric(horizontal=4, vertical=10))
        self._search.on_change = self.ui.on(self._update_search)
        self._chip = ft.Container(visible=False)
        self._find = ft.Container(
            ft.Container(ft.Row([icon("search", 20, c("muted")), self._chip, self._search,
                                 icon_button("close", "Закрыть поиск", lambda _e: self.clear_search())], spacing=6),
                         bgcolor=c("sheet"), border=edge(), padding=ft.Padding.only(left=10)),
            padding=12, bgcolor=c("paper-2"), border=only(bottom=True), visible=False)
        self._who = field("Логин или код комнаты", on_submit=self.ui.on(self._write), expand=True, max_length=32, counter="")
        dark = theme.current_mode() == "dark"
        menubar = self.ui.bar(
            "МЫС",
            button("P2P", self.ui.on(self.open_p2p), "bar", ic="p2p", small=True, tooltip="Связь по общей фразе, переписка только на ваших компьютерах"),
            self._mb("info", "О проекте", self.ui.on(self.launch, ABOUT)),
            self._mb("sun" if dark else "moon", "Светлая" if dark else "Тёмная", self.ui.on(self.set_theme, "light" if dark else "dark")),
            self._badge)
        side = ft.Container(ft.Column([
            ft.Container(ft.Row([heading("Чаты"), ft.Container(self._count, border=edge(1, c("hairline")), padding=ft.Padding.symmetric(horizontal=7, vertical=1))],
                                alignment=ft.MainAxisAlignment.SPACE_BETWEEN), height=50, padding=ft.Padding.symmetric(horizontal=16), border=only(bottom=True)),
            self._find, self._rows,
            ft.Container(ft.Column([
                ft.Row([button("Новая комната", self.ui.on(lambda: panels.new_room(self)), "primary", ic="plus", expand=True)]),
                ft.Row([self._who, ft.Container(icon("send", 20, c("paper")), width=42, height=42, bgcolor=c("ink"), alignment=ft.Alignment.CENTER,
                                                tooltip="Открыть чат", on_click=self.ui.on(self._write))], spacing=8)], spacing=12, tight=True),
                padding=ft.Padding.only(left=12, right=12, top=12, bottom=14), bgcolor=c("paper-2"), border=only(top=True)),
        ], spacing=0), width=310, border=only(right=True), bgcolor=c("paper"))
        status = ft.Container(ft.Row([self._status, text("Ctrl+K поиск, Alt+стрелки другой чат", 13, c("muted"), caps=True)],
                                     alignment=ft.MainAxisAlignment.SPACE_BETWEEN),
                              height=26, padding=ft.Padding.symmetric(horizontal=16), bgcolor=c("paper-2"), border=only(top=True))
        self._draw_status()
        self.draw_badge()
        self.draw_list()
        self.ctl.content = ft.Column([menubar, ft.Row([side, self.chat.ctl], spacing=0, expand=True,
                                                      vertical_alignment=ft.CrossAxisAlignment.STRETCH), status], spacing=0)

    def _mb(self, ic: str, label: str, run: Callable, tip: str | None = None) -> ft.Control:
        return ft.Container(ft.Row([icon(ic, 16, c("bar-blue")), text(label, 15, c("bar-ink"), spacing=0.06)], spacing=8, tight=True),
                            height=30, padding=ft.Padding.symmetric(horizontal=10), bgcolor=c("bar-raised"),
                            border=edge(1, c("bar-line")), on_click=run, tooltip=tip)

    def draw_badge(self) -> None:
        shown = self.name or self.me
        label = text(shown, 15, c("bar-ink"), one=True, spacing=0.06)
        if len(shown) > 20:
            label.width = 190
        self._badge.content = ft.Container(
            ft.Row([self.face(self.me, self.avatar, 22, shown), label, icon("settings", 20, c("bar-blue"))], spacing=8, tight=True),
            height=30, padding=ft.Padding.only(left=4, right=10), bgcolor=c("bar-raised"), border=edge(1, c("bar-line")),
            tooltip="Настройки", on_click=self.ui.on(panels.settings, self))
        refresh(self._badge)

    def _draw_status(self) -> None:
        where = "" if SERVER == "https://soufos.ru" else f" · тестовый сервер {SERVER.split('//')[-1]}"
        self._status.controls = [ft.Container(width=7, height=7, bgcolor=c("green" if self._online else "warn")),
                                 text(("Подключено" if self._online else "Подключение…") + where, 13, c("muted"), caps=True)]
        refresh(self._status)

    async def launch(self, url: str) -> None:
        await self.ui.urls.launch_url(url)

    async def set_theme(self, mode: str) -> None:
        def paint():
            theme.set_mode(mode)
            theme.apply(self.page)
            self.chat.rebuild()
            self._build()
        prefs.save_theme(mode)
        await self.ui.change(paint)

    # Список

    def draw_list(self) -> None:
        q = (self._search.value or "").strip().lower()
        rooms = [] if self._scope else [r for r in self.sorted() if q in self.title(r).lower()]
        calls = [r for r in rooms if self.invited(r)]
        out: list[ft.Control] = []
        if calls:
            out += [self._section("Приглашения"), *map(self._row, calls), self._section("Все чаты")]
        out += [self._row(r) for r in rooms if not self.invited(r) and (q or not self.archived(r))]
        away = [r for r in self.rooms.values() if self.archived(r)]
        if away and not q and not self._scope:
            out.append(self._archive_row(away))
            if self._archive_open:
                out += [self._row(r) for r in rooms if self.archived(r)]
        elif not away:
            self._archive_open = False
        if self._found is not None:
            out.append(self._section("Сообщения" if self._found else "" if rooms else "Ничего не найдено"))
            out += [self._hit(m, q) for m in self._found]
            if self._next:
                out.append(ft.Container(button("Показать ещё", self.ui.on(lambda: self._look(self._next)), "plain"), padding=16))
        self._rows.controls = out
        self._count.value = f"{len(self.rooms) - len(away):02d}"
        scope = self.rooms.get(self._scope)
        self._chip.visible = scope is not None
        if scope:
            self._chip.content = ft.Container(ft.Row([text(self.title(scope), 14, c("paper"), one=True, width=70), icon("close", 14, c("paper"))], spacing=4, tight=True),
                                              bgcolor=c("ink"), padding=ft.Padding.symmetric(horizontal=6, vertical=2), tooltip="Искать везде", on_click=self.ui.on(self._everywhere))
        unread = sum(r["unread"] for r in self.rooms.values() if not self.archived(r))
        self.page.title = f"({unread}) МЫС" if unread else "МЫС"
        refresh(self._rows, self._count, self._chip)
        self.page.update()

    def _archive_row(self, away: list[dict]) -> ft.Control:
        def flip(_e):
            self._archive_open = not self._archive_open
            self.draw_list()
        fresh = sum(1 for r in away if r["unread"])
        return ft.Container(
            ft.Row([icon("archive", 20, c("muted")), text("Архив", 15, c("muted"), expand=True), text(f"{fresh} / {len(away)}" if fresh else str(len(away)), 14, c("muted")),
                    icon("up" if self._archive_open else "down", 14, c("muted"))], spacing=12),
            height=44, padding=ft.Padding.only(left=16, right=14), border=ft.Border(bottom=ft.BorderSide(1, c("hairline-2"))), on_click=flip,
            tooltip=f"Чатов с новыми сообщениями: {fresh}" if fresh else None)

    def _section(self, name: str) -> ft.Control:
        return ft.Container(text(name, 13, c("blue"), caps=True), padding=ft.Padding.only(left=16, top=12, bottom=6))

    def _line(self, r: dict | None, top: list, bottom: list, run: Callable, *, on=False, mark=False, lead=None) -> ft.Container:
        # В светлой теме белая полоска у выбранного чата сливается с фоном и выглядит прорезью
        edge_color = c("bar-ink" if theme.current_mode() == "dark" else "active") if on else c("blue") if mark else ft.Colors.TRANSPARENT
        row = ft.Container(
            ft.Row(([lead] if lead else []) + [ft.Column([ft.Row(top, spacing=7, height=24), ft.Row(bottom, spacing=7, height=21)], spacing=0, tight=True, expand=True)],
                   spacing=12),
            padding=ft.Padding.only(left=13, right=14, top=8, bottom=8), on_click=run, bgcolor=c("active") if on else None,
            border=ft.Border(left=ft.BorderSide(3, edge_color), bottom=ft.BorderSide(1, c("hairline-2"))))
        if not on:
            def hover(e):
                row.bgcolor = c("tint") if e.data in (True, "true") else None
                refresh(row)
            row.on_hover = hover
        return row

    def _row(self, r: dict) -> ft.Control:
        on, mark, last = r["id"] == self.current, r["is_direct"] or self.invited(r), r["last_message"]
        soft = "#ccf3f3f1" if on else c("muted")
        if r["id"] in self._typing:
            preview = "печатает…"
        elif r["pending_invite"]:
            preview = "хочет написать вам" if self.invited(r) else "приглашение отправлено"
        elif last:
            who = "Вы: " if last["sender"] == self.me else "" if r["is_dialog"] or r["is_direct"] else self.name_of(last["sender"], r) + ": "
            preview = who + last["body"].split("\n")[0]
        else:
            preview = "заметки для себя" if r["is_direct"] else "сообщений пока нет" if r["is_dialog"] else f"ID {r['code']}"
        top = [text(self.title(r), 17, c("bar-ink") if on else c("blue") if mark else None, one=True, expand=True)]
        if r["peer_online"]:
            top.append(ft.Container(width=8, height=8, bgcolor="#3ccf62" if on else c("green"), tooltip="В сети"))
        if r["pinned"]:
            top.append(icon("pin", 14, soft))
        if last:
            top.append(text(short_time(when(r["updated_at"])), 14, soft))
        bottom = [text(preview, 15, soft, one=True, expand=True)]
        num = "новое" if self.invited(r) else ("99+" if r["unread"] > 99 else str(r["unread"])) if r["unread"] else None
        if num:
            bottom.append(ft.Container(text(num, 13, c("bar") if on else "#ffffff", spacing=0.04), bgcolor=c("bar-ink") if on else c("fill"),
                                       padding=ft.Padding.symmetric(horizontal=6)))
        line = self._line(r, top, bottom, self.ui.on(self.chat.open, r["id"]), on=on, mark=mark, lead=self.room_avatar(r))
        return ft.GestureDetector(line, on_secondary_tap_down=lambda e: self._room_menu(r, e.global_position))

    def _room_menu(self, r: dict, at) -> None:
        async def pin():
            self.put(await self.api("PATCH", f"/rooms/{r['id']}/me", {"pinned": not r["pinned"]}))

        async def archive():
            self.put(await self.api("PATCH", f"/rooms/{r['id']}/me", {"archived": not r.get("archived")}))

        async def read():
            await self.api("POST", f"/rooms/{r['id']}/read", {})
            await self.refresh_room(r["id"])
        self.ui.menu(at.x, at.y, [
            ("pin", "Открепить" if r["pinned"] else "Закрепить", pin),
            ("check", "Отметить прочитанным", read) if r["unread"] else None,
            ("user", "О чате", lambda: panels.room_info(self, r)),
            ("archive", "Вернуть из архива" if r.get("archived") else "В архив", archive) if not self.invited(r) else None,
        ])

    # Поиск

    def _hit(self, m: dict, q: str) -> ft.Control:
        r = self.rooms.get(m["room_id"])
        body = (m["body"] or ", ".join(a["name"] for a in m["attachments"])).replace("\n", " ")
        at = max(0, body.lower().find(q))
        start = max(0, at - 24)
        st = ft.TextStyle(size=15, color=c("muted"), letter_spacing=0.3)
        cut = ft.Text(spans=[ft.TextSpan(("…" if start else "") + body[start:at], st),
                             ft.TextSpan(body[at:at + len(q)], ft.TextStyle(size=15, color=c("blue"), bgcolor=c("tint"), letter_spacing=0.3)),
                             ft.TextSpan(body[at + len(q):at + 120], st)], max_lines=1, overflow=ft.TextOverflow.ELLIPSIS, expand=True)
        who = self.name_of(m["sender"], r) if self._scope else self.title(r) if r else ""
        return self._line(r, [text(who, one=True, expand=True), text(short_time(when(m["created_at"])), 14, c("muted"))], [cut],
                          self.ui.on(self.chat.open, m["room_id"], m["id"]))

    async def search_in(self, room_id: int | None) -> None:
        self._scope = room_id
        self._find.visible = True
        self._find.update()
        await self._search.focus()
        await self._update_search()

    async def _everywhere(self) -> None:
        await self.search_in(None)

    def clear_search(self) -> bool:
        if not self._find.visible:
            return False
        self._find.visible, self._search.value = False, ""
        self._scope = self._found = self._next = None
        self._query += 1
        refresh(self._find)
        self.draw_list()
        return True

    async def _update_search(self) -> None:
        self._query += 1
        ticket, self._found = self._query, None
        self.draw_list()
        await asyncio.sleep(0.25)
        if ticket == self._query:
            await self._look()

    async def _look(self, before: int | None = None) -> None:
        q, ticket = (self._search.value or "").strip(), self._query
        if len(q) < 2:
            return
        params = {"q": q} | ({"room_id": self._scope} if self._scope else {}) | ({"before": before} if before else {})
        out = await self.api("GET", "/search", params=params)
        if ticket != self._query:
            return  # набрали дальше — этот ответ уже не нужен
        self._found = (self._found or [] if before else []) + out["messages"]
        self._next = out["next_before"]
        self.draw_list()

    async def _open_first(self) -> None:
        q = (self._search.value or "").strip().lower()
        first = next((r for r in self.sorted() if not self._scope and q in self.title(r).lower()), None)
        if first:
            await self.chat.open(first["id"])
        elif self._found:
            await self.chat.open(self._found[0]["room_id"], self._found[0]["id"])

    async def _write(self) -> None:
        to = (self._who.value or "").strip()
        if not to:
            return
        if re.fullmatch(r"\d{10}", to):  # логин ровно из десяти цифр отсюда не найти: он выглядит как код
            try:
                view = await self.api("POST", "/rooms/join", {"code": to})
            except ApiError as e:
                if e.status == 404:
                    return self.ui.toast("Комнаты с таким кодом нет")
                raise
        else:
            view = await self.api("POST", "/dialogs", {"login": to})
        self._who.value = ""
        self.clear_search()
        await self.enter(view)

    async def step(self, by: int) -> None:
        rooms = [r for r in self.sorted() if self._archive_open or not self.archived(r) or r["id"] == self.current]
        at = next((i for i, r in enumerate(rooms) if r["id"] == self.current), None)
        to = 0 if at is None else at + by
        if 0 <= to < len(rooms):
            await self.chat.open(rooms[to]["id"])

    # События сервера

    async def _listen(self) -> None:
        first = True
        async for e in self.api.events():
            if e["type"] == "ready" and not first:
                await self.ui.run(self.load_rooms)
                await self.ui.run(self.chat.catch_up)
                self.chat.draw_header()
                self.spawn(self._warm())
            if e["type"] == "ready":
                first = False
            if e["type"] == "error":
                self.ui.toast("Вы вышли из аккаунта")
                await self.on_logout(expired=True)
                return
            await self.ui.run(self._event, e)

    async def refresh_room(self, room_id: int) -> None:
        try:
            old = self.rooms.get(room_id, {})
            new = await self.api("GET", f"/rooms/{room_id}")
        except ApiError as e:
            if e.status in (403, 404):
                return self.gone(room_id) if room_id in self.rooms else None
            raise
        self.put(new)
        if room_id == self.current and (old.get("avatars"), old.get("names")) != (new["avatars"], new["names"]):
            self.chat.redraw_all()
        if (new["names"].get(self.me), new["avatars"].get(self.me, 0)) != (self.name, self.avatar):
            self.name, self.avatar = new["names"].get(self.me), new["avatars"].get(self.me, 0)
            self.draw_badge()

    def typing(self, room_id: int, on: bool) -> None:
        if old := self._typing.pop(room_id, None):
            old.cancel()
        elif not on:
            return
        if on:
            self._typing[room_id] = asyncio.get_running_loop().call_later(4, self.typing, room_id, False)
        self.draw_list()
        if room_id == self.current:
            self.chat.draw_header()

    def is_typing(self, room_id: int) -> bool:
        return room_id in self._typing

    async def look(self) -> None:
        """«В сети» собеседник видит, только пока окно в фокусе."""
        await self.api.push({"type": "active", "on": self.focused})

    async def _event(self, e: dict) -> None:
        kind, room_id = e["type"], e.get("room_id")
        r = self.rooms.get(room_id)
        if kind in ("ready", "closed"):
            self._online = kind == "ready"
            self._draw_status()
            await self.look()
        elif kind == "message":
            if r is None:
                return await self.refresh_room(room_id)
            m = {k: v for k, v in e.items() if k != "type"}
            mine = m["sender"] == self.me
            r["updated_at"] = m["created_at"]
            r["last_message"] = {"id": m["id"], "sender": m["sender"], "body": snippet(m)}
            if mine:
                r["unread"], r["last_read"] = 0, m["id"]
            else:
                r["unread"] += 1
                self.typing(room_id, False)
            self.chat.on_message(m)
            self.recent.add(m)
            self.draw_list()
            if not mine and not self.focused and not self.archived(r) and prefs.notify():
                await panels.notify(self, r, m)
        elif kind == "message_edited":
            if r and r["last_message"] and r["last_message"]["id"] == e["id"]:
                r["last_message"]["body"] = e["body"][:60]
                self.draw_list()
            self.chat.on_edited(e)
            self.recent.edit(e)
        elif kind == "message_deleted":
            self.chat.on_deleted(room_id, e["id"])
            self.recent.delete(room_id, e["id"])
            if r:
                await self.refresh_room(room_id)
        elif kind == "message_updated":
            self.chat.on_updated(e["message"])
            self.recent.update(e["message"])
        elif kind == "room_updated":
            await self.refresh_room(room_id)
        elif kind == "room_removed" and r:
            if self.current == room_id:
                self.ui.toast("Чат удалён")
            self.gone(room_id)
        elif kind == "read" and r:
            if e["login"] == self.me:
                await self.refresh_room(room_id)
            else:
                r["peer_read"] = max(r["peer_read"] or 0, e["message_id"])
                if room_id == self.current:
                    self.chat.mark_peer_read()
        elif kind == "typing" and r and e["login"] != self.me:
            self.typing(room_id, True)
        elif kind == "presence" and r and e["login"] == r["peer"]:
            r["peer_online"] = e["online"]
            self.draw_list()
            if room_id == self.current:
                self.chat.draw_header()

    # Клавиши

    async def on_key(self, e: ft.KeyboardEvent) -> None:
        if e.key == "Escape":
            if self.ui.close_menu() or self.ui.dialogs:
                return
            if not (self.chat.clear_selection() or self.chat.composer.cancel() or self.clear_search()):
                self.chat.close()
        elif self.ui.dialogs:
            return
        elif (e.ctrl or e.meta) and e.key.upper() in ("K", "Л"):
            await self.search_in(None)
        elif (e.ctrl or e.meta) and e.key.upper() in ("F", "А") and self.current:
            await self.search_in(self.current)
        elif e.alt and e.key in ("Arrow Up", "Arrow Down"):
            await self.ui.run(self.step, -1 if e.key == "Arrow Up" else 1)
        elif e.key == "Arrow Up":
            self.chat.edit_last()
