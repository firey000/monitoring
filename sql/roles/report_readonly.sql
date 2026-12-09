-- Роль только для чтения для отчётов (SRS 5.1 REC: разграничение прав на уровне БД).
-- Выполняется администратором PostgreSQL (пользователь postgres, например в pgAdmin),
-- подключённым к базе приложения. Пароли в этот файл не записываются.

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'komi_report') THEN
        CREATE ROLE komi_report NOLOGIN;
    END IF;
END
$$;

DO $$
BEGIN
    EXECUTE format('GRANT CONNECT ON DATABASE %I TO komi_report', current_database());
END
$$;

GRANT USAGE ON SCHEMA public TO komi_report;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO komi_report;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO komi_report;

-- Отчётная программа входит под отдельным пользователем. Пароль задаётся вручную:
--   CREATE ROLE report_user LOGIN PASSWORD '<пароль, задаётся администратором>';
--   GRANT komi_report TO report_user;
--
-- Проверка: под report_user чтение проходит, запись запрещена.
--   SELECT count(*) FROM product;                 -- работает
--   INSERT INTO product ... ;                     -- ERROR: permission denied
