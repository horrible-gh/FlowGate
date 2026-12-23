"""Terminal HTTP routes: status, opening a session (one-time ticket) and closing it."""
import pytest

from testkit import seed

CREATE_FIELDS = {"session_id", "cwd", "ticket", "ticket_expires_in", "resumed"}


def refusal(response):
    """The route's own error body: the code and the message under ``error``."""
    return response.json()["error"]["code"]


# -- GET /api/v1/terminal/status ---------------------------------------------------------------


def test_status_of_an_administrator_without_sessions_is_allowed(client, terminal):
    response = client.get("/api/v1/terminal/status")

    assert response.status_code == 200
    assert response.json() == {"enabled": True, "allowed": True, "reason": None, "max_sessions": 3,
                               "active_sessions": 0, "flow_session_id": None}


def test_status_of_a_project_member_who_is_not_an_administrator_is_not_allowed(member_client, flow, terminal):
    response = member_client.get("/api/v1/terminal/status", params={"flow_id": flow["group_id"]})

    assert response.status_code == 200
    assert response.json() == {"enabled": True, "allowed": False, "reason": "not_admin", "max_sessions": 3,
                               "active_sessions": 0, "flow_session_id": None}


def test_status_without_login_is_refused(anonymous_client, terminal):
    response = anonymous_client.get("/api/v1/terminal/status")

    assert response.status_code == 401


def test_status_of_a_flow_the_user_has_no_role_in_is_refused(outsider_client, flow, terminal):
    response = outsider_client.get("/api/v1/terminal/status", params={"flow_id": flow["group_id"]})

    assert response.status_code == 403


def test_status_of_an_unknown_flow_is_refused_before_the_route(client, terminal):
    response = client.get("/api/v1/terminal/status", params={"flow_id": "no-such-flow"})

    assert response.status_code == 404
    assert response.json() == {"detail": "Resource not found"}


def test_status_counts_open_sessions_and_names_the_session_of_the_flow(client, open_session, flow, new_flow, terminal):
    other = new_flow()
    first = open_session()
    open_session(flow_id=other["group_id"])

    body = client.get("/api/v1/terminal/status", params={"flow_id": flow["group_id"]}).json()

    assert body["active_sessions"] == 2
    assert body["flow_session_id"] == first["session_id"]


def test_status_frees_the_slot_of_a_ticket_nobody_used(client, open_session, flow, terminal):
    open_session()
    terminal.clock.advance(31)

    body = client.get("/api/v1/terminal/status", params={"flow_id": flow["group_id"]}).json()

    assert body["active_sessions"] == 0 and body["flow_session_id"] is None


def test_status_without_a_holder_still_allows_the_terminal(client, flow, terminal):
    terminal.holder.down = True

    response = client.get("/api/v1/terminal/status", params={"flow_id": flow["group_id"]})

    assert response.status_code == 200
    assert response.json()["allowed"] is True and response.json()["flow_session_id"] is None


# -- GET /api/v1/terminal/sessions -------------------------------------------------------------


def test_list_shows_the_live_shells_of_the_caller_only(client, flow, new_flow, base_checkout, actor, second_admin,
                                                       terminal):
    other = new_flow()
    first, _ = terminal.start(actor, flow["group_id"])
    second, conn = terminal.start(actor, other["group_id"])
    terminal.manager.release(conn)
    terminal.start(second_admin, flow["group_id"])
    terminal.ptys[1].children = True

    response = client.get("/api/v1/terminal/sessions")

    assert response.status_code == 200
    used = {shell["session_id"]: shell["last_used_at"] for shell in terminal.holder.shells()}
    assert response.json() == {"max_sessions": 3, "sessions": [
        {"session_id": first["session_id"], "flow_id": flow["group_id"], "flow_name": flow["title"], "busy": False,
         "attached": True, "last_used_at": used[first["session_id"]]},
        {"session_id": second["session_id"], "flow_id": other["group_id"], "flow_name": other["title"], "busy": True,
         "attached": False, "last_used_at": used[second["session_id"]]}]}


def test_list_without_login_is_refused(anonymous_client, terminal):
    response = anonymous_client.get("/api/v1/terminal/sessions")

    assert response.status_code == 401


def test_list_is_for_administrators(member_client, terminal):
    response = member_client.get("/api/v1/terminal/sessions")

    assert response.status_code == 403
    assert refusal(response) == "terminal_not_admin"


@pytest.mark.parametrize("method, path", [("GET", "sessions"), ("POST", "sessions"), ("DELETE", "sessions/ts_1")])
def test_routes_answer_unavailable_without_a_holder(client, flow, base_checkout, terminal, method, path):
    terminal.holder.down = True

    response = client.request(method, f"/api/v1/terminal/{path}",
                              json={"flow_id": flow["group_id"]} if method == "POST" else None)

    assert response.status_code == 503
    assert refusal(response) == "terminal_unavailable"


# -- POST /api/v1/terminal/sessions ------------------------------------------------------------


def test_administrator_opens_a_session_with_a_one_time_ticket(client, flow, base_checkout, terminal):
    response = client.post("/api/v1/terminal/sessions", json={"flow_id": flow["group_id"], "cols": 120, "rows": 40})

    assert response.status_code == 201
    body = response.json()
    assert set(body) == CREATE_FIELDS
    assert body["session_id"].startswith("ts_") and body["ticket"]
    assert len(body["ticket"]) >= 32 and body["ticket"] != body["session_id"]   # the ticket is a secret of its own
    assert body["ticket_expires_in"] == 30
    assert body["cwd"] == str(base_checkout)
    assert terminal.ptys == []                       # no shell exists before the socket redeems the ticket


def test_dimensions_default_and_extra_fields_are_ignored(client, flow, base_checkout, terminal):
    response = client.post("/api/v1/terminal/sessions", json={"flow_id": flow["group_id"], "unused": True})

    assert response.status_code == 201
    terminal.manager.connect(terminal.manager.redeem(response.json()["ticket"]))
    assert terminal.ptys[0].size == (80, 24)


def test_session_creation_without_login_is_refused(anonymous_client, flow, terminal):
    response = anonymous_client.post("/api/v1/terminal/sessions", json={"flow_id": flow["group_id"]})

    assert response.status_code == 401


def test_member_who_is_not_an_administrator_cannot_open_a_session(member_client, flow, terminal):
    response = member_client.post("/api/v1/terminal/sessions", json={"flow_id": flow["group_id"]})

    assert response.status_code == 403
    assert refusal(response) == "terminal_not_admin"


def test_user_without_a_role_in_the_project_cannot_open_a_session(outsider_client, flow, terminal):
    response = outsider_client.post("/api/v1/terminal/sessions", json={"flow_id": flow["group_id"]})

    assert response.status_code == 403


@pytest.mark.parametrize("payload", [{}, {"flow_id": ""}, {"cols": 80}])
def test_session_request_without_a_flow_is_refused(client, terminal, payload):
    response = client.post("/api/v1/terminal/sessions", json=payload)

    assert response.status_code == 422


@pytest.mark.parametrize("fields", [{"cols": 0}, {"rows": 0}, {"cols": 1001}, {"rows": 1001}, {"cols": "wide"},
                                    {"client_id": "c" * 65}])
def test_session_request_with_invalid_fields_is_refused(client, flow, base_checkout, actor, terminal, fields):
    response = client.post("/api/v1/terminal/sessions", json={"flow_id": flow["group_id"], **fields})

    assert response.status_code == 422
    assert terminal.open_count(actor) == 0


def test_unknown_flow_is_refused_before_the_route(client, terminal):
    response = client.post("/api/v1/terminal/sessions", json={"flow_id": "no-such-flow"})

    assert response.status_code == 404
    assert response.json() == {"detail": "Resource not found"}


def test_flow_without_a_working_folder_is_a_conflict(client, flow, actor, terminal):
    response = client.post("/api/v1/terminal/sessions", json={"flow_id": flow["group_id"]})

    assert response.status_code == 409
    assert refusal(response) == "terminal_cwd_unavailable"
    assert response.json()["flow_id"] == flow["group_id"]
    assert terminal.open_count(actor) == 0


def test_second_request_for_the_same_flow_gets_the_shell_that_lives(client, flow, base_checkout, actor, terminal):
    first, _ = terminal.start(actor, flow["group_id"])

    response = client.post("/api/v1/terminal/sessions", json={"flow_id": flow["group_id"]})

    assert response.status_code == 200
    body = response.json()
    assert set(body) == CREATE_FIELDS and body["resumed"] is True
    assert (body["session_id"], body["cwd"]) == (first["session_id"], str(base_checkout))
    assert len(terminal.ptys) == 1


def test_fourth_session_of_one_person_is_a_conflict(client, open_session, new_flow, terminal):
    for _ in range(3):
        open_session(flow_id=new_flow()["group_id"])

    response = client.post("/api/v1/terminal/sessions", json={"flow_id": new_flow()["group_id"]})

    assert response.status_code == 409
    assert refusal(response) == "terminal_session_limit"
    assert response.json()["max_sessions"] == 3


def test_another_administrator_gets_a_session_of_their_own(api_client, open_session, flow, terminal):
    first = open_session()
    colleague = api_client(seed.users.create_admin())

    response = colleague.post("/api/v1/terminal/sessions", json={"flow_id": flow["group_id"]})

    assert response.status_code == 201
    assert response.json()["session_id"] != first["session_id"]


# -- DELETE /api/v1/terminal/sessions/{session_id} ---------------------------------------------


def test_owner_closes_a_session_and_the_slot_is_free_again(client, open_session, flow, terminal):
    created = open_session()

    response = client.delete(f"/api/v1/terminal/sessions/{created['session_id']}")

    assert response.status_code == 204 and response.content == b""
    assert open_session()["session_id"] != created["session_id"]


def test_closing_a_session_twice_is_not_found(client, open_session, terminal):
    created = open_session()
    client.delete(f"/api/v1/terminal/sessions/{created['session_id']}")

    response = client.delete(f"/api/v1/terminal/sessions/{created['session_id']}")

    assert response.status_code == 404
    assert refusal(response) == "terminal_session_not_found"


def test_closing_an_unknown_session_is_not_found(client, terminal):
    response = client.delete("/api/v1/terminal/sessions/ts_unknown")

    assert response.status_code == 404
    assert refusal(response) == "terminal_session_not_found"


def test_another_administrator_cannot_close_the_session(api_client, open_session, actor, terminal):
    created = open_session()
    colleague = api_client(seed.users.create_admin())

    response = colleague.delete(f"/api/v1/terminal/sessions/{created['session_id']}")

    assert response.status_code == 404
    assert terminal.open_count(actor) == 1


def test_member_who_is_not_an_administrator_cannot_close_a_session(member_client, open_session, actor, terminal):
    created = open_session()

    response = member_client.delete(f"/api/v1/terminal/sessions/{created['session_id']}")

    assert response.status_code == 403
    assert refusal(response) == "terminal_not_admin"
    assert terminal.open_count(actor) == 1


def test_session_closing_without_login_is_refused(anonymous_client, open_session, actor, terminal):
    created = open_session()

    response = anonymous_client.delete(f"/api/v1/terminal/sessions/{created['session_id']}")

    assert response.status_code == 401
    assert terminal.open_count(actor) == 1
