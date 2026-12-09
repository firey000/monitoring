-- Возвращает правило версии 011 (с переходами completed -> rolled_back и completed_with_errors -> rolled_back).
CREATE OR REPLACE FUNCTION guard_import_batch_status() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.status IS DISTINCT FROM NEW.status THEN
        IF NOT (
            (OLD.status = 'started' AND NEW.status IN ('completed', 'completed_with_errors', 'failed', 'rolled_back'))
            OR (OLD.status = 'completed' AND NEW.status = 'rolled_back')
            OR (OLD.status = 'completed_with_errors' AND NEW.status = 'rolled_back')
        ) THEN
            RAISE EXCEPTION 'Недопустимый переход статуса импорта: % -> %', OLD.status, NEW.status
                USING ERRCODE = 'check_violation';
        END IF;
    END IF;
    RETURN NEW;
END;
$$;
