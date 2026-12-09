-- Гибкие права ролей (SRS 1.2 REC). Права хранятся в таблице role_permission и меняются администратором.
-- Исходная матрица совпадает с правами, которые были заданы в коде до этой миграции.

CREATE TABLE role_permission (
    role_id BIGINT NOT NULL REFERENCES role(role_id) ON DELETE CASCADE,
    permission VARCHAR(60) NOT NULL,
    PRIMARY KEY (role_id, permission),
    CONSTRAINT chk_role_permission_key CHECK (permission IN (
        'section.dashboard', 'section.products', 'section.stores', 'section.districts',
        'section.prices', 'section.compare', 'section.map', 'section.reports',
        'section.import', 'section.export', 'section.admin', 'section.audit',
        'section.logs', 'section.cache', 'section.store_search', 'section.trash',
        'catalog.edit', 'prices.edit', 'prices.delete', 'import.run', 'import.mappings',
        'export.dataset', 'store_search.run', 'cache.manage', 'logs.view', 'audit.view',
        'users.manage', 'roles.manage'
    ))
);

-- administrator: все права
INSERT INTO role_permission (role_id, permission)
SELECT r.role_id, p.permission
FROM role r
CROSS JOIN (VALUES
    ('section.dashboard'), ('section.products'), ('section.stores'), ('section.districts'),
    ('section.prices'), ('section.compare'), ('section.map'), ('section.reports'),
    ('section.import'), ('section.export'), ('section.admin'), ('section.audit'),
    ('section.logs'), ('section.cache'), ('section.store_search'), ('section.trash'),
    ('catalog.edit'), ('prices.edit'), ('prices.delete'), ('import.run'), ('import.mappings'),
    ('export.dataset'), ('store_search.run'), ('cache.manage'), ('logs.view'), ('audit.view'),
    ('users.manage'), ('roles.manage')
) AS p(permission)
WHERE r.name = 'administrator';

-- operator: просмотр разделов, ввод цен, импорт и сопоставления
INSERT INTO role_permission (role_id, permission)
SELECT r.role_id, p.permission
FROM role r
CROSS JOIN (VALUES
    ('section.dashboard'), ('section.products'), ('section.stores'), ('section.districts'),
    ('section.prices'), ('section.compare'), ('section.map'), ('section.reports'),
    ('section.import'), ('section.export'),
    ('prices.edit'), ('import.run'), ('import.mappings')
) AS p(permission)
WHERE r.name = 'operator';

-- analyst: просмотр, сравнение, отчёты и экспорт в интерфейсе
INSERT INTO role_permission (role_id, permission)
SELECT r.role_id, p.permission
FROM role r
CROSS JOIN (VALUES
    ('section.dashboard'), ('section.products'), ('section.stores'), ('section.districts'),
    ('section.prices'), ('section.compare'), ('section.map'), ('section.reports'),
    ('section.export')
) AS p(permission)
WHERE r.name = 'analyst';

-- viewer: только просмотр справочников, цен, карты и отчётов
INSERT INTO role_permission (role_id, permission)
SELECT r.role_id, p.permission
FROM role r
CROSS JOIN (VALUES
    ('section.dashboard'), ('section.products'), ('section.stores'), ('section.districts'),
    ('section.prices'), ('section.compare'), ('section.map'), ('section.reports')
) AS p(permission)
WHERE r.name = 'viewer';
