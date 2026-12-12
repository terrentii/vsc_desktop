"""Точка входа. Окно поднимается дольше всего, поэтому его запускаем первым, а остальное грузим тем временем."""

import asyncio

import flet as ft

from mys_desktop import prefs, theme


def _vault():
    from mys_desktop import controller, keystore
    vault = controller.AppController()
    return vault, keystore.open_vault(vault)


def _app():
    from mys_desktop import app  # обычный импорт, а не importlib: иначе PyInstaller не положит модуль в сборку
    return app


async def _prepare():
    opening = asyncio.create_task(asyncio.to_thread(_vault))
    app = await asyncio.to_thread(_app)
    return app, app.prepare(*await opening)


async def _window(page: ft.Page) -> None:
    theme.set_mode(prefs.load_theme())
    theme.apply(page)
    page.title = "МЫС"
    page.window.visible = False
    await page.window.wait_until_ready_to_show()  # раньше размер окна не применяется
    page.window.title_bar_hidden = page.window.title_bar_buttons_hidden = True
    if page.platform == ft.PagePlatform.LINUX:
        page.window.frameless = True  # иначе GNOME рисует вокруг свою тень и рамку с прямыми углами
    page.update()
    await asyncio.sleep(0.1)  # размер задаём, когда рамки уже нет, иначе её высота к нему прибавится
    page.window.width, page.window.height = 1180, 760
    page.window.min_width, page.window.min_height = 900, 560
    page.window.icon = theme.ICON
    page.update()


async def run() -> None:
    preparing = asyncio.create_task(_prepare())

    async def build(page: ft.Page) -> None:
        try:
            await _window(page)
            app, ready = await preparing
            await app.App(page, ready).start()
        except Exception:
            page.title = "МЫС: ошибка запуска"  # по заголовку это замечает проверка сборки
            page.window.visible = True  # с ошибкой окно тоже должно показаться, а не остаться скрытым процессом
            page.update()
            raise
    # Скрытое: иначе до первого экрана видно пустое серое окно с системной шапкой
    await ft.run_async(build, view=ft.AppView.FLET_APP_HIDDEN, assets_dir=theme.ASSETS_DIR)


def main() -> None:
    asyncio.run(run())


if __name__ == "__main__":
    main()
