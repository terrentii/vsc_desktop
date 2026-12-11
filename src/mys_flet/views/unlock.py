"""Окно входа: создание или разблокировка vault (перенос ``UnlockWindow``)."""

from __future__ import annotations

from collections.abc import Callable

import flet as ft

from mys_storage import VaultLocked, WrongPassword

from mys_flet import theme
from mys_flet.widgets.brutal import BrutalButton, field, label, warn_box


class UnlockView:
    def __init__(self, controller, on_unlocked: Callable[[], None]):
        self._c = controller
        self._on_unlocked = on_unlocked
        self._creating = not controller.vault_exists()
        t = theme.tokens()

        self.password = field(hint="••••••••", password=True, autofocus=True,
                              on_submit=self._on_submit)
        self.confirm = field(hint="••••••••", password=True, on_submit=self._on_submit)
        self.error = ft.Text("", color=t["warn"], size=17, weight=ft.FontWeight.W_700)
        self.submit = BrutalButton("Создать" if self._creating else "Разблокировать",
                                   "primary", on_click=self._on_submit, expand=True)

        rows: list[ft.Control] = [
            ft.Image(src=theme.LOGO, height=64, fit=ft.BoxFit.CONTAIN),
            ft.Container(height=8),
            ft.Text("МЫС", size=40, weight=ft.FontWeight.W_700, color=t["text"],
                    text_align=ft.TextAlign.CENTER),
            ft.Text("СОЗДАНИЕ ХРАНИЛИЩА" if self._creating else "РАЗБЛОКИРОВКА VAULT",
                    style=theme.mono(16, bold=True, caps_spacing=0.06), text_align=ft.TextAlign.CENTER),
            ft.Container(height=16),
            ft.Column([label("МАСТЕР-ПАРОЛЬ"), self.password], spacing=8,
                      horizontal_alignment=ft.CrossAxisAlignment.STRETCH),
        ]
        if self._creating:
            rows += [ft.Container(height=8),
                     ft.Column([label("ПОВТОРИТЕ ПАРОЛЬ"), self.confirm], spacing=8,
                               horizontal_alignment=ft.CrossAxisAlignment.STRETCH)]
        rows += [
            ft.Container(height=16),
            warn_box("Пароль невозможно восстановить. Хранилище зашифровано на устройстве — "
                     "забыли пароль, потеряли все сообщения."),
            ft.Container(height=4),
            self.error,
            ft.Row([self.submit.ctl]),
        ]
        card = ft.Container(
            width=420, bgcolor=t["surface"], border=theme.border(2),
            shadow=theme.shadow(8, t["accent"]),
            padding=ft.Padding.symmetric(horizontal=36, vertical=32),
            content=ft.Column(rows, spacing=8, tight=True,
                              horizontal_alignment=ft.CrossAxisAlignment.CENTER),
        )
        self.ctl = ft.Container(
            expand=True, bgcolor=t["bg"], alignment=ft.Alignment.CENTER,
            content=ft.Column([card], scroll=ft.ScrollMode.AUTO, tight=True,
                              horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                              alignment=ft.MainAxisAlignment.CENTER),
        )

    def _on_submit(self) -> None:
        self.error.value = ""
        password = (self.password.value or "").encode("utf-8")
        try:
            if self._creating:
                if (self.password.value or "") != (self.confirm.value or ""):
                    self.error.value = "Пароли не совпадают"
                    self.error.update()
                    return
                self._c.create_vault(password)
            else:
                self._c.unlock(password)
        except WrongPassword:
            self.error.value = "Неверный пароль"
            self.error.update()
            return
        except VaultLocked as exc:
            self.error.value = f"Заблокировано на {exc.seconds_left:.0f} с"
            self.error.update()
            return
        self._on_unlocked()
