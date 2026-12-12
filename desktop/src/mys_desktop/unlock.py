"""Мастер-пароль при запуске: если так настроено или ключа нет в системном хранилище паролей."""

from __future__ import annotations

import asyncio
import math
from collections.abc import Callable

import flet as ft

from mys_storage import VaultLocked, WrongPassword

from mys_desktop import theme
from mys_desktop.ui import block, button, c, check, edge, field, text


class UnlockView:
    def __init__(self, ui, controller, on_unlocked: Callable):
        self.ui, self._c, self._done = ui, controller, on_unlocked
        self._new, self._remember = not controller.vault_exists(), False
        self.password = field("Мастер-пароль", password=True, can_reveal_password=True, autofocus=True, on_submit=ui.on(self._go))
        self.again = field("Ещё раз", password=True, can_reveal_password=True, on_submit=ui.on(self._go))
        note = ("В системе нет хранилища паролей, поэтому придумайте пароль: им зашифруем вход и переписку P2P на этом компьютере. Восстановить его нельзя."
                if self._new else "Мастер-паролем зашифрованы вход и переписка P2P на этом компьютере.")
        rows = [ft.Row([ft.Image(src=theme.LOGO, width=44, height=44), text("МЫС", 28, spacing=0.14)], spacing=12),
                text(note, color=c("muted")), self.password]
        rows += [self.again] if self._new else [check("Больше не спрашивать", "Пароль сохранится в хранилище паролей системы", False, lambda v: setattr(self, "_remember", v))]
        rows.append(ft.Row([button("Продолжить", ui.on(self._go), "primary", expand=True)]))
        self.ctl = ft.Container(ft.Container(ft.Column(rows, spacing=16, tight=True, horizontal_alignment=ft.CrossAxisAlignment.STRETCH),
                                             width=420, padding=32, bgcolor=c("paper"), border=edge(), shadow=block(8, c("fill"))),
                                expand=True, bgcolor=c("sheet"), alignment=ft.Alignment.CENTER)

    async def _go(self) -> None:
        value = self.password.value or ""
        if self._new and len(value) < 4:
            return self.ui.toast("Нужно хотя бы 4 символа")
        if self._new and value != self.again.value:
            return self.ui.toast("Пароли не совпадают")
        try:
            await asyncio.to_thread(self._c.create_vault if self._new else self._c.unlock, value.encode())
        except WrongPassword:
            self.password.value = ""
            self.ui.toast("Пароль не подошёл")
            return await self.password.focus()
        except VaultLocked as e:
            self.ui.toast(f"После ошибки нужно подождать. Попробуйте через {max(1, math.ceil(e.seconds_left))} с")
            return await self.password.focus()
        await self._done(value, self._remember)
