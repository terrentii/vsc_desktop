"""Строка ввода: «ответ на…», поле (до 6 строк), «Файл», «Отправить»
(перенос ``mys_ui.widgets.message_input``).

Enter — отправить, Shift+Enter — перенос строки (``shift_enter``)."""

from __future__ import annotations

import flet as ft

from mys_flet import theme
from mys_flet.widgets.brutal import BrutalButton, field


class MessageInput:
    """Колбэки: on_submit(text), on_attach(), on_reply_cancel(), on_typed(text)."""

    def __init__(self, *, on_submit, on_attach, on_reply_cancel, on_typed):
        t = theme.tokens()
        self._on_submit = on_submit
        self._on_reply_cancel = on_reply_cancel
        self._on_typed = on_typed
        self._programmatic = False
        self.field = field(hint="Сообщение…", multiline=True, expand=True, size=theme.FS_BODY,
                           on_change=self._changed)
        self.field.on_submit = lambda _e: self._submit()
        self._reply_label = ft.Text("", style=theme.mono(color=t["text2"], bold=True), expand=True,
                                    no_wrap=True, overflow=ft.TextOverflow.ELLIPSIS)
        self._reply_bar = ft.Row(
            [self._reply_label,
             ft.Container(content=ft.Text("✕", style=theme.mono(16, color=t["text2"], bold=True)),
                          border=ft.Border.all(1, t["border2"]), bgcolor=t["surface"],
                          padding=ft.Padding.symmetric(horizontal=8, vertical=2),
                          tooltip="Отменить ответ (Esc)", on_click=lambda _e: self.clear_reply())],
            visible=False, vertical_alignment=ft.CrossAxisAlignment.CENTER)
        self.btn_attach = BrutalButton("Файл", on_click=on_attach,
                                       tooltip="Отправить файл")
        self.btn_send = BrutalButton("Отправить", "primary", on_click=self._submit)
        self.ctl = ft.Container(
            bgcolor=t["surface"], border=ft.Border.only(top=ft.BorderSide(2, t["line"])),
            padding=ft.Padding.symmetric(horizontal=16, vertical=10),
            content=ft.Column([
                self._reply_bar,
                ft.Row([self.btn_attach.ctl, self.field, self.btn_send.ctl], spacing=10,
                       vertical_alignment=ft.CrossAxisAlignment.END),
            ], spacing=8, tight=True),
        )

    def text(self) -> str:
        return self.field.value or ""

    def set_text(self, text: str) -> None:
        """Подставить текст (черновик) без сигнала «печатает»."""
        self.field.value = text

    def set_enabled(self, enabled: bool) -> None:
        self.ctl.disabled = not enabled

    def _changed(self, _e) -> None:
        if self.field.value:
            self._on_typed(self.field.value)

    def set_reply(self, author: str, snippet: str) -> None:
        text = f"↩ Ответ {author}"
        if snippet:
            text += f": {snippet}"
        self._reply_label.value = text
        self._reply_bar.visible = True

    def clear_reply(self) -> None:
        if self._reply_bar.visible:
            self._reply_bar.visible = False
            self._reply_label.value = ""
            self._on_reply_cancel()

    def _submit(self) -> None:
        text = (self.field.value or "").strip()
        if not text:
            return
        self.set_text("")
        self._on_submit(text)
