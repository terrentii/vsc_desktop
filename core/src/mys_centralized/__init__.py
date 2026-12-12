"""Клиент прежней версии приложения для «Центра»: REST, WebSocket, синхронизация.

Новое приложение берёт отсюда только сессию (:mod:`.account`). Остальное нужно тестам:
они проверяют, что уже установленные старые клиенты работают с новым сервером.
"""

from .errors import (
    AuthError,
    CentralizedError,
    NetworkError,
    ProtocolError,
    ServerError,
)
from .models import RemoteMessage, Room, Session, SyncCursor
from .service import CentralizedService

__all__ = [
    "CentralizedError",
    "AuthError",
    "ServerError",
    "NetworkError",
    "ProtocolError",
    "Session",
    "Room",
    "RemoteMessage",
    "SyncCursor",
    "CentralizedService",
]
