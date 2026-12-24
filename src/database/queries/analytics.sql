-- name: stats_exact_by_operation
-- Точные сопоставимые цены сайтов компаний: число независимых компаний, p25, медиана, p75
SELECT
    s.city,
    op.code AS operation_code,
    op.name AS operation_name,
    o.unit,
    o.work_scope,
    count(*) AS offer_count,
    count(DISTINCT COALESCE(s.company_group, s.company_name)) AS independent_companies,
    min(o.price_min) AS price_min,
    percentile_cont(0.25) WITHIN GROUP (ORDER BY o.price_min) AS p25,
    percentile_cont(0.50) WITHIN GROUP (ORDER BY o.price_min) AS median,
    percentile_cont(0.75) WITHIN GROUP (ORDER BY o.price_min) AS p75,
    max(o.price_min) AS price_max
FROM offers o
JOIN sources s ON s.id = o.source_id
JOIN operations op ON op.id = o.operation_id
WHERE o.snapshot_id = %(snapshot_id)s
  AND o.rule_version = %(rule_version)s
  AND s.source_kind = 'company_site'
  AND o.price_type = 'exact'
  AND o.price_min IS NOT NULL
GROUP BY s.city, op.code, op.name, o.unit, o.work_scope
ORDER BY s.city, op.code, o.unit, o.work_scope;

-- name: stats_from_by_operation
-- Нижние границы цен «от» сайтов компаний считаются отдельно от точных
SELECT
    s.city,
    op.code AS operation_code,
    op.name AS operation_name,
    o.unit,
    o.work_scope,
    count(*) AS offer_count,
    count(DISTINCT COALESCE(s.company_group, s.company_name)) AS independent_companies,
    min(o.price_min) AS lower_bound_min,
    percentile_cont(0.25) WITHIN GROUP (ORDER BY o.price_min) AS p25,
    percentile_cont(0.50) WITHIN GROUP (ORDER BY o.price_min) AS median,
    percentile_cont(0.75) WITHIN GROUP (ORDER BY o.price_min) AS p75,
    max(o.price_min) AS lower_bound_max
FROM offers o
JOIN sources s ON s.id = o.source_id
JOIN operations op ON op.id = o.operation_id
WHERE o.snapshot_id = %(snapshot_id)s
  AND o.rule_version = %(rule_version)s
  AND s.source_kind = 'company_site'
  AND o.price_type = 'from'
  AND o.price_min IS NOT NULL
GROUP BY s.city, op.code, op.name, o.unit, o.work_scope
ORDER BY s.city, op.code, o.unit, o.work_scope;

-- name: stats_raw_vs_cleaned
-- Все числовые цены (включая from/range/каталоги и неразмеченные) против очищенных exact сайтов компаний
SELECT
    s.city,
    COALESCE(op.code, 'unmapped') AS operation_code,
    count(*) FILTER (WHERE o.price_min IS NOT NULL) AS raw_numeric_count,
    percentile_cont(0.50) WITHIN GROUP (ORDER BY o.price_min)
        FILTER (WHERE o.price_min IS NOT NULL) AS raw_median,
    count(*) FILTER (
        WHERE s.source_kind = 'company_site'
          AND o.price_type = 'exact'
          AND o.price_min IS NOT NULL
    ) AS exact_count,
    percentile_cont(0.50) WITHIN GROUP (ORDER BY o.price_min)
        FILTER (
            WHERE s.source_kind = 'company_site'
              AND o.price_type = 'exact'
              AND o.price_min IS NOT NULL
        ) AS exact_median,
    count(*) FILTER (
        WHERE s.source_kind = 'company_site'
          AND o.price_type = 'exact'
          AND o.work_scope IN ('work_only', 'with_parts')
          AND o.price_min IS NOT NULL
    ) AS comparable_exact_count,
    percentile_cont(0.50) WITHIN GROUP (ORDER BY o.price_min)
        FILTER (
            WHERE s.source_kind = 'company_site'
              AND o.price_type = 'exact'
              AND o.work_scope IN ('work_only', 'with_parts')
              AND o.price_min IS NOT NULL
        ) AS comparable_exact_median
FROM offers o
JOIN sources s ON s.id = o.source_id
LEFT JOIN operations op ON op.id = o.operation_id
WHERE o.snapshot_id = %(snapshot_id)s
  AND o.rule_version = %(rule_version)s
GROUP BY s.city, COALESCE(op.code, 'unmapped')
ORDER BY s.city, operation_code;

-- name: price_type_breakdown
WITH base AS (
    SELECT price_type
    FROM offers
    WHERE snapshot_id = %(snapshot_id)s
      AND rule_version = %(rule_version)s
),
tot AS (
    SELECT count(*) AS denominator FROM base
)
SELECT
    b.price_type,
    count(*) AS numerator,
    t.denominator,
    round(100.0 * count(*) / NULLIF(t.denominator, 0), 2) AS share_pct
FROM base b
CROSS JOIN tot t
GROUP BY b.price_type, t.denominator
ORDER BY numerator DESC;

-- name: conditions_completeness
-- Полнота условий по 7 ключам JSONB (доля не-unknown) с явным знаменателем
WITH keys(cond_key) AS (
    VALUES
        ('parts'),
        ('callout'),
        ('diagnostics'),
        ('disassembly'),
        ('min_order'),
        ('surcharges'),
        ('zero_condition')
),
base AS (
    SELECT conditions
    FROM offers
    WHERE snapshot_id = %(snapshot_id)s
      AND rule_version = %(rule_version)s
),
tot AS (
    SELECT count(*) AS denominator FROM base
)
SELECT
    k.cond_key,
    count(*) FILTER (
        WHERE COALESCE(b.conditions ->> k.cond_key, 'unknown') <> 'unknown'
    ) AS known_count,
    t.denominator,
    round(
        100.0 * count(*) FILTER (
            WHERE COALESCE(b.conditions ->> k.cond_key, 'unknown') <> 'unknown'
        ) / NULLIF(t.denominator, 0),
        2
    ) AS completeness_pct
FROM keys k
CROSS JOIN tot t
LEFT JOIN base b ON true
GROUP BY k.cond_key, t.denominator
ORDER BY completeness_pct DESC, k.cond_key;

-- name: diff_snapshots
WITH old_snap AS (
    SELECT
        o.source_id,
        o.operation_id,
        o.unit,
        o.work_scope,
        o.raw_operation,
        o.price_type,
        o.price_min,
        o.price_max,
        o.conditions,
        row_number() OVER (
            PARTITION BY o.source_id, o.operation_id, o.raw_operation, o.unit, o.work_scope
            ORDER BY o.price_min NULLS LAST, o.price_max NULLS LAST, o.price_type, o.id
        ) AS dup_rn
    FROM offers o
    WHERE o.snapshot_id = %(old_snapshot_id)s
      AND o.rule_version = %(rule_version)s
),
new_snap AS (
    SELECT
        o.source_id,
        o.operation_id,
        o.unit,
        o.work_scope,
        o.raw_operation,
        o.price_type,
        o.price_min,
        o.price_max,
        o.conditions,
        row_number() OVER (
            PARTITION BY o.source_id, o.operation_id, o.raw_operation, o.unit, o.work_scope
            ORDER BY o.price_min NULLS LAST, o.price_max NULLS LAST, o.price_type, o.id
        ) AS dup_rn
    FROM offers o
    WHERE o.snapshot_id = %(new_snapshot_id)s
      AND o.rule_version = %(rule_version)s
)
SELECT
    CASE
        WHEN old_snap.source_id IS NULL THEN 'new'
        WHEN new_snap.source_id IS NULL AND (rp_new.id IS NULL OR rp_new.is_available = false) THEN 'unavailable'
        WHEN new_snap.source_id IS NULL THEN 'removed'
        WHEN old_snap.price_type IS DISTINCT FROM new_snap.price_type
          OR old_snap.price_min  IS DISTINCT FROM new_snap.price_min
          OR old_snap.price_max  IS DISTINCT FROM new_snap.price_max
          OR old_snap.conditions IS DISTINCT FROM new_snap.conditions
        THEN 'changed'
        ELSE 'unchanged'
    END AS change_type,
    COALESCE(new_snap.source_id, old_snap.source_id) AS source_id,
    s.company_name,
    s.city,
    op.code AS operation_code,
    COALESCE(new_snap.raw_operation, old_snap.raw_operation) AS raw_operation,
    old_snap.price_type AS old_price_type,
    old_snap.price_min  AS old_price_min,
    old_snap.price_max  AS old_price_max,
    new_snap.price_type AS new_price_type,
    new_snap.price_min  AS new_price_min,
    new_snap.price_max  AS new_price_max
FROM old_snap
FULL OUTER JOIN new_snap
    ON old_snap.source_id = new_snap.source_id
   AND old_snap.operation_id IS NOT DISTINCT FROM new_snap.operation_id
   AND old_snap.raw_operation = new_snap.raw_operation
   AND old_snap.unit = new_snap.unit
   AND old_snap.work_scope = new_snap.work_scope
   AND old_snap.dup_rn = new_snap.dup_rn
LEFT JOIN raw_pages rp_new
    ON rp_new.snapshot_id = %(new_snapshot_id)s
   AND rp_new.source_id = old_snap.source_id
JOIN sources s ON s.id = COALESCE(new_snap.source_id, old_snap.source_id)
LEFT JOIN operations op ON op.id = COALESCE(new_snap.operation_id, old_snap.operation_id)
WHERE old_snap.source_id IS NULL
   OR new_snap.source_id IS NULL
   OR old_snap.price_type IS DISTINCT FROM new_snap.price_type
   OR old_snap.price_min  IS DISTINCT FROM new_snap.price_min
   OR old_snap.price_max  IS DISTINCT FROM new_snap.price_max
   OR old_snap.conditions IS DISTINCT FROM new_snap.conditions
ORDER BY change_type, s.city, op.code, s.company_name;

-- name: stats_by_company_median
-- Медианы на уровне независимых компаний (1 компания = 1 голос) с разделением по unit и work_scope
WITH per_company AS (
    SELECT
        s.city,
        op.code AS operation_code,
        op.name AS operation_name,
        o.unit,
        o.work_scope,
        o.price_type,
        COALESCE(s.company_group, s.company_name) AS company_key,
        percentile_cont(0.50) WITHIN GROUP (ORDER BY o.price_min) AS company_median
    FROM offers o
    JOIN sources s ON s.id = o.source_id
    JOIN operations op ON op.id = o.operation_id
    WHERE o.snapshot_id = %(snapshot_id)s
      AND o.rule_version = %(rule_version)s
      AND s.source_kind = 'company_site'
      AND o.price_type IN ('exact', 'from')
      AND o.price_min IS NOT NULL
    GROUP BY
        s.city,
        op.code,
        op.name,
        o.unit,
        o.work_scope,
        o.price_type,
        COALESCE(s.company_group, s.company_name)
)
SELECT
    city,
    operation_code,
    operation_name,
    unit,
    work_scope,
    price_type,
    count(*) AS independent_companies,
    min(company_median) AS price_min,
    percentile_cont(0.25) WITHIN GROUP (ORDER BY company_median) AS p25,
    percentile_cont(0.50) WITHIN GROUP (ORDER BY company_median) AS median,
    percentile_cont(0.75) WITHIN GROUP (ORDER BY company_median) AS p75,
    max(company_median) AS price_max
FROM per_company
GROUP BY city, operation_code, operation_name, unit, work_scope, price_type
ORDER BY city, operation_code, unit, work_scope, price_type;

-- name: price_type_breakdown_target_ops
-- Распределение типов цен строго по 5 целевым операциям (явный знаменатель Части 1)
WITH base AS (
    SELECT price_type
    FROM offers
    WHERE snapshot_id = %(snapshot_id)s
      AND rule_version = %(rule_version)s
      AND operation_id IS NOT NULL
),
tot AS (
    SELECT count(*) AS denominator FROM base
)
SELECT
    b.price_type,
    count(*) AS numerator,
    t.denominator,
    round(100.0 * count(*) / NULLIF(t.denominator, 0), 2) AS share_pct
FROM base b
CROSS JOIN tot t
GROUP BY b.price_type, t.denominator
ORDER BY numerator DESC;
