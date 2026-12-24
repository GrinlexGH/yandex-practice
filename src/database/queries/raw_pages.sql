-- name: upsert_raw_page
INSERT INTO raw_pages (
    snapshot_id,
    source_id,
    url,
    http_status,
    is_available,
    content_hash,
    raw_html,
    raw_text
)
VALUES (
    %(snapshot_id)s,
    %(source_id)s,
    %(url)s,
    %(http_status)s,
    %(is_available)s,
    %(content_hash)s,
    %(raw_html)s,
    %(raw_text)s
)
ON CONFLICT (snapshot_id, source_id) WHERE snapshot_id IS NOT NULL DO UPDATE
    SET url          = EXCLUDED.url,
        http_status  = EXCLUDED.http_status,
        is_available = EXCLUDED.is_available,
        content_hash = EXCLUDED.content_hash,
        raw_html     = EXCLUDED.raw_html,
        raw_text     = EXCLUDED.raw_text,
        fetched_at   = now()
RETURNING id, snapshot_id, source_id, url, http_status, is_available, content_hash, fetched_at;

-- name: save_selected_html
UPDATE raw_pages
SET selected_html    = %(selected_html)s,
    selector_version = %(selector_version)s,
    selector_meta    = %(selector_meta)s,
    selected_at      = now()
WHERE id = %(raw_page_id)s
RETURNING id, source_id, selector_version, selected_at;

-- name: get_pages_pending_select
SELECT rp.id, rp.snapshot_id, rp.source_id, rp.url, rp.content_hash, rp.raw_html
FROM raw_pages rp
WHERE rp.snapshot_id = %(snapshot_id)s
  AND rp.is_available = true
  AND rp.raw_html IS NOT NULL
  AND (
      rp.selected_html IS NULL
      OR rp.selector_version IS DISTINCT FROM %(selector_version)s
  )
ORDER BY rp.id
LIMIT %(limit)s;

-- name: get_pages_pending_extract
SELECT rp.id, rp.snapshot_id, rp.source_id, rp.url, rp.content_hash, rp.selected_html
FROM raw_pages rp
LEFT JOIN extracted_pages ep
    ON ep.raw_page_id = rp.id
   AND ep.parser_version = %(parser_version)s
   AND ep.llm_model IS NOT DISTINCT FROM %(llm_model)s
WHERE rp.snapshot_id = %(snapshot_id)s
  AND rp.is_available = true
  AND rp.selected_html IS NOT NULL
  AND ep.id IS NULL
ORDER BY rp.id
LIMIT %(limit)s;

-- name: get_unavailable_pages
SELECT rp.id, rp.snapshot_id, rp.source_id, s.company_name, s.city, rp.url, rp.http_status, rp.fetched_at
FROM raw_pages rp
JOIN sources s ON s.id = rp.source_id
WHERE rp.snapshot_id = %(snapshot_id)s
  AND rp.is_available = false
ORDER BY rp.id;
