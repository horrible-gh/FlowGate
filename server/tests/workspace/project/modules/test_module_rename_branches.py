"""Changing a module identifier renames the Flows' Git branches: each branch keeps its own shape (``fg/flow/...`` or the
older ``<project>_<module>_<number>``), its line branches move with it, and ``fg/`` names (which carry no project id)
change only in the renamed project."""
from testkit import git, seed
from testkit.seed import workspace_project as workflows

OLD, NEW = "old", "fresh"


def rename(client, project, new=NEW, module=OLD):
    return client.patch(f"/api/v1/projects/{project['project_id']}/modules/{module}", json={"name": new})


def renamed(flow):
    return flow["group_id"].replace(f".{OLD}.", f".{NEW}.")


def base_checkout(storage_root, project):
    """Git on for ``project`` and its base checkout ``<storage>/src/<name>/branches/main`` with one commit."""
    workflows.enable_git(project)
    base = storage_root / "src" / project["project_name"] / "branches" / "main"
    base.mkdir(parents=True)
    git.run(["init", "-b", "main", str(base)], base)
    git.run(["commit", "--allow-empty", "-m", "init"], base)
    return base


def heads(base):
    return set(git.run(["for-each-ref", "--format=%(refname:short)", "refs/heads"], base).split())


def add_worktree(base, project, branch):
    from flowgate.infra.storage.paths import src_root

    path = src_root(project["project_name"], branch)
    path.parent.mkdir(parents=True, exist_ok=True)
    git.run(["worktree", "add", "-q", "-b", branch, str(path)], base)
    return path


def checked_out(path):
    return git.run(["rev-parse", "--abbrev-ref", "HEAD"], path)


def test_rename_moves_each_branch_in_its_own_shape_with_its_line_branches(client, project, storage_root):
    from flowgate.delivery.gate.repository import git_integration
    from flowgate.infra.git.worktree.service import legacy_worktree_branch_name, line_branch_name, worktree_branch_name
    from flowgate.infra.storage.paths import src_root

    pid = project["project_id"]
    flows = [seed.flows.create_flow(project, module=OLD) for _ in range(4)]
    older = lambda flow, module=OLD, gid=None: legacy_worktree_branch_name(pid, module, gid or flow["group_id"])  # noqa: E731
    fg = lambda flow, module=OLD, gid=None: worktree_branch_name(pid, module, gid or flow["group_id"])  # noqa: E731
    base = base_checkout(storage_root, project)
    # Flow 1 recorded an older-shape branch, Flow 2 an fg/ branch; Flow 3 has no ledger name but an older branch
    # exists; Flow 4 has neither.
    git_integration.register_worktree(flows[0]["group_id"], pid, older(flows[0]))
    git_integration.register_worktree(flows[1]["group_id"], pid, fg(flows[1]))
    for name in (older(flows[0]), line_branch_name(older(flows[0]), 2), fg(flows[1]), older(flows[2])):
        git.run(["branch", name], base)
    line = line_branch_name(fg(flows[1]), 2)
    not_a_line = line[:-2] + "2"  # one digit: not a line branch name of Flow 2
    git.run(["branch", not_a_line], base)
    old_line_path = add_worktree(base, project, line)

    response = rename(client, project)

    assert response.status_code == 200, response.text
    new_older = older(None, NEW, renamed(flows[0]))
    new_fg = fg(None, NEW, renamed(flows[1]))
    assert heads(base) == {"main", new_older, line_branch_name(new_older, 2), new_fg, line_branch_name(new_fg, 2),
                           not_a_line, older(None, NEW, renamed(flows[2]))}
    assert git_integration.get_state(renamed(flows[0]))["branch"] == new_older
    assert git_integration.get_state(renamed(flows[1]))["branch"] == new_fg
    new_line_path = src_root(project["project_name"], line_branch_name(new_fg, 2))
    assert checked_out(new_line_path) == line_branch_name(new_fg, 2)
    assert not old_line_path.exists()


def test_key_rewriter_changes_fg_names_only_in_rows_of_the_project():
    from flowgate.workspace.project.repository.module_rename import KeyRewriter

    pid = "mi"
    flow, new_flow = "fg/flow/old/0001", "fg/flow/fresh/0001"
    rewriter = KeyRewriter(pid, OLD, NEW, pid, {}, {flow: new_flow})

    assert rewriter.text(flow) == new_flow                      # this project's row
    assert rewriter.text(flow, owned=False) == flow             # another project's row
    assert rewriter.text(flow, owned=None) == flow              # nothing says whose
    assert rewriter.text(f'{{"project_id": "{pid}", "branch": "{flow}"}}', owned=None) == \
        f'{{"project_id": "{pid}", "branch": "{new_flow}"}}'
    assert rewriter.text(flow + "2") == flow + "2"

def two_projects_with_the_same_fg_names(project, other, storage_root):
    """In each project a Flow ``0001`` of module ``old`` with its Flow and line worktrees, its ledger branch and a
    closed merge session whose context names the line branch. Returns ``{project_id: place}``."""
    from flowgate.delivery.gate.repository import git_integration
    from flowgate.infra.git.worktree.service import line_branch_name, worktree_branch_name

    places = {}
    for owner in (project, other):
        flow = seed.flows.create_flow(owner, module=OLD)
        base = base_checkout(storage_root, owner)
        branch = worktree_branch_name(owner["project_id"], OLD, flow["group_id"])
        line = line_branch_name(branch, 2)
        paths = {name: add_worktree(base, owner, name) for name in (branch, line)}
        git_integration.register_worktree(flow["group_id"], owner["project_id"], branch)
        merge_id = git_integration.create_session(flow["group_id"], ["a.txt"], context={"line_branch": line})
        git_integration.close_session(merge_id, "done")
        places[owner["project_id"]] = {"flow": flow, "base": base, "branch": branch, "line": line, "paths": paths}
    mine, theirs = places[project["project_id"]], places[other["project_id"]]
    assert (mine["branch"], mine["line"]) == (theirs["branch"], theirs["line"])  # fg/ names carry no project id
    return mine, theirs


def renamed_names(project, mine):
    from flowgate.infra.git.worktree.service import line_branch_name, worktree_branch_name

    new_flow = worktree_branch_name(project["project_id"], NEW, renamed(mine["flow"]))
    return new_flow, line_branch_name(new_flow, 2)


def test_rename_leaves_the_same_fg_names_of_another_project(client, admin_user, project, storage_root):
    """Two projects with the same module and Flow number: only the renamed project's branches, worktrees and
    ledger rows change."""
    from flowgate.delivery.gate.repository import git_integration
    from flowgate.infra.storage.paths import src_root

    mine, theirs = two_projects_with_the_same_fg_names(project, seed.projects.create_project(admin_user), storage_root)
    new_flow, new_line = renamed_names(project, mine)

    response = rename(client, project)

    assert response.status_code == 200, response.text
    assert heads(mine["base"]) == {"main", new_flow, new_line}
    assert heads(theirs["base"]) == {"main", theirs["branch"], theirs["line"]}
    for name in (new_flow, new_line):
        assert checked_out(src_root(project["project_name"], name)) == name
    for name, path in theirs["paths"].items():
        assert checked_out(path) == name
    assert not any(path.exists() for path in mine["paths"].values())
    assert git_integration.get_state(renamed(mine["flow"]))["branch"] == new_flow
    assert git_integration.get_state(theirs["flow"]["group_id"])["branch"] == theirs["branch"]


def test_rename_rewrites_the_fg_line_branch_in_the_merge_session_context_of_the_project_only(
        client, admin_user, project, storage_root):
    from flowgate.delivery.gate.repository import git_integration

    mine, theirs = two_projects_with_the_same_fg_names(project, seed.projects.create_project(admin_user), storage_root)
    _new_flow, new_line = renamed_names(project, mine)

    assert rename(client, project).status_code == 200

    def contexts(group_id):
        return [git_integration.session_context(s) for s in git_integration.sessions_by_group(group_id)]

    assert contexts(theirs["flow"]["group_id"]) == [{"line_branch": theirs["line"]}]
    assert contexts(renamed(mine["flow"])) == [{"line_branch": new_line}]


def test_rename_rewrites_the_fg_line_branch_of_merge_sessions_stored_without_a_project_id(
        client, admin_user, project, storage_root):
    """Flow merge sessions written before ``create_session`` stored ``project_id`` (the column is NULL): the group id
    tells the owner, so the renamed project's context changes and the other project's same name stays."""
    from flowgate.delivery.gate.repository import git_integration
    from flowgate.infra.db.connection import get_store

    mine, theirs = two_projects_with_the_same_fg_names(project, seed.projects.create_project(admin_user), storage_root)
    _new_flow, new_line = renamed_names(project, mine)
    group_ids = [mine["flow"]["group_id"], theirs["flow"]["group_id"]]
    get_store()._execute("UPDATE git_merge_session SET project_id = NULL WHERE group_id IN (?, ?)", group_ids)
    assert all(s["project_id"] is None for gid in group_ids for s in git_integration.sessions_by_group(gid))

    assert rename(client, project).status_code == 200

    def contexts(group_id):
        return [git_integration.session_context(s) for s in git_integration.sessions_by_group(group_id)]

    assert contexts(theirs["flow"]["group_id"]) == [{"line_branch": theirs["line"]}]
    assert contexts(renamed(mine["flow"])) == [{"line_branch": new_line}]
