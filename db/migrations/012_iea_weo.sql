-- =====================================================================
-- Migration 012: IEA World Energy Outlook, Annex A free dataset (World):
-- history and three scenarios to 2050, a few hundred rows replaced on each
-- new edition (fetchers/iea_weo.py). Projections, so a table, not series.
-- =====================================================================

CREATE TABLE IF NOT EXISTS iea_weo (
  scenario  VARCHAR(8)   NOT NULL,          -- CPS, STEPS, NZE (each carries the history too)
  item      VARCHAR(40)  NOT NULL,          -- e.g. TES.GAS, GEN.RENEW, CAP.BATTERY
  year      SMALLINT     NOT NULL,
  edition   SMALLINT     NOT NULL,          -- WEO edition year
  name      VARCHAR(120) NOT NULL,
  unit      VARCHAR(32)  NOT NULL,
  value     DOUBLE       NOT NULL,
  PRIMARY KEY (scenario, item, year)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

INSERT IGNORE INTO schema_migrations (version) VALUES ('012_iea_weo');
