"""the work AI of a one-stage test card saves its scenario (TS) with its own test_run token.

A test card run without ``scenario_pre_approval`` hands its writer one test_run token for the whole write-and-run stage:
the writer writes the scenario (or corrects the one written beforehand), saves it, then runs it and records the results
with the same token. The inbox ``edit`` is no path for that: it compares the request's action with the token's scope
(``register_binding.inbox_mismatches``: ``edit`` against ``test_run`` is a binding fault) and an edit consumes its token,
which the run still needs. This save goes through the card document's single store path (``revise``), as the inbox edit
and the scenario editor do, and leaves the token usable.

Allowed only for the token's own scenario, in an attempt opened in one stage that is still active, with no run of the
scenario in progress (a run measures the revision it was admitted on).
"""
from __future__ import annotations

import re
from typing import Optional

from flowgate.delivery.verify.repository import ts_runs as db_test_runs
from flowgate.workspace.document.repository import documents as db_docs

SAVE_FIELDS = frozenset({"expected_revision", "content", "body_sha256", "body_chars", "force_encoding_reason"})
_KEY_UNSAFE = re.compile(r"[^A-Za-z0-9._:-]")


class ScenarioSaveRefused(Exception):
    """A refused save: ``status`` and the response body."""

    def __init__(self, status: int, error: str, **fields):
        super().__init__(error)
        self.status = status
        self.payload = {"ok": False, "error": error, **fields}


def one_stage_attempt(token: dict) -> Optional[dict]:
    """The token's Graph mapping (``run_id``, ``node_key``, ``attempt_id``) when it was issued for the node's active
    attempt and that attempt is a test card's opened in one stage; None otherwise (a two-stage attempt runs the approved
    scenario as it is)."""
    from flowgate.flow.card.settings.stages import assignment as stage_assignment  # noqa: PLC0415
    from flowgate.flow.graph.store import run_store  # noqa: PLC0415
    mapped = run_store.token_attempt(str(token.get("token_id") or ""))
    if not mapped or not mapped.get("attempt_id"):
        return None
    if run_store.active_attempt_id(mapped["run_id"], mapped["node_key"]) != mapped["attempt_id"]:
        return None
    if not stage_assignment.one_stage_test_attempt(mapped["attempt_id"]):
        return None
    return mapped


def idempotency_key(token_id: str, expected_revision) -> str:
    """One key per token and base revision: a retried save of the same body replays, a second body on the same base
    revision is refused (``idempotency_key_reused``), and the next save (on the new revision) is a new one."""
    return _KEY_UNSAFE.sub("-", f"scenario:{token_id}:{expected_revision}")[:128]


def unrunnable_errors(doc: dict, content) -> list[dict]:
    """The editor's run check (``spec.unrunnable_case_errors``) on the body a work AI is about to save: the new body's
    cases against the cases of the stored body, read the way the editor's save reads it. A body with a format error
    (anything but ``no_cases``, which editing may produce) is not judged here; ``revise`` refuses it."""
    if not isinstance(content, str):
        return []
    from flowgate.delivery.verify.runs import service as test_run_service  # noqa: PLC0415
    from flowgate.delivery.verify.runs import spec  # noqa: PLC0415
    parsed = spec.parse_spec(content)
    if any(e["code"] != "no_cases" for e in parsed["errors"]):
        return []
    current = test_run_service._read_doc_content_or_empty(doc)
    return spec.unrunnable_case_errors(parsed["cases"], spec.parse_spec(current)["cases"])


def save_scenario(token: dict, ts_id: str, body, *, locale: str = "ko") -> dict:
    """Save ``body["content"]`` as the scenario's next revision. Raises ``ScenarioSaveRefused`` (scope, attempt, run in
    progress, an automated case that cannot run) or the store path's ``GraphApiError`` (revision conflict, invalid
    specification, encoding, identity)."""
    if not isinstance(body, dict):
        raise ScenarioSaveRefused(422, "invalid_request", errors=[{"field": "body", "reason": "invalid_format"}])
    unknown = sorted(set(body) - SAVE_FIELDS)
    if unknown:
        raise ScenarioSaveRefused(422, "invalid_request",
                                  errors=[{"field": k, "reason": "unknown_field"} for k in unknown])
    doc = db_docs.get_by_id(ts_id)
    if doc is None:
        raise ScenarioSaveRefused(404, "doc_not_found", doc_id=ts_id)
    if (doc.get("type_code") != "TS" or token.get("action_scope") != "test_run" or token.get("doc_ref") != ts_id
            or not doc.get("group_id") or token.get("group_id") != doc["group_id"]
            or doc.get("project_id") != token.get("project")):
        raise ScenarioSaveRefused(403, "test_run_scope_forbidden")
    mapped = one_stage_attempt(token)
    if mapped is None:
        raise ScenarioSaveRefused(403, "scenario_write_forbidden", doc_id=ts_id,
                                  detail="Only the active one-stage attempt of a test card writes its scenario; "
                                         "a two-stage test run runs the approved scenario as it is.")
    # a test card's TS is never written as a document: only the writer this route would admit (its own TS, the active
    # one-stage attempt) is told where the scenario API is; any other token keeps its 403 above
    from flowgate.flow.card.settings import test_cycle  # noqa: PLC0415
    refusal = test_cycle.api_only_refusal(doc)
    if refusal is not None:
        raise ScenarioSaveRefused(409, "scenario_is_api_only",
                                  **{key: value for key, value in refusal.items() if key != "error"})
    running = db_test_runs.get_running_by_doc(ts_id)
    if running is not None:
        raise ScenarioSaveRefused(409, "run_in_progress", doc_id=ts_id, run_id=running.get("run_id"))
    # The editor's save refuses an automated case that cannot run; so does this one, with the editor's response shape.
    errors = unrunnable_errors(doc, body.get("content"))
    if errors:
        raise ScenarioSaveRefused(422, "invalid_spec", errors=errors,
                                  message="; ".join(err["message"] for err in errors[:10]))

    from flowgate.flow.card.document_edit.agent import binding as agent_binding  # noqa: PLC0415
    from flowgate.flow.card.document_edit.contracts import Actor, Origin, ReviseRequest  # noqa: PLC0415
    from flowgate.flow.card.document_edit.write import contacts  # noqa: PLC0415
    from flowgate.flow.card.document_edit.write.revise import revise  # noqa: PLC0415
    binding = agent_binding.bind(token, doc)
    if binding["node_key"] != mapped["node_key"]:
        raise ScenarioSaveRefused(403, "test_run_scope_forbidden")
    expected = body.get("expected_revision")
    req = ReviseRequest(
        doc["group_id"], binding["node_key"], binding["slot"], ts_id, expected, body.get("content"),
        Actor(token["issued_to"], "worker"),
        Origin("agent", token.get("ai_run_id"), token["token_id"], token=token),
        idempotency_key=idempotency_key(token["token_id"], expected),
        edit_reason="worker_self",
        transport_extras={"encoding": {
            "body_sha256": body.get("body_sha256"), "body_chars": body.get("body_chars"),
            "force_encoding_reason": body.get("force_encoding_reason"), "fields": {}}},
        locale=locale,
    )
    outcome = revise(req)
    if outcome.kind not in ("SAVED", "REPLAYED") or outcome.plan is None:
        from flowgate.flow.card.document_edit.errors import internal_error  # noqa: PLC0415
        raise internal_error()
    # The contacts of a scenario save are a person's card save's: the token stays out of them, so the save is never
    # read as the node's result (the result is the server's test report) and nothing is consumed.
    outcome.plan.token_id = None
    (contacts.run_replay if outcome.kind == "REPLAYED" else contacts.run)(outcome.plan)
    result = outcome.result
    return {
        "ok": True,
        "doc_id": result.get("doc_id") or ts_id,
        "revision_no": result.get("revision_no"),
        "updated_at": result.get("updated_at"),
        "replayed": outcome.kind == "REPLAYED",
        "token_consumed": False,
        "message": "Scenario saved. Use revision_no as expected_revision for the next save; run the cases after your "
                   "last save with the same Bearer.",
    }
