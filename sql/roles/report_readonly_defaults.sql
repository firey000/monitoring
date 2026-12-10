-- Доступ роли komi_report на чтение таблиц, которые создаёт пользователь приложения komi_user
-- (миграции). Без этой строки новые таблицы миграций недоступны для отчётов, потому что
-- ALTER DEFAULT PRIVILEGES из report_readonly.sql действует только на объекты, созданные postgres.
-- Выполняется от postgres в базе price_monitoring. Пароли в этот файл не записываются.

ALTER DEFAULT PRIVILEGES FOR ROLE komi_user IN SCHEMA public GRANT SELECT ON TABLES TO komi_report;
