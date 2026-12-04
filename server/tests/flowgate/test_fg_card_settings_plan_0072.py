"""the work plan (WP) card's settings: the AI pre-instruction writing switch and the run block.

The WP card had no settings (``fields.card_kind`` None). The Inspector's WP settings tab now reads and writes them
through the existing card settings GET / PATCH (one value per change, the same locks and refusals), as values only:

- the switch (``pre_instruction_auto``) is its own card value — stored, read again, back to the default with null —
  and turning it off (or on) touches no document: the plan's Steps keep their pre-instructions and attachments;
- the run block (work AI, restart, review AI, review count, time limit, review basis) is the card's, not the
  plan's Steps' ``provider_id`` / ``reviewer_provider_id``. the earlier change the earlier implementation — the earlier implementation revised: a run
  reads it now. ``uses_ai`` is true for a plan card with its work AI stored (or an explicit AI assignee), ``run_plan``
  hands that AI, the time limit and the restarts on (no instruction stage, no result type) and ``after_result`` gives
  its AI result the run cards' review / approval. The switch is still read by nothing (no pre-instruction writer).
  The run itself is tested in ``test_fg_wp_ai_run_0083``.

The fixtures are the card settings suite's (``test_fg_card_settings``: a real SQLite DB with every migration and the
Graph / card settings routes over a TestClient).
"""
from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from test_fg_card_settings import (  # noqa: F401  (pytest fixtures and helpers of the card settings suite)
    legacy_cards, pre_feature_attempts,
    FB,
    _sql,
    db_path,
    env,
    get_settings,
    node,
    put_draft,
    setting,
    shown,
    stored_rows,
)
# (T): this suite's cards are cards made before the AI role feature (their legacy fields:
# assignee, run_ai, review_count / review_ai — L-1 §2.4.5); the stage assignment feature stays on, so each new attempt
# runs the assigned path (L-2) resolved from those fields. Pre-feature attempts are made explicitly
# (``pre_feature_attempts``) by the tests of the pre-feature contract.
pytestmark = pytest.mark.usefixtures("legacy_cards")

PLAN_FIELDS = ["pre_instruction_auto", "run_ai", "restart", "review_ai", "review_count", "time_limit_sec",
               "review_basis", "after_review_exhausted", "hold"]


def _plan_card(env) -> str:
    first = put_draft(env, FB, 0, [node("tmp_wp", "WP")])
    return first["key_map"]["tmp_wp"]


def _documents(env) -> list[dict]:
    return _sql(env["db"], "SELECT * FROM documents WHERE group_id = ? ORDER BY doc_id", (FB,))


def _files(root: Path) -> dict[str, str]:
    if not root.exists():
        return {}
    return {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(root.rglob("*")) if p.is_file()}


# ── pure ─────────────────────────────────────────────────────────────────────

def test_a_work_plan_card_has_the_plan_settings_and_its_run_takes_the_run_block_revised_0072_t3():
    """revised: the plan settings are as before; the run block now reaches the run."""
    from flowgate.flow.card.settings import fields as f

    assert f.card_kind("document", "WP") == f.PLAN and f.card_kind("document", "wp") == f.PLAN
    assert f.PLAN in f.CARD_KINDS
    assert [x.name for x in f.fields_of(f.PLAN)] == PLAN_FIELDS[:-1]
    assert f.field_of(f.PLAN, "instruction") is None and f.field_of(f.PLAN, "instruction_ai") is None
    switch = f.field_of(f.PLAN, "pre_instruction_auto")
    assert (switch.kind, switch.default) == (f.FLAG, False)
    stored = {"pre_instruction_auto": True, "run_ai": "aip_card", "restart": 1, "review_count": 2,
              "time_limit_sec": 7200, "review_basis": "last"}
    # revised: the work AI, time limit and restarts reach the run; the review step follows the review count;
    # still no instruction stage and no result type (the AI writes the WP itself).
    assert f.run_plan(f.PLAN, stored, "document", "WP") == {
        "settings": stored, "provider_id": "aip_card", "step_timeout_sec": 7200, "restart_max": 1}
    assert f.run_plan(f.PLAN, {}, "document", "WP") == {"settings": {}, "step_timeout_sec": 14400, "restart_max": 3}
    assert f.after_result(f.PLAN, stored) == f.REVIEW
    assert f.after_result(f.PLAN, {"run_ai": "aip_card"}) == f.APPROVE
    assert f.after_result(f.REQUIREMENT, {"review_count": 1}) is None and f.after_result(f.CHECK, {}) is None
    assert f.instruction_stage("document", "WP", stored) is None
    assert f.result_doc_type("document", "WP", {"instruction": "omit"}) is None


def test_the_switch_takes_a_boolean_only():
    from flowgate.flow.card.settings import fields as f

    switch = f.field_of(f.PLAN, "pre_instruction_auto")
    kw = {"repeat_choices": (-1, 0, 1), "team_exists": lambda _: True, "ai_exists": lambda _: True}
    assert f.check_value(switch, True, **kw) is True and f.check_value(switch, False, **kw) is False
    for bad in ("on", 1, 0, "true"):
        try:
            f.check_value(switch, bad, **kw)
        except f.InvalidValue as exc:
            assert exc.reason == "not_a_boolean"
        else:
            raise AssertionError(bad)


# ── read / write ─────────────────────────────────────────────────────────────

def test_a_work_plan_card_reads_its_defaults_and_saves_each_value_at_once(env):
    key = _plan_card(env)
    body = get_settings(env, FB, key)
    assert (body["card_kind"], body["locked"], list(body["fields"])) == ("plan", False, PLAN_FIELDS)
    assert shown(body) == {"pre_instruction_auto": False, "run_ai": None, "restart": 3, "review_ai": None,
                           "review_count": 0, "time_limit_sec": None, "review_basis": "type",
                           "after_review_exhausted": "continue", "hold": False}
    assert body["fields"]["pre_instruction_auto"]["choices"] == [True, False]
    assert not any(f["stored"] for f in body["fields"].values())

    on = setting(env, FB, key, "pre_instruction_auto", True)
    assert on["fields"]["pre_instruction_auto"] == {"value": True, "stored": True, "default": False,
                                                    "choices": [True, False]}
    assert stored_rows(env, FB, key) == {(key, "pre_instruction_auto"): "true"}
    assert shown(get_settings(env, FB, key))["pre_instruction_auto"] is True          # read again
    off = setting(env, FB, key, "pre_instruction_auto", False)
    assert off["fields"]["pre_instruction_auto"]["stored"] is True and shown(off)["pre_instruction_auto"] is False
    assert stored_rows(env, FB, key) == {(key, "pre_instruction_auto"): "false"}
    back = setting(env, FB, key, "pre_instruction_auto", None)
    assert back["fields"]["pre_instruction_auto"]["stored"] is False and stored_rows(env, FB, key) == {}

    for field, value in (("run_ai", "aip_card"), ("restart", -1), ("review_ai", "aip_assignee"),
                         ("review_count", 2), ("time_limit_sec", 7200), ("review_basis", "last")):
        setting(env, FB, key, field, value)
    again = get_settings(env, FB, key)
    assert {k: v for k, v in shown(again).items() if again["fields"][k]["stored"]} == {
        "restart": -1, "review_count": 2, "time_limit_sec": 7200, "review_basis": "last"}
    assert again["ai_roles"]["roles"]["execution"]["selected"]["provider_id"] == "aip_card"
    assert again["ai_roles"]["roles"]["review"]["selected"]["provider_id"] == "aip_assignee"


def test_values_outside_the_plan_settings_are_refused(env):
    key = _plan_card(env)
    for field, value, reason in (("pre_instruction_auto", "on", "not_a_boolean"),
                                 ("pre_instruction_auto", 1, "not_a_boolean"),
                                 ("run_ai", "aip_missing", "unknown_ai"), ("restart", 99, "not_a_choice"),
                                 ("time_limit_sec", "120", "not_an_integer"), ("review_basis", "all", "not_a_choice")):
        refused = setting(env, FB, key, field, value, expect=422)
        expected = ({"field": "value", "reason": "ai_not_selectable", "cause": "deleted"}
                    if field == "run_ai" else {"field": "value", "reason": reason})
        assert refused["error"]["params"]["errors"] == [expected], field
    for field in ("instruction", "instruction_ai", "delegation", "push"):
        refused = setting(env, FB, key, field, "use", expect=422)
        assert refused["error"]["params"]["errors"][0]["reason"] == "not_a_setting_of_this_card"
        assert refused["error"]["params"]["errors"][0]["card_kind"] == "plan"
    assert stored_rows(env, FB, key) == {}


def test_the_switch_and_the_run_block_touch_no_document(env, tmp_path):
    """Turning the switch on and off (and the run block) changes the card's setting rows only: the documents (the
    plan's body with its Steps' pre-instructions and attachments) and the stored files stay byte for byte."""
    key = _plan_card(env)
    storage = tmp_path / "storage"
    before_docs, before_files = _documents(env), _files(storage)
    for field, value in (("pre_instruction_auto", True), ("pre_instruction_auto", False), ("run_ai", "aip_card"),
                         ("review_count", 1), ("pre_instruction_auto", None)):
        setting(env, FB, key, field, value)
    assert _documents(env) == before_docs
    assert _files(storage) == before_files
    assert stored_rows(env, FB, key) == {(key, "review_count"): "1"}
    assert get_settings(env, FB, key)["ai_roles"]["roles"]["execution"]["selected"]["provider_id"] == "aip_card"


def test_a_work_plan_node_with_its_work_ai_hands_it_to_a_run_revised_0072_t3(env):
    """revised (formerly ``test_a_work_plan_node_hands_nothing_to_a_run``): a plan card
    with its work AI stored is an AI node and its run takes the work AI, time limit and restarts; it still has no
    result type of its own and no instruction stage. With nothing stored it stays a person's card."""
    from flowgate.flow.card.settings import settings

    key = _plan_card(env)
    row = {"node_key": key, "node_type": "document", "doc_type": "WP", "assignee_kind": None}
    assert settings.uses_ai(FB, row) is False                          # nothing stored: a person writes it
    for field, value in (("pre_instruction_auto", True), ("run_ai", "aip_card"), ("review_count", 2),
                         ("time_limit_sec", 7200), ("restart", 1)):
        legacy_setting(env, FB, key, field, value)
    assert settings.uses_ai(FB, row) is True
    plan = settings.run_settings(FB, row)
    assert {k: plan.get(k) for k in ("provider_id", "step_timeout_sec", "restart_max")} == {
        "provider_id": "aip_card", "step_timeout_sec": 7200, "restart_max": 1}
    assert "instruction" not in plan and "result_doc_type" not in plan
    assert settings.result_type(FB, row) is None
    assert settings.instruction_document(FB, row) == {}


# Fixture-only legacy fields for the pre-the earlier implementation execution contract.
from test_fg_card_settings import legacy_setting
