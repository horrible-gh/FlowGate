"""Every write route an AI worker token can reach is classified for the text encoding gate.

Broken Korean (``?? ????`` from a Windows command line) kept coming back because each fix guarded only the route it
was found on. A POST / PUT / PATCH / DELETE handler in ``server/flowgate`` that checks a worker token (directly or
through functions of its own module) is either listed in ``GUARDED`` with the guard call its code makes, or still
waits for review in ``allowlist/structure/restored/worker_write_routes_unreviewed.txt``. That list only shrinks: a new
handler is guarded (or exempted with its reason) here.

Seen only inside the route module: a route that checks the token in a service has its guard there.
"""
import ast
import re

LIST = "restored/worker_write_routes_unreviewed"
WRITE_METHODS = {"post", "put", "patch", "delete"}
WORKER_AUTH = ("token_service.verify(", "verify_bearer(", "inspect_for_replay(")
# "<path below server/>::<handler>" -> the call the handler (or a function of its module it calls) makes.
GUARDED = {
    "flowgate/workspace/document/inbox/routes.py::inbox": "_encoding_guard(",
    "flowgate/workspace/conversation/turns/routes.py::append_worker_conversation_turn":
        "conversation_turn_service.append_turn(",
    "flowgate/workspace/question/tapi_routes.py::post_add_questions": "_encoding_gate(",
    "flowgate/workspace/question/tapi_routes.py::post_register_answer": "_gate_answer_body(",
    "flowgate/workspace/question/tapi_routes.py::post_register_answer_by_path": "_gate_answer_body(",
    "flowgate/workspace/question/tapi_routes.py::post_escalate_to_user": "_encoding_gate(",
    # The scenario goes through the card document store (``revise``), whose agent-origin save runs the encoding
    # guard (``common_checks.encoding_guard``) with the request's body_sha256 / body_chars.
    "flowgate/flow/card/document_edit/agent/scenario_routes.py::post_spec_scenario": "scenario_save.save_scenario(",
    # Test scenario writes: every string of the JSON body (case fields, results, verdict notes, remarks) or the
    # evidence file name.
    "flowgate/flow/card/scenario/routes.py::post_cases": "_text_gate(",
    "flowgate/flow/card/scenario/routes.py::patch_case": "_text_gate(",
    "flowgate/flow/card/scenario/routes.py::post_flow_case": "_text_gate(",
    "flowgate/flow/card/scenario/routes.py::patch_flow_case": "_text_gate(",
    "flowgate/flow/card/scenario/routes.py::delete_flow_case": "_text_gate(",
    "flowgate/flow/card/scenario/routes.py::post_card_flow_cases": "_text_gate(",
    "flowgate/flow/card/scenario/routes.py::post_flow_case_group": "_text_gate(",
    "flowgate/flow/card/scenario/routes.py::post_flow_case_group_assign": "_text_gate(",
    "flowgate/flow/card/scenario/routes.py::patch_flow_case_group": "_text_gate(",
    "flowgate/flow/card/scenario/routes.py::delete_flow_case_group": "_text_gate(",
    "flowgate/flow/card/scenario/routes.py::post_run_result": "_text_gate(",
    "flowgate/flow/card/scenario/routes.py::post_case_result": "_text_gate(",
    "flowgate/flow/card/scenario/routes.py::post_run_evidence": "_text_gate(",
    "flowgate/flow/card/scenario/routes.py::post_reviews": "_text_gate(",
    "flowgate/flow/card/scenario/routes.py::post_case_remark": "_text_gate(",
    "flowgate/flow/card/scenario/routes.py::patch_case_remark": "_text_gate(",
    # Each note goes through the shared worker-text gate (``text_guard``) before anything is stored.
    "flowgate/delivery/verify/runs/routes.py::post_case_reviews": "worker_text_gate(",
}
# "<path below server/>::<handler>" -> why the handler stores no text an AI wrote.
EXEMPT: dict = {
    "flowgate/delivery/verify/runs/routes.py::delete_test_evidence": "deletes one evidence file; stores no text",
    "flowgate/interaction/chat/runtime/case_self_check_routes.py::create_case_self_check":
        "stores the ids of the cases asked for; no text",
    "flowgate/flow/card/scenario/routes.py::post_card_scenario": "a card token is refused; a person secures it",
    "flowgate/flow/card/scenario/routes.py::post_case_remove": "removes one case; stores no text",
    "flowgate/flow/card/scenario/routes.py::post_order": "stores the case order (ids only)",
    "flowgate/flow/card/scenario/routes.py::post_case_run": "starts a run; stores ids and flags only",
    "flowgate/flow/card/scenario/routes.py::post_scenario_runs": "starts runs; stores ids and flags only",
    "flowgate/flow/card/scenario/routes.py::post_run_cancel": "cancels one run; stores no text",
    "flowgate/flow/card/scenario/routes.py::post_evidence_delete_request": "a person's session only; no text",
    # Open to every token before and after: the disposal reason it stores is not checked for its encoding.
    "flowgate/workspace/project/tree/routes.py::group_dispose":
        "reads the token only to refuse a chat AI at the edge level high; the reason text is as unguarded as before",
}


def mentions(text: str, name: str) -> bool:
    return re.search(r"\b" + re.escape(name) + r"\b", text) is not None


def worker_write_handlers(path: str, source: str, tree: ast.Module) -> dict[str, str]:
    """``{"<path>::<handler>": code}``: write handlers reaching a worker-token check, with their local callees."""
    functions = {node.name: ast.get_source_segment(source, node) or "" for node in ast.walk(tree)
                 if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}
    reaches = {name for name, code in functions.items() if any(marker in code for marker in WORKER_AUTH)}
    grew = True
    while grew:
        grown = {name for name, code in functions.items()
                 if name not in reaches and any(mentions(code, other) for other in reaches)}
        reaches |= grown
        grew = bool(grown)
    found = {}
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) or node.name not in reaches:
            continue
        if any(isinstance(decorator, ast.Call) and isinstance(decorator.func, ast.Attribute)
               and decorator.func.attr in WRITE_METHODS for decorator in node.decorator_list):
            found[f"{path}::{node.name}"] = local_closure(functions, node.name)
    return found


def local_closure(functions: dict, name: str) -> str:
    """The handler's code and the code of the module functions it calls, transitively."""
    seen, queue = [], [name]
    while queue:
        current = queue.pop()
        if current not in seen:
            seen.append(current)
            queue += [other for other in functions if other not in seen and mentions(functions[current], other)]
    return "\n".join(functions[item] for item in seen)


def handlers(sources) -> dict[str, str]:
    found = {}
    for path in sources.paths("flowgate/"):
        text = sources.text[path]
        if any(marker in text for marker in WORKER_AUTH) and sources.tree(path) is not None:
            found.update(worker_write_handlers(path, text, sources.tree(path)))
    return found


def test_every_worker_reachable_write_handler_is_classified(sources, ratchet):
    found = handlers(sources)

    assert len(found) >= 20, f"handler discovery found only {len(found)}"
    ratchet.check(LIST, {key: 1 for key in found if key not in GUARDED and key not in EXEMPT})


def test_classified_handlers_still_exist(sources):
    found = handlers(sources)

    assert sorted((set(GUARDED) | set(EXEMPT)) - set(found)) == []
    assert all(len(reason.strip()) >= 10 for reason in EXEMPT.values())


def test_guarded_handler_still_calls_its_guard(sources):
    found = handlers(sources)

    assert [key for key, guard in GUARDED.items() if guard not in found.get(key, "")] == []


def test_handler_reaching_the_check_through_a_local_helper_is_found():
    source = ("from fastapi import APIRouter\nrouter = APIRouter()\n\n\n"
              "def _auth(request):\n    return token_service.verify(request)\n\n\n"
              "@router.post('/a')\ndef write_a(request):\n    _auth(request)\n\n\n"
              "@router.get('/b')\ndef read_b(request):\n    _auth(request)\n\n\n"
              "@router.post('/c')\ndef write_c(request):\n    return None\n")

    assert set(worker_write_handlers("m.py", source, ast.parse(source))) == {"m.py::write_a"}
