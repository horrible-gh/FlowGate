"""Tools an API provider is offered for a run (``definitions_for_run``) and how its source calls are routed."""
from pathlib import Path

import pytest

from flowgate.ai.source.tools import api_server as tools
from flowgate.ai.source.tools import registry as tool_registry
from testkit import seed
from testkit.seed import ai_source, infra_git

READ_SOURCE_NAMES = tuple(name for name, op in tools.SOURCE_OPS.items() if op in tool_registry.READ_TOOLS)
REQUEST = [tools.ATTACHMENT_REQUEST_NAME]
SEARCH = ["search_question_answers"]
BASE = list(tools.BASE_NAMES)
READ_SET = BASE + list(READ_SOURCE_NAMES) + REQUEST + SEARCH
RETIRED = ("access_source_bundle", "run_source_bundle", "run_test")


def run_for(source, doc_type: str, scope: str = "new", root=None) -> dict:
    """The run dict of a worker on a new ``doc_type`` document of the Flow."""
    document = source.document(doc_type)
    return {"project_id": source.project_id, "group_id": source.flow["group_id"], "doc_ref": document["doc_id"],
            "action_scope": scope, "source_root": str(root or source.root)}


def names_of(run: dict) -> list[str]:
    return [definition["name"] for definition in tools.definitions_for_run(run)]


@pytest.mark.parametrize("scope, expected", [
    ("new", READ_SET), ("edit", READ_SET), ("review", READ_SET),
    ("test_run", BASE + SEARCH),
])
def test_scope_selects_the_tool_names_and_the_register_schema(source, scope, expected):
    definitions = tools.definitions_for_run(run_for(source, "T", scope))

    assert [d["name"] for d in definitions] == expected
    register = next(d for d in definitions if d["name"] == "register_document")
    if scope != "edit":
        assert register["schema"] == tools.REGISTER_SCHEMAS[scope]
    assert [d["name"] for d in definitions if d["completion"]] == ["register_document"]
    assert all("oneOf" in d["schema"] or d["schema"]["additionalProperties"] is False
               for d in definitions if d is not register)


@pytest.mark.parametrize("doc_type", ["N", "NR", "CH", "P", "T"])
def test_non_mutating_types_are_offered_the_read_tools_only(source, doc_type):
    assert names_of(run_for(source, doc_type)) == READ_SET


@pytest.mark.parametrize("scope", ["new", "edit"])
def test_source_writing_type_is_offered_every_source_tool(source, scope):
    expected = BASE + list(tools.SOURCE_OPS) + list(tools.SELF_CHECK_NAMES) + REQUEST + SEARCH

    assert names_of(run_for(source, "TR", scope)) == expected


@pytest.mark.parametrize("scope", ["new", "edit"])
@pytest.mark.parametrize("doc_type", ["TS", "TSR"])
def test_test_card_types_are_offered_the_read_tools_only(source, doc_type, scope):
    assert names_of(run_for(source, doc_type, scope)) == READ_SET


def test_tr_review_reads_self_check_evidence_but_cannot_run_or_cancel_it(source):
    names = names_of(run_for(source, "TR", "review"))

    assert names == BASE + list(READ_SOURCE_NAMES) + ["read_self_check"] + REQUEST + SEARCH
    assert "run_self_check" not in names and "cancel_self_check" not in names


@pytest.mark.parametrize("scope", ["new", "edit", "review"])
@pytest.mark.parametrize("doc_type", ["TS", "TSR"])
def test_retired_bundle_tools_are_neither_advertised_nor_defined(source, scope, doc_type):
    names = set(names_of(run_for(source, doc_type, scope)))

    for retired in RETIRED:
        assert retired not in names
        assert retired not in tools.SCHEMAS and retired not in tools.DESCRIPTIONS


@pytest.mark.parametrize("doc_type", ["N", "NR", "T", "TR", "TSR", "TS"])
def test_advertised_source_tools_equal_the_help_catalog_of_the_token(api_client, source, doc_type):
    run = run_for(source, doc_type)
    token = source.worker_token(doc_type, action_scope="new")["raw_token"]

    catalog = api_client(token=token).get("/api/v1/help/tools").json()

    advertised = {tools.SOURCE_OPS[name] for name in names_of(run) if name in tools.SOURCE_OPS}
    assert advertised == {tool["name"] for tool in catalog["tools"]}


@pytest.mark.parametrize("change, status, reason", [
    ({"action_scope": "chat"}, 422, "invalid_action_scope"),
    ({"action_scope": "resolve_conflict"}, 422, "invalid_action_scope"),
    ({"doc_ref": "missing.0001-TR"}, 409, "toolset_unavailable"),
])
def test_run_without_a_document_scope_or_document_gets_no_toolset(source, change, status, reason):
    run = {**run_for(source, "TR"), **change}

    with pytest.raises(tools.ToolError) as caught:
        tools.definitions_for_run(run)

    assert (caught.value.status, caught.value.reason) == (status, reason)


def test_conflict_resolver_is_offered_help_and_read_tools_only():
    definitions = tools.conflict_tool_definitions()

    assert [d["name"] for d in definitions] == ["read_help"] + list(READ_SOURCE_NAMES)
    assert not any(d["completion"] for d in definitions)
    assert all(d["schema"] is tools.SCHEMAS[d["name"]] for d in definitions)


def test_source_aliases_cover_every_generic_remote_operation_with_strict_schemas():
    assert set(tools.SOURCE_OPS) == set(tools.SOURCE_NAMES)
    assert set(tools.SOURCE_OPS.values()) == set(tool_registry.tool_names("read_write"))
    assert all(tools.SCHEMAS[name]["additionalProperties"] is False for name in tools.SOURCE_OPS)
    assert tools.ready() is True


@pytest.mark.parametrize("status, code", [(409, "conflict"), (400, "invalid_request"), (422, "invalid_request"),
                                          (403, "unavailable"), (500, "unavailable")])
def test_error_payload_names_the_tool_and_maps_the_status_to_a_code(status, code):
    answer = tools.error_payload("read_help", tools.ToolError(status, "some_reason", "why"))

    assert answer == (status, {"ok": False, "op": "read_help",
                               "error": {"code": code, "message": "why", "details": {"reason": "some_reason"}}})


def test_source_call_runs_the_remote_operation_with_the_live_token(source):
    raw = source.plain_token()["raw_token"]
    run = {"project_id": source.project_id, "group_id": None, "source_root": "/no/such/root"}

    status, payload = tools.source_call(run, raw, "read_source_file", {"path": "app/main.py"})

    assert status == 200 and payload["ok"] is True and payload["op"] == "read"
    assert payload["content"] == source.get("app/main.py").decode("utf-8")
    assert "continuation" not in payload


@pytest.mark.parametrize("doc_type, status", [("TR", 200), ("TSR", 403), ("TS", 403), ("N", 403)])
def test_source_call_write_is_granted_by_the_step_kind_of_the_token(source, doc_type, status):
    raw = source.worker_token(doc_type)["raw_token"]
    body = {"path": "docs/by-api.md", "content": "w", "mode": "create"}

    answer, payload = tools.source_call(run_for(source, doc_type), raw, "write_source_file", body)

    assert answer == status and (source.root / "docs/by-api.md").exists() is (status == 200)
    if status == 200:
        assert payload["op"] == "write"
    else:
        assert payload["error"]["code"] == "forbidden"


@pytest.mark.parametrize("name, tool_input", [
    ("write_source_file", {"path": "source-snapshots/snap_abc/a.txt", "content": "x"}),
    ("patch_source_file", {"path": "x/source-snapshots/snap_abc/a.txt", "old_string": "a", "new_string": "b"}),
    ("remove_source_file", {"path": "source-snapshots/snap_abc"}),
    ("move_source_file", {"source_path": "docs/readme.md", "target_path": "source-snapshots/snap_abc/r.md"}),
])
def test_source_call_never_mutates_a_legacy_snapshot_copy(source, name, tool_input):
    raw = source.worker_token("TR")["raw_token"]

    status, payload = tools.source_call(run_for(source, "TR"), raw, name, tool_input)

    assert status == 403 and payload["error"]["code"] == "snapshot_promotion_blocked"
    assert source.get("docs/readme.md")


@pytest.mark.parametrize("where", ["same_as_base", "other_folder", "missing_folder"])
def test_project_without_git_integration_has_no_group_root(source, tmp_path, where):
    root = {"same_as_base": source.root, "other_folder": tmp_path, "missing_folder": tmp_path / "gone"}[where]

    with pytest.raises(tools.ToolError) as caught:
        tools.require_group_root(run_for(source, "TR", "edit", root))

    assert (caught.value.status, caught.value.reason) == (409, "group_worktree_unavailable")


def test_project_without_git_integration_tests_in_the_selected_source_root(source, tmp_path):
    assert tools.test_root(run_for(source, "TR", "edit")) == source.root

    with pytest.raises(tools.ToolError) as caught:
        tools.test_root(run_for(source, "TR", "edit", tmp_path / "gone"))
    assert caught.value.reason == "source_root_unavailable"


def test_integrated_project_uses_only_the_verified_group_worktree(git_remote, store):
    slot = infra_git.provision(infra_git.integrated_slot(git_remote("main")))
    run = {"project_id": slot.project_id, "group_id": slot.group_id}

    assert tools.require_group_root({**run, "source_root": str(slot.path)}) == slot.path
    assert tools.test_root({**run, "source_root": str(slot.path)}) == slot.path
    for wrong in (slot.base_root, slot.path / "missing"):
        for check in (tools.require_group_root, tools.test_root):
            with pytest.raises(tools.ToolError) as caught:
                check({**run, "source_root": str(wrong)})
            assert caught.value.reason == "group_worktree_unavailable"


def test_integrated_project_without_a_worktree_cannot_test_in_the_base_root(git_remote, store, tmp_path):
    slot = infra_git.integrated_slot(git_remote("main"))

    with pytest.raises(tools.ToolError) as caught:
        tools.test_root({"project_id": slot.project_id, "group_id": slot.group_id, "source_root": str(tmp_path)})

    assert caught.value.reason == "group_worktree_unavailable"


def test_source_call_reads_the_group_worktree_of_an_integrated_project(git_remote, admin_user):
    slot = infra_git.provision(infra_git.integrated_slot(git_remote("main")))
    ai_source.write_worktree(slot.path, {"notes/plan.txt": b"plan v1\n"})
    document = seed.documents.create_document(slot.group, admin_user, type_code="TR", status="open")
    raw = seed.tokens.issue_worker_token(document, admin_user)["raw_token"]
    run = {"project_id": slot.project_id, "group_id": slot.group_id, "doc_ref": document["doc_id"]}

    status, payload = tools.source_call(run, raw, "read_source_file", {"path": "notes/plan.txt"})

    assert status == 200 and payload["content"] == "plan v1\n"
    assert not Path(slot.base_root / "notes/plan.txt").exists()
