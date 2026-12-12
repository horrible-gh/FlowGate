-- A team belongs to no workspace; workspaces add teams (team : workspace = n : m).
-- Every existing team stays added to its old workspace as 'member'. Team names become unique
-- across the install: a name used by more than one team gets ' (workspace name)' appended, and
-- names that still clash after that get ' #<team_id>' (see the rule next to each statement).
-- team_members and team_project_roles are not touched.
BEGIN;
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
SELECT workspace_id, team_id, 'member', created_by, created_at, updated_at FROM teams;
CREATE INDEX idx_workspace_teams_team ON workspace_teams(team_id);

-- Dropping the column also drops UNIQUE (workspace_id, name) and the workspace foreign key.
ALTER TABLE teams DROP COLUMN workspace_id;
UPDATE teams t SET name = t.name || ' (' || w.name || ')'
FROM workspace_teams wt JOIN workspaces w ON w.workspace_id = wt.workspace_id
WHERE wt.team_id = t.team_id
  AND t.name IN (SELECT name FROM teams GROUP BY name HAVING COUNT(*) > 1);
-- A renamed team may still meet a name that already existed. Every team whose name is still
-- shared gets ' #<its team_id>' appended, and so does every team whose name already ends with
-- ' #<another team's id>' (the only names an appended id could meet). After this no two names
-- are equal: two renamed names end with different ids, and a name that was left alone cannot
-- equal a renamed one because it does not end with ' #<another team's id>'.
-- (Team ids are server-made 'team_<hex>' values; the rule relies on ids holding no '#'.)
UPDATE teams SET name = name || ' #' || team_id
WHERE team_id IN (
    WITH clash AS (
        SELECT team_id FROM teams WHERE name IN (SELECT name FROM teams GROUP BY name HAVING COUNT(*) > 1)
    )
    SELECT team_id FROM clash
    UNION
    SELECT a.team_id FROM teams a JOIN teams b
        ON b.team_id <> a.team_id AND right(a.name, length(b.team_id) + 2) = ' #' || b.team_id
    WHERE EXISTS (SELECT 1 FROM clash)
);
CREATE UNIQUE INDEX ux_teams_name ON teams(name);
COMMIT;
