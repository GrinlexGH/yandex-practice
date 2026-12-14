-- name: insert_scrape_error
INSERT INTO scrape_errors (
    snapshot_id,
    source_id,
    url,
    stage,
    http_status,
    error_message
)
VALUES (
    %(snapshot_id)s,
    %(source_id)s,
    %(url)s,
    %(stage)s,
    %(http_status)s,
    %(error_message)s
)
RETURNING id, stage, created_at;

-- name: get_error_summary
SELECT
    stage,
    http_status,
    count(*) AS error_count
FROM scrape_errors
WHERE (%(snapshot_id)s::bigint IS NULL OR snapshot_id = %(snapshot_id)s)
GROUP BY stage, http_status
ORDER BY error_count DESC, stage;

-- name: list_recent_errors
SELECT
    se.id,
    se.snapshot_id,
    se.source_id,
    s.company_name,
    se.url,
    se.stage,
    se.http_status,
    se.error_message,
    se.created_at
FROM scrape_errors se
LEFT JOIN sources s ON s.id = se.source_id
WHERE (%(snapshot_id)s::bigint IS NULL OR se.snapshot_id = %(snapshot_id)s)
ORDER BY se.created_at DESC
LIMIT %(limit)s;
