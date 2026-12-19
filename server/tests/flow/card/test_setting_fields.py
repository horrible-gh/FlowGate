"""Card setting rules (``settings.fields``): which settings a card kind has, which values fit, how stored values
are shown and what a card's AI result is followed by."""
import pytest

from flowgate.flow.card.settings import fields


def check(name, value, kind="run"):
    return fields.check_value(fields.field_of(kind, name), value, repeat_choices=(-1, 0, 1, 2, 3),
                              team_exists=lambda team: team == "team_ok", ai_exists=lambda ai: ai == "ai_ok")


@pytest.mark.parametrize("node_type, doc_type, kind", [
    ("custom", None, "run"), ("gate", None, "check"), ("document", "r", "requirement"),
    ("document", "B", "requirement"),
    ("document", "TS", "test"), ("document", "WP", "plan"), ("document", "N", "run"), ("document", "ZZ", None),
    ("join", None, None),
])
def test_card_kind_follows_the_node_type(node_type, doc_type, kind):
    assert fields.card_kind(node_type, doc_type) == kind


def test_every_card_kind_has_the_hold_and_only_its_own_settings():
    assert fields.field_of("requirement", "hold") is fields.HOLD
    assert fields.field_of("run", "auto_approve") is None
    assert fields.field_of("check", "auto_approve") is not None
    assert fields.fields_of("requirement") == ()


@pytest.mark.parametrize("name, value, stored", [
    ("time_limit_sec", 10, 1800), ("time_limit_sec", 3600, 3600), ("time_limit_sec", 10 ** 6, 14400),
    ("instruction", "omit", "omit"), ("restart", -1, -1), ("verify_max_runs", 25, 25),
    ("run_note", "Write tests first.", "Write tests first."), ("run_ai", " ai_ok ", "ai_ok"),
])
def test_fitting_values_are_normalized(name, value, stored):
    assert check(name, value) == stored


@pytest.mark.parametrize("name, value, reason", [
    ("time_limit_sec", "60", "not_an_integer"), ("instruction", "skip", "not_a_choice"),
    ("restart", True, "not_a_choice"), ("restart", 9, "not_a_choice"), ("verify_max_runs", 0, "out_of_range"),
    ("run_note", "a\x00b", "invalid_text"), ("run_ai", "ai_gone", "unknown_ai"), ("run_ai", "  ", "not_a_text"),
])
def test_values_that_do_not_fit_are_refused_with_a_reason(name, value, reason):
    with pytest.raises(fields.InvalidValue) as refused:
        check(name, value)

    assert refused.value.reason == reason


@pytest.mark.parametrize("value, reason", [(1, "not_a_boolean"), ("yes", "not_a_boolean")])
def test_check_card_switches_take_booleans_only(value, reason):
    with pytest.raises(fields.InvalidValue) as refused:
        check("push", value, kind="check")

    assert refused.value.reason == reason


def test_old_minutes_settings_are_read_as_seconds():
    assert fields.setting_input("time_limit", 30) == ("time_limit_sec", 1800)
    assert fields.setting_input("verify_run_minutes", "x") == ("verify_run_sec", "x")
    assert fields.setting_input("instruction", "use") == ("instruction", "use")
    assert fields.seconds_settings({"time_limit": 60}) == {"time_limit_sec": 3600}
    assert fields.seconds_settings({"time_limit": 60, "time_limit_sec": 2000}) == {"time_limit_sec": 2000}


@pytest.mark.parametrize("stored, seconds", [({}, 900), ({"verify_run_sec": 5}, 60), ({"verify_run_sec": 600}, 600),
                                             ({"verify_run_sec": "x"}, 900)])
def test_seconds_value_falls_back_and_keeps_to_its_range(stored, seconds):
    assert fields.seconds_value(stored, "verify_run_sec", 900) == seconds


def test_view_shows_stored_values_and_defaults_in_order():
    shown = fields.view("run", {"instruction": "omit", "time_limit_sec": 3600}, (0, 1), {"time_limit_sec": 2400})

    assert list(shown)[0] == "instruction" and list(shown)[-1] == "hold"
    assert shown["instruction"] == {"value": "omit", "stored": True, "default": "use", "choices": ["use", "omit"]}
    assert shown["time_limit_sec"] == {"value": 3600, "stored": True, "default": 2400, "choices": None}
    assert shown["restart"]["choices"] == [0, 1]
    assert shown["verify_run_sec"]["value"] is None


# the same choices; only the default differs: a test card stops on an exhausted review count (F198)
@pytest.mark.parametrize("kind, default", [("run", "continue"), ("test", "stop"), ("plan", "continue")])
def test_review_ai_settings_of_a_work_card_a_test_card_and_a_plan_card_are_the_same(kind, default):
    names = [f.name for f in fields.fields_of(kind)]
    assert names.index("review_basis") + 1 == names.index("after_review_exhausted")
    shown = fields.view(kind, {}, (0, 1))
    assert shown["review_basis"] == {"value": "type", "stored": False, "default": "type", "choices": ["type", "last"]}
    assert shown["after_review_exhausted"] == {"value": default, "stored": False, "default": default,
                                               "choices": ["continue", "stop"]}
    assert fields.after_exhausted_default(kind) == default
    assert check("after_review_exhausted", "stop", kind=kind) == "stop"
    assert check("review_basis", "last", kind=kind) == "last"
    with pytest.raises(fields.InvalidValue):
        check("after_review_exhausted", "skip", kind=kind)


def test_a_test_card_hands_its_stored_review_settings_on_like_a_work_card():
    stored = {"review_count": 2, "review_basis": "last", "after_review_exhausted": "stop"}
    plan = fields.run_plan("test", stored, "document", "TS")

    assert plan["settings"]["review_basis"] == "last" and plan["settings"]["after_review_exhausted"] == "stop"
    assert "after_review_exhausted" not in fields.run_plan("test", {"review_count": 2}, "document", "TS")["settings"]


def test_check_card_switch_stored_null_reads_false_and_an_old_choice_reads_default():
    shown = fields.view("check", {"push": None, "merge_target": "release/1"}, ())

    assert shown["push"]["value"] is False
    assert shown["merge_target"]["value"] is None


@pytest.mark.parametrize("kind, stored, after", [
    ("run", {}, "approve"), ("run", {"review_count": 0}, "approve"), ("run", {"review_count": 2}, "review"),
    ("test", {"review_count": -1}, "review"), ("plan", {"review_count": True}, "approve"),
    ("check", {"review_count": 2}, None), ("requirement", {}, None),
])
def test_ai_result_is_followed_by_a_review_or_an_approval(kind, stored, after):
    assert fields.after_result(kind, stored) == after


@pytest.mark.parametrize("stored, rework, restart", [
    ({"review_count": 1}, 7200, 2), ({"review_count": 1, "time_limit_sec": 1800}, 1800, 2),
    ({"review_count": 1, "time_limit_sec": 3600, "restart": -5}, 3600, 0),
    ({"review_count": 1, "restart": -1}, 7200, -1),
])
def test_review_loop_budget_follows_the_card_settings(stored, rework, restart):
    loop = fields.review_loop(stored, reviewer="ai_review", reworker="ai_run")

    assert (loop["rework_timeout_sec"], loop["failure_restart_max_attempts"]) == (rework, restart)
    assert loop["total_timeout_sec"] == fields.LOOP_TOTAL_TIMEOUT_SEC
    assert loop["review_criteria"] == "document_type_default"


def test_answer_rework_loop_is_one_rework_hop_without_review_rounds():
    loop = fields.answer_rework_loop({"review_count": 0}, reworker="ai_run")

    assert loop["review_count"] == 1 and loop["reviewer_provider_id"] == "ai_run"
    assert loop[fields.ANSWER_REWORK_ONLY_KEY] is True and loop[fields.ANSWER_REWORK_KEY] is True
    assert fields.ANSWER_REWORK_KEY not in fields.review_loop({"review_count": 1}, reviewer="r", reworker="w")


def test_instruction_and_result_types_follow_the_instruction_setting():
    assert fields.instruction_stage("custom", None, {}) == "T"
    assert fields.instruction_stage("custom", None, {"instruction": "omit"}) is None
    assert fields.result_doc_type("custom", None, {}) == "TR"
    assert fields.result_doc_type("custom", None, {}, one_stage=True) is None
    assert fields.result_doc_type("custom", None, {"instruction": "omit"}) == "TR"
    assert fields.result_doc_type("gate", None, {}) is None
    assert fields.instruction_provider({"run_ai": "r"}) == "r"
    assert fields.instruction_provider({"run_ai": "r", "instruction_ai": "i"}) == "i"
