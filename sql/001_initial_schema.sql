-- Initial schema for a new, empty PostgreSQL database only.
-- Do not run this file against an existing project database.
BEGIN;

CREATE TABLE district (
    district_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name VARCHAR(100) NOT NULL UNIQUE,
    district_type VARCHAR(50) NOT NULL,
    code VARCHAR(20) UNIQUE,
    CONSTRAINT chk_district_name CHECK (length(trim(name)) >= 2)
);

CREATE TABLE data_source (
    source_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name VARCHAR(100) NOT NULL UNIQUE,
    source_type VARCHAR(30) NOT NULL,
    base_url VARCHAR(300),
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    CONSTRAINT chk_data_source_type
        CHECK (source_type IN ('rosstat', 'marketplace', 'gis', 'manual')),
    CONSTRAINT chk_data_source_name CHECK (length(trim(name)) >= 2)
);

CREATE TABLE product (
    product_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name VARCHAR(200) NOT NULL,
    category VARCHAR(100) NOT NULL,
    unit VARCHAR(30) NOT NULL,
    rosstat_code VARCHAR(30) UNIQUE,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    CONSTRAINT uniq_product_name_unit UNIQUE (name, unit),
    CONSTRAINT chk_product_name CHECK (length(trim(name)) >= 2),
    CONSTRAINT chk_product_unit CHECK (unit IN ('шт.', 'кг', 'л', 'упак.'))
);

CREATE TABLE period (
    period_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    period_type VARCHAR(20) NOT NULL,
    date_from DATE NOT NULL,
    date_to DATE NOT NULL,
    label VARCHAR(100) NOT NULL,
    CONSTRAINT uniq_period_dates UNIQUE (period_type, date_from, date_to),
    CONSTRAINT chk_period_type
        CHECK (period_type IN ('day', 'week', 'month', 'quarter')),
    CONSTRAINT chk_period_dates CHECK (date_from <= date_to)
);

CREATE TABLE store (
    store_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    district_id BIGINT NOT NULL REFERENCES district(district_id) ON DELETE RESTRICT,
    source_id BIGINT NOT NULL REFERENCES data_source(source_id) ON DELETE RESTRICT,
    name VARCHAR(150) NOT NULL,
    address VARCHAR(300) NOT NULL,
    latitude NUMERIC(9, 6),
    longitude NUMERIC(9, 6),
    external_id VARCHAR(100),
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    CONSTRAINT uniq_store_source_external_id UNIQUE (source_id, external_id),
    CONSTRAINT chk_store_name CHECK (length(trim(name)) >= 2),
    CONSTRAINT chk_store_latitude CHECK (latitude BETWEEN -90 AND 90),
    CONSTRAINT chk_store_longitude CHECK (longitude BETWEEN -180 AND 180)
);

CREATE TABLE user_account (
    user_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    login VARCHAR(60) NOT NULL UNIQUE,
    password_hash VARCHAR(255) NOT NULL,
    full_name VARCHAR(150) NOT NULL,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT chk_user_account_login CHECK (length(trim(login)) >= 3),
    CONSTRAINT chk_user_account_password_hash CHECK (length(password_hash) >= 10)
);

CREATE TABLE role (
    role_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name VARCHAR(50) NOT NULL UNIQUE,
    description VARCHAR(200)
);

CREATE TABLE user_role (
    user_id BIGINT NOT NULL REFERENCES user_account(user_id) ON DELETE CASCADE,
    role_id BIGINT NOT NULL REFERENCES role(role_id) ON DELETE CASCADE,
    PRIMARY KEY (user_id, role_id)
);

CREATE TABLE import_batch (
    import_batch_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id BIGINT NOT NULL REFERENCES user_account(user_id) ON DELETE RESTRICT,
    source_id BIGINT NOT NULL REFERENCES data_source(source_id) ON DELETE RESTRICT,
    file_name VARCHAR(255) NOT NULL,
    file_type VARCHAR(10) NOT NULL,
    status VARCHAR(30) NOT NULL,
    rows_total INTEGER NOT NULL DEFAULT 0,
    rows_loaded INTEGER NOT NULL DEFAULT 0,
    rows_failed INTEGER NOT NULL DEFAULT 0,
    started_at TIMESTAMP NOT NULL,
    finished_at TIMESTAMP,
    CONSTRAINT chk_import_batch_file_type
        CHECK (file_type IN ('csv', 'xlsx', 'json')),
    CONSTRAINT chk_import_batch_status
        CHECK (status IN ('started', 'completed', 'completed_with_errors', 'failed')),
    CONSTRAINT chk_import_batch_rows
        CHECK (rows_total >= 0 AND rows_loaded >= 0 AND rows_failed >= 0),
    CONSTRAINT chk_import_batch_row_sum
        CHECK (rows_loaded + rows_failed <= rows_total),
    CONSTRAINT chk_import_batch_dates
        CHECK (finished_at IS NULL OR finished_at >= started_at)
);

CREATE TABLE price_observation (
    price_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    product_id BIGINT NOT NULL REFERENCES product(product_id) ON DELETE RESTRICT,
    store_id BIGINT NOT NULL REFERENCES store(store_id) ON DELETE RESTRICT,
    period_id BIGINT NOT NULL REFERENCES period(period_id) ON DELETE RESTRICT,
    source_id BIGINT NOT NULL REFERENCES data_source(source_id) ON DELETE RESTRICT,
    import_batch_id BIGINT
        REFERENCES import_batch(import_batch_id) ON DELETE SET NULL,
    price_value NUMERIC(12, 2) NOT NULL,
    currency CHAR(3) NOT NULL DEFAULT 'RUB',
    is_promotional BOOLEAN NOT NULL DEFAULT FALSE,
    observed_at TIMESTAMP NOT NULL,
    loaded_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uniq_price_observation
        UNIQUE (product_id, store_id, period_id, source_id, observed_at),
    CONSTRAINT chk_price_observation_value CHECK (price_value >= 0),
    CONSTRAINT chk_price_observation_currency CHECK (currency = 'RUB')
);

CREATE TABLE api_cache (
    cache_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    source_id BIGINT NOT NULL REFERENCES data_source(source_id) ON DELETE CASCADE,
    request_key VARCHAR(300) NOT NULL,
    response_body JSONB NOT NULL,
    received_at TIMESTAMP NOT NULL,
    expires_at TIMESTAMP NOT NULL,
    status VARCHAR(20) NOT NULL,
    CONSTRAINT uniq_api_cache_request
        UNIQUE (source_id, request_key, received_at),
    CONSTRAINT chk_api_cache_dates CHECK (expires_at >= received_at),
    CONSTRAINT chk_api_cache_status
        CHECK (status IN ('success', 'error', 'expired'))
);

CREATE TABLE report (
    report_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id BIGINT NOT NULL REFERENCES user_account(user_id) ON DELETE RESTRICT,
    period_id BIGINT NOT NULL REFERENCES period(period_id) ON DELETE RESTRICT,
    name VARCHAR(200) NOT NULL,
    report_type VARCHAR(30) NOT NULL,
    parameters JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT chk_report_type
        CHECK (report_type IN ('comparison', 'dynamics', 'district_summary')),
    CONSTRAINT chk_report_name CHECK (length(trim(name)) >= 2)
);

CREATE TABLE audit_log (
    audit_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id BIGINT REFERENCES user_account(user_id) ON DELETE SET NULL,
    entity_name VARCHAR(60) NOT NULL,
    entity_id BIGINT,
    action_type VARCHAR(20) NOT NULL,
    old_data JSONB,
    new_data JSONB,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT chk_audit_log_action_type
        CHECK (action_type IN ('login', 'insert', 'update', 'delete', 'logout')),
    CONSTRAINT chk_audit_log_entity CHECK (length(trim(entity_name)) >= 2)
);

CREATE INDEX idx_store_district_id ON store(district_id);
CREATE INDEX idx_store_source_id ON store(source_id);
CREATE INDEX idx_price_observation_product_id ON price_observation(product_id);
CREATE INDEX idx_price_observation_store_id ON price_observation(store_id);
CREATE INDEX idx_price_observation_period_id ON price_observation(period_id);
CREATE INDEX idx_price_observation_source_id ON price_observation(source_id);
CREATE INDEX idx_price_observation_observed_at ON price_observation(observed_at);
CREATE INDEX idx_api_cache_expires_at ON api_cache(expires_at);
CREATE INDEX idx_audit_log_created_at ON audit_log(created_at);
CREATE INDEX idx_import_batch_started_at ON import_batch(started_at);

COMMENT ON TABLE price_observation IS
    'История наблюдений цены товара в конкретном магазине.';
COMMENT ON TABLE api_cache IS
    'Кеш внешних API с датой получения и сроком действия.';
COMMENT ON TABLE audit_log IS
    'Журнал входов и операций пользователей.';

COMMIT;