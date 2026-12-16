CREATE TABLE IF NOT EXISTS `{ds}.client_list` (
  jobiqo_org_id   INT64     NOT NULL,
  jobiqo_org_name STRING    NOT NULL,
  name_key        STRING    NOT NULL,
  job_boards      STRING,
  output_feed     STRING,
  status          STRING    NOT NULL,
  created_at      TIMESTAMP NOT NULL,
  created_by      STRING    NOT NULL,
  updated_at      TIMESTAMP NOT NULL,
  updated_by      STRING    NOT NULL,
  status_since    TIMESTAMP
);
-- Added 10 Dec 2026 to tables made before then; NULL until the status is first set (read as created_at).
ALTER TABLE `{ds}.client_list` ADD COLUMN IF NOT EXISTS status_since TIMESTAMP;

CREATE TABLE IF NOT EXISTS `{ds}.client_mapping` (
  mapping_id      STRING    NOT NULL,
  client_id       STRING,
  client_key      STRING,
  client_org_name STRING    NOT NULL,
  name_key        STRING    NOT NULL,
  capture_method  STRING,
  jobiqo_org_id   INT64,
  status          STRING    NOT NULL,
  created_at      TIMESTAMP NOT NULL,
  created_by      STRING    NOT NULL,
  updated_at      TIMESTAMP NOT NULL,
  updated_by      STRING    NOT NULL
);

CREATE TABLE IF NOT EXISTS `{ds}.client_details` (
  jobiqo_org_id   INT64     NOT NULL,
  government_code STRING,
  client_type     STRING,
  council_tier    STRING,
  ats_platform    STRING,
  careers_url     STRING,
  tier            STRING,   -- paid or organic (config.TIERS)
  paid_basis      STRING,   -- organisation or advert (config.PAID_BASES)
  paid_from       DATE,
  paid_until      DATE,
  hq_street       STRING,
  hq_city         STRING,
  hq_county       STRING,
  hq_postcode     STRING,
  hq_region       STRING,
  hq_country      STRING,
  hq_website      STRING,
  updated_at      TIMESTAMP NOT NULL,
  updated_by      STRING    NOT NULL
);
-- Added 14 Dec 2026 to tables made before then: Stevie's paid fields replace paid_feed (never filled).
ALTER TABLE `{ds}.client_details` DROP COLUMN IF EXISTS paid_feed;
ALTER TABLE `{ds}.client_details` ADD COLUMN IF NOT EXISTS tier STRING, ADD COLUMN IF NOT EXISTS paid_basis STRING,
  ADD COLUMN IF NOT EXISTS paid_from DATE, ADD COLUMN IF NOT EXISTS paid_until DATE;
-- Dropped 16 Dec 2026: hq_country holds the UK nation now (scripts/tidy_details.py copied nation across first).
ALTER TABLE `{ds}.client_details` DROP COLUMN IF EXISTS nation;

-- The two lists the editor can add to on the Lists page.
CREATE TABLE IF NOT EXISTS `{ds}.capture_methods` (
  capture_method STRING    NOT NULL,
  key_type       STRING    NOT NULL,   -- id, name or optional (see registry/config.py)
  added_at       TIMESTAMP NOT NULL,
  added_by       STRING    NOT NULL
);

CREATE TABLE IF NOT EXISTS `{ds}.output_feeds` (
  output_feed STRING    NOT NULL,
  added_at    TIMESTAMP NOT NULL,
  added_by    STRING    NOT NULL
);

-- What a merged client became: one row per successor, so a split (one council into two) is two rows.
-- A client has rows here only while its status is merged.
CREATE TABLE IF NOT EXISTS `{ds}.client_successors` (
  jobiqo_org_id  INT64     NOT NULL,
  successor_id   INT64     NOT NULL,
  change_type    STRING    NOT NULL,   -- merged or duplicate (config.CHANGE_TYPES)
  effective_date DATE,
  note           STRING,
  added_at       TIMESTAMP NOT NULL,
  added_by       STRING    NOT NULL
);

-- Values of the lists the editor can add to on the Lists page (config.EDITABLE_LISTS): ATS platforms, client types.
CREATE TABLE IF NOT EXISTS `{ds}.list_values` (
  list_name STRING    NOT NULL,
  value     STRING    NOT NULL,
  added_at  TIMESTAMP NOT NULL,
  added_by  STRING    NOT NULL
);

-- Pairs of clients an editor has checked and marked as different organisations, so the Problems
-- page stops showing them as possible duplicates. The smaller Jobiqo ID is always jobiqo_org_id_a.
CREATE TABLE IF NOT EXISTS `{ds}.not_duplicates` (
  jobiqo_org_id_a INT64     NOT NULL,
  jobiqo_org_id_b INT64     NOT NULL,
  marked_at       TIMESTAMP NOT NULL,
  marked_by       STRING    NOT NULL
);

CREATE TABLE IF NOT EXISTS `{ds}.change_log` (
  changed_at TIMESTAMP NOT NULL,
  changed_by STRING    NOT NULL,
  table_name STRING    NOT NULL,
  row_key    STRING    NOT NULL,
  action     STRING    NOT NULL,
  before     JSON,
  after      JSON
);

-- One row. Every save updates it first, so BigQuery runs saves one at a time.
CREATE TABLE IF NOT EXISTS `{ds}.write_lock` (
  lock_id   INT64 NOT NULL,
  locked_at TIMESTAMP,
  locked_by STRING
);
