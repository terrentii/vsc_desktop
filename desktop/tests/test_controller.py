import pytest

from mys_desktop.controller import MODE, AppController
from mys_storage import WrongPassword

FAST = {"time_cost": 1, "memory_cost": 8, "parallelism": 1}


def _controller(tmp_path):
    return AppController(str(tmp_path / "vault.db"), kdf_params=FAST)


def test_vault_exists_reflects_filesystem(tmp_path):
    c = _controller(tmp_path)
    assert c.vault_exists() is False
    c.create_vault(b"pw")
    assert c.vault_exists() is True
    c.lock()


def test_create_then_unlock(tmp_path):
    c = _controller(tmp_path)
    c.create_vault(b"pw")
    c.lock()
    assert c.vault is None
    c.unlock(b"pw")
    assert c.vault is not None
    c.lock()


def test_unlock_wrong_password_raises(tmp_path):
    c = _controller(tmp_path)
    c.create_vault(b"right")
    c.lock()
    with pytest.raises(WrongPassword):
        c.unlock(b"wrong")


def test_change_password(tmp_path):
    c = _controller(tmp_path)
    c.create_vault(b"old")
    c.change_password(b"old", b"new")
    c.lock()
    c.unlock(b"new")
    assert c.vault is not None
    c.lock()


class _FakeP2PService:
    """Двойник P2PService: только то, что трогает controller."""

    def __init__(self, active_conv: int | None = None):
        self._active = active_conv
        self.sent_files: list[tuple] = []
        self.stopped: list[int] = []
        self.resolved: list[str] = []
        self.reconnected: list[tuple[int, float | None]] = []
        self.started: list[tuple[str, float | None]] = []
        self.reconnect_error: Exception | None = None

    def has_session(self, conversation_id: int) -> bool:
        return conversation_id == self._active

    def send_file(self, conversation_id, filename, mime_type, data) -> None:
        self.sent_files.append((conversation_id, filename, mime_type, data))

    def stop_session(self, conversation_id: int) -> None:
        self.stopped.append(conversation_id)

    def resolve_conversation(self, phrase: str) -> int:
        self.resolved.append(phrase)
        return 999

    def start_session(self, phrase: str, *, timeout=None) -> int:
        self.started.append((phrase, timeout))
        return 999

    def reconnect(self, conversation_id: int, *, timeout=None) -> None:
        self.reconnected.append((conversation_id, timeout))
        if self.reconnect_error is not None:
            raise self.reconnect_error

    def stop(self) -> None:
        pass  # уборка при c.lock()


def test_send_file_routes_through_active_session(tmp_path):
    c = _controller(tmp_path)
    c.create_vault(b"pw")
    conv = c.vault.conversations.add(mode=MODE, title="p2p")
    fake = _FakeP2PService(active_conv=conv)
    c._service = fake
    c.send_file(conv, "photo.png", "image/png", b"\x89PNG")
    assert fake.sent_files == [(conv, "photo.png", "image/png", b"\x89PNG")]
    assert c.list_messages(conv) == []  # сохраняет сама связь
    c.lock()


def test_delete_conversation_removes_everything(tmp_path):
    from mys_crypto import primitives, ratchet

    c = _controller(tmp_path)
    c.create_vault(b"pw")
    conv = c.vault.conversations.add(mode=MODE, title="p2p")
    c.vault.messages.add(conv, direction="out", body="привет".encode(), status="sent")
    _priv, pub = primitives.generate_x25519_keypair()
    c.vault.ratchet.save_state(conv, ratchet.ratchet_init_alice(b"k" * 32, pub))

    c.delete_conversation(conv)

    assert c.vault.conversations.get(conv) is None
    assert c.vault.messages.list(conv) == []
    assert c.vault.ratchet.load_state(conv) is None
    c.lock()


def test_delete_conversation_stops_active_session_first(tmp_path):
    c = _controller(tmp_path)
    c.create_vault(b"pw")
    conv = c.vault.conversations.add(mode=MODE, title="p2p")
    fake = _FakeP2PService(active_conv=conv)
    c._service = fake

    c.delete_conversation(conv)

    assert fake.stopped == [conv]
    assert c.vault.conversations.get(conv) is None
    c.lock()


def test_rename_conversation_updates_title(tmp_path):
    c = _controller(tmp_path)
    c.create_vault(b"pw")
    conv = c.vault.conversations.add(mode=MODE, title="канал")
    c.rename_conversation(conv, "мой канал")
    titles = {row["id"]: row["title"] for row in c.list_conversations()}
    assert titles[conv] == "мой канал"
    c.lock()
