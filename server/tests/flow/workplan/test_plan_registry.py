"""The countable-type registry of a work plan (``list_countable_types``, ``type_order``, ``annotate_types``): one entry per
type in one deterministic order, and what a project's own type rows change in it."""
from testkit.seed import flow_workplan

CANONICAL_ORDER = ["DS", "D", "P", "L", "DB", "N", "T", "TS"]


def wp():
    from flowgate.flow.workplan.plan import service

    return service


def codes(project_id=None):
    return [entry["code"] for entry in wp().list_countable_types(project_id)]


def test_the_registry_lists_design_sheets_then_sets_with_the_design_instruction_first(project):
    ordered = codes()

    assert ordered[:6] == CANONICAL_ORDER[:6], ordered
    assert set(ordered[5:]) <= {"N", "T", "T2", "TS"} and ordered.index("T") < ordered.index("TS"), ordered


def test_steps_expanded_in_the_registry_order_come_out_in_that_order(project):
    service = wp()
    ordered = codes()
    quantities = {code: {"unit": service.WORK_PLAN_TYPE_UNITS[code], "count": 1} for code in ordered}

    leading = []
    for step in service.expand_steps(ordered, quantities):
        if step["type"] in ordered and step["type"] not in leading:
            leading.append(step["type"])

    assert leading == ordered


def test_a_type_marked_countable_carries_its_unit_and_the_name_of_its_pair():
    rows = wp().annotate_types([
        {"type_code": "D", "series": "design"},
        {"type_code": "T", "series": "instruction", "type_name": "작업지시"},
        {"type_code": "L", "series": "general"},
        {"type_code": "WP", "series": "general"},
        {"type_code": "TR", "series": "work", "type_name": "작업레포트"},
    ])
    by_code = {row["type_code"]: row for row in rows}

    assert (by_code["D"]["countable"], by_code["D"]["unit"]) == (True, "sheet")
    assert (by_code["T"]["unit"], by_code["T"]["pair_code"], by_code["T"]["pair_name"]) == ("set", "TR", "작업레포트")
    assert [by_code[code]["countable"] for code in ("L", "WP", "TR")] == [False, False, False]


def test_a_countable_type_without_its_pair_in_the_list_has_no_pair_name():
    lone = wp().annotate_types([{"type_code": "N", "series": "instruction"}])[0]

    assert lone["pair_code"] == "NR" and "pair_name" not in lone


def test_a_type_only_a_project_has_never_joins_the_registry(project):
    flow_workplan.add_project_doc_type(project, "ZZZ", "Project only", "general", sort_order=999)

    assert "ZZZ" not in codes(project["project_id"])


def test_a_project_row_replaces_the_global_row_of_its_code_and_moves_it(project):
    flow_workplan.add_project_doc_type(project, "D", "기본설계(재정렬)", "design", sort_order=999)

    registry = wp().list_countable_types(project["project_id"])

    assert [entry["name"] for entry in registry if entry["code"] == "D"] == ["기본설계(재정렬)"]
    ordered = [entry["code"] for entry in registry]
    assert ordered.index("D") > ordered.index("P") > ordered.index("DS")
    assert codes()[:2] == ["DS", "D"]


def test_a_switched_off_project_row_removes_the_code_for_that_project_only(project):
    flow_workplan.add_project_doc_type(project, "DB", "Database (off)", "design", is_active=0, sort_order=40)

    assert "DB" not in codes(project["project_id"]) and "DB" in codes()


def test_a_code_the_registry_dropped_is_placed_by_the_fallback_rank_every_time(project):
    flow_workplan.add_project_doc_type(project, "DB", "Database (off)", "design", is_active=0, sort_order=40)

    first = wp().type_order(["DS", "DB", "D"], project["project_id"])

    assert first == ["DS", "D", "DB"]
    assert wp().type_order(["DS", "DB", "D"], project["project_id"]) == first


def test_a_stored_plan_with_a_type_that_is_now_off_reads_and_saves_in_the_same_order(project, plan):
    from flowgate.workspace.document.repository import documents

    service = wp()
    flow_workplan.add_project_doc_type(project, "DB", "Database (off)", "design", is_active=0, sort_order=40)
    counted = ["DS", "D", "DB"]
    body = service.initial_body(counted, [], project["project_id"], quantities={code: 1 for code in counted})
    validated = service.validate(body, project_id=project["project_id"], enforce_provider_scope=False)
    path = service.plan_path_for_doc(documents.get_by_id(plan["doc_id"]))

    service.write_body_atomically(path, validated)
    reloaded = service.load_body(path, project_id=project["project_id"])

    assert [s["key"].split("#")[0] for s in body["steps"]] == ["DS", "D", "DB"]
    assert [s["key"].split("#")[0] for s in validated["steps"]] == [s["key"].split("#")[0] for s in reloaded["steps"]]
    assert [s["key"].split("#")[0] for s in reloaded["steps"]] == ["DS", "D", "DB"]
