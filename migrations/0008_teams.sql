-- Teams and Workers (teams slice, step 1 schema).
-- Teams own work items (team queue) and group people (one team per person).
-- One level only for v1; lead_id is optional and points at a person.

CREATE TABLE teams (
    id         TEXT PRIMARY KEY,
    name       TEXT NOT NULL UNIQUE,
    lead_id    TEXT REFERENCES people(id),
    active     BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

ALTER TABLE people
    ADD COLUMN team_id TEXT REFERENCES teams(id);

ALTER TABLE work_items
    ADD COLUMN team_id TEXT REFERENCES teams(id);

CREATE INDEX teams_lead_idx ON teams (lead_id);
CREATE INDEX people_team_idx ON people (team_id);
CREATE INDEX work_items_team_idx ON work_items (team_id);
