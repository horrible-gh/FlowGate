"""Document number reservation: two connections that read the same counter value never get the same number."""
import pytest

from testkit import db as testdb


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


def test_a_counter_created_by_another_connection_leaves_the_open_transaction_usable(flow, store):
    from flowgate.workspace.project.numbering import service

    key = (flow["project_id"], "none", flow["group_id"], "", "", "__doc__")

    with store.transaction():
        created = service._insert_counter(store, key, 4)
        repeated = service._insert_counter(store, key, 9)
        code = service.reserve_document(group_id=flow["group_id"], doc_type="T")

    assert (created, repeated) == (True, False)
    assert code == "0005-T"
