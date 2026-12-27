-- Assets and locations v1: optional asset tree and item/rule links.

CREATE TABLE assets (
    id         TEXT PRIMARY KEY,
    name       TEXT NOT NULL UNIQUE CHECK (char_length(name) BETWEEN 1 AND 100),
    kind       TEXT CHECK (kind IS NULL OR char_length(kind) <= 50),
    parent_id  TEXT REFERENCES assets(id),
    active     BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX assets_parent_idx ON assets (parent_id);

ALTER TABLE work_items
    ADD COLUMN asset_id TEXT REFERENCES assets(id);

CREATE INDEX work_items_asset_idx ON work_items (asset_id);

ALTER TABLE recurrence_rules
    ADD COLUMN asset_id TEXT REFERENCES assets(id);

CREATE INDEX recurrence_rules_asset_idx ON recurrence_rules (asset_id);
