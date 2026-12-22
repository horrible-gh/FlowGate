"""Cards made while the creator's repeat limit cannot be read: the draft is saved and the counts follow the limit left."""
import pytest

from testkit.fakes.ai_providers import failing_reads  # noqa: F401  (fixture)
from testkit.fakes.flow_card import card_flow, card_project  # noqa: F401  (fixtures)
from testkit.seed import ai_groups
from testkit.seed import ai_providers as provider_seed

PREFERENCES = "/api/v1/me/ai-preferences"
DEFAULTS = "/api/v1/me/card-run-defaults"


def work(alias):
    return {"client_key": f"tmp_{alias}", "node_type": "custom", "label": alias}


def save(client, flow, version, *nodes):
    """Save the draft through its route; returns the new cards' node keys by client key."""
    response = client.put(f"/api/v1/flows/{flow['group_id']}/graph/draft",
                          json={"draft_version": version, "nodes": list(nodes), "edges": []})
    assert response.status_code == 200, response.text
    return response.json()["key_map"]


def counts(client, flow, node_key):
    response = client.get(f"/api/v1/flows/{flow['group_id']}/nodes/{node_key}/settings")
    assert response.status_code == 200, response.text
    fields = response.json()["fields"]
    return fields["review_count"]["value"], fields["restart"]["value"]


@pytest.fixture
def limits(client, card_flow):  # noqa: F811
    """The creator's own limit is 7, the system's 5."""
    provider_seed.set_system_repeat_max("5")
    assert client.patch(PREFERENCES, json={"repeat_count_max": 7}).status_code == 200


@pytest.fixture
def own_defaults(client, limits):
    assert client.patch(DEFAULTS, json={"review_count": 6, "restart": 5}).status_code == 200


def test_the_system_limit_applies_when_the_personal_one_cannot_be_read(client, card_flow, own_defaults,  # noqa: F811
                                                                       failing_reads):  # noqa: F811
    failing_reads.fail("personal")
    keys = save(client, card_flow, 0, work("work"),
                {"client_key": "tmp_test", "node_type": "document", "doc_type": "TS", "label": "Test"})
    failing_reads.restore()

    assert counts(client, card_flow, keys["tmp_work"]) == (5, 5)
    assert counts(client, card_flow, keys["tmp_test"])[0] == 2


def test_the_default_limit_applies_when_neither_limit_can_be_read(client, card_flow, own_defaults,  # noqa: F811
                                                                  failing_reads):  # noqa: F811
    failing_reads.fail("personal", "system")
    keys = save(client, card_flow, 0, work("work"))
    failing_reads.restore()

    assert counts(client, card_flow, keys["tmp_work"]) == (3, 3)


def test_a_role_group_count_above_the_limit_left_is_no_review_with_a_warning(client, card_flow, limits,  # noqa: F811
                                                                             failing_reads, caplog):  # noqa: F811
    group_id = ai_groups.create_group(group_type="role")["ai_group_id"]
    assert client.put(f"/api/v1/ai-groups/{group_id}/role-profiles/common/review-count",
                      json={"review_count": 6}).status_code == 200

    failing_reads.fail("personal")
    keys = save(client, card_flow, 0, work("work"))
    failing_reads.restore()

    assert counts(client, card_flow, keys["tmp_work"])[0] == 0
    assert "GROUP_REVIEW_COUNT_OUT_OF_CHOICES" in caplog.text


def test_stored_values_outlive_the_failure(client, card_flow, own_defaults, failing_reads):  # noqa: F811
    first = save(client, card_flow, 0, work("first"))["tmp_first"]
    kept = {"node_key": first, "node_type": "custom", "label": "first"}

    failing_reads.fail("personal")
    second = save(client, card_flow, 1, kept, work("second"))["tmp_second"]
    failing_reads.restore()
    third = save(client, card_flow, 2, kept, {"node_key": second, "node_type": "custom", "label": "second"},
                 work("third"))["tmp_third"]

    assert [counts(client, card_flow, key) for key in (first, second, third)] == [(6, 5), (5, 5), (6, 5)]
    saved = client.get(DEFAULTS).json()
    assert (saved["values"]["review_count"], saved["values"]["restart"]) == (6, 5)
    assert max(saved["choices"]["review_count"]) == 7
