# HTTP API

The API is included in the `komi_prices` Python package and runs on the same
virtual machine as PostgreSQL. The desktop application does not receive
PostgreSQL credentials or call the database directly.

## Base URL and transport

For a client running on the API machine, the base URL is:

```text
http://127.0.0.1:8000/api/v1
```

For clients on other computers, put an HTTPS reverse proxy in front of the
loopback-only API and set `API_BASE_URL` to the HTTPS URL. Do not expose the
Python API over public plain HTTP or open PostgreSQL to the internet.

## Authentication

`POST /auth/login`

```json
{"login": "admin", "password": "example"}
```

`POST /auth/register`

```json
{
  "login": "reader1",
  "password": "at-least-8-characters",
  "full_name": "Reader One"
}
```

Registration always assigns the `viewer` role. Roles are never accepted from
the client. Successful login and registration return an eight-hour bearer
token:

```json
{
  "access_token": "<token>",
  "token_type": "bearer",
  "expires_in": 28800,
  "user": {
    "user_id": 1,
    "login": "admin",
    "full_name": "Administrator",
    "roles": ["administrator"]
  }
}
```

Send it on authenticated requests as `Authorization: Bearer <token>`.
`GET /auth/me` returns the current active account; `POST /auth/logout` records
the logout and clears the desktop client's token.

## Data operations

Most application operations use `POST /rpc/{operation}` with a JSON object:

```json
{"args": {}}
```

Read operations include `dashboard`, `products`, `product_catalog`,
`districts`, `stores`, `store_catalog`, `district_catalog`, `periods`, `sources`,
`list_prices`, `price`, `comparisons`, `reports`, and `search_stores`.

Administrator-only operations include `save_product`, `set_product_active`,
`save_store`, `set_store_active`, `update_store_coordinates`, `save_district`,
`ensure_search_source`, `set_user_role`, `delete_price`, `recent_audit`, `users`,
and `set_user_active`. `search_stores` (rpc) is also restricted to administrators. `save_price` and CSV import are available to administrators
and operators. `save_report` is available to any signed-in user and saves only
to that user's account.

CSV import uses `POST /imports` with the raw CSV body and headers
`X-Source-ID` and `X-Upload-Filename-B64` (the UTF-8 file name encoded as
URL-safe Base64); files are limited to 10 MB.
`GET /exports/prices.csv` downloads observations for a signed-in user.
`GET /exports/products.csv`, `stores.csv` and `audit.csv` return server-side
CSV exports (`audit.csv` is administrator-only; any other name returns 404).
All exports use `;` as the delimiter and a UTF-8 BOM. The API returns
HTTP 401 for an absent or expired token, 403 for insufficient role permissions,
409 for a database conflict, and 422 for invalid request data.

The interactive OpenAPI page is available at `/api/v1/docs`.

## Server-only settings

- `DATABASE_URL`: PostgreSQL connection string. Used only by the API server and
  maintenance CLI.
- `API_TOKEN_SECRET`: randomly generated secret, at least 32 characters.
- `NOMINATIM_CONTACT`: contact address sent in the User-Agent to OpenStreetMap
  Nominatim. Store search requires it.
- `NOMINATIM_URL`: optional Nominatim search URL (default public instance).
- `GEOAPIFY_API_KEY`: optional. Adds shops from Geoapify Places (categories
  supermarket, convenience, discount store, food and drink within 15 km of
  Syktyvkar, Ukhta and Vorkuta). Without the key, only Nominatim is used.
- `DADATA_API_KEY`: optional. Fills latitude and longitude of a store saved
  without coordinates, using the address. Coordinates entered by the user are
  never changed. If DaData is unavailable, the store is saved without
  coordinates.

`import_geoapify_stores` (rpc, administrator only) loads shops from Geoapify Places
for Syktyvkar, Ukhta and Vorkuta into the store catalogue. It skips shops already
loaded (same source and external ID). The same load runs from the CLI:
`python -m komi_prices.cli import-geo-stores <admin login>`.

Stores can also be loaded from a CSV file (`;`-separated, UTF-8, columns
`district;name;address;latitude;longitude`) with `python -m komi_prices.cli import-stores-csv
<admin login> <file>`. Duplicates (same district, name and address) are skipped.

Search results (`search_stores`) include `provider` (`nominatim` or
`geoapify`) and `source_id`. A store picked from the results is saved with the
source of the service that found it.
  Never sent to desktop clients.
- `API_HOST` and `API_PORT`: listener address and port. `API_HOST` is restricted
  to loopback; use a separate HTTPS reverse proxy for remote clients.
## Документация по внешним интеграциям

Подробно: [`integrations.md`](integrations.md) (Nominatim, Geoapify, DaData, Росстат), HTTPS: [`https.md`](https.md).
Схема OpenAPI и интерактивная страница доступны на `/api/v1/openapi.json` и `/api/v1/docs`.
Ошибки 404 и 500 возвращаются в JSON с полем `detail`; для ошибки 500 добавляется `error_id`, по которому администратор находит запись в `logs/api.log`.
