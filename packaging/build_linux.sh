#!/usr/bin/env bash
# Сборка клиента для Linux: dist/KomiPriceClient/KomiPriceClient
# Запускать из папки проекта. Сервер сюда не входит.
set -euo pipefail
python3 -m venv .venv-client
. .venv-client/bin/activate
python -m pip install -r requirements-client.txt -r requirements-build.txt
python -m PyInstaller --noconfirm --windowed --name KomiPriceClient \
  --add-data "komi_prices/desktop/ui:komi_prices/desktop/ui" \
  komi_client.py
cp .env.client.example dist/KomiPriceClient/.env.example
# PyInstaller стирает dist/KomiPriceClient при сборке, поэтому .env возвращаем из корня проекта.
if [ -f .env ]; then cp .env dist/KomiPriceClient/.env; fi
echo "Готово: dist/KomiPriceClient/KomiPriceClient"
