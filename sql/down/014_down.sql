ALTER TABLE district DROP COLUMN IF EXISTS is_published;
DROP TABLE IF EXISTS user_device;
DROP TABLE IF EXISTS user_access_rule;
ALTER TABLE user_account DROP CONSTRAINT IF EXISTS chk_user_token_version;
ALTER TABLE user_account DROP COLUMN IF EXISTS token_version;
