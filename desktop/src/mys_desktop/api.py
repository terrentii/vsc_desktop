"""Сервер «Центра»: запросы, загрузка файлов частями, живое соединение."""

from __future__ import annotations

import asyncio
import json
import os
from collections.abc import AsyncIterator, Callable

import httpx
import websockets

SERVER = os.environ.get("MYS_SERVER", "https://soufos.ru").rstrip("/")

ERRORS = {
    "unauthorized": "Сначала войдите",
    "forbidden": "У вас нет доступа",
    "not_found": "Не найдено",
    "bad_request": "Проверьте, всё ли заполнено правильно",
    "invalid_credentials": "Неверный логин или пароль",
    "rate_limited": "Слишком много попыток. Подождите немного",
    "username_taken": "Этот логин занят",
    "name_taken": "Это чужой логин, выберите другое имя",
    "weak_password": "Пароль слишком короткий, нужно хотя бы 4 символа",
    "invalid_username": "Для логина подойдут буквы, цифры и _, от 3 до 32 символов",
    "user_not_found": "Пользователя с таким логином нет",
    "self": "Это ваш логин",
    "pending_invite": "Приглашение ещё не приняли",
    "too_large": "Файл слишком большой",
    "guest_too_large": "Без аккаунта можно отправить файл до 100 МБ",
    "wrong_password": "Текущий пароль не подошёл",
    "bad_image": "Не получилось открыть картинку. Попробуйте PNG, JPEG или WebP",
    "bad_gif": "Нужен GIF, MP4 или WebM не больше 20 МБ",
    "empty_message": "Сообщение пустое",
    "too_many_files": "За раз можно отправить до 10 файлов",
    "media_not_found": "Файл уже удалён с сервера",
    "closed": "Опрос уже закрыт",
    "bad_time": "Выберите время в пределах ближайшего года",
    "too_long": "Слишком длинный текст",
    "creator": "Вы создали эту комнату, её можно только удалить",
    "dialog": "В диалоге так нельзя",
    "not_eligible": "Для диалога в комнате должно быть двое",
    "no_proposal": "Предложение уже отменили",
    "offline": "Нет связи с сервером",
}


class ApiError(Exception):
    def __init__(self, code: str, status: int = 0):
        super().__init__(ERRORS.get(code, "На сервере ошибка. Попробуйте ещё раз"))
        self.code, self.status = code, status


class Api:
    def __init__(self, server: str = SERVER, token: str | None = None):
        self.server, self.token = server, token
        self._http = httpx.AsyncClient(base_url=server + "/api", timeout=httpx.Timeout(30, write=120))
        self._ws = None
        self._forgetting: set[asyncio.Task] = set()

    def _headers(self) -> dict:
        return {"Authorization": f"Bearer {self.token}"} if self.token else {}

    async def _send(self, method: str, path: str, **kw) -> httpx.Response:
        try:
            r = await self._http.request(method, path, headers=self._headers(), **kw)
        except httpx.HTTPError as e:
            raise ApiError("offline") from e
        if r.is_success:
            return r
        try:
            code = r.json()["error"]
        except (ValueError, KeyError, TypeError):
            code = "server"
        raise ApiError(code, r.status_code)

    async def __call__(self, method: str, path: str, body: dict | None = None, **kw):
        r = await self._send(method, path, **({"json": body} if body is not None else {}), **kw)
        return r.json() if r.content else None

    async def get_bytes(self, path: str) -> bytes:
        return (await self._send("GET", path)).content

    async def download(self, path: str, target: str) -> None:
        """Большой файл — сразу на диск; недокачанный не оставляем под настоящим именем."""
        part = target + ".part"
        try:
            async with self._http.stream("GET", path, headers=self._headers()) as r:
                if not r.is_success:
                    raise ApiError("not_found" if r.status_code == 404 else "server", r.status_code)
                with open(part, "wb") as f:
                    async for chunk in r.aiter_bytes(1 << 16):
                        f.write(chunk)
            os.replace(part, target)
        except httpx.HTTPError as e:
            raise ApiError("offline") from e
        finally:
            if os.path.exists(part):
                os.remove(part)

    async def upload(self, room_id: int, name: str, path: str, options: dict,
                     progress: Callable[[float], None]) -> dict:
        """Загрузить файл частями; после обрыва продолжаем с принятого места."""
        size = os.path.getsize(path)
        u = await self("POST", f"/rooms/{room_id}/uploads", {"name": name, "size": size, **options})
        offset = fails = 0
        try:
            with open(path, "rb") as f:
                while offset < size:
                    f.seek(offset)
                    try:
                        chunk = f.read(u["chunk"])
                        offset = (await self("PUT", f"/uploads/{u['id']}?offset={offset}", content=chunk))["offset"]
                        fails = 0
                    except ApiError as e:
                        fails += 1
                        if 0 < e.status < 500 or fails > 8:
                            raise
                        await asyncio.sleep(min(15, 0.5 * 2 ** fails))
                        try:
                            offset = (await self("GET", f"/uploads/{u['id']}"))["offset"]
                        except ApiError:
                            pass
                    progress(offset / size)
            return await self("POST", f"/uploads/{u['id']}/finish")
        except BaseException:  # и отмена тоже: иначе недогруженное лежит на сервере до уборки
            t = asyncio.ensure_future(self._forget(u["id"]))
            self._forgetting.add(t)
            t.add_done_callback(self._forgetting.discard)
            raise

    async def _forget(self, upload_id) -> None:
        try:
            await self("DELETE", f"/uploads/{upload_id}")
        except ApiError:
            pass

    async def events(self) -> AsyncIterator[dict]:
        """События сервера; сам переподключается и сообщает об обрыве кадром ``closed``."""
        attempt = 0
        while True:
            try:
                async with websockets.connect("ws" + self.server.removeprefix("http") + "/ws", max_size=2 ** 24) as ws:
                    await ws.send(json.dumps({"type": "auth", "token": self.token}))
                    self._ws = ws
                    async for raw in ws:
                        e = json.loads(raw)
                        if e["type"] == "ready":
                            attempt = 0
                        yield e
                        if e["type"] == "error":
                            return
            except (OSError, TimeoutError, websockets.WebSocketException):
                pass
            finally:
                self._ws = None
            yield {"type": "closed"}
            await asyncio.sleep(min(30, 2 ** attempt))
            attempt += 1

    async def push(self, frame: dict) -> None:
        try:
            if self._ws:
                await self._ws.send(json.dumps(frame))
        except websockets.WebSocketException:
            pass

    async def close(self) -> None:
        await self._http.aclose()
