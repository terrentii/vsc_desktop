"""Flet-версия: лента сообщений и общий UI без запуска клиента Flutter."""

import datetime as dt

import pytest

pytest.importorskip("flet")

from mys_flet.widgets import chat_view  # noqa: E402
from mys_flet.widgets.chat_view import ChatView  # noqa: E402


def _view():
    calls = []
    v = ChatView(on_media_fetch=lambda i: calls.append(("fetch", i)),
                 on_reply=lambda i: calls.append(("reply", i)),
                 on_edit=lambda i: calls.append(("edit", i)),
                 on_delete=lambda i: calls.append(("delete", i)),
                 on_save_file=lambda n, b: calls.append(("save", n)))
    return v, calls


def _msg(i, direction="in", body=b"hi", **kw):
    return dict(id=i, direction=direction, body=body, sent_at=None, **kw)


def test_split_segments_matches_qt():
    assert chat_view._split_segments("a ```x``` b") == [(False, "a "), (True, "x"), (False, " b")]
    assert chat_view._split_segments("```open") == [(False, "```open")]


def test_fmt_when_today_and_yesterday():
    now = dt.datetime.now().replace(hour=15, minute=27)
    assert chat_view._fmt_when(now.timestamp()) == "сегодня 15:27"
    assert chat_view._fmt_when((now - dt.timedelta(days=1)).timestamp()) == "вчера 15:27"
    assert chat_view._fmt_when(None) == ""


def test_display_text_kinds():
    assert chat_view._display_text(_msg(1, kind="file", body=None, filename="a.pdf")) == \
        "📎 a.pdf — нажмите, чтобы загрузить"
    assert chat_view._display_text(_msg(1, kind="image", body=b"x" * 2048, filename="p.png")) == \
        "🖼 p.png (2 КБ)"


def test_show_messages_authors_and_own_sender():
    v, _ = _view()
    v.show_messages([_msg(1, "out"), _msg(2, sender="bob"), _msg(3, sender="me")],
                    peer_label="Чат", own_label="me", own_sender="me")
    assert v.count() == 3
    assert [r["author"] for r in v.rows] == ["me", "bob", "me"]
    assert v.rows[2]["direction"] == "out"  # своё из веба — как своё


def test_actions_only_with_wire_and_enabled():
    v, _ = _view()
    v.show_messages([_msg(1, "out", wire_seq=7), _msg(2, "in", wire_seq=8), _msg(3, "out")])
    assert v._actions_for(v.rows[0]) == []  # «Центр» без сессии
    v.actions_enabled = True
    assert v._actions_for(v.rows[0]) == ["ОТВЕТИТЬ", "ИЗМЕНИТЬ", "УДАЛИТЬ"]
    assert v._actions_for(v.rows[1]) == ["ОТВЕТИТЬ"]
    assert v._actions_for(v.rows[2]) == []  # не подтверждено сервером


def test_file_click_fetches_then_saves():
    v, calls = _view()
    v.show_messages([_msg(5, kind="file", body=None, filename="a.bin")])
    v._file_clicked(v.rows[0])
    v.show_messages([_msg(5, kind="file", body=b"123", filename="a.bin")])
    v._file_clicked(v.rows[0])
    assert calls == [("fetch", 5), ("save", "a.bin")]
