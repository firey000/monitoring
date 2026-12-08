-- Двухфакторная защита входа (TOTP, RFC 6238). Повторный запуск безопасен.
ALTER TABLE user_account ADD COLUMN IF NOT EXISTS totp_secret VARCHAR(64);
ALTER TABLE user_account ADD COLUMN IF NOT EXISTS totp_enabled BOOLEAN NOT NULL DEFAULT FALSE;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint WHERE conname = 'chk_user_account_totp'
    ) THEN
        ALTER TABLE user_account
            ADD CONSTRAINT chk_user_account_totp
            CHECK (NOT totp_enabled OR totp_secret IS NOT NULL);
    END IF;
END $$;
