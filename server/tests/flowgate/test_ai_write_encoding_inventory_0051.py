"""every write route an AI worker token can reach is classified for the encoding gate.

Corrupted Korean (``?? ????`` from a Windows command line) kept coming back because each
fix guarded only the route where it was found; question / answer registration was never
guarded. This inventory makes the next unguarded route a test failure instead of a
stored row: a POST/PUT/PATCH/DELETE handler in an HTTP route module (the former
``api/`` layer, listed in API_FILES) that verifies a worker token must be listed below,
either with the guard call its code makes or with the reason it carries no AI-written prose.

Limits, stated so the list is not read as more than it is: it sees a worker token
verified in those route modules (directly or through helpers of the same module). Routes
that verify only inside a service (the remote source tools, card documents saved from
chat) have their own guards and are outside this scan.
"""
import ast
import pathlib
import re

import pytest

import flowgate

FLOWGATE_ROOT = pathlib.Path(flowgate.__file__).resolve().parent
# The former ``api/`` layer (every module that lived under it, the package initializers
# excepted), at its place in the domain tree. Paths are relative to server/flowgate.
API_FILES = (
    "account/identity/tokens/routes.py",
    "account/settings/ui/routes.py",
    "ai/agents/job_routes.py",
    "ai/agents/routes.py",
    "ai/evaluation/routes.py",
    "ai/groups/routes.py",
    "ai/invoke/routes.py",
    "ai/providers/connection_test_routes.py",
    "ai/providers/engine_recipe_routes.py",
    "ai/source/snapshot/routes.py",
    "ai/source/tools/routes.py",
    "app/http/client_report_routes.py",
    "app/http/input_validation.py",
    "app/http/legacy_misc_routes.py",
    "app/http/request_scope_middleware.py",
    "delivery/gate/git_routes.py",
    "delivery/report/self_check/card_routes.py",
    "delivery/report/self_check/routes.py",
    "delivery/verify/runs/routes.py",
    "flow/workflow/decision/routes.py",
    "flow/workflow/head_routes.py",
    "infra/events/__init__.py",
    "infra/events/event_types.py",
    "infra/events/publisher.py",
    "infra/events/sse_routes.py",
    "infra/observability.py",
    "interaction/chat/runtime/command_routes.py",
    "interaction/chat/runtime/settings_routes.py",
    "interaction/help/routes.py",
    "workspace/conversation/media/audio_routes.py",
    "workspace/conversation/media/image_routes.py",
    "workspace/conversation/turns/routes.py",
    "workspace/document/attachments/requests/routes.py",
    "workspace/document/core/v1_routes.py",
    "workspace/document/inbox/routes.py",
    "workspace/project/dashboard/ai_overview_routes.py",
    "workspace/project/dashboard/routes.py",
    "workspace/project/flows/routes.py",
    "workspace/project/listing/routes.py",
    "workspace/project/modules/routes.py",
    "workspace/project/projects/routes.py",
    "workspace/project/projects/slug_routes.py",
    "workspace/project/tree/file_transfer_routes.py",
    "workspace/project/tree/routes.py",
    "workspace/question/qa_routes.py",
    "workspace/question/tapi_routes.py",
    "workspace/terminal/routes.py",
    "workspace/voice/routes.py",
    "workspace/voice/stream_routes.py",
)
WRITE_METHODS = {"post", "put", "patch", "delete"}
# The calls that accept a worker token (alone or next to a login session).
WORKER_AUTH = ("token_service.verify(", "verify_bearer(", "inspect_for_replay(")

# "<file relative to server/flowgate>::<handler>" -> ("guard", "<call the handler's code makes>")
#                                       or ("exempt", "<why no AI-written prose is stored>")
CLASSIFIED: dict = {
    "workspace/document/inbox/routes.py::inbox": ("guard", "_encoding_guard("),
    # append_turn / dry_run_append run conversation_turn_service._encoding_violation.
    "workspace/conversation/turns/routes.py::append_worker_conversation_turn": ("guard", "conversation_turn_service.append_turn("),
    "workspace/question/tapi_routes.py::post_add_questions": ("guard", "_encoding_gate("),
    "workspace/question/tapi_routes.py::post_register_answer": ("guard", "_gate_answer_body("),
    "workspace/question/tapi_routes.py::post_register_answer_by_path": ("guard", "_gate_answer_body("),
    "workspace/question/tapi_routes.py::post_escalate_to_user": ("guard", "_encoding_gate("),
}

# Handlers that existed when this inventory was written and have not been read for it yet.
# Frozen: nothing is added here. A new handler is guarded or exempted in CLASSIFIED; a
# reviewed one moves there. UNREVIEWED_MAX only goes down.
UNREVIEWED = frozenset("""
ai/invoke/routes.py::cancel_ai_invoke
ai/invoke/routes.py::cancel_chat_start
ai/invoke/routes.py::dismiss_ai_invoke_run_card
ai/invoke/routes.py::pause_ai_invoke
ai/invoke/routes.py::release_ai_invoke_lease
ai/invoke/routes.py::release_paused_ai_invoke
ai/invoke/routes.py::resume_ai_invoke
ai/invoke/routes.py::start_ai_invoke
interaction/chat/runtime/command_routes.py::create_chat_command
workspace/document/core/v1_routes.py::post_document_attachment_copy
ai/providers/engine_recipe_routes.py::create_engine_recipe
ai/providers/engine_recipe_routes.py::delete_engine_recipe
ai/providers/engine_recipe_routes.py::update_engine_recipe
workspace/project/tree/file_transfer_routes.py::upload_files
delivery/gate/git_routes.py::post_branch_merge_resolve_token
delivery/gate/git_routes.py::post_branch_merge_write_plan_token
delivery/gate/git_routes.py::post_merge_resolve_token
delivery/gate/git_routes.py::post_merge_write_plan_token
workspace/project/modules/routes.py::archive_module
workspace/project/modules/routes.py::create_module
workspace/project/modules/routes.py::delete_module
workspace/project/modules/routes.py::patch_module
workspace/project/modules/routes.py::restore_module
delivery/report/self_check/routes.py::cancel_draft_run
delivery/report/self_check/routes.py::cancel_run
delivery/report/self_check/routes.py::reverify_run
delivery/report/self_check/routes.py::start_draft_run
delivery/report/self_check/routes.py::start_run
ai/source/snapshot/routes.py::cli_access_snapshot
delivery/verify/runs/routes.py::post_spec_case_run
delivery/verify/runs/routes.py::post_spec_run
delivery/verify/runs/routes.py::post_test_results
delivery/verify/runs/routes.py::post_test_run
delivery/verify/runs/routes.py::post_test_run_cancel
delivery/verify/runs/routes.py::post_test_run_request
delivery/verify/runs/routes.py::put_spec_asset
workspace/project/tree/routes.py::delete_src_path
flow/workflow/decision/routes.py::patch_workflow_sequence_endpoint
flow/workflow/decision/routes.py::post_review_request
flow/workflow/decision/routes.py::post_workflow_advance
flow/workflow/decision/routes.py::post_workflow_advance_rpc
flow/workflow/decision/routes.py::post_workflow_decide
flow/workflow/decision/routes.py::post_workflow_decide_rpc
flow/workflow/decision/routes.py::post_workflow_decision_request
flow/workflow/decision/routes.py::post_workflow_sequence_edit_request
""".split())
UNREVIEWED_MAX = 45


def _handlers():
    """Write handlers that verify a worker token, directly or through helpers of their own module."""
    found = {}
    for path in sorted(FLOWGATE_ROOT / rel for rel in API_FILES):
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source)
        functions = {node.name: ast.get_source_segment(source, node) or ""
                     for node in ast.walk(tree) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}
        reaches = {name for name, text in functions.items() if any(marker in text for marker in WORKER_AUTH)}
        grew = True
        while grew:
            grew = False
            for name, text in functions.items():
                if name not in reaches and any(re.search(r"\b" + re.escape(other) + r"\b", text) for other in reaches):
                    reaches.add(name)
                    grew = True
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) or node.name not in reaches:
                continue
            if not any(isinstance(d, ast.Call) and isinstance(d.func, ast.Attribute) and d.func.attr in WRITE_METHODS
                       for d in node.decorator_list):
                continue
            found[f"{path.relative_to(FLOWGATE_ROOT).as_posix()}::{node.name}"] = _with_local_callees(functions, node.name)
    return found


def _with_local_callees(functions, name):
    """The handler's code plus the code of the same-module functions it calls, transitively."""
    seen, queue = [], [name]
    while queue:
        current = queue.pop()
        if current in seen:
            continue
        seen.append(current)
        queue.extend(other for other in functions
                     if other not in seen and re.search(r"\b" + re.escape(other) + r"\b", functions[current]))
    return "\n".join(functions[item] for item in seen)


def test_every_worker_reachable_write_route_is_classified():
    handlers = _handlers()
    missing = sorted(set(handlers) - set(CLASSIFIED) - UNREVIEWED)
    stale = sorted((set(CLASSIFIED) | UNREVIEWED) - set(handlers))
    assert len(UNREVIEWED) <= UNREVIEWED_MAX and not UNREVIEWED & set(CLASSIFIED)
    assert not missing, (
        "Write routes that accept a worker token and are not classified for the encoding gate. "
        "Call ai_text_guard.check (or the route's existing guard) on the text an AI can send, then list "
        "the handler in CLASSIFIED:\n  " + "\n  ".join(missing))
    assert not stale, "CLASSIFIED names handlers that no longer exist:\n  " + "\n  ".join(stale)


@pytest.mark.parametrize("key", sorted(k for k, v in CLASSIFIED.items() if v[0] == "guard"))
def test_guarded_route_still_calls_its_guard(key):
    assert CLASSIFIED[key][1] in _handlers()[key], f"{key} no longer calls {CLASSIFIED[key][1]}"


def test_every_exemption_states_its_reason():
    for key, (kind, detail) in CLASSIFIED.items():
        assert kind in ("guard", "exempt") and len(detail.strip()) >= 10, key
