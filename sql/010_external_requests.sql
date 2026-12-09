-- 010: журнал запросов к внешним API (пункт 1.7 SRS: логирование запросов, обработка 429 и таймаутов).
-- Таблица нужна для статистики ошибок API на дашборде (пункт 4.6 SRS).

CREATE TABLE external_request_log (
    request_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    service VARCHAR(40) NOT NULL,
    operation VARCHAR(60) NOT NULL,
    outcome VARCHAR(20) NOT NULL CHECK (outcome IN ('ok', 'rate_limited', 'timeout', 'error')),
    http_code INTEGER,
    duration_ms INTEGER NOT NULL CHECK (duration_ms >= 0),
    message VARCHAR(300) NOT NULL DEFAULT '',
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX idx_external_request_created ON external_request_log (created_at);
