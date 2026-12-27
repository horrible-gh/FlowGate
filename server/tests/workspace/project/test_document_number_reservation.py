"""Document number reservation: two connections that read the same counter value never get the same number."""
import pytest

from testkit import db as testdb
from testkit.fakes import infra_db

CHANGED = (1020, "Record has changed since last read in table 'id_counter'")


def reserve(flow):
    from flowgate.workspace.project.numbering import service

    return service.reserve_document(group_id=flow["group_id"], doc_type="T", module=flow.get("module") or "none")


def numbers(codes):
    return sorted(int(code.split("-")[0]) for code in codes)


@pytest.mark.parametrize("counter_exists", [True, False], ids=["existing-counter", "first-number"])
def test_two_connections_that_read_the_same_value_get_consecutive_numbers(flow, two_processes, counter_exists):
    before = numbers([reserve(flow)])[0] if counter_exists else 0

    codes = two_processes(lambda: reserve(flow), meetings=2)

    assert numbers(codes) == [before + 1, before + 2]
    assert numbers([reserve(flow)]) == [before + 3]


# In a transaction the second INSERT waits for the first commit, so without a counter row only the first read is shared.
@pytest.mark.parametrize("counter_exists, meetings", [(True, 2), (False, 1)], ids=["existing-counter", "first-number"])
def test_two_open_transactions_that_read_the_same_value_both_commit_their_own_number(
        flow, two_processes, counter_exists, meetings):
    if testdb.db_kind() == "sqlite":
        pytest.skip("SQLite refuses the write of a transaction whose read is outdated; needs --db=postgres or mysql")
    from flowgate.infra.db.connection import get_store

    before = numbers([reserve(flow)])[0] if counter_exists else 0

    def reserve_in_transaction():
        with get_store().transaction():
            return reserve(flow)

    codes = two_processes(reserve_in_transaction, meetings=meetings)

    assert numbers(codes) == [before + 1, before + 2]


def test_a_reservation_mariadb_gave_up_starts_over_and_skips_no_number(flow, store):
    before = numbers([reserve(flow)])[0]

    with infra_db.mysql_rules(store):
        refused = infra_db.refuse_in_driver(store, "UPDATE id_counter", *CHANGED, times=2)
        code = reserve(flow)

    assert len(refused) == 2
    assert numbers([code, reserve(flow)]) == [before + 1, before + 2]


def test_a_reservation_that_keeps_being_given_up_is_raised_and_takes_no_number(flow, store):
    from flowgate.infra.db import conflicts

    before = numbers([reserve(flow)])[0]

    with infra_db.mysql_rules(store):
        refused = infra_db.refuse_in_driver(store, "UPDATE id_counter", *CHANGED, times=conflicts.TRANSACTION_ATTEMPTS)
        with pytest.raises(Exception, match="Record has changed"):
            reserve(flow)

    assert len(refused) == conflicts.TRANSACTION_ATTEMPTS
    assert numbers([reserve(flow)]) == [before + 1]


def test_a_reservation_in_a_callers_transaction_locks_the_latest_row_and_rolls_back_with_it(flow, store):
    before = numbers([reserve(flow)])[0]

    with infra_db.mysql_rules(store) as sent:
        with pytest.raises(LookupError), store.transaction():
            assert numbers([reserve(flow)]) == [before + 1]
            raise LookupError

    settings = [text for text in sent if text.startswith("SET SESSION")]
    counted = [text.startswith("UPDATE id_counter") for text in sent].index(True)
    assert settings == ["SET SESSION innodb_snapshot_isolation = OFF", "SET SESSION innodb_snapshot_isolation = ON"]
    assert sent.index(settings[0]) < counted < sent.index(settings[1])
    assert numbers([reserve(flow)]) == [before + 1]


def test_the_connection_gets_its_setting_back_when_the_reservation_fails(flow, store):
    with infra_db.mysql_rules(store) as sent, pytest.raises(ValueError), store.transaction():
        from flowgate.infra.db.conflicts import locking_reads_see_latest

        with locking_reads_see_latest():
            raise ValueError

    assert sent[-1] == "SET SESSION innodb_snapshot_isolation = ON"


def test_a_counter_created_by_another_connection_leaves_the_open_transaction_usable(flow, store):
    from flowgate.workspace.project.numbering import service

    key = (flow["project_id"], "none", flow["group_id"], "", "", "__doc__")

    with store.transaction():
        created = service._insert_counter(store, key, 4)
        repeated = service._insert_counter(store, key, 9)
        code = service.reserve_document(group_id=flow["group_id"], doc_type="T")

    assert (created, repeated) == (True, False)
    assert code == "0005-T"
