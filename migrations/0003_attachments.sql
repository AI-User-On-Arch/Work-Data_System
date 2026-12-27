-- Image attachments and per-type photo requirement (img slice, step 1).
-- Attachment storage/routes are added in step 2; this migration only adds the
-- schema so items can expose attachment metadata and enforce require_photo.

ALTER TABLE work_types
    ADD COLUMN require_photo BOOLEAN NOT NULL DEFAULT FALSE;

CREATE TABLE attachments (
    id          TEXT PRIMARY KEY,
    item_id     TEXT NOT NULL REFERENCES work_items(id) ON DELETE CASCADE,
    step_id     TEXT REFERENCES checklist_steps(id) ON DELETE SET NULL,
    filename    TEXT NOT NULL,
    stored_name TEXT NOT NULL UNIQUE,
    mime        TEXT NOT NULL
                CHECK (mime IN ('image/jpeg', 'image/png', 'image/webp', 'image/gif')),
    size_bytes  INTEGER NOT NULL CHECK (size_bytes > 0),
    sha256      TEXT,
    caption     TEXT CHECK (caption IS NULL OR char_length(caption) <= 200),
    uploaded_by TEXT REFERENCES users(id) ON DELETE SET NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX attachments_item_idx ON attachments (item_id, created_at, id);
CREATE INDEX attachments_step_idx ON attachments (step_id);
