"""Role resolution of a card: slots first, then the pending state, then the legacy fields."""
import pytest

from flowgate.ai.roles import resolve
from flowgate.flow.card.settings import fields
from testkit.seed import ai_roles as roles_seed

PID = "$P"


def resolved(flow, card, role):
    return resolve.resolve_role(flow["group_id"], card, role, project_id=flow["project_id"])


@pytest.mark.parametrize("kind,roles", [
    (fields.RUN, ("instruction", "execution", "review")), (fields.TEST, ("instruction", "execution", "review")),
    (fields.PLAN, ("execution", "review")), (fields.CHECK, ()), (None, ())])
def test_card_kind_decides_which_roles_apply(kind, roles):
    assert resolve.applicable_roles(kind) == roles


def test_role_a_card_kind_does_not_have_is_not_applicable():
    gate = {"node_key": "gate-1", "node_type": "gate"}

    outcome = resolve.resolve_role("any-flow", gate, "execution")

    assert (outcome.outcome, outcome.source) == ("not_applicable", "none")


def test_assigned_slot_resolves_to_its_ai_with_the_slot_source(flow, admin_user, provider):
    roles_seed.account_roles(admin_user, execution=provider["id"])
    card = roles_seed.cards(flow, admin_user)[0]

    outcome = resolved(flow, card, "execution")

    assert (outcome.outcome, outcome.source, outcome.provider_id) == ("ai", "creation_copy", provider["id"])
    assert outcome.original is None and outcome.cause is None and outcome.pending_init is False


def test_not_used_slot_resolves_to_a_person(flow, admin_user, provider):
    roles_seed.account_roles(admin_user, execution=provider["id"])
    card = roles_seed.cards(flow, admin_user)[0]

    outcome = resolved(flow, card, "review")

    assert (outcome.outcome, outcome.source, outcome.provider_id) == ("person", "creation_copy", None)


def test_slot_of_a_switched_off_ai_is_unavailable_and_remembers_the_original(flow, admin_user, provider):
    roles_seed.account_roles(admin_user, execution=provider["id"])
    card = roles_seed.cards(flow, admin_user)[0]
    roles_seed.set_enabled(provider["id"], False)

    outcome = resolved(flow, card, "execution")

    assert (outcome.outcome, outcome.cause) == ("unavailable", "inactive")
    assert outcome.original == {"provider_id": provider["id"], "name": provider["name"]}


def test_slot_of_a_deleted_ai_is_unavailable_as_deleted(flow, admin_user):
    roles_seed.account_roles(admin_user, execution="aip_gone")
    card = roles_seed.cards(flow, admin_user)[0]

    outcome = resolved(flow, card, "execution")

    assert (outcome.outcome, outcome.cause, outcome.provider_id) == ("unavailable", "deleted", "aip_gone")


def test_card_waiting_for_its_init_needs_setup(flow, admin_user):
    card = roles_seed.cards(flow, admin_user)[0]

    outcome = resolved(flow, card, "execution")

    assert (outcome.outcome, outcome.pending_init, outcome.legacy_flag) == ("needs_setup", True, True)


def test_execution_is_ai_when_the_execution_role_holds_an_ai(flow, admin_user, provider):
    roles_seed.account_roles(admin_user, execution=provider["id"])
    card = roles_seed.cards(flow, admin_user)[0]

    assert resolve.card_execution_is_ai(flow["group_id"], card) is True
    assert resolve.card_execution_is_ai(flow["group_id"], {**card, "node_type": "gate"}) is False


def test_execution_by_a_person_is_not_ai(flow, admin_user):
    roles_seed.account_roles(admin_user)
    card = roles_seed.cards(flow, admin_user)[0]

    assert resolve.card_execution_is_ai(flow["group_id"], card) is False


# The legacy truth table: (kind, role, stored settings, node row, outcome, source). "$P" is a real system AI.
LEGACY = [
    (fields.RUN, "review", {}, {}, "no_review", "legacy_fields"),
    (fields.RUN, "review", {"review_count": 0}, {}, "no_review", "legacy_fields"),
    (fields.RUN, "review", {"review_count": "2"}, {}, "needs_setup", "store_error"),
    (fields.RUN, "review", {"review_count": 2}, {}, "needs_setup", "legacy_fields"),
    (fields.RUN, "review", {"review_count": 2, "review_ai": "  "}, {}, "needs_setup", "store_error"),
    (fields.RUN, "review", {"review_count": 2, "review_ai": PID}, {}, "ai", "legacy_fields"),
    (fields.RUN, "execution", {}, None, "needs_setup", "store_error"),
    (fields.RUN, "execution", {}, {"assignee_kind": "robot"}, "needs_setup", "store_error"),
    (fields.RUN, "execution", {}, {"assignee_kind": "human"}, "person", "legacy_fields"),
    (fields.RUN, "execution", {"run_ai": PID}, {}, "ai", "legacy_fields"),
    (fields.RUN, "execution", {"run_ai": 5}, {}, "needs_setup", "store_error"),
    (fields.RUN, "execution", {}, {"assignee_kind": "ai", "assignee_provider_id": PID}, "ai", "legacy_fields"),
    (fields.RUN, "execution", {}, {"assignee_kind": "ai"}, "needs_setup", "legacy_fields"),
    (fields.RUN, "execution", {}, {}, "needs_setup", "legacy_fields"),
    (fields.RUN, "instruction", {"instruction_ai": PID}, {}, "ai", "legacy_fields"),
    (fields.RUN, "instruction", {"run_ai": PID}, {}, "ai", "legacy_fields"),
    (fields.PLAN, "execution", {}, {}, "person", "legacy_fields"),
]


@pytest.mark.parametrize("kind,role,stored,node,outcome,source", LEGACY)
def test_legacy_fields_resolve_by_their_truth_table(flow, provider, kind, role, stored, node, outcome, source):
    def real(value):
        return provider["id"] if value == PID else value

    inputs = resolve.CardRoleInputs(stored={key: real(value) for key, value in stored.items()},
                                    node=None if node is None else {key: real(value) for key, value in node.items()})

    result = resolve.resolve_legacy(kind, role, inputs, project_id=flow["project_id"])

    assert (result.outcome, result.source, result.legacy_flag) == (outcome, source, True)
