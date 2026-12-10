-- Add any starting list value that is missing. Never removes or changes a value, so it is safe to rerun.
INSERT INTO `{ds}.capture_methods` (capture_method, key_type, added_at, added_by)
SELECT method, key_type, CURRENT_TIMESTAMP(), 'setup'
FROM UNNEST(@methods) AS method WITH OFFSET AS i
JOIN UNNEST(@key_types) AS key_type WITH OFFSET AS j ON i = j
WHERE method NOT IN (SELECT capture_method FROM `{ds}.capture_methods`);

INSERT INTO `{ds}.output_feeds` (output_feed, added_at, added_by)
SELECT feed, CURRENT_TIMESTAMP(), 'setup'
FROM UNNEST(@feeds) AS feed
WHERE feed NOT IN (SELECT output_feed FROM `{ds}.output_feeds`);
