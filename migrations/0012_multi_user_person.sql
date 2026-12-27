-- Multiple logins may link to one person (e.g. admin manager and worker login).

ALTER TABLE users DROP CONSTRAINT users_person_id_key;
CREATE INDEX users_person_id_idx ON users (person_id);
