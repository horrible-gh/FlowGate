"""Requests a live chat run may not make: over the project limits, or aimed at a card it cannot use."""
import json

import pytest

from testkit.fakes.command_queue import command_controller  # noqa: F401 -- fixture
from testkit.fakes.interaction_chat import live_chat  # noqa: F401 -- fixture
from testkit.seed import delivery_gate

MIB = 1024 * 1024

# (overrides saved before the request, file name, bytes, status, code), in an order where an earlier limit
# never decides a later case.
FILE_LIMITS = [
    ({"max_filename_bytes": 16}, "a-much-too-long-name.txt", b"x", 422, "attachment_request_filename_too_long"),
    ({"blocked_extensions": ["exe"]}, "tool.exe", b"x", 422, "attachment_request_extension_blocked"),
    ({"max_pending_bytes_per_project": MIB}, "huge.txt", b"x" * (MIB + 1), 507, "attachment_request_storage_limit"),
    ({"max_file_bytes": 4}, "big.txt", b"12345", 413, "attachment_request_too_large"),
]


@pytest.fixture
def limit(client, chat_flow):
    """Save project overrides of the attachment request limits."""

    def save(**overrides):
        response = client.put(f"/api/v1/projects/{chat_flow['project_id']}/attachment-request-settings",
                              json={"overrides": overrides})
        assert response.status_code == 200, response.json()

    return save


def send(api_client, run, name="notes.txt", data=b"x", **meta):
    data_part = {"meta": json.dumps(meta)} if meta else None
    return api_client(token=run.token).post("/api/v1/attachment-requests", files={"file": (name, data)}, data=data_part)


def outcome(response):
    return response.status_code, response.json()["error"]["code"]


def test_a_file_outside_the_project_limits_is_refused(api_client, limit, chat_run):
    for overrides, name, data, status, code in FILE_LIMITS:
        limit(**overrides)

        response = send(api_client, chat_run, name=name, data=data)

        assert outcome(response) == (status, code), overrides


def test_requests_over_the_count_limits_are_refused(api_client, limit, chat_run):
    limit(max_pending_per_target=1)
    assert send(api_client, chat_run, name="one.txt").status_code == 201

    pending = send(api_client, chat_run, name="two.txt")
    limit(max_pending_per_target=50, max_requests_per_run=1)
    per_run = send(api_client, chat_run, name="three.txt")

    assert outcome(pending) == (429, "attachment_request_pending_limit")
    assert outcome(per_run) == (429, "attachment_request_run_limit")


def test_a_chat_target_it_may_not_use_is_refused(api_client, chat_run):
    required = send(api_client, chat_run, target={"node_key": " "})
    outside = send(api_client, chat_run, target={"flow_id": "elsewhere.none.0001", "node_key": "card"})

    assert outcome(required) == (422, "attachment_request_target_required")
    assert outcome(outside) == (403, "attachment_target_outside_flow")


def test_a_chat_target_card_that_is_missing_or_has_no_document_is_refused(api_client, admin_user, chat_flow,
                                                                          start_run):
    keys = delivery_gate.gate_flow(chat_flow, admin_user)
    run = start_run()

    missing = send(api_client, run, target={"node_key": "no-such-card"})
    empty = send(api_client, run, target={"node_key": keys["gate"]})

    assert outcome(missing) == (404, "attachment_target_card_not_found")
    assert outcome(empty) == (409, "attachment_target_document_missing")
