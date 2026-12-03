-- =====================================================================
-- Migration 005: Granger results with frequency, robust test and
-- out-of-sample check. best_lag is now the lag order chosen by BIC
-- (days for freq D, months for freq M).
-- =====================================================================

ALTER TABLE granger_result
  ADD COLUMN IF NOT EXISTS freq       CHAR(1)      NULL,   -- D daily, M monthly
  ADD COLUMN IF NOT EXISTS n_obs      INT UNSIGNED NULL,
  ADD COLUMN IF NOT EXISTS coef_sum   DOUBLE       NULL,   -- sum of the feature's lag coefficients (sign = direction)
  ADD COLUMN IF NOT EXISTS stationary TINYINT      NULL,   -- 1 if both inputs pass an ADF test
  ADD COLUMN IF NOT EXISTS oos_n      INT UNSIGNED NULL,   -- out-of-sample forecasts made
  ADD COLUMN IF NOT EXISTS oos_r2     DOUBLE       NULL,   -- share of squared forecast error removed
  ADD COLUMN IF NOT EXISTS oos_p      DOUBLE       NULL,   -- Clark-West one-sided p-value
  ADD COLUMN IF NOT EXISTS verdict    VARCHAR(16)  NULL;   -- predictive / in-sample only / none / non-stationary

INSERT IGNORE INTO schema_migrations (version) VALUES ('005_granger_oos');
