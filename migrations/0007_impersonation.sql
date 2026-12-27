-- Tester accounts and session impersonation (testing support).
-- ``users.is_tester`` marks a Test account allowed to switch into another
-- active user for the lifetime of its own login session
-- (``sessions.impersonate_user_id``). Real login sessions keep it NULL.

ALTER TABLE users
    ADD COLUMN is_tester BOOLEAN NOT NULL DEFAULT FALSE;

ALTER TABLE sessions
    ADD COLUMN impersonate_user_id TEXT NULL REFERENCES users(id) ON DELETE SET NULL;

CREATE INDEX sessions_impersonate_idx ON sessions (impersonate_user_id)
    WHERE impersonate_user_id IS NOT NULL;
