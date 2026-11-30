DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema='dashboard_meta' AND table_name='app_users' AND column_name='is_admin') THEN
        ALTER TABLE dashboard_meta.app_users ADD COLUMN is_admin boolean NOT NULL DEFAULT false;
    END IF;
END $$;
