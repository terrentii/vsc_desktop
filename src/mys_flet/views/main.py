"""Главное окно: панель инструментов, список/чат, статус-бар
(перенос ``mys_ui.windows.main_window.MainWindow``).

Логика перенесена метод в метод: те же вызовы контроллера, те же фоновые потоки
и тексты. Отличия только во фреймворке:
- Qt-сигналы мостов (_CentralBridge/_P2PBridge) → ``UiBridge.signal``: колбэк из
  фонового потока выполняется в UI-контексте страницы;
- модальные ``exec()`` → колбэки результата (``mys_flet.dialogs``);
- QStackedWidget «пусто / чат / плашка P2P» → видимость трёх контейнеров.
"""

from __future__ import annotations

import mimetypes
import os
import threading
import time

import flet as ft

from mys_centralized.errors import CentralizedError
from mys_decentralized import filetransfer
from mys_ui.controller import CENTRALIZED, DECENTRALIZED

from mys_flet import dialogs, prefs, theme
from mys_flet.bridge import UiBridge
from mys_flet.widgets.brutal import BrutalButton
from mys_flet.widgets.chat_view import ChatView
from mys_flet.widgets.conversation_list import ConversationList
from mys_flet.widgets.message_input import MessageInput
from mys_flet.widgets.p2p_banner import P2POfflineBanner
from mys_flet.widgets.top_bar import TopBar

# Единый лимит ожидания пира (новый канал и реконнект) — 5 минут; используется и
# для реального таймаута сервиса, и для обратного отсчёта в P2POfflineBanner.
_P2P_TIMEOUT_S = 300


class MainView:
    def __init__(self, page: ft.Page, controller, *, on_lock):
        self.page = page
        self._c = controller
        self._on_lock = on_lock
        self._current: int | None = None
        self._reply: dict | None = None
        self._drafts: dict[int, str] = {}
        self._central_error: str | None = None
        self._central_state: str | None = None
        self._pending_fetches: set[int] = set()
        self._media_fetch_failed: set[int] = set()
        self._avatars: dict[tuple[int, int], bytes | None] = {}
        self._avatar_loading: set[tuple[int, int]] = set()
        self._peer_typing_until = 0.0
        self._last_typing_sent = 0.0
        self._read_sent: dict[int, int] = {}
        self._app_active = True
        self._p2p_online: dict[int, bool] = {}
        self._p2p_direct: dict[int, str] = {}
        self._p2p_connecting: dict[int, float] = {}
        self._p2p_banner_dismissed_for: int | None = None
        self._bridge = UiBridge(page)
        self._picker = ft.FilePicker()

        self.top = TopBar(on_mode=self._on_mode, on_settings=self._open_settings,
                          on_lock=self._on_lock, on_login=self._central_login)
        self.conversations = ConversationList(
            on_select=self._on_select, on_new=self._on_new, on_join=self._on_join,
            on_write=self._on_write_user, on_delete=self._on_delete_conversation,
            on_rename=self._on_rename_conversation)
        self.chat = ChatView(
            on_media_fetch=self._on_media_fetch_requested, on_reply=self._on_reply_requested,
            on_edit=self._on_edit_requested, on_delete=self._on_delete_requested,
            on_save_file=self._save_file)
        self.input = MessageInput(
            on_submit=self._on_send, on_attach=self._pick_file,
            on_reply_cancel=self._on_reply_cancelled, on_typed=self._on_input_typed)
        self.p2p_banner = P2POfflineBanner(
            on_reconnect=self._on_p2p_reconnect_requested,
            on_read_history=self._on_p2p_read_history_requested)

        t = theme.tokens()
        sidebar = ft.Container(content=self.conversations.ctl, width=294)
        divider = ft.Container(width=3, bgcolor=t["accent"])  # кобальтовый разделитель
        self.ctl = ft.Column(
            [self.top.ctl,
             ft.Row([sidebar, divider, self._build_chat_pane()], spacing=0, expand=True,
                    vertical_alignment=ft.CrossAxisAlignment.STRETCH),
             self._build_status_bar()],
            spacing=0, expand=True)

        # Мосты real-time: колбэки сервисов приходят из фоновых потоков.
        self._c.add_central_observer(
            on_message=self._bridge.signal(self._on_central_message),
            on_state_change=self._bridge.signal(self._on_central_state),
            on_error=lambda exc: self._bridge.post(self._on_central_error, str(exc)),
            on_room_event=self._bridge.signal(self._on_room_event),
        )
        self._c.add_p2p_observer(
            on_message=self._bridge.signal(self._on_p2p_message),
            on_state_change=self._bridge.signal(self._on_p2p_state),
            on_error=lambda cid, exc: self._bridge.post(self._on_p2p_error, cid, str(exc)),
        )

        # Восстановить последний режим (P2P/«Центр») — без формы входа при старте.
        saved_mode = prefs.load_mode(self._c.mode)
        if saved_mode != self._c.mode:
            self._c.set_mode(saved_mode)
        self.top.set_mode(self._c.mode)

        self._sync_mode_ui()
        self.refresh_conversations()
        self._try_auto_resume()

    # --- подключение к странице ----------------------------------------------

    def mount(self) -> None:
        """Вызывается после добавления на страницу: сервисы и клавиши."""
        if self._picker not in self.page.services:
            self.page.services.append(self._picker)
        self.page.on_keyboard_event = self._on_key
        self.page.on_app_lifecycle_state_change = self._on_lifecycle

    def _on_lifecycle(self, e) -> None:
        self._app_active = e.state in (ft.AppLifecycleState.RESUME, ft.AppLifecycleState.SHOW)
        if self._app_active:
            self._mark_read_current()

    def _on_key(self, e: ft.KeyboardEvent) -> None:
        """Переход между чатами, как в Telegram Desktop; Esc — закрыть чат."""
        key = e.key
        if e.alt and key == "Arrow Down" or e.ctrl and key in ("Tab", "Page Down") and not e.shift:
            self._step_chat(1)
        elif e.alt and key == "Arrow Up" or e.ctrl and (key == "Page Up" or key == "Tab" and e.shift):
            self._step_chat(-1)
        elif key == "Escape":
            if self.input._reply_bar.visible:
                self.input.clear_reply()
            elif not self.input.text().strip():
                self._close_chat()
        elif key == "Arrow Up" and not (e.alt or e.ctrl or e.shift) and not self.input.text():
            self._edit_last_own()
        else:
            return
        self.page.update()

    # --- сборка UI -------------------------------------------------------------

    def _build_chat_pane(self) -> ft.Control:
        t = theme.tokens()
        self._chat_name = ft.Text("", size=theme.FS_TITLE, weight=ft.FontWeight.W_700, color=t["text"],
                                  no_wrap=True, overflow=ft.TextOverflow.ELLIPSIS)
        self._chat_sub = ft.Text("", style=theme.mono(color=t["text2"], bold=True), selectable=True)
        self._chat_online = ft.Text("", style=theme.mono(bold=True), visible=False)
        self._chat_badge = ft.Container(
            content=ft.Text("", style=theme.mono(color=t["text2"], bold=True)),
            border=ft.Border.all(1, t["border2"]),
            padding=ft.Padding.symmetric(horizontal=10, vertical=5))
        self._btn_room_settings = BrutalButton("Настройки", small=True,
                                               on_click=self._open_room_settings)
        self._chat_avatar = ft.Container(width=52, height=52, visible=False)
        self._chat_header = ft.Container(
            height=theme.HEADER_H, bgcolor=t["surface"],
            border=ft.Border.only(bottom=ft.BorderSide(2, t["line"])),
            padding=ft.Padding.symmetric(horizontal=20, vertical=8), visible=False,
            content=ft.Row([
                self._chat_avatar,
                ft.Column([self._chat_name,
                           ft.Row([self._chat_sub, self._chat_online], spacing=14,
                                  vertical_alignment=ft.CrossAxisAlignment.CENTER)],
                          spacing=2, expand=True, alignment=ft.MainAxisAlignment.CENTER),
                self._chat_badge, self._btn_room_settings.ctl,
            ], spacing=12, vertical_alignment=ft.CrossAxisAlignment.CENTER),
        )

        # плашка «X предлагает диалог / приглашает: Принять — Отклонить»
        self._invite_text = ft.Text("", style=theme.mono(color=t["text"], bold=True), expand=True)
        self._btn_invite_accept = BrutalButton("Принять", "primary", small=True,
                                               on_click=lambda: self._dialog_action("accept"))
        self._btn_invite_decline = BrutalButton("Отклонить", small=True,
                                                on_click=lambda: self._dialog_action("decline"))
        self._invite_bar = ft.Container(
            visible=False, bgcolor=t["accentSoft"],
            border=ft.Border.only(bottom=ft.BorderSide(1, t["border2"])),
            padding=ft.Padding.symmetric(horizontal=20, vertical=8),
            content=ft.Row([self._invite_text, self._btn_invite_accept.ctl,
                            self._btn_invite_decline.ctl], spacing=10,
                           vertical_alignment=ft.CrossAxisAlignment.CENTER))

        # «пусто / чат / плашка P2P»; подсказка зависит от режима (_sync_mode_ui)
        self._empty_hint = ft.Text("", size=18, weight=ft.FontWeight.W_600, color=t["text2"],
                                   text_align=ft.TextAlign.CENTER, width=460)
        self._empty = ft.Container(
            expand=True, alignment=ft.Alignment.CENTER,
            content=ft.Column([
                ft.Image(src=theme.LOGO, height=110, fit=ft.BoxFit.CONTAIN),
                ft.Text("ВЫБЕРИТЕ ДИАЛОГ\nИЛИ НАЧНИТЕ НОВЫЙ",
                        style=theme.mono(24, color=t["text"], bold=True, caps_spacing=0.06),
                        text_align=ft.TextAlign.CENTER),
                self._empty_hint,
            ], spacing=18, tight=True, horizontal_alignment=ft.CrossAxisAlignment.CENTER))
        self._chat_box = ft.Column([self.chat.ctl, self.input.ctl], spacing=0, expand=True,
                                   visible=False)
        self.p2p_banner.ctl.visible = False
        pane = ft.Container(
            expand=True, bgcolor=t["bg"],
            content=ft.Column([self._chat_header, self._invite_bar, self._empty,
                               self._chat_box, self.p2p_banner.ctl], spacing=0, expand=True))
        self._update_chat_header()
        return pane

    def _set_stack(self, index: int) -> None:
        """Аналог QStackedWidget.setCurrentIndex: 0 — пусто, 1 — чат, 2 — плашка P2P."""
        self._empty.visible = index == 0
        self._chat_box.visible = index == 1
        self.p2p_banner.ctl.visible = index == 2
        if index != 2:
            self.p2p_banner.stop()

    def _build_status_bar(self) -> ft.Control:
        t = theme.tokens()
        self._status_text = ft.Text("ГОТОВО", style=theme.mono(color=t["text"], bold=True))
        self._status_mono = ft.Text("", style=theme.mono(color=t["text2"], bold=True))
        dot = ft.Container(width=10, height=10, bgcolor=t["success"], shadow=theme.shadow(2, t["line"]))
        return ft.Container(
            height=34, bgcolor=t["surface2"], border=ft.Border.only(top=ft.BorderSide(2, t["line"])),
            padding=ft.Padding.symmetric(horizontal=16),
            content=ft.Row([dot, ft.Container(width=0), self._status_text,
                            ft.Container(expand=True), self._status_mono],
                           vertical_alignment=ft.CrossAxisAlignment.CENTER))

    def _set_status(self, text: str) -> None:
        self._status_text.value = text.upper()

    # --- режимы ----------------------------------------------------------------

    def _sync_mode_ui(self) -> None:
        mode = self._c.mode
        self.conversations.set_mode(mode)
        account = None
        if mode == CENTRALIZED:
            sess = self._c.central_session()
            account = getattr(sess, "username", None) if sess else None
        self.top.update_status(mode, account=account)
        self._status_mono.value = "P2P · E2E" if mode == DECENTRALIZED else "ЦЕНТР · soufos.ru"
        self._empty_hint.value = (
            "P2P-канал открывается по общей секретной фразе: сервер не видит ни фразу, ни текст."
            if mode == DECENTRALIZED else
            "Комнаты и диалоги синхронизируются с веб-версией soufos.ru.")

    def _on_mode(self, mode: str) -> None:
        prefs.save_mode(mode)
        self._swap_draft(None)
        self._c.set_mode(mode)
        self._current = None
        self.chat.clear()
        self._update_chat_header()
        if (mode == CENTRALIZED and self._c.central_available()
                and self._c.central_session() is None):
            self._central_login()
        self._sync_mode_ui()
        self.refresh_conversations()
        self._set_status(f"Режим: {'Центр' if mode == CENTRALIZED else 'P2P'}")
        self.page.update()

    def _central_login(self) -> None:
        def got(url, username, password, register):
            # Вход + первичный синк занимают секунды — в фоновом потоке.
            self._set_status("Вход…")
            threading.Thread(target=self._login_worker, args=(url, username, password, register),
                             name="mys-central-login", daemon=True).start()
            self.page.update()
        dialogs.central_login_dialog(self.page, got)

    def _login_worker(self, url, username, password, register: bool) -> None:
        ok = self._perform_central_login(url, username, password, register)
        self._bridge.post(self._on_login_finished, ok)

    def _on_login_finished(self, ok: bool) -> None:
        if ok:
            self._sync_mode_ui()
            self.refresh_conversations()
            self._set_status("Вход выполнен")
        else:
            self._set_status("Вход не выполнен")
            dialogs.warn(self.page, "Вход не выполнен", self._central_error or "Ошибка")

    def _perform_central_login(self, url, username, password, register: bool) -> bool:
        """Выполнить вход без UI — возвращает успех. Зовётся из фонового потока."""
        self._central_error = None
        try:
            self._c.central_login(url, username, password, register=register)
        except CentralizedError as exc:
            self._central_error = str(exc)
            return False
        return True

    def _try_auto_resume(self) -> None:
        """При старте восстановить сохранённую сессию «Центра» в фоне."""
        if not self._c.central_available() or self._c.central_session() is not None:
            return
        if not self._c.central_has_saved_session():
            return
        threading.Thread(target=self._resume_worker, name="mys-central-resume",
                         daemon=True).start()

    def _resume_worker(self) -> None:
        ok = False
        try:
            ok = self._c.central_resume() is not None
        except CentralizedError as exc:
            self._central_error = str(exc)
        self._bridge.post(self._on_resumed, ok)

    def _on_resumed(self, ok: bool) -> None:
        if ok and self._c.mode == CENTRALIZED:
            self._sync_mode_ui()
            self.refresh_conversations()

    # --- список бесед ----------------------------------------------------------

    def refresh_conversations(self) -> None:
        rows = self._c.list_conversations()
        if self._c.mode == CENTRALIZED:
            enriched = []
            for row in rows:
                meta = self._c.central_room_meta(row["id"]) or {}
                enriched.append(dict(
                    row, central=True, title=meta.get("title") or row.get("title"),
                    invited=meta.get("role") == "invited",
                    avatar=self._avatar_for(row["id"], meta),
                ))
            rows = enriched
        rows = [dict(r, draft=bool(self._drafts.get(r["id"], "").strip())) for r in rows]
        self.conversations.populate(rows)

    # --- «Центр»: аватарки, диалоги, настройки комнаты --------------------------

    def _avatar_for(self, conversation_id: int, meta: dict) -> bytes | None:
        rev = int(meta.get("avatar_rev") or 0)
        if rev == 0:
            return None
        key = (conversation_id, rev)
        if key in self._avatars:
            return self._avatars[key]
        if key not in self._avatar_loading:
            self._avatar_loading.add(key)

            def work():
                try:
                    self._avatars[key] = self._c.central().avatar(conversation_id)
                except Exception:
                    self._avatars[key] = None
                self._bridge.post(self._on_avatar_ready, conversation_id)

            threading.Thread(target=work, daemon=True).start()
        return None

    def _on_avatar_ready(self, conversation_id: int) -> None:
        self.refresh_conversations()
        if conversation_id == self._current:
            self._update_chat_header()

    def _current_meta(self) -> dict:
        if self._current is None or self._c.mode != CENTRALIZED:
            return {}
        return self._c.central_room_meta(self._current) or {}

    def _open_room_settings(self) -> None:
        # TODO(этап 2): перенос RoomSettingsDialog.
        dialogs.warn(self.page, "Настройки комнаты",
                     "Настройки комнаты ещё переносятся на Flet — пока доступны в Qt-версии.")

    def _dialog_action(self, action: str) -> None:
        conv = self._current
        if conv is None:
            return

        def work():
            try:
                res = self._c.central().room_call(conv, "dialog_action", action)
                self._bridge.post(self._on_room_event, conv,
                                  "room_updated" if res else "room_removed", {})
            except Exception as exc:
                self._bridge.post(self._on_central_error, str(exc))

        threading.Thread(target=work, daemon=True).start()

    def _on_write_user(self) -> None:
        def got(login: str):
            if not login.strip():
                return

            def work():
                try:
                    self._bridge.post(self._on_invite_done, self._c.central().invite(login.strip()), "")
                except Exception as exc:
                    self._bridge.post(self._on_invite_done, None, str(exc))

            threading.Thread(target=work, daemon=True).start()
        dialogs.ask_text(self.page, "Написать пользователю", "ЛОГИН", got)

    def _on_invite_done(self, conversation_id, error: str) -> None:
        if conversation_id is None:
            from mys_flet.errors import ROOM_ERRORS
            dialogs.warn(self.page, "Написать пользователю", ROOM_ERRORS.get(error, error))
            return
        self.refresh_conversations()
        self.conversations.select(conversation_id)
        self._on_select(conversation_id)

    def _on_room_event(self, conversation_id: int, kind: str, _data) -> None:
        if kind in ("room_updated", "room_removed"):
            if kind == "room_removed" and conversation_id == self._current:
                self._current = None
            self.refresh_conversations()
            if conversation_id == self._current:
                self._show_messages(conversation_id)
            self._update_chat_header()
        elif conversation_id == self._current:
            if kind == "typing":
                self._peer_typing_until = time.monotonic() + 5

                async def later():
                    import asyncio
                    await asyncio.sleep(5.1)
                    self._update_dialog_status()
                    self.page.update()
                self.page.run_task(later)
            elif kind == "read":
                self.chat.set_peer_read(self._current_meta().get("peer_read"))
            self._update_dialog_status()

    def _update_dialog_status(self) -> None:
        meta = self._current_meta()
        if not meta.get("is_dialog"):
            return
        t = theme.tokens()
        if time.monotonic() < self._peer_typing_until:
            self._chat_online.value, self._chat_online.color = "ПЕЧАТАЕТ…", t["accent"]
            self._chat_online.visible = True
        elif meta.get("peer_online"):
            self._chat_online.value, self._chat_online.color = "● В СЕТИ", t["success"]
            self._chat_online.visible = True
        else:
            self._chat_online.visible = False

    def _on_input_typed(self, _text: str) -> None:
        if not self._current_meta().get("is_dialog"):
            return
        now = time.monotonic()
        if now - self._last_typing_sent > 3:
            self._last_typing_sent = now
            self._c.central().typing(self._current)

    def _mark_read_current(self) -> None:
        meta = self._current_meta()
        if not meta.get("is_dialog") or not self._app_active:
            return
        own = (self._c.central_session().username if self._c.central_session() else None)
        wires = [r["wire_seq"] for r in self._c.list_messages(self._current)
                 if r.get("wire_seq") and r["direction"] == "in" and r.get("sender") != own]
        if wires and max(wires) > self._read_sent.get(self._current, 0):
            self._read_sent[self._current] = max(wires)
            self._c.central().mark_read(self._current, max(wires))

    # --- выбор/отправка/создание ----------------------------------------------

    def add_conversation(self, title: str) -> None:
        self._c.create_conversation(title)
        self.refresh_conversations()

    def _peer_label(self, conversation_id: int) -> str:
        for row in self._c.list_conversations():
            if row["id"] == conversation_id:
                return row.get("title") or f"Диалог {row['id']}"
        return "Собеседник"

    def _incoming_label(self, conversation_id: int) -> str:
        for row in self._c.list_conversations():
            if row["id"] == conversation_id:
                return row.get("title") or "Собеседник"
        return "Собеседник"

    def _show_messages(self, conversation_id: int) -> None:
        rows = self._c.list_messages(conversation_id)
        own_label, own_sender = "я", None
        if self._c.mode == CENTRALIZED:
            sess = self._c.central_session()
            if sess is not None:
                own_label = own_sender = sess.username
        meta = self._current_meta() if conversation_id == self._current else {}
        self.chat.show_messages(
            rows, peer_label=self._incoming_label(conversation_id),
            own_label=own_label, own_sender=own_sender,
            dialog=bool(meta.get("is_dialog")), peer_read=meta.get("peer_read"),
        )
        self._mark_read_current()
        for row in rows:
            if (row.get("kind") == "image" and row["body"] is None
                    and row["id"] not in self._media_fetch_failed):
                self._on_media_fetch_requested(row["id"])

    def _on_select(self, conversation_id: int) -> None:
        if self._current != conversation_id:
            self.input.clear_reply()
            self._swap_draft(conversation_id)
        self._current = conversation_id
        self._p2p_banner_dismissed_for = None
        self._show_messages(conversation_id)
        self._update_chat_header()
        self.page.update()

    def _on_new(self) -> None:
        if self._c.mode == DECENTRALIZED:
            dialogs.phrase_dialog(self.page, lambda phrase: self._begin_p2p_connect(phrase=phrase))
        else:
            def got(title: str):
                if title:
                    self.add_conversation(title)
                    self._set_status("Комната создана")
                    self.page.update()
            dialogs.ask_text(self.page, "Новый диалог", "НАЗВАНИЕ", got)

    def _on_join(self) -> None:
        dialogs.ask_text(self.page, "Вход в комнату", "КОД КОМНАТЫ (10 ЦИФР)",
                         lambda code: (self.join_by_code(code), self.page.update()),
                         ok_label="Войти")

    _JOIN_ERRORS = {
        "bad_request": "Код комнаты — ровно 10 цифр.",
        "not_found": "Комната с таким кодом не найдена.",
        "forbidden": "Нет доступа: комната закрыта или личная.",
    }

    def join_by_code(self, code: str) -> None:
        code = code.strip()
        if not (code.isdigit() and len(code) == 10):
            dialogs.warn(self.page, "Вход в комнату", self._JOIN_ERRORS["bad_request"])
            return
        try:
            conv = self._c.join_room(code)
        except CentralizedError as exc:
            dialogs.warn(self.page, "Вход в комнату",
                         self._JOIN_ERRORS.get(str(exc), f"Не удалось войти: {exc}"))
            return
        self.refresh_conversations()
        self._on_select(conv)
        self._set_status("Вы в комнате")

    def _on_send(self, text: str) -> None:
        if self._current is None:
            return
        reply = self._reply if self._c.mode == CENTRALIZED else None
        self._c.send_message(self._current, text, reply=reply)
        self.input.clear_reply()
        self._show_messages(self._current)
        self._set_status("Сообщение отправлено")
        self.page.update()

    # --- действия над сообщениями «Центра» -----------------------------------

    def _find_message(self, local_id: int) -> dict | None:
        if self._current is None:
            return None
        for row in self._c.list_messages(self._current):
            if row["id"] == local_id:
                return row
        return None

    def _is_own_row(self, row: dict) -> bool:
        if row["direction"] == "out":
            return True
        if self._c.mode == CENTRALIZED:
            sess = self._c.central_session()
            return sess is not None and row.get("sender") == sess.username
        return False

    def _row_author(self, row: dict) -> str:
        if row.get("sender"):
            return row["sender"]
        if row["direction"] == "out":
            sess = self._c.central_session()
            return sess.username if sess is not None else "я"
        return self._incoming_label(row["conversation_id"])

    @staticmethod
    def _row_snippet(row: dict) -> str:
        kind = row.get("kind")
        if kind == "image":
            return "Изображение"
        if kind == "file":
            return row.get("filename") or "Файл"
        return (row["body"].decode("utf-8", "replace") if row["body"] else "")[:60]

    def _on_reply_requested(self, local_id: int) -> None:
        row = self._find_message(local_id)
        if row is None or row.get("wire_seq") is None:
            return
        snippet = self._row_snippet(row)
        author = self._row_author(row)
        self._reply = {"wire": row["wire_seq"], "sender": author, "snippet": snippet}
        self.input.set_reply(author, snippet)
        self.page.update()

    def _on_reply_cancelled(self) -> None:
        self._reply = None

    def _on_edit_requested(self, local_id: int) -> None:
        row = self._find_message(local_id)
        if row is None or not self._is_own_row(row):
            return
        current = row["body"].decode("utf-8", "replace") if row["body"] else ""

        def got(text: str):
            text = text.strip()
            if text and text != current:
                self._run_message_op(lambda: self._c.central_edit_message(local_id, text))
        dialogs.ask_text(self.page, "Изменить сообщение", "ТЕКСТ", got, text=current,
                         ok_label="Сохранить", multiline=True)

    def _on_delete_requested(self, local_id: int) -> None:
        row = self._find_message(local_id)
        if row is None or not self._is_own_row(row):
            return
        dialogs.confirm(
            self.page, "Удалить сообщение", "Удалить сообщение у всех участников?",
            lambda ok: ok and self._run_message_op(lambda: self._c.central_delete_message(local_id)),
            ok_label="Удалить", danger=True)

    def _run_message_op(self, op) -> None:
        def worker():
            try:
                op()
            except Exception as exc:
                self._bridge.post(self._on_op_done, False, str(exc))
                return
            self._bridge.post(self._on_op_done, True, "")
        threading.Thread(target=worker, name="mys-central-op", daemon=True).start()

    def _on_op_done(self, ok: bool, error: str) -> None:
        if self._current is not None:
            self._show_messages(self._current)
        if ok:
            self._set_status("Готово")
        else:
            self._set_status("Ошибка")
            dialogs.warn(self.page, "Не удалось выполнить", error or "Ошибка")

    # --- шапка чата ------------------------------------------------------------

    def _update_chat_header(self) -> None:
        self.chat.actions_enabled = (
            self._c.mode == CENTRALIZED and self._c.central_session() is not None)
        if self._current is None:
            self._chat_header.visible = False
            self._invite_bar.visible = False
            self._set_stack(0)
            return
        title = ""
        for row in self._c.list_conversations():
            if row["id"] == self._current:
                title = row.get("title") or f"Диалог {row['id']}"
                break
        self._chat_name.value = title
        badge: ft.Text = self._chat_badge.content
        if self._c.mode == DECENTRALIZED:
            self._chat_sub.value = "P2P · ШИФРОВАННЫЙ КАНАЛ"
            badge.value = "E2E · RATCHET"
            self._update_p2p_online_label()
        else:
            meta = self._current_meta()
            title = meta.get("title") or title
            self._chat_name.value = title
            code = self._c.room_code(self._current)
            if meta.get("is_dialog"):
                self._chat_sub.value = "ДИАЛОГ"
            else:
                self._chat_sub.value = f"КОД {code}" if code else "ЦЕНТР"
            badge.value = "soufos.ru"
            self._chat_online.visible = False
            self._update_dialog_status()
            from mys_flet.widgets.avatar import avatar
            self._chat_avatar.content = avatar(self._avatar_for(self._current, meta), title, 52)
            proposed = meta.get("dialog_proposed_by")
            me = self._c.central_session().username if self._c.central_session() else None
            if proposed and not meta.get("is_dialog"):
                if proposed == me:
                    self._invite_text.value = (
                        f"Ждём, пока {meta.get('peer')} примет приглашение в диалог."
                        if meta.get("pending_invite")
                        else f"Вы предложили {meta.get('peer')} сделать комнату диалогом.")
                    self._btn_invite_accept.set_visible(False)
                    self._btn_invite_decline.set_text("Отозвать")
                else:
                    what = ("приглашает вас в диалог" if meta.get("role") == "invited"
                            else "предлагает сделать комнату диалогом")
                    self._invite_text.value = f"{proposed} {what}."
                    self._btn_invite_accept.set_visible(True)
                    self._btn_invite_decline.set_text("Отклонить")
                self._invite_bar.visible = True
            else:
                self._invite_bar.visible = False
            self.input.set_enabled(not meta.get("pending_invite"))
        is_central = self._c.mode == CENTRALIZED and self._c.central_session() is not None
        self._btn_room_settings.set_visible(is_central)
        self._chat_avatar.visible = is_central
        if self._c.mode == DECENTRALIZED:
            self._invite_bar.visible = False
            self.input.set_enabled(True)
        self._chat_header.visible = True
        self._update_p2p_stack_page()

    def _update_p2p_online_label(self) -> None:
        online = self._p2p_online.get(self._current, False)
        t = theme.tokens()
        if online:
            path = {"direct": "НАПРЯМУЮ", "mesh": "ЧЕРЕЗ MESH"}.get(
                self._p2p_direct.get(self._current), "ЧЕРЕЗ СЕРВЕР")
            self._chat_online.value, self._chat_online.color = f"● В СЕТИ · {path}", t["success"]
        else:
            self._chat_online.value, self._chat_online.color = "● НЕ В СЕТИ", t["warn"]
        self._chat_online.visible = True

    def _update_p2p_stack_page(self) -> None:
        if self._c.mode != DECENTRALIZED:
            self._set_stack(1)
            return
        conv_id = self._current
        if self._p2p_banner_dismissed_for == conv_id:
            self._set_stack(1)
            return
        deadline = self._p2p_connecting.get(conv_id)
        if deadline is not None:
            remaining = max(0, round(deadline - time.monotonic()))
            self._set_stack(2)
            self.p2p_banner.start_countdown(remaining)
            return
        if self._p2p_online.get(conv_id, False):
            self._set_stack(1)
        else:
            self.p2p_banner.set_idle()
            self._set_stack(2)

    # --- real-time централизованного режима ------------------------------------

    def _on_central_message(self, conversation_id: int, _local_id: int) -> None:
        self.refresh_conversations()
        if conversation_id == self._current:
            self._show_messages(conversation_id)

    def _on_central_state(self, state: str) -> None:
        self._central_state = state
        self._set_status(state)
        if state in ("synced", "connected") and self._c.mode == CENTRALIZED:
            self.refresh_conversations()

    def _on_central_error(self, message: str) -> None:
        self._central_error = message

    # --- real-time P2P-режима ---------------------------------------------------

    def _begin_p2p_connect(self, *, phrase: str | None = None,
                           conversation_id: int | None = None) -> None:
        """Новый канал (``phrase``) или реконнект известной беседы: окно ожидания
        с отсчётом 5 минут, попытка — в фоновом потоке."""
        if not self._c.p2p_available():
            dialogs.warn(self.page, "P2P недоступен", "P2P-сервис не сконфигурирован")
            return
        if phrase is not None:
            try:
                conv_id = self._c.p2p_resolve_conversation(phrase)
            except Exception as exc:
                dialogs.warn(self.page, "P2P-канал не установлен", str(exc))
                return
        else:
            conv_id = conversation_id
        if conv_id in self._p2p_connecting:
            return
        self._p2p_connecting[conv_id] = time.monotonic() + _P2P_TIMEOUT_S
        self.refresh_conversations()
        self.conversations.select(conv_id)
        self._current = conv_id
        self._show_messages(conv_id)
        self._update_chat_header()
        self._set_status("Подключение…")
        self.page.update()
        threading.Thread(target=self._p2p_connect_worker, args=(conv_id, phrase),
                         name="mys-p2p-connect", daemon=True).start()

    def _p2p_connect_worker(self, conv_id: int, phrase: str | None) -> None:
        try:
            if phrase is not None:
                self._c.p2p_start_session(phrase, timeout=_P2P_TIMEOUT_S)
            else:
                self._c.p2p_reconnect(conv_id, timeout=_P2P_TIMEOUT_S)
        except Exception as exc:
            self._bridge.post(self._on_p2p_connect_failed, conv_id, str(exc))
            return
        self._bridge.post(self._on_p2p_connected, conv_id)

    def _on_p2p_connected(self, conversation_id: int) -> None:
        self._p2p_connecting.pop(conversation_id, None)
        self._p2p_online[conversation_id] = True
        self.refresh_conversations()
        if conversation_id == self._current:
            self._show_messages(conversation_id)
            self._update_chat_header()
        self._set_status("Канал открыт")

    def _on_p2p_connect_failed(self, conversation_id: int, message: str) -> None:
        self._p2p_connecting.pop(conversation_id, None)
        self._p2p_online[conversation_id] = False
        self._set_status("Ошибка подключения")
        if conversation_id == self._current:
            self._update_chat_header()
            self.p2p_banner.set_idle(note=message)

    def _on_p2p_reconnect_requested(self) -> None:
        if self._current is not None:
            self._begin_p2p_connect(conversation_id=self._current)

    def _on_p2p_read_history_requested(self) -> None:
        if self._current is not None:
            self._p2p_banner_dismissed_for = self._current
            self._update_chat_header()
            self.page.update()

    def _on_p2p_message(self, conversation_id: int) -> None:
        self._p2p_online[conversation_id] = True
        self.refresh_conversations()
        if conversation_id == self._current:
            self._update_chat_header()
            self._show_messages(conversation_id)

    def _on_p2p_state(self, conversation_id: int, state: str) -> None:
        if state == "connected":
            self._p2p_online[conversation_id] = True
        elif state == "disconnected":
            self._p2p_online[conversation_id] = False
            self._p2p_direct.pop(conversation_id, None)
        elif state in ("direct", "relay", "mesh"):
            self._p2p_direct[conversation_id] = state
        if conversation_id == self._current:
            self._set_status({"direct": "Прямой канал", "relay": "Через сервер",
                              "mesh": "Через mesh-сеть"}.get(state, state))
            if self._c.mode == DECENTRALIZED:
                self._update_chat_header()

    def _on_p2p_error(self, conversation_id, message: str) -> None:
        self._central_error = message
        if conversation_id is None or conversation_id == self._current:
            self._set_status("Ошибка P2P")

    # --- черновики и клавиши (поведение Telegram Desktop) ------------------------

    def _swap_draft(self, new_id: int | None) -> None:
        if self._current is not None:
            text = self.input.text()
            if text.strip():
                self._drafts[self._current] = text
            else:
                self._drafts.pop(self._current, None)
        self.input.set_text(self._drafts.get(new_id, "") if new_id is not None else "")
        self.refresh_conversations()

    def _close_chat(self) -> None:
        if self._current is None:
            return
        self._swap_draft(None)
        self._current = None
        self.chat.clear()
        self.conversations.select(None)
        self._update_chat_header()

    def _edit_last_own(self) -> None:
        if self._current is None or self._c.mode != CENTRALIZED or not self.chat.actions_enabled:
            return
        for row in reversed(self._c.list_messages(self._current)):
            if self._is_own_row(row) and row.get("kind", "text") == "text" and row.get("wire_seq"):
                self._on_edit_requested(row["id"])
                return

    def _step_chat(self, step: int) -> None:
        ids = self.conversations.ids()
        if not ids:
            return
        i = ids.index(self._current) + step if self._current in ids else (0 if step > 0 else -1)
        target = ids[i % len(ids)]
        self.conversations.select(target)
        self._on_select(target)

    # --- файлы (P2P + «Центр») --------------------------------------------------

    def _pick_file(self) -> None:
        async def pick():
            files = await self._picker.pick_files(dialog_title="Выбрать файл")
            if files and files[0].path:
                self._on_send_file(files[0].path)
                self.page.update()
        self.page.run_task(pick)

    def _save_file(self, filename: str, body: bytes) -> None:
        async def save():
            path = await self._picker.save_file(dialog_title="Сохранить файл", file_name=filename)
            if path:
                with open(path, "wb") as fh:
                    fh.write(body)
        self.page.run_task(save)

    def _on_send_file(self, path) -> None:
        if self._current is None:
            return
        conversation_id = self._current
        if self._c.mode == DECENTRALIZED:
            threading.Thread(target=self._send_file_worker, args=(conversation_id, path),
                             name="mys-send-file", daemon=True).start()
        elif self._c.mode == CENTRALIZED:
            if self._c.central_session() is None:
                dialogs.warn(self.page, "Недоступно", "Войдите в «Центр», чтобы отправлять файлы")
                return
            threading.Thread(target=self._send_central_file_worker,
                             args=(conversation_id, path),
                             name="mys-send-central-file", daemon=True).start()
        else:
            return
        self._set_status("Отправка файла…")

    @staticmethod
    def _load_source(source) -> tuple[str, bytes]:
        if isinstance(source, tuple):
            return source
        with open(source, "rb") as fh:
            return os.path.basename(source), fh.read()

    def _send_file_worker(self, conversation_id: int, path) -> None:
        try:
            filename, data = self._load_source(path)
            if len(data) > filetransfer.MAX_FILE_SIZE:
                raise ValueError(f"Файл больше {filetransfer.MAX_FILE_SIZE // (1024 * 1024)} МБ")
            mime = mimetypes.guess_type(filename)[0] or "application/octet-stream"
            self._c.send_file(conversation_id, filename, mime, data)
        except Exception as exc:
            self._bridge.post(self._on_file_error, str(exc))
            return
        self._bridge.post(self._on_file_sent, conversation_id)

    def _send_central_file_worker(self, conversation_id: int, path) -> None:
        from mys_centralized import media

        try:
            filename, data = self._load_source(path)
            media.validate_extension(filename)
            mime = mimetypes.guess_type(filename)[0] or "application/octet-stream"
            if len(data) > media.MAX_MEDIA_SIZE:
                raise ValueError(f"Файл больше {media.MAX_MEDIA_SIZE // (1024 * 1024)} МБ")
            self._c.send_file(conversation_id, filename, mime, data)
        except Exception as exc:
            self._bridge.post(self._on_file_error, str(exc))
            return
        self._bridge.post(self._on_file_sent, conversation_id)

    def _on_file_sent(self, conversation_id: int) -> None:
        self.refresh_conversations()
        if conversation_id == self._current:
            self._show_messages(conversation_id)
        self._set_status("Файл отправлен")

    def _on_file_error(self, message: str) -> None:
        self._set_status("Ошибка отправки файла")
        dialogs.warn(self.page, "Файл не отправлен", message)

    # --- ленивая докачка вложений «Центра» ---------------------------------------

    def _on_media_fetch_requested(self, message_id: int) -> None:
        if message_id in self._pending_fetches:
            return
        self._pending_fetches.add(message_id)
        threading.Thread(target=self._fetch_media_worker, args=(message_id,),
                         name="mys-fetch-media", daemon=True).start()

    def _fetch_media_worker(self, message_id: int) -> None:
        ok = False
        try:
            self._c.fetch_media(message_id)
            ok = True
        except Exception:
            pass  # best-effort — строка останется с плейсхолдером
        finally:
            if not ok:
                self._media_fetch_failed.add(message_id)
            self._bridge.post(self._on_media_ready, message_id)

    def _on_media_ready(self, message_id: int) -> None:
        self._pending_fetches.discard(message_id)
        if self._current is not None:
            self._show_messages(self._current)

    # --- переименование / удаление беседы ------------------------------------------

    def _on_rename_conversation(self, conversation_id: int) -> None:
        current = self._peer_label(conversation_id)

        def got(title: str):
            title = title.strip()
            if not title or title == current:
                return
            self._c.rename_conversation(conversation_id, title)
            self.refresh_conversations()
            if self._current == conversation_id:
                self._update_chat_header()
            self._set_status("Канал переименован")
            self.page.update()
        dialogs.ask_text(self.page, "Переименовать канал", "НАЗВАНИЕ", got, text=current,
                         ok_label="Сохранить")

    def _on_delete_conversation(self, conversation_id: int) -> None:
        title = self._peer_label(conversation_id)

        def got(ok: bool):
            if not ok:
                return
            self._c.delete_conversation(conversation_id)
            self._p2p_online.pop(conversation_id, None)
            self._p2p_connecting.pop(conversation_id, None)
            if self._current == conversation_id:
                self._current = None
                self.chat.clear()
                self._update_chat_header()
            self.refresh_conversations()
            self._set_status("Диалог удалён")
            self.page.update()
        dialogs.confirm(self.page, "Удалить диалог",
                        f"Удалить «{title}» и всю историю без возможности восстановления?",
                        got, ok_label="Удалить", danger=True)

    def _open_settings(self) -> None:
        # TODO(этап 2): перенос SettingsDialog (тема, пароль, mesh, выход из «Центра»).
        dialogs.warn(self.page, "Настройки",
                     "Окно настроек ещё переносится на Flet — пока доступно в Qt-версии.")
