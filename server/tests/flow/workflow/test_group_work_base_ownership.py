"""Which branches a new Flow may take as its work base: FlowGate-owned branches (a ledger branch, its line branches and
any ``fg/`` name) are never offered and are refused when named, and the default a new Flow pins obeys the same rule.
Routes: ``GET /api/v1/projects/{project_id}/git/work-base-options`` and ``POST /api/v1/groups``."""
import pytest

from flowgate.delivery.gate.merge import review
from testkit import seed
from testkit.seed import flow_workflow
from testkit.seed import flow_workflow_ownership as ownership


def create(client, project, **fields):
    return client.post("/api/v1/groups", json={"project_id": project["project_id"], "title": "Made by the test", **fields})


def options(client, project):
    response = client.get(f"/api/v1/projects/{project['project_id']}/git/work-base-options")
    assert response.status_code == 200, response.text
    return response.json()["branches"]


def refusal(response):
    assert response.status_code == 409, response.text
    detail = response.json()["detail"]
    return detail["code"], (detail.get("details") or {}).get("connected_group_id")


def test_options_list_exactly_the_branches_a_new_flow_may_take(client, project, checkout):
    owner = seed.flows.create_flow(project)
    ownership.own_branch(owner, "slot-owned")
    for name in ("slot-owned", "slot-owned_02", "fg/flow.1"):
        flow_workflow.add_branch(checkout, name)

    rows = options(client, project)

    names = {row["name"] for row in rows}
    assert {"main", "feature/v0.2.0"} <= names
    assert not names & {"slot-owned", "slot-owned_02", "fg/flow.1"}
    for row in rows:
        if not row["remote_only"]:
            assert review.validate_group_work_base_ref(project["project_id"], row["name"]) == row["name"]


@pytest.mark.parametrize("name, owned", [("slot-owned", True), ("slot-owned_02", True), ("fg/flow.1", False)])
def test_create_with_a_flowgate_owned_branch_is_group_work_base_internal(client, project, checkout, name, owned):
    owner = seed.flows.create_flow(project)
    ownership.own_branch(owner, "slot-owned")
    flow_workflow.add_branch(checkout, name)

    code, connected = refusal(create(client, project, work_base_ref=name))

    # The branch exists, so only the ownership rule (not a missing ref) refuses it.
    assert code == "group_work_base_internal"
    assert connected == (owner["group_id"] if owned else None)


def test_ledger_owned_fg_branch_names_its_flow(client, project, checkout):
    owner = seed.flows.create_flow(project)
    ownership.own_branch(owner, "fg/flow.1")
    flow_workflow.add_branch(checkout, "fg/flow.1")

    assert refusal(create(client, project, work_base_ref="fg/flow.1")) == ("group_work_base_internal", owner["group_id"])


@pytest.mark.parametrize("line_owned_first", [False, True])
def test_exact_ledger_owner_wins_over_a_line_match(client, project, checkout, line_owned_first):
    first, second = seed.flows.create_flow(project), seed.flows.create_flow(project)
    owners = {"fg/flow.1_02": first, "fg/flow.1": second} if line_owned_first else \
        {"fg/flow.1": first, "fg/flow.1_02": second}
    for name, owner in owners.items():
        ownership.own_branch(owner, name)
        flow_workflow.add_branch(checkout, name)

    for name, owner in owners.items():
        assert refusal(create(client, project, work_base_ref=name)) == ("group_work_base_internal", owner["group_id"])


def test_new_flow_default_base_obeys_the_ownership_rule(client, project, checkout):
    owner = seed.flows.create_flow(project, title="Owner of the base")
    ownership.set_project_base_branch(project, "fg/flow.1")
    # The same verdict an explicit pick of that name gets (see the fg/flow.1 case above).
    assert refusal(create(client, project)) == ("group_work_base_internal", None)

    ownership.own_branch(owner, "feature/v0.2.0")
    ownership.set_project_base_branch(project, "feature/v0.2.0")
    assert refusal(create(client, project)) == ("group_work_base_internal", owner["group_id"])

    ownership.set_project_base_branch(project, "main")
    created = create(client, project)
    assert created.status_code == 201, created.text
    assert created.json()["work_base_ref"] == "main"


def test_new_flow_of_a_project_whose_git_is_off_pins_no_work_base(client, project, checkout):
    ownership.disable_git(project)

    created = create(client, project)

    assert created.status_code == 201, created.text
    assert created.json()["work_base_ref"] is None
