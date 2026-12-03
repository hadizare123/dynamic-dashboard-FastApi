UPDATE dashboard_meta.sys_dashboards
SET layout_type = 'ADVANCED'
WHERE layout_type = 'GRID'
  AND dashboard_code ~ '^design-[0-9a-f]{32}$';
