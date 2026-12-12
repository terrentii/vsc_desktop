from mys_desktop.recent import Recent


def msg(i, room=1, **more):
    return {"id": i, "room_id": room, "body": str(i), **more}


def test_keeps_five_latest():
    r = Recent()
    r.put(1, [msg(i) for i in range(1, 9)], [1])
    assert [m["id"] for m in r.get(1)] == [4, 5, 6, 7, 8]
    r.add(msg(10))
    r.add(msg(9))  # события могут прийти не по порядку
    r.add(msg(10))
    assert [m["id"] for m in r.get(1)] == [6, 7, 8, 9, 10]


def test_only_ten_most_opened_chats():
    rooms = list(range(1, 13))
    r = Recent({12: 5, 11: 2})
    for i in rooms:
        r.put(i, [msg(1, i)], rooms)
    assert [i for i in rooms if r.get(i)] == [1, 2, 3, 4, 5, 6, 7, 8, 11, 12]
    r.opens[10] = 9
    r.put(10, [msg(1, 10)], rooms)
    assert r.get(10) and not r.get(8)
    r.add(msg(2, 8))  # чат вне десятки новыми сообщениями не возвращается
    assert not r.get(8)


def test_follows_changes():
    r = Recent()
    r.put(1, [msg(1, poll={"mine": [2]}), msg(2, reply_to={"id": 1}), msg(3)], [1])
    r.edit({"room_id": 1, "id": 3, "body": "новое"})
    r.update(msg(1, poll={"total": 4}))
    assert r.get(1)[2]["body"] == "новое" and r.get(1)[0]["poll"] == {"total": 4, "mine": [2]}
    r.delete(1, 1)
    assert [m["id"] for m in r.get(1)] == [2, 3] and r.get(1)[0]["reply_to"] is None
    r.forget(1)
    assert r.get(1) == []
