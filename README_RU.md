[README_RU.md](https://github.com/user-attachments/files/37078064/README_RU.md)
# GreenCraft Launcher — Полная сборка

Включает:
- Интерфейс в стиле TL Legacy с иконкой `icon.ico`.
- Сборку сервера `1.21.1 NeoForge` с быстрой загрузкой `modpack.zip` с Google Диска.
- Автоматическую загрузку Java 21 (от Mojang) и запуск через `javaw.exe` без чёрного окна консоли.
- Сворачивание или закрытие лаунчера после старта игры.
- Авторизацию Ely.by (скины и плащи) и автоматическое добавление IP сервера в `servers.dat`.
- Скрипт установщика `installer.iss` (Inno Setup 6) и задачи сборки `.vscode/tasks.json`.

## Как собрать EXE и Setup.exe в VS Code

1. Создайте окружение и установите зависимости:
   ```powershell
   py -m venv venv
   .\venv\Scripts\python.exe -m pip install --upgrade pip
   .\venv\Scripts\python.exe -m pip install -r requirements.txt pyinstaller
   ```
2. Установите **Inno Setup 6** (в стандартную папку `C:\Program Files (x86)\Inno Setup 6\`).
3. Нажмите `Ctrl + Shift + B` для сборки `dist\GreenCraftLauncher.exe`, либо `Ctrl + Shift + P` -> `Tasks: Run Task` -> `3. Полная сборка: EXE + Setup.exe`, чтобы получить готовый установщик `installer_output\GreenCraftLauncher_Setup.exe`.
