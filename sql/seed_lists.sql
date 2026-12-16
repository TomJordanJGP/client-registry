-- Fill the starting lists of a new dataset. A list that already has values is the app's (values added on Lists,
-- renamed by scripts), so it is left alone: a later change to the starting values in code never re-adds old names.
INSERT INTO `{ds}.capture_methods` (capture_method, key_type, added_at, added_by)
SELECT method, key_type, CURRENT_TIMESTAMP(), 'setup'
FROM UNNEST(@methods) AS method WITH OFFSET AS i
JOIN UNNEST(@key_types) AS key_type WITH OFFSET AS j ON i = j
WHERE NOT EXISTS (SELECT 1 FROM `{ds}.capture_methods`);

INSERT INTO `{ds}.output_feeds` (output_feed, added_at, added_by)
SELECT feed, CURRENT_TIMESTAMP(), 'setup'
FROM UNNEST(@feeds) AS feed
WHERE NOT EXISTS (SELECT 1 FROM `{ds}.output_feeds`);
