-- =====================================================================
-- Migration 007: outlook - other organisations' forecasts, the PESTEL
-- factor model and the averaged synthesis (written by `ukpp outlook`).
-- Third-party values are licensed to the owner: shown only in the
-- signed-in portal, never published.
-- =====================================================================

CREATE TABLE IF NOT EXISTS outlook_model (
  code          VARCHAR(48)  NOT NULL,     -- UKPP, UKPP_PESTEL, PESTEL, ACTUAL, A_202507 (provider initials + edition)
  name          VARCHAR(160) NOT NULL,
  kind          VARCHAR(16)  NOT NULL,     -- own, own_overlay, pestel, consultant, market, actual
  provider      VARCHAR(64)  NULL,
  vintage       DATE         NULL,         -- edition / as-at date
  basis         VARCHAR(16)  NULL,         -- price basis of the raw values: nominal, real:2024, real:FY2024
  in_synthesis  TINYINT      NOT NULL DEFAULT 0,
  latest        TINYINT      NOT NULL DEFAULT 1,   -- latest edition of its provider
  stale         TINYINT      NOT NULL DEFAULT 0,   -- older than outlook.stale_months
  source_file   VARCHAR(255) NULL,
  notes         VARCHAR(600) NULL,
  PRIMARY KEY (code)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS outlook_value (
  model_code    VARCHAR(48)  NOT NULL,
  scenario      VARCHAR(16)  NOT NULL,     -- central, low, high, forward
  period_start  DATE         NOT NULL,
  granularity   CHAR(1)      NOT NULL,     -- A annual, S season, Q quarter, M month
  value_raw     DOUBLE NULL,               -- as published, in `basis`
  value_real    DOUBLE NULL,               -- real GBP of outlook_meta.ref_year
  PRIMARY KEY (model_code, scenario, period_start, granularity),
  KEY ix_ov_period (period_start)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS outlook_synthesis (
  year            SMALLINT UNSIGNED NOT NULL,
  synthesis       DOUBLE NULL,             -- average of the included models' centrals
  low             DOUBLE NULL,             -- lowest included central
  high            DOUBLE NULL,             -- highest included central
  n_models        TINYINT UNSIGNED NULL,
  ukpp            DOUBLE NULL,
  median_others   DOUBLE NULL,
  deviation       DOUBLE NULL,             -- ukpp / median_others - 1
  diverges        TINYINT NOT NULL DEFAULT 0,
  actual_to_date  DOUBLE NULL,
  PRIMARY KEY (year)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS outlook_meta (
  k             VARCHAR(32)  NOT NULL,
  v             MEDIUMTEXT   NULL,         -- JSON
  PRIMARY KEY (k)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS pestel_factor (
  category      VARCHAR(16)  NOT NULL,
  factor_no     TINYINT UNSIGNED NOT NULL,
  year          SMALLINT UNSIGNED NOT NULL,
  factor        VARCHAR(200) NOT NULL,
  trend         VARCHAR(16)  NULL,
  lower         DOUBLE NULL,               -- GBP/MWh, real 2025
  likely        DOUBLE NULL,
  upper         DOUBLE NULL,
  weight        DOUBLE NULL,               -- relative importance within the category, %
  captured_by   VARCHAR(160) NULL,         -- set when UKPP's own model already covers this factor
  PRIMARY KEY (category, factor_no, year)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS pestel_effect (
  year          SMALLINT UNSIGNED NOT NULL,
  category      VARCHAR(16)  NOT NULL,
  effect        DOUBLE NULL,               -- overlay contribution, GBP/MWh in outlook ref-year money
  share         DOUBLE NULL,               -- the category's attribution share that year
  PRIMARY KEY (year, category)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

INSERT IGNORE INTO schema_migrations (version) VALUES ('007_outlook');
