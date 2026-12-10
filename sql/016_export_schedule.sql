-- SRS 4.7 REC: автовыгрузка по расписанию (ежедневно или еженедельно, время Москвы).
-- Каждый запуск создаёт задание в export_job, поэтому файл скачивается тем же способом, что и ручная выгрузка.
CREATE TABLE export_schedule (
    schedule_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id BIGINT NOT NULL REFERENCES user_account(user_id) ON DELETE CASCADE,
    name VARCHAR(80) NOT NULL,
    file_format VARCHAR(10) NOT NULL,
    columns_list VARCHAR(300) NOT NULL DEFAULT '',
    delimiter CHAR(1) NOT NULL DEFAULT ';',
    encoding VARCHAR(12) NOT NULL DEFAULT 'utf-8-sig',
    include_related BOOLEAN NOT NULL DEFAULT FALSE,
    period_days INTEGER NOT NULL DEFAULT 0,
    frequency VARCHAR(10) NOT NULL,
    weekday SMALLINT NOT NULL DEFAULT 0,
    run_time TIME NOT NULL,
    enabled BOOLEAN NOT NULL DEFAULT TRUE,
    keep_files INTEGER NOT NULL DEFAULT 30,
    next_run_at TIMESTAMPTZ NOT NULL,
    last_run_at TIMESTAMPTZ,
    last_status VARCHAR(20),
    last_error VARCHAR(400),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT chk_export_schedule_format CHECK (file_format IN ('csv', 'json', 'xlsx', 'pdf')),
    CONSTRAINT chk_export_schedule_delimiter CHECK (delimiter IN (';', ',')),
    CONSTRAINT chk_export_schedule_encoding CHECK (encoding IN ('utf-8-sig', 'cp1251')),
    CONSTRAINT chk_export_schedule_period CHECK (period_days BETWEEN 0 AND 3650),
    CONSTRAINT chk_export_schedule_frequency CHECK (frequency IN ('daily', 'weekly')),
    CONSTRAINT chk_export_schedule_weekday CHECK (weekday BETWEEN 0 AND 6),
    CONSTRAINT chk_export_schedule_keep CHECK (keep_files BETWEEN 1 AND 365)
);
CREATE INDEX idx_export_schedule_due ON export_schedule (enabled, next_run_at);
