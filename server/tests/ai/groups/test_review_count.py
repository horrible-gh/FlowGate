"""Default review count of a role profile row: stored apart from the AI cells, inherited from the common row."""
import pytest

from testkit.seed import ai_providers as provider_seed


def code_of(response):
    return response.status_code, response.json()["error"]["code"]


@pytest.fixture
def role_urls(client, role_group):
    """Base URL of the role group's profiles; the ``D`` (basic design) row exists."""
    base = f"/api/v1/ai-groups/{role_group['ai_group_id']}/role-profiles"
    client.put(f"{base}/D")
    return base


@pytest.fixture
def choice(client, role_group):
    """A review count the group accepts and is not 0 (the largest choice offered)."""
    choices = client.get(f"/api/v1/ai-groups/{role_group['ai_group_id']}/role-profile-options").json()[
        "review_count_choices"]
    assert max(choices) > 0
    return max(choices)


def test_review_count_of_the_common_row_is_stored_and_read_back(client, role_group, choice):
    response = client.put(f"/api/v1/ai-groups/{role_group['ai_group_id']}/role-profiles/common/review-count",
                          json={"review_count": choice})

    assert response.status_code == 200
    assert response.json()["review_counts"]["common"] == {
        "review_count": choice, "effective_review_count": choice, "source": "common"}


def test_type_row_without_a_count_inherits_the_common_one(client, role_group, role_urls, choice):
    gid = role_group["ai_group_id"]
    client.put(f"/api/v1/ai-groups/{gid}/role-profiles/common/review-count", json={"review_count": choice})

    inherited = client.get(f"/api/v1/ai-groups/{gid}/role-profiles").json()["review_counts"]["D"]
    own = client.put(f"/api/v1/ai-groups/{gid}/role-profiles/D/review-count", json={"review_count": 0})

    assert inherited == {"review_count": None, "effective_review_count": choice, "source": "common"}
    assert own.json()["review_counts"]["D"] == {
        "review_count": 0, "effective_review_count": 0, "source": "type"}


def test_clearing_a_count_goes_back_to_inheriting_and_then_to_the_default(client, role_group, role_urls, choice):
    gid = role_group["ai_group_id"]
    client.put(f"/api/v1/ai-groups/{gid}/role-profiles/common/review-count", json={"review_count": choice})
    client.put(f"/api/v1/ai-groups/{gid}/role-profiles/D/review-count", json={"review_count": 0})

    typed_cleared = client.put(f"/api/v1/ai-groups/{gid}/role-profiles/D/review-count",
                               json={"review_count": None})
    common_cleared = client.put(f"/api/v1/ai-groups/{gid}/role-profiles/common/review-count",
                                json={"review_count": None})

    assert typed_cleared.json()["review_counts"]["D"]["source"] == "common"
    assert common_cleared.json()["review_counts"]["D"] == {
        "review_count": None, "effective_review_count": 0, "source": "default"}


def test_review_count_does_not_touch_the_ai_cells(client, role_group, system_ai, choice):
    gid = role_group["ai_group_id"]
    client.put(f"/api/v1/ai-groups/{gid}/role-profiles/common/roles/review",
               json={"kind": "assigned", "provider_id": system_ai["id"]})

    response = client.put(f"/api/v1/ai-groups/{gid}/role-profiles/common/review-count", json={"review_count": choice})

    assert response.json()["items"][0]["roles"]["review"]["provider_id"] == system_ai["id"]


@pytest.mark.parametrize("value", [9999, -1, -5])
def test_review_count_outside_the_offered_choices_is_refused(client, role_group, value):
    response = client.put(f"/api/v1/ai-groups/{role_group['ai_group_id']}/role-profiles/common/review-count",
                          json={"review_count": value})

    assert code_of(response) == (422, "ai_role_profile_review_count_invalid")


@pytest.mark.parametrize("body", [{}, {"review_count": True}, {"review_count": "2"}, {"review_count": 1.5},
                                  {"review_count": 1, "note": "x"}])
def test_review_count_with_a_malformed_body_is_refused(client, role_group, body):
    response = client.put(f"/api/v1/ai-groups/{role_group['ai_group_id']}/role-profiles/common/review-count", json=body)

    assert response.status_code == 422


def test_review_count_of_a_row_that_was_not_added_is_not_found(client, role_group):
    response = client.put(f"/api/v1/ai-groups/{role_group['ai_group_id']}/role-profiles/protocol/review-count",
                          json={"review_count": 0})

    assert code_of(response) == (404, "ai_role_profile_not_found")


def test_review_count_of_a_general_group_is_refused(client, group):
    response = client.put(f"/api/v1/ai-groups/{group['ai_group_id']}/role-profiles/common/review-count",
                          json={"review_count": 0})

    assert code_of(response) == (409, "ai_role_group_required")


def test_effective_count_is_judged_by_the_viewers_own_limit_in_every_answer(client, admin_user, role_group, role_urls):
    provider_seed.set_user_repeat_max(admin_user, 7)

    answers = [
        client.put(f"{role_urls}/common/review-count", json={"review_count": 6}),
        client.get(role_urls),
        client.put(f"{role_urls}/T"),
        client.put(f"{role_urls}/common/roles/review", json={"kind": "not_used"}),
        client.delete(f"{role_urls}/D"),
    ]

    assert [answer.status_code for answer in answers] == [200] * 5
    assert [answer.json()["review_counts"]["common"]["effective_review_count"] for answer in answers] == [6] * 5
