"""Переписка поверх готового входа: шифрование, файлы, запись в хранилище.

- Содержимое внутри шифра помечено байтом kind (:mod:`.filetransfer`): текст, части файла, сигнал WebRTC.
- Файл собирается в памяти и сохраняется одной записью, когда пришли все части и сошлась sha256.
- Битое или повторённое сообщение отбрасывается, сессия живёт.
- Ключи переписки живут только в памяти: новое подключение — новый вход и новые ключи.
- Если собеседника не узнали по памяти, до ответа человека ничего не уходит, а пришедшее ждёт.

Колбэк ``on_message`` синхронный; в поток интерфейса его переводит вызывающий.
"""

import asyncio
import hashlib
import os
from collections.abc import Callable

from mys_crypto.pqratchet import DecryptError, Ratchet

from . import filetransfer
from .errors import TransportError
from .protocol import Data, decode_message, encode_message
from .transport import Transport, spawn

OnMessage = Callable[[bytes], None]

# Сколько байт от неузнанного собеседника ждёт ответа человека: один самый большой файл с запасом
MAX_HELD = 64 * 1024 * 1024


class Session:
    """Двунаправленный E2E-канал над одним транспортом и одной беседой vault."""

    def __init__(
        self,
        transport: Transport,
        ratchet: Ratchet,
        vault,
        conversation_id: int,
        on_message: OnMessage | None = None,
        on_disconnect: Callable[[], None] | None = None,
        on_signal: Callable[[str], None] | None = None,
        on_direct_closed: Callable[[], None] | None = None,
        trusted: bool = True,
    ):
        self._transport = transport
        # Прямой канал (WebRTC), если открыт: отправка по нему, приём — с обоих.
        self._direct: Transport | None = None
        self._direct_task: asyncio.Task | None = None
        self._relay_alive = True
        self._disconnected = False
        self._on_signal = on_signal
        self._on_direct_closed = on_direct_closed
        self._ratchet = ratchet
        self._trusted = trusted
        self._held: list[bytes] = []
        self._held_size = 0
        self._vault = vault
        self._conv = conversation_id
        self._on_message = on_message
        # Зовётся, только когда транспорт оборвался НЕ через close() (см.
        # _recv_loop) — сигнал «пир пропал», а не штатное закрытие сессии.
        self._on_disconnect = on_disconnect
        self._lock = asyncio.Lock()  # сериализует доступ к ключам (send vs recv)
        self._recv_task: asyncio.Task | None = None
        self._running = False
        # Исходящие, накопленные пока нельзя слать (RESPONDER до первого входящего):
        # (local_message_id, kind-тегированный payload). Флашатся, как только
        # появится cks. Файлы в очередь не встают — см. send_file().
        self._outbox: list[tuple[int, bytes]] = []
        # Пересборка входящих файлов: transfer_id -> {"meta": FileMeta|None,
        # "chunks": {index: bytes}}. Незавершённые трансферы живут не дольше
        # сессии (см. close()) — best-effort, как и для обычных сообщений.
        self._pending_files: dict[bytes, dict] = {}

    @property
    def can_send(self) -> bool:
        """RESPONDER пишет только после первого принятого сообщения, никто — до approve()."""
        return self._trusted and self._ratchet.can_send

    async def approve(self) -> None:
        """Человек ответил «Продолжить»: показать пришедшее и отправить накопленное."""
        while self._held:
            await self._receive(self._held.pop(0))
        self._trusted = True
        async with self._lock:
            await self._flush_outbox_locked()

    @property
    def is_direct(self) -> bool:
        return self._direct is not None

    def attach_direct(self, transport: Transport) -> None:
        """Подключить прямой канал (вызывать на loop сессии после ``start``)."""
        old = self._direct
        self._direct = transport
        self._direct_task = asyncio.create_task(self._direct_loop(transport))
        if old is not None:
            spawn(old.close())

    async def _direct_loop(self, transport: Transport) -> None:
        try:
            while True:
                await self._handle_frame(await transport.recv())
        except TransportError:
            await self._detach_direct(transport)

    async def _detach_direct(self, transport: Transport) -> None:
        """Прямой умер: сессия живёт на relay, а если и relay мёртв — разрыв."""
        if self._direct is not transport:
            return
        self._direct = None
        try:
            await transport.close()
        except Exception:
            pass
        if self._relay_alive:
            if self._on_direct_closed is not None:
                try:
                    self._on_direct_closed()
                except Exception:
                    pass
        else:
            self._disconnect_once()

    def _disconnect_once(self) -> None:
        if self._disconnected:
            return
        self._disconnected = True
        if self._on_disconnect is not None:
            try:
                self._on_disconnect()
            except Exception:
                pass

    async def send_signal(self, data: str) -> None:
        """Сигналинг WebRTC внутри E2E — не персистится и не показывается. Идёт
        через relay: пир ещё не слушает прямой канал, пока не получит наш answer."""
        async with self._lock:
            if not self.can_send:
                return
            payload = bytes([filetransfer.KIND_SIGNAL]) + data.encode("utf-8")
            await self._seal_and_send(payload, via_relay=self._relay_alive)

    def start(self) -> None:
        """Запустить фоновый цикл приёма (идемпотентно)."""
        if self._recv_task is None:
            self._running = True
            self._recv_task = asyncio.create_task(self._recv_loop())

    async def send(self, text: str) -> None:
        """Зашифровать и отправить ``text``; после успеха — записать и персистить.

        Если отправляющая цепочка ещё не готова (RESPONDER не принял первого
        сообщения), сообщение записывается как ``pending`` и ставится в очередь —
        будет отправлено автоматически при первом входящем (праймится INITIATOR'ом).
        """
        data = text.encode("utf-8")
        if not data:
            return  # пустой payload зарезервирован под prime — не шлём как контент
        payload = bytes([filetransfer.KIND_TEXT]) + data
        async with self._lock:
            if not self.can_send:
                local_id = self._vault.messages.add(
                    self._conv, direction="out", body=data, status="pending"
                )
                self._outbox.append((local_id, payload))
                return
            await self._seal_and_send(payload)
            self._vault.messages.add(
                self._conv, direction="out", body=data, status="sent"
            )

    async def send_file(self, filename: str, mime_type: str, data: bytes) -> int:
        """Отправить файл (META-кадр + N чанков); вернуть local message id.

        Требует ``can_send`` (RESPONDER до первого входящего не может отправлять
        файлы в v1 — бросает ``RuntimeError``; в отличие от ``send()``, файл в
        ``_outbox`` не ставится: очередь рассчитана на цельные независимые
        сообщения, а файл — упорядоченная группа кадров, расширять очередь под
        групповую семантику ради узкого предпраймингового окна не стоит).
        """
        if len(data) > filetransfer.MAX_FILE_SIZE:
            raise ValueError(f"файл превышает лимит {filetransfer.MAX_FILE_SIZE} байт")
        async with self._lock:
            if not self.can_send:
                raise RuntimeError(
                    "канал ещё не готов для отправки файла (примите первое сообщение)"
                )
            transfer_id = os.urandom(filetransfer.TRANSFER_ID_LEN)
            chunks = filetransfer.split_chunks(data)
            meta = filetransfer.FileMeta(
                transfer_id=transfer_id,
                total_size=len(data),
                chunk_size=filetransfer.CHUNK_SIZE,
                chunk_count=len(chunks),
                sha256=hashlib.sha256(data).digest(),
                mime_type=mime_type,
                filename=filename,
            )
            meta_payload = bytes([filetransfer.KIND_FILE_META]) + filetransfer.encode_file_meta(meta)
            await self._seal_and_send(meta_payload)
            for idx, chunk in enumerate(chunks):
                fc = filetransfer.FileChunk(transfer_id=transfer_id, index=idx, data=chunk)
                chunk_payload = bytes([filetransfer.KIND_FILE_CHUNK]) + filetransfer.encode_file_chunk(fc)
                await self._seal_and_send(chunk_payload)
            local_id = self._vault.messages.add(
                self._conv, direction="out", body=data, status="sent",
                kind=filetransfer.kind_for_filename(filename),
                filename=filename, mime_type=mime_type,
            )
        return local_id

    async def send_prime(self) -> None:
        """Отправить prime-кадр (пустой payload), чтобы продвинуть ratchet пира.

        Шлёт INITIATOR при подключении: даёт RESPONDER'у первое сообщение, из
        которого тот выводит свою отправляющую цепочку. Best-effort и не виден в
        истории. No-op, если своя цепочка ещё не готова."""
        async with self._lock:
            if not self.can_send:
                return
            await self._seal_and_send(b"")

    async def _seal_and_send(self, data: bytes, *, via_relay: bool = False) -> None:
        """Запечатать payload и отправить (вызывать под self._lock): по прямому
        каналу, если он есть, при его ошибке — откат на relay."""
        frame = encode_message(Data(self._ratchet.encrypt(data)))
        direct = self._direct
        if direct is not None and not via_relay:
            try:
                await direct.send(frame)
                return
            except TransportError:
                await self._detach_direct(direct)
        if not self._relay_alive:
            raise TransportError("нет живого канала к собеседнику")
        await self._transport.send(frame)

    async def _flush_outbox_locked(self) -> None:
        """Отправить накопленные исходящие (вызывать под self._lock, когда есть cks)."""
        if not self._outbox or not self.can_send:
            return
        while self._outbox:
            local_id, data = self._outbox.pop(0)
            await self._seal_and_send(data)
            self._vault.messages.set_status(local_id, "sent")

    async def _recv_loop(self) -> None:
        try:
            while self._running:
                frame = await self._transport.recv()
                await self._handle_frame(frame)
        except TransportError:
            self._relay_alive = False
            # Обрыв транспорта САМ ПО СЕБЕ (не через close(), тот отменяет задачу
            # через CancelledError, сюда не попадает) — пир пропал. Транспорт
            # мог остаться формально ОТКРЫТЫМ (напр. PEER_LEFT от сервера: наш
            # собственный WS до сервера жив, ушёл только пир) — закрываем сами,
            # иначе соединение зависает навсегда и комната на сервере никогда
            # не опустеет. close() у транспортов идемпотентен (повторный вызов
            # из Session.close(), если её всё же позовут следом, безопасен).
            try:
                await self._transport.close()
            except Exception:
                pass
            # Оповестить вышестоящий слой (P2PService), чтобы он снял «онлайн»
            # и убрал мёртвую сессию из активных — если не живёт прямой канал.
            if self._direct is None:
                self._disconnect_once()

    async def _handle_frame(self, frame: bytes) -> None:
        try:
            msg, _consumed = decode_message(frame)
        except TransportError:
            return  # битый кадр — отбросить, сессия жива
        if not isinstance(msg, Data):
            return
        if self._trusted:
            await self._receive(msg.sealed)
            return
        self._held.append(msg.sealed)
        self._held_size += len(msg.sealed)
        if self._held_size > MAX_HELD:
            raise TransportError("собеседник прислал слишком много до ответа")

    async def _receive(self, sealed: bytes) -> None:
        async with self._lock:
            try:
                plaintext = self._ratchet.decrypt(sealed)
            except DecryptError:
                return
            persist = None  # (kind, filename, mime_type, body) | None
            signal = None
            if plaintext[:1] == bytes([filetransfer.KIND_SIGNAL]):
                signal = plaintext[1:].decode("utf-8", "replace")
            elif plaintext:
                try:
                    persist = self._dispatch_content(plaintext)
                except Exception:
                    persist = None  # неверная часть файла: отбросить, сессия жива
                if persist is not None:
                    kind, filename, mime_type, body = persist
                    self._vault.messages.add(
                        self._conv, direction="in", body=body, status="received",
                        kind=kind, filename=filename, mime_type=mime_type,
                    )
            # Первое входящее могло открыть отправляющую цепочку — флашим очередь.
            await self._flush_outbox_locked()
        if persist is not None and self._on_message is not None:
            self._on_message(persist[3])
        if signal is not None and self._on_signal is not None:
            try:
                self._on_signal(signal)
            except Exception:
                pass

    def _dispatch_content(self, plaintext: bytes):
        """Разобрать kind-тегированный plaintext; вернуть persist-кортеж или
        ``None``, если это ещё не завершённый файловый трансфер (или прайм,
        сюда не попадающий — см. вызывающий код)."""
        kind, body = plaintext[0], plaintext[1:]
        if kind == filetransfer.KIND_TEXT:
            return ("text", None, None, body)
        if kind == filetransfer.KIND_FILE_META:
            return self._on_file_meta(body)
        if kind == filetransfer.KIND_FILE_CHUNK:
            return self._on_file_chunk(body)
        return None  # неизвестный kind — форвард-совместимость, тихо отбросить

    def _on_file_meta(self, body: bytes):
        meta = filetransfer.decode_file_meta(body)
        filetransfer.validate_meta(meta)
        entry = self._pending_files.setdefault(
            meta.transfer_id, {"meta": None, "chunks": {}}
        )
        entry["meta"] = meta
        return self._maybe_complete(meta.transfer_id)

    def _on_file_chunk(self, body: bytes):
        chunk = filetransfer.decode_file_chunk(body)
        entry = self._pending_files.setdefault(
            chunk.transfer_id, {"meta": None, "chunks": {}}
        )
        entry["chunks"][chunk.index] = chunk.data
        return self._maybe_complete(chunk.transfer_id)

    def _maybe_complete(self, transfer_id: bytes):
        entry = self._pending_files.get(transfer_id)
        if entry is None or entry["meta"] is None:
            return None
        meta = entry["meta"]
        if len(entry["chunks"]) < meta.chunk_count:
            return None  # ждём ещё чанки (порядок прихода не важен)
        try:
            full = b"".join(entry["chunks"][i] for i in range(meta.chunk_count))
        except KeyError:
            return None  # дубли/пропуски вместо честного набора 0..chunk_count-1
        del self._pending_files[transfer_id]
        if hashlib.sha256(full).digest() != meta.sha256:
            return None  # повреждённый трансфер — отбросить, сессия жива
        return ("file", meta.filename, meta.mime_type, full)

    async def close(self) -> None:
        self._running = False
        if self._direct_task is not None:
            self._direct_task.cancel()
            self._direct_task = None
        if self._direct is not None:
            try:
                await self._direct.close()
            except Exception:
                pass
            self._direct = None
        if self._recv_task is not None:
            self._recv_task.cancel()
            try:
                await self._recv_task
            except asyncio.CancelledError:
                pass
            self._recv_task = None
        self._pending_files.clear()
        await self._transport.close()
