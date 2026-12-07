"""AI evaluation runs and AI groups on the latest schema: the rules migration 124 declared still refuse bad rows.

Every test works in its own project of one database per file, so a row one test keeps never reaches another.
"""
import pytest

from testkit import db as testdb
from testkit.seed import migrations_ai_evaluation as rows
from testkit.seed import migrations_probe as probe

RUNS = "ai_evaluation_runs"


@pytest.fixture(scope="module")
def database(latest_sqlite_file, tmp_path_factory):
    with probe.latest_scratch(testdb.db_kind(), tmp_path_factory.mktemp("ai-evaluation"), latest_sqlite_file) as scratch:
        scratch.add_project("p_checks")
        yield scratch


def test_well_formed_run_is_accepted(database):
    row = rows.evaluation_row("p_checks", "e_good", 1, active_dedupe_key=rows.DEDUPE_KEY)

    assert probe.is_refused(database, RUNS, row, ("evaluation_id",)) is False


@pytest.mark.parametrize("over", [{"subject_fingerprint": "short"}, {"project_run_seq": 0},
                                  {"active_dedupe_key": "short"}],
                         ids=["short-fingerprint", "zero-sequence", "short-dedupe-key"])
def test_run_with_a_malformed_value_is_refused(database, over):
    row = rows.evaluation_row("p_checks", "e_bad", 2, **over)

    assert probe.is_refused(database, RUNS, row, ("evaluation_id",)) is True


def test_two_runs_cannot_share_an_active_dedupe_key(database):
    database.add_project("p_dedupe")
    probe.insert_row(database, RUNS, rows.evaluation_row("p_dedupe", "e1", 1, active_dedupe_key=rows.DEDUPE_KEY))

    with pytest.raises(database.rejection):
        probe.insert_row(database, RUNS, rows.evaluation_row("p_dedupe", "e2", 2, active_dedupe_key=rows.DEDUPE_KEY))

    assert probe.count_rows(database, RUNS, project_id="p_dedupe") == 1


def test_runs_follow_their_project_when_it_is_deleted(database):
    database.add_project("p_cascade")
    probe.insert_row(database, RUNS, rows.evaluation_row("p_cascade", "e_cascade", 1))

    database.delete_project("p_cascade")

    assert probe.count_rows(database, RUNS, project_id="p_cascade") == 0


def test_ai_group_name_hash_must_be_64_characters(database):
    row = rows.group_row("g_short_hash", name_key_hash="short")

    assert probe.is_refused(database, "ai_groups", row, ("ai_group_id",)) is True


def test_two_ai_groups_of_one_owner_cannot_share_a_name_hash(database):
    probe.insert_row(database, "ai_groups", rows.group_row("g_first"))

    with pytest.raises(database.rejection):
        probe.insert_row(database, "ai_groups", rows.group_row("g_second"))

    assert probe.count_rows(database, "ai_groups", ai_group_id="g_second") == 0


PAUSED = "ai_invoke_paused_chains"
INVOKE_RUNS = "ai_invoke_runs"
RUN_COLUMNS = ("requested_ai_group_id",)
PAUSED_COLUMNS = ("requested_ai_group_id", "continuation_reworker_provider_id")


def test_paused_chain_keeps_the_requested_group_and_reworker_it_was_written_with(database):
    ids = rows.add_pause_parents(database, "chain")
    row = rows.paused_chain_row(ids, requested_ai_group_id=ids["ai_group"],
                                continuation_reworker_provider_id=ids["reworker"])

    probe.insert_row(database, PAUSED, row)

    assert rows.stored_columns(database, PAUSED, "group_id", ids["group"], PAUSED_COLUMNS) == {
        "requested_ai_group_id": ids["ai_group"], "continuation_reworker_provider_id": ids["reworker"]}


def test_paused_chain_without_a_requested_group_or_reworker_reads_back_null(database):
    ids = rows.add_pause_parents(database, "plain")

    probe.insert_row(database, PAUSED, rows.paused_chain_row(ids))

    assert rows.stored_columns(database, PAUSED, "group_id", ids["group"], PAUSED_COLUMNS) == {
        "requested_ai_group_id": None, "continuation_reworker_provider_id": None}


def test_finished_run_keeps_the_ai_group_it_was_started_with(database):
    ids = rows.add_pause_parents(database, "runs")
    with_group = rows.invoke_run_row(ids, "r_with", requested_ai_group_id=ids["ai_group"])
    probe.insert_row(database, INVOKE_RUNS, with_group)
    probe.insert_row(database, INVOKE_RUNS, rows.invoke_run_row(ids, "r_without"))

    assert rows.stored_columns(database, INVOKE_RUNS, "run_id", "r_with", RUN_COLUMNS) == {
        "requested_ai_group_id": ids["ai_group"]}
    assert rows.stored_columns(database, INVOKE_RUNS, "run_id", "r_without", RUN_COLUMNS) == {
        "requested_ai_group_id": None}
