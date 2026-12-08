CREATE TABLE IF NOT EXISTS dashboard_meta.dashboard_widget_placements (
    dashboard_id integer NOT NULL REFERENCES dashboard_meta.sys_dashboards(dashboard_id) ON DELETE CASCADE,
    widget_id integer NOT NULL REFERENCES dashboard_meta.sys_dashboard_widgets(widget_id) ON DELETE CASCADE,
    grid_pos_x integer NOT NULL DEFAULT 0,
    grid_pos_y integer NOT NULL DEFAULT 0,
    grid_width integer NOT NULL DEFAULT 6,
    grid_height integer NOT NULL DEFAULT 4,
    sort_order integer NOT NULL DEFAULT 0,
    is_visible boolean NOT NULL DEFAULT true,
    PRIMARY KEY (dashboard_id, widget_id)
);
CREATE INDEX IF NOT EXISTS placements_widget_idx ON dashboard_meta.dashboard_widget_placements(widget_id);
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema='dashboard_meta'
        AND table_name='sys_dashboard_widgets' AND column_name='dashboard_id') THEN
        INSERT INTO dashboard_meta.dashboard_widget_placements
        SELECT dashboard_id, widget_id, COALESCE(grid_pos_x,0), COALESCE(grid_pos_y,0),
            COALESCE(grid_width,6), COALESCE(grid_height,4), COALESCE(sort_order,0), COALESCE(is_visible,true)
        FROM dashboard_meta.sys_dashboard_widgets WHERE dashboard_id IS NOT NULL
        ON CONFLICT (dashboard_id, widget_id) DO NOTHING;
        ALTER TABLE dashboard_meta.sys_dashboard_widgets DROP COLUMN dashboard_id;
    END IF;
END $$;
