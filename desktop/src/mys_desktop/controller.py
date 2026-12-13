"""Зашифрованное хранилище на этом компьютере и связь P2P поверх него. Без интерфейса."""

import os

from mys_storage import create_vault, open_vault
from mys_storage.vault import Vault

from . import paths

MODE = "decentralized"  # так каналы P2P помечены в хранилище


class AppController:
    def __init__(self, vault_path: str | None = None, *, kdf_params: dict | None = None, p2p_factory=None):
        self.path = vault_path or paths.default_vault_path()
        self._kdf = kdf_params
        self.vault: Vault | None = None
        # p2p_factory(vault, *, on_message, on_state_change, on_error): служба запускается при первом обращении
        self.p2p_factory = p2p_factory
        self._service = None
        self._observers: list[dict] = []

    def vault_exists(self) -> bool:
        return os.path.exists(self.path)

    def create_vault(self, password: bytes) -> None:
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        self.vault = create_vault(self.path, password, params=self._kdf)

    def unlock(self, password: bytes) -> None:
        """Бросает WrongPassword или VaultLocked."""
        self.vault = open_vault(self.path, password)

    def change_password(self, old: bytes, new: bytes) -> None:
        self.vault.change_password(old, new)

    def lock(self) -> None:
        if self._service is not None:
            self._service.stop()
            self._service = None
        if self.vault is not None:
            self.vault.close()
            self.vault = None

    def list_conversations(self) -> list[dict]:
        return self.vault.conversations.list(MODE)

    def rename_conversation(self, conversation_id: int, title: str) -> None:
        self.vault.conversations.rename(conversation_id, title)

    def delete_conversation(self, conversation_id: int) -> None:
        # Сначала связь: её поток иначе допишет сообщение в уже удалённую беседу
        if self.p2p_has_session(conversation_id):
            self._service.stop_session(conversation_id)
        self.vault.messages.delete_for_conversation(conversation_id)
        self.vault.peer_memory.delete(conversation_id)
        self.vault.conversations.delete(conversation_id)

    def list_messages(self, conversation_id: int) -> list[dict]:
        return self.vault.messages.list(conversation_id)

    def send_message(self, conversation_id: int, text: str) -> None:
        """Отправленное служба сама записывает в хранилище. Без связи бросает KeyError."""
        self._ensure_p2p().send(conversation_id, text)

    def send_file(self, conversation_id: int, filename: str, mime_type: str, data: bytes) -> None:
        self._ensure_p2p().send_file(conversation_id, filename, mime_type, data)

    def p2p_resolve_conversation(self, phrase: str) -> int:
        """Найти или завести канал по фразе, не выходя в сеть. Бросает WeakPhrase. Не из потока интерфейса."""
        return self._ensure_p2p().resolve_conversation(phrase)

    def p2p_renew(self, conversation_id: int, phrase: str) -> bool:
        """Перевести старый канал на новое шифрование. False — это другая фраза. Не из потока интерфейса."""
        return self._ensure_p2p().renew(conversation_id, phrase)

    def p2p_reconnect(self, conversation_id: int, *, timeout: float | None = None) -> None:
        """Ждёт собеседника и блокирует: звать из фонового потока."""
        self._ensure_p2p().reconnect(conversation_id, timeout=timeout)

    def p2p_accept_peer(self, conversation_id: int) -> None:
        self._ensure_p2p().accept_peer(conversation_id)

    def p2p_stop(self, conversation_id: int) -> None:
        if self.p2p_has_session(conversation_id):
            self._service.stop_session(conversation_id)

    def p2p_has_session(self, conversation_id: int) -> bool:
        return self._service is not None and self._service.has_session(conversation_id)

    def add_p2p_observer(self, *, on_message=None, on_state_change=None, on_error=None) -> None:
        """Колбэки приходят из потока службы."""
        self._observers.append({"message": on_message, "state": on_state_change, "error": on_error})

    def _ensure_p2p(self):
        if self._service is None:
            if self.p2p_factory is None:
                raise RuntimeError("P2P-сервис не сконфигурирован")
            self._service = self.p2p_factory(
                self.vault,
                on_message=lambda cid, _body: self._notify("message", cid),
                on_state_change=lambda cid, state: self._notify("state", cid, state),
                on_error=lambda cid, exc: self._notify("error", cid, exc),
            )
            self._service.start()
        return self._service

    def _notify(self, key: str, *args) -> None:
        for obs in self._observers:
            if obs[key] is not None:
                obs[key](*args)
