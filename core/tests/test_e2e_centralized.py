"""Режим «Центр» против живого сервера: настоящие HTTP и WebSocket. Без сервера пропускаются."""

from __future__ import annotations

import asyncio
import os
import time
import urllib.request
import uuid

import pytest

from mys_centralized.api_client import RestClient
from mys_centralized.service import CentralizedService
from mys_storage import create_vault

pytestmark = pytest.mark.e2e_server

# Быстрый Argon2id для vault (как в остальных тестах — не боевые параметры).
FAST = {"time_cost": 1, "memory_cost": 8, "parallelism": 1}

def _wait(pred, timeout: float = 10.0, interval: float = 0.05) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if pred():
            return
        time.sleep(interval)
    raise AssertionError("условие не выполнено за таймаут")


class _LiveServer:
    def __init__(self, url: str):
        self.url = url


@pytest.fixture(scope="module")
def live_server():
    """Уже запущенный сервер: ``MYS_TEST_SERVER`` или server/dev.sh на порту 8000."""
    url = os.environ.get("MYS_TEST_SERVER", "http://localhost:8000")
    try:
        urllib.request.urlopen(url + "/api/session", timeout=2).close()
    except OSError:
        pytest.skip(f"сервер {url} не запущен")
    return _LiveServer(url)


def _make_service(tmp_path, name: str, *, on_message=None, on_state_change=None):
    vault = create_vault(str(tmp_path / f"{name}.db"), f"pw-{name}".encode(), params=FAST)
    svc = CentralizedService(
        vault,
        on_message=on_message,
        on_state_change=on_state_change,
    )
    svc.start()
    return svc, vault


# Тест 1: полный цикл одного клиента — регистрация, комната, отправка, история,
#         идемпотентность повторной отправки на реальном сервере.

def test_central_register_create_send_and_idempotency(live_server, tmp_path):
    svc, _vault = _make_service(tmp_path, "alice")
    user = f"alice_{uuid.uuid4().hex[:8]}"
    room_name = f"room_{uuid.uuid4().hex[:8]}"
    try:
        sess = svc.login(live_server.url, user, "pw-secret-1", register=True)
        assert sess.username == user and sess.token

        conv_id = svc.create_room(room_name)
        assert isinstance(conv_id, int)

        local_id = svc.send_message(conv_id, "привет e2e")
        assert isinstance(local_id, int)

        # Проверяем через реальный REST: сообщение долетело и история его содержит;
        # повторная отправка с тем же client_msg_id идемпотентна (один и тот же id,
        # без дубля в истории).
        async def _rest_checks():
            rc = RestClient(live_server.url, token=sess.token)
            try:
                rooms = await rc.list_rooms()
                room = next(r for r in rooms if r.name == room_name)
                msgs, _ = await rc.get_messages(room.id, limit=200)
                bodies_before = [m.body for m in msgs]

                m1 = await rc.post_message(room.id, "dup-e2e", "cid-fixed-e2e")
                m2 = await rc.post_message(room.id, "dup-e2e", "cid-fixed-e2e")

                msgs2, _ = await rc.get_messages(room.id, limit=200)
                dup_count = sum(1 for m in msgs2 if m.body == "dup-e2e")
                return bodies_before, m1.id, m2.id, dup_count
            finally:
                await rc.aclose()

        bodies, id1, id2, dup_count = asyncio.run(_rest_checks())
        assert "привет e2e" in bodies, f"отправленное сообщение не в истории: {bodies}"
        assert id1 == id2, "повторный POST с тем же client_msg_id должен вернуть тот же id"
        assert dup_count == 1, f"идемпотентность нарушена: дублей={dup_count}"
    finally:
        svc.stop()


# Тест 2: real-time доставка между двумя аккаунтами через живой /ws.

def test_central_realtime_delivery_two_accounts(live_server, tmp_path):
    user_a = f"alice_{uuid.uuid4().hex[:8]}"
    user_b = f"bob_{uuid.uuid4().hex[:8]}"
    room_name = f"rt_{uuid.uuid4().hex[:8]}"

    svc_a, _va = _make_service(tmp_path, "rt_a")
    b_messages: list[tuple[int, int]] = []
    b_states: list[str] = []
    svc_b, vb = _make_service(
        tmp_path, "rt_b",
        on_message=lambda cid, lid: b_messages.append((cid, lid)),
        on_state_change=b_states.append,
    )
    try:
        svc_a.login(live_server.url, user_a, "pw-a-secret", register=True)
        conv_a = svc_a.create_room(room_name)
        code = svc_a.room_code(conv_a)
        assert code and len(code) == 10

        # B подключается (его /ws уже живой), и только потом входит по коду.
        svc_b.login(live_server.url, user_b, "pw-b-secret", register=True)
        _wait(lambda: "connected" in b_states, timeout=15.0)
        conv_b_joined = svc_b.join_room(code)

        # A отправляет — у B нет иного источника этого сообщения, кроме WS-push
        # (первичный синк B уже отработал до отправки).
        svc_a.send_message(conv_a, "пинг от A")

        _wait(lambda: len(b_messages) >= 1, timeout=15.0)
        conv_b, local_b = b_messages[0]
        assert conv_b == conv_b_joined
        rows = vb.messages.list(conv_b)
        delivered = [r["body"] for r in rows if r["direction"] == "in"]
        assert "пинг от A".encode("utf-8") in delivered, (
            f"push не доставил сообщение: {delivered}"
        )
    finally:
        svc_b.stop()
        svc_a.stop()
