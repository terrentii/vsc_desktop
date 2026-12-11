"""Лента сообщений — «строки журнала», паритет с веб-версией
(перенос ``mys_ui.widgets.chat_view``).

Строка: имя автора жирным (своё — кобальтом), рядом mono-время в веб-формате,
пометка недоставленного; ниже цитата ответа и содержимое. Содержимое: текст с
```код```-блоками («//// CODE» + «КОПИРОВАТЬ»), инлайн-картинка или файл.
Действия «ОТВЕТИТЬ / ИЗМЕНИТЬ / УДАЛИТЬ» — у наведённой строки, только «Центр».

Чистые функции форматирования (_fmt_when, _display_text, _split_segments)
перенесены без изменений.
"""

from __future__ import annotations

import base64
import datetime as _dt
import re

import flet as ft

from mys_flet import theme
from mys_flet.widgets.brutal import BrutalButton

_CODE_FENCE_RE = re.compile(r"```([\s\S]*?)```")
_MONTHS = ["янв", "фев", "мар", "апр", "май", "июн",
           "июл", "авг", "сен", "окт", "ноя", "дек"]
_MAX_IMAGE_H = 420


def _split_segments(text: str) -> list[tuple[bool, str]]:
    """Разбить текст на чередующиеся (is_code, text) сегменты по ```фенсам```."""
    segments: list[tuple[bool, str]] = []
    pos = 0
    for m in _CODE_FENCE_RE.finditer(text):
        if m.start() > pos:
            segments.append((False, text[pos:m.start()]))
        segments.append((True, m.group(1)))
        pos = m.end()
    if pos < len(text):
        segments.append((False, text[pos:]))
    return segments or [(False, text)]


def _fmt_when(epoch) -> str:
    """«сегодня 15:27» / «вчера 15:27» / «13 май 15:27» — локальное время."""
    if not epoch:
        return ""
    try:
        d = _dt.datetime.fromtimestamp(float(epoch))
    except (TypeError, ValueError, OSError, OverflowError):
        return ""
    time_str = d.strftime("%H:%M")
    today = _dt.date.today()
    if d.date() == today:
        return f"сегодня {time_str}"
    if (today - d.date()).days == 1:
        return f"вчера {time_str}"
    return f"{d.day} {_MONTHS[d.month - 1]} {time_str}"


def _fmt_size(n: int) -> str:
    if n >= 1024 * 1024:
        return f"{n / (1024 * 1024):.1f} МБ"
    if n >= 1024:
        return f"{n / 1024:.0f} КБ"
    return f"{n} Б"


def _display_text(m: dict) -> str:
    kind = m.get("kind")
    filename = m.get("filename") or "файл"
    if kind == "image":
        if m["body"] is None:
            return f"🖼 {filename} — загрузка…"
        return f"🖼 {filename} ({_fmt_size(len(m['body']))})"
    if kind == "file":
        if m["body"] is None:
            return f"📎 {filename} — нажмите, чтобы загрузить"
        return f"📎 {filename} ({_fmt_size(len(m['body']))})"
    return m["body"].decode("utf-8", "replace") if m["body"] is not None else ""


class ChatView:
    """Колбэки: on_media_fetch(id), on_reply(id), on_edit(id), on_delete(id),
    on_save_file(filename, body)."""

    def __init__(self, *, on_media_fetch, on_reply, on_edit, on_delete, on_save_file):
        self._cb = dict(fetch=on_media_fetch, reply=on_reply, edit=on_edit,
                        delete=on_delete, save=on_save_file)
        self.actions_enabled = False
        self.dialog_mode = False
        self.peer_read = 0
        self.rows: list[dict] = []  # отображаемые строки (для тестов/поиска)
        self.list = ft.ListView(expand=True, spacing=0, auto_scroll=True,
                                padding=ft.Padding.symmetric(vertical=4))
        self.ctl = ft.Container(content=self.list, expand=True, bgcolor=theme.tokens()["bg"])

    def count(self) -> int:
        return len(self.rows)

    def clear(self) -> None:
        self.rows = []
        self.list.controls = []

    def show_messages(self, messages: list[dict], *, peer_label: str = "Собеседник",
                      own_label: str = "я", own_sender: str | None = None,
                      dialog: bool = False, peer_read: int | None = None) -> None:
        """``own_sender`` — логин «Центра»: свои сообщения из веба — как свои."""
        self.dialog_mode = dialog
        self.peer_read = int(peer_read or 0)
        rows = []
        for m in messages:
            own = m["direction"] == "out" or (
                own_sender is not None and m.get("sender") == own_sender)
            rows.append(dict(
                text=_display_text(m), direction="out" if own else m["direction"],
                author=own_label if own else (m.get("sender") or peer_label),
                when=_fmt_when(m.get("sent_at") or m.get("received_at")),
                kind=m.get("kind", "text"), id=m.get("id"), wire=m.get("wire_seq"),
                reply_author=m.get("reply_author"), reply_snippet=m.get("reply_snippet"),
                status=m.get("status"), body=m["body"], filename=m.get("filename"),
            ))
        self.rows = rows
        self.list.controls = [self._row(r) for r in rows]

    def set_peer_read(self, wire_id: int | None) -> None:
        self.peer_read = int(wire_id or 0)

    # --- строка журнала ------------------------------------------------------

    def _actions_for(self, r: dict) -> list[str]:
        if not self.actions_enabled or r["wire"] is None:
            return []
        actions = ["ОТВЕТИТЬ"]
        if r["direction"] == "out" and r["kind"] == "text":
            actions += ["ИЗМЕНИТЬ", "УДАЛИТЬ"]
        elif r["direction"] == "out":
            actions += ["УДАЛИТЬ"]  # вложения: тело не редактируется
        return actions

    def _row(self, r: dict) -> ft.Control:
        t = theme.tokens()
        own = r["direction"] == "out"
        # Имя, время и пометка — одним Text со span-ами: разные размеры шрифта
        # стоят на общей базовой линии, а не центрируются по высоте.
        spans = [ft.TextSpan(r["author"], ft.TextStyle(
            size=19, weight=ft.FontWeight.W_700, color=t["accent"] if own else t["text"]))]
        if r["when"]:
            spans.append(ft.TextSpan("   " + r["when"], theme.mono(color=t["text2"])))
        if own and r["status"] in ("pending", "failed"):
            mark = "● НЕ ДОСТАВЛЕНО" if r["status"] == "pending" else "● НЕ ОТПРАВЛЕНО"
            spans.append(ft.TextSpan("   " + mark, theme.mono(color=t["warn"], bold=True)))
        head: list[ft.Control] = [ft.Text(spans=spans, no_wrap=True)]
        # Кнопки действий скрываются прозрачностью, а не visible: место под них
        # занято всегда, и шапка не меняет высоту при наведении.
        actions = ft.Row(spacing=8, opacity=0, disabled=True)
        for name in self._actions_for(r):
            key = {"ОТВЕТИТЬ": "reply", "ИЗМЕНИТЬ": "edit", "УДАЛИТЬ": "delete"}[name]
            actions.controls.append(BrutalButton(
                name, "primary" if key == "reply" else "default", small=True,
                on_click=lambda k=key, mid=r["id"]: self._cb[k](mid)).ctl)
        head += [ft.Container(expand=True), actions]

        body: list[ft.Control] = [ft.Container(
            height=36 if actions.controls else None,  # высота small-кнопки с тенью
            content=ft.Row(head, spacing=12, vertical_alignment=ft.CrossAxisAlignment.CENTER))]
        if r["reply_author"]:
            q = f"↩ {r['reply_author']} — {r['reply_snippet']}" if r["reply_snippet"] else f"↩ {r['reply_author']}"
            body.append(ft.Text(q, style=theme.mono(color=t["text2"]), no_wrap=True,
                                overflow=ft.TextOverflow.ELLIPSIS))
        body.append(self._content(r))
        return ft.Container(
            content=ft.Column(body, spacing=4, tight=True),
            padding=ft.Padding.symmetric(horizontal=20, vertical=10),
            border=ft.Border.only(bottom=ft.BorderSide(1, t["border2"])),
            on_hover=(lambda e, a=actions: self._hover(e, a)) if actions.controls else None,
        )

    def _hover(self, e, actions: ft.Row) -> None:
        actions.opacity = 1 if e.data else 0
        actions.disabled = not e.data  # невидимые кнопки не нажимаются
        actions.update()

    def _content(self, r: dict) -> ft.Control:
        t = theme.tokens()
        if r["kind"] == "image" and r["body"] is not None:
            return ft.Container(
                border=ft.Border.all(1, t["border2"]), padding=ft.Padding.all(4),
                content=ft.Image(src=base64.b64encode(r["body"]).decode("ascii"),
                                 height=_MAX_IMAGE_H, fit=ft.BoxFit.CONTAIN),
                tooltip=r["filename"] or None,
            )
        if r["kind"] == "file":
            return ft.Container(
                content=ft.Text(r["text"], size=theme.FS_BODY, weight=ft.FontWeight.W_600, color=t["text"]),
                bgcolor=t["surface"], border=ft.Border.all(1, t["border2"]),
                padding=ft.Padding.symmetric(horizontal=12, vertical=8),
                on_click=lambda _e: self._file_clicked(r),
            )
        parts: list[ft.Control] = []
        for is_code, text in _split_segments(r["text"]):
            if not is_code:
                if text.strip():
                    parts.append(ft.Text(text.strip("\n"), size=theme.FS_BODY, weight=ft.FontWeight.W_600, color=t["text"],
                                         selectable=True))
                continue
            parts.append(self._code_block(text))
        return ft.Column(parts or [ft.Text("")], spacing=10, tight=True)

    def _code_block(self, code: str) -> ft.Control:
        t = theme.tokens()

        async def copy():
            await ft.Clipboard().set(code)

        btn = BrutalButton("КОПИРОВАТЬ", small=True,
                           on_click=lambda: self.ctl.page.run_task(copy))
        return ft.Container(
            bgcolor=t["surface3"], border=ft.Border.all(1, t["border2"]),
            content=ft.Column([
                ft.Container(
                    padding=ft.Padding.only(left=13, right=6, top=4, bottom=4),
                    border=ft.Border.only(bottom=ft.BorderSide(1, t["border2"])),
                    content=ft.Row([ft.Text("//// CODE", style=theme.mono(color=t["text2"], bold=True)),
                                    ft.Container(expand=True), btn.ctl],
                                   vertical_alignment=ft.CrossAxisAlignment.CENTER)),
                ft.Container(padding=ft.Padding.all(13),
                             content=ft.Text(code, font_family=theme.FONT_MONO, size=17,
                                             color=t["text"], selectable=True)),
            ], spacing=0, tight=True),
        )

    def _file_clicked(self, r: dict) -> None:
        if r["body"] is None:
            # Тело ещё не докачано (ленивая докачка «Центра») — первый клик
            # запускает докачку; второй (после перерисовки) сохранит файл.
            if r["id"] is not None:
                self._cb["fetch"](r["id"])
            return
        self._cb["save"](r["filename"] or "файл", r["body"])
