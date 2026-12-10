-- SRS 5.2 REC: секрет TOTP хранится зашифрованным (secret_box). Зашифрованная строка длиннее 64 символов,
-- поэтому колонка становится TEXT. Открытые секреты, записанные до миграции, читаются и шифруются командой encrypt-totp.
ALTER TABLE user_account ALTER COLUMN totp_secret TYPE TEXT;
