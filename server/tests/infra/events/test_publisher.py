import pytest

from flowgate.infra.events import publisher
from flowgate.infra.events.event_types import EventType


def make_event(audience="u1", project=None, **payload):
    return publisher.FlowEvent(event_type=EventType.GROUP_VIEW_REFRESH, payload=payload,
                               audience=audience, project=project)


def test_event_is_delivered_to_its_audience_only(event_sink):
    event_sink.subscribe("u1")
    event_sink.subscribe("u2")
    assert publisher.publish_event_threadsafe(make_event("u1", n=1)) == 1
    received = event_sink.drain()
    assert [event.payload for event in received] == [{"n": 1}]
    assert received[0].audience == "u1"


def test_event_without_subscriber_is_delivered_to_nobody(event_sink):
    assert publisher.publish_event_threadsafe(make_event("nobody")) == 0


def test_closed_subscription_receives_nothing(event_sink):
    event_sink.subscribe("u1")
    event_sink.close()
    assert publisher.publish_event_threadsafe(make_event("u1")) == 0


def test_two_connections_of_one_user_both_receive(event_sink):
    event_sink.subscribe("u1")
    event_sink.subscribe("u1")
    assert publisher.publish_event_threadsafe(make_event("u1")) == 2


@pytest.mark.parametrize("subscriber_project, event_project, delivered", [
    ("alpha", "alpha", 1),
    ("alpha", "beta", 0),
    (None, "beta", 1),
    ("alpha", None, 1),
    (None, None, 1),
])
def test_broadcast_follows_project_routing(event_sink, subscriber_project, event_project, delivered):
    event_sink.subscribe("u1", subscriber_project)
    assert publisher.broadcast_event_threadsafe(make_event("*", project=event_project)) == delivered
    assert len(event_sink.drain()) == delivered


def test_broadcast_reaches_every_user(event_sink):
    event_sink.subscribe("u1", "alpha")
    event_sink.subscribe("u2", "alpha")
    event_sink.subscribe("u3", "beta")
    assert publisher.broadcast_event_threadsafe(make_event("*", project="alpha")) == 2


def test_audience_publish_ignores_the_project_filter(event_sink):
    event_sink.subscribe("u1", "alpha")
    assert publisher.publish_event_threadsafe(make_event("u1", project="beta")) == 1


def test_nowait_broadcast_reports_the_delivered_count(event_sink):
    event_sink.subscribe("u1")
    assert publisher.broadcast_event_nowait(make_event("*")) == 1


def test_routing_counters_follow_the_broadcasts(event_sink):
    event_sink.subscribe("u1", "alpha")
    event_sink.subscribe("u2", "beta")
    publisher.reset_routing_stats()
    publisher.broadcast_event_threadsafe(make_event("*", project="alpha"))
    publisher.broadcast_event_threadsafe(make_event("*"))
    stats = publisher.get_routing_stats()
    assert stats == {"broadcasts": 2, "delivered": 3, "skipped_other_project": 1,
                     "events_without_project": 1, "fallback_deliveries": 2}
    publisher.reset_routing_stats()
    assert set(publisher.get_routing_stats().values()) == {0}


def test_routing_counters_are_a_copy(event_sink):
    publisher.reset_routing_stats()
    publisher.get_routing_stats()["broadcasts"] = 99
    assert publisher.get_routing_stats()["broadcasts"] == 0


def test_full_queue_drops_the_oldest_event(event_sink):
    event_sink.subscribe("u1")
    for number in range(101):
        assert publisher.publish_event_threadsafe(make_event("u1", n=number)) == 1
    numbers = [event.payload["n"] for event in event_sink.drain()]
    assert len(numbers) == 100
    assert numbers[0] == 1 and numbers[-1] == 100


def test_event_carries_a_utc_timestamp_by_default():
    event = make_event()
    assert event.timestamp.endswith("+00:00")


def test_event_types_are_unique_text_values():
    values = [member.value for member in EventType]
    assert len(values) == len(set(values))
    assert all(isinstance(value, str) and value == value.lower() for value in values)
    assert EventType.GROUP_VIEW_REFRESH == "group_view_refresh"
