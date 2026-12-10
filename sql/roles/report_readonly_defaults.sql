-- Доступ роли komi_report на чтение таблиц, которые будут созданы миграциями.
-- ALTER DEFAULT PRIVILEGES из report_readonly.sql действует только на объекты, созданные
-- ролью, от которой выполнен скрипт. Роль, которая создаёт таблицы миграциями, должна совпадать
-- с ролью в FOR ROLE. Проверка владельца: SELECT tableowner FROM pg_tables WHERE tablename = 'product';
-- Выполняется от postgres в базе price_monitoring. Пароли в этот файл не записываются.

ALTER DEFAULT PRIVILEGES FOR ROLE postgres IN SCHEMA public GRANT SELECT ON TABLES TO komi_report;
