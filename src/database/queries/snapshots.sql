-- name: create_snapshot
INSERT INTO snapshots (name, description, status)
VALUES (%(name)s, %(description)s, 'running')
ON CONFLICT (name) DO UPDATE
    SET description = COALESCE(EXCLUDED.description, snapshots.description),
        status = 'running',
        finished_at = NULL
RETURNING id, name, description, status, started_at, finished_at;

-- name: finish_snapshot
UPDATE snapshots
SET status = %(status)s,
    finished_at = now()
WHERE id = %(snapshot_id)s
RETURNING id, name, description, status, started_at, finished_at;

-- name: get_snapshot_by_name
SELECT id, name, description, status, started_at, finished_at
FROM snapshots
WHERE name = %(name)s;

-- name: get_latest_snapshot
SELECT id, name, description, status, started_at, finished_at
FROM snapshots
WHERE status = 'completed'
ORDER BY started_at DESC
LIMIT 1;

-- name: list_snapshots
SELECT id, name, description, status, started_at, finished_at
FROM snapshots
ORDER BY started_at DESC;
