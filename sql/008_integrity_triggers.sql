-- 008: триггеры целостности (2.8 REC): запрет некорректных состояний, которые не выражаются CHECK.

-- Журнал аудита только для чтения. Единственное допустимое изменение: обнуление user_id,
-- которое делает внешний ключ ON DELETE SET NULL при удалении пользователя.
CREATE OR REPLACE FUNCTION guard_audit_log() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'Записи журнала аудита нельзя удалять';
    END IF;
    IF OLD.user_id IS NOT NULL AND NEW.user_id IS NULL
       AND (to_jsonb(NEW) - 'user_id') = (to_jsonb(OLD) - 'user_id') THEN
        RETURN NEW;
    END IF;
    RAISE EXCEPTION 'Записи журнала аудита нельзя изменять';
END;
$$;
CREATE TRIGGER trg_audit_log_guard
    BEFORE UPDATE OR DELETE ON audit_log
    FOR EACH ROW EXECUTE FUNCTION guard_audit_log();

-- Пакет импорта: статус меняется только из «started» в итоговый; после завершения числа строк зафиксированы.
CREATE OR REPLACE FUNCTION guard_import_batch() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.status <> 'started' THEN
        IF NEW.status IS DISTINCT FROM OLD.status
           OR NEW.rows_total <> OLD.rows_total
           OR NEW.rows_loaded <> OLD.rows_loaded
           OR NEW.rows_failed <> OLD.rows_failed THEN
            RAISE EXCEPTION 'Завершённый пакет импорта № % нельзя изменять', OLD.import_batch_id;
        END IF;
    ELSIF NEW.status = 'started' AND NEW.status IS DISTINCT FROM OLD.status THEN
        RAISE EXCEPTION 'Пакет импорта нельзя вернуть в статус started';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER trg_import_batch_guard
    BEFORE UPDATE ON import_batch
    FOR EACH ROW EXECUTE FUNCTION guard_import_batch();

-- Цена не может относиться к будущему более чем на сутки (CHECK не может использовать текущее время).
CREATE OR REPLACE FUNCTION guard_price_observation() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.observed_at > CURRENT_TIMESTAMP + INTERVAL '1 day' THEN
        RAISE EXCEPTION 'Дата наблюдения не может быть позже текущего времени более чем на сутки';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER trg_price_observation_guard
    BEFORE INSERT OR UPDATE ON price_observation
    FOR EACH ROW EXECUTE FUNCTION guard_price_observation();
