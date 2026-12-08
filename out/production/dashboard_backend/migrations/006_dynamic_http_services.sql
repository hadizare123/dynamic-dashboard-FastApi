ALTER TABLE dashboard_meta.sys_data_sources
    ADD COLUMN IF NOT EXISTS service_config JSONB;

ALTER TABLE dashboard_meta.sys_data_sources
    DROP CONSTRAINT IF EXISTS sys_data_sources_kind_config_ck;
ALTER TABLE dashboard_meta.sys_data_sources
    ADD CONSTRAINT sys_data_sources_kind_config_ck CHECK (
        (source_kind = 'DATABASE' AND db_type IS NOT NULL AND jdbc_url IS NOT NULL AND service_key IS NULL)
        OR
        (source_kind = 'HTTP_SERVICE' AND service_key IS NOT NULL
         AND service_key ~ '^[a-z][a-z0-9_]{0,49}$'
         AND db_type IS NULL AND jdbc_url IS NULL AND username IS NULL)
    );
