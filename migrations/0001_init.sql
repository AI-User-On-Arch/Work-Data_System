-- Work Data first schema: people, work types, work items, checklists,
-- recurrence rules and an internal item history (the future event contract).

CREATE TABLE people (
    id         TEXT PRIMARY KEY,
    name       TEXT NOT NULL,
    title      TEXT NOT NULL DEFAULT '',
    email      TEXT,
    active     BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE work_types (
    id                      TEXT PRIMARY KEY,
    name                    TEXT NOT NULL UNIQUE,
    description             TEXT NOT NULL DEFAULT '',
    default_checklist       JSONB NOT NULL DEFAULT '[]'::jsonb,
    default_recurrence_days INTEGER CHECK (default_recurrence_days IS NULL OR default_recurrence_days > 0),
    created_at              TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE recurrence_rules (
    id              TEXT PRIMARY KEY,
    type_id         TEXT NOT NULL REFERENCES work_types(id),
    title           TEXT NOT NULL,
    subject         TEXT NOT NULL DEFAULT '',
    details         TEXT NOT NULL DEFAULT '',
    owner_id        TEXT REFERENCES people(id),
    checklist       JSONB NOT NULL DEFAULT '[]'::jsonb,
    interval_days   INTEGER NOT NULL CHECK (interval_days > 0),
    next_due_on     DATE NOT NULL,
    active          BOOLEAN NOT NULL DEFAULT TRUE,
    last_spawned_on DATE,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE work_items (
    id              TEXT PRIMARY KEY,
    type_id         TEXT NOT NULL REFERENCES work_types(id),
    title           TEXT NOT NULL,
    subject         TEXT NOT NULL DEFAULT '',
    details         TEXT NOT NULL DEFAULT '',
    owner_id        TEXT REFERENCES people(id),
    priority        TEXT NOT NULL DEFAULT 'normal' CHECK (priority IN ('low', 'normal', 'high')),
    state           TEXT NOT NULL DEFAULT 'open' CHECK (state IN ('open', 'in_progress', 'blocked', 'done', 'cancelled')),
    due_on          DATE,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    created_by      TEXT REFERENCES people(id),
    started_at      TIMESTAMPTZ,
    completed_at    TIMESTAMPTZ,
    completed_by    TEXT REFERENCES people(id),
    proof_note      TEXT NOT NULL DEFAULT '',
    blocked_reason  TEXT NOT NULL DEFAULT '',
    recurrence_id   TEXT REFERENCES recurrence_rules(id) ON DELETE SET NULL,
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX work_items_state_due_idx ON work_items (state, due_on);
CREATE INDEX work_items_owner_idx ON work_items (owner_id);
CREATE INDEX work_items_type_idx ON work_items (type_id);
CREATE INDEX work_items_recurrence_idx ON work_items (recurrence_id);

CREATE TABLE checklist_steps (
    id       TEXT PRIMARY KEY,
    item_id  TEXT NOT NULL REFERENCES work_items(id) ON DELETE CASCADE,
    position INTEGER NOT NULL,
    label    TEXT NOT NULL,
    done     BOOLEAN NOT NULL DEFAULT FALSE,
    done_at  TIMESTAMPTZ,
    done_by  TEXT REFERENCES people(id)
);

CREATE INDEX checklist_steps_item_idx ON checklist_steps (item_id, position);

CREATE TABLE item_events (
    seq         BIGSERIAL NOT NULL,
    id          TEXT PRIMARY KEY,
    item_id     TEXT NOT NULL REFERENCES work_items(id) ON DELETE CASCADE,
    at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    actor_id    TEXT REFERENCES people(id),
    actor_label TEXT NOT NULL DEFAULT '',
    action      TEXT NOT NULL,
    detail      JSONB NOT NULL DEFAULT '{}'::jsonb
);

CREATE INDEX item_events_item_idx ON item_events (item_id, at DESC, seq DESC);
