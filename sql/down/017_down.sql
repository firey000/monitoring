-- Откат возможен только после расшифровки секретов: команда decrypt-totp, затем эта миграция.
ALTER TABLE user_account ALTER COLUMN totp_secret TYPE VARCHAR(64);
