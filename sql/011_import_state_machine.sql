-- Машина состояний импорта (SRS 1.10 REC).
-- Допустимые переходы статуса пакета импорта:
--   started -> completed | completed_with_errors | failed | rolled_back
--   completed -> rolled_back
--   completed_with_errors -> rolled_back
-- failed и rolled_back — конечные состояния. Любой другой переход отклоняется на уровне БД.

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

DROP TRIGGER IF EXISTS trg_import_batch_status ON import_batch;
CREATE TRIGGER trg_import_batch_status
    BEFORE UPDATE OF status ON import_batch
    FOR EACH ROW EXECUTE FUNCTION guard_import_batch_status();
