-- =====================================================================
-- UK Power Prices — Migration 001: core reference + time-series store
-- Target: MariaDB 10.6+ / 11.4 (Krystal), MySQL 8.0+
-- Run migrations in order BEFORE deploying PHP that reads new columns.
-- =====================================================================

CREATE TABLE IF NOT EXISTS schema_migrations (
  version     VARCHAR(32)  NOT NULL PRIMARY KEY,
  applied_at  DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- Where every number came from. Licence + attribution travel with the data.
CREATE TABLE IF NOT EXISTS source (
  id           SMALLINT UNSIGNED NOT NULL PRIMARY KEY,
  code         VARCHAR(48)  NOT NULL UNIQUE,          -- e.g. ELEXON_MID, GEM_GSPT, REPD
  name         VARCHAR(200) NOT NULL,
  publisher    VARCHAR(200) NULL,
  url          VARCHAR(500) NULL,
  licence      VARCHAR(120) NULL,                     -- e.g. CC BY 4.0, OGL v3, BMRS Data Licence
  attribution  VARCHAR(500) NULL,                     -- text the site must display
  access_kind  ENUM('api','file','manual','paid','derived') NOT NULL DEFAULT 'api',
  notes        TEXT NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- Geography hierarchy: global > continent > subregion > country.
CREATE TABLE IF NOT EXISTS region (
  code        VARCHAR(48)  NOT NULL PRIMARY KEY,      -- GLOBAL, EUROPE, EUROPE:NORTHERN, GBR ...
  name        VARCHAR(120) NOT NULL,
  level       ENUM('global','continent','subregion','country','zone') NOT NULL,
  parent_code VARCHAR(48)  NULL,
  iso2        CHAR(2)      NULL,
  KEY idx_region_parent (parent_code),
  KEY idx_region_level (level)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- Every analysable quantity is a series. IDs are deterministic (sha1 of code,
-- 31-bit) so the local pipeline and the hosted DB agree without lookups.
CREATE TABLE IF NOT EXISTS series (
  id            INT UNSIGNED NOT NULL PRIMARY KEY,
  code          VARCHAR(120) NOT NULL UNIQUE,         -- e.g. UK.POWER.MID.BASE, CAP.OPER.SOLAR.GBR
  name          VARCHAR(255) NOT NULL,
  category      VARCHAR(40)  NOT NULL,                -- power_price, oil_price, gas_price, carbon, fx,
                                                      -- weather, demand, generation, capacity, reserves,
                                                      -- production, retail_price, derived
  unit          VARCHAR(40)  NOT NULL,                -- GBP/MWh, USD/bbl, MW, bn bbl ...
  native_freq   ENUM('HH','D','W','M','Q','A','EVENT') NOT NULL DEFAULT 'D',
  region_code   VARCHAR(48)  NULL,
  source_id     SMALLINT UNSIGNED NULL,
  agg_method    ENUM('mean','sum','last','max','min') NOT NULL DEFAULT 'mean',
  fill_method   ENUM('none','ffill','ffill_limited') NOT NULL DEFAULT 'none',
                -- ffill: step series stored sparsely (capacity, reserves, retail cap)
                -- ffill_limited: markets closed at weekends/holidays (fill up to 5 days)
  is_target     TINYINT(1)   NOT NULL DEFAULT 0,      -- 1 = a UK power price we try to explain
  is_active     TINYINT(1)   NOT NULL DEFAULT 1,
  tags          VARCHAR(255) NULL,                    -- comma list: tech:solar,metric:operating ...
  description   TEXT NULL,
  first_date    DATE NULL,
  last_date     DATE NULL,
  n_obs         INT UNSIGNED NULL,
  updated_at    DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  KEY idx_series_cat (category),
  KEY idx_series_region (region_code),
  CONSTRAINT fk_series_source FOREIGN KEY (source_id) REFERENCES source(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- The analytic heart: one value per series per day.
-- Step series (fill_method=ffill) store only change-points; the API expands them.
CREATE TABLE IF NOT EXISTS observation_daily (
  series_id   INT UNSIGNED NOT NULL,
  obs_date    DATE         NOT NULL,
  value       DOUBLE       NOT NULL,
  flag        TINYINT UNSIGNED NOT NULL DEFAULT 0,  -- bit0 estimated, bit1 interpolated, bit2 provisional
  PRIMARY KEY (series_id, obs_date),
  KEY idx_obs_date (obs_date)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- Optional on the host (large): GB half-hourly settlement-period data.
-- The pipeline keeps the full set locally; sync it only if hosting quota allows.
CREATE TABLE IF NOT EXISTS observation_hh (
  series_id          INT UNSIGNED NOT NULL,
  settlement_date    DATE         NOT NULL,
  settlement_period  TINYINT UNSIGNED NOT NULL,      -- 1..50 (clock-change days 46/50)
  start_time_utc     DATETIME     NOT NULL,
  value              DOUBLE       NOT NULL,
  PRIMARY KEY (series_id, settlement_date, settlement_period),
  KEY idx_hh_time (start_time_utc)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- Pipeline/job audit trail, synced up so the site can show data freshness.
CREATE TABLE IF NOT EXISTS ingest_log (
  id           BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
  run_uid      CHAR(36)     NOT NULL,
  job          VARCHAR(80)  NOT NULL,
  source_id    SMALLINT UNSIGNED NULL,
  started_at   DATETIME     NOT NULL,
  finished_at  DATETIME     NULL,
  status       ENUM('ok','warn','error','running') NOT NULL DEFAULT 'running',
  rows_written INT UNSIGNED NOT NULL DEFAULT 0,
  message      TEXT NULL,
  UNIQUE KEY uq_ingest_run_job (run_uid, job),
  KEY idx_ingest_job (job, started_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS app_setting (
  k           VARCHAR(80)  NOT NULL PRIMARY KEY,
  v           TEXT NULL,
  updated_at  DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

INSERT IGNORE INTO schema_migrations (version) VALUES ('001_core');
