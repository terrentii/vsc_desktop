# МЫС для компьютера

Анонимный мессенджер: чаты на soufos.ru и прямая связь P2P по общей фразе. Для регистрации не нужны ни телефон, ни почта.

## Установка

Скачайте файл со страницы [последнего выпуска](https://github.com/terrentii/vsc_desktop/releases/latest).

**Linux.** Разрешите запуск и откройте файл:

    chmod +x MYS_Desktop-x86_64.AppImage
    ./MYS_Desktop-x86_64.AppImage

Нужны glibc 2.35 или новее (Ubuntu 22.04, Debian 12, Fedora 36) и GTK 3. Запись в меню приложений появится после первого запуска.

**Windows 10 и 11.** Запустите `MYS_Desktop-Setup.exe`. Установщик не подписан, поэтому Windows предупредит о неизвестном издателе: нажмите «Подробнее», затем «Выполнить в любом случае».

Переписка P2P хранится только на вашем компьютере, в `~/.local/share/mys`.

## Разработка

- `desktop/` — приложение (Python, Flet)
- `core/` — шифрование, P2P и хранилище

Запуск и тесты:

    nix develop path:.#desktop -c ./desktop/dev.sh
    nix develop path:.#desktop -c ./desktop/dev.sh test

Сборка: `desktop/packaging/linux.sh` и `desktop/packaging/windows.ps1`. Тег `v*` собирает обе версии и публикует выпуск.
