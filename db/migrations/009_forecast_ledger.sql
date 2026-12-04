-- =====================================================================
-- Migration 009: the forecast ledger (every published forecast scored
-- against outturn; `ukpp forecast` writes it) and two hourly-model columns.
-- =====================================================================

CREATE TABLE IF NOT EXISTS forecast_ledger (
  run_id        INT UNSIGNED NOT NULL,
  as_of         DATE         NOT NULL,
  scenario      VARCHAR(16)  NOT NULL,      -- central (with PESTEL) or model_only
  bucket        VARCHAR(16)  NOT NULL,      -- horizon bucket, e.g. '8-30 days'
  bucket_order  TINYINT UNSIGNED NOT NULL,
  n             INT UNSIGNED NOT NULL,      -- days scored
  mae           DOUBLE NULL,                -- GBP/MWh, the forecast's money
  bias          DOUBLE NULL,                -- forecast - actual
  coverage      DOUBLE NULL,                -- share inside the 10-90% band
  mae_naive     DOUBLE NULL,                -- no-change forecast on the same days
  PRIMARY KEY (run_id, scenario, bucket)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- the hourly long-term model (forecast/hourly.py): battery capacity and the share of half-hours with surplus
-- low-carbon power, by month
ALTER TABLE forecast_driver ADD COLUMN IF NOT EXISTS storage_gw    DOUBLE NULL;
ALTER TABLE forecast_driver ADD COLUMN IF NOT EXISTS surplus_share DOUBLE NULL;
-- forecast_skill.model now also holds 'long_monthly' / 'long_hourly' (the long-term model not in use)
ALTER TABLE forecast_skill MODIFY COLUMN model VARCHAR(16) NOT NULL;

INSERT IGNORE INTO schema_migrations (version) VALUES ('009_forecast_ledger');
