# Перенос UI МЫС Desktop с PySide6 на Flet

Цель: заменить графический фреймворк, **не меняя логику**. Контроллер
(`mys_ui/controller.py`, без Qt), сервисы `mys_centralized` / `mys_decentralized`
/ `mys_mesh`, крипто и хранилище не трогаются. Меняется только слой интерфейса.

Версия: **Flet 1.1.4** (1.0 вышла 15.09.2026 как переписанная с нуля:
контролы — dataclass, `ft.run`, сервисы `FilePicker`/`Clipboard`, `page.run_task`).

## Как устроено

- Новый пакет `src/mys_flet/` живёт рядом с `src/mys_ui/`. Пока перенос не
  закончен, Qt-версия остаётся рабочей (`mys-desktop`), Flet-версия запускается
  отдельно: `pip install -e .[flet]`, затем `mys-desktop-flet` или
  `python -m mys_flet`.
- `mys_flet` импортирует из `mys_ui` только Qt-free модули: `controller`,
  `paths`, а также ресурсы (`fonts/`, `vsc.ico`) как `assets_dir`.
- Qt-сигналы мостов (`_CentralBridge`, `_P2PBridge`) → `mys_flet.bridge.UiBridge`:
  колбэк из фонового потока выполняется на event loop страницы через
  `page.run_task`, затем страница обновляется.
- Модальные `dialog.exec()` → колбэки результата (`mys_flet.dialogs`).
- `QSettings` → `mys_flet.prefs`: тот же ini-файл (`MYS/MYS Desktop.ini`,
  секция `[ui]`), поэтому тема и режим пользователя сохраняются при переходе.
- Токены темы продублированы в `mys_flet/theme.py` (`mys_ui.theme` тянет Qt).

## Соответствие модулей и статус

| Qt (`mys_ui`) | Flet (`mys_flet`) | Статус |
|---|---|---|
| `app.py` (фабрики, `AppShell`) | `app.py` | ✅ |
| `prefs.py` (QSettings) | `prefs.py` (тот же ini) | ✅ |
| `theme.py` (токены, QSS, шрифты) | `theme.py` | ✅ токены и шрифты |
| `widgets/brutal.py` | `widgets/brutal.py` | ✅ кнопка, поле, WarnBox; ◻️ `BrutalCheckBox` |
| `windows/unlock.py` | `views/unlock.py` | ✅ |
| `windows/main_window.py` | `views/main.py` | ✅ логика целиком, кроме пунктов ниже |
| `widgets/top_bar.py` | `widgets/top_bar.py` | ✅ |
| `widgets/conversation_list.py` | `widgets/conversation_list.py` | ✅ (контекстное меню — по долгому нажатию) |
| `widgets/chat_view.py` | `widgets/chat_view.py` | ✅ журнал, код, картинки, файлы, действия; ◻️ пузыри диалога, галочки прочтения, фон «Чертёж» |
| `widgets/message_input.py` | `widgets/message_input.py` | ✅ ввод, ответ, Enter/Shift+Enter; ◻️ вставка картинки Ctrl+V, перетаскивание файлов |
| `widgets/p2p_banner.py` | `widgets/p2p_banner.py` | ✅ |
| `widgets/avatar.py` | `widgets/avatar.py` | ✅ |
| `dialogs/common.py`, `central.py`, `phrase.py` | `dialogs.py` | ✅ |
| `dialogs/settings.py` | — | ◻️ этап 2 (тема, пароль, mesh, выход из «Центра») |
| `dialogs/room_settings.py` | — | ◻️ этап 2 |
| `dialogs/attach.py` (предпросмотр вложений) | — | ◻️ этап 2 (сейчас файл уходит сразу из диалога выбора) |
| `windows/frameless.py` (свой заголовок окна) | — | ◻️ этап 3 (`page.window.title_bar_hidden` + `WindowDragArea`) |
| `motion.py` (анимации) | `animate_*` у контролов | ◻️ частично (появление экранов, нажатие кнопок) |
| `widgets/icons.py` | `ft.Icons` | ◻️ по мере переноса |
| UI-тесты (`tests/test_ui_*`, pytest-qt) | `tests/test_flet_*` | ◻️ частично: настройки и лента без клиента Flutter |
| `packaging/` (PyInstaller, AppImage, Inno Setup) | `flet build linux/windows/macos` | ◻️ этап 4 |

## Этапы

1. ✅ **Каркас.** Тема, брутал-контролы, мост потоков, настройки, вход в vault,
   главное окно: режимы, список, чат, отправка, P2P-подключение с отсчётом,
   вход в «Центр», комнаты по коду, «написать пользователю», ответ, правка и
   удаление, файлы, черновики, клавиши Alt+↑/↓, Ctrl+Tab, Esc, ↑.
2. ◻️ **Диалоги.** Настройки (с переключением темы на лету), настройки комнаты,
   предпросмотр вложений, вставка картинки из буфера, перетаскивание файлов.
3. ◻️ **Паритет вида.** Безрамочное окно со своим заголовком, пузыри диалога и
   галочки прочтения, фон «Чертёж» с развёрткой, анимации `motion.py`.
4. ◻️ **Переключение.** Сборка через `flet build`, перенос UI-тестов, удаление
   `mys_ui` (кроме переезда `controller.py` / `paths.py` в Qt-free пакет) и
   зависимости PySide6.

## Как проверять

- Юнит-тесты: `pytest tests/test_flet_*.py` (без запуска клиента Flutter).
- Вживую: `python -m mys_flet` (десктоп) или веб-режим для скриншотов:
  `ft.run(build, view=ft.AppView.WEB_BROWSER, port=8551, assets_dir=theme.ASSETS_DIR, no_cdn=True)`.
  В веб-режиме глифы без пары в ГОСТ-шрифте (`●`, `✕`, эмодзи) могут показаться
  квадратами: браузеру нечем их заменить без CDN. На десктопе Flutter берёт
  системные шрифты.
