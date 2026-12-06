import re

import pytest

from flowgate.account.identity.auth import jwt_service, session_store
from flowgate.account.identity.users import admin as user_admin
from flowgate.infra.events import publisher
from testkit import seed, wait

FRAME_ID = re.compile(r"sse_\d{8}_\d{6}_[0-9a-f]{6}")


def event(audience, event_type="group_view_refresh", **fields):
    return publisher.FlowEvent(event_type=event_type, payload=fields.pop("payload", {}), audience=audience, **fields)


@pytest.fixture
def member(api_client, store):
    """A signed-in user and the client of the stream the test opens for that user."""
    user = seed.users.create_user()
    return user, api_client(user)


def logout(api_client, client):
    """Sign the user out from a second client, as another device would."""
    assert api_client(token=client.token).post("/auth/logout", json={}).status_code == 200


def test_published_event_arrives_as_a_named_frame(member, sse_server):
    user, client = member
    connection = sse_server.connect(client)
    sse_server.deliver(event(user["user_id"], payload={"n": 1}, group_id="g1"))
    sse_server.stop()
    [frame] = connection.frames()
    assert frame["event"] == "group_view_refresh"
    assert FRAME_ID.fullmatch(frame["id"])
    assert frame["data"]["event_type"] == "group_view_refresh"
    assert (frame["data"]["payload"], frame["data"]["project"], frame["data"]["group_id"], frame["data"]["doc_id"]) == (
        {"n": 1}, None, "g1", None)
    assert connection.finish().status_code == 200


def test_event_for_another_user_does_not_arrive(member, sse_server):
    user, client = member
    other = seed.users.create_user()
    connection = sse_server.connect(client)
    sse_server.deliver(event(user["user_id"], payload={"for": "me"}))
    assert publisher.publish_event_threadsafe(event(other["user_id"], payload={"for": "other"})) == 0
    sse_server.stop()
    assert [frame["data"]["payload"] for frame in connection.frames()] == [{"for": "me"}]


def test_idle_stream_sends_named_ping_frames(member, sse_server, fast_heartbeat):
    user, client = member
    connection = sse_server.connect(client)
    sse_server.deliver(event(user["user_id"]))
    wait.never(lambda: False, duration=0.5, message="unreachable")
    sse_server.stop()
    frames = connection.frames(ignore_ping=False)
    pings = [frame for frame in frames if frame["event"] == "ping"]
    assert len(pings) >= 3 and all(frame["data"] == {} for frame in pings)
    assert all(FRAME_ID.fullmatch(frame["id"]) for frame in pings)
    assert [frame["event"] for frame in frames if frame["event"] != "ping"] == ["group_view_refresh"]
    assert "auth_revoked" not in {frame["event"] for frame in frames}


def test_stream_ends_with_auth_revoked_when_the_login_is_revoked_while_idle(member, sse_server, api_client,
                                                                          fast_heartbeat):
    user, client = member
    connection = sse_server.connect(client)
    sse_server.wait_subscribed()
    logout(api_client, client)
    frames = connection.frames()
    assert [frame["event"] for frame in frames] == ["auth_revoked"]
    assert frames[-1]["data"] == {"reason": "token_revoked"}
    assert FRAME_ID.fullmatch(frames[-1]["id"])
    assert publisher.publish_event_threadsafe(event(user["user_id"])) == 0


def test_event_queued_after_a_revocation_is_withheld_and_the_stream_ends(member, sse_server, api_client):
    user, client = member
    connection = sse_server.connect(client)
    sse_server.wait_subscribed()
    logout(api_client, client)
    assert publisher.publish_event_threadsafe(event(user["user_id"], payload={"n": 2})) == 1
    frames = connection.frames()
    assert [frame["event"] for frame in frames] == ["auth_revoked"]


def test_transient_check_failure_while_idle_ends_the_stream_without_auth_revoked(
        member, sse_server, auth_lookup, fast_heartbeat):
    _user, client = member
    connection = sse_server.connect(client)
    sse_server.wait_subscribed()
    auth_lookup.fail()
    assert connection.frames() == []
    assert connection.finish().status_code == 200


def test_event_queued_while_the_login_cannot_be_checked_is_withheld(member, sse_server, auth_lookup):
    user, client = member
    connection = sse_server.connect(client)
    sse_server.wait_subscribed()
    auth_lookup.fail()
    assert publisher.publish_event_threadsafe(event(user["user_id"], payload={"n": 1})) == 1
    # The stream has taken the event and failed the check made right before delivering it.
    wait.until(lambda: auth_lookup.failures >= 1, timeout=20, message="the delivery check never ran")
    sse_server.stop()
    assert connection.frames() == []
    assert connection.finish().status_code == 200
    assert publisher.publish_event_threadsafe(event(user["user_id"])) == 0


def test_stream_of_a_project_receives_only_broadcasts_for_it(api_client, store, sse_server):
    admin = seed.users.create_admin()
    project = seed.projects.create_project(admin)
    client = api_client(admin)
    connection = sse_server.connect(client, params={"project": project["project_id"]})
    sse_server.deliver(event("*", payload={"where": "mine"}, project=project["project_id"]))
    assert publisher.broadcast_event_threadsafe(event("*", payload={"where": "other"}, project="beta")) == 0
    sse_server.stop()
    assert [frame["data"]["payload"] for frame in connection.frames()] == [{"where": "mine"}]


def test_stream_without_a_project_receives_every_broadcast(member, sse_server):
    _user, client = member
    connection = sse_server.connect(client)
    sse_server.deliver(event("*", payload={"where": "any"}, project="beta"))
    sse_server.stop()
    frames = connection.frames()
    assert [(frame["data"]["payload"], frame["data"]["project"]) for frame in frames] == [({"where": "any"}, "beta")]


def test_reconnect_does_not_replay_what_was_missed(member, api_client, sse_server):
    user, client = member
    first = sse_server.connect(client)
    sse_server.deliver(event(user["user_id"], payload={"n": 1}))
    sse_server.stop()
    [seen] = first.frames()
    assert publisher.publish_event_threadsafe(event(user["user_id"], payload={"n": 2})) == 0
    second = sse_server.connect(api_client(user), headers={"Last-Event-ID": seen["id"]})
    sse_server.deliver(event(user["user_id"], payload={"n": 3}))
    sse_server.stop()
    assert [frame["data"]["payload"] for frame in second.frames()] == [{"n": 3}]


def test_open_stream_holds_one_subscription_that_ends_with_the_stream(member, sse_server):
    user, client = member
    connection = sse_server.connect(client)
    assert sse_server.deliver(event(user["user_id"])) == 1
    sse_server.stop()
    assert connection.finish().status_code == 200
    assert publisher.publish_event_threadsafe(event(user["user_id"])) == 0



def test_closed_stream_leaves_no_subscription(api_client, store, stopped_server):
    user = seed.users.create_user()
    token = api_client(user).token
    response = api_client().get("/api/v1/events/stream", params={"token": token})
    assert response.status_code == 200 and response.text == ""
    assert publisher.publish_event_threadsafe(event(user["user_id"])) == 0


def test_open_stream_ends_with_user_inactive_when_the_account_is_deactivated(member, sse_server, fast_heartbeat):
    user, client = member
    connection = sse_server.connect(client)
    sse_server.wait_subscribed()
    user_admin.deactivate_user(user["user_id"])
    frames = connection.frames()
    assert [frame["event"] for frame in frames] == ["auth_revoked"]
    assert frames[-1]["data"] == {"reason": "user_inactive"}


def test_open_stream_ends_with_session_revoked_when_only_the_session_is_revoked(member, sse_server, fast_heartbeat):
    user, client = member
    connection = sse_server.connect(client)
    sse_server.wait_subscribed()
    session_id = jwt_service.decode_token(client.token)["sid"]
    assert session_store.revoke_session(session_id, user["user_id"], "remote") is True
    frames = connection.frames()
    assert [frame["event"] for frame in frames] == ["auth_revoked"]
    assert frames[-1]["data"] == {"reason": "session_revoked"}


def test_stream_for_a_deactivated_user_is_refused_and_leaves_no_subscription(member, stopped_server):
    user, client = member
    user_admin.deactivate_user(user["user_id"])
    assert client.get("/api/v1/events/stream").status_code == 401
    assert publisher.publish_event_threadsafe(event(user["user_id"])) == 0


def test_single_failed_check_keeps_the_stream_open_and_later_events_still_arrive(
        member, sse_server, auth_lookup, fast_heartbeat):
    user, client = member
    connection = sse_server.connect(client)
    sse_server.wait_subscribed()
    auth_lookup.fail(times=1)
    wait.until(lambda: auth_lookup.failures == 1, timeout=20, message="the check never failed")
    sse_server.deliver(event(user["user_id"], payload={"n": 1}))
    sse_server.stop()
    frames = connection.frames()
    assert [frame["event"] for frame in frames] == ["group_view_refresh"]
