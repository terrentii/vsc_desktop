"""Время, размеры, разбор текста — без интерфейса."""

from __future__ import annotations

import math
import re
from datetime import datetime, timedelta, timezone

MONTHS = "января февраля марта апреля мая июня июля августа сентября октября ноября декабря".split()
DAYS = "пн вт ср чт пт сб вс".split()


def when(s: str) -> datetime:
    """Сервер отдаёт UTC без пояса; показываем местное."""
    d = datetime.fromisoformat(s.replace("Z", "+00:00"))
    return (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).astimezone()


def hm(d: datetime) -> str:
    return f"{d:%H:%M}"


def day_name(d: datetime) -> str:
    now = datetime.now().astimezone()
    if d.date() == now.date():
        return "Сегодня"
    if d.date() == (now - timedelta(days=1)).date():
        return "Вчера"
    return f"{d.day} {MONTHS[d.month - 1]}" + (f" {d.year}" if d.year != now.year else "")


def short_time(d: datetime) -> str:
    now = datetime.now().astimezone()
    if d.date() == now.date():
        return hm(d)
    if now - d < timedelta(days=6):
        return DAYS[d.weekday()]
    return f"{d:%d.%m}" if d.year == now.year else f"{d:%d.%m.%y}"


def size(n: float) -> str:
    units, i = ("Б", "КБ", "МБ", "ГБ"), 0
    while n >= 1024 and i < 3:
        n, i = n / 1024, i + 1
    return (f"{n:.1f}" if i and n < 10 else str(round(n))) + " " + units[i]


def duration(s: float | None) -> str:
    return f"{int(s or 0) // 60}:{int(s or 0) % 60:02d}"


def plural(n: int, one: str, few: str, many: str) -> str:
    d, t = n % 10, n % 100
    return f"{n} " + (one if d == 1 and t != 11 else few if 2 <= d <= 4 and not 12 <= t <= 14 else many)


def snippet(m: dict) -> str:
    if m.get("body"):
        return m["body"][:60]
    a = m.get("attachments") or []
    if len(a) > 1:
        return f"Альбом, {len(a)}"
    if not a:
        return ""
    return {"image": "Изображение", "gif": "GIF", "voice": "Голосовое сообщение",
            "video": "Видео"}.get(a[0]["kind"]) or a[0]["name"]


_PART = re.compile(r"(```[\s\S]+?```\n?|`[^`\n]+`|https?://[^\s<>\"'`]+)", re.I)


def parse(text: str) -> list[tuple[str, ...]]:
    """Куски текста: ('text', s), ('link', url), ('code', s), ('block', язык, код)."""
    out: list[tuple[str, ...]] = []
    for part in _PART.split(text):
        if not part:
            continue
        block = part.rstrip()
        if block.startswith("```") and block.endswith("```") and len(block) > 6:
            m = re.match(r"^(?:([\w+#-]+)\n)?([\s\S]*)$", block[3:-3])
            out.append(("block", m[1] or "", re.sub(r"^\n|\n$", "", m[2])))
        elif re.fullmatch(r"`[^`]+`", part):
            out.append(("code", part[1:-1]))
        elif re.match(r"https?://", part, re.I):
            url = re.sub(r"[.,;:!?)\]}»]+$", "", part)
            out.append(("link", url))
            if part[len(url):]:
                out.append(("text", part[len(url):]))
        else:
            out.append(("text", part))
    return out


def arrange(ratios: list[float]) -> list[list[int]]:
    """Ряды альбома: порядок фото сохраняем, режем как можно меньше (как gallery.js на сайте)."""
    best, least = [[0]], math.inf
    for cuts in range(2 ** (len(ratios) - 1)):  # до 10 файлов, это 512 вариантов
        rows = [[0]]
        for i in range(1, len(ratios)):
            if cuts & (1 << (i - 1)):
                rows.append([i])
            else:
                rows[-1].append(i)
        heights = [1 / sum(ratios[i] for i in r) for r in rows]
        cost = sum(math.log(h / 0.5) ** 2 for h in heights) / len(rows) + 2 * max(0, sum(heights) - 1.25)
        if cost < least:
            least, best = cost, rows
    return best
