"""Одно сообщение: текст, вложения, голосовое, опрос, превью ссылки."""

from __future__ import annotations

import base64
import re

import flet as ft

from mys_desktop import theme
from mys_desktop.fmt import arrange, duration, hm, parse, plural, size, when
from mys_desktop.ui import block, c, edge, icon, icon_button, only, refresh, text

VISUAL = {"image", "gif", "video"}


def media_path(m: dict, a: dict, query: str = "") -> str:
    return f"/rooms/{m['room_id']}/media/{a['file']}{query}"


def _style(size_: float = 18, color: str | None = None, **kw) -> ft.TextStyle:
    return ft.TextStyle(size=size_, color=color or c("ink"), height=1.45, letter_spacing=size_ * 0.02, **kw)


class Render:
    """Рисует сообщения одного чата; ``chat`` даёт действия."""

    def __init__(self, chat):
        self.chat, self.app = chat, chat.app

    def meta(self, m: dict, read: bool) -> tuple[ft.Control, float]:
        """Время и отметки вместе с шириной: под неё в последней строке текста оставляем место."""
        r, parts = self.app.room, []
        if m.get("pinned"):
            parts.append(icon("pin", 14, c("muted")))
        label = ("изменено " if m.get("edited") else "") + hm(when(m["created_at"]))
        parts.append(text(label, 14, c("muted")))
        if m.get("pending"):
            if not m.get("failed"):
                parts.append(icon("clock", 14, c("muted")))
        elif m["sender"] == self.app.me and r and r["is_dialog"]:
            parts.append(icon("checks" if read else "check", 14, c("muted")))
        return ft.Row(parts, spacing=4, tight=True), len(label) * 7.6 + 18 * (len(parts) - 1) + 12

    def body(self, value: str, tail: float = 0) -> list[ft.Control]:
        """Текст со ссылками и блоками кода. tail — сколько места оставить в конце под время."""
        out: list[ft.Control] = []
        spans: list[ft.TextSpan] = []

        def flush(last=False):
            if last and tail and spans:
                spans.append(ft.TextSpan("  ", ft.TextStyle(size=4, letter_spacing=tail / 2)))
            if spans:
                out.append(ft.Text(spans=list(spans)))
                spans.clear()
        for kind, *v in parse(value):
            if kind == "text":
                spans.append(ft.TextSpan(v[0], _style()))
            elif kind == "code":
                spans.append(ft.TextSpan(v[0], ft.TextStyle(size=15, font_family=theme.FONT_CODE, weight=ft.FontWeight.W_400, color=c("ink"), bgcolor=c("paper-2"), height=1.6)))
            elif kind == "link":
                spans.append(ft.TextSpan(v[0], _style(color=c("blue"), decoration=ft.TextDecoration.UNDERLINE, decoration_color=c("blue")),
                                         on_click=self.app.ui.on(self.app.launch, v[0])))
            else:
                if spans and spans[-1].text:
                    spans[-1].text = spans[-1].text.rstrip("\n")
                flush()
                out.append(self._code(*v))
        flush(True)
        return out

    def _code(self, lang: str, code: str) -> ft.Control:
        lang = lang or "code"
        head = ft.Container(ft.Row([text("//// " + lang, 14, caps=True), ft.Container(
            text("Копировать", 14, c("muted"), caps=True, spacing=0.08), on_click=self.app.ui.on(self.app.ui.copy, code))],
            alignment=ft.MainAxisAlignment.SPACE_BETWEEN, spacing=16), bgcolor=c("paper"), border=only(bottom=True),
            padding=ft.Padding.symmetric(horizontal=10, vertical=4))
        fence = "~" * (max([3, *(len(x) + 1 for x in re.findall(r"~{3,}", code))]))
        view = ft.Markdown(f"{fence}{lang if re.fullmatch(r'[A-Za-z0-9+#-]+', lang) else ''}\n{code}\n{fence}",
                           extension_set=ft.MarkdownExtensionSet.GITHUB_FLAVORED,
                           code_theme=self._code_theme(),
                           code_style_sheet=ft.MarkdownStyleSheet(code_text_style=ft.TextStyle(size=15, font_family=theme.FONT_CODE, weight=ft.FontWeight.W_400, height=1.5),
                                                                  codeblock_decoration=ft.BoxDecoration(bgcolor=c("paper-2")),
                                                                  codeblock_padding=ft.Padding.symmetric(horizontal=6, vertical=4)))
        return ft.Container(ft.Column([head, view], spacing=0, tight=True, horizontal_alignment=ft.CrossAxisAlignment.STRETCH),
                            bgcolor=c("paper-2"), border=edge(), margin=ft.Margin.symmetric(vertical=8), width=min(820, self.chat.width - 150))

    @staticmethod
    def _code_theme() -> ft.MarkdownCustomCodeTheme:
        blue, green, muted = (ft.TextStyle(color=c(x)) for x in ("blue", "green", "muted"))
        return ft.MarkdownCustomCodeTheme(root=ft.TextStyle(color=c("ink"), bgcolor=c("paper-2")), keyword=blue, built_in=blue, literal=blue, type=blue,
                                          string=green, number=green, attr=green, comment=muted)

    # Вложения

    def gallery(self, m: dict, pics: list[tuple[dict, int]], bare: bool) -> ft.Control:
        sizes = [(a.get("w") or 1200, a.get("h") or 900) for a, _ in pics]
        alone, limit = len(pics) == 1, min(420, self.chat.width * 0.72)
        ratios = [min(3, max(0.46, w / h)) if alone else min(1.9, max(0.6, w / h)) for w, h in sizes]
        if alone:
            w = min(limit, 440 * ratios[0], max(160, sizes[0][0]))
            whole = sizes[0][0] / sizes[0][1] != ratios[0]  # слишком узкое или длинное — целиком, с полями
            inner: ft.Control = self._pic(m, *pics[0], w, w / ratios[0], whole)
        else:
            w, rows = limit, []
            for row in arrange(ratios):
                free = w - 3 * (len(row) - 1)
                h = free / sum(ratios[i] for i in row)
                rows.append(ft.Row([self._pic(m, *pics[i], h * ratios[i], h) for i in row], spacing=3, tight=True))
            inner = ft.Column(rows, spacing=3, tight=True)
        return ft.Container(inner, bgcolor=c("ink"), border=None if bare else edge(), margin=0 if bare else ft.Margin.symmetric(vertical=6), width=w if bare else w + 3)

    def _pic(self, m: dict, a: dict, i: int, w: float, h: float, whole: bool = False) -> ft.Control:
        box = ft.Container(width=w, height=h, bgcolor=c("paper-2"), clip_behavior=ft.ClipBehavior.HARD_EDGE, alignment=ft.Alignment.CENTER)
        fit = ft.BoxFit.CONTAIN if whole else ft.BoxFit.COVER

        def show(data):
            return ft.Image(src=data, width=w, height=h, fit=fit, gapless_playback=True)
        video = a["mime"].startswith("video/")
        if blur := a.get("blur"):
            box.image = ft.DecorationImage(src=base64.b64decode(blur.partition(",")[2]), fit=ft.BoxFit.COVER)
        if a.get("local"):
            if not video:
                with open(a["local"], "rb") as f:
                    box.content = show(f.read())
        elif not video:
            self.app.fill(box, media_path(m, a, "" if a["kind"] == "gif" else "?thumb=1"), show,
                          lambda: text("Файл удалён с сервера", 14, c("muted"), text_align=ft.TextAlign.CENTER))
        if video:
            box.content = ft.Column([ft.Container(icon("play", 24, "#ffffff"), width=48, height=48, bgcolor=c("fill"), border=edge(), shadow=block(3), alignment=ft.Alignment.CENTER),
                                     text(a["name"], 14, c("muted"), one=True)], spacing=12, tight=True, alignment=ft.MainAxisAlignment.CENTER,
                                    horizontal_alignment=ft.CrossAxisAlignment.CENTER)
        if not a.get("local"):
            box.on_click = self.chat.tap(m, self.chat.play_video if video else self.chat.view, m, a if video else i)
            box.tooltip = None
        return box

    def file(self, m: dict, a: dict) -> ft.Control:
        gone = a.get("missing")
        row = ft.Row([icon("file", 26, c("blue")), ft.Column([
            text(a["name"], one=True), text("Удалён с сервера" if gone else size(a["size"]), 14, c("muted"))], spacing=0, tight=True, expand=True)], spacing=12)
        return ft.Container(row, width=min(320, self.chat.width - 140), bgcolor=c("sheet") if m["sender"] == self.app.me else c("paper"), border=edge(),
                            padding=ft.Padding.only(left=12, right=16, top=8, bottom=8), margin=ft.Margin.symmetric(vertical=6),
                            on_click=None if gone or a.get("local") else self.chat.tap(m, self.chat.save, m, a), tooltip=None if gone else "Сохранить")

    def voice(self, m: dict, a: dict) -> ft.Control:
        total, peaks = a.get("duration") or 0, a.get("peaks") or [20] * 40
        bars = [ft.Container(height=max(3, 34 * min(100, p) / 100), expand=True, bgcolor=c("ink"), opacity=0.35) for p in peaks]
        time = text(duration(total), 15)
        face = ft.Container(icon("play", 20, "#ffffff"), width=40, height=40, bgcolor=c("fill"), border=edge(), alignment=ft.Alignment.CENTER, tooltip="Слушать")
        width = min(340, self.chat.width * 0.7)
        player = self.chat.player

        def sync():
            on = player.key == a["file"]
            now = player.position if on else 0
            done = now / total * len(bars) if total else 0
            for i, b in enumerate(bars):
                lit = on and i < done
                b.bgcolor, b.opacity = (c("blue"), 1) if lit else (c("ink"), 0.35)
            face.content = icon("pause" if on and player.playing else "play", 20, "#ffffff")
            time.value = duration(now or total)
            refresh(wave, face, time)

        def seek(e):
            if player.key == a["file"] and total:
                player.seek(e.local_position.x / (width - 40 - 24 - 46) * total)
        wave = ft.Row(bars, spacing=1, height=34, vertical_alignment=ft.CrossAxisAlignment.CENTER)
        if not a.get("local"):
            face.on_click = self.chat.tap(m, player.toggle, a["file"], media_path(m, a), sync)
        if player.key == a["file"]:
            player.watch = sync
            sync()
        return ft.Container(ft.Row([face, ft.GestureDetector(wave, on_tap_down=seek, expand=True), ft.Container(time, width=46)], spacing=12),
                            width=width, margin=ft.Margin.symmetric(vertical=4))

    def poll(self, m: dict) -> ft.Control:
        p, width = m["poll"], min(420, self.chat.width * 0.72)
        mine = set(p.get("mine") or [])
        show = bool(mine) or p["closed"]

        def option(i, o):
            async def vote():
                picked = set(mine) if p["multiple"] else {i} & mine
                picked ^= {i}
                self.chat.on_updated(await self.app.api("POST", f"/messages/{m['id']}/vote", {"options": sorted(picked)}))
            share = o["votes"] / p["voters"] if show and p["voters"] else 0  # доля людей, а не галочек
            line = ft.Row([text(o["text"], expand=True)] + ([icon("check", 16, c("blue"))] if i in mine else []) +
                          ([text(f"{round(share * 100)}%")] if show else []), spacing=8)
            return ft.Container(ft.Stack([
                ft.Container(ft.Row([ft.Container(expand=round(share * 100), bgcolor=theme.alpha(c("blue"), 0.22)), ft.Container(expand=100 - round(share * 100))], spacing=0,
                                    vertical_alignment=ft.CrossAxisAlignment.STRETCH), top=0, bottom=0, left=0, right=0, visible=share > 0),
                ft.Container(line, padding=ft.Padding.symmetric(horizontal=10, vertical=7)),
            ]), border=edge(), bgcolor=c("sheet"), on_click=None if p["closed"] else self.chat.tap(m, vote))
        voters = p["voters"]
        note = [x for x in (p["closed"] and "Опрос закрыт", p["multiple"] and not p["closed"] and "Можно выбрать несколько",
                            (f"Проголосовали: {voters}" if p["multiple"] else plural(voters, "голос", "голоса", "голосов")) if voters else "Голосов пока нет") if x]
        flat = not self.app.room["is_dialog"]
        return ft.Container(ft.Column([text(p["question"], 18), *(option(i, o) for i, o in enumerate(p["options"])), text(" · ".join(note), 14, c("muted"))],
                                      spacing=8, tight=True, horizontal_alignment=ft.CrossAxisAlignment.STRETCH),
                            width=width, margin=ft.Margin.symmetric(vertical=6), **({"padding": 14, "bgcolor": c("paper"), "border": edge(), "shadow": block(3)} if flat else {}))

    def link(self, m: dict, p: dict) -> ft.Control:
        rows: list[ft.Control] = []
        if p.get("image"):
            pic = ft.Container(height=180, clip_behavior=ft.ClipBehavior.HARD_EDGE, bgcolor=c("paper-2"))
            if p["image"].startswith("/api/"):
                self.app.fill(pic, p["image"].removeprefix("/api"), lambda b: ft.Image(src=b, fit=ft.BoxFit.COVER, height=180, width=420))
                rows.append(pic)
        rows += [text(p.get("site") or "", 14, c("muted")), text(p.get("title") or "", 15)]
        if p.get("description"):
            rows.append(text(p["description"], 15, c("muted"), max_lines=3, overflow=ft.TextOverflow.ELLIPSIS))
        return ft.Container(ft.Column(rows, spacing=2, tight=True), width=min(420, self.chat.width * 0.72), padding=ft.Padding.symmetric(horizontal=12, vertical=10), bgcolor=c("paper"),
                            border=ft.Border(left=ft.BorderSide(4, c("blue")), top=ft.BorderSide(1.5, c("ink")), right=ft.BorderSide(1.5, c("ink")), bottom=ft.BorderSide(1.5, c("ink"))),
                            margin=ft.Margin.only(top=8, bottom=4), on_click=self.chat.tap(m, self.app.launch, p["url"]))

    # Сборка

    def render(self, m: dict, first: bool, read: bool, after_line: bool) -> ft.Control:
        app, r = self.app, self.app.room
        own, flat = m["sender"] == app.me, not r["is_dialog"]
        atts = list(enumerate(m.get("attachments") or []))
        pics = [(a, i) for i, a in atts if a["kind"] in VISUAL and not a.get("missing")]
        rest = [a for _, a in atts if a["kind"] not in VISUAL or a.get("missing")]
        value = "" if m.get("poll") else m["body"]
        meta, meta_w = self.meta(m, read)
        bare = bool(pics) and not (flat or value or rest or m.get("reply_to") or m.get("forwarded_from") or m.get("pending"))
        parts: list[ft.Control] = []
        if m.get("forwarded_from"):
            parts.append(ft.Text(spans=[ft.TextSpan("Переслано от ", _style(15, c("muted"))), ft.TextSpan(app.name_of(m["forwarded_from"], r), _style(15, c("blue")))]))
        if q := m.get("reply_to"):
            parts.append(ft.Container(ft.Row([text(app.name_of(q["sender"], r), 15, c("blue")), text(q["body"].replace("\n", " "), 15, c("muted"), one=True, expand_loose=True, expand=True)],
                                             spacing=8, tight=True), bgcolor=c("tint"), border=ft.Border(left=ft.BorderSide(3, c("blue"))),
                                      padding=ft.Padding.symmetric(horizontal=12, vertical=4), margin=ft.Margin.only(top=4, bottom=6), on_click=self.chat.tap(m, self.chat.jump, q["id"])))
        if pics:
            parts.append(self.gallery(m, pics, bare))
        for a in rest:
            parts.append(self.voice(m, a) if a["kind"] == "voice" and not a.get("missing") else self.file(m, a))
        if m.get("poll"):
            parts.append(self.poll(m))
        tail_free = bool(value) and not flat and not m.get("preview") and not m.get("pending")
        texts = self.body(value, meta_w if tail_free else 0) if value else []
        inline = tail_free and isinstance(texts[-1], ft.Text)
        if pics and texts and not flat:  # подпись не шире фото
            texts = [ft.Container(ft.Column(texts, spacing=0, tight=True), width=max(206, parts[-1].width if not rest else 0))]
        parts += texts
        if m.get("preview"):
            parts.append(self.link(m, m["preview"]))
        if m.get("pending") and atts and not m.get("failed"):
            bar = ft.ProgressBar(value=m.get("progress", 0), color=c("fill"), bgcolor=c("hairline"), bar_height=8, border_radius=0, expand=True)
            m["bar"] = bar
            parts.append(ft.Container(ft.Row([bar, icon_button("close", "Отменить отправку", app.ui.on(self.chat.cancel, m))], spacing=6), width=min(420, self.chat.width * 0.6)))
        if m.get("failed"):
            def act(label, fn):
                return ft.Container(ft.Text(label, style=_style(15, c("warn"), decoration=ft.TextDecoration.UNDERLINE, decoration_color=c("warn"))), on_click=app.ui.on(fn, m))
            parts.append(ft.Row([text(m["failed"], 15, c("warn")), act("Повторить", self.chat.retry), act("Убрать", self.chat.cancel)], spacing=14, tight=True, wrap=True))

        tools = ft.Row([icon_button("reply", "Ответить", app.ui.on(self.chat.reply, m), size=34, height=30, ic=18, color=c("ink") if flat else c("muted")),
                        ft.GestureDetector(ft.Container(icon("more", 18, c("ink") if flat else c("muted")), width=34, height=30, alignment=ft.Alignment.CENTER),
                                           on_tap_down=lambda e: self.chat.menu(m, e.global_position))], spacing=0, tight=True, visible=False)
        content = ft.Column(parts, spacing=0, tight=True)
        if flat:
            return self._flat(m, first, own, content, meta, tools, after_line)

        if bare:
            face: ft.Control = ft.Stack([content, ft.Container(meta, right=0, bottom=0, bgcolor=c("paper"), padding=ft.Padding.symmetric(horizontal=7, vertical=2), border=only(left=True, top=True))])
        elif inline:
            face = ft.Stack([content, ft.Container(meta, right=0, bottom=0)])
        else:
            content.controls.append(ft.Row([meta], alignment=ft.MainAxisAlignment.END, tight=True))
            content.horizontal_alignment = ft.CrossAxisAlignment.END if not value else ft.CrossAxisAlignment.START
            face = content
        bubble = ft.Container(face, max_width=min(600, self.chat.width * 0.74), min_width=70, bgcolor=c("mine") if own else c("paper"), border=edge(),
                              shadow=block(3, c("blue") if own else None), padding=0 if bare else ft.Padding.only(left=12, right=12, top=8, bottom=6),
                              opacity=0.7 if m.get("pending") else 1)
        row = [bubble, tools]
        return self._hoverable(ft.Row(row[::-1] if own else row, spacing=12, alignment=ft.MainAxisAlignment.END if own else ft.MainAxisAlignment.START,
                                      vertical_alignment=ft.CrossAxisAlignment.CENTER), tools, m,
                               ft.Padding.only(left=4, right=4, top=12 if first else 5, bottom=5), None)

    def _flat(self, m, first, own, content, meta, tools, after_line) -> ft.Control:
        app, r, login = self.app, self.app.room, m["sender"]
        anon = re.fullmatch(r"Anon\d+", login)
        if first:
            head = [text(app.name_of(login, r), 16 if anon else 18, c("muted") if anon else c("blue") if own else None, tooltip=login if r["names"].get(login) else None)]
            if login == r["creator"] and not r["is_direct"]:
                head.append(ft.Container(text("Создатель", 12, c("blue"), caps=True), bgcolor=c("tint"), border=edge(1, theme.alpha(c("blue"), 0.35)), padding=ft.Padding.symmetric(horizontal=6, vertical=1)))
            content.controls.insert(0, ft.Container(ft.Row([*head, meta], spacing=10), margin=ft.Margin.only(bottom=3)))
        side = ft.Container(app.face(login, r["avatars"].get(login), 38, app.name_of(login, r)) if first else None, width=52, alignment=ft.Alignment.TOP_LEFT)
        content.opacity = 0.7 if m.get("pending") else 1
        row = ft.Row([side, ft.Container(content, expand=True, padding=ft.Padding.only(right=24))] + ([] if first else [meta]), spacing=0, vertical_alignment=ft.CrossAxisAlignment.START)
        return self._hoverable(ft.Stack([row, ft.Container(tools, right=0, top=0, bgcolor=c("sheet"), border=edge(), shadow=block(3), visible=False)]), None, m,
                               ft.Padding.only(top=14 if first else 3, bottom=3),
                               only(width=1, color=c("hairline-2"), top=True) if first and not after_line else None)

    def _hoverable(self, inner: ft.Control, tools: ft.Control | None, m: dict, padding, border) -> ft.Control:
        box = ft.Container(inner, padding=padding, border=border)
        flat = tools is None
        if flat:
            tools = inner.controls[1]
            tools.content.visible = True
        if m.get("pending"):
            return box

        def hover(e):
            tools.visible = e.data in (True, "true") and not self.chat.selecting
            if flat and m["id"] not in self.chat.selected:
                box.bgcolor = theme.alpha(c("ink"), 0.03) if e.data in (True, "true") else None
            refresh(box)
        box.on_hover = hover
        if m["id"] in self.chat.selected:
            box.bgcolor = theme.alpha(c("blue"), 0.18)
        return ft.GestureDetector(box, on_secondary_tap_down=lambda e: self.chat.menu(m, e.global_position),
                                  on_tap=(lambda _e: self.chat.toggle(m)) if self.chat.selecting else None)
