-- migrate:up

-- Снимки сбора (для версионирования, diff и восстановления предыдущего снимка)
CREATE TABLE snapshots (
    id          BIGSERIAL PRIMARY KEY,
    name        TEXT NOT NULL UNIQUE,
    description TEXT,
    status      TEXT NOT NULL DEFAULT 'running'
                CHECK (status IN ('running', 'completed', 'failed')),
    started_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at TIMESTAMPTZ
);

-- Расширение raw_pages под снимки и выход selector
ALTER TABLE raw_pages
    ADD COLUMN snapshot_id      BIGINT REFERENCES snapshots(id) ON DELETE SET NULL,
    ADD COLUMN selected_html    TEXT,
    ADD COLUMN selector_version TEXT,
    ADD COLUMN selector_meta    JSONB,
    ADD COLUMN selected_at      TIMESTAMPTZ;

CREATE INDEX idx_raw_pages_snapshot ON raw_pages(snapshot_id);
CREATE UNIQUE INDEX uq_raw_pages_snapshot_source
    ON raw_pages(snapshot_id, source_id)
    WHERE snapshot_id IS NOT NULL;

-- Промежуточный слой извлечённых данных (выход parser/extractor.py, вход для normalizer.py)
CREATE TABLE extracted_pages (
    id              BIGSERIAL PRIMARY KEY,
    raw_page_id     BIGINT NOT NULL REFERENCES raw_pages(id) ON DELETE CASCADE,
    source_id       BIGINT NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
    snapshot_id     BIGINT REFERENCES snapshots(id) ON DELETE SET NULL,
    parser_version  TEXT NOT NULL DEFAULT '1.0',
    schema_version  TEXT NOT NULL DEFAULT '1.0',
    llm_model       TEXT,
    content_hash    TEXT,
    page_currency   TEXT NOT NULL DEFAULT 'RUB',
    page_conditions JSONB NOT NULL DEFAULT '{}'::jsonb,
    items           JSONB NOT NULL DEFAULT '[]'::jsonb,
    extracted_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT uq_extracted_pages_dedup
        UNIQUE NULLS NOT DISTINCT (raw_page_id, parser_version, llm_model)
);

CREATE INDEX idx_extracted_pages_raw_page ON extracted_pages(raw_page_id);
CREATE INDEX idx_extracted_pages_source ON extracted_pages(source_id);
CREATE INDEX idx_extracted_pages_snapshot ON extracted_pages(snapshot_id);

-- Связь offers со снимками, extracted_pages и цитатой-подтверждением
ALTER TABLE offers
    ADD COLUMN snapshot_id       BIGINT REFERENCES snapshots(id) ON DELETE SET NULL,
    ADD COLUMN extracted_page_id BIGINT REFERENCES extracted_pages(id) ON DELETE SET NULL,
    ADD COLUMN evidence_quote    TEXT;

CREATE INDEX idx_offers_snapshot_rule ON offers(snapshot_id, rule_version);
CREATE INDEX idx_offers_extracted_page ON offers(extracted_page_id);

-- Расширение scrape_errors под снимки и этапы select / normalize
ALTER TABLE scrape_errors
    ADD COLUMN snapshot_id BIGINT REFERENCES snapshots(id) ON DELETE SET NULL;

ALTER TABLE scrape_errors
    DROP CONSTRAINT scrape_errors_stage_check,
    ADD CONSTRAINT scrape_errors_stage_check
        CHECK (stage IN ('fetch', 'select', 'extract', 'llm_parse', 'normalize', 'save'));

CREATE INDEX idx_scrape_errors_snapshot ON scrape_errors(snapshot_id);


-- migrate:down

DROP INDEX IF EXISTS idx_scrape_errors_snapshot;
ALTER TABLE scrape_errors
    DROP CONSTRAINT IF EXISTS scrape_errors_stage_check,
    ADD CONSTRAINT scrape_errors_stage_check
        CHECK (stage IN ('fetch', 'extract', 'llm_parse', 'save'));
ALTER TABLE scrape_errors
    DROP COLUMN IF EXISTS snapshot_id;

DROP INDEX IF EXISTS idx_offers_extracted_page;
DROP INDEX IF EXISTS idx_offers_snapshot_rule;
ALTER TABLE offers
    DROP COLUMN IF EXISTS evidence_quote,
    DROP COLUMN IF EXISTS extracted_page_id,
    DROP COLUMN IF EXISTS snapshot_id;

DROP TABLE IF EXISTS extracted_pages;

DROP INDEX IF EXISTS uq_raw_pages_snapshot_source;
DROP INDEX IF EXISTS idx_raw_pages_snapshot;
ALTER TABLE raw_pages
    DROP COLUMN IF EXISTS selected_at,
    DROP COLUMN IF EXISTS selector_meta,
    DROP COLUMN IF EXISTS selector_version,
    DROP COLUMN IF EXISTS selected_html,
    DROP COLUMN IF EXISTS snapshot_id;

DROP TABLE IF EXISTS snapshots;
