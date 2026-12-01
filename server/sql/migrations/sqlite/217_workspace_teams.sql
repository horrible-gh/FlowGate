-- A team belongs to no workspace; workspaces add teams (team : workspace = n : m).
-- Every existing team stays added to its old workspace as 'member'. Team names become unique
-- across the install: a name used by more than one team gets ' (workspace name)' appended, and
-- names that still clash after that get ' #<team_id>' (see the rule next to each statement).
-- team_members and team_project_roles keep every row.
PRAGMA foreign_keys = OFF;
BEGIN;
-- SQLite cannot drop a column that a UNIQUE constraint and a foreign key use, so `teams` is
-- rebuilt. The pragma above does nothing when the runner already holds a transaction; the rows
-- that hang off `teams` are therefore copied first and put back after the rebuild, which is a
-- no-op when the DROP did not cascade.
CREATE TABLE teams_217_members AS SELECT * FROM team_members;
CREATE TABLE teams_217_roles AS SELECT * FROM team_project_roles;

CREATE TABLE teams_new (
    team_id TEXT NOT NULL PRIMARY KEY,
    name TEXT NOT NULL,
    created_by TEXT NULL REFERENCES users(user_id) ON DELETE SET NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    is_active INTEGER NOT NULL DEFAULT 1
);
INSERT INTO teams_new (team_id, name, created_by, created_at, updated_at, is_active)
SELECT t.team_id,
       CASE WHEN (SELECT COUNT(*) FROM teams d WHERE d.name = t.name) > 1
            THEN t.name || ' (' || COALESCE(w.name, t.workspace_id) || ')' ELSE t.name END,
       t.created_by, t.created_at, t.updated_at, t.is_active
FROM teams t LEFT JOIN workspaces w ON w.workspace_id = t.workspace_id;
-- A renamed team may still meet a name that already existed. Every team whose name is still
-- shared gets ' #<its team_id>' appended, and so does every team whose name already ends with
-- ' #<another team's id>' (the only names an appended id could meet). After this no two names
-- are equal: two renamed names end with different ids, and a name that was left alone cannot
-- equal a renamed one because it does not end with ' #<another team's id>'.
-- (Team ids are server-made 'team_<hex>' values; the rule relies on ids holding no '#'.)
CREATE TABLE teams_217_dup AS
WITH clash AS (
    SELECT a.team_id FROM teams_new a JOIN teams_new b ON b.name = a.name AND b.team_id <> a.team_id
)
SELECT team_id FROM clash
UNION
SELECT a.team_id FROM teams_new a JOIN teams_new b
    ON b.team_id <> a.team_id AND substr(a.name, -(length(b.team_id) + 2)) = ' #' || b.team_id
WHERE EXISTS (SELECT 1 FROM clash);
UPDATE teams_new SET name = name || ' #' || team_id WHERE team_id IN (SELECT team_id FROM teams_217_dup);
DROP TABLE teams_217_dup;

CREATE TABLE teams_217_links AS
SELECT workspace_id, team_id, created_by, created_at, updated_at FROM teams;
DROP TABLE teams;
ALTER TABLE teams_new RENAME TO teams;
CREATE UNIQUE INDEX ux_teams_name ON teams(name);

INSERT OR IGNORE INTO team_members SELECT * FROM teams_217_members;
INSERT OR IGNORE INTO team_project_roles SELECT * FROM teams_217_roles;
DROP TABLE teams_217_members;
DROP TABLE teams_217_roles;

CREATE TABLE workspace_teams (
    workspace_id TEXT NOT NULL REFERENCES workspaces(workspace_id) ON DELETE CASCADE,
    team_id TEXT NOT NULL REFERENCES teams(team_id) ON DELETE CASCADE,
    role TEXT NOT NULL DEFAULT 'member' CHECK (role IN ('admin', 'member')),
    added_by TEXT NULL REFERENCES users(user_id) ON DELETE SET NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (workspace_id, team_id)
);
INSERT INTO workspace_teams (workspace_id, team_id, role, added_by, created_at, updated_at)
SELECT workspace_id, team_id, 'member', created_by, created_at, updated_at FROM teams_217_links;
DROP TABLE teams_217_links;
CREATE INDEX idx_workspace_teams_team ON workspace_teams(team_id);
COMMIT;
PRAGMA foreign_keys = ON;
