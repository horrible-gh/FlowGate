from pathlib import Path

import pytest

from flowgate.infra.storage import paths


def test_environment_variable_sets_the_storage_root(storage_root):
    assert paths.get_storage_root() == storage_root
    assert paths.resolve_storage_root() == (storage_root, "env")


def test_storage_root_is_created_on_request(tmp_path, monkeypatch):
    root = tmp_path / "fresh" / "root"
    monkeypatch.setenv("FLOWGATE_STORAGE_DIR", str(root))
    assert not root.exists()
    assert paths.get_storage_root(create=True) == root
    assert root.is_dir()


def test_describe_reports_the_environment_override(storage_root):
    info = paths.describe_storage_root()
    assert info["effective_source"] == "env" and info["env_override"] is True
    assert info["effective_value"] == str(storage_root)


def test_document_folders_follow_the_layout(tmp_path):
    root = tmp_path
    assert paths.project_root("p1", root) == root / "documents" / "p1" / "main"
    assert paths.project_root("p1", root, branch="dev") == root / "documents" / "p1" / "dev"
    assert paths.module_path("p1", "mod", root) == root / "documents" / "p1" / "main" / "mod"
    assert paths.module_path("p1", "", root).name == "none"
    assert paths.group_path("p1", "flowgate.mod.0144", root, "mod") == root / "documents/p1/main/mod/0144"
    assert paths.subgroup_path("p1", "g.m.0144", "g.m.0003", root, "m") == root / "documents/p1/main/m/0144/0003"
    assert paths.document_path("p1", "g.m.0144", "0052-TR", "report.md", None, root, "m") == \
        root / "documents/p1/main/m/0144/0052-TR_report.md"
    assert paths.document_path("p1", "g.m.0144", "0052-TR", "r.md", "g.m.0003", root, "m") == \
        root / "documents/p1/main/m/0144/0003/0052-TR_r.md"


@pytest.mark.parametrize("branch, folder", [
    ("main", "branches/main"),
    ("feature/v0.2.0", "branches/feature/v0.2.0"),
    ("fg/flow/v02test/0168", "flows/v02test/0168/flow"),
    ("fg/line/v02test/0168/02", "flows/v02test/0168/line/02"),
    ("flowgate_v02test_0149", "flows/flowgate_v02test/0149/flow"),
    ("flowgate_v02test_0149_02", "flows/flowgate_v02test/0149/line/02"),
])
def test_source_root_puts_flow_and_line_branches_apart_from_the_other_branches(storage_root, branch, folder):
    assert paths.src_root("proj", branch) == storage_root / "src" / "proj" / folder


@pytest.mark.parametrize("branch", [
    "fg/flow/v02test", "fg/flow/v02test/0168/x", "fg/line/v02test/0168", "fg/line/v02test/0168/02/x",
    "fg/other/v02test/0168", "release_12", "flowgate_v02test_0149_002", "team/x_0149",
])
def test_source_root_of_any_other_branch_name_is_under_branches(storage_root, branch):
    assert paths.src_root("proj", branch) == storage_root / "src" / "proj" / "branches" / branch


def test_source_root_defaults_to_the_main_branch(storage_root):
    assert paths.src_root("proj") == storage_root / "src" / "proj" / "branches" / "main"


@pytest.mark.parametrize("branch", [
    "fg/flow/v02test/0186", "fg/line/v02test/0186/01", "fg/line/v02test/0186/02",
])
def test_a_flow_and_its_lines_share_one_work_folder_next_to_their_worktrees(storage_root, branch):
    work = paths.flow_work_dir("proj", branch)

    assert work == storage_root / "src" / "proj" / "flows" / "v02test" / "0186" / "work"
    assert work.parent == paths.src_root("proj", "fg/flow/v02test/0186").parent
    assert paths.flow_of_branch(branch) == ("v02test", "0186")


@pytest.mark.parametrize("branch, expected", [
    ("flowgate_v02test_0149", "flows/flowgate_v02test/0149/work"),
    ("flowgate_v02test_0149_02", "flows/flowgate_v02test/0149/work"),
])
def test_an_older_flow_name_takes_its_module_and_number_like_the_source_root(storage_root, branch, expected):
    assert paths.flow_work_dir("proj", branch) == storage_root / "src" / "proj" / expected


@pytest.mark.parametrize("branch", ["main", "feature/v0.2.0", "fg/flow/v02test", "fg/line/v02test/0168", "release_12", ""])
def test_a_branch_that_is_not_a_flow_or_line_has_no_work_folder(storage_root, branch):
    assert paths.flow_work_dir("proj", branch) is None
    assert paths.flow_of_branch(branch) is None


@pytest.mark.parametrize("value, expected", [
    ("/data/fg/${FLOWGATE_GROUP}/${FLOWGATE_FLOW_NUMBER}/work", "/data/fg/v02test/0186/work"),
    ("${FLOWGATE_STORAGE_ROOT}/x/${FLOWGATE_FLOWS_BASE}/work", "{root}/x/src/proj/flows/work"),
    ("/fixed/work", "/fixed/work"),
    ("/keep/${HOME}/${FLOWGATE_UNKNOWN}/work", "/keep/${HOME}/${FLOWGATE_UNKNOWN}/work"),
])
def test_a_set_value_has_its_variables_replaced_and_other_text_kept(storage_root, value, expected):
    work = paths.expand_flow_work_dir(value, "proj", "v02test", "0186")

    assert work == Path(expected.replace("{root}", str(storage_root)))


def test_the_default_value_names_the_work_folder_with_the_four_variables():
    assert paths.DEFAULT_FLOW_WORK_DIR == (
        "${FLOWGATE_STORAGE_ROOT}/${FLOWGATE_FLOWS_BASE}/${FLOWGATE_GROUP}/${FLOWGATE_FLOW_NUMBER}/work")


@pytest.mark.parametrize("group_id, expected", [("a.b.0144", "0144"), ("a-b-12", "12"), ("plain", "plain"), ("", "")])
def test_group_dir_name_uses_the_last_segment(group_id, expected):
    assert paths.group_dir_name(group_id) == expected


def test_project_dir_name_replaces_unsafe_characters():
    assert paths.project_dir_name("my project/x") == "my_project_x"
    assert paths.project_dir_name("한글-1") == "한글-1"


def test_inside_storage_path_is_stored_relative(storage_root):
    inside = storage_root / "documents" / "p" / "main" / "a.md"
    assert paths.to_storage_relative(inside) == "documents/p/main/a.md"


def test_relative_path_is_stored_unchanged(storage_root):
    assert paths.to_storage_relative("documents\\p\\a.md") == "documents/p/a.md"


def test_path_outside_storage_is_kept_absolute(storage_root, tmp_path_factory):
    outside = tmp_path_factory.mktemp("elsewhere") / "a.md"
    assert paths.to_storage_relative(outside) == outside.resolve().as_posix()


def test_stored_relative_path_resolves_to_existing_file(storage_root):
    target = storage_root / "documents" / "p" / "main" / "a.md"
    target.parent.mkdir(parents=True)
    target.write_text("x")
    assert paths.resolve_storage_path("documents/p/main/a.md", "p") == target.resolve()
    assert paths.locate_storage_path("documents/p/main/a.md", "p") == (target.resolve(), "readable")


def test_legacy_storage_prefix_resolves_under_the_root(storage_root):
    target = storage_root / "documents" / "p" / "main" / "a.md"
    target.parent.mkdir(parents=True)
    target.write_text("x")
    assert paths.resolve_storage_path("/storage/documents/p/main/a.md") == target.resolve()


def test_branch_segment_drift_is_absorbed(storage_root):
    target = storage_root / "documents" / "p" / "main" / "a.md"
    target.parent.mkdir(parents=True)
    target.write_text("x")
    assert paths.resolve_storage_path("documents/p/a.md", "p", "main") == target.resolve()


def test_missing_file_inside_storage_is_not_found(storage_root):
    assert paths.locate_storage_path("documents/p/main/none.md", "p") == (None, "file_not_found")


def test_existing_file_outside_the_jail_is_unresolved(storage_root, tmp_path_factory):
    outside = tmp_path_factory.mktemp("outside") / "secret.md"
    outside.write_text("x")
    assert paths.locate_storage_path(str(outside)) == (None, "path_unresolved")
    assert paths.resolve_storage_path(str(outside)) is None


def test_empty_stored_path_resolves_to_nothing(storage_root):
    assert paths.locate_storage_path("") == (None, "path_unresolved")
    assert list(paths.storage_path_candidates("")) == []


def test_jail_accepts_storage_and_refuses_outside(storage_root, tmp_path_factory):
    assert paths.within_allowed_roots(storage_root / "x" / "y.md") is True
    assert paths.within_allowed_roots(tmp_path_factory.mktemp("o") / "y.md") is False


def test_jail_accepts_the_default_folders_of_test_report_originals_only(storage_root):
    base = Path(paths.__file__).resolve().parents[4] / "_documents" / "FlowGate"

    assert paths.within_allowed_roots(base / "90_test_reports" / "a.md") is True
    assert paths.within_allowed_roots(base / "98_archive" / "90_test_reports" / "a.md") is True
    assert paths.within_allowed_roots(base / "98_archive" / "a.md") is False
    assert paths.within_allowed_roots(base / "a.md") is False


def test_storage_directory_resolves_without_existing(storage_root):
    assert paths.resolve_storage_dir("scratch/t1") == (storage_root / "scratch" / "t1").resolve()
    assert paths.resolve_storage_dir("") is None
    absolute = Path(storage_root).parent / "abs"
    assert paths.resolve_storage_dir(str(absolute)) == absolute.resolve()
