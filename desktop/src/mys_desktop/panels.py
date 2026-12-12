"""Окна: вход, о чате, настройки, пересылка, опрос, «Мои GIF», отложенные, просмотр картинок."""

from __future__ import annotations

import io
from collections.abc import Callable
from datetime import datetime, timedelta, timezone

import flet as ft
from PIL import Image, ImageOps

from mys_desktop import prefs, theme
from mys_desktop.api import ApiError
from mys_desktop.fmt import day_name, hm, snippet, when
from mys_desktop.message import media_path
from mys_desktop.ui import block, button, c, check, edge, field, icon, icon_button, only, text

PHOTOS = ["jpg", "jpeg", "png", "webp", "gif", "bmp"]


def _labelled(label: str, control: ft.Control, hint: str = "") -> ft.Control:
    return ft.Column([ft.Row([text(label, 15, caps=True), text(hint, 14, c("muted"))], spacing=8), control], spacing=6, tight=True,
                     horizontal_alignment=ft.CrossAxisAlignment.STRETCH)


def _actions(*buttons: ft.Control) -> ft.Control:
    return ft.Row(list(buttons), alignment=ft.MainAxisAlignment.END, spacing=10)


# Вход

class LoginView:
    """Экран входа; on_done(ответ сервера) получает токен."""

    def __init__(self, ui, api, on_done: Callable, open_p2p: Callable):
        self.ui, self.api, self.on_done = ui, api, on_done
        self.new = False
        self.login = field(on_submit=ui.on(self._go), autofocus=True, max_length=32, counter="")
        self.password = field(password=True, can_reveal_password=True, on_submit=ui.on(self._go))
        self._body = ft.Column(spacing=16, tight=True, horizontal_alignment=ft.CrossAxisAlignment.STRETCH)
        self._open_p2p = open_p2p
        self._draw()
        self.ctl = ft.Container(ft.Container(self._body, width=420, padding=32, bgcolor=c("paper"), border=edge(), shadow=block(8, c("fill"))),
                                expand=True, bgcolor=c("sheet"), alignment=ft.Alignment.CENTER)

    def _draw(self) -> None:
        name = "Создать аккаунт" if self.new else "Войти"
        self._body.controls = [
            ft.Row([ft.Image(src=theme.LOGO, width=44, height=44), text("МЫС", 28, spacing=0.14)], spacing=12),
            text("Новый аккаунт" if self.new else "Вход", 19),
            _labelled("Логин", self.login, "3–32 символа" if self.new else ""),
            _labelled("Пароль", self.password, "от 4 символов" if self.new else ""),
            text("Почта и телефон не нужны. Восстановить забытый пароль не получится.", 14, c("muted")),
            ft.Row([button(name, self.ui.on(self._go), "primary", expand=True)]),
            ft.Row([button("У меня есть аккаунт" if self.new else "Создать аккаунт", self._swap, "plain"), button("Открыть P2P", self.ui.on(self._open_p2p), "plain")],
                   alignment=ft.MainAxisAlignment.SPACE_BETWEEN),
        ]

    async def _swap(self, _e) -> None:
        self.new = not self.new
        self._draw()
        self._body.update()
        await self.login.focus()

    async def _go(self) -> None:
        name, password = (self.login.value or "").strip(), self.password.value or ""
        if name and password:
            out = await self.api("POST", "/auth/register" if self.new else "/auth/login", {"username": name, "password": password})
            await self.on_done(out)


# Новый чат и выбор чата

def new_room(app) -> None:
    async def create(name):
        await app.enter(await app.api("POST", "/rooms", {"name": name}))
    app.ui.ask("Новая комната", create, hint="Название", yes="Создать", limit=64)


def choose_room(app, title: str, done: Callable) -> None:
    rows = ft.Column(spacing=0, tight=True)

    def draw(_e=None):
        q = (find.value or "").lower()
        rows.controls = [ft.Container(ft.Row([app.room_avatar(r, 32), text(app.title(r), one=True, expand=True)], spacing=12),
                                      padding=ft.Padding.symmetric(horizontal=8, vertical=8), border=only(bottom=True, width=1, color=c("hairline-2")), on_click=pick(r))
                         for r in app.sorted() if not r["pending_invite"] and q in app.title(r).lower()]
        if _e:
            rows.update()

    def pick(r):
        async def go(_e):
            close()
            await app.ui.run(done, r)
        return go
    find = field("Найти чат", autofocus=True, on_change=draw)
    draw()
    close = app.ui.modal(title, [find, rows])


# О чате

async def _pick_photo(app) -> bytes | None:
    """Выбранная картинка, обрезанная по центру до квадрата."""
    files = await app.ui.files.pick_files(file_type=ft.FilePickerFileType.CUSTOM, allowed_extensions=PHOTOS)
    if not files or not files[0].path:
        return None
    try:
        with Image.open(files[0].path) as img:
            square = ImageOps.fit(ImageOps.exif_transpose(img).convert("RGBA"), (512, 512), Image.Resampling.LANCZOS)
    except (OSError, ValueError, Image.DecompressionBombError) as e:
        raise ApiError("bad_image") from e
    out = io.BytesIO()
    square.save(out, "PNG")
    return out.getvalue()


def _form(data: bytes) -> dict:
    return {"files": {"file": ("avatar.png", data, "image/png")}}


async def room_info(app, r: dict) -> None:
    ui, api, path = app.ui, app.api, f"/rooms/{r['id']}"
    box = ft.Column(spacing=14, tight=True, horizontal_alignment=ft.CrossAxisAlignment.STRETCH)

    async def reload():
        v = await api("GET", path)
        app.put(v)
        draw(v)
        if theme.mounted(box):
            box.update()

    def call(method, tail="", body=None):
        async def go():
            await api(method, path + tail, body)
            await reload()
        return go

    async def photo():
        if data := await _pick_photo(app):
            await api("PUT", path + "/avatar", **_form(data))
            await reload()

    async def leave(kind):
        ask = ("Удалить чат? Переписка пропадёт у всех", "Удалить") if kind == "delete" else ("Выйти из чата?", "Выйти")
        if await ui.confirm(*ask):
            await (api("DELETE", path) if kind == "delete" else api("POST", path + "/leave"))
            close()
            app.gone(r["id"])

    def draw(v):
        owner, dialog, personal, pending = v["role"] == "godfather", v["is_dialog"], v["is_direct"], v["pending_invite"]

        async def rename(name):
            await (api("PATCH", path + "/me", {"title": name}) if dialog else api("PATCH", path, {"name": name}))
            await reload()
        links = []
        if dialog:
            shown = app.name_of(v["peer"], v)
            links.append(button("Переименовать", lambda _e: ui.ask("Название чата", rename, hint=shown, value="" if v["title"] == shown else v["title"], required=False, limit=64), "plain"))
        elif owner and not personal:
            links.append(button("Переименовать", lambda _e: ui.ask("Название", rename, value=v["name"] or "", limit=64), "plain"))
        if dialog or owner:
            links.append(button("Сменить картинку" if v["own_avatar"] else "Поставить картинку", ui.on(photo), "plain"))
            if v["own_avatar"]:
                links.append(button("Убрать картинку", ui.on(call("DELETE", "/avatar")), "plain"))
        head: list[ft.Control] = [text(app.title(v), 19)]
        if (dialog or pending) and v["peer"] and app.title(v) != v["peer"]:
            head.append(text(f"Логин: {v['peer']}", 14, c("muted")))
        head += links + ([text("Название и картинку видите только вы", 14, c("muted"))] if dialog else [])
        out: list[ft.Control] = [ft.Row([ft.Container(app.room_avatar(v, 72), shadow=block(3), margin=ft.Margin.only(right=4, bottom=4)), ft.Column(head, spacing=0, tight=True, expand=True)],
                                        spacing=16, vertical_alignment=ft.CrossAxisAlignment.START)]
        if not (dialog or personal or pending):
            out.append(ft.Row([text(v["code"], 21, expand=True), button("Код", ui.on(ui.copy, v["code"], "Код скопирован"), small=True),
                               button("Ссылка", ui.on(ui.copy, f"{api.server}/room/{v['code']}", "Ссылка скопирована"), small=True)], spacing=8))
            if owner:
                out.append(check("Вход по коду", "Если выключить, новые люди не войдут", v["is_open"], _toggle(ui, lambda on: api("PATCH", path, {"is_open": on}))))
        if not (dialog or personal):
            out.append(ft.Container(text("Участники", 15, caps=True), padding=ft.Padding.only(bottom=6), border=only(bottom=True)))
            for m in v["member_list"]:
                login, own_name = m["login"], v["names"].get(m["login"])
                note = " ".join(filter(None, [own_name and login, login == app.me and "вы", m["role"] == "invited" and "приглашён"]))
                row = [app.face(login, v["avatars"].get(login), 32, own_name or login), ft.Column([text(own_name or login, one=True)] + ([text(note, 14, c("muted"), one=True)] if note else []), spacing=0, tight=True, expand=True)]
                if owner and login != app.me and not pending:
                    async def drop(login=login):
                        if await ui.confirm(f"Убрать {login} из комнаты?", "Убрать"):
                            await call("DELETE", f"/members/{login}")()
                    row.append(icon_button("close", f"Убрать {login}", ui.on(drop)))
                out.append(ft.Row(row, spacing=12))
            if owner and not pending:
                async def add(login):
                    await call("POST", "/members", {"login": login})()
                out.append(ft.Row([button("Добавить участника", lambda _e: ui.ask("Добавить участника", add, hint="Логин", yes="Добавить", limit=32))]))
            if v["members"] == 2 and not v["dialog_proposed_by"]:
                out.append(ft.Row([button("Предложить диалог", ui.on(call("POST", "/dialog", {"action": "propose"})), expand=True)]))
        if dialog:
            out.append(ft.Row([button("Сделать обычной комнатой", ui.on(call("POST", "/dialog", {"action": "disable"})), expand=True)]))
        if not personal:
            out.append(ft.Row([button("Удалить чат" if owner else "Выйти из чата", ui.on(leave, "delete" if owner else "leave"), "danger", expand=True)]))
        box.controls = out
    await reload()
    close = ui.modal("О чате", [box])


def _toggle(ui, change: Callable) -> Callable:
    """Галочка, которую хранит сервер: об ошибке скажем, и она вернётся как была."""
    async def go(on):
        try:
            await change(on)
        except ApiError as e:
            ui.toast(str(e))
            raise
    return go


# Настройки

async def settings(app) -> None:
    ui, api = app.ui, app.api
    me = await api("GET", "/me")
    head = ft.Container()

    def draw_head():
        async def rename(name):
            app.name = (await api("PATCH", "/me", {"name": name}))["name"]
            changed()

        async def photo():
            if data := await _pick_photo(app):
                app.avatar = (await api("PUT", "/me/avatar", **_form(data)))["avatar_rev"]
                changed()

        async def no_photo():
            app.avatar = (await api("DELETE", "/me/avatar"))["avatar_rev"]
            changed()
        shown = app.name or app.me
        links = [button("Сменить имя" if app.name else "Задать имя", lambda _e: ui.ask("Имя", rename, hint=app.me, value=app.name or "", limit=32, required=False), "plain"),
                 button("Сменить фото" if app.avatar else "Поставить фото", ui.on(photo), "plain")] + ([button("Убрать фото", ui.on(no_photo), "plain")] if app.avatar else [])
        head.content = ft.Row([ft.Container(app.face(app.me, app.avatar, 72, shown), shadow=block(3), margin=ft.Margin.only(right=4, bottom=4), on_click=ui.on(photo), tooltip="Выбрать фото"),
                               ft.Column([text(shown, 19)] + ([text(f"Логин: {app.me}", 14, c("muted"))] if app.name else []) + links, spacing=0, tight=True, expand=True)],
                              spacing=16, vertical_alignment=ft.CrossAxisAlignment.START)

    def changed():
        draw_head()
        head.update()
        app.draw_badge()
    draw_head()

    async def others():
        if await ui.confirm("Выйти на других устройствах?", "Выйти", "Здесь вы останетесь в аккаунте, на остальных нужно будет войти заново.", "primary"):
            await api("POST", "/auth/logout-others")
            ui.toast("На других устройствах вы вышли")

    async def out():
        close()
        await app.on_logout()
    close = ui.modal("Настройки", [
        head,
        check("Уведомления", "Когда окно МЫСа не на переднем плане", prefs.notify(), prefs.save_notify),
        check("Отметки о прочтении", "Собеседник в диалоге видит, что вы прочитали сообщение", me["share_read"], _toggle(ui, lambda on: api("PATCH", "/me", {"share_read": on}))),
        check("Показывать, когда я в сети", "Только собеседникам в диалогах", me["share_online"], _toggle(ui, lambda on: api("PATCH", "/me", {"share_online": on}))),
        app.vault_panel(),
        ft.Row([button("Сменить пароль", lambda _e: _change_password(app), expand=True)]),
        ft.Row([button("Выйти на других устройствах", ui.on(others), expand=True)]),
        ft.Row([button("Выйти из аккаунта", ui.on(out), expand=True)]),
    ])


def _change_password(app) -> None:
    ui = app.ui
    now, new, again = (field(password=True, can_reveal_password=True, autofocus=i == 0) for i in range(3))

    async def go():
        if new.value != again.value:
            return ui.toast("Новые пароли не совпадают")
        await app.api("POST", "/me/password", {"current": now.value or "", "new": new.value or ""})
        close()
        ui.toast("Пароль изменён")
    again.on_submit = ui.on(go)
    close = ui.modal("Смена пароля", [
        _labelled("Текущий пароль", now), _labelled("Новый пароль", new, "от 4 символов"), _labelled("Новый пароль ещё раз", again),
        text("На других устройствах нужно будет войти заново. Восстановить забытый пароль не получится.", 14, c("muted")),
        _actions(button("Сменить пароль", ui.on(go), "primary"))])


# Опрос, GIF, отложенные

def new_poll(app, done: Callable) -> None:
    question = field("Вопрос", autofocus=True, max_length=300, counter="")
    options = ft.Column(spacing=8, tight=True, horizontal_alignment=ft.CrossAxisAlignment.STRETCH)
    multiple = [False]

    def add():
        n = len(options.controls) + 1
        if n <= 10:
            options.controls.append(field(f"Вариант {n}", max_length=100, counter="", on_change=grow))

    def grow(_e):  # новое поле появляется само
        if options.controls[-1].value:
            add()
            options.update()

    def go():
        texts = [v for f in options.controls if (v := (f.value or "").strip())]
        if not (question.value or "").strip() or len(texts) < 2:
            return app.ui.toast("Нужен вопрос и хотя бы два варианта")
        close()
        done({"question": question.value.strip(), "options": texts, "multiple": multiple[0]})
    add()
    add()
    close = app.ui.modal("Опрос", [question, options, check("Можно выбрать несколько", "", False, lambda v: multiple.__setitem__(0, v)), _actions(button("Отправить", app.ui.on(go), "primary"))])


async def gifs(app, done: Callable) -> None:
    grid = ft.Row(wrap=True, spacing=8, run_spacing=8)

    async def load():
        items = (await app.api("GET", "/gifs"))["gifs"]
        grid.controls = [cell(g) for g in items] or [text("Пока пусто. Загрузите GIF с устройства или добавьте из переписки через меню сообщения.", color=c("muted"))]
        if theme.mounted(grid):
            grid.update()

    def cell(g):
        def send(_e):
            close()
            done(g["id"])

        async def drop():
            await app.api("DELETE", f"/gifs/{g['id']}")
            await load()
        pic = ft.Container(text(g["name"], 13, c("muted"), text_align=ft.TextAlign.CENTER, max_lines=3), width=122, height=122, bgcolor=c("paper-2"), border=edge(), alignment=ft.Alignment.CENTER,
                           clip_behavior=ft.ClipBehavior.HARD_EDGE, on_click=send)
        if not g["mime"].startswith("video/"):
            app.fill(pic, f"/gifs/{g['id']}/file", lambda b: ft.Image(src=b, width=122, height=122, fit=ft.BoxFit.COVER))
        return ft.Stack([pic, ft.Container(icon("close", 14), width=24, height=24, right=0, top=0, bgcolor=c("sheet"), border=edge(), alignment=ft.Alignment.CENTER,
                                           tooltip="Удалить из моих GIF", on_click=app.ui.on(drop))], width=122, height=122)

    async def upload():
        files = await app.ui.files.pick_files(file_type=ft.FilePickerFileType.CUSTOM, allowed_extensions=["gif", "mp4", "webm"])
        if files and files[0].path:
            with open(files[0].path, "rb") as f:
                await app.api("POST", "/gifs/upload", files={"file": (files[0].name, f.read())})
            await load()
    await load()
    close = app.ui.modal("Мои GIF", [grid, _actions(button("Загрузить", app.ui.on(upload)))])


def pick_time(app, title: str, value: datetime | None, done: Callable) -> None:
    at = value or datetime.now().astimezone() + timedelta(hours=1)
    day, clock = field("ДД.ММ.ГГГГ", f"{at:%d.%m.%Y}", expand=True), field("ЧЧ:ММ", f"{at:%H:%M}", width=110, autofocus=True)

    async def go():
        try:
            new = datetime.strptime(f"{(day.value or '').strip()} {(clock.value or '').strip()}", "%d.%m.%Y %H:%M").astimezone()
        except ValueError:
            return app.ui.toast("Введите дату и время, например 31.12.2026 и 18:30")
        if new <= datetime.now().astimezone():
            return app.ui.toast("Это время уже прошло")
        await done(new.astimezone(timezone.utc).isoformat())
        close()
    day.on_submit = clock.on_submit = app.ui.on(go)
    close = app.ui.modal(title, [ft.Row([day, clock], spacing=8), _actions(button("Готово", app.ui.on(go), "primary"))], width=360)


async def scheduled(app, r: dict) -> None:
    box = ft.Column(spacing=10, tight=True, horizontal_alignment=ft.CrossAxisAlignment.STRETCH)

    async def load():
        items = (await app.api("GET", f"/rooms/{r['id']}/scheduled"))["scheduled"]
        box.controls = [row(s) for s in items] or [text("Отложенных сообщений нет.", color=c("muted"))]
        if theme.mounted(box):
            box.update()

    def row(s):
        at = when(s["send_at"])

        async def patch(**body):
            await app.api("PATCH", f"/scheduled/{s['id']}", body)
            await load()

        async def drop():
            await app.api("DELETE", f"/scheduled/{s['id']}")
            await load()
        body = "Опрос" if s["poll"] else s["body"] or ("Вложение" if s["attachments"] else "")
        return ft.Container(ft.Row([
            ft.Column([text(f"{day_name(at)}, {hm(at)}", 14, c("muted")), text(body, max_lines=3, overflow=ft.TextOverflow.ELLIPSIS)], spacing=0, tight=True, expand=True),
            icon_button("clock", "Изменить время", lambda _e: pick_time(app, "Время отправки", at, lambda v: patch(send_at=v))),
            *([] if s["poll"] else [icon_button("edit", "Изменить текст", lambda _e: app.ui.ask("Текст сообщения", lambda v: patch(body=v), value=s["body"]))]),
            icon_button("trash", "Отменить отправку", app.ui.on(drop))], spacing=0), border=only(bottom=True, width=1, color=c("hairline")), padding=ft.Padding.only(bottom=8))
    await load()
    app.ui.modal("Отложенные", [box])


# Просмотр картинок

def viewer(app, m: dict, pics: list[dict], start: dict) -> None:
    at = [pics.index(start)]
    wide, high = (app.page.width or 1180) - 150, (app.page.height or 760) - 70
    stage = ft.Container(expand=True, alignment=ft.Alignment.CENTER)
    count = text("", 15, "#f3f3f1")

    def show():
        a = pics[at[0]]
        count.value = f"{at[0] + 1} из {len(pics)}" if len(pics) > 1 else a["name"]
        stage.content = ft.ProgressRing(width=28, height=28, color="#f3f3f1")
        app.fill(stage, media_path(m, a), lambda b: ft.InteractiveViewer(ft.Container(ft.Image(src=b, fit=ft.BoxFit.CONTAIN), alignment=ft.Alignment.CENTER, width=wide, height=high), max_scale=8, min_scale=1),
                 lambda: text("Файл удалён с сервера", 17, "#f3f3f1"))

    def go(by):
        def run(_e=None):
            at[0] = (at[0] + by) % len(pics)
            show()
            box.update()
        return run

    def close(_e=None):
        app.ui.hide(d)
    white = {"color": "#f3f3f1"}
    side = [icon_button("back", "Назад", go(-1), size=52, **white)] if len(pics) > 1 else []
    box = ft.Container(ft.Column([
        ft.Row([ft.Container(count, expand=True), icon_button("save", "Сохранить", app.ui.on(lambda: app.chat.save(m, pics[at[0]])), **white), icon_button("close", "Закрыть", close, **white)]),
        ft.Row([*side, stage, *([icon_button("next", "Вперёд", go(1), size=52, **white)] if side else [])], expand=True, vertical_alignment=ft.CrossAxisAlignment.STRETCH if not side else ft.CrossAxisAlignment.CENTER)],
        spacing=0), width=(app.page.width or 1180), height=(app.page.height or 760), bgcolor="#f006112a", border_radius=app.ui.corner, padding=ft.Padding.symmetric(horizontal=16, vertical=8))
    d = ft.AlertDialog(content=box, content_padding=0, actions_padding=0, inset_padding=0, bgcolor=ft.Colors.TRANSPARENT, elevation=0, shape=ft.RoundedRectangleBorder(radius=0), barrier_color=ft.Colors.TRANSPARENT, on_dismiss=close)
    show()
    app.ui.show(d)


async def notify(app, r: dict, m: dict) -> None:
    who = "" if r["is_dialog"] else app.name_of(m["sender"], r) + ": "
    await app.ui.notify(r["id"], app.title(r), who + snippet(m))
