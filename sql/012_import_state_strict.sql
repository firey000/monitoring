-- Уточнение машины состояний импорта (SRS 1.10 REC).
-- Из состояния started пакет переходит только в конечное состояние:
--   started -> completed | completed_with_errors | failed | rolled_back
-- Завершённые пакеты (completed, completed_with_errors, failed, rolled_back) не меняются.
-- Приложение не отменяет уже завершённый импорт, поэтому переход completed_with_errors -> rolled_back
-- из версии 011 убран. Существующий запрет изменения завершённых пакетов (008) остаётся в силе.

CREATE OR REPLACE FUNCTION guard_import_batch_status() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.status IS DISTINCT FROM NEW.status THEN
        IF NOT (
            OLD.status = 'started'
            AND NEW.status IN ('completed', 'completed_with_errors', 'failed', 'rolled_back')
        ) THEN
            RAISE EXCEPTION 'Недопустимый переход статуса импорта: % -> %', OLD.status, NEW.status
                USING ERRCODE = 'check_violation';
        END IF;
    END IF;
    RETURN NEW;
END;
$$;
