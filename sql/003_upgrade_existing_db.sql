-- Миграция для баз, созданных по ранним версиям схемы (до OpenStreetMap Nominatim).
-- 1. Добавляет недостающие индексы.
-- 2. Магазины из устаревших источников типа gis переносятся на ручной источник,
--    чтобы сохранить историю цен. Внешние идентификаторы этих источников очищаются.
-- 3. Устаревшие источники типа gis удаляются. Действующие источники: OpenStreetMap Nominatim
--    и Geoapify Places (см. список ниже).
-- Запуск: psql -h 127.0.0.1 -U postgres -d price_monitoring -v ON_ERROR_STOP=1 -f sql/003_upgrade_existing_db.sql
-- Миграция выполняется в одной транзакции: при ошибке ничего не меняется.

BEGIN;

CREATE INDEX IF NOT EXISTS idx_import_batch_started_at ON import_batch (started_at);
CREATE INDEX IF NOT EXISTS idx_price_observation_source_id ON price_observation (source_id);

-- Устаревшие источники: тип gis, которого нет в текущем списке действующих.
CREATE TEMP TABLE legacy_gis_source ON COMMIT DROP AS
SELECT source_id FROM data_source
WHERE source_type = 'gis'
  AND name NOT IN ('OpenStreetMap Nominatim', 'Geoapify Places');

DO $$
DECLARE
    manual_id BIGINT;
BEGIN
    SELECT source_id INTO manual_id
    FROM data_source
    WHERE source_type = 'manual' AND is_active
    ORDER BY source_id
    LIMIT 1;

    IF manual_id IS NULL THEN
        RAISE EXCEPTION 'Нет активного ручного источника данных (source_type = manual). Создайте его и повторите миграцию.';
    END IF;

    UPDATE store
    SET source_id = manual_id,
        external_id = NULL
    WHERE source_id IN (SELECT source_id FROM legacy_gis_source);

    DELETE FROM api_cache
    WHERE source_id IN (SELECT source_id FROM legacy_gis_source);

    DELETE FROM data_source
    WHERE source_id IN (SELECT source_id FROM legacy_gis_source);
END $$;

INSERT INTO data_source (name, source_type, base_url, is_active)
VALUES ('OpenStreetMap Nominatim', 'gis', 'https://nominatim.openstreetmap.org', TRUE)
ON CONFLICT (name) DO UPDATE
SET base_url = EXCLUDED.base_url,
    is_active = TRUE;

COMMIT;
