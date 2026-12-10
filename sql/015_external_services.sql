-- SRS 4.4 REC: настройки внешних API (адрес, ключ, таймаут, повторы, включение) в базе.
-- Ключи хранятся зашифрованными (secret_box, тот же мастер-ключ, что и секреты .env).
CREATE TABLE external_service (
    service_code VARCHAR(20) PRIMARY KEY,
    base_url VARCHAR(300) NOT NULL DEFAULT '',
    api_key_secret TEXT NOT NULL DEFAULT '',
    contact VARCHAR(200) NOT NULL DEFAULT '',
    timeout_seconds INTEGER NOT NULL DEFAULT 15,
    retry_count INTEGER NOT NULL DEFAULT 2,
    enabled BOOLEAN NOT NULL DEFAULT TRUE,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_by BIGINT REFERENCES user_account(user_id) ON DELETE SET NULL,
    CONSTRAINT chk_external_service_code CHECK (service_code IN ('nominatim', 'geoapify', 'dadata')),
    CONSTRAINT chk_external_service_timeout CHECK (timeout_seconds BETWEEN 1 AND 120),
    CONSTRAINT chk_external_service_retry CHECK (retry_count BETWEEN 0 AND 5)
);

INSERT INTO external_service (service_code) VALUES ('nominatim'), ('geoapify'), ('dadata');
