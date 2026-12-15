ALTER TABLE archive_pdf_files
    ADD COLUMN IF NOT EXISTS inserted_at timestamptz,
    ADD COLUMN IF NOT EXISTS user_id bigint;
ALTER TABLE archive_pdf_files ALTER COLUMN inserted_at SET DEFAULT CURRENT_TIMESTAMP;
