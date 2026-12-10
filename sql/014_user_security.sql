-- SRS 4.1 / 4.2 / 4.3 (REC): ограничение входа по IP и устройству, завершение сеансов,
-- сброс пароля (через версию токена) и публикация районов.

-- Версия токена: увеличивается при сбросе пароля и завершении сеансов, старые токены перестают работать.
ALTER TABLE user_account
    ADD COLUMN token_version INTEGER NOT NULL DEFAULT 1,
    ADD CONSTRAINT chk_user_token_version CHECK (token_version >= 1);

-- Правила доступа: kind = 'ip' (сеть в виде CIDR) или 'device' (идентификатор устройства).
-- Если у пользователя нет правил типа, ограничения этого типа не действуют.
CREATE TABLE user_access_rule (
    rule_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id BIGINT NOT NULL REFERENCES user_account(user_id) ON DELETE CASCADE,
    rule_kind VARCHAR(10) NOT NULL,
    rule_value VARCHAR(100) NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT chk_access_rule_kind CHECK (rule_kind IN ('ip', 'device')),
    CONSTRAINT chk_access_rule_value CHECK (length(trim(rule_value)) > 0),
    CONSTRAINT uq_access_rule UNIQUE (user_id, rule_kind, rule_value)
);

-- Устройства, с которых пользователь входил (администратор выбирает, какие разрешить).
CREATE TABLE user_device (
    user_id BIGINT NOT NULL REFERENCES user_account(user_id) ON DELETE CASCADE,
    device_id VARCHAR(64) NOT NULL,
    last_ip VARCHAR(64) NOT NULL DEFAULT '',
    first_seen TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_seen TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (user_id, device_id),
    CONSTRAINT chk_user_device_id CHECK (length(trim(device_id)) >= 8)
);

-- Публикация района: снятый с публикации район не попадает в выгрузки цен.
ALTER TABLE district
    ADD COLUMN is_published BOOLEAN NOT NULL DEFAULT TRUE;
