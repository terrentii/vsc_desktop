"""Интеграция: два клиента через тестовый rendezvous обмениваются сообщениями.

Каждый клиент — свой ``P2PService`` (asyncio в фоновом потоке) и свой
зашифрованный vault. Rendezvous-сервер (WebSocket) крутится на event loop теста;
сервисы — на своих loop'ах в отдельных потоках, общаются по loopback (WS + UDP).
Блокирующие методы сервиса вызываются через ``asyncio.to_thread``, чтобы не
застопорить loop теста (на нём живёт сервер).
"""

import asyncio
import os

import pytest

from mys_crypto.login import Memory
from mys_crypto.phrase import derive_channel
from mys_decentralized import (
    P2PService,
    PAKEError,
    PeerUnavailable,
    RelayTransport,
    RendezvousClient,
    RendezvousServer,
    TransportError,
    WeakPhrase,
)
from mys_decentralized.login import login
from mys_decentralized.protocol import Role, legacy_room_id
from mys_storage import create_vault

FAST = {"time_cost": 1, "memory_cost": 8, "parallelism": 1}


async def _start_server() -> tuple[RendezvousServer, str]:
    server = RendezvousServer()
    host, port = await server.start("127.0.0.1", 0)
    return server, f"ws://{host}:{port}/p2p"


async def _wait_for(pred, timeout: float = 5.0) -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while loop.time() < deadline:
        if pred():
            return
        await asyncio.sleep(0.02)
    raise AssertionError("условие не выполнено за таймаут")


async def test_two_clients_exchange_messages(tmp_path):
    server, url = await _start_server()
    av = create_vault(str(tmp_path / "a.db"), b"pw-a", params=FAST)
    bv = create_vault(str(tmp_path / "b.db"), b"pw-b", params=FAST)

    recv_a: list[bytes] = []
    recv_b: list[bytes] = []
    sa = P2PService(
        av, url, connect_timeout=3,
        on_message=lambda _cid, body: recv_a.append(body),
    )
    sb = P2PService(
        bv, url, connect_timeout=3,
        on_message=lambda _cid, body: recv_b.append(body),
    )
    sa.start()
    sb.start()
    try:
        phrase = "общая секретная фраза"
        conv_a, conv_b = await asyncio.gather(
            asyncio.to_thread(sa.start_session, phrase),
            asyncio.to_thread(sb.start_session, phrase),
        )

        # В Double Ratchet первым шлёт INITIATOR; RESPONDER отвечает после приёма.
        if sa.role_of(conv_a) == Role.INITIATOR:
            init, init_conv, init_recv = sa, conv_a, recv_a
            resp, resp_conv, resp_recv = sb, conv_b, recv_b
        else:
            init, init_conv, init_recv = sb, conv_b, recv_b
            resp, resp_conv, resp_recv = sa, conv_a, recv_a

        await asyncio.to_thread(init.send, init_conv, "привет")
        await _wait_for(lambda: resp_recv == ["привет".encode()])
        await asyncio.to_thread(resp.send, resp_conv, "и тебе")
        await _wait_for(lambda: init_recv == ["и тебе".encode()])

        # Данные осели в двух отдельных vault'ах.
        a_dirs = [m["direction"] for m in av.messages.list(conv_a)]
        b_dirs = [m["direction"] for m in bv.messages.list(conv_b)]
        assert "out" in a_dirs and "in" in a_dirs
        assert "out" in b_dirs and "in" in b_dirs
        # Сервер не видит фразу/открытый текст — беседа помечена непрозрачным room_id.
        assert av.conversations.get(conv_a)["room_id"] == derive_channel(phrase)[0]
    finally:
        await asyncio.to_thread(sa.stop)
        await asyncio.to_thread(sb.stop)
        await server.stop()


async def test_two_clients_exchange_file_over_relay(tmp_path, monkeypatch):
    """Файл реально проходит через websockets-relay без ошибок max_size — не
    только по арифметической оценке из filetransfer.py, но на практике."""
    from mys_decentralized import filetransfer as ft

    monkeypatch.setattr(ft, "CHUNK_SIZE", 4096)
    server, url = await _start_server()
    av = create_vault(str(tmp_path / "a.db"), b"pw-a", params=FAST)
    bv = create_vault(str(tmp_path / "b.db"), b"pw-b", params=FAST)

    recv_a: list[bytes] = []
    recv_b: list[bytes] = []
    sa = P2PService(
        av, url, connect_timeout=3,
        on_message=lambda _cid, body: recv_a.append(body),
    )
    sb = P2PService(
        bv, url, connect_timeout=3,
        on_message=lambda _cid, body: recv_b.append(body),
    )
    sa.start()
    sb.start()
    try:
        phrase = "фраза для передачи файла"
        conv_a, conv_b = await asyncio.gather(
            asyncio.to_thread(sa.start_session, phrase),
            asyncio.to_thread(sb.start_session, phrase),
        )
        if sa.role_of(conv_a) == Role.INITIATOR:
            init, init_conv = sa, conv_a
            resp, resp_conv, resp_recv, resp_vault = sb, conv_b, recv_b, bv
        else:
            init, init_conv = sb, conv_b
            resp, resp_conv, resp_recv, resp_vault = sa, conv_a, recv_a, av

        data = os.urandom(30_000)  # несколько чанков по 4 КиБ
        await asyncio.to_thread(init.send_file, init_conv, "photo.bin", "image/x-test", data)
        await _wait_for(lambda: resp_recv == [data])

        rows = resp_vault.messages.list(resp_conv)
        assert rows[-1]["kind"] == "file"
        assert rows[-1]["filename"] == "photo.bin"
        assert rows[-1]["body"] == data
    finally:
        await asyncio.to_thread(sa.stop)
        await asyncio.to_thread(sb.stop)
        await server.stop()


async def test_peer_unavailable_when_alone(tmp_path):
    server, url = await _start_server()
    av = create_vault(str(tmp_path / "a.db"), b"pw", params=FAST)
    sa = P2PService(av, url, connect_timeout=0.3)
    sa.start()
    try:
        with pytest.raises(PeerUnavailable):
            await asyncio.to_thread(sa.start_session, "никого больше нет")
    finally:
        await asyncio.to_thread(sa.stop)
        await server.stop()


async def test_different_phrases_do_not_connect(tmp_path):
    """Разные фразы ⇒ разные room_id ⇒ клиенты не парятся (peer unavailable)."""
    server, url = await _start_server()
    av = create_vault(str(tmp_path / "a.db"), b"pw-a", params=FAST)
    bv = create_vault(str(tmp_path / "b.db"), b"pw-b", params=FAST)
    sa = P2PService(av, url, connect_timeout=0.4)
    sb = P2PService(bv, url, connect_timeout=0.4)
    sa.start()
    sb.start()
    try:
        results = await asyncio.gather(
            asyncio.to_thread(sa.start_session, "фраза номер один"),
            asyncio.to_thread(sb.start_session, "фраза номер два"),
            return_exceptions=True,
        )
        assert all(isinstance(r, PeerUnavailable) for r in results)
    finally:
        await asyncio.to_thread(sa.stop)
        await asyncio.to_thread(sb.stop)
        await server.stop()


async def test_mitm_in_room_without_phrase_fails_pake(tmp_path):
    """Атакующий входит в правильную комнату, но без фразы ⇒ вход не состоится."""
    server, url = await _start_server()
    av = create_vault(str(tmp_path / "a.db"), b"pw", params=FAST)
    errors: list[Exception] = []
    sa = P2PService(
        av, url, connect_timeout=3,
        on_error=lambda _cid, exc: errors.append(exc),
    )
    sa.start()

    phrase = "только honest знает фразу"
    room_id, _prs = derive_channel(phrase)

    async def attacker() -> None:
        rv = await RendezvousClient(url).join(room_id, [], timeout=3)
        transport = RelayTransport.from_rendezvous(rv)
        try:
            await login(transport, b"attacker-wrong-prs", rv.role, Memory(), set())
        except PAKEError:
            pass  # ожидаемо: атакующий тоже не сойдётся
        finally:
            await rv.close()

    att = asyncio.create_task(attacker())
    try:
        # Роли раздаёт сервер: отказывает либо честный, либо нападающий, и тогда честный видит обрыв
        with pytest.raises((PAKEError, TransportError)):
            await asyncio.to_thread(sa.start_session, phrase)
        await att
        assert errors and not sa._sessions
    finally:
        await asyncio.to_thread(sa.stop)
        await server.stop()


async def test_reconnect_without_phrase_after_disconnect(tmp_path):
    """Полный сценарий «поговорили — разошлись — снова вышли на связь»: после
    первого start_session прощальный phrase больше не нужен — reconnect()
    поднимает тот же канал по сохранённому prs, оба видят друг друга «онлайн»
    и снова обмениваются сообщениями."""
    server, url = await _start_server()
    av = create_vault(str(tmp_path / "a.db"), b"pw-a", params=FAST)
    bv = create_vault(str(tmp_path / "b.db"), b"pw-b", params=FAST)

    recv_a: list[bytes] = []
    recv_b: list[bytes] = []
    sa = P2PService(
        av, url, connect_timeout=3,
        on_message=lambda _cid, body: recv_a.append(body),
    )
    sb = P2PService(
        bv, url, connect_timeout=3,
        on_message=lambda _cid, body: recv_b.append(body),
    )
    sa.start()
    sb.start()
    try:
        phrase = "фраза для повторного выхода на связь"
        conv_a, conv_b = await asyncio.gather(
            asyncio.to_thread(sa.start_session, phrase),
            asyncio.to_thread(sb.start_session, phrase),
        )
        # PRS сохранён сразу при первом коннекте — до всякого реконнекта.
        assert av.conversations.get(conv_a)["p2p_prs"] is not None
        assert bv.conversations.get(conv_b)["p2p_prs"] is not None

        await asyncio.to_thread(sa.stop_session, conv_a)
        await asyncio.to_thread(sb.stop_session, conv_b)
        assert not sa.has_session(conv_a)
        assert not sb.has_session(conv_b)
        # Клиентский close() дожидается закрытия СВОЕЙ websocket, но уборка
        # комнаты на сервере — это его собственная (чуть более поздняя) задача;
        # без этой синхронизации переподключение может застать комнату ещё не
        # опустевшей и получить отказ (комната «полна» старыми участниками).
        room_id, _prs = derive_channel(phrase)
        await _wait_for(lambda: room_id not in server._rooms)

        # Реконнект БЕЗ фразы — только по conversation_id.
        await asyncio.gather(
            asyncio.to_thread(sa.reconnect, conv_a),
            asyncio.to_thread(sb.reconnect, conv_b),
        )
        assert sa.has_session(conv_a)
        assert sb.has_session(conv_b)

        if sa.role_of(conv_a) == Role.INITIATOR:
            init, init_conv, resp_recv = sa, conv_a, recv_b
        else:
            init, init_conv, resp_recv = sb, conv_b, recv_a
        await asyncio.to_thread(init.send, init_conv, "снова на связи")
        await _wait_for(lambda: resp_recv == ["снова на связи".encode()])
    finally:
        await asyncio.to_thread(sa.stop)
        await asyncio.to_thread(sb.stop)
        await server.stop()


async def test_reconnect_without_saved_prs_raises(tmp_path):
    """Беседа без сохранённого PRS (никогда не подключались через start_session,
    напр. локальная заглушка без фразы) — reconnect() честно отказывает."""
    server, url = await _start_server()
    av = create_vault(str(tmp_path / "a.db"), b"pw", params=FAST)
    conv = av.conversations.add(mode="decentralized", room_id=b"orphan-room")
    sa = P2PService(av, url, connect_timeout=1)
    sa.start()
    try:
        with pytest.raises(RuntimeError):
            await asyncio.to_thread(sa.reconnect, conv)
    finally:
        await asyncio.to_thread(sa.stop)
        await server.stop()


async def test_peer_disconnect_detected_without_manual_stop(tmp_path):
    """Когда пир А уходит (stop_session), пир Б САМ обнаруживает обрыв через
    PEER_LEFT (см. rendezvous_server.py) — без явного stop_session со своей
    стороны: on_state_change(conv_id, "disconnected") приходит автоматически,
    и сессия у Б корректно снимается из активных."""
    server, url = await _start_server()
    av = create_vault(str(tmp_path / "a.db"), b"pw-a", params=FAST)
    bv = create_vault(str(tmp_path / "b.db"), b"pw-b", params=FAST)

    states_b: list[tuple[int, str]] = []
    sa = P2PService(av, url, connect_timeout=3)
    sb = P2PService(
        bv, url, connect_timeout=3,
        on_state_change=lambda cid, st: states_b.append((cid, st)),
    )
    sa.start()
    sb.start()
    try:
        conv_a, conv_b = await asyncio.gather(
            asyncio.to_thread(sa.start_session, "фраза для дисконнекта"),
            asyncio.to_thread(sb.start_session, "фраза для дисконнекта"),
        )
        assert (conv_b, "connected") in states_b
        assert sb.has_session(conv_b)

        await asyncio.to_thread(sa.stop_session, conv_a)  # только А уходит явно

        await _wait_for(lambda: not sb.has_session(conv_b))
        assert (conv_b, "disconnected") in states_b
        assert sb.role_of(conv_b) is None  # роль тоже снята вместе с сессией
    finally:
        await asyncio.to_thread(sa.stop)
        await asyncio.to_thread(sb.stop)
        await server.stop()


async def _pair(tmp_path, url, states, seen):
    """Два приложения на одной фразе; states и seen — что увидело второе."""
    av = create_vault(str(tmp_path / "a.db"), b"pw", params=FAST)
    bv = create_vault(str(tmp_path / "b.db"), b"pw", params=FAST)
    sa = P2PService(av, url, connect_timeout=3)
    sb = P2PService(bv, url, connect_timeout=3, on_message=lambda _c, body: seen.append(body),
                    on_state_change=lambda _c, st: states.append(st))
    sa.start()
    sb.start()
    return av, bv, sa, sb


@pytest.mark.parametrize("accept", [True, False])
async def test_unknown_peer_needs_an_answer(tmp_path, accept):
    """У собеседника новое устройство: фраза верна, но памяти нет."""
    server, url = await _start_server()
    states, seen = [], []
    av, bv, sa, sb = await _pair(tmp_path, url, states, seen)
    old = Memory(b"o" * 32)
    try:
        phrase = "та же самая фраза"
        cb = await asyncio.to_thread(sb.resolve_conversation, phrase)
        bv.peer_memory.save(cb, old)
        ca, _ = await asyncio.gather(asyncio.to_thread(sa.start_session, phrase), asyncio.to_thread(sb.reconnect, cb))
        assert states == ["stranger"] and sb.has_session(cb)
        await asyncio.to_thread(sa.send, ca, "это я, новый телефон")
        await asyncio.sleep(0.2)
        assert seen == [] and bv.messages.list(cb) == [] and bv.peer_memory.load(cb) == old
        if accept:
            await asyncio.to_thread(sb.accept_peer, cb)
            await _wait_for(lambda: seen == ["это я, новый телефон".encode()])
            await asyncio.to_thread(sb.send, cb, "узнал")
            await _wait_for(lambda: any(m["direction"] == "in" for m in av.messages.list(ca)))
            assert states[1] == "connected"
            assert bv.peer_memory.load(cb) == av.peer_memory.load(ca) != old
        else:
            await asyncio.to_thread(sb.stop_session, cb)
            await _wait_for(lambda: not sa.has_session(ca))
            assert seen == [] and bv.peer_memory.load(cb) == old
    finally:
        await asyncio.to_thread(sa.stop)
        await asyncio.to_thread(sb.stop)
        await server.stop()


def test_old_channel_is_renewed_not_duplicated(tmp_path):
    v = create_vault(str(tmp_path / "a.db"), b"pw", params=FAST)
    svc = P2PService(v, "ws://unused")
    first, second = (v.conversations.add(mode="decentralized", room_id=legacy_room_id(p)) for p in ("Кот", "Старая фраза"))
    v.messages.add(first, direction="in", body=b"hi", status="received")

    assert not svc.renew(first, "другая фраза")
    assert v.conversations.get(first)["p2p_version"] == 1
    assert svc.renew(first, "Кот")
    assert svc.resolve_conversation("Старая фраза") == second
    for conv, phrase in ((first, "Кот"), (second, "Старая фраза")):
        row = v.conversations.get(conv)
        assert (row["p2p_version"], (row["room_id"], row["p2p_prs"])) == (2, derive_channel(phrase))
    assert svc.resolve_conversation("кот") == first  # регистр теперь не важен
    assert len(v.conversations.list()) == 2 and len(v.messages.list(first)) == 1
    with pytest.raises(WeakPhrase):
        svc.resolve_conversation("короткая")
    v.close()
