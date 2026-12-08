-- Миграция 004: индексы для внешних ключей и для фильтров журнала и импорта.
-- Только добавляет индексы: данные не меняются, повторный запуск безопасен.
-- Запуск: psql -h 127.0.0.1 -U komi_user -d komi_prices -v ON_ERROR_STOP=1 -f sql/004_indexes.sql

BEGIN;

-- Внешние ключи без индекса (по ним идут выборки и проверки ON DELETE)
CREATE INDEX IF NOT EXISTS idx_audit_log_user_id ON audit_log (user_id);
CREATE INDEX IF NOT EXISTS idx_import_batch_source_id ON import_batch (source_id);
CREATE INDEX IF NOT EXISTS idx_import_batch_user_id ON import_batch (user_id);
CREATE INDEX IF NOT EXISTS idx_price_observation_import_batch_id ON price_observation (import_batch_id);
CREATE INDEX IF NOT EXISTS idx_report_period_id ON report (period_id);
CREATE INDEX IF NOT EXISTS idx_report_user_id ON report (user_id);
CREATE INDEX IF NOT EXISTS idx_user_role_role_id ON user_role (role_id);

-- История цен: фильтр по товару и сортировка по дате наблюдения
CREATE INDEX IF NOT EXISTS idx_price_observation_product_observed ON price_observation (product_id, observed_at DESC);

-- Фильтры журнала: пользователь и дата; состояние пакетов импорта
CREATE INDEX IF NOT EXISTS idx_audit_log_user_created ON audit_log (user_id, created_at);
CREATE INDEX IF NOT EXISTS idx_import_batch_status ON import_batch (status);

COMMIT;
