"""The old storage folders are gone: nothing creates them, and documents live under ``documents``."""
import re
from pathlib import Path

import pytest

from flowgate.workspace.document.workflow import process
from testkit import seed
from testkit.fakes.workspace_document_root import failing_document_insert  # noqa: F401  (fixture)

OLD_FOLDERS = ("inbox", "outbox", "processed", "error", "conflict", "accept", "reject", "cancelled")
SERVER_CODE = Path(__file__).resolve().parents[3] / "flowgate"


@pytest.fixture
def project(admin_user):
    return seed.projects.create_project(admin_user)


def create_root(project, doc_type):
    return process.create_workflow_root(
        project=project["project_id"], module="none", title=f"Root {doc_type}", slug="",
        priority="medium", body=f"Body of the {doc_type} root", doc_type=doc_type,
    )


def old_folders_in(root):
    return sorted(path.relative_to(root).as_posix() for path in root.rglob("*")
                  if path.is_dir() and path.name in OLD_FOLDERS)


def test_creating_a_requirement_and_a_bug_makes_no_old_folder(project, storage_root):
    results = [create_root(project, doc_type) for doc_type in ("R", "B")]

    assert [result["status"] for result in results] == ["success", "success"]
    assert all("created_file" not in result for result in results)
    assert old_folders_in(storage_root) == []
    assert len(list((storage_root / "documents").rglob("*.md"))) == 2


@pytest.mark.parametrize("doc_type", ["R", "B"])
def test_the_created_root_opens_and_is_listed(client, project, doc_type):
    doc_id = create_root(project, doc_type)["doc_id"]

    opened = client.get(f"/api/v1/documents/{doc_id}/content")
    tree = client.get(f"/api/v1/projects/{project['project_id']}/groups/tree")

    assert opened.status_code == 200 and f"Body of the {doc_type} root" in opened.json()["content"]
    assert tree.status_code == 200
    [node] = [node for node in tree.json()["data"]["nodes"] if node["id"] == doc_id]
    assert node["has_md"] is True
    assert node["filename"] and node["md_path"] == node["filename"]


def test_a_failed_registration_leaves_no_document_file(project, storage_root, failing_document_insert):
    failing_document_insert(RuntimeError("database down"))

    with pytest.raises(RuntimeError, match="database down"):
        create_root(project, "R")

    assert list(storage_root.rglob("*.md")) == []
    assert old_folders_in(storage_root) == []


def test_server_code_has_no_path_constant_for_an_old_folder():
    names = "|".join(OLD_FOLDERS)
    pattern = re.compile(
        rf"\b(?:{names.upper()})_DIR\b"  # constants
        rf"|\b(?:{names})_dir\b"  # path helpers
        rf"|(?:(?<![\"'])/\s*|os\.path\.join\([^)\n]*,\s*)[\"'](?:{names})[\"']"  # paths built in place
    )

    found = [f"{path.relative_to(SERVER_CODE).as_posix()}: {match.group(0)}"
             for path in sorted(SERVER_CODE.rglob("*.py"))
             for match in pattern.finditer(path.read_text(encoding="utf-8-sig"))]

    assert found == []
