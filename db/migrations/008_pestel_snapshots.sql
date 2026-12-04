-- =====================================================================
-- Migration 008: live PESTEL analysis (`ukpp pestel`), its effect on the
-- forecast, and saved snapshots of the whole model output.
-- =====================================================================

ALTER TABLE forecast_driver ADD COLUMN IF NOT EXISTS pestel_adj  DOUBLE NULL;   -- GBP/MWh added to the long-term model
ALTER TABLE forecast_driver ADD COLUMN IF NOT EXISTS pestel_up   DOUBLE NULL;   -- extra band above (quadrature)
ALTER TABLE forecast_driver ADD COLUMN IF NOT EXISTS pestel_down DOUBLE NULL;

CREATE TABLE IF NOT EXISTS pestel_run (
  id            INT UNSIGNED NOT NULL,
  run_uid       CHAR(36)     NOT NULL,
  created_at    DATETIME     NOT NULL,
  as_of         DATE         NOT NULL,
  method        VARCHAR(48)  NULL,         -- scoring model, or 'rules' without an API key
  n_selected    SMALLINT UNSIGNED NULL,
  n_articles    INT UNSIGNED NULL,
  summary       VARCHAR(1000) NULL,
  meta_json     MEDIUMTEXT   NULL,
  PRIMARY KEY (id),
  UNIQUE KEY uq_pestel_run_uid (run_uid)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS pestel_item (
  run_id        INT UNSIGNED NOT NULL,
  item_key      VARCHAR(72)  NOT NULL,
  category      VARCHAR(16)  NOT NULL,
  name          VARCHAR(160) NOT NULL,
  kind          VARCHAR(8)   NOT NULL,     -- level, risk, bill
  origin        VARCHAR(24)  NULL,         -- workbook, review 2026-12, news
  covers        VARCHAR(120) NULL,         -- what UKPP's own model already covers
  selected      TINYINT      NOT NULL DEFAULT 0,
  rank_no       SMALLINT UNSIGNED NULL,
  weight        DOUBLE NULL,               -- % within its category
  credibility   DOUBLE NULL,
  loudness      DOUBLE NULL,
  n_articles    INT UNSIGNED NULL,
  net_effect    DOUBLE NULL,               -- -1 all down ... +1 all up
  share         DOUBLE NULL,               -- the category's share of the news
  n_items       TINYINT UNSIGNED NULL,     -- items the category gets
  confidence    TINYINT NULL,
  scored_by     VARCHAR(48) NULL,
  rationale     VARCHAR(600) NULL,
  top_news      MEDIUMTEXT NULL,           -- JSON: up to 5 headlines
  PRIMARY KEY (run_id, item_key),
  CONSTRAINT fk_pi_run FOREIGN KEY (run_id) REFERENCES pestel_run(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS pestel_score (
  run_id        INT UNSIGNED NOT NULL,
  item_key      VARCHAR(72)  NOT NULL,
  year          SMALLINT UNSIGNED NOT NULL,
  lower         DOUBLE NULL,               -- GBP/MWh change from UKPP's model, real money of the run's year
  likely        DOUBLE NULL,
  upper         DOUBLE NULL,
  PRIMARY KEY (run_id, item_key, year),
  CONSTRAINT fk_ps_run FOREIGN KEY (run_id) REFERENCES pestel_run(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS pestel_cat_year (
  run_id        INT UNSIGNED NOT NULL,
  category      VARCHAR(16)  NOT NULL,
  year          SMALLINT UNSIGNED NOT NULL,
  lower         DOUBLE NULL,               -- credibility-weighted sums of the selected factors
  likely        DOUBLE NULL,
  upper         DOUBLE NULL,
  n_items       TINYINT UNSIGNED NULL,
  share         DOUBLE NULL,
  PRIMARY KEY (run_id, category, year),
  CONSTRAINT fk_pc_run FOREIGN KEY (run_id) REFERENCES pestel_run(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS pestel_total (
  run_id        INT UNSIGNED NOT NULL,
  year          SMALLINT UNSIGNED NOT NULL,
  adj           DOUBLE NULL,               -- added to UKPP's long-term model
  band_up       DOUBLE NULL,
  band_down     DOUBLE NULL,
  PRIMARY KEY (run_id, year),
  CONSTRAINT fk_pt_run FOREIGN KEY (run_id) REFERENCES pestel_run(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- Saved snapshots: the whole model output as it stood, written by the portal's "Save snapshot" button.
CREATE TABLE IF NOT EXISTS snapshot (
  id            INT UNSIGNED NOT NULL AUTO_INCREMENT,
  label         VARCHAR(120) NOT NULL,
  note          VARCHAR(1000) NULL,
  created_at    DATETIME     NOT NULL,
  as_of         DATE         NULL,         -- last price date of the forecast it holds
  forecast_run  INT UNSIGNED NULL,
  pestel_run    INT UNSIGNED NULL,
  bytes         INT UNSIGNED NULL,
  summary_json  MEDIUMTEXT   NULL,         -- headline figures for the list
  PRIMARY KEY (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS snapshot_part (
  snapshot_id   INT UNSIGNED NOT NULL,
  part          VARCHAR(32)  NOT NULL,     -- forecast, outlook, pestel, cpi
  body          LONGBLOB     NOT NULL,     -- gzip of JSON
  PRIMARY KEY (snapshot_id, part),
  CONSTRAINT fk_sp_snap FOREIGN KEY (snapshot_id) REFERENCES snapshot(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

INSERT IGNORE INTO schema_migrations (version) VALUES ('008_pestel_snapshots');
