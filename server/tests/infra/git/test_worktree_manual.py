import pytest

import config as server_settings  # noqa: F401  (importing it exports FLOWGATE_* values: load it before the env guard looks)
import flowgate  # noqa: F401
from flowgate.infra import db  # noqa: F401  (loaded first: the git modules import each other in a cycle)
from flowgate.delivery.gate.merge import review  # noqa: F401
from flowgate.delivery.gate.repository import git_integration
from flowgate.infra.git.credentials import GitServiceError
from flowgate.infra.git.worktree import manual
from testkit import seed
from testkit.seed import infra_git as seed_git
from testkit.seed.commit_styles import MESSAGE, SUBJECT

START = {"README.md": (None, "M", False), "notes.txt": (None, None, True)}
STAGED = {"README.md": ("M", None, False), "notes.txt": ("A", None, False)}


@pytest.fixture
def dirty(provisioned):
    """A slot with one edited tracked file and one new file, nothing staged."""
    (provisioned.path / "README.md").write_text("edited\n", encoding="utf-8")
    (provisioned.path / "notes.txt").write_text("notes\n", encoding="utf-8")
    return provisioned


def rows(slot) -> dict:
    files = manual.worktree_status(slot.group_id)["files"]
    return {f["path"]: (f["staged"], f["unstaged"], f["untracked"]) for f in files}


def refusal(call) -> GitServiceError:
    with pytest.raises(GitServiceError) as refused:
        call()
    return refused.value


def test_group_without_a_slot_reports_the_worktree_unavailable(integrated):
    status = manual.worktree_status(integrated.group_id)
    assert (status["worktree_available"], status["head"], status["files"]) == (False, None, [])
    assert [b["code"] for b in status["blockers"]] == ["worktree_unavailable"]


def test_project_without_git_integration_reports_git_inactive(store):
    project = seed.projects.create_project(seed.users.create_admin())
    group = seed.flows.create_flow(project, module=seed_git.MODULE)
    status = manual.worktree_status(group["group_id"])
    assert [b["code"] for b in status["blockers"]] == ["git_inactive"]


def test_clean_slot_has_no_change_and_no_blocker(provisioned):
    status = manual.worktree_status(provisioned.group_id)
    assert status["worktree_available"] is True
    assert status["branch"] == provisioned.branch
    assert status["head"] == provisioned.work("rev-parse", "HEAD")
    assert (status["files"], status["blockers"]) == ([], [])
    assert status["counts"]["changed"] == 0 and status["ownership"]["available"] is True


def test_edited_and_new_files_are_listed_with_their_state(dirty):
    status = manual.worktree_status(dirty.group_id)
    assert rows(dirty) == START
    counts = status["counts"]
    assert (counts["changed"], counts["unstaged"], counts["untracked"], counts["staged"]) == (2, 1, 1, 0)


@pytest.mark.parametrize("staged_before, action, kwargs, expected", [
    pytest.param(False, "stage", {"paths": ["notes.txt"]}, {**START, "notes.txt": ("A", None, False)}, id="stage-one-path"),
    pytest.param(False, "stage", {"all": True}, STAGED, id="stage-all"),
    pytest.param(True, "unstage", {"paths": ["README.md"]}, {**STAGED, "README.md": (None, "M", False)},
                 id="unstage-one-path"),
    pytest.param(True, "unstage", {"all": True}, START, id="unstage-all"),
])
def test_index_follows_stage_and_unstage(dirty, staged_before, action, kwargs, expected):
    if staged_before:
        manual.stage(dirty.group_id, all=True)
    getattr(manual, action)(dirty.group_id, **kwargs)
    assert rows(dirty) == expected


def test_commit_moves_head_by_exactly_the_staged_files(dirty):
    before = dirty.work("rev-parse", "HEAD")
    manual.stage(dirty.group_id, all=True)
    result = manual.commit(dirty.group_id, message="add notes")
    head = dirty.work("rev-parse", "HEAD")
    assert result["commit_sha"] == head != before
    assert dirty.work("rev-parse", "HEAD^") == before
    assert dirty.work("log", "-1", "--format=%s") == "add notes"
    assert sorted(result["committed_paths"]) == ["README.md", "notes.txt"]
    assert dirty.work("status", "--porcelain") == ""
    assert rows(dirty) == {}


def test_commit_message_with_a_line_break_becomes_one_subject_line(dirty):
    manual.stage(dirty.group_id, all=True)
    manual.commit(dirty.group_id, message="first\n  second")
    assert dirty.work("log", "-1", "--format=%s") == "first second"


def test_styled_message_is_committed_with_its_lines(dirty):
    manual.stage(dirty.group_id, all=True)
    result = manual.commit(dirty.group_id, message=f"{MESSAGE}\n", styled=True)
    assert dirty.work("log", "-1", "--format=%B").strip() == MESSAGE
    assert result["subject"] == SUBJECT


def test_styled_message_keeps_the_blank_lines_and_the_line_ends_git_would_clean(dirty):
    message = "subject\n\n\n\nfirst  \n \nlast  "
    manual.stage(dirty.group_id, all=True)
    manual.commit(dirty.group_id, message=message, styled=True)
    # The marks around it keep the ends of the message from being stripped with the output.
    assert dirty.work("log", "-1", "--format=[%B]") == f"[{message}\n]"


@pytest.mark.parametrize("message, code", [
    (" \n ", "commit_message_required"), ("가" * 201, "invalid_request"), ("가\n\n" + "나" * 5001, "invalid_request"),
    ("bell \x07", "invalid_request"), ("가\n\n나\v\n다", "invalid_request")])
def test_styled_message_is_refused_only_for_its_size_and_characters(dirty, message, code):
    before = dirty.work("rev-parse", "HEAD")
    manual.stage(dirty.group_id, all=True)
    error = refusal(lambda: manual.commit(dirty.group_id, message=message, styled=True))
    assert (error.status, error.code) == (422, code)
    assert dirty.work("rev-parse", "HEAD") == before


def test_commit_takes_only_what_is_staged(dirty):
    manual.stage(dirty.group_id, paths=["notes.txt"])
    result = manual.commit(dirty.group_id, message="add notes only")
    assert result["committed_paths"] == ["notes.txt"]
    assert rows(dirty) == {"README.md": (None, "M", False)}


def refuse_commit_without_staging(slot):
    return manual.commit(slot.group_id, message="m")


def refuse_blank_message(slot):
    manual.stage(slot.group_id, all=True)
    return manual.commit(slot.group_id, message="  ")


def refuse_too_long_message(slot):
    manual.stage(slot.group_id, all=True)
    return manual.commit(slot.group_id, message="x" * 5000)


def refuse_stale_index_token(slot):
    manual.stage(slot.group_id, all=True)
    return manual.commit(slot.group_id, message="m", index_token="stale")


def refuse_stale_worktree_token(slot):
    return manual.stage(slot.group_id, all=True, worktree_token="stale")


def refuse_unchanged_path(slot):
    return manual.stage(slot.group_id, paths=["unchanged.txt"])


def refuse_path_outside_the_tree(slot):
    return manual.stage(slot.group_id, paths=["../outside.txt"])


def refuse_paths_and_all(slot):
    return manual.stage(slot.group_id, paths=["notes.txt"], all=True)


def refuse_while_a_session_is_open(slot):
    seed_git.open_session(slot)
    return manual.stage(slot.group_id, all=True)


def refuse_while_the_group_is_merged(slot):
    git_integration.set_status(slot.group_id, "merged")
    return manual.stage(slot.group_id, all=True)


@pytest.mark.parametrize("attempt, status, code", [
    pytest.param(refuse_commit_without_staging, 422, "nothing_staged", id="nothing-staged"),
    pytest.param(refuse_blank_message, 422, "commit_message_required", id="blank-message"),
    pytest.param(refuse_too_long_message, 422, "invalid_request", id="message-too-long"),
    pytest.param(refuse_stale_index_token, 409, "worktree_changed", id="stale-index-token"),
    pytest.param(refuse_stale_worktree_token, 409, "worktree_changed", id="stale-worktree-token"),
    pytest.param(refuse_unchanged_path, 409, "path_protected", id="path-without-a-change"),
    pytest.param(refuse_path_outside_the_tree, 422, "invalid_request", id="path-outside-the-tree"),
    pytest.param(refuse_paths_and_all, 422, "invalid_request", id="paths-together-with-all"),
    pytest.param(refuse_while_a_session_is_open, 409, "invalid_state", id="session-open"),
    pytest.param(refuse_while_the_group_is_merged, 409, "invalid_state", id="group-already-merged"),
])
def test_refused_request_changes_nothing(dirty, attempt, status, code):
    head = dirty.work("rev-parse", "HEAD")
    error = refusal(lambda: attempt(dirty))
    assert (error.status, error.code) == (status, code)
    assert dirty.work("rev-parse", "HEAD") == head


def test_staging_in_a_group_without_a_slot_is_refused(integrated):
    error = refusal(lambda: manual.stage(integrated.group_id, all=True))
    assert (error.status, error.code, error.details["reason"]) == (409, "invalid_state", "worktree_unavailable")


def test_revert_restores_an_edited_file_and_remove_deletes_a_new_one(dirty):
    reverted = manual.revert(dirty.group_id, paths=["README.md"])
    removed = manual.remove(dirty.group_id, paths=["notes.txt"])
    assert reverted["results"] == [{"path": "README.md", "result": "reverted"}]
    assert removed["results"] == [{"path": "notes.txt", "result": "removed"}]
    assert (dirty.path / "README.md").read_text(encoding="utf-8") == "hello\n"
    assert not (dirty.path / "notes.txt").exists()
    assert rows(dirty) == {}


@pytest.mark.parametrize("action, path, code", [
    pytest.param("remove", "README.md", "existing_path_use_revert", id="remove-a-tracked-file"),
    pytest.param("revert", "notes.txt", "new_path_use_remove", id="revert-a-new-file"),
])
def test_revert_and_remove_refuse_the_other_kind_of_path(dirty, action, path, code):
    error = refusal(lambda: getattr(manual, action)(dirty.group_id, paths=[path]))
    assert (error.status, error.code) == (422, code)
    assert rows(dirty) == START
