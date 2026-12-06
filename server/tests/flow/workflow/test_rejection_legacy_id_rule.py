"""The id a rejection item gets when it has none yet (``legacy_rejection_id``): the rule the migration backfill uses, so an
id made here and an id made by the backfill for the same item agree."""
import pytest

from flowgate.flow.workflow.pipeline.rejection_identity import legacy_rejection_id

NO_DIGITS = "0" * 14


def test_legacy_id_keeps_the_digits_of_the_rejection_time_and_the_index():
    assert legacy_rejection_id("2026-05-01T09:08:07Z", 3) == "rej_legacy_20260501090807_3"


@pytest.mark.parametrize("rejected_at,digits", [
    ("", NO_DIGITS),
    (None, NO_DIGITS),
    ("2026", "2026" + "0" * 10),
])
def test_legacy_id_pads_a_short_or_missing_time_to_fourteen_digits(rejected_at, digits):
    assert legacy_rejection_id(rejected_at, 0) == f"rej_legacy_{digits}_0"


def test_legacy_ids_of_the_items_of_one_history_differ_by_their_index():
    ids = {legacy_rejection_id("2026-05-01T09:08:07Z", index) for index in range(3)}

    assert len(ids) == 3
