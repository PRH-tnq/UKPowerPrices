-- =====================================================================
-- Migration 004: indexes for the Projects and Capacity pages at full data
-- volume (~250k projects, ~450k milestones).
-- =====================================================================

ALTER TABLE project
  ADD KEY idx_proj_country_tech (country_iso3, technology, status),
  ADD KEY idx_proj_tech_status (technology, status),
  ADD KEY idx_proj_region_tech (region_code, technology, status);

ALTER TABLE project_milestone
  ADD KEY idx_ms_cover (milestone, is_estimate, project_id, event_date);

INSERT IGNORE INTO schema_migrations (version) VALUES ('004_project_indexes');
