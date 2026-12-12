# Ставит собранный установщик, запускает приложение и снимает экран в dist\windows.png
$ErrorActionPreference = "Stop"
Set-Location "$PSScriptRoot\..\.."
Start-Process dist\MYS_Desktop-Setup.exe -ArgumentList "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART" -Wait
$app = "$env:LOCALAPPDATA\Programs\MYS\MYS.exe"
Start-Process $app
Start-Sleep 45
Add-Type -AssemblyName System.Windows.Forms, System.Drawing
$area = [System.Windows.Forms.Screen]::PrimaryScreen.Bounds
$image = New-Object System.Drawing.Bitmap $area.Width, $area.Height
[System.Drawing.Graphics]::FromImage($image).CopyFromScreen($area.Location, [System.Drawing.Point]::Empty, $area.Size)
$image.Save("$((Get-Location).Path)\dist\windows.png")
Get-Process MYS, flet | Select-Object Name, Id, MainWindowTitle | Format-Table
if (-not (Test-Path "$HOME\.local\share\mys\vault.db")) { throw "хранилище не создано" }
if (Get-Process flet | Where-Object MainWindowTitle -like "*ошибка*") { throw "приложение не запустилось, см. снимок экрана" }
if (-not (Get-Process flet | Where-Object MainWindowTitle -like "МЫС*")) { throw "окна МЫСа нет" }
