-- Tags, item tag links and per-user saved views.

CREATE TABLE tags (
    id         TEXT PRIMARY KEY,
    name       TEXT NOT NULL UNIQUE
               CHECK (name = lower(name) AND char_length(name) BETWEEN 1 AND 24),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE work_item_tags (
    item_id TEXT NOT NULL REFERENCES work_items(id) ON DELETE CASCADE,
    tag_id  TEXT NOT NULL REFERENCES tags(id) ON DELETE CASCADE,
    PRIMARY KEY (item_id, tag_id)
);

CREATE INDEX work_item_tags_tag_idx ON work_item_tags (tag_id);

CREATE TABLE saved_views (
    id           TEXT PRIMARY KEY,
    user_id      TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name         TEXT NOT NULL CHECK (char_length(name) BETWEEN 1 AND 60),
    query_params JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (user_id, name)
);

CREATE INDEX saved_views_user_idx ON saved_views (user_id, created_at, id);
