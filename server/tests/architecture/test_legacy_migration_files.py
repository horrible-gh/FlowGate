"""The migration files of the previous method are frozen: ``sql/migrations/legacy_files.txt`` names every one."""
import hashlib
from pathlib import Path

import pytest

from testkit.seed.migrations import DIALECTS, MIGRATIONS_ROOT

LIST = "legacy_files.txt"
ADVICE = "make a new database change in server/ with: python tools/new_db_revision.py <english_name>"


def digest(path: Path) -> str:
    # A checkout on Windows may have other line ends.
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def old_files(root: Path) -> dict:
    return {f"{kind}/{path.name}": digest(path) for kind in DIALECTS for path in (root / kind).glob("*.sql")}


def listed_files(root: Path) -> dict:
    rows = [line.split("  ") for line in (root / LIST).read_text(encoding="utf-8").splitlines()]
    listed = {name: content for content, name in rows}
    assert len(listed) == len(rows), f"{LIST} names a file twice"
    return listed


def changes(root: Path) -> list:
    """What differs between the three folders under ``root`` and the list next to them."""
    found, listed = old_files(root), listed_files(root)
    return [*(f"added: {name}" for name in sorted(found.keys() - listed.keys())),
            *(f"removed: {name}" for name in sorted(listed.keys() - found.keys())),
            *(f"changed: {name}" for name in sorted(found.keys() & listed.keys()) if found[name] != listed[name])]


def check(root: Path) -> None:
    if problems := changes(root):
        pytest.fail("\n".join([f"the old migration files are not those of {LIST}:", *problems, ADVICE]), pytrace=False)


@pytest.fixture
def frozen(tmp_path):
    """Three folders of two files each, with their list."""
    for kind in DIALECTS:
        (tmp_path / kind).mkdir()
        for name in ("001_a.sql", "002_b.sql"):
            (tmp_path / kind / name).write_bytes(f"-- {kind}\nSELECT '{name}';\n".encode())
    (tmp_path / LIST).write_text("".join(f"{content}  {name}\n" for name, content in old_files(tmp_path).items()),
                                 encoding="utf-8")
    return tmp_path


def test_old_folders_hold_exactly_the_listed_files():
    check(MIGRATIONS_ROOT)


def test_list_names_files_of_every_folder():
    assert {name.split("/")[0] for name in listed_files(MIGRATIONS_ROOT)} == set(DIALECTS)


def test_unchanged_folders_pass(frozen):
    check(frozen)


@pytest.mark.parametrize("kind", DIALECTS)
@pytest.mark.parametrize("change, problem", [
    (lambda folder: (folder / "003_c.sql").write_bytes(b"SELECT 3;\n"), "added: {}/003_c.sql"),
    (lambda folder: (folder / "001_a.sql").unlink(), "removed: {}/001_a.sql"),
    (lambda folder: (folder / "002_b.sql").write_bytes(b"SELECT 2;\n"), "changed: {}/002_b.sql"),
], ids=["added", "removed", "changed"])
def test_one_change_fails_with_the_file_and_the_way_to_make_a_change(frozen, kind, change, problem):
    change(frozen / kind)

    with pytest.raises(pytest.fail.Exception) as raised:
        check(frozen)

    assert str(raised.value).splitlines()[1:] == [problem.format(kind), ADVICE]


@pytest.mark.parametrize("kind", DIALECTS)
def test_other_line_ends_are_no_change(frozen, kind):
    path = frozen / kind / "001_a.sql"
    path.write_bytes(path.read_bytes().replace(b"\n", b"\r\n"))

    check(frozen)


def test_file_listed_twice_is_reported(frozen):
    rows = (frozen / LIST).read_text(encoding="utf-8")
    (frozen / LIST).write_text(rows + rows.splitlines()[0] + "\n", encoding="utf-8")

    with pytest.raises(AssertionError, match="names a file twice"):
        check(frozen)
