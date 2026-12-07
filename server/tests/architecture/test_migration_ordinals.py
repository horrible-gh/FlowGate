"""Migration ordinals: a new migration file never takes an ordinal another file of its engine already has.

The migrator applies ``sql/migrations/<engine>/*.sql`` in name order. When two parallel changes take the same number
(``089_a.sql`` and ``089_b.sql``) their order falls to the rest of the name; a file that arrives second takes a letter
instead (``089a_``). The files that share an ordinal today are listed one per line in
``allowlist/structure/restored/migration_shared_ordinals.txt`` as ``<engine>/<file name><TAB>1`` and the list only
shrinks, so a new file on a shared ordinal is reported even when a listed file of that ordinal was removed.
"""
import re
from collections import defaultdict

from testkit.seed.migrations import DIALECTS, migration_files

LIST = "restored/migration_shared_ordinals"
ORDINAL = re.compile(r"^(\d{3}[a-z]?)_")


def shared_ordinals(names_by_engine: dict) -> dict:
    """``{"<engine>/<file name>": 1}`` for every file whose ordinal another file of its engine also carries."""
    found = {}
    for engine, names in names_by_engine.items():
        by_ordinal = defaultdict(list)
        for name in names:
            match = ORDINAL.match(name)
            if match:
                by_ordinal[match.group(1)].append(name)
        found.update({f"{engine}/{name}": 1 for files in by_ordinal.values() if len(files) > 1 for name in files})
    return found


def test_no_new_file_takes_an_ordinal_another_file_of_its_engine_has(ratchet):
    names = {engine: [path.name for path in migration_files(engine)] for engine in DIALECTS}

    assert all(len(files) > 100 for files in names.values())
    ratchet.check(LIST, shared_ordinals(names))


def test_shared_ordinal_is_counted_per_engine():
    names = {"sqlite": ["089_a.sql", "089_b.sql", "089_c.sql", "090_d.sql"], "mysql": ["089_a.sql", "090_d.sql"]}

    assert shared_ordinals(names) == {"sqlite/089_a.sql": 1, "sqlite/089_b.sql": 1, "sqlite/089_c.sql": 1}


def test_letter_after_the_number_is_an_ordinal_of_its_own():
    names = {"postgres": ["089_a.sql", "089a_b.sql", "089b_c.sql"]}

    assert shared_ordinals(names) == {}


def test_two_files_with_one_lettered_ordinal_are_reported():
    names = {"postgres": ["089a_b.sql", "089a_c.sql", "notes.sql"]}

    assert shared_ordinals(names) == {"postgres/089a_b.sql": 1, "postgres/089a_c.sql": 1}


def test_new_file_replacing_a_listed_file_on_its_ordinal_is_reported(tmp_path, ratchet):
    listed = tmp_path / f"{LIST}.txt"
    listed.parent.mkdir(parents=True)
    listed.write_text("sqlite/089_a.sql\t1\nsqlite/089_b.sql\t1\n", encoding="utf-8")
    found = shared_ordinals({"sqlite": ["089_a.sql", "089_c.sql"]})

    assert type(ratchet)(tmp_path).problems(LIST, found) == ["+ sqlite/089_c.sql\t1", "- sqlite/089_b.sql"]


def test_listed_files_left_alone_on_their_ordinal_must_be_removed(tmp_path, ratchet):
    listed = tmp_path / f"{LIST}.txt"
    listed.parent.mkdir(parents=True)
    listed.write_text("sqlite/089_a.sql\t1\nsqlite/089_b.sql\t1\n", encoding="utf-8")
    found = shared_ordinals({"sqlite": ["089_a.sql"]})

    assert type(ratchet)(tmp_path).problems(LIST, found) == ["- sqlite/089_a.sql", "- sqlite/089_b.sql"]
