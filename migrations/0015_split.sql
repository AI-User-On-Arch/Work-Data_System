-- Task splitting v1: parts are ordinary work items with parent_id.

ALTER TABLE work_items
    ADD COLUMN parent_id TEXT REFERENCES work_items(id) ON DELETE SET NULL;

CREATE INDEX work_items_parent_idx ON work_items (parent_id);
