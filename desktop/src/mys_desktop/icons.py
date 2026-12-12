"""Значки: сетка 20×20, те же рисунки, что на сайте (server/web/static/js/ui.js).

Рисуем их сами: SVG в окне Flet выходит без сглаживания, рваными линиями."""

from __future__ import annotations

import io
import math
import re
from functools import lru_cache

from PIL import Image, ImageDraw

PATHS = {
    "plus": "M10 3v14M3 10h14",
    "close": "M4 4l12 12M16 4L4 16",
    "back": "M13 3l-7 7 7 7",
    "next": "M7 3l7 7-7 7",
    "send": "M3 10h14M11 4l6 6-6 6",
    "down": "M10 3v14M4 11l6 6 6-6",
    "up": "M10 17V3M4 9l6-6 6 6",
    "reply": "M8 4L3 9l5 5M3 9h11l3 3v4",
    "forward": "M12 4l5 5-5 5M17 9H6l-3 3v4",
    "search": "M6.5 3h4L14 6.5v4L10.5 14h-4L3 10.5v-4zM12.25 12.25L17 17",
    "more": "M9.25 3.25h1.5v1.5h-1.5zM9.25 9.25h1.5v1.5h-1.5zM9.25 15.25h1.5v1.5h-1.5z",
    "settings": "M3 6h6M14 6h3M9 3.5h5v5H9zM3 14h3M11 14h6M6 11.5h5v5H6z",
    "archive": "M3 4h14v4H3zM4.5 8v9h11V8M8 11.5h4",
    "clip": "M14.5 6V14.364L11.864 17H8.136L5.5 14.364V4.757L7.257 3H9.743L11.5 4.757V13.121L10.621 14H9.379L8.5 13.121V6",
    "mic": "M8 3h4v8H8zM5 9v2l3 3h4l3-3V9M10 14v3M7 17h6",
    "pin": "M7 3h6v6l3 3H4l3-3zM10 12v5",
    "edit": "M3 17v-4L13 3l4 4L7 17zM10.5 5.5l4 4",
    "copy": "M7 7h10v10H7zM13 7V3H3v10h4",
    "trash": "M3 6h14M7 6V3h6v3M5 6v11h10V6M8.5 9.5v4M11.5 9.5v4",
    "save": "M10 3v9M6 8l4 4 4-4M3 13v4h14v-4",
    "check": "M3 10l5 5 9-9",
    "checks": "M1 10l4.5 4.5L13 7M10 14l.5.5L18 7",
    "select": "M3 3h14v14H3zM6 10l3 3 5-5",
    "file": "M4 3h8l4 4v10H4zM12 3v4h4",
    "image": "M3 4h14v12H3zM3 13l4-4 4 4 2-2 4 4M12.5 6.5H14V8h-1.5z",
    "gif": "M3 4h14v12H3zM8 8H5.5v4H8v-2M10 8v4M12.5 12V8H15M12.5 10h2",
    "play": "M7 3l7 7-7 7z",
    "pause": "M5 4h3v12H5zM12 4h3v12h-3z",
    "poll": "M4 17v-7M10 17V3M16 17V7",
    "clock": "M7 3h6l4 4v6l-4 4H7l-4-4V7zM10 6v4l3 3",
    "info": "M7 3h6l4 4v6l-4 4H7l-4-4V7zM10 9.5v4M10 6.5v.2",
    "user": "M8 3h4l2 2v3l-2 2H8L6 8V5zM3 17v-2l2-2h10l2 2v2",
    "sun": "M8.5 6.5h3l2 2v3l-2 2h-3l-2-2v-3zM10 2v1.5M10 16.5V18M2 10h1.5M16.5 10H18M4.3 4.3l1 1M15.7 4.3l-1 1M4.3 15.7l1-1M15.7 15.7l-1-1",
    "moon": "M9 3H7L3 7v6l4 4h6l4-4v-2h-5L9 8z",
    "p2p": "M3 3h5v5H3zM12 12h5v5h-5zM8 8l4 4",
    "minimize": "M4 14h12",
    "maximize": "M4 4h12v12H4z",
    "restore": "M7 7V3h10v10h-4M3 7h10v10H3z",
}
FINE = {"clip", "gif", "image"}  # мелкие детали: на обычном экране толстая линия их заливает


def lines(path: str) -> list[tuple[list[tuple[float, float]], bool]]:
    """Ломаные из записи SVG: [(точки, замкнута)]. Хватает команд M, L, H, V и Z."""
    out, pts, x, y, cmd = [], [], 0.0, 0.0, ""
    tokens = re.findall(r"[a-zA-Z]|-?(?:\d+\.?\d*|\.\d+)", path)
    while tokens:
        if tokens[0].isalpha():
            cmd = tokens.pop(0)
        if cmd in "zZ":
            out.append((pts, True))
            x, y = pts[0]
            pts = []
            continue
        rel, kind = cmd.islower(), cmd.upper()
        nx = float(tokens.pop(0)) + (x if rel else 0) if kind != "V" else x
        ny = float(tokens.pop(0)) + (y if rel else 0) if kind != "H" else y
        if kind == "M":
            if pts:
                out.append((pts, False))
            pts = []
            cmd = "l" if rel else "L"
        elif not pts:
            pts = [(x, y)]
        x, y = nx, ny
        pts.append((x, y))
    return out + ([(pts, False)] if pts else [])


@lru_cache(512)
def png(name: str, px: int, stroke: int, color: str) -> bytes:
    """Значок px×px точек; stroke — толщина линии в целых точках, color — #rrggbb или #aarrggbb."""
    k = 8  # рисуем крупнее и уменьшаем: отсюда сглаживание
    if name in FINE and px < 24 and stroke > 1:
        stroke -= 1
    half, odd = (stroke * k - 1) / 2, stroke % 2 / 2  # -1: Pillow закрашивает и саму границу фигуры

    def snap(v: float) -> float:
        """Край линии — ровно на границу точек экрана, иначе он выходит серым."""
        return (round(v * px / 20 - odd) + odd) * k - 0.5
    mask = Image.new("L", (px * k, px * k))
    draw = ImageDraw.Draw(mask)
    for pts, closed in lines(PATHS[name]):
        p = [(snap(x), snap(y)) for x, y in pts]
        if closed:
            p.append(p[0])
        # Отрезок, сжавшийся в точку (точка над «i»), остаётся квадратиком
        dirs = [((bx - ax) / d, (by - ay) / d) if (d := math.dist((ax, ay), (bx, by))) else (0, 1) for (ax, ay), (bx, by) in zip(p, p[1:])]
        for i, (ux, uy) in enumerate(dirs):
            (ax, ay), (bx, by) = p[i], p[i + 1]
            if not closed and i == 0:
                ax, ay = ax - ux * half, ay - uy * half
            if not closed and i == len(dirs) - 1:
                bx, by = bx + ux * half, by + uy * half
            nx, ny = -uy * half, ux * half
            draw.polygon([(ax + nx, ay + ny), (bx + nx, by + ny), (bx - nx, by - ny), (ax - nx, ay - ny)], fill=255)
            if i == len(dirs) - 1 and not closed:
                continue
            vx, vy = dirs[(i + 1) % len(dirs)]  # острый угол между соседними отрезками
            jx, jy = p[i + 1]
            t = half / max(0.3, 1 + ux * vx + uy * vy)
            for side in (1, -1):
                draw.polygon([(jx, jy), (jx - uy * half * side, jy + ux * half * side), (jx - (uy + vy) * t * side, jy + (ux + vx) * t * side),
                              (jx - vy * half * side, jy + vx * half * side)], fill=255)
    return _paint(mask, px, color)


@lru_cache(32)
def corner(px: int, color: str) -> bytes:
    """Уголок ◢ перед заголовком."""
    mask = Image.new("L", (px * 8, px * 8))
    ImageDraw.Draw(mask).polygon([(px * 8, 0), (px * 8, px * 8), (0, px * 8)], fill=255)
    return _paint(mask, px, color)


def _paint(mask: Image.Image, px: int, color: str) -> bytes:
    rgb, alpha = color[-6:], int(color[1:3], 16) / 255 if len(color) == 9 else 1
    img = Image.new("RGBA", (px, px), "#" + rgb)
    img.putalpha(mask.resize((px, px), Image.Resampling.BOX).point(lambda v: round(v * alpha)))
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()
