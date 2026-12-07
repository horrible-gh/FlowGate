"""The access boundary reads a request body for its target ids whenever FastAPI would parse that body as JSON.

FastAPI parses a body as JSON when there is no Content-Type and for any ``application/json`` or
``application/*+json`` type, in any letter case and with parameters. If the boundary read fewer bodies than
that, a ``doc_id`` in such a body would reach the route without the project access check."""
import json

import pytest

from flowgate.account.identity.auth import access_boundary
from testkit import seed

BODY_ROUTES = [("POST", "/api/v1/workflow/decide"),
               ("POST", "/api/v1/workflow/advance"),
               ("PATCH", "/api/v1/workflow/sequence")]
JSON_TYPES = [None, "application/merge-patch+json", "Application/JSON", "application/json ; charset=utf-8"]


@pytest.fixture
def other_document(admin_user, storage_root):
    """A requirement of a project the ``viewer_elsewhere`` user has no role on."""
    flow = seed.flows.create_flow(seed.projects.create_project(admin_user))
    return seed.documents.create_document(flow, admin_user, type_code="R", title="Other project requirement")


@pytest.fixture
def viewer_elsewhere(admin_user):
    """A user who may read one project of their own, but not the project of ``other_document``."""
    own = seed.projects.create_project(admin_user)
    return seed.users.create_user(project_roles=[{"project_id": own["project_id"], "role_id": "role_viewer"}])


@pytest.mark.parametrize("method,path", BODY_ROUTES)
@pytest.mark.parametrize("content_type", JSON_TYPES)
def test_a_body_target_behind_any_json_content_type_is_refused_to_a_user_without_project_access(
        api_client, viewer_elsewhere, other_document, method, path, content_type):
    body = json.dumps({"doc_id": other_document["doc_id"], "doc_class": "B", "items": []}).encode()
    headers = {"Content-Type": content_type} if content_type else {}

    response = api_client(viewer_elsewhere).request(method, path, content=body, headers=headers)

    assert response.status_code == 403, response.text


@pytest.mark.parametrize("content_type,read", [
    (None, True), ("", True), ("application/json", True), ("application/json; charset=utf-8", True),
    ("APPLICATION/JSON", True), ("application/merge-patch+json", True), ("application/vnd.api+json", True),
    ("multipart/form-data; boundary=x", False), ("application/x-www-form-urlencoded", False),
    ("text/plain", False), ("text/json", False), ("application/octet-stream", False),
])
def test_the_boundary_reads_exactly_the_bodies_fastapi_parses_as_json(content_type, read):
    assert access_boundary.fastapi_reads_json(content_type) is read
