-- =====================================================================
-- Migration 006: price forecasts and labelled news.
-- A forecast run is an analysis_run row with kind = 'forecast'.
-- forecast_point and forecast_skill were placeholders in 003 and never
-- filled, so they are replaced with the shapes the forecaster writes.
-- =====================================================================

DROP TABLE IF EXISTS forecast_point;
DROP TABLE IF EXISTS forecast_skill;

CREATE TABLE IF NOT EXISTS forecast_point (
  run_id        INT UNSIGNED NOT NULL,
  scenario      VARCHAR(16)  NOT NULL,     -- central, low_gas, high_gas, slow_build, fast_build
  target_date   DATE         NOT NULL,
  horizon_days  SMALLINT UNSIGNED NOT NULL,
  p10           DOUBLE NULL,
  p50           DOUBLE NULL,
  p90           DOUBLE NULL,
  w_short       DOUBLE NULL,               -- weight of the short-term model (1 = short-term only)
  PRIMARY KEY (run_id, scenario, target_date),
  CONSTRAINT fk_fp_run FOREIGN KEY (run_id) REFERENCES analysis_run(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS forecast_skill (
  run_id        INT UNSIGNED NOT NULL,
  model         VARCHAR(8)   NOT NULL,     -- short, long
  horizon_days  SMALLINT UNSIGNED NOT NULL,
  n             INT UNSIGNED NULL,
  mae           DOUBLE NULL,
  mae_naive     DOUBLE NULL,
  skill         DOUBLE NULL,               -- 1 - mae / mae_naive, out of sample
  coverage80    DOUBLE NULL,               -- share of actuals inside the 10-90% band
  PRIMARY KEY (run_id, model, horizon_days),
  CONSTRAINT fk_fs_run FOREIGN KEY (run_id) REFERENCES analysis_run(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS forecast_driver (
  run_id        INT UNSIGNED NOT NULL,
  scenario      VARCHAR(16)  NOT NULL,
  month         DATE         NOT NULL,
  price_p10     DOUBLE NULL,
  price_p50     DOUBLE NULL,
  price_p90     DOUBLE NULL,
  gas_p10       DOUBLE NULL,
  gas_p50       DOUBLE NULL,
  gas_p90       DOUBLE NULL,
  lowcarbon     DOUBLE NULL,               -- projected share of generation from wind, solar, nuclear
  wind_gw       DOUBLE NULL,
  solar_gw      DOUBLE NULL,
  nuclear_gw    DOUBLE NULL,
  PRIMARY KEY (run_id, scenario, month),
  CONSTRAINT fk_fd_run FOREIGN KEY (run_id) REFERENCES analysis_run(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS news_item (
  uid           CHAR(40)     NOT NULL PRIMARY KEY,
  pub_date      DATE         NOT NULL,
  title         VARCHAR(500) NOT NULL,
  source        VARCHAR(120) NULL,
  url           VARCHAR(1000) NULL,
  category      VARCHAR(40)  NULL,
  direction     TINYINT      NULL,         -- -1 lowers, 0 neutral, 1 raises GB power prices
  magnitude     TINYINT      NULL,
  confidence    TINYINT      NULL,
  relevance     TINYINT      NULL,         -- 0 none ... 3 direct
  horizon       VARCHAR(10)  NULL,
  reasoning     VARCHAR(400) NULL,
  KEY idx_news_date (pub_date),
  KEY idx_news_cat (category, pub_date)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

INSERT IGNORE INTO schema_migrations (version) VALUES ('006_forecast_news');
