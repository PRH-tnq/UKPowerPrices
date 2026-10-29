-- =====================================================================
-- Migration 003: analysis results (correlations, causality, forecasts)
-- =====================================================================

CREATE TABLE IF NOT EXISTS analysis_run (
  id           INT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
  run_uid      CHAR(36)     NOT NULL UNIQUE,
  kind         VARCHAR(40)  NOT NULL,                  -- correlation_scan, granger, forecast ...
  target_series_id INT UNSIGNED NULL,
  params_json  TEXT NULL,
  started_at   DATETIME NOT NULL,
  finished_at  DATETIME NULL,
  status       ENUM('running','ok','error') NOT NULL DEFAULT 'running',
  summary      TEXT NULL,
  KEY idx_run_kind (kind, started_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- One row per (feature, transform, lag, window). lag_days > 0 means the
-- feature is measured lag_days BEFORE the target — i.e. potentially predictive.
CREATE TABLE IF NOT EXISTS correlation_result (
  run_id            INT UNSIGNED NOT NULL,
  target_series_id  INT UNSIGNED NOT NULL,
  feature_series_id INT UNSIGNED NOT NULL,
  transform         VARCHAR(16) NOT NULL,              -- level, diff, logret, pct
  lag_days          SMALLINT NOT NULL,
  window_code       VARCHAR(24) NOT NULL,              -- full, 2001-2010, 2021-2023 ...
  n_obs             INT UNSIGNED NOT NULL,
  n_eff             DOUBLE NULL,                       -- autocorrelation-adjusted sample size
  pearson_r         DOUBLE NULL,
  spearman_r        DOUBLE NULL,
  p_value           DOUBLE NULL,                       -- uses n_eff
  q_value           DOUBLE NULL,                       -- Benjamini-Hochberg FDR across the run
  PRIMARY KEY (run_id, feature_series_id, transform, lag_days, window_code),
  KEY idx_corr_rank (run_id, window_code, transform, q_value),
  CONSTRAINT fk_corr_run FOREIGN KEY (run_id) REFERENCES analysis_run(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- Time-varying relationship for the strongest features (sampled monthly).
CREATE TABLE IF NOT EXISTS correlation_rolling (
  run_id            INT UNSIGNED NOT NULL,
  feature_series_id INT UNSIGNED NOT NULL,
  transform         VARCHAR(16) NOT NULL,
  lag_days          SMALLINT NOT NULL,
  window_days       SMALLINT NOT NULL,
  obs_date          DATE NOT NULL,
  pearson_r         DOUBLE NULL,
  PRIMARY KEY (run_id, feature_series_id, transform, lag_days, obs_date),
  CONSTRAINT fk_roll_run FOREIGN KEY (run_id) REFERENCES analysis_run(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- Granger causality on differenced data: does the feature's past improve
-- prediction of the target beyond the target's own past?
CREATE TABLE IF NOT EXISTS granger_result (
  run_id            INT UNSIGNED NOT NULL,
  feature_series_id INT UNSIGNED NOT NULL,
  max_lag           SMALLINT NOT NULL,
  best_lag          SMALLINT NULL,
  f_stat            DOUBLE NULL,
  p_value           DOUBLE NULL,
  q_value           DOUBLE NULL,
  PRIMARY KEY (run_id, feature_series_id),
  CONSTRAINT fk_gr_run FOREIGN KEY (run_id) REFERENCES analysis_run(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- Forecasting (Stage 2 fills these; schema fixed now so the site can plan for it).
CREATE TABLE IF NOT EXISTS forecast_point (
  run_id          INT UNSIGNED NOT NULL,
  model_code      VARCHAR(60) NOT NULL,
  target_series_id INT UNSIGNED NOT NULL,
  issue_date      DATE NOT NULL,                       -- information cut-off
  target_date     DATE NOT NULL,
  horizon_days    SMALLINT NOT NULL,
  yhat            DOUBLE NOT NULL,
  y_lo            DOUBLE NULL,
  y_hi            DOUBLE NULL,
  y_actual        DOUBLE NULL,                         -- back-filled when known
  PRIMARY KEY (run_id, model_code, issue_date, target_date),
  KEY idx_fc_target (target_series_id, target_date),
  CONSTRAINT fk_fc_run FOREIGN KEY (run_id) REFERENCES analysis_run(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS forecast_skill (
  run_id        INT UNSIGNED NOT NULL,
  model_code    VARCHAR(60) NOT NULL,
  horizon_days  SMALLINT NOT NULL,
  n             INT UNSIGNED NOT NULL,
  mae           DOUBLE NULL,
  rmse          DOUBLE NULL,
  mape          DOUBLE NULL,
  directional_acc DOUBLE NULL,
  skill_vs_naive DOUBLE NULL,                          -- 1 - MAE/MAE_naive
  PRIMARY KEY (run_id, model_code, horizon_days),
  CONSTRAINT fk_fs_run FOREIGN KEY (run_id) REFERENCES analysis_run(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

INSERT IGNORE INTO schema_migrations (version) VALUES ('003_analytics');
