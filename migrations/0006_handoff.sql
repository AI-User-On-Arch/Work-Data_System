-- Decision → work handoff (handoff slice, step 1 schema).
-- Items handed off from Company Integration carry the source snapshot and
-- are immutable after creation. One item per (source product, kind, id).

ALTER TABLE work_items
    ADD COLUMN source_product    TEXT,
    ADD COLUMN source_kind       TEXT,
    ADD COLUMN source_id         TEXT,
    ADD COLUMN source_title      TEXT,
    ADD COLUMN decided_by        TEXT,
    ADD COLUMN decided_at        TIMESTAMPTZ,
    ADD COLUMN source_url        TEXT,
    ADD COLUMN context_snapshot  TEXT;

CREATE UNIQUE INDEX work_items_handoff_source_uidx
    ON work_items (source_product, source_kind, source_id)
    WHERE source_id IS NOT NULL;
