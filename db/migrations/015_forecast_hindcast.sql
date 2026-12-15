-- =====================================================================
-- Migration 015: past predictions (forecast/hindcast.py). What the model
-- would have forecast for each recent date with only the data known then,
-- from its out-of-sample tests, beside the actual price. Last 5 years.
-- =====================================================================

CREATE TABLE IF NOT EXISTS forecast_hindcast (
  run_id       INT UNSIGNED NOT NULL,
  model        VARCHAR(8)   NOT NULL,       -- short (days ahead) or long (months ahead)
  h            SMALLINT UNSIGNED NOT NULL,  -- days ahead (short) or months ahead (long)
  target_date  DATE         NOT NULL,       -- the day (short) or the month's first day (long)
  p10          DOUBLE NULL,
  p50          DOUBLE NULL,
  p90          DOUBLE NULL,
  actual       DOUBLE NULL,
  naive        DOUBLE NULL,                 -- the no-change forecast: the price known at the time
  money        VARCHAR(8)   NOT NULL,       -- nominal (on the day) or real (GBP of the run's as-of year)
  PRIMARY KEY (run_id, model, h, target_date),
  CONSTRAINT fk_fh_run FOREIGN KEY (run_id) REFERENCES analysis_run(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

INSERT IGNORE INTO schema_migrations (version) VALUES ('015_forecast_hindcast');
