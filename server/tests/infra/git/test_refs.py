from flowgate.infra.git import refs


def test_clean_checkout_has_no_pending_change(git_remote):
    assert refs.probe_worktree_pending_changes(git_remote().seed) is False


def test_new_file_is_a_pending_change(git_remote):
    seed = git_remote().seed
    (seed / "notes.txt").write_text("new")
    assert refs.probe_worktree_pending_changes(seed) is True


def test_edited_tracked_file_is_a_pending_change(git_remote):
    seed = git_remote().seed
    (seed / "README.md").write_text("changed\n")
    assert refs.probe_worktree_pending_changes(seed) is True


def test_committed_change_is_no_pending_change(git_remote):
    remote = git_remote()
    (remote.seed / "README.md").write_text("changed\n")
    remote.git("commit", "-am", "edit")
    assert refs.probe_worktree_pending_changes(remote.seed) is False


def test_folder_that_is_no_repository_gives_no_answer(tmp_path):
    assert refs.probe_worktree_pending_changes(tmp_path) is None


def test_linked_worktree_is_probed_on_its_own(git_remote, tmp_path):
    remote = git_remote()
    worktree = tmp_path / "linked"
    remote.git("worktree", "add", "-b", "linked-branch", str(worktree))
    (worktree / "only-here.txt").write_text("x")
    assert refs.probe_worktree_pending_changes(worktree) is True
    assert refs.probe_worktree_pending_changes(remote.seed) is False
