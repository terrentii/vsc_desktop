"""Кирпичики интерфейса: значки, кнопки, поля, окна, меню."""

from __future__ import annotations

import asyncio
import contextlib
import inspect
import logging
from collections.abc import Callable

import flet as ft
import flet.canvas as cv
import flet_notifications as fn

from mys_desktop import icons, theme
from mys_desktop.api import ApiError

log = logging.getLogger(__name__)
BOLD = 1.5  # толщина рамок
FADE = 260  # длительность перехода, мс
CORNER = 12  # скругление углов окна
STROKE = 1.7  # толщина линий значков
_density = 1.0  # точек экрана в одном пикселе интерфейса


def c(name: str) -> str:
    return theme.tokens()[name]


def _dots(size: float) -> int:
    return max(1, round(size * _density))


def icon(name: str, size: float = 20, color: str | None = None) -> ft.Control:
    size = round(size)
    return _picture(icons.png(name, _dots(size), max(1, round(STROKE * _density)), color or c("ink")), size)


def _picture(png: bytes, size: int) -> ft.Image:
    """Картинка, нарисованная точка в точку: при целом размере ставим как есть, без размывающего пересчёта."""
    exact = _dots(size) == size * _density
    return ft.Image(src=png, width=size, height=size, filter_quality=ft.FilterQuality.NONE if exact else ft.FilterQuality.MEDIUM)


def text(value: str, size: float = 17, color: str | None = None, *, caps: bool = False, spacing: float | None = None,
         line: float | None = None, one: bool = False, **kw) -> ft.Text:
    """caps — подпись прописными с разрядкой; one — в одну строку с многоточием."""
    if one:
        kw |= {"max_lines": 1, "overflow": ft.TextOverflow.ELLIPSIS, "no_wrap": True}
    em = spacing if spacing is not None else (0.12 if caps else 0.02)
    return ft.Text(value.upper() if caps else value,
                   style=ft.TextStyle(size=size, color=color or c("ink"), letter_spacing=size * em, height=line), **kw)


def heading(value: str, size: float = 15) -> ft.Control:
    side = round(size * 0.72)
    tri = ft.Image(src=icons.corner(_dots(side), c("blue")), width=side, height=side)
    return ft.Row([tri, text(value, size, caps=True)], spacing=8, tight=True)


def edge(width: float = BOLD, color: str | None = None) -> ft.Border:
    return ft.Border.all(width, color or c("ink"))


def only(*, width: float = BOLD, color: str | None = None, **sides) -> ft.Border:
    side = ft.BorderSide(width, color or c("ink"))
    return ft.Border.only(**{k: side for k in sides})


def block(n: float = 4, color: str | None = None) -> ft.BoxShadow:
    return ft.BoxShadow(blur_radius=0, offset=ft.Offset(n, n), color=color or c("ink"))


def refresh(*controls: ft.Control) -> None:
    """Обновить то, что уже на экране; остальное нарисуется, когда туда попадёт."""
    for x in controls:
        if theme.mounted(x):
            x.update()


def button(label: str, on_click: Callable | None, kind: str = "", *, ic: str | None = None, small: bool = False,
           expand=None, tooltip: str | None = None) -> ft.Control:
    """kind: '' | primary | danger | plain | bar (такая же primary, но на тёмной шапке)."""
    if kind == "plain":
        return ft.Container(
            ft.Text(label.upper(), style=ft.TextStyle(size=14, color=c("blue"), letter_spacing=1.7,
                                                      decoration=ft.TextDecoration.UNDERLINE, decoration_color=c("blue"))),
            on_click=on_click, padding=ft.Padding.symmetric(vertical=6), ink=False, tooltip=tooltip)
    fg = {"primary": "#ffffff", "bar": "#ffffff", "danger": c("warn")}.get(kind, c("ink"))
    line = {"danger": c("warn"), "bar": c("bar-ink")}.get(kind, c("ink"))
    depth = 3 if small else 4
    row = ([icon(ic, 16 if kind == "bar" else 20, fg)] if ic else []) + [text(label, 14 if small else 15, fg, caps=True, no_wrap=True)]
    box = ft.Container(
        ft.Row(row, spacing=8, tight=True, alignment=ft.MainAxisAlignment.CENTER),
        height=30 if kind == "bar" else 34 if small else 42, padding=ft.Padding.symmetric(horizontal=12 if small else 18),
        bgcolor=c("fill") if kind in ("primary", "bar") else c("sheet"), border=edge(color=line), shadow=block(depth, line),
        margin=ft.Margin.only(right=depth, bottom=depth), expand=expand, tooltip=tooltip,
        animate=80)

    def sink(n: int) -> None:
        box.margin = ft.Margin.only(left=n, top=n, right=depth - n, bottom=depth - n)
        box.shadow = block(depth - n, line)
        refresh(box)

    async def click(e):
        sink(depth)
        await asyncio.sleep(0.09)  # чтобы быстрый щелчок тоже было видно
        sink(0)
        r = on_click(e)
        if inspect.isawaitable(r):
            await r
    box.on_hover = lambda e: sink(2 if e.data in (True, "true") else 0)
    if on_click:
        box.on_tap_down = lambda _e: sink(depth)
        box.on_click = click
    return box


def icon_button(name: str, label: str, on_click: Callable, *, size: float = 40, height: float | None = None, ic: float = 20,
                color: str | None = None, **kw) -> ft.Container:
    return ft.Container(icon(name, ic, color), width=size, height=height or size, alignment=ft.Alignment.CENTER,
                        on_click=on_click, tooltip=label, **kw)


def field(hint: str = "", value: str = "", *, on_submit: Callable | None = None, size: float = 17, **kw) -> ft.TextField:
    return ft.TextField(
        value=value, hint_text=hint, hint_style=ft.TextStyle(color=c("muted"), size=size), text_style=ft.TextStyle(
            size=size, color=c("ink"), letter_spacing=size * 0.02, font_family=theme.FONT_UI, weight=theme.WEIGHT), bgcolor=c("sheet"), filled=True, fill_color=c("sheet"),
        hover_color=c("sheet"), border_color=c("ink"), focused_border_color=c("blue"), border_width=BOLD, focused_border_width=2.5,
        border_radius=0, cursor_color=c("blue"), selection_color=theme.alpha(c("fill"), 0.35), on_submit=on_submit,
        # Снизу отступ больше: иначе строка ГОСТа сидит ниже середины поля
        **{"content_padding": ft.Padding(12, 10, 12, 14), "dense": True, "text_vertical_align": ft.VerticalAlignment.START, **kw})


def check(label: str, hint: str, value: bool, on_change: Callable) -> ft.Control:
    """Галочка с подписью. on_change(bool) может быть асинхронным и бросить ошибку — тогда вернём как было."""
    mark = ft.Container(width=12, height=12, bgcolor=c("fill"), visible=value)
    box = ft.Container(mark, width=22, height=22, border=edge(), bgcolor=c("sheet"), alignment=ft.Alignment.CENTER)
    row = ft.Container(ft.Row([box, ft.Column([text(label)] + ([text(hint, 14, c("muted"))] if hint else []),
                                              spacing=2, tight=True, expand=True)],
                              spacing=12, vertical_alignment=ft.CrossAxisAlignment.START))

    async def flip(_e):
        mark.visible = not mark.visible
        row.update()
        try:
            r = on_change(mark.visible)
            if inspect.isawaitable(r):
                await r
        except Exception:
            mark.visible = not mark.visible
            row.update()
            raise
    row.on_click = flip
    return row

def _cut(x: str, y: str) -> ft.Control:
    """Стереть угол окна по дуге. Обычная обрезка оставляет край ступеньками, а круг сглаживается."""
    ring = cv.Circle(CORNER if x == "left" else 0, CORNER if y == "top" else 0, CORNER * 1.5,
                     ft.Paint(style=ft.PaintingStyle.STROKE, stroke_width=CORNER, blend_mode=ft.BlendMode.DST_OUT))
    return ft.TransparentPointer(ft.Container(cv.Canvas([ring], width=CORNER, height=CORNER), width=CORNER, height=CORNER,
                                              clip_behavior=ft.ClipBehavior.HARD_EDGE), **{x: 0, y: 0})


class Ui:
    """Окна, меню и сообщения поверх страницы."""

    def __init__(self, page: ft.Page):
        self.page = page
        self.clipboard, self.files, self.urls = ft.Clipboard(), ft.FilePicker(), ft.UrlLauncher()
        self._notes = fn.Notifications(windows_app_name="МЫС", windows_app_user_model_id="ru.soufos.mys")
        page.services.extend([self.clipboard, self.files, self.urls, self._notes])
        global _density
        _density = (page.media and page.media.device_pixel_ratio) or 2
        # Углы скругляем сами: системной рамки нет, а окно под нами прозрачное
        self.screen = ft.Container(expand=True)
        self._shot = ft.Screenshot(self.screen)
        self._layers = ft.Stack([ft.Container(self._shot, left=0, right=0, top=0, bottom=0)], expand=True)
        self._corners = [] if page.web else [_cut(x, y) for x in ("left", "right") for y in ("top", "bottom")]
        # Затемнение под диалогом своё: штатное ложится поверх срезанных углов
        self._shade = ft.Container(left=0, right=0, top=0, bottom=0, bgcolor="#8c06112a", opacity=0, animate_opacity=150, ignore_interactions=True)
        self.frame = ft.Stack([self._layers, self._shade, *self._corners], left=0, right=0, top=0, bottom=0)
        self._changing = asyncio.Lock()
        self._size = ft.Container()  # кнопка «Развернуть» меняет значок
        self._menu: ft.Control | None = None
        self._toast: ft.Control | None = None
        self.dialogs: list[ft.AlertDialog] = []

    async def change(self, fn: Callable[[], None], shift: float = 0) -> None:
        """Сменить экран или тему плавно: прежний вид снимком лежит сверху и тает, при shift ещё и отъезжает вбок."""
        async with self._changing:
            old = None
            if self.screen.content:
                with contextlib.suppress(Exception):  # без снимка обойдёмся, просто сменим сразу
                    old = await asyncio.wait_for(self._shot.capture(pixel_ratio=_density), 1)
            if not old:
                fn()
                return self.page.update()
            move = ft.Animation(FADE, ft.AnimationCurve.EASE_OUT)
            cover = ft.Container(ft.Image(src=old, fit=ft.BoxFit.FILL, gapless_playback=True), left=0, right=0, top=0, bottom=0, opacity=1, offset=ft.Offset(0, 0),
                                 animate_opacity=move, animate_offset=move)
            self._layers.controls.append(cover)
            self.page.update()
            await asyncio.sleep(0.05)  # снимок должен успеть нарисоваться
            try:
                fn()
                self.page.update()
                cover.opacity, cover.offset = 0, ft.Offset(shift, 0)
                cover.update()
                await asyncio.sleep(FADE / 1000)
            finally:
                self._layers.controls.remove(cover)
                self._layers.update()

    def bar(self, title: str, *items: ft.Control) -> ft.Control:
        """Шапка вместо системной: за неё двигают окно, справа кнопки окна."""
        name = ft.Container(ft.Row([ft.Image(src=theme.LOGO, width=24, height=24), text(title, 18, c("bar-ink"), spacing=0.14)], spacing=8),
                            height=44, padding=ft.Padding.only(left=14), bgcolor=c("bar"))
        row: list[ft.Control] = [name, *items]
        if self.page.web:
            name.expand = True
        else:
            row[0] = ft.WindowDragArea(name, expand=True)
            win = self.page.window
            self.draw_size()
            self._size.on_click = lambda _e: setattr(win, "maximized", not win.maximized)
            row += [ft.Container(width=4), ft.Row([self._win("minimize", "Свернуть", lambda _e: setattr(win, "minimized", True)), self._size,
                                                   self._win("close", "Закрыть", self._quit)], spacing=0)]
        return ft.Container(ft.Row(row, spacing=8), height=44, bgcolor=c("bar"), padding=ft.Padding.only(right=14 if self.page.web else 0))

    def _win(self, name: str, label: str, run: Callable | None, box: ft.Container | None = None) -> ft.Container:
        box = box or ft.Container()
        box.content, box.tooltip = icon(name, 16, c("bar-ink")), label
        box.width, box.height, box.alignment, box.bgcolor = 46, 44, ft.Alignment.CENTER, None
        if run:
            box.on_click = run

        def hover(e):
            on = e.data in (True, "true")
            box.bgcolor = (c("warn") if name == "close" else c("bar-raised")) if on else None
            refresh(box)
        box.on_hover = hover
        return box

    async def _quit(self, _e) -> None:
        with contextlib.suppress(RuntimeError):  # связь с окном рвётся раньше, чем придёт ответ
            await self.page.window.close()

    @property
    def corner(self) -> int:
        return 0 if self.page.web or self.page.window.maximized else CORNER

    def draw_size(self) -> None:
        big = self.page.window.maximized
        for cut in self._corners:
            cut.visible = not big
        refresh(self.frame)
        self._win("restore" if big else "maximize", "Вернуть размер" if big else "Развернуть", None, self._size)
        refresh(self._size)

    def on(self, fn: Callable, *args) -> Callable:
        """Обработчик: ошибка сервера становится понятным сообщением, а не тишиной."""
        async def run(_e=None):
            await self.run(fn, *args)
        return run

    async def run(self, fn: Callable, *args):
        try:
            r = fn(*args)
            return await r if inspect.isawaitable(r) else r
        except ApiError as e:
            self.toast(str(e))
        except Exception:
            log.exception("ошибка в %s", getattr(fn, "__name__", fn))
            self.toast("Не получилось. Попробуйте ещё раз")

    def toast(self, value: str) -> None:
        if self._toast in self.page.overlay:
            self.page.overlay.remove(self._toast)
        t = self._toast = ft.Container(
            ft.Container(text(value, 16, c("paper")), bgcolor=c("ink"), padding=ft.Padding.symmetric(horizontal=18, vertical=10),
                         shadow=block(4, c("blue"))), alignment=ft.Alignment.CENTER, left=0, right=0, bottom=90)
        self.page.overlay.append(t)
        self.page.update()

        async def hide():
            await asyncio.sleep(3.5)
            if t in self.page.overlay:
                self.page.overlay.remove(t)
                self.page.update()
        self.page.run_task(hide)

    def show(self, d: ft.AlertDialog) -> None:
        self.dialogs.append(d)
        self._shade.opacity = 1
        self.page.show_dialog(d)
        self.page.update()

    def hide(self, d: ft.AlertDialog) -> None:
        d.open = False
        if d in self.dialogs:
            self.dialogs.remove(d)
        self._shade.opacity = 1 if self.dialogs else 0
        self.page.update()

    def modal(self, title: str, body: list[ft.Control], *, width: float = 440, on_close: Callable | None = None) -> Callable[[], None]:
        """Окно; возвращает функцию «закрыть»."""
        def close(_e=None):
            if d in self.dialogs:
                self.hide(d)
                if on_close:
                    on_close()

        head = ft.Container(ft.Row([heading(title), ft.Container(expand=True), icon_button("close", "Закрыть", close)]),
                            bgcolor=c("paper-2"), border=only(bottom=True), padding=ft.Padding.only(left=20, right=6), height=50)
        box = ft.Container(
            ft.Column([head, ft.Container(ft.Column(body, spacing=14, tight=True, horizontal_alignment=ft.CrossAxisAlignment.STRETCH), padding=20)],
                      spacing=0, tight=True),
            width=width, bgcolor=c("paper"), border=edge(), shadow=block(8, c("fill")), margin=ft.Margin.only(right=8, bottom=8))
        d = ft.AlertDialog(content=box, scrollable=True, content_padding=0, actions_padding=0, inset_padding=20, bgcolor=ft.Colors.TRANSPARENT, elevation=0,
                           shape=ft.RoundedRectangleBorder(radius=0), barrier_color=ft.Colors.TRANSPARENT, on_dismiss=close)
        self.show(d)
        return close

    async def confirm(self, title: str, yes: str = "Удалить", hint: str = "", kind: str = "danger") -> bool:
        done: asyncio.Future = asyncio.get_running_loop().create_future()

        def answer(value):
            if not done.done():
                done.set_result(value)
                close()
        close = self.modal(title, ([text(hint, color=c("muted"))] if hint else []) + [ft.Row([
            button("Отмена", lambda _e: answer(False)), button(yes, lambda _e: answer(True), kind)],
            alignment=ft.MainAxisAlignment.END, spacing=10)], on_close=lambda: answer(False))
        return await done

    def ask(self, title: str, submit: Callable, *, hint: str = "", value: str = "", yes: str = "Готово", limit: int | None = None,
            required: bool = True) -> None:
        """Окно с одним полем; если submit бросит ошибку, окно останется."""
        async def go():
            v = (f.value or "").strip()
            if required and not v:
                return
            await submit(v)
            close()
        f = field(hint, value, autofocus=True, on_submit=self.on(go))
        if limit:
            f.max_length, f.counter = limit, ""
        close = self.modal(title, [f, ft.Row([button(yes, self.on(go), "primary")], alignment=ft.MainAxisAlignment.END)])

    def menu(self, x: float, y: float, items: list) -> None:
        """items: (значок, подпись, действие[, 'danger']) или None."""
        self.close_menu()
        rows = []
        for it in filter(None, items):
            ic, label, run, *kind = it
            rows.append(self._menu_row(ic, label, run, c("warn") if kind else c("ink")))
        if not rows:
            return
        w, h = 250, len(rows) * 40 + 3
        x = max(8, min(x, (self.page.width or 1180) - w - 12))
        y = max(8, min(y, (self.page.height or 760) - h - 12))
        self._menu = ft.Stack([
            ft.GestureDetector(ft.Container(expand=True), on_tap=self.close_menu, on_secondary_tap=self.close_menu,
                               left=0, right=0, top=0, bottom=0),
            ft.Container(ft.Column(rows, spacing=0, tight=True), width=w, left=x, top=y, bgcolor=c("sheet"), border=edge(), shadow=block()),
        ], expand=True)
        self.page.overlay.append(self._menu)
        self.page.update()

    def _menu_row(self, ic, label, run, color) -> ft.Control:
        row = ft.Container(height=40, padding=ft.Padding.symmetric(horizontal=14))

        def paint(on):
            fg = c("paper") if on else color
            row.bgcolor = c("ink") if on else None
            row.content = ft.Row([icon(ic, 18, fg), text(label, 16, fg)], spacing=12)

        async def click(_e):
            self.close_menu()
            await self.run(run)

        def hover(e):
            paint(e.data in (True, "true"))
            refresh(row)
        paint(False)
        row.on_click, row.on_hover = click, hover
        return row

    def close_menu(self, _e=None) -> bool:
        if self._menu is None:
            return False
        if self._menu in self.page.overlay:
            self.page.overlay.remove(self._menu)
        self._menu = None
        self.page.update()
        return True

    async def notify(self, key: int, title: str, body: str) -> None:
        try:
            await self._notes.show(key % 2 ** 31, title=title, body=body)
        except Exception as e:  # уведомление не должно мешать переписке
            log.warning("уведомление не показано: %s", e)

    async def copy(self, value: str, done: str = "Скопировано") -> None:
        await self.clipboard.set(value)
        self.toast(done)
