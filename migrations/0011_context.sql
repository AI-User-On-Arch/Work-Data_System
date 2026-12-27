-- Curated imported context for Ask AI (work-data.context v1 upserts).

CREATE TABLE context_items (
    id                TEXT PRIMARY KEY,
    source_product    TEXT NOT NULL,
    kind              TEXT NOT NULL,
    source_id         TEXT NOT NULL,
    title             TEXT NOT NULL,
    summary           TEXT NOT NULL DEFAULT '',
    decided_by        TEXT,
    decided_at        TIMESTAMPTZ,
    source_url        TEXT,
    source_updated_at TIMESTAMPTZ,
    synced_at         TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT context_items_summary_len CHECK (char_length(summary) <= 8000),
    CONSTRAINT context_items_source_unique UNIQUE (source_product, kind, source_id)
);

CREATE INDEX context_items_search_idx ON context_items
    USING GIN (to_tsvector('english', title || ' ' || summary));
