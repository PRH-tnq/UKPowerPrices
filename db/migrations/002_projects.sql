-- =====================================================================
-- Migration 002: energy projects (renewables, oil & gas, storage, power)
-- Designed so free trackers load now and a paid feed (Rystad, WoodMac,
-- GlobalData...) can be added later as another source without schema change.
-- =====================================================================

-- One row per project or phase. id = deterministic 63-bit hash of uid.
CREATE TABLE IF NOT EXISTS project (
  id                BIGINT UNSIGNED NOT NULL PRIMARY KEY,
  uid               VARCHAR(120) NOT NULL UNIQUE,      -- <SOURCE>:<source record id>, e.g. REPD:1234
  parent_uid        VARCHAR(120) NULL,                 -- phases roll up to a parent project
  name              VARCHAR(255) NOT NULL,
  phase_name        VARCHAR(255) NULL,
  sector            ENUM('renewable','oil_gas','storage','thermal_power','nuclear','other') NOT NULL,
  technology        VARCHAR(40)  NOT NULL,             -- canonical, see docs/DATA_MODEL.md
  sub_technology    VARCHAR(120) NULL,                 -- as published (e.g. "Assumed Onshore", "LFP")
  status            ENUM('announced','pre_permit','permitted','fid','construction','operating',
                         'shelved','cancelled','mothballed','retired','unknown') NOT NULL DEFAULT 'unknown',
  status_raw        VARCHAR(120) NULL,
  country_iso3      CHAR(3)      NULL,
  region_code       VARCHAR(48)  NULL,                 -- continent code
  subregion_code    VARCHAR(48)  NULL,
  admin_area        VARCHAR(160) NULL,                 -- state / province / county
  location_text     VARCHAR(255) NULL,
  latitude          DECIMAL(9,6) NULL,
  longitude         DECIMAL(9,6) NULL,
  onshore_offshore  ENUM('onshore','offshore','unknown') NOT NULL DEFAULT 'unknown',
  -- Capacity as published + normalised power/energy figures
  capacity_value    DOUBLE NULL,
  capacity_unit     VARCHAR(24) NULL,                  -- MW, MWh, mtpa, kbpd, mmcfd, bcm/y
  capacity_mw       DOUBLE NULL,                       -- electrical MW where applicable
  storage_mwh       DOUBLE NULL,
  duration_h        DOUBLE NULL,
  -- Upstream characteristics
  fuel              VARCHAR(40) NULL,                  -- oil, gas, oil_and_gas, condensate ...
  discovery_year    SMALLINT NULL,
  reserves_oil_mmbbl DOUBLE NULL,
  reserves_gas_bcm   DOUBLE NULL,
  production_oil_kbpd DOUBLE NULL,
  production_gas_mmcfd DOUBLE NULL,
  -- Commercial characteristics
  operator          VARCHAR(255) NULL,
  owners            TEXT NULL,                         -- "Owner A (51%), Owner B (49%)"
  developer         VARCHAR(255) NULL,
  epc_contractor    VARCHAR(255) NULL,
  offtaker          VARCHAR(255) NULL,
  revenue_model     VARCHAR(60) NULL,                  -- CfD, RO, FiT, PPA, merchant, regulated ...
  support_scheme    VARCHAR(120) NULL,
  cfd_round         VARCHAR(40) NULL,
  strike_price      DOUBLE NULL,
  strike_price_unit VARCHAR(24) NULL,
  capex_value       DOUBLE NULL,
  capex_currency    CHAR(3) NULL,
  capex_year        SMALLINT NULL,
  -- Provenance
  primary_source_id SMALLINT UNSIGNED NOT NULL,
  source_record_id  VARCHAR(120) NULL,
  source_release    VARCHAR(40) NULL,                  -- e.g. "2026-07" tracker edition
  source_url        VARCHAR(500) NULL,
  confidence        TINYINT UNSIGNED NOT NULL DEFAULT 2, -- 1 low .. 3 high
  updated_at        DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  KEY idx_proj_sector_tech (sector, technology),
  KEY idx_proj_country (country_iso3),
  KEY idx_proj_region (region_code, subregion_code),
  KEY idx_proj_status (status),
  KEY idx_proj_parent (parent_uid),
  FULLTEXT KEY ft_proj_name (name, phase_name, operator, owners),
  CONSTRAINT fk_proj_source FOREIGN KEY (primary_source_id) REFERENCES source(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- Lifecycle dates. Several sources may report the same milestone; keep all,
-- with precision, and let v_project_dates choose the best.
CREATE TABLE IF NOT EXISTS project_milestone (
  project_id     BIGINT UNSIGNED NOT NULL,
  milestone      ENUM('first_mention','announced','discovery','planning_submitted','planning_refused',
                      'planning_approved','planning_expired','appeal_lodged','appeal_granted',
                      'support_awarded','fid','construction_start','construction_end',
                      'first_power','commissioned','production_start','cancelled','decommissioned') NOT NULL,
  source_id      SMALLINT UNSIGNED NOT NULL,
  event_date     DATE NOT NULL,                        -- for year precision: YYYY-07-01 (mid-year)
  date_precision ENUM('day','month','quarter','year') NOT NULL DEFAULT 'day',
  is_estimate    TINYINT(1) NOT NULL DEFAULT 0,        -- 1 = planned/expected rather than actual
  note           VARCHAR(255) NULL,
  PRIMARY KEY (project_id, milestone, source_id),
  KEY idx_ms_date (milestone, event_date),
  CONSTRAINT fk_ms_project FOREIGN KEY (project_id) REFERENCES project(id) ON DELETE CASCADE,
  CONSTRAINT fk_ms_source  FOREIGN KEY (source_id)  REFERENCES source(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- Long-tail characteristics (turbine model, hub height, module type, PPA term,
-- water depth, API gravity ...). Nothing a source publishes is thrown away.
CREATE TABLE IF NOT EXISTS project_attribute (
  project_id   BIGINT UNSIGNED NOT NULL,
  attr_key     VARCHAR(80)  NOT NULL,
  source_id    SMALLINT UNSIGNED NOT NULL,
  value_text   VARCHAR(1000) NULL,
  value_num    DOUBLE NULL,
  unit         VARCHAR(24) NULL,
  PRIMARY KEY (project_id, attr_key, source_id),
  KEY idx_attr_key (attr_key),
  CONSTRAINT fk_attr_project FOREIGN KEY (project_id) REFERENCES project(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- Cross-source identity: the same wind farm in REPD, GEM and a paid feed.
CREATE TABLE IF NOT EXISTS project_link (
  project_id        BIGINT UNSIGNED NOT NULL,
  linked_uid        VARCHAR(120) NOT NULL,
  method            ENUM('exact_id','name_geo','manual') NOT NULL,
  score             DECIMAL(4,3) NULL,
  PRIMARY KEY (project_id, linked_uid),
  KEY idx_link_uid (linked_uid)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- Best available date per project+milestone: actual over estimate, finer
-- precision over coarser, then earliest.
CREATE OR REPLACE VIEW v_project_dates AS
SELECT project_id, milestone, event_date, date_precision, is_estimate, source_id
FROM (
  SELECT m.*,
         ROW_NUMBER() OVER (PARTITION BY m.project_id, m.milestone
                            ORDER BY m.is_estimate ASC,
                                     FIELD(m.date_precision,'day','month','quarter','year') ASC,
                                     m.event_date ASC) AS rn
  FROM project_milestone m
) ranked
WHERE rn = 1;

INSERT IGNORE INTO schema_migrations (version) VALUES ('002_projects');
