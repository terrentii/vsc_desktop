"""Последние сообщения самых открываемых чатов, чтобы чат показывался сразу, не дожидаясь сервера.

Лежат только в памяти: 10 чатов по 5 сообщений, лишнее выбрасывается само."""

from __future__ import annotations

CHATS, KEEP = 10, 5


class Recent:
    def __init__(self, opens: dict[int, int] | None = None):
        self.opens = dict(opens or {})  # чат → сколько раз его открывали
        self._msgs: dict[int, list[dict]] = {}

    def top(self, rooms: list[int]) -> list[int]:
        """Самые открываемые; при равенстве — в том порядке, в каком чаты стоят в списке."""
        return sorted(rooms, key=lambda i: -self.opens.get(i, 0))[:CHATS]

    def get(self, room_id: int) -> list[dict]:
        return list(self._msgs.get(room_id, []))

    def put(self, room_id: int, msgs: list[dict], rooms: list[int]) -> None:
        top = self.top(rooms)
        self._msgs = {i: m for i, m in self._msgs.items() if i in top}
        if room_id in top:
            self._msgs[room_id] = msgs[-KEEP:]

    def forget(self, room_id: int) -> None:
        self._msgs.pop(room_id, None)
        self.opens.pop(room_id, None)

    def add(self, m: dict) -> None:
        if (old := self._msgs.get(m["room_id"])) is not None:
            rest = [x for x in old if x["id"] != m["id"]]
            self._msgs[m["room_id"]] = sorted([*rest, m], key=lambda x: x["id"])[-KEEP:]

    def edit(self, e: dict) -> None:
        for m in self._msgs.get(e["room_id"], []):
            if m["id"] == e["id"]:
                m["body"], m["edited"] = e["body"], True

    def update(self, new: dict) -> None:
        for m in self._msgs.get(new["room_id"], []):
            if m["id"] == new["id"]:
                if new.get("poll") and not new["poll"].get("mine"):
                    new["poll"]["mine"] = (m.get("poll") or {}).get("mine") or []
                m.update(new)

    def delete(self, room_id: int, message_id: int) -> None:
        if room_id in self._msgs:
            self._msgs[room_id] = [m for m in self._msgs[room_id] if m["id"] != message_id]
            for m in self._msgs[room_id]:
                if (m.get("reply_to") or {}).get("id") == message_id:
                    m["reply_to"] = None
