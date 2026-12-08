@echo off
REM Сборка клиента для Windows: dist\KomiPriceClient\KomiPriceClient.exe
REM Запускать из папки проекта, Python 3.12/3.13 с pip. Сервер сюда не входит.
setlocal
python -m venv .venv-client || goto :error
call .venv-client\Scripts\activate.bat || goto :error
python -m pip install -r requirements-client.txt -r requirements-build.txt || goto :error
python -m PyInstaller --noconfirm --windowed --name KomiPriceClient ^
  --add-data "komi_prices\desktop\ui;komi_prices\desktop\ui" ^
  komi_client.py || goto :error
copy /Y .env.client.example dist\KomiPriceClient\.env.example >nul
REM PyInstaller стирает dist\KomiPriceClient при сборке, поэтому .env возвращаем из корня проекта.
if exist .env copy /Y .env dist\KomiPriceClient\.env >nul
echo.
echo Готово: dist\KomiPriceClient\KomiPriceClient.exe
echo Скопируйте .env.example в .env в этой же папке и проверьте API_BASE_URL.
exit /b 0
:error
echo Сборка не удалась. Текст ошибки выше.
exit /b 1
