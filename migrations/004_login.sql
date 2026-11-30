CREATE TABLE IF NOT EXISTS dashboard_meta.app_users (
    user_id serial PRIMARY KEY,
    username varchar(100) NOT NULL UNIQUE,
    password_hash varchar(512) NOT NULL,
    is_active boolean NOT NULL DEFAULT true,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS dashboard_meta.login_sessions (
    token_hash varchar(64) PRIMARY KEY,
    user_id integer NOT NULL REFERENCES dashboard_meta.app_users(user_id) ON DELETE CASCADE,
    expires_at timestamptz NOT NULL
);
CREATE INDEX IF NOT EXISTS login_sessions_user_idx ON dashboard_meta.login_sessions(user_id);
CREATE INDEX IF NOT EXISTS login_sessions_expiry_idx ON dashboard_meta.login_sessions(expires_at);
CREATE TABLE IF NOT EXISTS dashboard_meta.login_limits (
    bucket varchar(64) PRIMARY KEY,
    attempts integer NOT NULL,
    resets_at timestamptz NOT NULL
);
