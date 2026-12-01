-- 219_commit_reflections.sql — flowgate.v02test.0099 (F99-2): commit reflections (반영결과).
-- One row per (card, commit) and one row per changed file of that commit. The before / after bytes are
-- stored once per sha256 in the project storage (work/_commit_reflections), never in these tables.
-- Insert-only: no code path updates or deletes these rows.
--   commit_reflections.node_key    the card ('' = a Flow-level commit no card owns, e.g. a chat outside a card)
--   commit_reflections.status      recorded | unrecorded (the reflection could not be written; error_code says why)
--   commit_reflection_files.*_sha256  NULL = no content on that side (A: before, D: after)
--   commit_reflection_files.path      the path for display (UTF-8; bytes that are not UTF-8 escaped as \xNN)
--   commit_reflection_files.path_b64  the path's exact Git bytes, base64 (the file identity: display paths may collide)
BEGIN;

CREATE TABLE IF NOT EXISTS commit_reflections (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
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
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    reflection_id  INTEGER NOT NULL REFERENCES commit_reflections(id),
    path           TEXT    NOT NULL,
    path_b64       TEXT    NOT NULL,
    change_type    TEXT    NOT NULL CHECK (change_type IN ('M', 'A', 'D')),
    before_sha256  TEXT,
    before_size    INTEGER,
    after_sha256   TEXT,
    after_size     INTEGER,
    is_binary      INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_commit_reflection_files_reflection ON commit_reflection_files(reflection_id);

COMMIT;

-- ── DOWN (rollback) ──────────────────────────────────────────────────────────
-- DROP TABLE IF EXISTS commit_reflection_files;
-- DROP TABLE IF EXISTS commit_reflections;
-- ── END DOWN ─────────────────────────────────────────────────────────────────
