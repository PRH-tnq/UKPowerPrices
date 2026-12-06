-- =====================================================================
-- Migration 013: published forecasts 1, 7 and 30 days ahead beside the
-- actual price (forecast/ledger.py hits), for the Forecast page's chart
-- of forecasts against outcomes and its drift check.
-- =====================================================================

CREATE TABLE IF NOT EXISTS forecast_hit (
  run_id       INT UNSIGNED NOT NULL,
  as_of        DATE         NOT NULL,       -- last price the forecast knew
  h            SMALLINT UNSIGNED NOT NULL,  -- days ahead
  target_date  DATE         NOT NULL,
  p10          DOUBLE NULL,
  p50          DOUBLE NULL,
  p90          DOUBLE NULL,
  actual       DOUBLE NULL,                 -- in the forecast's money (real GBP of its as-of year)
  naive        DOUBLE NULL,                 -- the no-change forecast (last price known)
  PRIMARY KEY (run_id, h),
  KEY ix_hit_target (h, target_date)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

INSERT IGNORE INTO schema_migrations (version) VALUES ('013_forecast_hit');
