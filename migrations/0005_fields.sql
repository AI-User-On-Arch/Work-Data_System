-- Custom fields by work type (fields slice, step 1 schema).
-- Type definitions live on work_types.fields; items snapshot them into
-- work_items.field_defs at creation and store values in field_values.
-- (0004_handoff is planned; numbers stay fixed.)

ALTER TABLE work_types
    ADD COLUMN fields JSONB NOT NULL DEFAULT '[]'::jsonb;

ALTER TABLE work_items
    ADD COLUMN field_defs JSONB NOT NULL DEFAULT '[]'::jsonb,
    ADD COLUMN field_values JSONB NOT NULL DEFAULT '{}'::jsonb;
