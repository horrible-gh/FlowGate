-- 219_commit_reflections.sql  (postgres)
-- flowgate.v02test.0099 (F99-2): commit reflections (반영결과). See the sqlite file.
BEGIN;

CREATE TABLE IF NOT EXISTS commit_reflections (
    id           SERIAL  PRIMARY KEY,
    project_id   TEXT    NOT NULL,
    group_id     TEXT    NOT NULL,
    node_key     TEXT    NOT NULL DEFAULT '',
    commit_sha   TEXT    NOT NULL,
    parent_sha   TEXT,
    commit_kind  TEXT    NOT NULL CHECK (commit_kind IN ('work', 'merge', 'conflict_resolution', 'revert')),
    status       TEXT    NOT NULL CHECK (status IN ('recorded', 'unrecorded')),
    error_code   TEXT,
    subject      TEXT,
    doc_id       TEXT,
    attempt_id   TEXT,
    file_count   INTEGER NOT NULL DEFAULT 0,
    created_at   TEXT    NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_commit_reflections_card_commit ON commit_reflections(group_id, node_key, commit_sha);

CREATE TABLE IF NOT EXISTS commit_reflection_files (
    id             SERIAL  PRIMARY KEY,
    reflection_id  INTEGER NOT NULL REFERENCES commit_reflections(id),
    path           TEXT    NOT NULL,
    path_b64       TEXT    NOT NULL,
    change_type    TEXT    NOT NULL CHECK (change_type IN ('M', 'A', 'D')),
    before_sha256  TEXT,
    before_size    BIGINT,
    after_sha256   TEXT,
    after_size     BIGINT,
    is_binary      INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_commit_reflection_files_reflection ON commit_reflection_files(reflection_id);

COMMIT;

-- ── DOWN (rollback) ──────────────────────────────────────────────────────────
-- DROP TABLE IF EXISTS commit_reflection_files;
-- DROP TABLE IF EXISTS commit_reflections;
-- ── END DOWN ─────────────────────────────────────────────────────────────────
