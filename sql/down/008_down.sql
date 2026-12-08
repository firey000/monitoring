-- Откат 008: снимает триггеры и функции.
DROP TRIGGER IF EXISTS trg_price_observation_guard ON price_observation;
DROP FUNCTION IF EXISTS guard_price_observation();
DROP TRIGGER IF EXISTS trg_import_batch_guard ON import_batch;
DROP FUNCTION IF EXISTS guard_import_batch();
DROP TRIGGER IF EXISTS trg_audit_log_guard ON audit_log;
DROP FUNCTION IF EXISTS guard_audit_log();
