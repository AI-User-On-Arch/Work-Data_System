-- People title is optional (Workers page): empty or null stores null.

ALTER TABLE people
    ALTER COLUMN title DROP NOT NULL;
