#!/usr/bin/env bash
# Запускается без nix develop: окружение Nix собирает сам и запоминает, потому что это 2,5 с на каждый запуск
# ./dev.sh        приложение с настоящим сервером soufos.ru
# ./dev.sh local  с тестовым сервером на этом компьютере (его запускает server/dev.sh)
# ./dev.sh test   тесты ядра и приложения
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p .dev
if [ ! -s .dev/libs ] || [ ! -x .venv/bin/python ] || [ ../flake.nix -nt .dev/libs ] || [ ../flake.lock -nt .dev/libs ]; then
    # --profile не даёт сборщику мусора Nix удалить эти библиотеки
    nix develop path:..#desktop --profile .dev/nix -c bash -euc '
        [ -x .venv/bin/python ] || { python3.13 -m venv .venv; .venv/bin/pip install -q "flet[all]==1.1.4" cryptography argon2-cffi sqlcipher3-binary websockets httpx aiortc pillow keyring sounddevice flet-notifications==1.1.4 pytest pytest-asyncio; }
        printf %s "$LD_LIBRARY_PATH" > .dev/libs'
fi
export LD_LIBRARY_PATH="$(cat .dev/libs)"
export PYTHONPATH="$PWD/src:$PWD/../core/src"
if [ "${1:-}" = test ]; then
    (cd ../core && ../desktop/.venv/bin/python -m pytest -q "${@:2}")
    .venv/bin/python -m pytest -q "${@:2}"
else
    # Данные отдельно от установленного старого приложения
    export XDG_DATA_HOME="$PWD/.dev" MYS_PREFS_PATH="$PWD/.dev/prefs.ini"
    [ "${1:-}" = local ] && export MYS_SERVER=http://localhost:8000
    # Сам Flet качает это окно без докачки и на плохой связи зависает
    if [ ! -x .dev/flet/flet ]; then
        url=https://github.com/flet-dev/flet/releases/download/v1.1.4/flet-linux-ubuntu24.04-light-amd64.tar.gz
        until curl -fL -C - --max-time 60 -o .dev/flet.tar.gz "$url"; do sleep 1; done
        tar xzf .dev/flet.tar.gz -C .dev && rm .dev/flet.tar.gz
    fi
    # Чтобы система узнавала окно как МЫС, а не Flet: имя той же длины, файл не ломается
    app=ru.soufos.mys.app
    grep -q "$app" .dev/flet/flet || sed -i "s/com\.appveyor\.flet/$app/g" .dev/flet/flet
    cp assets/mys-app.png .dev/flet/data/app_icon.png
    menu="$HOME/.local/share/applications"
    mkdir -p "$menu"
    cat > "$menu/$app.desktop" <<END
[Desktop Entry]
Type=Application
Name=МЫС
Comment=Мессенджер
Exec="$PWD/dev.sh"
Icon=$PWD/assets/mys-app.png
Terminal=false
Categories=Network;InstantMessaging;
StartupWMClass=$app
END
    export FLET_VIEW_PATH="$PWD/.dev/flet" FLET_DESKTOP_FLAVOR=light
    exec .venv/bin/python -m mys_desktop
fi
