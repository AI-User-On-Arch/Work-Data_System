-- Add the manager role (Teams management: POST/PATCH /api/admin/teams).

ALTER TABLE users DROP CONSTRAINT users_role_check;
ALTER TABLE users
    ADD CONSTRAINT users_role_check
    CHECK (role IN ('admin', 'member', 'viewer', 'manager'));
