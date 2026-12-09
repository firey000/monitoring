# HTTPS для API

API по умолчанию слушает HTTP на адресе `API_HOST` (локальная сеть или localhost).
Для шифрованного соединения есть два способа.

## 1. TLS на самом API (проверено локально)

В `.env` на сервере задайте оба параметра:

```
API_SSL_CERTFILE=/etc/komi/tls/cert.pem
API_SSL_KEYFILE=/etc/komi/tls/key.pem
```

Оба параметра задаются вместе; если файл не найден, API не запускается и выводит понятную ошибку.

Проверка (самоподписанный сертификат для проверки на стенде):

```
openssl req -x509 -newkey rsa:2048 -nodes -keyout key.pem -out cert.pem -days 30 \
  -subj "/CN=localhost" -addext "subjectAltName=DNS:localhost,IP:127.0.0.1"
curl -k https://127.0.0.1:8443/api/v1/openapi.json   # ответ 200
curl http://127.0.0.1:8443/api/v1/openapi.json       # на TLS-порту HTTP не отвечает (порт 8443 в примере)
```

Для клиентов с самоподписанным сертификатом `API_BASE_URL` должен быть `https://…/api/v1`,
а сертификат нужно доверить на компьютере пользователя.

## 2. Reverse proxy (пример конфигурации nginx)

Пример для публичного адреса; API при этом слушает только `127.0.0.1`.

```
server {
    listen 443 ssl;
    server_name komi-prices.example.local;

    ssl_certificate     /etc/komi/tls/cert.pem;
    ssl_certificate_key /etc/komi/tls/key.pem;
    ssl_protocols       TLSv1.2 TLSv1.3;

    client_max_body_size 50m;

    location /api/ {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-Proto https;
    }
}

server {
    listen 80;
    server_name komi-prices.example.local;
    return 301 https://$host$request_uri;
}
```

Примечание: конфигурация nginx не запускалась на стенде (nginx в песочнице не установлен);
проверены TLS-режим API и сама схема. Перед сдачей проверьте `nginx -t` на машине с nginx.

## Журнал попыток входа

Неудачные входы записываются в `logs/api.log` (или в `API_LOG_DIR`) уровнем WARNING:
логин маскируется (например, `a***`), IP-адрес записывается.
