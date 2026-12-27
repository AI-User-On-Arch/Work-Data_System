-- Item comments: text-only discussion kept separate from history/export.

CREATE TABLE item_comments (
    id           TEXT PRIMARY KEY,
    item_id      TEXT NOT NULL REFERENCES work_items(id) ON DELETE CASCADE,
    author_id    TEXT REFERENCES users(id) ON DELETE SET NULL,
    author_label TEXT NOT NULL,
    body         TEXT NOT NULL CHECK (char_length(body) BETWEEN 1 AND 2000),
    created_at   TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);

CREATE INDEX item_comments_item_idx ON item_comments (item_id, created_at, id);
CREATE INDEX item_comments_author_idx ON item_comments (author_id);
