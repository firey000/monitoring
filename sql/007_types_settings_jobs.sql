-- 007: ENUM-типы для статусов и видов (2.4 REC), таблица настроек (2.1 REC),
-- фоновые задания выгрузки с прогрессом (1.6 REC).
-- Миграция применяется раннером komi_prices/migrate.py в одной транзакции.

ALTER TABLE import_batch DROP CONSTRAINT chk_import_batch_status;
ALTER TABLE import_batch DROP CONSTRAINT chk_import_batch_file_type;
ALTER TABLE audit_log DROP CONSTRAINT chk_audit_log_action_type;
ALTER TABLE api_cache DROP CONSTRAINT chk_api_cache_status;
ALTER TABLE data_source DROP CONSTRAINT chk_data_source_type;
ALTER TABLE report DROP CONSTRAINT chk_report_type;

CREATE TYPE import_status AS ENUM ('started', 'completed', 'completed_with_errors', 'failed', 'rolled_back');
CREATE TYPE file_kind AS ENUM ('csv', 'xlsx', 'json');
CREATE TYPE audit_action AS ENUM ('login', 'insert', 'update', 'delete', 'logout');
CREATE TYPE cache_status AS ENUM ('success', 'error', 'expired');
CREATE TYPE source_kind AS ENUM ('rosstat', 'marketplace', 'gis', 'manual');
CREATE TYPE report_kind AS ENUM ('comparison', 'dynamics', 'district_summary');
CREATE TYPE export_format AS ENUM ('csv', 'json', 'xlsx', 'pdf');
CREATE TYPE job_status AS ENUM ('queued', 'running', 'done', 'failed');

ALTER TABLE import_batch ALTER COLUMN status TYPE import_status USING status::import_status;
ALTER TABLE import_batch ALTER COLUMN file_type TYPE file_kind USING file_type::file_kind;
ALTER TABLE audit_log ALTER COLUMN action_type TYPE audit_action USING action_type::audit_action;
ALTER TABLE api_cache ALTER COLUMN status TYPE cache_status USING status::cache_status;
ALTER TABLE data_source ALTER COLUMN source_type TYPE source_kind USING source_type::source_kind;
ALTER TABLE report ALTER COLUMN report_type TYPE report_kind USING report_type::report_kind;

CREATE TABLE app_setting (
    key VARCHAR(80) PRIMARY KEY,
    value JSONB NOT NULL,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_by BIGINT REFERENCES user_account(user_id) ON DELETE SET NULL,
    CONSTRAINT chk_app_setting_key CHECK (key ~ '^[a-z][a-z0-9_.]{2,79}$')
);

CREATE TABLE export_job (
    job_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id BIGINT NOT NULL REFERENCES user_account(user_id) ON DELETE CASCADE,
    dataset VARCHAR(30) NOT NULL DEFAULT 'prices',
    file_format export_format NOT NULL,
    status job_status NOT NULL DEFAULT 'queued',
    progress SMALLINT NOT NULL DEFAULT 0,
    parameters JSONB NOT NULL DEFAULT '{}'::jsonb,
    file_path VARCHAR(400),
    file_name VARCHAR(120),
    row_count INTEGER,
    error_message VARCHAR(400),
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    finished_at TIMESTAMP,
    CONSTRAINT chk_export_job_progress CHECK (progress BETWEEN 0 AND 100),
    CONSTRAINT chk_export_job_dates CHECK (finished_at IS NULL OR finished_at >= created_at),
    CONSTRAINT chk_export_job_rows CHECK (row_count IS NULL OR row_count >= 0)
);
CREATE INDEX idx_export_job_user_created ON export_job (user_id, created_at);
