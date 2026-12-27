-- Archive marker for closed work items.

ALTER TABLE work_items
    ADD COLUMN archived_at TIMESTAMPTZ;

CREATE INDEX work_items_archived_idx ON work_items (archived_at);
