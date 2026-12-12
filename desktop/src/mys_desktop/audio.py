"""Голосовые: запись с микрофона и проигрывание. Кодирует и раскодирует PyAV, звук идёт через PortAudio."""

from __future__ import annotations

import array
import asyncio
import io
import math
import os
import tempfile
from collections.abc import Callable

import av

RATE = 48000
TICK = 3840  # 80 мс: один столбик громкости


def _sound():
    try:
        import sounddevice
        return sounddevice
    except OSError:  # в системе нет PortAudio
        return None


def decode(data: bytes) -> bytes:
    """Любой звук → моно, 16 бит, 48 кГц."""
    out, to = bytearray(), av.AudioResampler(format="s16", layout="mono", rate=RATE)
    with av.open(io.BytesIO(data)) as f:
        for frame in f.decode(audio=0):
            for x in to.resample(frame):
                out += bytes(x.planes[0])[:x.samples * 2]
        for x in to.resample(None):
            out += bytes(x.planes[0])[:x.samples * 2]
    return bytes(out)


def encode(pcm: bytes, path: str) -> None:
    """Моно 48 кГц → Opus в WebM, как пишет браузер."""
    with av.open(path, "w", format="webm") as f:
        stream = f.add_stream("libopus", rate=RATE, layout="mono", bit_rate=32000)
        for at in range(0, len(pcm), 1920):
            piece = pcm[at:at + 1920].ljust(1920, b"\0")
            frame = av.AudioFrame(format="s16", layout="mono", samples=960)
            frame.planes[0].update(piece)
            frame.sample_rate, frame.pts = RATE, at // 2
            f.mux(stream.encode(frame))
        f.mux(stream.encode(None))


def peak(pcm: bytes) -> int:
    """Громкость куска 0…100; корень — чтобы тихую речь тоже было видно."""
    a = array.array("h", pcm)
    return round(100 * math.sqrt(max(max(a), -min(a)) / 32768)) if a else 0


def squeeze(levels: list[int], n: int = 48) -> list[int]:
    return [max([0, *levels[i * len(levels) // n:(i + 1) * len(levels) // n + 1]]) for i in range(n)]


class Player:
    """Один проигрыватель на приложение: новое голосовое останавливает прежнее."""

    def __init__(self, fetch: Callable, fail: Callable[[str], None]):
        self._fetch, self._fail = fetch, fail
        self.key: str | None = None
        self.watch: Callable | None = None
        self._pcm, self._at, self._out, self._timer = b"", 0, None, None

    @property
    def playing(self) -> bool:
        return self._out is not None

    @property
    def position(self) -> float:
        return self._at / 2 / RATE

    async def toggle(self, key: str, path: str, watch: Callable) -> None:
        sd = _sound()
        if sd is None:
            return self._fail("Звук недоступен: в системе нет PortAudio")
        was = self.key == key and self.playing
        self.stop()
        if was:
            return
        if self.key != key:
            old, self.key = self.watch, None
            if old:
                old()
            pcm = await asyncio.to_thread(decode, await self._fetch(path))
            self.key, self._pcm, self._at = key, pcm, 0
        self.watch = watch
        if self._at >= len(self._pcm):
            self._at = 0

        def feed(out, frames, _time, _status):
            piece = self._pcm[self._at:self._at + frames * 2]
            out[:] = piece.ljust(frames * 2, b"\0")
            self._at += len(piece)
            if len(piece) < frames * 2:
                raise sd.CallbackStop
        try:
            self._out = sd.RawOutputStream(samplerate=RATE, channels=1, dtype="int16", callback=feed)
            self._out.start()
        except sd.PortAudioError:
            self._out = None
            return self._fail("Не получилось включить звук")
        self._timer = asyncio.ensure_future(self._tick())

    async def _tick(self) -> None:
        while self._out and self._out.active:
            if self.watch:
                self.watch()
            await asyncio.sleep(0.15)
        self._at = 0
        self.stop()

    def seek(self, seconds: float) -> None:
        self._at = max(0, min(len(self._pcm), int(seconds * RATE) * 2))
        if self.watch:
            self.watch()

    def stop(self) -> None:
        out, self._out = self._out, None
        if out:
            out.close()
        if self._timer and self._timer is not asyncio.current_task():
            self._timer.cancel()
        self._timer = None
        if self.watch:
            self.watch()


class Recorder:
    """Запись с микрофона. ``on_level`` получает громкость раз в 80 мс (в цикле событий)."""

    def __init__(self, on_level: Callable[[int], None]):
        sd = _sound()
        if sd is None:
            raise RuntimeError("Звук недоступен: в системе нет PortAudio")
        self.pcm, self.levels, loop = bytearray(), [], asyncio.get_running_loop()

        def got(data):
            self.pcm += data
            self.levels.append(peak(data))
            on_level(self.levels[-1])
        try:
            self._in = sd.RawInputStream(samplerate=RATE, channels=1, dtype="int16", blocksize=TICK,
                                         callback=lambda data, *_: loop.call_soon_threadsafe(got, bytes(data)))
            self._in.start()
        except sd.PortAudioError as e:
            raise RuntimeError("Микрофон не найден или к нему нет доступа") from e

    @property
    def seconds(self) -> float:
        return len(self.pcm) / 2 / RATE

    def stop(self) -> None:
        self._in.close()

    async def save(self) -> tuple[str, dict]:
        fd, path = tempfile.mkstemp(suffix=".weba", prefix="mys-")
        os.close(fd)
        await asyncio.to_thread(encode, bytes(self.pcm), path)
        return path, {"peaks": squeeze(self.levels), "duration": round(self.seconds, 1)}
