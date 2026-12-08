-- =====================================================================
-- Migration 014: outside forecasters' past editions scored against
-- outturn prices, beside UKPP's model on the same date
-- (pipeline/ukpp/outlook/accuracy.py), for the Forecast page's
-- "How accurate has it been?" chart.
-- =====================================================================

CREATE TABLE IF NOT EXISTS outlook_accuracy (
  provider      VARCHAR(80)  NOT NULL,
  vintage       DATE         NOT NULL,       -- the edition's date
  period_start  DATE         NOT NULL,
  granularity   CHAR(1)      NOT NULL,       -- M, Q, S or A
  months_ahead  SMALLINT     NULL,           -- from the edition to the end of the period
  forecast      DOUBLE       NULL,           -- the provider's central forecast, real GBP of ref_year
  ukpp          DOUBLE       NULL,           -- UKPP's model forecasting on the same date
  actual        DOUBLE       NULL,
  ref_year      SMALLINT     NOT NULL,
  PRIMARY KEY (provider, vintage, period_start, granularity)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

INSERT IGNORE INTO schema_migrations (version) VALUES ('014_outlook_accuracy');
