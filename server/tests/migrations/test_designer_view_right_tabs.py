"""Right-hand tab columns of the Designer view row (migration 228): a row saved earlier takes the defaults."""
from testkit import db as testdb
from testkit.seed import migrations as migration_seed
from testkit.seed import migrations_designer_view as view


def test_a_row_saved_before_the_upgrade_keeps_its_values_and_takes_the_tab_defaults(tmp_path):
    with migration_seed.upgraded_with_rows(testdb.db_kind(), tmp_path, view.RIGHT_TABS_FILE,
                                           view.seed_view_row) as scratch:
        row = view.view_row(scratch)

    assert row == {**view.SAVED, "right_tab_order": "conversation,palette,git,file", "right_tab_floating": "file"}
