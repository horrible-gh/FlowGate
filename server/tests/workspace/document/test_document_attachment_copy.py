"""Console route that copies an attachment into the project source: POST .../attachments/{name}/copy."""
import hashlib

import pytest

from testkit import seed


def copy(client, document, name="notes.txt", **body):
    return client.post(f"/api/v1/documents/{document['doc_id']}/attachments/{name}/copy", json=body)


def test_copy_into_the_base_checkout_stores_the_bytes_and_reports_the_hash(client, document, attach, base_checkout):
    attach(document, data=b"payload\n")

    response = client.post(f"/api/v1/documents/{document['doc_id']}/attachments/notes.txt/copy",
                           json={"target_path": "imports/notes.txt"})

    assert response.status_code == 201
    data = response.json()["data"]
    assert data["destination"] == {"project_id": document["project_id"], "group_id": None,
                                   "target_path": "imports/notes.txt", "path_base": "source"}
    assert data["size"] == 8 and data["content_sha256"] == hashlib.sha256(b"payload\n").hexdigest()
    assert (base_checkout / "imports" / "notes.txt").read_bytes() == b"payload\n"
    assert client.get(f"/api/v1/documents/{document['doc_id']}/attachments/notes.txt").content == b"payload\n"


def test_copy_does_not_apply_the_upload_extension_rules_to_its_target(client, document, attach, base_checkout):
    attach(document, name="script.txt", data=b"Write-Host hi")

    response = copy(client, document, name="script.txt", target_path="tools/deploy.ps1")

    assert response.status_code == 201
    assert (base_checkout / "tools" / "deploy.ps1").read_bytes() == b"Write-Host hi"


def test_copy_never_overwrites_an_existing_file(client, document, attach, base_checkout):
    attach(document, data=b"new")
    target = base_checkout / "imports" / "notes.txt"
    target.parent.mkdir()
    target.write_bytes(b"original")

    response = client.post(f"/api/v1/documents/{document['doc_id']}/attachments/notes.txt/copy",
                           json={"target_path": "imports/notes.txt"})

    assert response.status_code == 409
    error = response.json()["error"]
    assert error["code"] == "TARGET_EXISTS" and error["details"]["reason"] == "exists"
    assert target.read_bytes() == b"original"


def test_copy_refuses_a_name_that_differs_only_in_case(client, document, attach, base_checkout):
    attach(document, name="Notes.txt", data=b"new")
    target = base_checkout / "imports" / "notes.txt"
    target.parent.mkdir()
    target.write_bytes(b"original")

    response = copy(client, document, name="Notes.txt", target_path="imports/Notes.txt")

    assert response.status_code == 409
    details = response.json()["error"]["details"]
    assert details["reason"] == "case_insensitive_match" and details["existing_name"] == "notes.txt"
    assert target.read_bytes() == b"original"


def test_copy_with_a_file_in_the_way_of_the_folder_is_refused(client, document, attach, base_checkout):
    attach(document)
    (base_checkout / "imports").write_bytes(b"a file, not a folder")

    response = copy(client, document, target_path="imports/notes.txt")

    assert response.status_code == 409 and response.json()["error"]["details"]["reason"] == "parent_is_file"


@pytest.mark.parametrize("target", ["/etc/passwd", "C:/Windows/notes.txt", "../outside.txt", "a//b.txt",
                                    "imports/", "imports/CON.txt", "imports/trailing./x.txt"])
def test_copy_to_an_unusable_target_path_is_refused(client, document, attach, base_checkout, target):
    attach(document)

    response = client.post(f"/api/v1/documents/{document['doc_id']}/attachments/notes.txt/copy",
                           json={"target_path": target})

    assert response.status_code == 400 and response.json()["error"]["code"] == "INVALID_PATH"
    assert list(base_checkout.iterdir()) == []


def test_copy_without_a_target_path_is_refused(client, document, attach):
    attach(document)

    response = client.post(f"/api/v1/documents/{document['doc_id']}/attachments/notes.txt/copy", json={})

    assert response.status_code == 422 and response.json()["error"]["code"] == "INVALID_REQUEST"


def test_copy_of_a_missing_attachment_is_not_found(client, document, base_checkout):
    response = copy(client, document, name="absent.txt", target_path="imports/absent.txt")

    assert response.status_code == 404 and response.json()["error"]["code"] == "ATTACHMENT_NOT_FOUND"


def test_copy_into_a_flow_of_another_project_is_refused_and_writes_nothing(client, document, attach, base_checkout, admin_user):
    attach(document)
    foreign = seed.flows.create_flow(seed.projects.create_project(admin_user))

    response = copy(client, document, target_path="imports/notes.txt", group_id=foreign["group_id"])

    assert response.status_code == 409 and response.json()["error"]["code"] == "SOURCE_WORKTREE_UNAVAILABLE"
    assert list(base_checkout.iterdir()) == []


def test_copy_into_an_unknown_flow_is_hidden_as_not_found(client, document, attach):
    attach(document)

    response = copy(client, document, target_path="imports/notes.txt", group_id=f"{document['project_id']}.none.9999")

    assert response.status_code == 404 and response.json() == {"detail": "Resource not found"}


def test_copy_into_a_flow_without_a_worktree_is_a_conflict_and_never_falls_back_to_the_base(
        client, document, attach, base_checkout):
    attach(document)

    response = copy(client, document, target_path="imports/notes.txt", group_id=document["group_id"])

    assert response.status_code == 409 and response.json()["error"]["code"] == "SOURCE_WORKTREE_UNAVAILABLE"
    assert list(base_checkout.iterdir()) == []


def test_copy_without_a_base_checkout_is_a_conflict(client, document, attach):
    attach(document)

    response = copy(client, document, target_path="imports/notes.txt")

    assert response.status_code == 409
    error = response.json()["error"]
    assert error["code"] == "WORKTREE_UNAVAILABLE" and error["details"]["reason"] == "base_checkout_unresolved"
