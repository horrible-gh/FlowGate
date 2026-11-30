-- Additive only: existing identities, passwords and permissions are retained.
ALTER TABLE users ADD COLUMN auth_source VARCHAR(8) NOT NULL DEFAULT 'local' CHECK (auth_source IN ('local', 'os'));
ALTER TABLE users ADD COLUMN display_name VARCHAR(100);
