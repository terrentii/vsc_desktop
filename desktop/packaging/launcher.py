"""Запуск собранного приложения: окно Flet, рисунки и библиотеки берём из самой сборки."""

import ctypes.util
import os
import sys

HERE = getattr(sys, "_MEIPASS", None) or os.path.dirname(os.path.abspath(__file__))
APP_ID = "ru.soufos.mys.app"


def menu_entry(appimage: str) -> None:
    """Без записи в меню GNOME не знает значка окна. Файл переносили — запись обновится."""
    share = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    icon = os.path.join(share, "icons", APP_ID + ".png")
    entry = os.path.join(share, "applications", APP_ID + ".desktop")
    with open(os.path.join(HERE, "..", "..", APP_ID + ".desktop"), encoding="utf-8") as f:
        want = f.read().replace("Exec=mys", f'Exec="{appimage}"').replace("Icon=" + APP_ID, "Icon=" + icon)
    try:
        with open(entry, encoding="utf-8") as f:
            if f.read() == want:
                return
    except OSError:
        pass
    os.makedirs(os.path.dirname(icon), exist_ok=True)
    os.makedirs(os.path.dirname(entry), exist_ok=True)
    with open(os.path.join(HERE, "assets", "mys-app.png"), "rb") as src, open(icon, "wb") as out:
        out.write(src.read())
    with open(entry, "w", encoding="utf-8") as f:
        f.write(want)


os.environ["FLET_VIEW_PATH"] = os.path.join(HERE, "flet")
os.environ["FLET_ASSETS_DIR"] = os.path.join(HERE, "assets")
os.environ["FLET_DESKTOP_FLAVOR"] = "light"
os.environ["FLET_APP_USER_MODEL_ID"] = "ru.soufos.mys"
if sys.platform == "linux":
    find = ctypes.util.find_library
    bundled = {"portaudio": os.path.join(HERE, "..", "lib", "libportaudio.so.2")}
    ctypes.util.find_library = lambda name: bundled.get(name) or find(name)
    if appimage := os.environ.get("APPIMAGE"):
        try:
            menu_entry(appimage)
        except OSError:
            pass

if __name__ == "__main__":
    from mys_desktop.__main__ import main
    main()
