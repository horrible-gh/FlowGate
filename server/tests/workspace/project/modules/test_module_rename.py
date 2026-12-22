"""Changing the identifier of a module that has Flows and documents: ids, stored paths, files and refusals."""
from pathlib import Path

import pytest

from testkit import git, seed
from testkit.seed import workspace_project as workflows

OLD, NEW = "old", "fresh"


def rename(client, project, new=NEW, module=OLD):
    return client.patch(f"/api/v1/projects/{project['project_id']}/modules/{module}", json={"name": new})


def module_names(client, project):
    items = client.get("/api/v1/modules", params={"project_id": project["project_id"]}).json()["items"]
    return [item["name"] for item in items]


def group_number(flow):
    return flow["group_id"].rsplit(".", 1)[-1]


def storage_folder(storage_root, project, module):
    return storage_root / "documents" / project["project_id"] / "main" / module


def flow_with_a_document(project, admin_user, storage_root, module=OLD):
    """A Flow of ``module`` with one requirement whose file sits where the storage layout puts it."""
    flow = seed.flows.create_flow(project, module=module)
    doc_id = f"{flow['group_id']}.0001-R"
    folder = storage_folder(storage_root, project, module) / group_number(flow)
    folder.mkdir(parents=True)
    front = (f"---\nproject: {project['project_id']}\nmodule: {module}\ngroup: {group_number(flow)}\n"
             f"group_id: {flow['group_id']}\ntype: R\ndoc_number: 0001-R\n---\n")
    (folder / "0001-R_requirement.md").write_text(front + f"see {doc_id}\n", encoding="utf-8")
    relative = f"documents/{project['project_id']}/main/{module}/{group_number(flow)}/0001-R_requirement.md"
    document = seed.documents.create_document(flow, admin_user, type_code="R", seq=1, file_path=relative)
    return flow, document


def test_rename_of_a_module_with_a_flow_changes_the_ids_and_the_stored_path(client, admin_user, project, storage_root):
    from flowgate.workspace.document.repository import documents
    from flowgate.workspace.project.repository import groups

    flow, document = flow_with_a_document(project, admin_user, storage_root)
    new_group = flow["group_id"].replace(f".{OLD}.", f".{NEW}.")
    new_doc = document["doc_id"].replace(f".{OLD}.", f".{NEW}.")

    response = rename(client, project)

    assert response.status_code == 200, response.text
    assert response.json()["renamed_groups"] == {flow["group_id"]: new_group}
    assert new_group != flow["group_id"]
    assert groups.get_by_id(flow["group_id"]) is None and groups.get_by_id(new_group)["module"] == NEW
    assert documents.get_by_id(document["doc_id"]) is None
    moved = documents.get_by_id(new_doc)
    assert moved["module"] == NEW and moved["group_id"] == new_group
    assert moved["file_path"] == f"documents/{project['project_id']}/main/{NEW}/{group_number(flow)}/0001-R_requirement.md"
    names = module_names(client, project)
    assert NEW in names and OLD not in names


def test_rename_moves_the_files_and_rewrites_the_ids_inside_them(client, admin_user, project, storage_root):
    flow, document = flow_with_a_document(project, admin_user, storage_root)
    new_group = flow["group_id"].replace(f".{OLD}.", f".{NEW}.")

    assert rename(client, project).status_code == 200

    assert not storage_folder(storage_root, project, OLD).exists()
    text = (storage_folder(storage_root, project, NEW) / group_number(flow) / "0001-R_requirement.md").read_text(
        encoding="utf-8")
    assert f"module: {NEW}\n" in text and f"group_id: {new_group}\n" in text
    assert f"see {new_group}.0001-R" in text


@pytest.mark.parametrize("folder", [0, 1], ids=["current", "archive"])
def test_test_report_original_stays_readable_after_the_rename(client, admin_user, project, storage_root,
                                                              report_originals, folder):
    flow = seed.flows.create_flow(project, module=OLD)
    doc_id = f"{flow['group_id']}.0001-TV"
    original = report_originals[folder] / f"{doc_id}.md"
    original.write_text(f"see {doc_id}\n", encoding="utf-8")
    seed.documents.create_document(flow, admin_user, type_code="TV", seq=1, file_path=str(original))
    new_doc = doc_id.replace(f".{OLD}.", f".{NEW}.")

    assert rename(client, project).status_code == 200

    response = client.get(f"/api/v1/documents/{new_doc}/content")
    assert response.status_code == 200 and response.json() == {"content": f"see {new_doc}\n"}
    assert [path.name for path in report_originals[folder].iterdir()] == [f"{new_doc}.md"]


def test_the_old_identifier_can_be_taken_by_another_module_after_the_rename(client, admin_user, project, storage_root):
    flow_with_a_document(project, admin_user, storage_root)
    other = seed.flows.create_flow(project, module="other")
    assert rename(client, project).status_code == 200

    response = rename(client, project, new=OLD, module="other")

    assert response.status_code == 200, response.text
    assert response.json()["renamed_groups"] == {other["group_id"]: other["group_id"].replace(".other.", f".{OLD}.")}


def test_rename_onto_an_existing_storage_folder_is_refused_and_changes_nothing(client, admin_user, project,
                                                                                storage_root):
    from flowgate.workspace.project.repository import groups

    flow, _document = flow_with_a_document(project, admin_user, storage_root)
    stray = storage_folder(storage_root, project, NEW)
    stray.mkdir(parents=True)
    (stray / "keep.txt").write_text("mine", encoding="utf-8")

    response = rename(client, project)

    body = response.json()
    assert response.status_code == 409 and body["ok"] is False and body["code"] == "module_rename_path_exists"
    assert [Path(path).resolve() for path in body["details"]["paths"]] == [stray.resolve()]
    assert (stray / "keep.txt").read_text(encoding="utf-8") == "mine"
    assert groups.get_by_id(flow["group_id"])["module"] == OLD
    assert (storage_folder(storage_root, project, OLD) / group_number(flow) / "0001-R_requirement.md").is_file()


def test_rename_onto_an_existing_worktree_folder_is_refused_and_names_the_branch(client, admin_user, project,
                                                                                 storage_root):
    from flowgate.infra.git.worktree.service import worktree_branch_name
    from flowgate.workspace.project.repository import groups

    flow, _document = flow_with_a_document(project, admin_user, storage_root)
    branch = worktree_branch_name(project["project_id"], NEW, flow["group_id"])
    worktree = storage_root / "src" / project["project_name"] / "flows" / NEW / group_number(flow) / "flow"
    worktree.mkdir(parents=True)

    response = rename(client, project)

    body = response.json()
    assert response.status_code == 409 and body["code"] == "module_rename_branch_exists"
    assert [(item["branch"], item["where"]) for item in body["details"]["branches"]] == [(branch, "worktree")]
    assert Path(body["details"]["branches"][0]["path"]).resolve() == worktree.resolve()
    assert groups.get_by_id(flow["group_id"])["module"] == OLD and not storage_folder(storage_root, project, NEW).exists()


def test_rename_onto_an_existing_local_branch_is_refused_and_names_the_branch(client, admin_user, project,
                                                                              storage_root):
    from flowgate.infra.git.worktree.service import worktree_branch_name

    flow, _document = flow_with_a_document(project, admin_user, storage_root)
    workflows.enable_git(project)
    base = storage_root / "src" / project["project_name"] / "branches" / "main"
    base.mkdir(parents=True)
    git.run(["init", "-b", "main", str(base)], base)
    git.run(["commit", "--allow-empty", "-m", "init"], base)
    branch = worktree_branch_name(project["project_id"], NEW, flow["group_id"])
    git.run(["branch", branch], base)

    response = rename(client, project)

    assert response.status_code == 409 and response.json()["code"] == "module_rename_branch_exists"
    assert response.json()["details"]["branches"] == [{"branch": branch, "where": "local"}]
    assert OLD in module_names(client, project)


def test_rename_whose_git_worktree_move_fails_is_rolled_back_completely(client, admin_user, project, storage_root):
    from flowgate.infra.git.worktree.service import worktree_branch_name
    from flowgate.workspace.document.repository import documents
    from flowgate.workspace.project.repository import groups

    flow, document = flow_with_a_document(project, admin_user, storage_root)
    workflows.enable_git(project)
    (storage_root / "src" / project["project_name"] / "branches" / "main").mkdir(parents=True)
    old_branch = worktree_branch_name(project["project_id"], OLD, flow["group_id"])
    worktree = storage_root / "src" / project["project_name"] / "flows" / OLD / group_number(flow) / "flow"
    worktree.mkdir(parents=True)
    (worktree / ".git").write_text("gitdir: /nowhere\n", encoding="utf-8")

    response = rename(client, project)

    body = response.json()
    assert response.status_code == 500 and body["ok"] is False and body["code"] == "module_rename_git_failed"
    assert body["details"] == {"branch": old_branch}
    assert groups.get_by_id(flow["group_id"])["module"] == OLD
    assert documents.get_by_id(document["doc_id"])["module"] == OLD
    assert not storage_folder(storage_root, project, NEW).exists()
    assert (storage_folder(storage_root, project, OLD) / group_number(flow) / "0001-R_requirement.md").is_file()
    assert OLD in module_names(client, project) and NEW not in module_names(client, project)
