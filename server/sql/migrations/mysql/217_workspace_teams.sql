-- A team belongs to no workspace; workspaces add teams (team : workspace = n : m).
-- Every existing team stays added to its old workspace as 'member'. Team names become unique
-- across the install: a name used by more than one team gets ' (workspace name)' appended, and
-- names that still clash after that get ' #<team_id>' (see the rule next to each statement).
-- team_members and team_project_roles are not touched.
CREATE TABLE workspace_teams (
    workspace_id VARCHAR(191) NOT NULL,
    team_id VARCHAR(191) NOT NULL,
    role VARCHAR(16) NOT NULL DEFAULT 'member',
    added_by VARCHAR(191) NULL,
    created_at VARCHAR(64) NOT NULL,
    updated_at VARCHAR(64) NOT NULL,
    PRIMARY KEY (workspace_id, team_id),
    KEY idx_workspace_teams_team (team_id),
    CONSTRAINT ck_workspaceteams_role CHECK (role IN ('admin', 'member')),
    CONSTRAINT fk_workspaceteams_workspaceid FOREIGN KEY (workspace_id) REFERENCES workspaces(workspace_id) ON DELETE CASCADE,
    CONSTRAINT fk_workspaceteams_teamid FOREIGN KEY (team_id) REFERENCES teams(team_id) ON DELETE CASCADE,
    CONSTRAINT fk_workspaceteams_addedby FOREIGN KEY (added_by) REFERENCES users(user_id) ON DELETE SET NULL
);
INSERT INTO workspace_teams (workspace_id, team_id, role, added_by, created_at, updated_at)
SELECT workspace_id, team_id, 'member', created_by, created_at, updated_at FROM teams;

-- The unnamed UNIQUE (workspace_id, name) of 214 is the index `workspace_id`.
ALTER TABLE teams DROP FOREIGN KEY fk_teams_workspaceid;
ALTER TABLE teams DROP INDEX workspace_id;
ALTER TABLE teams DROP COLUMN workspace_id;

-- teams.name holds 191 characters. A new name is always <old name><suffix><tail>: the suffix
-- ' (workspace name)' and the tail ' #<team_id>' are kept whole and only the old name is cut
-- from its end to make room. A workspace name longer than 120 characters is not used as a
-- suffix (it would leave no room for the name and the tail); such a team keeps its name and
-- gets the tail if the name is still shared.
CREATE TABLE teams_217_names (
    team_id VARCHAR(191) NOT NULL PRIMARY KEY,
    base VARCHAR(191) NOT NULL,
    suffix VARCHAR(255) NOT NULL DEFAULT '',
    tail VARCHAR(255) NOT NULL DEFAULT ''
);
INSERT INTO teams_217_names (team_id, base, suffix)
SELECT t.team_id, t.name,
       CASE WHEN d.name IS NOT NULL AND CHAR_LENGTH(w.name) <= 120
            THEN CONCAT(' (', w.name, ')') ELSE '' END
FROM teams t
JOIN workspace_teams wt ON wt.team_id = t.team_id
JOIN workspaces w ON w.workspace_id = wt.workspace_id
LEFT JOIN (SELECT name FROM teams GROUP BY name HAVING COUNT(*) > 1) d ON d.name = t.name;
UPDATE teams t JOIN teams_217_names n ON n.team_id = t.team_id
SET t.name = CONCAT(LEFT(n.base, 191 - CHAR_LENGTH(n.suffix)), n.suffix)
WHERE n.suffix <> '';

-- A renamed (or cut) name may still meet another name. Every team whose name is still shared
-- gets the tail ' #<its team_id>', and so does every team whose name already ends with
-- ' #<another team's id>' (the only names a tail could meet). After this no two names are
-- equal: two names with a tail end with different ids, and a name that was left alone cannot
-- equal one with a tail because it does not end with ' #<another team's id>'.
-- (Team ids are server-made 'team_<hex>' values; the rule relies on ids holding no '#'.)
CREATE TABLE teams_217_clash (team_id VARCHAR(191) NOT NULL PRIMARY KEY);
INSERT INTO teams_217_clash (team_id)
SELECT t.team_id FROM teams t
JOIN (SELECT name FROM teams GROUP BY name HAVING COUNT(*) > 1) d ON d.name = t.name;
UPDATE teams_217_names n JOIN teams_217_clash c ON c.team_id = n.team_id
SET n.tail = CONCAT(' #', n.team_id);
UPDATE teams_217_names n
JOIN teams a ON a.team_id = n.team_id
JOIN teams b ON b.team_id <> a.team_id
    AND RIGHT(a.name, CHAR_LENGTH(b.team_id) + 2) = CONCAT(' #', b.team_id)
SET n.tail = CONCAT(' #', n.team_id)
WHERE (SELECT COUNT(*) FROM teams_217_clash) > 0;
UPDATE teams t JOIN teams_217_names n ON n.team_id = t.team_id
SET t.name = CONCAT(LEFT(n.base, GREATEST(191 - CHAR_LENGTH(n.suffix) - CHAR_LENGTH(n.tail), 0)),
                    n.suffix, n.tail)
WHERE n.tail <> '';
DROP TABLE teams_217_clash;
DROP TABLE teams_217_names;
CREATE UNIQUE INDEX ux_teams_name ON teams(name);
