"""Plan bodies the server builds and reads back: ``initial_body``, ``auto_plan_body``, ``empty_recovery_body`` and ``load_body``."""
import json

import pytest

from testkit.seed import providers

OPUS = {"provider_id": "aip_opus", "display_name": "Claude Opus", "group_label": "Claude · CLI"}


def wp():
    from flowgate.flow.workplan.plan import service

    return service


def step_of(body, key):
    return next(s for s in body["steps"] if s["key"] == key)


def codes_of(body, project):
    with pytest.raises(wp().WorkPlanValidationError) as raised:
        wp().validate(body, project_id=project["project_id"])
    return [e["code"] for e in raised.value.errors]


def stored_path(plan):
    from flowgate.workspace.document.repository import documents

    return wp().plan_path_for_doc(documents.get_by_id(plan["doc_id"]))


# ── initial_body ──

def test_quantities_defaults_and_type_providers_shape_the_first_body(project):
    body = wp().initial_body(["D", "T", "TS"], [OPUS], project["project_id"], quantities={"D": 2, "T": 2, "TS": 1},
                             defaults={"provider_id": "aip_opus", "note": "공통 멘트"},
                             type_providers={"T": "aip_opus", "TS": "aip_opus"})

    saved = wp().validate(body, project_id=project["project_id"])

    assert saved["quantities"] == {"D": {"unit": "sheet", "count": 2}, "T": {"unit": "set", "count": 2},
                                   "TS": {"unit": "set", "count": 1}}
    assert saved["defaults"] == {"provider_id": "aip_opus", "note": "공통 멘트"}
    unlocked = [s for s in saved["steps"] if not s["locked"]]
    assert unlocked and all((s["provider_id"], s["provider_display_name"], s["origin"]) == ("aip_opus", "Claude Opus", "human")
                            for s in unlocked)
    assert wp().derived_title(saved, "ko") == "작업계획 — 설계 2장 · 작업 3세트"


def test_the_work_provider_goes_to_the_report_of_a_pair_but_never_to_the_server_assembled_one(project):
    body = wp().initial_body(["T", "TS"], [OPUS], project["project_id"], quantities={"T": 1, "TS": 1},
                             type_providers={"T": "aip_opus", "TS": "aip_opus"})

    assert [step_of(body, key)["provider_id"] for key in ("T#1", "TR#1", "TS#1")] == ["aip_opus"] * 3
    report = step_of(body, "TSR#1")
    assert (report["provider_id"], report["locked"], report["origin"]) == (None, True, "system")


def test_a_type_provider_outside_the_candidates_is_refused_by_the_validator(project):
    body = wp().initial_body(["D"], [OPUS], project["project_id"], quantities={"D": 1},
                             type_providers={"D": "aip_not_a_candidate"})

    assert codes_of(body, project) == ["provider_not_candidate"]


def test_a_registered_provider_outside_the_candidates_is_accepted_and_an_unknown_one_is_not(project):
    registered = providers.register_provider()
    body = wp().initial_body(["D"], [OPUS], project["project_id"], quantities={"D": 1})
    body["steps"][0].update(provider_id=registered["id"], provider_display_name=registered["name"])

    saved = wp().validate(body, project_id=project["project_id"])
    body["steps"][0].update(provider_id="aip_never_registered", provider_display_name="Never")

    assert saved["steps"][0]["provider_id"] == registered["id"]
    assert [c["provider_id"] for c in saved["provider_candidates"]] == ["aip_opus"]
    assert codes_of(body, project) == ["provider_not_candidate"]


def test_a_type_with_no_quantity_is_counted_as_zero_and_the_first_body_has_no_steps(project):
    body = wp().initial_body(["D", "T"], [OPUS], project["project_id"])

    saved = wp().validate(body, project_id=project["project_id"])

    assert {code: item["count"] for code, item in saved["quantities"].items()} == {"D": 0, "T": 0}
    assert saved["defaults"] == {"provider_id": None, "note": ""} and saved["steps"] == []
    assert wp().derived_title(saved, "ko") == "작업계획 — 설계 0장 · 작업 0세트"


# ── plans made without the dialog ──

def test_a_plan_opened_without_the_dialog_takes_its_quantities_from_the_workflow_sequence(project):
    items = [{"type": "D"}, {"type": "D"}, {"type": "T"}, {"type": "TR"}, {"type": "TS"}, {"type": "WP"}]

    body = wp().auto_plan_body(project["project_id"], items)

    counts = {code: item["count"] for code, item in body["quantities"].items()}
    assert (counts["D"], counts["T"], counts["TS"], counts["N"]) == (2, 1, 1, 0)
    assert [s["key"] for s in body["steps"] if s["type"] in ("D", "T", "TR", "TS", "TSR")] == [
        "D#1", "D#2", "T#1", "TR#1", "TS#1", "TSR#1"]


def test_a_plan_opened_without_the_dialog_offers_the_registered_providers_and_picks_a_default_among_them(project):
    registered = providers.register_provider()

    body = wp().auto_plan_body(project["project_id"], [{"type": "D"}])

    candidates = [c["provider_id"] for c in body["provider_candidates"]]
    assert registered["id"] in candidates and body["defaults"]["provider_id"] in candidates
    assert step_of(body, "D#1")["origin"] == "human"


def test_a_recovery_body_is_a_valid_plan_with_every_countable_type_at_zero(project):
    body = wp().empty_recovery_body(project["project_id"])

    saved = wp().validate(body, project_id=project["project_id"])

    assert saved["steps"] == [] and saved["counted_types"] == [e["code"] for e in wp().list_countable_types(project["project_id"])]
    assert all(item["count"] == 0 for item in saved["quantities"].values())


# ── load_body ──

def test_a_file_that_is_gone_cannot_be_loaded(plan, project):
    path = stored_path(plan)
    path.unlink()

    with pytest.raises(wp().WorkPlanUnreadable) as raised:
        wp().load_body(path, project_id=project["project_id"], doc_id=plan["doc_id"])

    assert raised.value.reason == "file_missing"


def test_a_stored_body_that_breaks_the_schema_is_reported_with_the_first_place_it_broke(plan, project):
    path = stored_path(plan)
    body = json.loads(path.read_text(encoding="utf-8"))
    del body["defaults"]
    path.write_text(json.dumps(body), encoding="utf-8")

    with pytest.raises(wp().WorkPlanUnreadable) as raised:
        wp().load_body(path, project_id=project["project_id"], doc_id=plan["doc_id"])

    assert raised.value.reason == "schema_invalid" and "defaults" in raised.value.detail and raised.value.raw


def test_a_stored_body_of_a_newer_version_cannot_be_loaded(plan, project):
    path = stored_path(plan)
    body = json.loads(path.read_text(encoding="utf-8"))
    body["wp_version"] = 99
    path.write_text(json.dumps(body), encoding="utf-8")

    with pytest.raises(wp().WorkPlanUnreadable) as raised:
        wp().load_body(path, project_id=project["project_id"], doc_id=plan["doc_id"])

    assert raised.value.reason == "wp_version_unsupported"


def test_a_stored_plan_still_opens_after_its_provider_was_removed_from_the_project(plan, project):
    path = stored_path(plan)
    body = json.loads(path.read_text(encoding="utf-8"))
    step = step_of(body, "N#1")
    step.update(provider_id="aip_deleted", provider_display_name="Deleted AI")
    path.write_text(wp().dumps(body), encoding="utf-8")

    loaded = wp().load_body(path, project_id=project["project_id"], doc_id=plan["doc_id"])

    assert step_of(loaded, "N#1")["provider_id"] == "aip_deleted"
    assert codes_of(body, project) == ["provider_not_candidate"]


def test_the_body_written_atomically_is_the_canonical_text_and_leaves_no_temporary_file(plan, project):
    path = stored_path(plan)
    body = wp().validate(wp().initial_body(["D"], [OPUS], project["project_id"], quantities={"D": 1}),
                         project_id=project["project_id"])

    wp().write_body_atomically(path, body)

    assert path.read_text(encoding="utf-8") == wp().dumps(body)
    assert [p.name for p in path.parent.iterdir() if p.name.endswith(".tmp")] == []
