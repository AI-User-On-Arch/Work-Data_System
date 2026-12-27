-- Proof / verifier sign-off v1: per-type requirement and item verification fields.

ALTER TABLE work_types
    ADD COLUMN require_signoff BOOLEAN NOT NULL DEFAULT FALSE;

ALTER TABLE work_items
    ADD COLUMN verified_at TIMESTAMPTZ,
    ADD COLUMN verified_by TEXT REFERENCES users(id) ON DELETE SET NULL,
    ADD COLUMN verified_by_name TEXT;
