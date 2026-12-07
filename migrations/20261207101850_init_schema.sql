-- migrate:up

CREATE TABLE operations (
    id       SERIAL PRIMARY KEY,
    code     TEXT NOT NULL UNIQUE,
    name     TEXT NOT NULL,
    category TEXT NOT NULL DEFAULT 'ремонт ноутбуков'
);

CREATE TABLE sources (
    id              BIGSERIAL PRIMARY KEY,
    company_name    TEXT NOT NULL,
    company_group   TEXT,
    city            TEXT NOT NULL,
    url             TEXT NOT NULL UNIQUE,
    source_kind     TEXT NOT NULL DEFAULT 'company_site'
                    CHECK (source_kind IN ('company_site', 'catalog_card')),
    discovery_type  TEXT NOT NULL
                    CHECK (discovery_type IN ('catalog', 'search', 'direct')),
    source_platform TEXT NOT NULL,
    search_query    TEXT,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX idx_sources_city ON sources(city);
CREATE INDEX idx_sources_company_group ON sources(company_group);

CREATE TABLE raw_pages (
    id           BIGSERIAL PRIMARY KEY,
    source_id    BIGINT NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
    url          TEXT NOT NULL,
    http_status  INT,
    is_available BOOLEAN NOT NULL DEFAULT true,
    content_hash TEXT,
    raw_html     TEXT,
    raw_text     TEXT,
    fetched_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX idx_raw_pages_source_fetched ON raw_pages(source_id, fetched_at DESC);

CREATE TABLE offers (
    id             BIGSERIAL PRIMARY KEY,
    source_id      BIGINT NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
    raw_page_id    BIGINT REFERENCES raw_pages(id) ON DELETE SET NULL,
    operation_id   INT REFERENCES operations(id) ON DELETE SET NULL,
    raw_operation  TEXT NOT NULL,
    raw_price      TEXT,
    price_type     TEXT NOT NULL
                   CHECK (price_type IN ('exact', 'from', 'range', 'zero_conditional', 'negotiable', 'missing')),
    price_min      NUMERIC(12, 2) CHECK (price_min IS NULL OR price_min >= 0),
    price_max      NUMERIC(12, 2) CHECK (price_max IS NULL OR price_max >= 0),
    currency       TEXT NOT NULL DEFAULT 'RUB',
    unit           TEXT NOT NULL DEFAULT 'unknown'
                   CHECK (unit IN ('per_service', 'per_hour', 'per_item', 'unknown')),
    work_scope     TEXT NOT NULL DEFAULT 'unknown'
                   CHECK (work_scope IN ('work_only', 'with_parts', 'diagnostics_only', 'callout_only', 'unknown')),
    conditions     JSONB NOT NULL DEFAULT '{
        "parts": "unknown",
        "callout": "unknown",
        "diagnostics": "unknown",
        "disassembly": "unknown",
        "min_order": "unknown",
        "surcharges": "unknown",
        "zero_condition": "unknown"
    }'::jsonb,
    condition_text TEXT,
    rule_version   TEXT NOT NULL DEFAULT 'v1',
    llm_model      TEXT,
    parsed_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT chk_offers_price_bounds CHECK (
        price_max IS NULL OR (price_min IS NOT NULL AND price_max >= price_min)
    )
);

CREATE INDEX idx_offers_operation_price_type ON offers(operation_id, price_type);
CREATE INDEX idx_offers_source_parsed ON offers(source_id, parsed_at DESC);
CREATE INDEX idx_offers_rule_version ON offers(rule_version);

CREATE TABLE scrape_errors (
    id            BIGSERIAL PRIMARY KEY,
    source_id     BIGINT REFERENCES sources(id) ON DELETE SET NULL,
    url           TEXT NOT NULL,
    stage         TEXT NOT NULL CHECK (stage IN ('fetch', 'extract', 'llm_parse', 'save')),
    http_status   INT,
    error_message TEXT NOT NULL,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX idx_scrape_errors_stage ON scrape_errors(stage, created_at DESC);


-- migrate:down

DROP TABLE IF EXISTS scrape_errors;
DROP TABLE IF EXISTS offers;
DROP TABLE IF EXISTS raw_pages;
DROP TABLE IF EXISTS sources;
DROP TABLE IF EXISTS operations;
