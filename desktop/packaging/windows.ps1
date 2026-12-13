# Сборка dist\MYS_Desktop-Setup.exe. Нужны Python 3.13 x64 и Inno Setup 6.
$ErrorActionPreference = "Stop"
$PSNativeCommandUseErrorActionPreference = $true
Set-Location "$PSScriptRoot\..\.."
$work = "dist\work"
New-Item -ItemType Directory -Force $work | Out-Null

python -m pip install -q "./core[webrtc]" ./desktop pyinstaller
Invoke-WebRequest https://github.com/flet-dev/flet/releases/download/v1.1.4/flet-windows.zip -OutFile "$work\flet.zip"
Expand-Archive -Force "$work\flet.zip" $work
Invoke-WebRequest https://github.com/jedisct1/libsodium/releases/download/1.0.20-RELEASE/libsodium-1.0.20-msvc.zip -OutFile "$work\sodium.zip"
Expand-Archive -Force "$work\sodium.zip" "$work\sodium"
$sodium = Get-ChildItem -Recurse "$work\sodium" -Filter libsodium.dll | Where-Object FullName -Match 'x64\\Release\\v143\\dynamic' | Select-Object -First 1

$root = (Get-Location).Path

$env:MYS_LIBSODIUM = $sodium.FullName
python -c "from mys_crypto.login import Initiator, Responder; a = Initiator(b'prs'); b = Responder(b'prs', a.hs1); hs3, res = a.finish(b.hs2); assert res == b.finish(hs3)"
if ($LASTEXITCODE) { throw "вход P2P не работает" }

pyinstaller --noconfirm --clean --windowed --name MYS --icon "$root\desktop\assets\mys.ico" `
    --distpath dist --workpath "$work\build" --specpath $work `
    --add-data "$root\$work\flet;flet" --add-data "$root\desktop\assets;assets" --add-binary "$($sodium.FullName);." `
    --collect-all flet --collect-all flet_desktop --collect-all flet_notifications --collect-all mys_mesh --collect-all mys_decentralized `
    desktop\packaging\launcher.py

$version = python -c "import tomllib; print(tomllib.load(open('desktop/pyproject.toml', 'rb'))['project']['version'])"
$iscc = (Get-Command iscc -ErrorAction SilentlyContinue)?.Source ?? "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe"
& $iscc /Q "/DVersion=$version" desktop\packaging\windows.iss
Get-Item dist\MYS_Desktop-Setup.exe
