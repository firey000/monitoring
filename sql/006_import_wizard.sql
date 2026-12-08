-- Мастер импорта (пункты 1.5, 3.8, 4.7 SRS): статус «откат» и сохранённые сопоставления колонок.
-- Повторный запуск безопасен.

ALTER TABLE import_batch DROP CONSTRAINT IF EXISTS chk_import_batch_status;
ALTER TABLE import_batch
    ADD CONSTRAINT chk_import_batch_status
    CHECK (status IN ('started', 'completed', 'completed_with_errors', 'failed', 'rolled_back'));

CREATE TABLE IF NOT EXISTS import_mapping (
    import_mapping_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id BIGINT NOT NULL REFERENCES user_account(user_id) ON DELETE CASCADE,
    name VARCHAR(80) NOT NULL,
    delimiter VARCHAR(1) NOT NULL DEFAULT ';',
    mapping JSONB NOT NULL,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT chk_import_mapping_delimiter CHECK (delimiter IN (';', ',')),
    CONSTRAINT uq_import_mapping_user_name UNIQUE (user_id, name)
);
