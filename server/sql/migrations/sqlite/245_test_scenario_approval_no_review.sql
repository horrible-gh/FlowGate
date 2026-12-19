-- 245_test_scenario_approval_no_review.sql (sqlite)
-- flowgate.v02test.0198 (F198-8): a test card with no review approves its AI result as submitted. Its approval
-- snapshot is 'no_review', told apart from 'review_exhausted_continue' (the review count spent, then continued).
-- test_scenario_approvals accepts the new kind (table rebuild: SQLite cannot alter a CHECK), every row kept.
PRAGMA foreign_keys=OFF;
BEGIN;

DROP TABLE IF EXISTS test_scenario_approvals_new;
CREATE TABLE test_scenario_approvals_new (
    snapshot_id    TEXT    PRIMARY KEY,
    scenario_id    TEXT    NOT NULL REFERENCES test_scenarios(scenario_id),
    change_seq     INTEGER NOT NULL CHECK (change_seq >= 0),
    approval_kind  TEXT    NOT NULL CHECK (approval_kind IN ('review_pass', 'review_exhausted_continue', 'no_review',
                                                             'human', 'migrated')),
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
-- the same rebuild with the CHECK of 243 (no 'no_review' row may remain)
-- ── END DOWN ─────────────────────────────────────────────────────────────────
