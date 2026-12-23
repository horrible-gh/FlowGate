-- 248_test_scenario_approval_all_judged.sql (sqlite)
-- the review AI ended without its verdict after every case had been judged, and the server approved the card. Its
-- approval snapshot is 'all_judged', told apart from 'review_pass' (a review verdict) and 'no_review' (no review).
-- test_scenario_approvals accepts the new kind (table rebuild: SQLite cannot alter a CHECK), every row kept.
PRAGMA foreign_keys=OFF;
BEGIN;

DROP TABLE IF EXISTS test_scenario_approvals_new;
CREATE TABLE test_scenario_approvals_new (
    snapshot_id    TEXT    PRIMARY KEY,
    scenario_id    TEXT    NOT NULL REFERENCES test_scenarios(scenario_id),
    change_seq     INTEGER NOT NULL CHECK (change_seq >= 0),
    approval_kind  TEXT    NOT NULL CHECK (approval_kind IN ('review_pass', 'review_exhausted_continue', 'no_review',
                                                             'all_judged', 'human', 'migrated')),
    cases          TEXT    NOT NULL,
    approved_by    TEXT,
    approved_at    TEXT    NOT NULL
);
INSERT INTO test_scenario_approvals_new (snapshot_id, scenario_id, change_seq, approval_kind, cases, approved_by,
                                         approved_at)
    SELECT snapshot_id, scenario_id, change_seq, approval_kind, cases, approved_by, approved_at
    FROM test_scenario_approvals;
DROP TABLE test_scenario_approvals;
ALTER TABLE test_scenario_approvals_new RENAME TO test_scenario_approvals;
CREATE INDEX IF NOT EXISTS idx_test_scenario_approvals_scenario ON test_scenario_approvals(scenario_id, approved_at);

COMMIT;
PRAGMA foreign_keys=ON;

-- ── DOWN (rollback) ──────────────────────────────────────────────────────────
-- the same rebuild with the CHECK of 245 (no 'all_judged' row may remain)
-- ── END DOWN ─────────────────────────────────────────────────────────────────
