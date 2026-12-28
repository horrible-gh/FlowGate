from flowgate.infra import log_counts


def test_a_value_is_new_once_and_again_after_a_change():
    seen = [log_counts.changed("sweep", "a", value) for value in (17, 17, 16, 16, 17)]

    assert seen == [True, False, True, False, True]


def test_keys_and_topics_are_remembered_apart_and_none_is_a_value():
    assert log_counts.changed("reads", "a", None) is True
    assert log_counts.changed("reads", "a", None) is False
    assert log_counts.changed("reads", "b", None) is True
    assert log_counts.changed("other reads", "a", None) is True
