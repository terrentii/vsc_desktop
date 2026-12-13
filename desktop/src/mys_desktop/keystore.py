"""Ключ хранилища в системном хранилище паролей (Windows Credential Manager, Secret Service).

Если его нет, приложение спрашивает мастер-пароль при запуске: рядом с базой ключ не кладём.
Ловим любые ошибки: keyring пропускает наружу и сбои D-Bus, когда служба паролей не запустилась.
"""

from __future__ import annotations

import logging
import os
import secrets

import keyring

from mys_desktop.controller import AppController
from mys_storage import VaultLocked, WrongPassword

log = logging.getLogger(__name__)
SERVICE = "МЫС"


def load(vault_path: str) -> str | None:
    try:
        return keyring.get_password(SERVICE, os.path.abspath(vault_path))
    except Exception as e:
        log.warning("системное хранилище паролей недоступно: %s", type(e).__name__)
        return None


def save(vault_path: str, password: str) -> bool:
    """False — сохранить негде."""
    try:
        keyring.set_password(SERVICE, os.path.abspath(vault_path), password)
        return keyring.get_password(SERVICE, os.path.abspath(vault_path)) == password
    except Exception as e:
        log.warning("ключ не сохранён: %s", type(e).__name__)
        return False


def forget(vault_path: str) -> None:
    try:
        keyring.delete_password(SERVICE, os.path.abspath(vault_path))
    except Exception:
        pass


def new_key() -> str:
    return secrets.token_urlsafe(32)


def open_vault(vault: AppController) -> bool:
    """Открыть хранилище ключом из системы; False — нужен мастер-пароль."""
    key = load(vault.path)
    if not vault.vault_exists():
        key = new_key()
        if not save(vault.path, key):
            return False
        vault.create_vault(key.encode())
        return True
    try:
        if key:
            vault.unlock(key.encode())
        return bool(key)
    except (WrongPassword, VaultLocked):  # хранилище заменили или вернули из копии
        return False
