"""Боковая панель: заголовок + счётчик, список бесед, кнопка нового диалога
(перенос ``mys_ui.widgets.conversation_list``)."""

from __future__ import annotations

import flet as ft

from mys_ui.controller import DECENTRALIZED

from mys_flet import theme
from mys_flet.widgets.brutal import BrutalButton


class ConversationList:
    def __init__(self, *, on_select, on_new, on_join, on_write, on_delete, on_rename):
        t = theme.tokens()
        self._on_select = on_select
        self._on_delete = on_delete
        self._on_rename = on_rename
        self._mode = DECENTRALIZED
        self._selected_id: int | None = None  # переживает repopulate
        self._ids: list[int] = []

        self.title = ft.Text("ДИАЛОГИ", style=theme.mono(17, color=t["text"], bold=True, caps_spacing=0.06))
        self.count = ft.Text("0", style=theme.mono(17, color=t["text2"], bold=True))
        header = ft.Container(
            height=theme.HEADER_H, padding=ft.Padding.symmetric(horizontal=16, vertical=12),
            border=ft.Border.only(bottom=ft.BorderSide(2, t["line"])),
            content=ft.Row([self.title, ft.Container(expand=True), self.count],
                           vertical_alignment=ft.CrossAxisAlignment.CENTER),
        )
        self.list = ft.ListView(expand=True, spacing=0)
        self.btn_new = BrutalButton("+ Новый диалог", "ink", shadow="accent",
                                    on_click=on_new, expand=1)
        self.btn_join = BrutalButton("#", tooltip="Войти в комнату по коду", on_click=on_join,
                                     width=44)
        self.btn_write = BrutalButton("@", tooltip="Написать пользователю по логину",
                                      on_click=on_write, width=44)
        self.btn_join.set_visible(False)
        self.btn_write.set_visible(False)
        self.ctl = ft.Container(
            bgcolor=t["surface2"],
            content=ft.Column(
                [header, self.list,
                 ft.Container(padding=ft.Padding.all(12),
                              content=ft.Row([self.btn_new.ctl, self.btn_join.ctl,
                                              self.btn_write.ctl], spacing=8))],
                spacing=0, expand=True),
        )

    def set_mode(self, mode: str) -> None:
        if mode != self._mode:
            self._selected_id = None  # выбор не переносится между режимами
        self._mode = mode
        self.title.value = "КАНАЛЫ" if mode == DECENTRALIZED else "КОМНАТЫ"
        self.btn_new.set_text("+ НОВЫЙ КАНАЛ" if mode == DECENTRALIZED else "+ КОМНАТА")
        self.btn_join.set_visible(mode != DECENTRALIZED)
        self.btn_write.set_visible(mode != DECENTRALIZED)

    def populate(self, conversations: list[dict]) -> None:
        # Приглашения в диалог — первыми, затем «Избранное»; сортировка стабильная.
        conversations = sorted(
            conversations,
            key=lambda c: 0 if c.get("invited") else (1 if c.get("title") == "Избранное" else 2),
        )
        self._rows = conversations
        self._ids = [c["id"] for c in conversations]
        self._render()
        self.count.value = str(len(conversations))

    def _render(self) -> None:
        t = theme.tokens()
        items = []
        for c in self._rows:
            title = c["title"] or f"Диалог {c['id']}"
            text = (f"{title}  · приглашение" if c.get("invited")
                    else (f"{title}  · черновик" if c.get("draft") else title))
            active = c["id"] == self._selected_id
            row = [ft.Text(text, size=22, weight=ft.FontWeight.W_600, font_family=theme.FONT_UI, no_wrap=True,
                           overflow=ft.TextOverflow.ELLIPSIS, expand=True,
                           color="#ffffff" if active else t["text"])]
            if c.get("central"):
                from mys_flet.widgets.avatar import avatar
                row.insert(0, avatar(c.get("avatar"), title, 34))
            items.append(ft.Container(
                content=ft.Row(row, spacing=10, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                tooltip=title,
                padding=ft.Padding.symmetric(horizontal=16, vertical=10),
                bgcolor=t["activeBg"] if active else None,
                border=ft.Border.only(
                    left=ft.BorderSide(3, t["activeEdge"]) if active else None,
                    bottom=ft.BorderSide(1, t["border2"])),
                ink=False, on_click=lambda _e, cid=c["id"]: self._clicked(cid),
                on_long_press=lambda _e, cid=c["id"]: self._menu(cid),
                on_hover=(None if active else self._hover),
                data=c["id"],
            ))
        if not items:  # пустой список — подсказка вместо пустоты
            items.append(ft.Container(
                padding=ft.Padding.all(20),
                content=ft.Text(
                    "Каналов пока нет.\nНажмите «+ НОВЫЙ КАНАЛ» и введите общую фразу."
                    if self._mode == DECENTRALIZED else
                    "Комнат пока нет.\nСоздайте комнату, войдите по коду «#» или напишите пользователю «@».",
                    size=17, weight=ft.FontWeight.W_600, color=t["text2"])))
        self.list.controls = items

    def _hover(self, e) -> None:
        e.control.bgcolor = theme.tokens()["surface3"] if e.data else None
        e.control.update()

    def ids(self) -> list[int]:
        """Беседы в порядке списка (для перехода Alt+↑/↓)."""
        return list(self._ids)

    def select(self, conversation_id: int | None) -> None:
        """Программно отметить выбранную беседу (или сбросить, None)."""
        self._selected_id = conversation_id
        if hasattr(self, "_rows"):
            self._render()

    def _clicked(self, conversation_id: int) -> None:
        self.select(conversation_id)
        self._on_select(conversation_id)

    def _menu(self, conversation_id: int) -> None:
        """Контекстное меню беседы: переименовать (P2P, локально) / удалить."""
        page = self.ctl.page
        t = theme.tokens()

        def act(fn):
            page.pop_dialog()
            fn(conversation_id)
        items = []
        if self._mode == DECENTRALIZED:
            items.append(ft.ListTile(title=ft.Text("Переименовать"), on_click=lambda _e: act(self._on_rename)))
        items.append(ft.ListTile(title=ft.Text("Удалить диалог", color=t["warn"]),
                                 on_click=lambda _e: act(self._on_delete)))
        page.show_dialog(ft.AlertDialog(
            content=ft.Column(items, tight=True, spacing=0), bgcolor=t["surface"],
            content_padding=ft.Padding.all(0),
            shape=ft.RoundedRectangleBorder(radius=0, side=ft.BorderSide(2, t["line"]))))
