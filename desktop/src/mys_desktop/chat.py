"""Открытый чат: шапка, лента, закреп, выделение, отправка с очередью."""

from __future__ import annotations

import asyncio
import contextlib
import io
import mimetypes
import os
import secrets
import tempfile
from collections.abc import Callable
from datetime import datetime, timedelta, timezone

import flet as ft
from PIL import Image, ImageDraw

from mys_desktop import panels, theme
from mys_desktop.api import ApiError
from mys_desktop.audio import Player
from mys_desktop.composer import Composer
from mys_desktop.fmt import day_name, plural, when
from mys_desktop.message import VISUAL, Render, media_path
from mys_desktop.ui import block, button, c, edge, icon, icon_button, only, refresh, text

PAGE = 60


def _grid_tile() -> bytes:
    """Миллиметровка: крупная клетка 60, мелкая 12."""
    img = Image.new("RGBA", (60, 60))
    d, rgb = ImageDraw.Draw(img), tuple(int(c("blue")[i:i + 2], 16) for i in (1, 3, 5))
    for i in range(0, 60, 12):
        a = 33 if i == 0 else 10
        d.line([(i, 0), (i, 59)], fill=(*rgb, a))
        d.line([(0, i), (59, i)], fill=(*rgb, a))
    out = io.BytesIO()
    img.save(out, "PNG")
    return out.getvalue()


class Chat:
    def __init__(self, app):
        self.app, self.ui = app, app.ui
        self.msgs: list[dict] = []
        self.outbox: dict[int, list[dict]] = {}
        self.older = self.newer = False
        self.selected: set[int] = set()
        self.selecting = False
        self.temp: set[str] = set()  # записи и вставленные картинки: удаляем, когда уйдут
        self._nodes: dict[int, list] = {}  # id → [от чего зависит вид, обёртка]
        self._stick, self._busy, self._ticket, self._local = True, False, 0, -1
        self._read_line: int | None = None
        self._pins: list[dict] = []
        self._pin_at = 0
        self._read_job = 0
        self.player = Player(app.fetch, self.ui.toast)
        self.ctl = ft.Container(expand=True)
        self.composer = Composer(self)
        self.draw = Render(self)
        self.rebuild()

    @property
    def width(self) -> float:
        return max(360, (self.app.page.width or 1180) - 310 - 48)

    # Экран

    def rebuild(self) -> None:
        """Собрать заново: при запуске и после смены темы."""
        self._header = ft.Container(height=62, padding=ft.Padding.only(left=18, right=12), border=only(bottom=True),
                                    bgcolor=c("paper") if theme.current_mode() == "light" else c("paper-2"))
        self._notice = ft.Container(visible=False, bgcolor=c("tint"), border=only(bottom=True), padding=ft.Padding.symmetric(horizontal=18, vertical=12))
        self._pinbar = ft.Container(visible=False, bgcolor=c("paper-2"), border=only(bottom=True), padding=ft.Padding.symmetric(horizontal=18, vertical=8),
                                    on_click=self.ui.on(self._next_pin))
        self._feed = ft.ListView(expand=True, reverse=True, spacing=0, padding=ft.Padding.only(left=24, right=24, top=8, bottom=16), build_controls_on_demand=False,
                                 on_scroll=self._scrolled, scroll_interval=60)
        self._fade = ft.Container(ft.SelectionArea(self._feed), left=0, right=0, top=0, bottom=0, animate_opacity=200)  # сообщения проступают, а не выскакивают
        self._jump = ft.Container(icon("down"), width=40, height=40, bgcolor=c("sheet"), border=edge(), shadow=block(3), alignment=ft.Alignment.CENTER,
                                  right=24, bottom=18, visible=False, tooltip="К последним", on_click=self.ui.on(self.to_end))
        self._light = ft.Container(left=0, right=0, height=900, top=-900, gradient=ft.LinearGradient(
            colors=[theme.alpha(c("blue"), 0), theme.alpha(c("blue"), 0.08), theme.alpha(c("blue"), 0)], stops=[0.3, 0.5, 0.7],
            begin=ft.Alignment.TOP_CENTER, end=ft.Alignment.BOTTOM_CENTER))
        self._desk = ft.Stack([ft.Container(left=0, right=0, top=0, bottom=0, image=ft.DecorationImage(src=_grid_tile(), repeat=ft.ImageRepeat.REPEAT, fit=ft.BoxFit.NONE, alignment=ft.Alignment.TOP_LEFT)),
                               self._light], left=0, right=0, top=0, bottom=0, clip_behavior=ft.ClipBehavior.HARD_EDGE)
        self._pane = ft.Column([self._header, self._notice, self._pinbar,
                                ft.Stack([self._desk, self._fade, self._jump], expand=True), self.composer.ctl],
                               spacing=0, horizontal_alignment=ft.CrossAxisAlignment.STRETCH)
        self.composer.build()
        self.ctl.bgcolor = c("sheet")
        self._nodes.clear()
        if self.app.current is None:
            self._empty()
        else:
            self.ctl.content = self._pane
            self.draw_header()
            self._draw_pins()
            self.layout()

    def _empty(self) -> None:
        chats = len(self.app.rooms) > 1  # «Избранное» есть у каждого
        self.ctl.content = ft.Column([ft.Image(src=theme.LOGO, width=72, height=72), text("Выберите чат" if chats else "Чатов пока нет", 26, caps=True, spacing=0.02),
                                      text("Слева все ваши чаты" if chats else "Создайте комнату или напишите человеку по логину", color=c("muted"))],
                                     spacing=12, alignment=ft.MainAxisAlignment.CENTER, horizontal_alignment=ft.CrossAxisAlignment.CENTER)
        self.ctl.alignment = ft.Alignment.CENTER
        refresh(self.ctl)

    async def _shine(self, ticket: int) -> None:
        """Медленная полоса света по миллиметровке, пока открыт этот диалог."""
        while ticket == self._ticket:
            self._light.animate_position, self._light.top = None, -700
            refresh(self._light)
            await asyncio.sleep(0.1)
            self._light.animate_position, self._light.top = ft.Animation(20000, ft.AnimationCurve.LINEAR), 700
            refresh(self._light)
            await asyncio.sleep(20)

    def close(self) -> None:
        if self.app.current is None:
            return
        self.composer.save_draft()
        self.app.current = None
        self._ticket += 1
        self._empty()
        self.app.draw_list()

    async def open(self, room_id: int, jump: int | None = None) -> None:
        r = self.app.rooms.get(room_id)
        if r is None:
            return self.ui.toast("Этот чат вам больше не доступен")
        if self.app.current == room_id:
            return await self.jump(jump) if jump else None
        self.composer.save_draft()
        self._ticket += 1
        ticket = self._ticket
        self.app.current = room_id
        self.msgs, self.older, self.newer, self._pins, self._pin_at = [], False, False, [], 0
        self._stick = True
        self._nodes.clear()
        self.selected.clear()
        self.selecting = False
        self._read_line = (r["last_read"] or 0) if r["unread"] else None
        self._feed.controls, self._fade.opacity = [], 0
        self._jump.visible = False
        self._desk.visible = r["is_dialog"]
        self.ctl.alignment, self.ctl.content = None, self._pane
        self.draw_header()
        self._draw_pins()
        refresh(self.ctl)
        self.app.draw_list()
        await self.composer.open(room_id)
        # Непрочитанного больше страницы — открываем с места, где остановились
        start = jump or (r["unread"] > PAGE - 10 and r["last_read"])
        if not start and (cached := self.app.recent.get(room_id)):
            self._set_page({"messages": cached, "has_more": False})
        self.app.opened(room_id)
        page = await self.app.api("GET", f"/rooms/{room_id}/messages", params={"around": start, "limit": PAGE} if start else {"latest": 1, "limit": PAGE})
        if ticket != self._ticket:
            return  # пока грузили, открыли другой чат
        if r["is_dialog"]:
            self.app.spawn(self._shine(ticket))
        self._set_page(page)
        if not start:
            self.app.remember(room_id, page["messages"])
        else:
            await self._show(start, bool(jump))
        self._mark_read()
        await self._load_pins()

    def _set_page(self, page: dict) -> None:
        shown = {m["id"]: m for m in self.msgs}
        self.msgs, self.older, self.newer = page["messages"], page["has_more"], page.get("has_newer", False)
        self._stick = not self.newer
        self.layout(*(m["id"] for m in self.msgs if shown.get(m["id"], m) != m))

    # Лента

    def layout(self, *changed: int) -> None:
        """Собрать список: дни, «Новые сообщения», склейка соседних. Перерисовывает только то, что изменилось."""
        r = self.app.room
        if r is None:
            return
        for i in changed:
            if i in self._nodes:
                self._nodes[i][0] = None
        prev, marked, out, seen = None, False, [], set()
        peer_read = r["peer_read"] or 0
        for m in [*self.msgs, *self.outbox.get(r["id"], [])]:
            at = when(m["created_at"])
            before = prev and when(prev["created_at"])
            new_day = prev is None or before.date() != at.date()
            unread = not marked and self._read_line is not None and not m.get("pending") and m["id"] > self._read_line and m["sender"] != self.app.me
            marked = marked or unread
            first = new_day or unread or prev["sender"] != m["sender"] or at - before > timedelta(minutes=5)
            sig = (first, new_day and at.date(), unread, m["id"] <= peer_read and not m.get("pending"), m["id"] in self.selected, self.selecting)
            old = self._nodes.get(m["id"])
            if old is None or old[0] != sig:
                rows = ([self._rule(day_name(at), c("muted"), c("hairline"), 1)] if new_day else []) + ([self._rule("Новые сообщения", c("blue"), c("blue"), 2)] if unread else [])
                body = self.draw.render(m, first, sig[3], new_day or unread)
                if old is None:  # обёртка живёт, пока сообщение в ленте: вторую с тем же ключом Flet делает неизменяемой
                    old = self._nodes[m["id"]] = [None, ft.Container(key=ft.ScrollKey(str(m["id"])))]
                old[0] = sig
                old[1].content = ft.Column([*rows, body], spacing=0, tight=True, horizontal_alignment=ft.CrossAxisAlignment.STRETCH)
            out.append(old[1])
            seen.add(m["id"])
            prev = m
        for i in self._nodes.keys() - seen:
            del self._nodes[i]
        self._feed.controls = out[::-1]
        if self._fade.opacity == 0:
            self._fade.opacity = 1
            refresh(self._fade)
        else:
            refresh(self._feed)

    @staticmethod
    def _rule(label: str, fg: str, line: str, h: float) -> ft.Control:
        return ft.Container(ft.Row([ft.Container(height=h, bgcolor=line, expand=True), text(label, 14, fg, caps=True, spacing=0.2), ft.Container(height=h, bgcolor=line, expand=True)], spacing=14),
                            padding=ft.Padding.only(top=18, bottom=12))

    def redraw_all(self) -> None:
        self.layout(*self._nodes)

    def mark_peer_read(self) -> None:
        self.layout()

    async def _show(self, message_id: int, flash: bool) -> None:
        await asyncio.sleep(0.15)  # список должен успеть нарисоваться, иначе прокручивать не к чему
        await self._feed.scroll_to(scroll_key=str(message_id), duration=200)
        node = self._nodes.get(message_id)
        if flash and node:
            box = node[1]
            box.bgcolor, box.animate = theme.alpha(c("blue"), 0.24), None
            refresh(box)
            await asyncio.sleep(0.9)
            box.bgcolor, box.animate = None, 500
            refresh(box)

    async def jump(self, message_id: int) -> None:
        if message_id not in self._nodes:
            page = await self.app.api("GET", f"/rooms/{self.app.current}/messages", params={"around": message_id, "limit": PAGE})
            if all(m["id"] != message_id for m in page["messages"]):
                return self.ui.toast("Сообщение удалено")
            self._set_page(page)
        await self._show(message_id, True)

    async def to_end(self) -> None:
        if self.newer:
            self._set_page(await self.app.api("GET", f"/rooms/{self.app.current}/messages", params={"latest": 1, "limit": PAGE}))
        self._stick = True
        if theme.mounted(self._feed):
            await self._feed.scroll_to(offset=0, duration=200)
        self._jump.visible = False
        refresh(self._jump)
        self._mark_read()

    async def _scrolled(self, e: ft.OnScrollEvent) -> None:
        # Список перевёрнут: 0 — самый низ
        self._stick = e.pixels < 40 and not self.newer
        far = e.pixels > 300 or self.newer
        if far != self._jump.visible:
            self._jump.visible = far
            refresh(self._jump)
        if e.max_scroll_extent - e.pixels < 600 and self.older:
            await self.ui.run(self._load, True)
        elif e.pixels < 200 and self.newer:
            await self.ui.run(self._load, False)
        self._mark_read()

    async def _load(self, older: bool) -> None:
        if self._busy or not self.msgs:
            return
        self._busy, ticket = True, self._ticket
        edge_id = self.msgs[0 if older else -1]["id"]
        try:
            page = await self.app.api("GET", f"/rooms/{self.app.current}/messages", params={"before" if older else "after": edge_id, "limit": PAGE})
            if ticket != self._ticket:
                return
            if older:
                self.older = page["has_more"]
                self.msgs = page["messages"] + self.msgs
                self.layout()
            else:
                self.newer = page["next_cursor"] is not None
                for m in page["messages"]:
                    self._insert(m)
                self.layout()
                await asyncio.sleep(0.1)
                await self._feed.scroll_to(scroll_key=str(edge_id), duration=0)  # то, что читали, остаётся на месте
        finally:
            self._busy = False

    def _mark_read(self) -> None:
        r = self.app.room
        if not r or not self.msgs or not self._stick or not self.app.focused or not r["unread"] and (r["last_read"] or 0) >= self.msgs[-1]["id"]:
            return
        last = self.msgs[-1]["id"]
        r["unread"], r["last_read"] = 0, last
        self.app.draw_list()
        self._read_job += 1
        job = self._read_job

        async def tell():
            await asyncio.sleep(0.25)
            if job == self._read_job:
                await self.app.api("POST", f"/rooms/{r['id']}/read", {"message_id": last})
        self.app.spawn(self.ui.run(tell))

    def focus_changed(self) -> None:
        self._mark_read()

    # События сервера

    def _insert(self, m: dict) -> None:
        box = self.outbox.get(m["room_id"], [])
        mine = next((x for x in box if m.get("client_msg_id") and x["client_msg_id"] == m["client_msg_id"]), None)
        if mine:
            self._drop(mine)
        if m["room_id"] != self.app.current or any(x["id"] == m["id"] for x in self.msgs[-200:]):
            return
        i = len(self.msgs)  # ответ на отправку и событие могут прийти не по порядку
        while i and self.msgs[i - 1]["id"] > m["id"]:
            i -= 1
        self.msgs.insert(i, m)

    def on_message(self, m: dict) -> None:
        here, own = m["room_id"] == self.app.current, m["sender"] == self.app.me
        if here and not own and not self._stick:
            self.newer = True  # читают старое: не сдвигаем ленту, новое подгрузится, когда долистают
            self._jump.visible = True
            return refresh(self._jump)
        if here and self.newer and not own:
            return
        if here and not own and not self.app.focused and self._read_line is None and self.msgs:
            self._read_line = self.msgs[-1]["id"]
        self._insert(m)
        if not here:
            return
        if own:
            self._read_line = None
        self.layout()
        self._mark_read()

    def _find(self, message_id: int) -> dict | None:
        return next((m for m in self.msgs if m["id"] == message_id), None)

    def on_edited(self, e: dict) -> None:
        if e["room_id"] == self.app.current and (m := self._find(e["id"])):
            m["body"], m["edited"] = e["body"], True
            self.layout(m["id"])

    def on_deleted(self, room_id: int, message_id: int) -> None:
        if room_id != self.app.current:
            return
        self.msgs = [m for m in self.msgs if m["id"] != message_id]
        stale = [m for m in self.msgs if (m.get("reply_to") or {}).get("id") == message_id]
        for m in stale:
            m["reply_to"] = None
        self.selected.discard(message_id)
        self.layout(*(m["id"] for m in stale))
        if any(p["id"] == message_id for p in self._pins):
            self.app.spawn(self.ui.run(self._load_pins))

    def on_updated(self, m: dict) -> None:
        old = self._find(m["id"]) if m["room_id"] == self.app.current else None
        if not old:
            return
        if m.get("poll") and not m["poll"].get("mine"):
            m["poll"]["mine"] = (old.get("poll") or {}).get("mine") or []
        repin = old.get("pinned") != m.get("pinned")
        old.update(m)
        self.layout(m["id"])
        if repin:
            self.app.spawn(self.ui.run(self._load_pins))

    async def catch_up(self) -> None:
        """Связь восстановилась: берём последнюю страницу — с ней приходят и правки, и удаления."""
        if self.app.current is None:
            return
        if self._stick:
            ticket = self._ticket
            page = await self.app.api("GET", f"/rooms/{self.app.current}/messages", params={"latest": 1, "limit": PAGE})
            if ticket == self._ticket:
                self._set_page(page)
                self._mark_read()
                await self._load_pins()
        else:
            self.newer = True

    # Шапка и закреп

    def draw_header(self) -> None:
        r, app = self.app.room, self.app
        if r is None:
            return
        if self.selecting:
            n = len(self.selected)
            self._header.content = ft.Row([icon_button("close", "Отменить", lambda _e: self.clear_selection()), text(plural(n, "сообщение", "сообщения", "сообщений"), 19, expand=True),
                                           icon_button("forward", "Переслать", lambda _e: self._forward(self._chosen())),
                                           *([icon_button("trash", "Удалить", self.ui.on(lambda: self._delete(self._chosen())), color=c("warn"))]
                                             if all(m["sender"] == app.me for m in self._chosen()) else [])], spacing=4)
        else:
            near = [app.room_avatar(r, 32), text(app.title(r), 19, one=True, expand=True, expand_loose=True)]
            if r["peer_online"]:
                near.append(ft.Container(width=8, height=8, bgcolor=c("green"), tooltip="В сети"))
            if app.is_typing(r["id"]):
                near.append(text("печатает…", 15, c("blue")))
            if not (r["is_dialog"] or r["is_direct"] or r["pending_invite"]):
                near.append(ft.Container(ft.Row([text("ID", 15, c("blue")), text(r["code"], 15, c("muted"))], spacing=6, tight=True), border=edge(1, c("hairline")), bgcolor=c("sheet"),
                                         padding=ft.Padding.symmetric(horizontal=8, vertical=2)))
            name = ft.Container(ft.Row(near, spacing=12), expand=True, on_click=self.ui.on(panels.room_info, app, r), tooltip="О чате")
            more = ft.GestureDetector(ft.Container(icon("more"), width=40, height=40, alignment=ft.Alignment.CENTER, tooltip="Ещё"), on_tap_down=lambda e: self.ui.menu(
                e.global_position.x - 220, 112, [("user", "О чате", lambda: panels.room_info(app, r)), ("select", "Выбрать сообщения", self.start_selecting),
                                                ("clock", "Отложенные", lambda: panels.scheduled(app, r))]))
            self._header.content = ft.Row([name, icon_button("search", "Найти в чате", self.ui.on(app.search_in, r["id"])), more], spacing=4)
        self._draw_notice(r)
        self.composer.enable(not r["pending_invite"])
        refresh(self._header)

    def _draw_notice(self, r: dict) -> None:
        app = self.app

        def answer(action):
            async def go():
                out = await app.api("POST", f"/rooms/{r['id']}/dialog", {"action": action})
                if out.get("deleted"):
                    app.gone(r["id"])
                else:
                    app.put(out)
            return self.ui.on(go)
        by, row = r["dialog_proposed_by"], None
        if by:
            mine, name = by == app.me, app.name_of(by, r)
            who = name if name == by else f"{name} ({by})"
            if r["pending_invite"]:
                note = f"Приглашение отправлено. {app.name_of(r['peer'] or '', r)} увидит его в списке чатов" if mine else f"{who} хочет написать вам"
            else:
                note = "Вы предложили перейти в диалог" if mine else f"{who} предлагает перейти в диалог"
            row = [text(note, expand=True), button("Отменить" if mine else "Отклонить", answer("decline"), small=True)] + ([] if mine else [button("Принять", answer("accept"), "primary", small=True)])
        self._notice.visible = row is not None
        self._notice.content = ft.Row(row, spacing=14) if row else None
        refresh(self._notice)

    async def _load_pins(self) -> None:
        ticket = self._ticket
        pins = (await self.app.api("GET", f"/rooms/{self.app.current}/pins"))["messages"]
        if ticket == self._ticket:
            self._pins, self._pin_at = pins, 0
            self._draw_pins()

    def _draw_pins(self) -> None:
        self._pinbar.visible = bool(self._pins)
        if self._pins:
            p = self._pins[self._pin_at]
            label = " ".join(p["body"].replace("```", "").split()) or (p["attachments"][0]["name"] if p["attachments"] else "")
            self._pinbar.content = ft.Row([icon("pin", 16, c("blue")), text(label, 16, one=True, expand=True)] +
                                          ([text(f"{self._pin_at + 1} из {len(self._pins)}", 14, c("muted"))] if len(self._pins) > 1 else []), spacing=10)
        refresh(self._pinbar)

    async def _next_pin(self) -> None:
        target = self._pins[self._pin_at]["id"]
        self._pin_at = (self._pin_at + 1) % len(self._pins)
        self._draw_pins()
        await self.jump(target)

    # Действия с сообщениями

    def tap(self, m: dict, fn: Callable, *args) -> Callable:
        """Щелчок по содержимому сообщения; во время выделения — выделяет."""
        run = self.ui.on(fn, *args)

        async def go(e):
            if self.selecting:
                return self.toggle(m)
            await run(e)
        return go

    def reply(self, m: dict):
        return self.composer.reply(m)

    def edit_last(self) -> None:
        if self.composer.editing or self.composer._value or self.app.current is None:
            return
        m = next((m for m in reversed(self.msgs) if m["sender"] == self.app.me and not m.get("poll")), None)
        if m:
            self.app.spawn(self.composer.edit(m))

    def menu(self, m: dict, at) -> None:
        app, r, own = self.app, self.app.room, m["sender"] == self.app.me
        files = [a for a in m["attachments"] if not a.get("missing")]
        gif = next((a for a in files if a["kind"] in ("gif", "video") and a["size"] < 20 * 2 ** 20), None)

        async def add_gif():
            await app.api("POST", "/gifs", {"message_id": m["id"], "file": gif["file"]})
            self.ui.toast("Добавлено в «Мои GIF»")

        async def close_poll():
            self.on_updated(await app.api("POST", f"/messages/{m['id']}/close-poll"))
        self.ui.menu(at.x, at.y, [
            None if r["pending_invite"] else ("reply", "Ответить", lambda: self.reply(m)),
            ("edit", "Изменить", lambda: self.composer.edit(m)) if own and not m.get("poll") else None,
            ("copy", "Копировать", lambda: self.ui.copy(m["body"])) if m["body"] else None,
            ("save", "Сохранить альбом" if len(files) > 1 else "Сохранить", lambda: self._save_all(m, files)) if files else None,
            ("gif", "Добавить в мои GIF", add_gif) if gif else None,
            ("forward", "Переслать", lambda: self._forward([m])),
            ("pin", "Открепить" if m.get("pinned") else "Закрепить", lambda: app.api("POST", f"/messages/{m['id']}/pin", {"pinned": not m.get("pinned")})) if app.can_pin(r) else None,
            ("poll", "Закрыть опрос", close_poll) if own and m.get("poll") and not m["poll"]["closed"] else None,
            ("select", "Выбрать", lambda: self.start_selecting(m)),
            ("trash", "Удалить", lambda: self._delete([m]), "danger") if own else None,
        ])

    def start_selecting(self, m: dict | None = None) -> None:
        self.selecting = True
        if m:
            self.selected.add(m["id"])
        else:
            self.ui.toast("Нажмите на нужные сообщения")
        self.layout()
        self.draw_header()

    def toggle(self, m: dict) -> None:
        self.selected ^= {m["id"]}
        if not self.selected:
            self.clear_selection()
            return
        self.layout()
        self.draw_header()

    def clear_selection(self) -> bool:
        if not self.selecting:
            return False
        self.selecting = False
        self.selected.clear()
        self.layout()
        self.draw_header()
        return True

    def _chosen(self) -> list[dict]:
        return [m for m in self.msgs if m["id"] in self.selected]

    def _forward(self, all_: list[dict]) -> None:
        if not all_:
            return
        async def send(target):
            self.clear_selection()
            await self.app.api("POST", "/messages/forward", {"ids": [m["id"] for m in all_], "room_id": target["id"]})
            await self.open(target["id"])
        panels.choose_room(self.app, "Переслать", send)

    async def _delete(self, all_: list[dict]) -> None:
        if not all_:
            return
        what = plural(len(all_), "сообщение", "сообщения", "сообщений") if len(all_) > 1 else "сообщение"
        if not await self.ui.confirm(f"Удалить {what} у всех?"):
            return
        self.clear_selection()
        for m in all_:
            await self.app.api("POST", f"/messages/{m['id']}/delete")
            self.on_deleted(m["room_id"], m["id"])

    # Файлы

    async def save(self, m: dict, a: dict) -> None:
        await self._save_as(media_path(m, a, "?download=1"), a["name"])

    async def _save_all(self, m: dict, files: list[dict]) -> None:
        if len(files) == 1:
            return await self.save(m, files[0])
        await self._save_as(f"/messages/{m['id']}/album.zip", "Альбом.zip")

    async def _save_as(self, path: str, name: str) -> None:
        target = await self.ui.files.save_file(file_name=name)
        if not target:
            return
        self.ui.toast("Скачиваем…")
        await self.app.api.download(path, target)
        self.ui.toast("Сохранено")

    async def play_video(self, m: dict, a: dict) -> None:
        """Встроенного проигрывателя нет: отдаём файл системному."""
        folder = os.path.join(tempfile.gettempdir(), "mys-video")
        os.makedirs(folder, mode=0o700, exist_ok=True)
        path = os.path.join(folder, secrets.token_hex(8) + (mimetypes.guess_extension(a["mime"]) or ".mp4"))
        self.ui.toast("Открываем видео…")
        self.temp.add(path)
        await self.app.api.download(media_path(m, a), path)
        await self.app.launch("file://" + path)

    async def view(self, m: dict, at: int) -> None:
        panels.viewer(self.app, m, [a for a in m["attachments"] if a["kind"] in VISUAL and not a.get("missing") and not a["mime"].startswith("video/")], m["attachments"][at])

    def clean_temp(self) -> None:
        for path in list(self.temp):
            self._wipe(path)

    def _wipe(self, path: str) -> None:
        self.temp.discard(path)
        with contextlib.suppress(OSError):
            os.remove(path)
            if os.path.basename(folder := os.path.dirname(path)).startswith("mys-"):
                os.rmdir(folder)

    # Отправка

    def submit(self, d: dict) -> None:
        """Показать сразу, отправлять в фоне. d: {body, files, as_file, voice, reply, gif, poll, send_at}."""
        room_id = self.app.current
        reply = d.get("reply")
        m = {
            "id": self._local, "room_id": room_id, "sender": self.app.me, "created_at": datetime.now(timezone.utc).isoformat(),
            "body": d["poll"]["question"] if d.get("poll") else d.get("body") or ("GIF" if d.get("gif") else ""), "client_msg_id": secrets.token_hex(16),
            "reply_to": {"id": reply["id"], "sender": reply["sender"], "body": reply["body"][:60]} if reply else None,
            "attachments": [self._local_file(p, d) for p in d.get("files") or []], "pending": True, "draft": d, "done": [],
        }
        self._local -= 1
        self.outbox.setdefault(room_id, []).append(m)
        self._read_line = None
        self.layout()
        self.app.spawn(self.ui.run(self.to_end))
        m["task"] = self.app.spawn(self._deliver(m))

    @staticmethod
    def _local_file(path: str, d: dict) -> dict:
        mime = mimetypes.guess_type(path)[0] or "application/octet-stream"
        kind = "voice" if d.get("voice") else "file" if d.get("as_file") else {"image": "image", "video": "video"}.get(mime.split("/")[0], "file")
        a = {"file": path, "name": "Голосовое.weba" if d.get("voice") else os.path.basename(path), "mime": mime, "size": os.path.getsize(path), "kind": kind, "local": path}
        if kind == "image":
            try:
                with Image.open(path) as img:
                    a["w"], a["h"] = img.size
            except (OSError, ValueError, Image.DecompressionBombError):
                a["kind"] = "file"
        elif kind == "video":
            a |= _video_size(path)
        return a | (d.get("voice") or {})

    def _drop(self, m: dict) -> None:
        self.outbox[m["room_id"]] = [x for x in self.outbox.get(m["room_id"], []) if x is not m]
        for a in m["attachments"]:
            if a["local"] in self.temp:
                self._wipe(a["local"])

    def cancel(self, m: dict) -> None:
        self._drop(m)
        if not m["task"].done():
            m["task"].cancel()
        self.layout()

    def retry(self, m: dict) -> None:
        m["task"] = self.app.spawn(self._deliver(m))

    async def _deliver(self, m: dict) -> None:
        d, api, total = m["draft"], self.app.api, sum(a["size"] for a in m["attachments"]) or 1
        if m.pop("failed", None):
            self.layout(m["id"])
        try:
            for a in m["attachments"][len(m["done"]):]:  # повтор не загружает заново то, что уже ушло
                before = sum(x["size"] for x in m["attachments"][:len(m["done"])])

                def progress(share, before=before, a=a):
                    m["progress"] = (before + share * a["size"]) / total
                    if bar := m.get("bar"):
                        bar.value = m["progress"]
                        refresh(bar)
                options = {"as_file": bool(d.get("as_file"))} | (d.get("voice") or {}) | ({"w": a["w"], "h": a["h"]} if a["kind"] == "video" and "w" in a else {})
                m["done"].append((await api.upload(m["room_id"], a["name"], a["local"], options, progress))["file"])
            reply = d.get("reply")
            out = await api("POST", "/messages", {
                "room_id": m["room_id"], "body": d.get("body") or "", "client_msg_id": m["client_msg_id"], "attachments": m["done"], "reply_to": reply and reply["id"],
                "gif": d.get("gif"), "poll": d.get("poll"), "send_at": d.get("send_at")})
            if out.get("scheduled"):
                self._drop(m)
                self.layout()
                return self.ui.toast("Сообщение отложено")
            self._insert(out)  # событие могло прийти раньше — тогда это уже ничего не изменит
            self.layout()
        except (ApiError, OSError) as e:
            m["failed"] = str(e) if isinstance(e, ApiError) else "Файл не прочитался"
            if m["room_id"] == self.app.current:
                self.layout(m["id"])
            else:
                self.ui.toast("Сообщение не отправлено")


def _video_size(path: str) -> dict:
    """Габариты видео: сервер их сам не узнает, а ленте они нужны до загрузки файла."""
    import av
    try:
        with av.open(path) as f:
            v = f.streams.video[0]
            return {"w": v.width, "h": v.height} if v.width and v.height else {}
    except (av.FFmpegError, IndexError):
        return {}
