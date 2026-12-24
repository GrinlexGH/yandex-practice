-- name: upsert_extracted_page
INSERT INTO extracted_pages (
    raw_page_id,
    source_id,
    snapshot_id,
    parser_version,
    schema_version,
    llm_model,
    content_hash,
    page_currency,
    page_conditions,
    items
)
VALUES (
    %(raw_page_id)s,
    %(source_id)s,
    %(snapshot_id)s,
    %(parser_version)s,
    %(schema_version)s,
    %(llm_model)s,
    %(content_hash)s,
    %(page_currency)s,
    %(page_conditions)s,
    %(items)s
)
ON CONFLICT (raw_page_id, parser_version, llm_model) DO UPDATE
    SET schema_version  = EXCLUDED.schema_version,
        content_hash    = EXCLUDED.content_hash,
        page_currency   = EXCLUDED.page_currency,
        page_conditions = EXCLUDED.page_conditions,
        items           = EXCLUDED.items,
        extracted_at    = now()
RETURNING id, raw_page_id, source_id, snapshot_id, parser_version, llm_model, extracted_at;

-- name: iter_extracted_pages
SELECT
    ep.id,
    ep.raw_page_id,
    ep.source_id,
    ep.snapshot_id,
    ep.parser_version,
    ep.schema_version,
    ep.llm_model,
    ep.content_hash,
    ep.page_currency,
    ep.page_conditions,
    ep.items,
    ep.extracted_at,
    s.company_name,
    s.company_group,
    s.city,
    s.url
FROM extracted_pages ep
JOIN sources s ON s.id = ep.source_id
WHERE ep.snapshot_id = %(snapshot_id)s
  AND ep.id > %(last_id)s
ORDER BY ep.id
LIMIT %(limit)s;

-- name: count_extracted_pages
SELECT count(*) AS total
FROM extracted_pages
WHERE snapshot_id = %(snapshot_id)s;

-- name: get_cached_extracted_page
SELECT
    id,
    raw_page_id,
    source_id,
    snapshot_id,
    parser_version,
    schema_version,
    llm_model,
    content_hash,
    page_currency,
    page_conditions,
    items,
    extracted_at
FROM extracted_pages
WHERE source_id = %(source_id)s
  AND content_hash = %(content_hash)s
  AND parser_version = %(parser_version)s
  AND llm_model = %(llm_model)s
ORDER BY extracted_at DESC
LIMIT 1;
