-- =====================================================================
-- Migration 011: the share of demand met by low-carbon output (wind,
-- solar, nuclear) half-hour by half-hour, surplus not counted, from the
-- hourly model (forecast/hourly.py served_share).
-- =====================================================================

ALTER TABLE forecast_driver ADD COLUMN IF NOT EXISTS lowcarbon_served DOUBLE NULL;

INSERT IGNORE INTO schema_migrations (version) VALUES ('011_lowcarbon_served');
