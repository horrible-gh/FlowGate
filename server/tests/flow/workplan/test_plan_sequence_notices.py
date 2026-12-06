"""Work plan sequence candidates: the notices ``note_missing``, ``steps_already_done`` and ``notes_discarded`` that the
dialog reads before a save (``POST /api/v1/documents/{doc_id}/work-plan/sequence-candidates``, user JWT)."""
from testkit.seed import flow_workplan, flow_workplan_sequence as seq, providers


def notice_of(view: dict, code: str) -> dict:
    return next(notice for notice in view["notifications"] if notice["code"] == code)


def test_candidates_list_the_instruction_rows_without_a_note_as_note_missing(client, plan):
    view = seq.candidates(client, plan, "replace_after").json()

    notice = notice_of(view, "note_missing")
    assert notice["severity"] == "warning" and notice["count"] == len(notice["row_indexes"]) == 3
    assert sorted(view["rows"][index]["type"] for index in notice["row_indexes"]) == ["N", "T", "T"]
    assert view["blockers"] == []


def test_candidates_of_a_step_whose_card_already_started_list_it_as_steps_already_done(client, flow, admin_user):
    plan = flow_workplan.create_plan(flow, admin_user, counts={"T": 1})
    card_id = flow_workplan.plan_cards(plan)[0]["card_id"]
    seq.decided_order(client, plan)
    seq.start_poured_row(client, flow, admin_user, plan, card_id)

    view = seq.candidates(client, plan, "replace_after").json()

    assert view["started_card_ids"] == [card_id] and view["blockers"] == []
    notice = notice_of(view, "steps_already_done")
    assert notice["severity"] == "info" and notice["count"] == 1
    assert notice["items"] == [{"card_id": card_id, "plan_key": "T#1"}]


def test_candidates_of_a_step_whose_provider_is_switched_off_list_it_as_provider_not_registered(client, flow, admin_user):
    plan = flow_workplan.create_plan(flow, admin_user, counts={"T": 1})
    provider = providers.register_provider()
    seq.set_step_provider(plan, "T#1", provider["id"])
    flow_workplan.disable_provider(provider["id"])

    view = seq.candidates(client, plan, "replace_after").json()

    notice = notice_of(view, "provider_not_registered")
    assert notice["severity"] == "warning" and notice["count"] == 1
    assert notice["items"] == [{"plan_key": "T#1", "provider_id": provider["id"]}]
    assert view["blockers"] == []


def test_candidates_that_replace_a_pending_row_with_a_note_list_the_note_as_notes_discarded(client, plan):
    seq.decided_order(client, plan)
    assert seq.edit_sequence(client, plan, [{"type": "T", "label": "Build", "note": "Warm the cache first"}]).status_code == 200

    view = seq.candidates(client, plan, "replace_after").json()

    notice = notice_of(view, "notes_discarded")
    assert notice["severity"] == "warning" and notice["count"] == len(notice["items"])
    assert {"type": "T", "label": "Build", "note": "Warm the cache first"} in notice["items"]
