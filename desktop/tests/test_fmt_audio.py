"""Разбор текста, раскладка альбома и голосовые."""

import array
import math

from mys_desktop import audio, fmt


def test_parse_text_links_and_code():
    parts = fmt.parse("см. https://soufos.ru/about, вот\n```py\nx = 1\n```\nи `y`")
    assert ("link", "https://soufos.ru/about") in parts
    assert ("code", "y") in parts
    assert [p for p in parts if p[0] not in ("text", "link", "code")][0][1:] == ("py", "x = 1")


def test_plural():
    assert [fmt.plural(n, "чат", "чата", "чатов") for n in (1, 3, 5, 11, 21)] == ["1 чат", "3 чата", "5 чатов", "11 чатов", "21 чат"]


def test_voice_survives_encoding(tmp_path):
    pcm = array.array("h", [int(9000 * math.sin(i / 20)) for i in range(audio.RATE)]).tobytes()
    path = str(tmp_path / "v.weba")
    audio.encode(pcm, path)
    with open(path, "rb") as fh:
        back = audio.decode(fh.read())
    assert abs(len(back) - len(pcm)) < len(pcm) * 0.05
    assert audio.peak(back) > 5000 * audio.peak(pcm) / 9000
