-- name: insert_offer
INSERT INTO offers (
    snapshot_id,
    source_id,
    raw_page_id,
    extracted_page_id,
    operation_id,
    raw_operation,
    raw_price,
    price_type,
    price_min,
    price_max,
    currency,
    unit,
    work_scope,
    conditions,
    condition_text,
    evidence_quote,
    rule_version,
    llm_model
)
VALUES (
    %(snapshot_id)s,
    %(source_id)s,
    %(raw_page_id)s,
    %(extracted_page_id)s,
    %(operation_id)s,
    %(raw_operation)s,
    %(raw_price)s,
    %(price_type)s,
    %(price_min)s,
    %(price_max)s,
    %(currency)s,
    %(unit)s,
    %(work_scope)s,
    %(conditions)s,
    %(condition_text)s,
    %(evidence_quote)s,
    %(rule_version)s,
    %(llm_model)s
);

-- name: delete_offers_by_snapshot_and_rule
DELETE FROM offers
WHERE snapshot_id = %(snapshot_id)s
  AND rule_version = %(rule_version)s;

-- name: delete_offers_for_sources
DELETE FROM offers
WHERE snapshot_id = %(snapshot_id)s
  AND rule_version = %(rule_version)s
  AND source_id = ANY(%(source_ids)s);

-- name: get_normalized_extracted_page_ids
SELECT DISTINCT extracted_page_id
FROM offers
WHERE snapshot_id = %(snapshot_id)s
  AND rule_version = %(rule_version)s
  AND extracted_page_id IS NOT NULL;

-- name: export_offers
SELECT
    o.id,
    sn.name AS snapshot_name,
    s.company_name,
    s.company_group,
    s.city,
    s.url,
    s.source_kind,
    s.discovery_type,
    s.source_platform,
    op.code AS operation_code,
    op.name AS operation_name,
    o.raw_operation,
    o.raw_price,
    o.price_type,
    o.price_min,
    o.price_max,
    o.currency,
    o.unit,
    o.work_scope,
    o.conditions,
    o.condition_text,
    o.evidence_quote,
    o.rule_version,
    o.llm_model,
    o.parsed_at
FROM offers o
JOIN sources s ON s.id = o.source_id
LEFT JOIN snapshots sn ON sn.id = o.snapshot_id
LEFT JOIN operations op ON op.id = o.operation_id
WHERE o.snapshot_id = %(snapshot_id)s
  AND o.rule_version = %(rule_version)s
ORDER BY s.city, op.code, s.company_name, o.id;
