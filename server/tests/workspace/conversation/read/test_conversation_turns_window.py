"""GET /api/v1/documents/{doc_id}/conversation/turns: the window one page covers (byte budget, cursor at the head)."""
from testkit.seed import workspace_conversation as chats


def seed_turns(conversation, user, count):
    for number in range(1, count + 1):
        chats.add_user_turn(conversation, user, f"turn {number}")


# ── the response byte budget (262,144 bytes; each turn counts its UTF-8 body plus 320 bytes of framing) ──

BUDGET = 262_144
OVERHEAD = 320


def seed_bodies(conversation, user, count, body):
    for _ in range(count):
        chats.add_user_turn(conversation, user, body)


def page(client, conversation, **params):
    response = client.get(f"/api/v1/documents/{conversation['doc_id']}/conversation/turns", params=params)
    assert response.status_code == 200, response.json()
    return response.json()


def test_a_page_stops_at_the_byte_budget_before_the_count_limit_and_says_so(client, conversation, admin_user):
    seed_bodies(conversation, admin_user, 5, "x" * 60_000)

    first = page(client, conversation, limit=50)
    rest = page(client, conversation, after_seq=first["next_after_seq"])

    assert [t["seq"] for t in first["turns"]] == [1, 2, 3, 4]
    assert first["truncated_by"] == "bytes" and first["has_more"] is True and first["next_after_seq"] == 4
    assert [t["seq"] for t in rest["turns"]] == [5] and rest["truncated_by"] is None and rest["has_more"] is False


def test_turns_that_add_up_to_exactly_the_budget_all_fit(client, conversation, admin_user):
    seed_bodies(conversation, admin_user, 4, "x" * (BUDGET // 4 - OVERHEAD))

    result = page(client, conversation)

    assert [t["seq"] for t in result["turns"]] == [1, 2, 3, 4]
    assert result["truncated_by"] is None and result["has_more"] is False and result["next_after_seq"] is None


def test_one_more_byte_over_the_budget_drops_the_last_turn(client, conversation, admin_user):
    seed_bodies(conversation, admin_user, 3, "x" * (BUDGET // 4 - OVERHEAD))
    chats.add_user_turn(conversation, admin_user, "x" * (BUDGET // 4 - OVERHEAD + 1))   # the total is one byte over

    result = page(client, conversation)
    rest = page(client, conversation, after_seq=result["next_after_seq"])

    assert [t["seq"] for t in result["turns"]] == [1, 2, 3]
    assert result["truncated_by"] == "bytes" and result["has_more"] is True and result["next_after_seq"] == 3
    assert [t["seq"] for t in rest["turns"]] == [4] and rest["truncated_by"] is None


def test_the_budget_counts_bytes_not_characters(client, conversation, admin_user):
    seed_bodies(conversation, admin_user, 5, "한" * 20_000)   # 60,000 bytes, 20,000 characters each

    result = page(client, conversation)

    assert [t["seq"] for t in result["turns"]] == [1, 2, 3, 4] and result["truncated_by"] == "bytes"


def test_going_backward_is_cut_by_the_budget_too(client, conversation, admin_user):
    seed_bodies(conversation, admin_user, 5, "x" * 60_000)

    result = page(client, conversation, before_seq=6)

    assert [t["seq"] for t in result["turns"]] == [2, 3, 4, 5]
    assert result["truncated_by"] == "bytes" and result["prev_before_seq"] == 2


def test_the_first_turn_of_a_page_is_delivered_even_when_it_alone_exceeds_the_budget(
        client, conversation, admin_user, turn_byte_budget):
    turn_byte_budget(1_000)
    seed_bodies(conversation, admin_user, 2, "x" * 5_000)

    first = page(client, conversation)
    second = page(client, conversation, after_seq=first["next_after_seq"])

    assert [t["seq"] for t in first["turns"]] == [1] and first["truncated_by"] == "bytes"
    assert [t["seq"] for t in second["turns"]] == [2]       # paging always makes progress


def test_a_budget_of_zero_turns_byte_cutting_off(client, conversation, admin_user, turn_byte_budget):
    turn_byte_budget(0)
    seed_bodies(conversation, admin_user, 5, "x" * 60_000)

    result = page(client, conversation)

    assert [t["seq"] for t in result["turns"]] == [1, 2, 3, 4, 5] and result["truncated_by"] is None


def test_a_cursor_at_or_past_the_head_returns_an_empty_page(client, conversation, admin_user):
    seed_turns(conversation, admin_user, 3)

    at_head = page(client, conversation, after_seq=3)
    past_head = page(client, conversation, after_seq=99)

    for result in (at_head, past_head):
        assert result["turns"] == [] and result["has_more"] is False and result["next_after_seq"] is None
        assert result["head_seq"] == 3
