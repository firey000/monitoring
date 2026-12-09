-- Откат 010: удаляет журнал запросов к внешним API.
DROP INDEX IF EXISTS idx_external_request_created;
DROP TABLE IF EXISTS external_request_log;
