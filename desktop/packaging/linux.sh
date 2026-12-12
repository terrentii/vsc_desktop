#!/usr/bin/env bash
# Сборка dist/MYS_Desktop-x86_64.AppImage: внутри свой Python, окно Flet и библиотеки.
# Работает там, где glibc 2.35 и новее (Ubuntu 22.04, Debian 12, Fedora 36) и есть GTK 3.
# Нужны curl, tar, zstd, xz, python3, mksquashfs. На NixOS:
#   nix shell nixpkgs#squashfsTools -c ./desktop/packaging/linux.sh
set -euo pipefail

PYTHON=https://github.com/astral-sh/python-build-standalone/releases/download/20260924/cpython-3.13.15%2B20260924-x86_64-unknown-linux-gnu-install_only.tar.gz
RUNTIME=https://github.com/AppImage/type2-runtime/releases/download/20251108/runtime-x86_64
FLET=https://github.com/flet-dev/flet/releases/download/v1.1.4/flet-linux-ubuntu22.04-light-amd64.tar.gz
UBUNTU=http://archive.ubuntu.com/ubuntu/pool
DEBS=(
    main/libs/libsodium/libsodium23_1.0.18-1build2_amd64.deb
    universe/p/portaudio19/libportaudio2_19.6.0-1.1_amd64.deb
    main/j/jackd2/libjack-jackd2-0_1.9.20~dfsg-1_amd64.deb # без него PortAudio не загрузится
    main/d/db5.3/libdb5.3_5.3.28+dfsg1-0.8ubuntu3_amd64.deb    # нужен libjack
    # Нужны окну Flet, но стоят не в каждой системе
    main/libe/libepoxy/libepoxy0_1.5.10-1_amd64.deb
    main/libs/libsecret/libsecret-1-0_0.20.5-2_amd64.deb
    main/libg/libgcrypt20/libgcrypt20_1.9.4-3ubuntu3_amd64.deb
    main/libg/libgpg-error/libgpg-error0_1.43-3_amd64.deb
)
APP=ru.soufos.mys.app

root="$(cd "$(dirname "$(realpath "$0")")/../.." && pwd)"
cache="$root/dist/cache"; work="$(mktemp -d "$root/dist.XXXXXX")"
trap 'rm -rf "$work"' EXIT
dir="$work/AppDir"; out="$root/dist/MYS_Desktop-x86_64.AppImage"
mkdir -p "$cache" "$dir/usr/lib" "$dir/usr/app" "$work/deb"

# Готовый Python ищет загрузчик в /lib64, на NixOS его там нет
run=(); [ ! -e /etc/NIXOS ] || run=(steam-run)

get() {
    local file="$cache/${1##*/}" tries=0 code
    if [ ! -f "$file" ]; then
        until curl -fL --no-progress-meter -C - --max-time 120 -o "$file.part" "$1"; do
            code=$?
            [ $code != 22 ] && [ $((tries += 1)) -lt 60 ] || { echo "не скачалось: $1" >&2; exit 1; }
            sleep 1
        done
        mv "$file.part" "$file"
    fi
    echo "$file"
}

python="$(get "$PYTHON")"
flet="$(get "$FLET")"
runtime="$(get "$RUNTIME")"
tar xzf "$python" -C "$dir/usr"
py="$dir/usr/python/bin/python3"
"${run[@]}" "$py" -m pip install -q --disable-pip-version-check --no-warn-script-location --retries 20 --timeout 60 "$root/core[webrtc]" "$root/desktop"
rm -rf "$dir"/usr/python/{include,share} "$dir"/usr/python/lib/python3.13/{test,idlelib,ensurepip,site-packages/pip}

for d in "${DEBS[@]}"; do
    deb="$(get "$UBUNTU/$d")"
    data="$(python3 - "$deb" "$work" <<'END'
import os, sys
d = open(sys.argv[1], "rb").read()
i = 8
while i < len(d):  # .deb — архив ar, внутри ищем data.tar
    name, size = d[i:i + 16].strip().decode().rstrip("/"), int(d[i + 48:i + 58])
    if name.startswith("data.tar"):
        out = os.path.join(sys.argv[2], name)
        open(out, "wb").write(d[i + 60:i + 60 + size])
        print(out)
        break
    i += 60 + size + (size & 1)
END
)"
    tar xf "$data" -C "$work/deb"
done
find "$work/deb" -name "*.so*" ! -type d -exec cp -P {} "$dir/usr/lib/" \;

tar xzf "$flet" -C "$dir/usr/app"
# Чтобы система узнавала окно как МЫС, а не Flet: имя той же длины, файл не ломается
sed -i "s/com\.appveyor\.flet/$APP/g" "$dir/usr/app/flet/flet"
grep -q "$APP" "$dir/usr/app/flet/flet"
cp "$root/desktop/assets/mys-app.png" "$dir/usr/app/flet/data/app_icon.png"
cp -r "$root/desktop/assets" "$root/desktop/packaging/launcher.py" "$dir/usr/app/"

cp "$root/desktop/packaging/$APP.desktop" "$dir/"
cp "$root/desktop/assets/mys-app.png" "$dir/$APP.png"
ln -s "$APP.png" "$dir/.DirIcon"
cat > "$dir/AppRun" <<'END'
#!/bin/sh
here="$(dirname "$(readlink -f "$0")")"
export LD_LIBRARY_PATH="$here/usr/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
export MYS_LIBSODIUM="$here/usr/lib/libsodium.so.23"
# Этот Python не знает, где в системе лежат корневые сертификаты
export SSL_CERT_FILE="${SSL_CERT_FILE:-$here/usr/python/lib/python3.13/site-packages/certifi/cacert.pem}"
exec "$here/usr/python/bin/python3" -I "$here/usr/app/launcher.py" "$@"
END
chmod +x "$dir/AppRun"

"${run[@]}" env -u APPIMAGE LD_LIBRARY_PATH="$dir/usr/lib" MYS_LIBSODIUM="$dir/usr/lib/libsodium.so.23" "$py" -I - "$dir/usr/app" <<'END'
import os, sys
sys.path.insert(0, sys.argv[1])
import launcher
import ctypes
ctypes.CDLL(launcher.bundled["portaudio"])
import mys_desktop.app
import sounddevice
from mys_crypto import pake
from mys_decentralized.webrtc import WebRtcLink
a, ya = pake.cpace_msg(b"prs", b"sid")
b, yb = pake.cpace_msg(b"prs", b"sid")
assert pake.cpace_finish(a, yb) == pake.cpace_finish(b, ya)
import certifi
assert os.path.isfile(certifi.where()) and os.path.isfile(launcher.HERE + "/flet/flet")
END

mksquashfs "$dir" "$work/app.sqfs" -root-owned -noappend -comp zstd -quiet >/dev/null
cat "$runtime" "$work/app.sqfs" > "$out"
chmod +x "$out"
ls -lh "$out"
