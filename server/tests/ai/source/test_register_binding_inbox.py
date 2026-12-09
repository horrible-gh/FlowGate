"""The inbox boundary of the register context binding: ``POST /inbox`` compares action, project, group and doc.

A rejection names the first mismatching axis and all of them, in the fixed order. Tokens are minted by the
token service with whatever axes a case needs; every request is a dry run, so nothing is registered.
"""
import json
from types import SimpleNamespace

import pytest

from flowgate.account.identity.tokens import service as token_service
from flowgate.ai.source import register_binding as binding
from flowgate.workspace.document.inbox.routes_checks import _check_context_binding
from testkit import seed


class World:
    """Two projects, two Flows of the first one and documents in them; ``owner`` may do everything."""

    def __init__(self, owner, api_client):
        self.owner = owner
        self.api = api_client
        self.project = seed.projects.create_project(owner)
        self.other_project = seed.projects.create_project(owner)
        self.flow = seed.flows.create_flow(self.project)
        self.other_flow = seed.flows.create_flow(self.project)
        self.doc = seed.documents.create_document(self.flow, owner, type_code="R", status="open")
        self.other_doc = seed.documents.create_document(self.flow, owner, type_code="R", status="open")
        self.foreign_doc = seed.documents.create_document(self.other_flow, owner, type_code="R", status="open")

    @property
    def project_id(self) -> str:
        return self.project["project_id"]

    @property
    def group_id(self) -> str:
        return self.flow["group_id"]

    def token(self, scope="new", *, project=None, group="flow", doc="doc", issued_to=None, **extra) -> dict:
        """A token of ``scope``; ``group`` / ``doc`` are ``"flow"`` / ``"doc"`` (this world's), ``None`` or an id."""
        return token_service.issue(
            project=project or self.project_id, action_scope=scope,
            group_id=self.group_id if group == "flow" else group,
            doc_ref=self.doc["doc_id"] if doc == "doc" else doc,
            issued_to=(issued_to or self.owner)["user_id"], **extra)

    def post(self, issued: dict, body: dict):
        return self.api(token=issued["raw_token"]).post("/api/v1/inbox", json=body)

    def new(self, issued: dict, *, prev=None, **over):
        body = {"action": "new", "project": self.project_id, "module": self.flow.get("module") or "none",
                "group_name": self.group_id, "prev_doc_id": prev or self.doc["doc_id"], "doc_type": "M",
                "title": "Binding probe", "content": "# note\n\nbody\n", "dry_run": True, **over}
        return self.post(issued, body)

    def review(self, issued: dict, doc_id: str | None = None):
        return self.post(issued, {"action": "review", "project": self.project_id, "doc_id": doc_id or self.doc["doc_id"],
                                  "verdict": "pass", "findings": [], "dry_run": True})

    def ghost(self) -> str:
        """A well-formed document id of this Flow that has no row."""
        return f"{self.group_id}.9999-R"


@pytest.fixture
def world(storage_root, admin_user, api_client) -> World:
    return World(admin_user, api_client)


def rejection(response) -> dict:
    """The ``error`` object of a context-binding 403."""
    assert response.status_code == 403, response.text
    payload = response.json()
    assert payload["error_message"] == binding.BINDING_MESSAGE
    assert payload["error"]["code"] == "forbidden"
    assert payload["error"]["details"]["reason"] == "context_binding_mismatch"
    return payload["error"]["details"]


def inbox_binding(world, issued: dict) -> SimpleNamespace:
    """What the inbox's own context-binding check (Step 3) answers for ``world.new(issued)``, as a response."""
    refused = _check_context_binding(action_handler="new", project=world.project_id, doc=world.doc["doc_id"],
                                     token_rec=token_service.verify(issued["raw_token"]), group=world.group_id,
                                     prev_doc_id=world.doc["doc_id"])
    assert refused is not None
    return SimpleNamespace(status_code=refused.status_code, text=refused.body.decode("utf-8"),
                           json=lambda: json.loads(refused.body))


def chosen_token(world, overrides: dict) -> dict:
    """A token of this world with each axis named in ``overrides`` taken from the other project, Flow or document."""
    chosen = {"scope": overrides.get("scope", "new")}
    if "project" in overrides:
        chosen["project"] = world.other_project["project_id"]
    if "group" in overrides:
        chosen["group"] = world.other_flow["group_id"]
    if "doc" in overrides:
        chosen["doc"] = world.other_doc["doc_id"]
    return world.token(**chosen)


AXIS_CASES = [
    ({"scope": "review"}, ["action"]),
    ({"group": "other"}, ["group"]),
    ({"doc": "other"}, ["doc"]),
    ({"group": "other", "doc": "other"}, ["group", "doc"]),
]

# A token of another project never reaches the inbox handler over HTTP: the access boundary in front of every
# route (account/identity/auth/access_boundary.py, check_projects) compares the body ``project`` with the
# token's project first and answers its own 403. The inbox's axis order for these tokens is checked on its
# Step 3 check directly.
PROJECT_AXIS_CASES = [
    ({"project": "other"}, ["project"]),
    ({"scope": "review", "project": "other"}, ["action", "project"]),
    ({"project": "other", "group": "other"}, ["project", "group"]),
    ({"scope": "review", "project": "other", "group": "other", "doc": "other"},
     ["action", "project", "group", "doc"]),
]


def test_matching_context_passes_the_binding(world):
    response = world.new(world.token())
    assert response.status_code == 200, response.text
    assert "context_binding" in response.json()["would_register"]["checks_passed"]


@pytest.mark.parametrize("overrides, axes", AXIS_CASES)
def test_mismatching_token_is_refused_with_the_axes_in_fixed_order(world, overrides, axes):
    details = rejection(world.new(chosen_token(world, overrides)))
    assert details["axis"] == axes[0] and details["axes"] == axes
    assert details["boundary"] == "inbox" and details["correlation_id"]


@pytest.mark.parametrize("overrides, axes", PROJECT_AXIS_CASES)
def test_token_of_another_project_is_refused_at_the_access_boundary_and_by_the_binding(world, overrides, axes):
    issued = chosen_token(world, overrides)

    response = world.new(issued)

    assert response.status_code == 403 and response.json() == {"detail": "Worker project mismatch"}
    details = rejection(inbox_binding(world, issued))
    assert details["axis"] == axes[0] and details["axes"] == axes
    assert details["boundary"] == "inbox" and details["correlation_id"]


def test_binding_refusal_leaks_no_identifier_of_either_side(world):
    issued = world.token("review", doc=world.other_doc["doc_id"])
    blob = json.dumps(world.new(issued).json(), ensure_ascii=False)
    for secret in (issued["token_id"], issued["raw_token"], world.other_doc["doc_id"], world.doc["doc_id"]):
        assert secret not in blob


def test_permission_refusal_is_not_filed_as_a_binding_fault(world):
    # A project reader passes the access boundary (it asks for read only) and is refused at the inbox's own
    # permission step, which asks for document creation. A non-member is refused at the boundary instead.
    reader = seed.users.create_user(role_id="role_viewer",
                                    project_roles=[{"project_id": world.project_id, "role_id": "role_viewer"}])
    response = world.new(world.token(issued_to=reader))
    assert response.status_code == 403
    error = response.json()["error"]
    assert error["code"] == "forbidden"
    assert error["details"] == {"reason": "permission_denied"}


@pytest.mark.parametrize("group", ["flow", None])
def test_human_legacy_review_token_with_an_empty_doc_ref_is_let_through(world, group):
    response = world.review(world.token("review", group=group, doc=None))
    assert response.status_code != 403, response.text


def test_provider_run_review_token_with_an_empty_doc_ref_is_refused_on_the_doc_axis(world):
    details = rejection(world.review(world.token("review", doc=None, ai_run_id="aiv_binding_000001")))
    assert details["axis"] == "doc" and details["axes"] == ["doc"] and details["boundary"] == "inbox"


def test_waiver_does_not_blind_a_group_the_token_actually_names(world):
    details = rejection(world.review(world.token("review", group=world.other_flow["group_id"], doc=None)))
    assert details["axes"] == ["group"]


def test_review_of_a_document_whose_group_cannot_be_resolved_fails_closed(world):
    ghost = world.ghost()
    details = rejection(world.review(world.token("review", doc=ghost), doc_id=ghost))
    assert details["axis"] == "group" and details["axes"] == ["group"]


def test_legacy_token_whose_group_cannot_be_resolved_fails_closed(world):
    ghost = world.ghost()
    details = rejection(world.new(world.token("new", group=None, doc=ghost), prev=ghost))
    assert details["axis"] == "group" and details["axes"] == ["group"]


def test_new_whose_predecessor_lives_in_another_group_is_a_group_fault(world):
    foreign = world.foreign_doc["doc_id"]
    details = rejection(world.new(world.token("new", doc=foreign), prev=foreign))
    assert details["axis"] == "group" and details["axes"] == ["group"]
