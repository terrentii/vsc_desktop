"""Поле ввода: текст, ответ и правка, вложения, голосовые, отложенная отправка."""

from __future__ import annotations

import mimetypes
import os
import tempfile
import time

import flet as ft

from mys_desktop import panels, theme
from mys_desktop.audio import Recorder
from mys_desktop.fmt import duration, size
from mys_desktop.ui import BOLD, block, button, c, check, edge, field, icon, icon_button, only, refresh, text

mimetypes.add_type("audio/webm", ".weba")
VISUAL = ["jpg", "jpeg", "png", "webp", "gif", "bmp", "mp4", "webm", "mov", "mkv", "avi", "m4v"]


class Composer:
    def __init__(self, chat):
        self.chat, self.app, self.ui = chat, chat.app, chat.app.ui
        self.reply_to: dict | None = None
        self.editing: dict | None = None
        self.enabled = True
        self._typed_at = 0.0
        self._rec: Recorder | None = None
        self._value = ""
        self.ctl = ft.Container()
        self.build()

    def build(self) -> None:
        self.input = ft.TextField(
            value=self._value, hint_text="Сообщение…", hint_style=ft.TextStyle(color=c("muted"), size=17), multiline=True, min_lines=1, max_lines=10,
            shift_enter=True, text_style=ft.TextStyle(size=17, color=c("ink"), letter_spacing=0.34, font_family=theme.FONT_UI, weight=theme.WEIGHT), border=ft.InputBorder.NONE, dense=True,
            content_padding=ft.Padding.symmetric(horizontal=14, vertical=13), cursor_color=c("blue"), selection_color=theme.alpha(c("fill"), 0.35),
            on_change=self._changed, on_submit=self.ui.on(self.send), on_paste_files=self._pasted, on_focus=lambda _e: self._ring(True), on_blur=lambda _e: self._ring(False))
        self._frame = ft.Container(self.input, expand=True, bgcolor=c("sheet"), border=edge())
        self._clip = ft.GestureDetector(ft.Container(icon("clip", 80 / 3), width=46, height=46, bgcolor=c("sheet"), border=edge(), alignment=ft.Alignment.CENTER, tooltip="Прикрепить"),
                                        on_tap_down=lambda e: self._attach_menu(e.global_position))
        self._go = ft.Container(height=46, bgcolor=c("fill"), border=edge(), shadow=block(), margin=ft.Margin.only(right=4), alignment=ft.Alignment.CENTER)
        self._go_box = ft.GestureDetector(self._go, on_tap=self.ui.on(self._main), on_secondary_tap_down=self._later_menu)
        self._strip = ft.Container(visible=False)
        self._line = ft.Container(ft.Row([self._clip, self._frame, self._go_box], spacing=10, vertical_alignment=ft.CrossAxisAlignment.END),
                                  padding=ft.Padding.only(left=18, right=18, top=12, bottom=14))
        self.ctl.content = ft.Column([self._strip, self._line], spacing=0, tight=True)
        self.ctl.bgcolor = c("paper") if theme.current_mode() == "light" else c("paper-2")
        self.ctl.border = only(top=True)
        self._draw()

    def _ring(self, on: bool) -> None:
        self._frame.shadow = block(4, c("blue")) if on else None
        refresh(self._frame)

    def _draw(self) -> None:
        typed = bool(self._value.strip()) or self.editing
        name = "check" if self.editing else "send" if typed else "mic"
        self._go.content = ft.Row(([text("Отправить", 15, "#ffffff", caps=True)] if name == "send" else []) + [icon(name, 20 if name != "mic" else 80 / 3, "#ffffff")],
                                  spacing=10, tight=True, alignment=ft.MainAxisAlignment.CENTER)
        self._go.padding = ft.Padding.symmetric(horizontal=18 if name == "send" else 0)
        self._go.width = None if name == "send" else 46
        self._go.tooltip = {"check": "Сохранить", "send": "Отправить. Правая кнопка: отправить позже", "mic": "Голосовое сообщение"}[name]
        self._go.opacity = 1 if self.enabled else 0.5
        m = self.editing or self.reply_to
        self._strip.visible = m is not None
        if m:
            files = m.get("attachments") or []
            title = "Изменить сообщение" if self.editing else self.app.name_of(m["sender"], self.app.room)
            self._strip.content = ft.Row([icon("edit" if self.editing else "reply", 20, c("blue")), ft.Column([
                text(title, 15, c("blue"), one=True), text(m["body"].split("\n")[0] or (files[0]["name"] if files else ""), 15, one=True)], spacing=0, tight=True, expand=True),
                icon_button("close", "Отменить", lambda _e: self.cancel())], spacing=12)
            self._strip.padding = ft.Padding.only(left=18, right=14, top=5, bottom=5)
            self._strip.bgcolor, self._strip.border = c("paper-2"), only(bottom=True, width=1, color=c("hairline"))
        refresh(self._strip, self._go)

    def _set(self, value: str) -> None:
        self._value = self.input.value = value
        refresh(self.input)
        self._draw()

    async def focus(self) -> None:
        if theme.mounted(self.input) and self.enabled:
            await self.input.focus()

    # Состояние

    async def open(self, room_id: int) -> None:
        self.reply_to = self.editing = None
        self._set(self.app.drafts.get(room_id, ""))
        await self.focus()

    def save_draft(self) -> None:
        """Перед уходом из чата."""
        self.drop_recording()
        if self.app.current is not None and not self.editing:
            self.app.drafts[self.app.current] = self._value

    def enable(self, on: bool) -> None:
        self.enabled = on
        self.input.disabled, self.input.hint_text = not on, "Сообщение…" if on else "Приглашение ещё не приняли"
        self._clip.opacity = 1 if on else 0.5
        refresh(self.input, self._clip)
        self._draw()

    async def reply(self, m: dict) -> None:
        if not self.enabled:
            return
        if self.editing:
            self.cancel()
        self.reply_to = m
        self._draw()
        await self.focus()

    async def edit(self, m: dict) -> None:
        self.save_draft()
        self.editing, self.reply_to = m, None
        self._set(m["body"])
        await self.focus()

    def cancel(self) -> bool:
        if self.drop_recording():
            return True
        if not self.editing and not self.reply_to:
            return False
        if self.editing:
            self.editing = None
            self._set(self.app.drafts.get(self.app.current, ""))
        self.reply_to = None
        self._draw()
        return True

    def _take(self) -> dict:
        out = {"body": self._value.strip(), "reply": self.reply_to}
        self.reply_to = None
        self.app.drafts.pop(self.app.current, None)
        self._set("")
        return out

    async def _changed(self, _e) -> None:
        was, self._value = bool(self._value.strip()), self.input.value or ""
        if was != bool(self._value.strip()):
            self._draw()
        if self._value.strip() and self.app.room and self.app.room["is_dialog"] and time.monotonic() - self._typed_at > 2.5:
            self._typed_at = time.monotonic()
            await self.app.api.push({"type": "typing", "room_id": self.app.current})

    async def _main(self) -> None:
        if not self.enabled:
            return
        if self.editing or self._value.strip():
            await self.send()
        else:
            self._start_recording()

    async def send(self, send_at: str | None = None) -> None:
        if not self.enabled or not self._value.strip():
            return
        if m := self.editing:
            if self._value.strip() != m["body"]:
                await self.app.api("POST", f"/messages/{m['id']}/edit", {"body": self._value.strip()})
            self.cancel()
        else:
            self.chat.submit(self._take() | ({"send_at": send_at} if send_at else {}))
        await self.focus()

    def _schedule(self) -> None:
        if not self._value.strip():
            return self.ui.toast("Сначала напишите сообщение")
        panels.pick_time(self.app, "Отправить позже", None, self.send)

    def _later_menu(self, e) -> None:
        if self._value.strip() and not self.editing:
            self.ui.menu(e.global_position.x, e.global_position.y, [("clock", "Отправить позже", self._schedule)])

    # Вложения

    def _attach_menu(self, at) -> None:
        if not self.enabled:
            return
        async def pick(visual: bool):
            kw = {"file_type": ft.FilePickerFileType.CUSTOM, "allowed_extensions": VISUAL} if visual else {}
            files = await self.ui.files.pick_files(allow_multiple=True, **kw)
            self.attach([f.path for f in files if f.path], not visual)
        self.ui.menu(at.x, at.y - 220, [
            ("image", "Фото или видео", lambda: pick(True)), ("file", "Файл", lambda: pick(False)),
            ("gif", "Мои GIF", lambda: panels.gifs(self.app, lambda gid: self.chat.submit({"gif": gid, "reply": self._drop_reply()}))),
            ("poll", "Опрос", lambda: panels.new_poll(self.app, lambda p: self.chat.submit({"poll": p}))),
            ("clock", "Отправить позже", self._schedule)])

    def _drop_reply(self) -> dict | None:
        m, self.reply_to = self.reply_to, None
        self._draw()
        return m

    async def _pasted(self, e) -> None:
        paths = []
        for f in e.files:
            path = os.path.join(tempfile.mkdtemp(prefix="mys-"), os.path.basename(f.name or "") or "Снимок" + (mimetypes.guess_extension(f.mime_type or "") or ".png"))
            with open(path, "wb") as out:
                out.write(f.bytes)
            self.chat.temp.add(path)
            paths.append(path)
        self.attach(paths)

    def attach(self, paths: list[str], as_file: bool = False) -> None:
        """Окно перед отправкой: что уйдёт, подпись, сжимать ли."""
        files = [p for p in paths if os.path.isfile(p) and os.path.getsize(p)]
        if not self.enabled or self.app.current is None or not paths:
            return
        if not files:
            return self.ui.toast("Файл пустой")
        if len(files) > 10:
            files = files[:10]
            self.ui.toast("За раз можно отправить до 10 файлов")
        if self.editing:
            self.cancel()
        raw = [as_file]
        grid = ft.Column(spacing=8, tight=True)
        caption = field("Подпись", self._value, multiline=True, shift_enter=True, min_lines=1, max_lines=5, autofocus=True)

        def photo(p):
            return (mimetypes.guess_type(p)[0] or "").startswith("image/")

        def thumb(p):
            if not photo(p) or os.path.getsize(p) > 20 * 2 ** 20:
                return icon("file", 26, c("blue"))
            with open(p, "rb") as f:
                return ft.Image(src=f.read(), width=48, height=48, fit=ft.BoxFit.COVER, error_content=icon("file", 26, c("blue")))

        def drop(p):
            files.remove(p)
            if files:
                draw()
                grid.update()
            else:
                close()

        def draw():
            grid.controls = [ft.Container(ft.Row([ft.Container(thumb(p), width=48, height=48, alignment=ft.Alignment.CENTER), ft.Column([
                text(os.path.basename(p), one=True), text(size(os.path.getsize(p)), 14, c("muted"))], spacing=0, tight=True, expand=True),
                icon_button("close", "Убрать", lambda _e, p=p: drop(p))], spacing=12), border=edge(), bgcolor=c("sheet"), padding=6) for p in files]

        sent = []

        def go():
            reply = self._take()["reply"]
            sent.append(True)
            self.chat.submit({"body": (caption.value or "").strip(), "files": list(files), "as_file": raw[0], "reply": reply})
            close()

        def closed():
            if not sent:
                self._set(caption.value or "")
        caption.on_submit = self.ui.on(go)
        draw()
        body: list[ft.Control] = [grid]
        if any(map(photo, files)):
            body.append(check("Отправить как файл", "Без сжатия", as_file, lambda v: raw.__setitem__(0, v)))
        body += [caption, ft.Row([button("Отправить", self.ui.on(go), "primary")], alignment=ft.MainAxisAlignment.END)]
        close = self.ui.modal("Отправить", body, on_close=closed)

    # Голосовые

    def _start_recording(self) -> None:
        wave = ft.Row(spacing=2, alignment=ft.MainAxisAlignment.END, height=34, expand=True, vertical_alignment=ft.CrossAxisAlignment.CENTER)
        clock = text("0:00", 15)
        room_for = max(20, int((self.chat.width - 330) / 5))

        def level(p: int):
            wave.controls.append(ft.Container(width=3, height=max(3, 34 * p / 100), bgcolor=c("blue")))
            del wave.controls[:-room_for]
            if self._rec:
                clock.value = duration(self._rec.seconds)
            refresh(wave, clock)
        try:
            self._rec = Recorder(level)
        except RuntimeError as e:
            return self.ui.toast(str(e))
        self.ctl.content.controls[1] = ft.Container(ft.Row([
            icon_button("trash", "Отменить запись", self.ui.on(self.drop_recording), size=46), ft.Container(width=10, height=10, bgcolor=c("warn")), ft.Container(clock, width=46), wave,
            ft.Container(ft.Row([text("Отправить", 15, "#ffffff", caps=True), icon("send", 20, "#ffffff")], spacing=10, tight=True), height=46, padding=ft.Padding.symmetric(horizontal=18),
                         bgcolor=c("fill"), border=edge(BOLD), shadow=block(), margin=ft.Margin.only(right=4), on_click=self.ui.on(self._finish)),
        ], spacing=10), padding=ft.Padding.only(left=18, right=18, top=12, bottom=14))
        refresh(self.ctl)

    def drop_recording(self) -> Recorder | None:
        rec, self._rec = self._rec, None
        if rec:
            rec.stop()
            self.ctl.content.controls[1] = self._line
            refresh(self.ctl)
        return rec

    async def _finish(self) -> None:
        rec = self.drop_recording()
        if rec is None:
            return
        if rec.seconds < 0.7:
            return self.ui.toast("Запись слишком короткая")
        path, voice = await rec.save()
        self.chat.temp.add(path)
        self.chat.submit({"files": [path], "voice": voice, "reply": self._drop_reply()})

    def stop_audio(self) -> None:
        self.drop_recording()
        self.chat.player.stop()
