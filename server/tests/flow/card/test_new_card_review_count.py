"""The review count a new card stores is judged by its creator's own limit, and the settings screen shows the same."""
import pytest

from testkit.fakes.flow_card import card_flow, card_project  # noqa: F401  (fixtures)
from testkit.seed import ai_groups, flow_card

PREFERENCES = "/api/v1/me/ai-preferences"
DEFAULTS = "/api/v1/me/card-run-defaults"


def set_limit(client, limit):
    assert client.patch(PREFERENCES, json={"repeat_count_max": limit}).status_code == 200


def stored_review_count(client, flow, node):
    response = client.get(f"/api/v1/flows/{flow['group_id']}/nodes/{node['node_key']}/settings")
    assert response.status_code == 200, response.text
    field = response.json()["fields"]["review_count"]
    assert field["stored"] is True
    return field["value"]


@pytest.mark.parametrize("limit, saved, expected", [
    pytest.param(7, 6, 6, id="within the creator's limit"),
    pytest.param(1, 2, 0, id="above it: no review"),
])
def test_a_role_group_count_is_judged_by_the_creators_limit(client, card_flow, admin_user, limit, saved,  # noqa: F811
                                                            expected):
    set_limit(client, 7)
    group_id = ai_groups.create_group(group_type="role")["ai_group_id"]
    assert client.put(f"/api/v1/ai-groups/{group_id}/role-profiles/common/review-count",
                      json={"review_count": saved}).status_code == 200
    set_limit(client, limit)

    shown = client.get(DEFAULTS).json()
    card = flow_card.custom_card(card_flow, admin_user)

    assert shown["system"]["review_count"] == shown["effective"]["review_count"] == expected
    assert stored_review_count(client, card_flow, card) == expected


def test_a_test_card_takes_the_default_count_down_to_the_creators_limit(client, card_flow, admin_user):  # noqa: F811
    set_limit(client, 1)

    shown = client.get(DEFAULTS).json()
    card = flow_card.test_card(card_flow, admin_user)

    assert (shown["system"]["review_count_test"], shown["effective"]["review_count_test"]) == (2, 1)
    assert stored_review_count(client, card_flow, card) == 1
