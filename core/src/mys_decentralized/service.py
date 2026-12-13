"""Оркестратор P2P: asyncio в фоновом потоке + потокобезопасный мост для UI.

Связывает rendezvous → транспорт → хендшейк → сессию и хранит активные сессии
по ``conversation_id``. Публичные методы (``start_session``/``send``/``stop``)
вызываются из главного потока и планируют корутины в свой event loop через
``run_coroutine_threadsafe``. Колбэки (``on_message``/``on_state_change``/
``on_error``) вызываются из потока сервиса; перевести их в поток
интерфейса — задача вызывающего.
"""

import asyncio
import threading
from collections.abc import Callable

from mys_crypto.login import Peer
from mys_crypto.phrase import MIN_OWN, derive_channel, normalize
from mys_crypto.pqratchet import Ratchet

from .login import login
from .protocol import Role, legacy_room_id
from .mesh_path import pair
from .session import Session
from .transport import spawn

OnMessage = Callable[[int, bytes], None]
OnStateChange = Callable[[int, str], None]
OnError = Callable[[int | None, Exception], None]


class WeakPhrase(ValueError):
    """Фраза для нового канала короче MIN_OWN знаков."""


def _noop(*_args):
    pass


async def _safe_close(obj) -> None:
    """Закрыть транспорт/rendezvous, проглатывая ошибки (путь очистки)."""
    if obj is None:
        return
    try:
        await obj.close()
    except Exception:
        pass


class P2PService:
    def __init__(
        self,
        vault,
        rendezvous_url: str,
        *,
        mode: str = "decentralized",
        on_message: OnMessage | None = None,
        on_state_change: OnStateChange | None = None,
        on_error: OnError | None = None,
        connect_timeout: float = 300.0,
        direct_factory=None,
        mesh_factory=None,
    ):
        """``direct_factory`` — фабрика DirectLink (WebRTC, см. :mod:`.webrtc`);
        None — только relay. Состояния пути — ``on_state_change(cid, "direct"|"relay")``."""
        self._vault = vault
        self._rendezvous_url = rendezvous_url
        self._mode = mode
        self._on_message = on_message or _noop
        self._on_state_change = on_state_change or _noop
        self._on_error = on_error or _noop
        self._connect_timeout = connect_timeout
        self._direct_factory = direct_factory
        self._links: dict = {}
        # mesh_factory() → (MeshNode, MeshInternet|None), зовётся в потоке сервиса;
        # None — без mesh (только сервер)
        self._mesh_factory = mesh_factory
        self.mesh = None
        self.mesh_net = None

        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._ready = threading.Event()
        self._sessions: dict[int, Session] = {}
        self._roles: dict[int, Role] = {}
        self._own: set[bytes] = set()  # см. mys_crypto.login.Responder
        self._unconfirmed: dict[int, tuple] = {}  # не узнали собеседника, ждём ответа человека

    # Жизненный цикл потока/loop

    def start(self) -> None:
        if self._thread is not None:
            return
        self._thread = threading.Thread(
            target=self._run_loop, name="mys-p2p", daemon=True
        )
        self._thread.start()
        self._ready.wait()
        if self._mesh_factory is not None:
            self._submit(self._start_mesh(), timeout=10.0)

    async def _start_mesh(self) -> None:
        self.mesh, self.mesh_net = self._mesh_factory()
        if self.mesh_net is not None:
            self.mesh_net.start()

    def mesh_stats(self) -> dict | None:
        """Состояние mesh для UI: соседи, маршруты, переслано, линки к узлам."""
        if self.mesh is None:
            return None
        stats = dict(self.mesh.stats())
        stats["nodes"] = self.mesh_net.connected() if self.mesh_net is not None else []
        return stats

    def _run_loop(self) -> None:
        self._loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self._loop)
        self._ready.set()
        try:
            self._loop.run_forever()
        finally:
            self._loop.close()

    def _submit(self, coro, timeout: float | None = None):
        if self._loop is None:
            raise RuntimeError("сервис не запущен")
        fut = asyncio.run_coroutine_threadsafe(coro, self._loop)
        return fut.result(timeout)

    def stop(self) -> None:
        if self._loop is None:
            return
        try:
            self._submit(self._shutdown(), timeout=10.0)
        except Exception:
            pass
        self._loop.call_soon_threadsafe(self._loop.stop)
        if self._thread is not None:
            self._thread.join(timeout=5.0)
        self._thread = None
        self._loop = None
        self._ready.clear()

    async def _shutdown(self) -> None:
        if self.mesh_net is not None:
            await self.mesh_net.stop()
        if self.mesh is not None:
            await self.mesh.close()
        for link in list(self._links.values()):
            link.close()
        self._links.clear()
        for session in list(self._sessions.values()):
            await session.close()
        self._sessions.clear()
        self._roles.clear()

    # Потокобезопасный API

    def has_session(self, conversation_id: int) -> bool:
        return conversation_id in self._sessions

    def is_direct(self, conversation_id: int) -> bool:
        session = self._sessions.get(conversation_id)
        return session is not None and session.is_direct

    def role_of(self, conversation_id: int) -> Role | None:
        """Роль в беседе (INITIATOR/RESPONDER) — назначена rendezvous-сервером.

        В Double Ratchet первым отправляет INITIATOR; RESPONDER может слать только
        после первого принятого сообщения."""
        return self._roles.get(conversation_id)

    def start_session(self, phrase: str, *, timeout: float | None = None) -> int:
        """Поднять P2P-сессию из фразы; вернуть ``conversation_id``.

        Блокирует до установления канала и хендшейка (по умолчанию до
        ``connect_timeout`` — 5 минут — пока пир не войдёт в комнату). Провал
        входа/таймаут пира пробрасывается вызывающему (PAKEError/PeerUnavailable)
        для показа в UI. ``timeout`` переопределяет ожидание пира на этот вызов.
        """
        budget = (timeout or self._connect_timeout) + 10.0
        return self._submit(self._start_session(phrase, timeout), timeout=budget)

    def resolve_conversation(self, phrase: str) -> int:
        """Найти, перевести со старой версии или завести беседу по фразе, без сети.

        Из любого потока, кроме потока интерфейса: ключ из фразы считается долго.
        Дальше можно звать ``reconnect``. Бросает :class:`WeakPhrase`."""
        room_id, prs = derive_channel(phrase)
        old = legacy_room_id(phrase)
        found = {row["room_id"]: row["id"] for row in self._vault.conversations.list(self._mode)}
        conv_id = found.get(room_id) or found.get(old)
        if conv_id is None:
            if len(normalize(phrase).decode()) < MIN_OWN:
                raise WeakPhrase(f"короче {MIN_OWN} знаков")
            conv_id = self._vault.conversations.add(mode=self._mode, room_id=room_id)
        self._vault.conversations.set_channel(conv_id, room_id, prs)
        return conv_id

    def renew(self, conversation_id: int, phrase: str) -> bool:
        """Перевести канал версии 1 на версию 2. False — это другая фраза."""
        row = self._vault.conversations.get(conversation_id)
        if row is None or row["room_id"] != legacy_room_id(phrase):
            return False
        self._vault.conversations.set_channel(conversation_id, *derive_channel(phrase))
        return True

    def accept_peer(self, conversation_id: int, *, timeout: float = 15.0) -> None:
        """Ответ «Продолжить» на состояние ``stranger``. Отказ — ``stop_session``."""
        self._submit(self._accept_peer(conversation_id), timeout=timeout)

    def reconnect(self, conversation_id: int, *, timeout: float | None = None) -> None:
        """Возобновить P2P-канал уже известной беседы без повторного ввода фразы.

        Требует, чтобы ``prs`` для этой беседы уже был сохранён (см.
        ``start_session`` — сохраняет его при первом подключении); иначе —
        ``RuntimeError`` с понятным текстом для UI. Блокирует так же, как
        ``start_session`` (по умолчанию до 5 минут ожидания пира)."""
        budget = (timeout or self._connect_timeout) + 10.0
        self._submit(self._reconnect(conversation_id, timeout), timeout=budget)

    def send(self, conversation_id: int, text: str, *, timeout: float = 15.0) -> None:
        self._submit(self._send(conversation_id, text), timeout=timeout)

    def send_file(
        self, conversation_id: int, filename: str, mime_type: str, data: bytes,
        *, timeout: float = 60.0,
    ) -> None:
        """Отправить файл через активную сессию беседы (блокирует до отправки всех
        чанков). Таймаут выше, чем у ``send`` — до полусотни чанков на 50 МБ."""
        self._submit(
            self._send_file(conversation_id, filename, mime_type, data), timeout=timeout
        )

    def stop_session(self, conversation_id: int, *, timeout: float = 10.0) -> None:
        self._submit(self._stop_session(conversation_id), timeout=timeout)

    # Корутины (исполняются в loop-потоке)

    async def _start_session(self, phrase: str, timeout: float | None = None) -> int:
        conv_id = await asyncio.to_thread(self.resolve_conversation, phrase)
        await self._reconnect(conv_id, timeout)
        return conv_id

    async def _reconnect(self, conversation_id: int, timeout: float | None = None) -> None:
        row = self._vault.conversations.get(conversation_id)
        if row is None:
            raise RuntimeError(f"беседа {conversation_id} не найдена")
        room_id, prs = row.get("room_id"), row.get("p2p_prs")
        if room_id is None or prs is None or row["p2p_version"] < 2:
            raise RuntimeError("для этого канала нужно ввести фразу")
        await self._connect(conversation_id, room_id, prs, timeout=timeout)

    async def _connect(
        self, conv_id: int, room_id: bytes, prs: bytes, *, timeout: float | None = None,
    ) -> None:
        """Общий путь установления канала — первое подключение и реконнект.

        Ждёт пира до ``timeout`` (или ``connect_timeout`` по умолчанию — 5 минут);
        именно за это время должен успеть тоже подключиться собеседник (напр.
        нажать «Выйти на связь» на своей стороне)."""
        wait = timeout or self._connect_timeout
        rv = transport = None
        role = None
        try:
            # Кандидатов не анонсируем: прямой путь — WebRTC поверх готовой сессии.
            role, transport, path, rv = await pair(self._rendezvous_url, self.mesh, room_id, prs, wait)

            result = await login(transport, prs, role, self._vault.peer_memory.load(conv_id), self._own)
            known = result.peer is not Peer.CHANGED
            # прямой WebRTC сигналит через relay-сервер — поверх mesh его не поднимаем
            link = self._direct_factory() if self._direct_factory is not None and path == "relay" else None
            session = Session(
                transport, Ratchet(result.root, result.x_seed, result.m_seed, role == Role.INITIATOR),
                self._vault, conv_id,
                on_message=lambda body, _cid=conv_id: self._on_message(_cid, body),
                on_disconnect=lambda _cid=conv_id: self._handle_disconnect(_cid),
                on_signal=link.on_signal if link is not None else None,
                on_direct_closed=lambda _cid=conv_id: self._on_state_change(_cid, "relay"),
                trusted=known,
            )
            self._sessions[conv_id] = session
            self._roles[conv_id] = role
            if known:
                self._vault.peer_memory.save(conv_id, result.memory)
                await self._begin(conv_id, session, role, link, path)
            else:
                self._unconfirmed[conv_id] = result.memory, role, link, path
                session.start()
                self._on_state_change(conv_id, "stranger")
        except Exception as exc:
            # Провал хендшейка/сети: закрыть всё, что успели открыть, иначе
            # утёкшее соединение держит rendezvous-сервер (wait_closed зависнет).
            await _safe_close(transport)
            await _safe_close(rv)
            self._on_error(conv_id, exc)
            raise

    async def _begin(self, conv_id: int, session, role, link, path) -> None:
        if link is not None:
            self._start_direct(conv_id, session, role, link)
        session.start()
        # RESPONDER не может писать, пока не получит первое сообщение, хотя бы пустое
        if role == Role.INITIATOR:
            try:
                await session.send_prime()
            except Exception:
                pass
        self._on_state_change(conv_id, "connected")
        if path == "mesh":
            self._on_state_change(conv_id, "mesh")

    async def _accept_peer(self, conv_id: int) -> None:
        session, waiting = self._sessions.get(conv_id), self._unconfirmed.pop(conv_id, None)
        if session is None or waiting is None:
            raise KeyError(f"беседа {conv_id} не ждёт ответа")
        memory, role, link, path = waiting
        self._vault.peer_memory.save(conv_id, memory)
        if role == Role.INITIATOR:
            await session.approve()
            await self._begin(conv_id, session, role, link, path)
        else:
            # Среди ждущих сообщений может быть предложение прямого канала: сначала слушатель
            await self._begin(conv_id, session, role, link, path)
            await session.approve()

    def _start_direct(self, conv_id: int, session, role, link) -> None:
        """Прямой канал поверх живой сессии. Обрыв — откат на relay (сессия
        жива); INITIATOR повторяет offer через 10 с, затем с backoff до 2 мин."""
        self._links[conv_id] = link
        backoff = [10.0]

        def opened(transport):
            if self._sessions.get(conv_id) is session:
                session.attach_direct(transport)
                backoff[0] = 10.0
                self._on_state_change(conv_id, "direct")

        def closed():
            if role != Role.INITIATOR:
                return

            async def retry():
                await asyncio.sleep(backoff[0])
                backoff[0] = min(backoff[0] * 2, 120.0)
                if self._sessions.get(conv_id) is session:
                    link.restart()

            spawn(retry())

        link.start(
            role == Role.INITIATOR,
            lambda data: spawn(session.send_signal(data)),
            opened,
            closed,
        )

    def _handle_disconnect(self, conversation_id: int) -> None:
        """Сессия сама обнаружила обрыв транспорта (не через ``stop_session``) —
        снять её из активных и оповестить UI, что пир теперь офлайн.

        Зовётся из ``Session._recv_loop`` — та работает как таск на loop-потоке
        сервиса, поэтому состояние (``_sessions``/``_roles``) можно трогать
        напрямую, без ``_submit``."""
        self._unconfirmed.pop(conversation_id, None)
        link = self._links.pop(conversation_id, None)
        if link is not None:
            link.close()
        if self._sessions.pop(conversation_id, None) is not None:
            self._roles.pop(conversation_id, None)
            self._on_state_change(conversation_id, "disconnected")

    async def _send(self, conversation_id: int, text: str) -> None:
        session = self._sessions.get(conversation_id)
        if session is None:
            raise KeyError(f"нет активной сессии для беседы {conversation_id}")
        await session.send(text)

    async def _send_file(
        self, conversation_id: int, filename: str, mime_type: str, data: bytes
    ) -> None:
        session = self._sessions.get(conversation_id)
        if session is None:
            raise KeyError(f"нет активной сессии для беседы {conversation_id}")
        await session.send_file(filename, mime_type, data)

    async def _stop_session(self, conversation_id: int) -> None:
        self._unconfirmed.pop(conversation_id, None)
        link = self._links.pop(conversation_id, None)
        if link is not None:
            link.close()
        session = self._sessions.pop(conversation_id, None)
        self._roles.pop(conversation_id, None)
        if session is not None:
            await session.close()
            self._on_state_change(conversation_id, "disconnected")
