"""Ключ хранилища в системном хранилище паролей (Windows Credential Manager, Secret Service).

Если его нет, приложение спрашивает мастер-пароль при запуске: рядом с базой ключ не кладём.
"""

from __future__ import annotations

import logging
import os
import secrets

import keyring
from keyring.errors import KeyringError

log = logging.getLogger(__name__)
SERVICE = "МЫС"


def load(vault_path: str) -> str | None:
    try:
        return keyring.get_password(SERVICE, os.path.abspath(vault_path))
    except KeyringError as e:
        log.warning("системное хранилище паролей недоступно: %s", type(e).__name__)
        return None


def save(vault_path: str, password: str) -> bool:
    """False — сохранить негде."""
    try:
        keyring.set_password(SERVICE, os.path.abspath(vault_path), password)
        return keyring.get_password(SERVICE, os.path.abspath(vault_path)) == password
    except KeyringError as e:
        log.warning("ключ не сохранён: %s", type(e).__name__)
        return False


def forget(vault_path: str) -> None:
    try:
        keyring.delete_password(SERVICE, os.path.abspath(vault_path))
    except KeyringError:
        pass


def new_key() -> str:
    return secrets.token_urlsafe(32)
