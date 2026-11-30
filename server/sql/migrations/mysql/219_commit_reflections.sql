-- 219_commit_reflections.sql  (mysql)
-- flowgate.v02test.0099 (F99-2): commit reflections (반영결과). See the sqlite file.
-- MySQL has no CREATE INDEX IF NOT EXISTS, so the indexes are declared inside CREATE TABLE IF NOT EXISTS
-- (same names and columns as the other dialects).

CREATE TABLE IF NOT EXISTS commit_reflections (
    id           INTEGER      NOT NULL AUTO_INCREMENT,
    project_id   VARCHAR(191) NOT NULL,
    group_id     VARCHAR(191) NOT NULL,
    node_key     VARCHAR(191) NOT NULL DEFAULT '',
    commit_sha   VARCHAR(64)  NOT NULL,
    parent_sha   VARCHAR(64)  NULL,
    commit_kind  VARCHAR(32)  NOT NULL,
    status       VARCHAR(16)  NOT NULL,
    error_code   VARCHAR(64)  NULL,
    subject      TEXT         NULL,
    doc_id       VARCHAR(191) NULL,
    attempt_id   VARCHAR(191) NULL,
    file_count   INTEGER      NOT NULL DEFAULT 0,
    created_at   VARCHAR(40)  NOT NULL,
    PRIMARY KEY (id),
    UNIQUE KEY ux_commit_reflections_card_commit (group_id, node_key, commit_sha),
    CONSTRAINT ck_commit_reflections_kind CHECK (commit_kind IN ('work', 'merge', 'conflict_resolution', 'revert')),
    CONSTRAINT ck_commit_reflections_status CHECK (status IN ('recorded', 'unrecorded'))
) ROW_FORMAT=DYNAMIC;

CREATE TABLE IF NOT EXISTS commit_reflection_files (
    id             INTEGER      NOT NULL AUTO_INCREMENT,
    reflection_id  INTEGER      NOT NULL,
    path           TEXT         NOT NULL,
    path_b64       TEXT         NOT NULL,
    change_type    VARCHAR(1)   NOT NULL,
    before_sha256  VARCHAR(64)  NULL,
    before_size    BIGINT       NULL,
    after_sha256   VARCHAR(64)  NULL,
    after_size     BIGINT       NULL,
    is_binary      INTEGER      NOT NULL DEFAULT 0,
    PRIMARY KEY (id),
    KEY idx_commit_reflection_files_reflection (reflection_id),
    CONSTRAINT ck_commit_reflection_files_change CHECK (change_type IN ('M', 'A', 'D')),
    CONSTRAINT fk_commit_reflection_files_reflection FOREIGN KEY (reflection_id) REFERENCES commit_reflections(id)
) ROW_FORMAT=DYNAMIC;

-- ── DOWN (rollback) ──────────────────────────────────────────────────────────
-- DROP TABLE IF EXISTS commit_reflection_files;
-- DROP TABLE IF EXISTS commit_reflections;
-- ── END DOWN ─────────────────────────────────────────────────────────────────
