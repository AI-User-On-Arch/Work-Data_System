-- In-app notifications, digest config/prefs and escalation state.

CREATE TABLE notifications (
    id         TEXT PRIMARY KEY,
    user_id    TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    kind       TEXT NOT NULL
               CHECK (kind IN ('due_soon', 'overdue', 'blocked', 'assigned',
                               'comment', 'digest')),
    title      TEXT NOT NULL,
    body       TEXT NOT NULL DEFAULT '',
    link       TEXT NOT NULL DEFAULT '',
    read_at    TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    dedupe_key TEXT NOT NULL,
    CONSTRAINT notifications_user_dedupe UNIQUE (user_id, dedupe_key)
);

CREATE INDEX notifications_user_created_idx
    ON notifications (user_id, created_at DESC, id DESC);
CREATE INDEX notifications_user_unread_idx
    ON notifications (user_id) WHERE read_at IS NULL;

CREATE TABLE notification_config (
    id                 SMALLINT PRIMARY KEY CHECK (id = 1),
    overdue_after_days INTEGER NOT NULL DEFAULT 3
                       CHECK (overdue_after_days BETWEEN 0 AND 365),
    repeat_every_days  INTEGER NOT NULL DEFAULT 7
                       CHECK (repeat_every_days BETWEEN 1 AND 365),
    stop_on_done       BOOLEAN NOT NULL DEFAULT TRUE,
    webhook_url        TEXT,
    updated_at         TIMESTAMPTZ NOT NULL DEFAULT now()
);

INSERT INTO notification_config (id) VALUES (1);

CREATE TABLE notification_prefs (
    user_id        TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    email_enabled  BOOLEAN NOT NULL DEFAULT FALSE,
    digest_enabled BOOLEAN NOT NULL DEFAULT TRUE,
    updated_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE notification_escalations (
    item_id          TEXT NOT NULL REFERENCES work_items(id) ON DELETE CASCADE,
    rule             TEXT NOT NULL,
    last_notified_on DATE NOT NULL,
    notify_count     INTEGER NOT NULL DEFAULT 1,
    PRIMARY KEY (item_id, rule)
);

CREATE INDEX notification_escalations_item_idx
    ON notification_escalations (item_id);
