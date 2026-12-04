-- =====================================================================
-- Migration 010: the UK nation of each UK project (ENG, SCT, WLS, NIR).
-- Northern Ireland is in the all-island electricity market, not GB's,
-- so GB totals leave NIR out. Filled by `ukpp sync` (projects/corrections.py).
-- =====================================================================

ALTER TABLE project ADD COLUMN IF NOT EXISTS uk_nation CHAR(3) NULL AFTER subregion_code;
CREATE INDEX IF NOT EXISTS ix_project_uk_nation ON project (uk_nation);

INSERT IGNORE INTO schema_migrations (version) VALUES ('010_project_nation');
