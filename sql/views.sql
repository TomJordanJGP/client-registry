CREATE OR REPLACE VIEW `{ds}.master_client_list` AS
SELECT
  c.jobiqo_org_id, c.jobiqo_org_name, c.job_boards, c.output_feed, c.status,
  COALESCE(c.status_since, c.created_at) AS status_since,
  d.government_code, d.client_type, d.council_tier, d.ats_platform, d.careers_url,
  COALESCE(d.tier, 'organic') AS tier, d.paid_basis, d.paid_from, d.paid_until, d.hq_street, d.hq_city, d.hq_county, d.hq_postcode, d.hq_region, d.hq_country,
  d.hq_website,
  m.capture_methods, m.client_ids, m.mapping_rows, s.successors
FROM `{ds}.client_list` AS c
LEFT JOIN `{ds}.client_details` AS d ON d.jobiqo_org_id = c.jobiqo_org_id
LEFT JOIN (
  SELECT s.jobiqo_org_id,
         STRING_AGG(CONCAT(IFNULL(n.jobiqo_org_name, '?'), ' (', CAST(s.successor_id AS STRING), ')'), '; '
                    ORDER BY n.jobiqo_org_name) AS successors
  FROM `{ds}.client_successors` AS s
  LEFT JOIN `{ds}.client_list` AS n ON n.jobiqo_org_id = s.successor_id
  GROUP BY s.jobiqo_org_id
) AS s ON s.jobiqo_org_id = c.jobiqo_org_id
LEFT JOIN (
  SELECT jobiqo_org_id,
         STRING_AGG(DISTINCT capture_method, ', ' ORDER BY capture_method) AS capture_methods,
         STRING_AGG(client_id, ', ' ORDER BY client_id) AS client_ids,
         COUNT(*) AS mapping_rows
  FROM `{ds}.client_mapping`
  WHERE status = 'active'
  GROUP BY jobiqo_org_id
) AS m ON m.jobiqo_org_id = c.jobiqo_org_id;

CREATE OR REPLACE VIEW `{ds}.master_client_mapping` AS
SELECT
  m.mapping_id, m.client_id, m.client_org_name, m.capture_method, m.status, m.jobiqo_org_id,
  c.jobiqo_org_name, c.job_boards, c.output_feed, c.status AS client_status
FROM `{ds}.client_mapping` AS m
LEFT JOIN `{ds}.client_list` AS c ON c.jobiqo_org_id = m.jobiqo_org_id;

CREATE OR REPLACE VIEW `{ds}.problems` AS
WITH
  c AS (SELECT * FROM `{ds}.client_list`),
  m AS (
    SELECT mm.*, cm.key_type
    FROM `{ds}.client_mapping` AS mm
    LEFT JOIN `{ds}.capture_methods` AS cm ON cm.capture_method = mm.capture_method
    WHERE mm.status != 'retired'
  )
SELECT 1 AS rule, 'Jobiqo ID appears more than once' AS problem, 'client_list' AS table_name,
       CAST(jobiqo_org_id AS STRING) AS row_key, STRING_AGG(jobiqo_org_name, ' | ') AS detail
FROM c GROUP BY jobiqo_org_id HAVING COUNT(*) > 1
UNION ALL
SELECT 2, 'Client name appears more than once', 'client_list', ANY_VALUE(jobiqo_org_name),
       STRING_AGG(CAST(jobiqo_org_id AS STRING), ', ')
FROM c GROUP BY name_key HAVING COUNT(*) > 1
UNION ALL
SELECT 3, 'Job boards missing or not valid', 'client_list', CAST(jobiqo_org_id AS STRING),
       CONCAT(jobiqo_org_name, ': ', IFNULL(job_boards, '(blank)'))
FROM c WHERE status NOT IN ({gone_statuses}) AND IFNULL(job_boards, '') NOT IN ({job_board_values})
UNION ALL
SELECT 4, 'Client_ID appears more than once', 'client_mapping', ANY_VALUE(client_id),
       STRING_AGG(CONCAT(client_org_name, ' -> ', IFNULL(CAST(jobiqo_org_id AS STRING), 'pending')), ' | ')
FROM m WHERE client_key IS NOT NULL GROUP BY client_key HAVING COUNT(*) > 1
UNION ALL
SELECT 4, 'Name appears more than once for sources matched on names', 'client_mapping',
       ANY_VALUE(client_org_name),
       STRING_AGG(CONCAT(client_org_name, ' [', capture_method, '] -> ',
                         IFNULL(CAST(jobiqo_org_id AS STRING), 'pending')), ' | ')
FROM m WHERE key_type = 'name' GROUP BY name_key HAVING COUNT(*) > 1
UNION ALL
SELECT 5, 'Client_ID missing', 'client_mapping', mapping_id,
       CONCAT(client_org_name, ' (', capture_method, ')')
FROM m WHERE client_id IS NULL AND key_type = 'id'
UNION ALL
SELECT 5, 'Client_ID should be blank: the source matches on the name', 'client_mapping', mapping_id,
       CONCAT(client_id, ' / ', client_org_name)
FROM m WHERE key_type = 'name' AND client_id IS NOT NULL
UNION ALL
SELECT 6, 'Active row without a client', 'client_mapping', mapping_id, client_org_name
FROM m WHERE status = 'active' AND jobiqo_org_id IS NULL
UNION ALL
SELECT 6, 'Pending row already has a Jobiqo ID', 'client_mapping', mapping_id, client_org_name
FROM m WHERE status = 'pending' AND jobiqo_org_id IS NOT NULL
UNION ALL
SELECT 6, 'Points to a client that is missing', 'client_mapping', m.mapping_id,
       CONCAT(m.client_org_name, ' -> ', CAST(m.jobiqo_org_id AS STRING))
FROM m LEFT JOIN c ON c.jobiqo_org_id = m.jobiqo_org_id
WHERE m.status = 'active' AND m.jobiqo_org_id IS NOT NULL AND c.jobiqo_org_id IS NULL
UNION ALL
SELECT 6, 'Points to a merged or dissolved client', 'client_mapping', m.mapping_id,
       CONCAT(m.client_org_name, ' -> ', c.jobiqo_org_name, ' (', CAST(c.jobiqo_org_id AS STRING), ', ',
              c.status, ')')
FROM m JOIN c ON c.jobiqo_org_id = m.jobiqo_org_id
WHERE m.status = 'active' AND c.status IN ({gone_statuses})
UNION ALL
SELECT 7, 'Capture method missing or not on the list', 'client_mapping', mapping_id,
       CONCAT(client_org_name, ': ', IFNULL(capture_method, '(blank)'))
FROM m WHERE key_type IS NULL
UNION ALL
SELECT 7, 'Output feed not on the list', 'client_list', CAST(c.jobiqo_org_id AS STRING), c.output_feed
FROM c LEFT JOIN `{ds}.output_feeds` AS f ON f.output_feed = c.output_feed
WHERE c.output_feed IS NOT NULL AND f.output_feed IS NULL
UNION ALL
SELECT 7, 'Status not valid', 'client_list', CAST(jobiqo_org_id AS STRING), status
FROM c WHERE status NOT IN ({client_statuses})
UNION ALL
SELECT 7, 'Status not valid', 'client_mapping', mapping_id, status
FROM m WHERE status NOT IN ('pending', 'active')
UNION ALL
SELECT 7, 'Tier or paid basis not valid', 'client_details', CAST(jobiqo_org_id AS STRING),
       CONCAT(IFNULL(tier, '(blank)'), ' / ', IFNULL(paid_basis, '(blank)'))
FROM `{ds}.client_details`
WHERE IFNULL(tier, 'organic') NOT IN ({tiers}) OR IFNULL(paid_basis, 'organisation') NOT IN ({paid_bases})
UNION ALL
SELECT 8, 'Details for a client not in the client list', 'client_details',
       CAST(d.jobiqo_org_id AS STRING), ''
FROM `{ds}.client_details` AS d LEFT JOIN c ON c.jobiqo_org_id = d.jobiqo_org_id
WHERE c.jobiqo_org_id IS NULL
UNION ALL
SELECT 8, 'Details appear more than once', 'client_details', CAST(jobiqo_org_id AS STRING),
       CAST(COUNT(*) AS STRING)
FROM `{ds}.client_details` GROUP BY jobiqo_org_id HAVING COUNT(*) > 1
UNION ALL
SELECT 9, 'Still New after {new_review_days} days: set it to Active or Dormant', 'client_list',
       CAST(jobiqo_org_id AS STRING),
       CONCAT(jobiqo_org_name, ': new since ', FORMAT_TIMESTAMP('%e %b %Y', COALESCE(status_since, created_at)))
FROM c WHERE status = 'new'
  AND COALESCE(status_since, created_at) < TIMESTAMP_SUB(CURRENT_TIMESTAMP(), INTERVAL {new_review_days} DAY)
UNION ALL
SELECT 10, 'Paid, but the contract has ended: renew the dates or set it to organic', 'client_details',
       CAST(d.jobiqo_org_id AS STRING),
       CONCAT(IFNULL(c.jobiqo_org_name, '?'), ': paid until ', FORMAT_DATE('%e %b %Y', d.paid_until))
FROM `{ds}.client_details` AS d LEFT JOIN c ON c.jobiqo_org_id = d.jobiqo_org_id
WHERE d.tier = 'paid' AND d.paid_until < CURRENT_DATE('Europe/London')
UNION ALL
SELECT 10, 'Paid from a date after paid until', 'client_details', CAST(d.jobiqo_org_id AS STRING),
       CONCAT(IFNULL(c.jobiqo_org_name, '?'), ': ', CAST(d.paid_from AS STRING), ' to ', CAST(d.paid_until AS STRING))
FROM `{ds}.client_details` AS d LEFT JOIN c ON c.jobiqo_org_id = d.jobiqo_org_id
WHERE d.paid_from > d.paid_until
UNION ALL
SELECT 11, 'Merged, but what it became is not recorded', 'client_list', CAST(c.jobiqo_org_id AS STRING),
       c.jobiqo_org_name
FROM c LEFT JOIN `{ds}.client_successors` AS s ON s.jobiqo_org_id = c.jobiqo_org_id
WHERE c.status = 'merged' AND s.jobiqo_org_id IS NULL
UNION ALL
SELECT 11, 'Has a successor but is not merged', 'client_successors', CAST(s.jobiqo_org_id AS STRING),
       CONCAT(IFNULL(c.jobiqo_org_name, '?'), ' (', IFNULL(c.status, 'not in the client list'), ')')
FROM `{ds}.client_successors` AS s LEFT JOIN c ON c.jobiqo_org_id = s.jobiqo_org_id
WHERE IFNULL(c.status, '') != 'merged'
UNION ALL
SELECT 11, 'Successor is not in the client list', 'client_successors', CAST(s.jobiqo_org_id AS STRING),
       CAST(s.successor_id AS STRING)
FROM `{ds}.client_successors` AS s LEFT JOIN c ON c.jobiqo_org_id = s.successor_id
WHERE c.jobiqo_org_id IS NULL
UNION ALL
SELECT 12, CONCAT(f.label, ' not on the list'), 'client_details', CAST(f.jobiqo_org_id AS STRING),
       CONCAT(IFNULL(c.jobiqo_org_name, '?'), ': ', f.value)
FROM (
  SELECT jobiqo_org_id, 'ATS platform' AS label, ats_platform AS value, ats_platform IN (
           SELECT value FROM `{ds}.list_values` WHERE list_name = 'ats_platform') AS ok
  FROM `{ds}.client_details` WHERE ats_platform IS NOT NULL
  UNION ALL
  SELECT jobiqo_org_id, 'Client type', client_type, client_type IN (
           SELECT value FROM `{ds}.list_values` WHERE list_name = 'client_type')
  FROM `{ds}.client_details` WHERE client_type IS NOT NULL
  UNION ALL
  SELECT jobiqo_org_id, 'Council tier', council_tier, council_tier IN ({council_tiers})
  FROM `{ds}.client_details` WHERE council_tier IS NOT NULL
  UNION ALL
  SELECT jobiqo_org_id, 'HQ region', hq_region, hq_region IN ({hq_regions})
  FROM `{ds}.client_details` WHERE hq_region IS NOT NULL
  UNION ALL
  SELECT jobiqo_org_id, 'HQ country', hq_country, hq_country IN ({hq_countries})
  FROM `{ds}.client_details` WHERE hq_country IS NOT NULL
) AS f LEFT JOIN c ON c.jobiqo_org_id = f.jobiqo_org_id
WHERE NOT f.ok
UNION ALL
SELECT 13, 'Government code is not an ONS code (E, W, S or N and 8 digits; several separated by ;)',
       'client_details', CAST(d.jobiqo_org_id AS STRING),
       CONCAT(IFNULL(c.jobiqo_org_name, '?'), ': ', d.government_code)
FROM `{ds}.client_details` AS d LEFT JOIN c ON c.jobiqo_org_id = d.jobiqo_org_id
WHERE d.government_code IS NOT NULL AND NOT REGEXP_CONTAINS(d.government_code, r'{gov_code_pattern}');
