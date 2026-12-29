"""Register mutation context and the /inbox register proxy of the API tool loop
(moved out of `worker.py`).
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Optional

from fastapi import HTTPException
from flowgate.workspace.document.repository import documents as db_docs
from flowgate.ai.source import register_binding
from flowgate.account.identity.tokens import service as token_service
from flowgate.ai.invoke.engine.providers import api as provider_api
from flowgate.ai.invoke.engine.runtime import _svc, logger


# ── Register mutation context ──────────
#
# The four routing axes of a register call are server property. Before the earlier implementation the proxy
# built them from `run` alone and, before the earlier implementation, from a hard-coded "new" — which is the
# whole of the regression: an edit-scoped token was posted as action="new", so /inbox picked
# _handle_new and its scope check rejected it three turns running (conclusion).
#
# Now every call re-reads the run AND re-verifies the live token, compares the two on
# action/project/group/doc in that fixed order, and only then assembles an envelope. The
# model contributes document content and nothing else.

# The scopes an API provider may register under. workflow_decide / resolve_conflict / chat
# have their own dedicated proxies and never reach here.
_REGISTER_SCOPES = ("new", "edit", "review", "test_run")

# Per-scope allowlist of model-authored fields. Anything else the model sends is dropped
# here even if a future schema change lets it through validation — this list, not the
# model's input, decides what an /inbox body may contain besides the server's own axes.
# T-B4d (②): new / edit carry the card title candidate ``node_title`` as it came (no value is
# reshaped here; the title service judges it). review / test_run never carry it.
_REGISTER_MODEL_FIELDS = {
    "new": ("doc_type", "title", "content", "node_title", "flow_title", "commit_message"),
    "edit": ("content", "expected_revision", "edit_reason", "rejection_response", "rejection_id",
             "rejection_review_id", "node_title", "commit_message", "title"),
    # force_encoding_reason dropped -- review never lets a
    # model-authored value bypass the corruption guard.
    "review": ("verdict", "findings", "comment", "body_sha256", "body_chars"),
    "test_run": (),
}


class _RegisterBindingRejected(Exception):
    """A register call refused before any side effect. Carries the 403 body to return."""

    def __init__(self, response: dict, record: Optional[dict] = None, *, source=None):
        self.source = source
        self.response = response
        self.record = record
        super().__init__(response.get("error_message") or "register binding rejected")


def _run_register_context(run: dict) -> dict:
    """The run's CURRENT hop axes — server-owned, seeded from the run itself.

    Held apart from run["doc_ref"]/["action_scope"], which stay pinned to the hop the
    oracle and the judge measure. Only _adopt_continuation_token moves it, and only to a
    token this server just issued.
    """
    context = run.get("register_context")
    if not context:
        context = register_binding.canonical_context(
            run.get("action_scope"), run.get("project_id"),
            run.get("group_id"), run.get("doc_ref"),
        )
        run["register_context"] = context
        run["current_token_id"] = run.get("current_token_id") or run.get("token_id")
    return context


def _adopt_continuation_token(run: dict, raw_token: str, *,
                              pinned_doc: Optional[str] = None) -> bool:
    """Move the run's current token and its four axes together, or not at all.

    after a hop change only the refreshed pair is honoured, so a delayed call
    holding the previous token fails the ownership check below before it can do anything.
    A continuation that would leave the run's project or group is refused outright — those
    two axes are immutable for the life of a run.

    ``pinned_doc`` additionally fixes the document axis.
    An ordinary continuation leaves it None and keeps moving to the token's own doc, as it
    always has; a document review loop reviews and reworks ONE document, so its hop tokens
    pass the loop's target here and a token naming any other document of the same
    project/group is refused before the run's context moves. An empty pin is unresolved and
    therefore refuses too (fail closed), never "no pin".
    """
    try:
        token_rec = token_service.verify(raw_token)
    except Exception:
        logger.warning("ai-invoke %s: continuation token could not be verified",
                       run.get("run_id"), exc_info=True)
        return False
    context, _group_db, _group_resolved = register_binding.token_axes(token_rec)
    pinned = register_binding.canonical_context(
        context["action"], run.get("project_id"), run.get("group_id"),
        context["doc"] if pinned_doc is None else pinned_doc,
    )
    if context["project"] != pinned["project"] or context["group"] != pinned["group"]:
        logger.warning("ai-invoke %s: continuation token leaves the run's project/group",
                       run.get("run_id"))
        return False
    if context["doc"] != pinned["doc"]:
        logger.warning("ai-invoke %s: continuation token names another document than the "
                       "run's pinned one", run.get("run_id"))
        return False
    from flowgate.delivery.report.self_check import progress as tr_self_check_progress
    previous = run.get("self_check_scope")
    previous_context = run.get("register_context") or {
        "doc": run.get("doc_ref"), "action": run.get("action_scope")}
    # A verified context switch ends the former hop without replacing the provider.
    if previous and previous_context and (
            previous_context.get("doc"), previous_context.get("action")) != (context["doc"], context["action"]):
        tr_self_check_progress.end_owned(
            run, boundary="hop", reason="token_hop_transition", keep_attempt=True)
    run["register_context"] = context
    run["current_token_id"] = token_rec.get("token_id")
    tr_self_check_progress.bind_token(run, token_rec.get("token_id"))
    return True


def _bind_register_context(run: dict, raw_token: str) -> tuple[dict, dict]:
    """R5. Returns (context, token_rec) or raises _RegisterBindingRejected.

    Nothing from the model or the request participates: `expected` is the run's server-owned
    hop context, `actual` is the verified token. The group axis of a token minted before the
    group column existed is completed from the DB group of its own doc_ref, and a failed
    lookup stays unresolved — which is a mismatch, not a pass.
    """
    expected = _run_register_context(run)
    try:
        token_rec = token_service.verify(raw_token)
    except HTTPException as exc:
        # An invalid/expired/consumed token is an authentication fault, not a binding one.
        raise _RegisterBindingRejected({
            "ok": False, "http_status": exc.status_code, "error_message": str(exc.detail),
        }) from exc

    actual, group_db, group_resolved = register_binding.token_axes(token_rec)
    axes = register_binding.compare_axes(expected, actual)
    if axes:
        record = register_binding.failure_record(
            boundary=register_binding.BOUNDARY_DISPATCH,
            axes=axes,
            run_context=expected,
            token_context=actual,
            correlation_id=register_binding.new_correlation_id(),
            run_id=run.get("run_id"),
            ai_run_id=run.get("run_id"),
            token_id=token_rec.get("token_id"),
            group_token_db=group_db,
            group_token_resolved=group_resolved,
            turn=run.get("_api_turn"),
        )
        register_binding.log_failure(record)
        raise _RegisterBindingRejected({
            "ok": False,
            "http_status": 403,
            "error_message": register_binding.BINDING_MESSAGE,
            "error": register_binding.forbidden_details(record),
        }, record)

    current_token_id = run.get("current_token_id")
    if current_token_id and token_rec.get("token_id") != current_token_id:
        # The axes happen to line up, but this is not the token the server is currently
        # bound to — a call left over from before a continuation. Refuse it here rather
        # than let it register against a hop that has moved on.
        raise _RegisterBindingRejected({
            "ok": False,
            "http_status": 403,
            "error_message": register_binding.BINDING_MESSAGE,
            "error": {
                "code": register_binding.CODE_FORBIDDEN,
                "message": register_binding.BINDING_MESSAGE,
                "details": {"reason": "token_not_current"},
            },
        })

    if expected["action"] not in _REGISTER_SCOPES:
        raise _RegisterBindingRejected({
            "ok": False, "http_status": 422,
            "error_message": f"action_scope {expected['action']!r} cannot register a document",
        }, source="action_scope")
    return expected, token_rec


def _register_envelope(context: dict, run: dict, tool_input: Optional[dict]) -> dict:
    """The /inbox body: server axes plus the scope's allowlisted model fields.

    `doc` is the predecessor for new and the target for the other three. test_run takes
    `doc_id` and never `prev_doc_id` — the key its handler does not read at all, which is
    why fixing only the action string would have turned the regression's 403 into a 400.
    """
    action, doc = context["action"], context["doc"]
    payload = tool_input if isinstance(tool_input, dict) else {}
    body: dict = {
        "action": action,
        "project": context["project"],
        "module": run.get("module") or "none",
        "group_name": context["group"],
    }
    body["prev_doc_id" if action == "new" else "doc_id"] = doc
    for field in _REGISTER_MODEL_FIELDS[action]:
        if field in payload:
            body[field] = payload[field]
    if action == "new":
        body["doc_type"] = str(payload.get("doc_type") or "").strip()
        body["title"] = payload.get("title") or ""
        body["content"] = payload.get("content") or ""
    return body


def _attach_document_probe(body: dict, token_rec) -> None:
    """end an API run's document body with its token's encoding probe.

    This hop is Python -> JSON, never a console, so the probe always matches and the
    body is exempt from the corruption heuristics ('?' stays punctuation). The server
    splits the line off before any guard or the stored file sees it; a model-supplied
    body fingerprint (computed without the probe) is still accepted against the body
    without it. An empty body stays empty (the server still rejects it as empty).
    """
    from flowgate.ai.source import encoding_probe
    content = body.get("content")
    token_id = token_rec.get("token_id") if isinstance(token_rec, dict) else None
    probe = encoding_probe.probe_for(str(token_id or ""))
    if not probe or not isinstance(content, str) or not content.strip():
        return
    # Same as the chat reply: drop probe line(s) the model wrote itself, keeping the
    # author's own trailing newline, so exactly one probe line is sent.
    while True:
        without, status, _received = encoding_probe.split_document_probe(content, probe)
        if status != encoding_probe.PROBE_MATCHED:
            break
        content = without
    if not content.strip():
        body["content"] = content
        return
    separator = "" if content.endswith("\n") else "\n"
    body["content"] = f"{content}{separator}{probe}\n"


def _post_inbox_json(run: dict, raw_token: str, body: dict) -> tuple[int, dict]:
    """Send one strict UTF-8 JSON request to the local inbox boundary."""
    req = urllib.request.Request(
        f"{provider_api._resolve_transport_api_base(run)}/inbox",
        data=json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8"),
        headers={
            "Content-Type": "application/json; charset=utf-8",
            "Authorization": f"Bearer {raw_token}",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8", errors="strict"))
    except urllib.error.HTTPError as exc:
        try:
            return exc.code, json.loads(exc.read().decode("utf-8", errors="strict"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return exc.code, {"error": "inbox returned a non-UTF-8 or invalid JSON response"}
    except (UnicodeEncodeError, UnicodeDecodeError) as exc:
        return 0, {"error": f"invalid UTF-8 transport payload: {exc}"}
    except Exception as exc:
        return 0, {"error": str(exc)}


def _review_submission_diagnostic(run: dict, response: dict, *, submitted: bool) -> None:
    """Keep bounded validation provenance without duplicating review text."""
    validation = response.get("validation") if isinstance(response.get("validation"), dict) else {}
    run["review_submission"] = {
        "doc_id": run.get("doc_ref"),
        "revision_no": response.get("revision_no"),
        "run_id": run.get("run_id"),
        "provider": run.get("provider_id") or run.get("provider"),
        "locale": run.get("locale"),
        "receipt": response.get("receipt"),
        "payload_identity": response.get("payload_identity"),
        "corruption_detected": validation.get("corruption_detected"),
        "fingerprint_supplied": validation.get("fingerprint_supplied"),
        "fingerprint_matched": validation.get("fingerprint_matched"),
        "force_used": validation.get("force_used"),
        "validated_at": response.get("validated_at"),
        "submitted": submitted,
        # why it was not submitted: the inbox refusal's own code/reason (e.g.
        # review_receipt_rejected / receipt_missing), not just submitted=false.
        "rejected_code": None if submitted else response.get("code"),
        "rejected_reason": None if submitted else response.get("reason"),
    }


def _inbox_register(run: dict, raw_token: str, tool_input: dict) -> tuple[int, dict]:
    """Register through the inbox; review scope first obtains a mandatory receipt."""
    try:
        context, _token_rec = _bind_register_context(run, raw_token)
    except _RegisterBindingRejected as rejected:
        if rejected.record is not None:
            run.setdefault("register_errors", []).append(rejected.record)
        status = int(rejected.response.get("http_status") or 403)
        if (_run_register_context(run).get("action") == "edit" or run.get("_register_edit_context")):
            from flowgate.flow.graph.ports import card_document_ports
            return card_document_ports.card_edit("normalize", status, rejected.response, source=rejected.source)
        return status, rejected.response
    if context["action"] == "edit":
        from flowgate.flow.graph.ports import card_document_ports
        refused = card_document_ports.card_edit("preflight", run, raw_token, tool_input, context)
        if refused is not None:
            return refused
    if run.get("transport_api_base") is None:
        run["transport_api_base"] = provider_api._sanitize_diagnostic_base(provider_api._resolve_transport_api_base(run))
        run["transport_fallback_kind"] = run.get("_transport_fallback_kind_resolved")

    # Assemble review meaning once. The two requests only add transport fields.
    body = _svc()._register_envelope(context, run, tool_input)
    if context["action"] in ("new", "edit"):
        _attach_document_probe(body, _token_rec)
    if context["action"] != "review":
        try:
            status, result = _post_inbox_json(run, raw_token, body)
        except Exception:
            if context["action"] != "edit":
                raise
            logger.exception("Agent inbox transport failed")
            status, result = 0, {"error": "inbox transport failed"}
        if context["action"] == "edit":
            from flowgate.flow.graph.ports import card_document_ports
            return card_document_ports.card_edit("normalize", status, result)
        return status, result

    dry_body = dict(body)
    dry_body["dry_run"] = True
    status, preflight = _post_inbox_json(run, raw_token, dry_body)
    _review_submission_diagnostic(run, preflight, submitted=False)
    receipt = preflight.get("receipt") if isinstance(preflight, dict) else None
    if status < 200 or status >= 300 or not isinstance(receipt, str) or not receipt:
        return status, preflight

    real_body = dict(body)
    real_body["receipt"] = receipt
    status, result = _post_inbox_json(run, raw_token, real_body)
    diagnostic = dict(preflight)
    if isinstance(result, dict):
        diagnostic.update(result)
    diagnostic["receipt"] = receipt
    _review_submission_diagnostic(run, diagnostic, submitted=200 <= status < 300)
    return status, result


# ── Judge / finish ──────────────────────────────────────────

def _oracle_new_docs(run: dict) -> list[dict]:
    """Run-attributed documents: non-draft docs past the run's baseline seq.

    The single filter shared by the live progress counter (get_status) and the final
    judge (_settle_and_judge) — the review The live counter previously showed
    the raw group max-seq delta (drafts and documents this run never made included),
    so it could read 4/3 mid-run while the judge later clamped to 3/3.
    """
    docs = db_docs.get_documents_by_group_id(run["group_id"])
    return sorted(
        (
            d for d in docs
            if (d.get("seq") or 0) > run["baseline_seq"] and (d.get("status") or "") != "draft"
        ),
        key=lambda d: d.get("seq") or 0,
    )
