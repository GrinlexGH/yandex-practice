-- name: upsert_source
INSERT INTO sources (
    company_name,
    company_group,
    city,
    url,
    source_kind,
    discovery_type,
    source_platform,
    search_query
)
VALUES (
    %(company_name)s,
    %(company_group)s,
    %(city)s,
    %(url)s,
    %(source_kind)s,
    %(discovery_type)s,
    %(source_platform)s,
    %(search_query)s
)
ON CONFLICT (url) DO UPDATE
    SET company_name    = EXCLUDED.company_name,
        company_group   = COALESCE(EXCLUDED.company_group, sources.company_group),
        city            = EXCLUDED.city,
        source_kind     = EXCLUDED.source_kind,
        discovery_type  = EXCLUDED.discovery_type,
        source_platform = EXCLUDED.source_platform,
        search_query    = COALESCE(EXCLUDED.search_query, sources.search_query)
RETURNING id, company_name, company_group, city, url;

-- name: get_source_by_url
SELECT id, company_name, company_group, city, url, source_kind, discovery_type, source_platform, search_query, created_at
FROM sources
WHERE url = %(url)s;

-- name: get_sources_by_city
SELECT id, company_name, company_group, city, url, source_kind, discovery_type, source_platform, search_query, created_at
FROM sources
WHERE city = %(city)s
ORDER BY id;

-- name: get_sources_pending_fetch
SELECT s.id, s.company_name, s.company_group, s.city, s.url, s.source_kind, s.discovery_type, s.source_platform
FROM sources s
LEFT JOIN raw_pages rp
    ON rp.source_id = s.id
   AND rp.snapshot_id = %(snapshot_id)s
WHERE rp.id IS NULL
  AND (%(city)s::text IS NULL OR s.city = %(city)s)
ORDER BY s.id;

-- name: get_operations_map
SELECT id, code, name, category
FROM operations
ORDER BY id;
