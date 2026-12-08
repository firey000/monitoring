# Клиентское приложение: запуск и сборка

Сервер (API и PostgreSQL) работает только на ВМ. Клиент ходит к нему по HTTP API и не подключается к базе.
Клиент собирается для Windows и Linux. macOS не проверялась.

## Запуск из исходников (Windows и Linux)

    python -m venv .venv-client
    .venv-client\Scripts\activate        (Windows)
    . .venv-client/bin/activate          (Linux)
    python -m pip install -r requirements-client.txt
    copy .env.client.example .env        (Windows; на Linux: cp)
    python -m komi_prices

## Сборка exe / бинарника

- Windows: `packaging\build_windows.bat` даёт `dist\KomiPriceClient\KomiPriceClient.exe`.
- Linux: `packaging/build_linux.sh` даёт `dist/KomiPriceClient/KomiPriceClient`.

Сборка делается на той ОС, для которой нужна программа (PyInstaller не кросс-компилирует).
Рядом с программой кладётся `.env` с `API_BASE_URL`. Файл `.env` с ключами сервера в клиентский комплект не входит.

## Подключение к серверу на ВМ

- Локально: SSH-туннель или проброс порта VirtualBox, тогда `API_BASE_URL=http://127.0.0.1:8000/api/v1`.
- Удалённо: HTTPS reverse proxy перед API. Адрес вида `https://...`.
