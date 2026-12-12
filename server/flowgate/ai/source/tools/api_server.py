"""Server-mediated tools exposed to API providers.

All authority and filesystem context comes from the live run/token.  Model input
contains only operation arguments.
"""
from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path
from typing import Any

from flowgate.workspace.document.repository import documents as db_documents
from flowgate.delivery.gate.merge import review as git_service
from flowgate.interaction.help import help_catalog
from flowgate.infra.process import process_runner
from flowgate.ai.source.tools import remote_tool as remote_tool_service, registry as tool_registry
from flowgate.ai.source.snapshot import (
    access as snapshot_access_service,
    request as snapshot_request_service,
)
from flowgate.ai.source import source_common
from flowgate.account.identity.tokens import service as token_service
from flowgate.delivery.report.self_check import service as tr_self_check_service
from flowgate.interaction.help.url import help_url

DOCUMENT_SCOPES = frozenset({"new", "edit", "review", "test_run"})
CONFLICT_SCOPE = "resolve_conflict"
# a conflict resolver changes files only through the bound resolve endpoint,
# which validates every chunk. Whatever the registry grows into, these never reach it.
_CONFLICT_NEVER_OPS = frozenset({"write", "patch", "remove", "move"})
BASE_NAMES = ("read_document", "read_help", "create_question", "register_document")
SNAPSHOT_NAMES = ("request_source_snapshot", "access_source_snapshot", "run_source_snapshot")
SELF_CHECK_NAMES = ("run_self_check", "read_self_check", "cancel_self_check")
# a card worker hands a file of its worktree to a person for approval
# as an attachment of its own card's document. Answers at once; the decision never blocks the run.
ATTACHMENT_REQUEST_NAME = "request_attachment_upload"
ATTACHMENT_REQUEST_SCOPES = frozenset({"new", "edit", "review"})
ATTACHMENT_REQUEST_KINDS = frozenset({"read", "read_write"})
SOURCE_NAMES = ("read_source_file", "search_source", "glob_source", "stat_source", "diff_source", "log_source", "show_commit_source", "merge_preview_source", "patch_source_file", "write_source_file", "remove_source_file", "move_source_file")
# Provider names are stable aliases; every source operation dispatches through the HTTP remote service.
SOURCE_OPS = {
    "read_source_file": "read", "search_source": "grep", "glob_source": "glob",
    "stat_source": "stat", "diff_source": "diff", "log_source": "log", "show_commit_source": "show",
    "merge_preview_source": "merge_preview",
    "move_source_file": "move",
    "patch_source_file": "patch", "write_source_file": "write", "remove_source_file": "remove",
}


def _obj(properties: dict, required: list[str] | None = None) -> dict:
    return {"type": "object", "properties": properties, "required": required or [], "additionalProperties": False}


RANGE_SCHEMA = _obj({
    "start": {"type": "integer", "minimum": 0},
    "end": {"type": "integer", "minimum": 0},
}, ["start", "end"])
RANGE_SCHEMA["x-flowgate-range"] = True
LINE_RANGE_SCHEMA = _obj({
    "start": {"type": "integer", "minimum": 1},
    "end": {"type": "integer", "minimum": 1},
}, ["start", "end"])
LINE_RANGE_SCHEMA["x-flowgate-range"] = True
# Keep selectors optional and flat: providers commonly cannot produce top-level oneOf.
# `normalize_read_document_input` is the dedicated cardinality boundary.
READ_DOCUMENT_SCHEMA = _obj({
    "section": {"type": "string", "minLength": 1},
    "section_id": {"type": "string", "minLength": 1},
    "lines": LINE_RANGE_SCHEMA,
    "chars": RANGE_SCHEMA,
})
READ_HELP_SCHEMA = _obj({
    "item": {"type": "string", "minLength": 1},
    "child": {"type": "string", "minLength": 1},
})


def normalize_read_document_input(value: Any) -> dict:
    """Remove null selectors and validate exactly one remaining document selector."""
    if not isinstance(value, dict):
        raise ToolError(422, "schema_validation_failed", "input has invalid type")
    allowed = set(READ_DOCUMENT_SCHEMA["properties"])
    if any(key not in allowed for key in value):
        raise ToolError(422, "schema_validation_failed", "input has additional properties")
    normalized = {key: item for key, item in value.items() if item is not None}
    if len(normalized) > 1:
        raise ToolError(422, "schema_validation_failed", "input has conflicting selectors")
    validate(dict(READ_DOCUMENT_SCHEMA), normalized)
    return normalized


def normalize_read_help_input(value: Any) -> dict:
    validate(READ_HELP_SCHEMA, value)
    if value.get("child") and not value.get("item"):
        raise ToolError(422, "schema_validation_failed", "input.child requires input.item")
    return dict(value)

_WRITE_GUARD_PROPERTIES = {
    "base_sha256": {"type": "string"},
    "allow_mask_substitution": {"type": "boolean"},
    "allow_replacement_char": {"type": "boolean"},
    "reason": {"type": "string"},
}

SCHEMAS = {
    # start_line/end_line: the /remote/read line selector the
    # HTTP tool always had -- how a conflict chunk's advertised range is read back.
    "read_source_file": _obj({"path": {"type": "string", "minLength": 1}, "max_bytes": {"type": "integer", "minimum": 0}, "offset": {"type": "integer", "minimum": 0}, "length": {"type": "integer", "minimum": 0}, "start_line": {"type": "integer", "minimum": 1}, "end_line": {"type": "integer", "minimum": 1}, "encoding": {"type": "string"}, "ref": {"type": "string"}}, ["path"]),
    "search_source": _obj({"pattern": {"type": "string", "minLength": 1}, "path": {"type": "string"}, "glob": {"type": "string"}, "ignore_case": {"type": "boolean"}, "max_results": {"type": "integer", "minimum": 0}, "ref": {"type": "string"}}, ["pattern"]),
    "glob_source": _obj({"pattern": {"type": "string", "minLength": 1}, "path": {"type": "string"}, "ref": {"type": "string"}}, ["pattern"]),
    "stat_source": _obj({"path": {"type": "string", "minLength": 1}, "ref": {"type": "string"}}, ["path"]),
    "diff_source": _obj({"path": {"type": "string"}, "target_ref": {"type": "string", "minLength": 1}}),
    "log_source": _obj({"path": {"type": "string"}, "target_ref": {"type": "string", "minLength": 1}, "max_count": {"type": "integer", "minimum": 1}, "side": {"type": "string", "enum": ["head", "target"]}}),
    "show_commit_source": _obj({"sha": {"type": "string", "minLength": 4}}, ["sha"]),
    "merge_preview_source": _obj({"target_ref": {"type": "string", "minLength": 1}}),
    # v02gui 0015 T5: base_sha256 + override flags (plain string/boolean, no anyOf).
    "patch_source_file": _obj({"path": {"type": "string", "minLength": 1}, "old_string": {"type": "string", "minLength": 1}, "new_string": {"type": "string"}, "replace_all": {"type": "boolean"}, "encoding": {"type": "string"}, **_WRITE_GUARD_PROPERTIES}, ["path", "old_string", "new_string"]),
    "write_source_file": _obj({"path": {"type": "string", "minLength": 1}, "content": {"type": "string"}, "mode": {"type": "string", "enum": ["create", "overwrite", "append"]}, "encoding": {"type": "string"}, **_WRITE_GUARD_PROPERTIES}, ["path", "content"]),
    "move_source_file": _obj({"source_path": {"type": "string", "minLength": 1}, "target_path": {"type": "string", "minLength": 1}}, ["source_path", "target_path"]),
    "remove_source_file": _obj({"path": {"type": "string", "minLength": 1}, "recursive": {"type": "boolean"}}, ["path"]),
    # parallel_share -- the processors (workers) the run wishes to use; default 1.
    "run_self_check": _obj({"program": {"type": "string", "minLength": 1}, "args": {"type": "array", "items": {"type": "string"}}, "cwd": {"type": "string"}, "timeout_seconds": {"type": "integer", "minimum": 1}, "parallel_share": {"type": "integer", "minimum": 1}}, ["program"]),
    "read_self_check": _obj({
        "self_check_run_id": {"type": "string", "minLength": 1},
        "limit": {"type": "integer", "minimum": 1, "maximum": 100},
        # with self_check_run_id, also judge that run against this baseline run.
        "baseline_run_id": {"type": "string", "minLength": 1},
    }),
    "cancel_self_check": _obj({"self_check_run_id": {"type": "string", "minLength": 1}}, ["self_check_run_id"]),
    "read_document": READ_DOCUMENT_SCHEMA,
    "read_help": READ_HELP_SCHEMA,
    "create_question": _obj({"questions": {"type": "array", "minItems": 1, "items": _obj({"title": {"type": "string"}, "body": {"type": "string", "minLength": 1}, "options": {"type": "array", "items": {"type": "string", "minLength": 1, "maxLength": 200}, "maxItems": 10}}, ["body"])}}, ["questions"]),
    "request_source_snapshot": _obj({"reason":{"type":"string","minLength":1},"scope":{"type":"string","enum":["single_file","selected_files","directory","whole_source"]},"requested_paths":{"type":"array","items":{"type":"string","minLength":1}},"purpose":{"type":"string","minLength":1},"source_kind":{"type":"string","enum":["current_worktree"]}},["reason","scope","requested_paths","purpose"]),
    "access_source_snapshot": _obj({
        "snapshot_id":{"type":"string","minLength":1},
        "operation":{"type":"string","enum":["status","read","search","glob","stat"]},
        "path":{"type":"string","minLength":1},
        "pattern":{"type":"string","minLength":1},
        "glob":{"type":"string","minLength":1},
        "ignore_case":{"type":"boolean"},
        "max_results":{"type":"integer","minimum":1},
        "max_bytes":{"type":"integer","minimum":0},
        "offset":{"type":"integer","minimum":0},
        "length":{"type":"integer","minimum":0},
        "encoding":{"type":"string","minLength":1},
    },["snapshot_id","operation"]),
    "run_source_snapshot": _obj({
        "snapshot_id":{"type":"string","minLength":1},
        "task_kind":{"type":"string","enum":["build","test","lint","typecheck","dependency_analysis","static_analysis","temporary_experiment"]},
        "command":{"type":"string","minLength":1},
        "timeout_seconds":{"type":"integer","minimum":1},
        "claim_current_worktree":{"type":"boolean"},
    },["snapshot_id","task_kind","command"]),
}

# T-B4d: the card title candidate of a new / edit registration. The model sees a string; validate
# never refuses it (``x-flowgate-lenient``), so no value of it fails a registration — the title service judges it.
NODE_TITLE_SCHEMA = {"type": "string", "x-flowgate-lenient": True}
REGISTER_SCHEMAS = {
    "new": _obj({"title": {"type": "string"}, "content": {"type": "string", "minLength": 1}, "doc_type": {"type": "string"}, "node_title": NODE_TITLE_SCHEMA, "flow_title": {"type": "string", "description": "Optional short name for the whole task of the flow (names only the flow). Separate from the document title; ignored after naming."}}, ["content", "doc_type"]),
    "edit": _obj({"title": {"type": "string", "description": "Optional short name for the whole task of the flow (names only the flow); ignored after naming."}, "content": {"type": "string"}, "expected_revision": {"type": "integer", "minimum": 0}, "edit_reason": {"type": "string", "enum": ["rejected", "qna_followup", "user_comment", "worker_self"]}, "rejection_response": {"type": "string"}, "rejection_id": {"type": "string"}, "rejection_review_id": {"type": "integer"}, "node_title": NODE_TITLE_SCHEMA, "commit_message": {"type": "string", "description": "TR edit: English (ASCII) single line, at most 200 characters; recommended type(scope): summary. Required unless a valid saved message exists. Rejected for other document types."}}, ["content", "expected_revision", "edit_reason"]),
    # force_encoding_reason removed -- review never accepts a
    # model-authored corruption bypass, so the schema no longer exposes the field.
    "review": _obj({"verdict": {"type": "string", "enum": ["pass", "issues", "hold"]}, "findings": {"type": "array", "items": _obj({"locus": {"type": "string"}, "note": {"type": "string"}})}, "comment": {"type": "string"}, "body_sha256": {"type": "string"}, "body_chars": {"type": "integer"}}, ["verdict"]),
    "test_run": _obj({}),
}

DESCRIPTIONS = {name: name.replace("_", " ") for name in (*BASE_NAMES, *SNAPSHOT_NAMES, *SOURCE_NAMES, *SELF_CHECK_NAMES)}
_WRITE_GUARD_NOTE = (
    " Optional base_sha256 (read's source_sha256 or the previous write/patch response's sha256) "
    "refuses the edit with 409 base_changed if the file changed since. A change that replaces original "
    "text with '***' (masked_substitution_suspect) or adds U+FFFD not on disk (replacement_char_introduced) "
    "is refused with 422 unless allow_mask_substitution / allow_replacement_char is true with a reason. "
    "The response carries sha256 and, for .py/.json, post_write_check (syntax result, not blocking)."
)
DESCRIPTIONS["patch_source_file"] = "Replace exact matching text within one source file." + _WRITE_GUARD_NOTE
DESCRIPTIONS["write_source_file"] = (
    "Create a source file or replace/append its whole content (mode create|overwrite|append)." + _WRITE_GUARD_NOTE
)
DESCRIPTIONS["move_source_file"] = (
    "Move or rename one regular file inside the authorized worktree without overwriting any target. "
    "source_path and target_path are source-root-relative; missing target parents are created. "
    "Preserves bytes and Git staging; rejects aliases, directories, and paths outside the worktree."
)
DESCRIPTIONS["run_self_check"] = (
    "The only way a TR edit or TR(new) worker runs tests/verification. Runs program+args[] (cwd, timeout_seconds) in "
    "the current managed worktree and returns a self_check_run_id. In a TR(new) step the TR does not exist yet: the "
    "run belongs to your work token and is attached to the TR when you register it. "
    "Use the verification command named in the TR, else in the T; "
    "else the minimal check obvious from your change; if none can be determined stop with test_command_missing. "
    "Never search for another execution backend. If unavailable, report the returned reason and do not fall back. "
    "Every run reserves parallel_share logical processors (default 1) and its whole process tree runs on the "
    "processors it was granted only: ask for the worker count your command uses (e.g. pytest -n 2 --dist loadfile "
    "with parallel_share 2) and never give a tool more workers than that. The request is queued and answered at "
    "once (status queued): it runs in a copy of the worktree taken now, takes no Group lock, and waits until the "
    "host has a processor for it; read the result with read_self_check instead of sending it again. A new request "
    "of the same card cancels its earlier requests that have not started."
)
DESCRIPTIONS["read_self_check"] = (
    "Read Self-check evidence for the bound TR (in a TR(new) step: the runs your work token started). "
    "Omit self_check_run_id to list recent runs, or pass one to read "
    "that run in detail. Continue your work while queued/pending/running and read the result when needed. "
    "For a TR edit or TR(new) worker, on a non-zero exit read the output, fix the code "
    "within scope, then run_self_check again. TR review workers are read-only and may only inspect the recorded "
    "evidence; only TR edit and TR(new) workers may run or cancel Self-check. "
    "A completed pytest run carries result_summary (counts, failures, status none/incomplete/mismatch/complete) "
    "and environment_evidence. Pass baseline_run_id with self_check_run_id to get baseline_comparison: whether that "
    "earlier run, made before your first product change, may stand in for re-running the baseline, and if so "
    "new / existing / definition-changed / resolved-or-gone failures. It is advisory evidence only: it never turns "
    "a failure into a pass; a reusable=false answer cannot be used as comparison evidence."
)
DESCRIPTIONS["cancel_self_check"] = "Cancel a running run_self_check by self_check_run_id."
# T-B4d (①): one tool shares the four scope schemas, so the description names the scopes.
DESCRIPTIONS["register_document"] = (
    "Register the document for this step. Optional node_title (new and edit scopes only; other scopes reject it): "
    "a 20-30 character card title that tells at a glance what this work is; do not simply repeat the card kind name "
    "(for example \"Research\" or \"Requirement\"). Only offered when your prompt asks for it. It never affects "
    "whether the document registers."
)
DESCRIPTIONS["request_source_snapshot"] = "Retired (410). Use the live source tools."
DESCRIPTIONS["access_source_snapshot"] = (
    "Read a legacy created Snapshot for historical compatibility only. New work uses the live source tools."
)
DESCRIPTIONS["run_source_snapshot"] = (
    "Retired (410). Execution is not offered through Snapshot."
)
DESCRIPTIONS["read_help"] = (
    "Read personalized help without HTTP. Empty input returns the help index; "
    "item returns one item; item plus child returns one child. child requires item."
)
# ref-capable source tools: the bare name.replace("_", " ") default left
# no hint that ref switches between the working tree and a committed Git tree, or that
# merge_preview_source's own return values are meant to be fed back in as ref. Overriding
# these descriptions lets a provider discover that link from the tool definition alone,
# without a separate read_help round trip.
DESCRIPTIONS["read_source_file"] = (
    "Read a file, or only lines start_line..end_line of it (1-based, inclusive; both together, "
    "not with offset/length/max_bytes). Omit ref to read the current worktree (including uncommitted changes); "
    "set ref to a commit/tree/ref to read that committed tree instead. Feed merge_preview_source's "
    "head/target_sha/merge_base/merge_tree into ref to inspect each side of a merge."
)
DESCRIPTIONS["search_source"] = (
    "Search the source tree with a regular expression. Omit ref to search the current worktree "
    "(including uncommitted changes); set ref to a commit/tree/ref to search that committed tree instead. "
    "merge_preview_source's head/target_sha/merge_base/merge_tree can be passed as ref."
)
DESCRIPTIONS["glob_source"] = (
    "List file paths matching a glob pattern. Omit ref to list the current worktree (including uncommitted "
    "changes); set ref to a commit/tree/ref to list that committed tree instead. merge_preview_source's "
    "head/target_sha/merge_base/merge_tree can be passed as ref."
)
DESCRIPTIONS["stat_source"] = (
    "Inspect whether a path exists and its type/size. Omit ref to inspect the current worktree (including "
    "uncommitted changes); set ref to a commit/tree/ref to inspect that committed tree instead. "
    "merge_preview_source's head/target_sha/merge_base/merge_tree can be passed as ref."
)
DESCRIPTIONS["merge_preview_source"] = (
    "Preview a 3-way merge of HEAD onto target_ref without changing anything, and return "
    "merge_base/head/target_sha/merge_tree -- four committed-tree refs, not the worktree. Pass one of "
    "them as read_source_file.ref (or search_source/glob_source/stat_source.ref) to inspect that "
    "committed tree: head for HEAD, target_sha for target/main, merge_base for the common base, or "
    "merge_tree for the candidate merge result -- merge_tree's conflicted files contain "
    "<<<<<<< / ======= / >>>>>>> markers. To inspect the current worktree (including uncommitted "
    "changes) instead, omit ref entirely; none of merge_preview_source's return values represent it."
)


def ready() -> bool:
    """Static readiness: registry, strict binder and the TR Self-check runner are all present.

    run_test (a Source Bundle Scratch runner) is gone; the API provider's test
    capability is the Self-check path a TR edit run verifies through.
    """
    return (set(SOURCE_NAMES) <= set(SCHEMAS) and set(SELF_CHECK_NAMES) <= set(SCHEMAS)
            and callable(require_group_root) and callable(self_check_call))


class ToolError(Exception):
    def __init__(self, status: int, reason: str, message: str | None = None):
        self.status, self.reason, self.message = status, reason, message or reason
        super().__init__(self.message)


def _step_type(run: dict) -> str | None:
    doc = db_documents.get_by_id(run.get("doc_ref"))
    return str(doc.get("type_code") or doc.get("type") or "").upper() if doc else None


def _is_tr_new(run: dict) -> bool:
    """A TR(new) run: before the TR exists, the step is the workflow head, not doc_ref's own type.

    Same head lookup as remote_tool_service / help_catalog, so the advertisement, the help
    item and tr_self_check_service.draft_target agree on what a TR(new) step is.
    """
    if run.get("action_scope") != "new" or not run.get("doc_ref"):
        return False
    head_type, failed = remote_tool_service._worker_token_step_type_result(
        {"doc_ref": run.get("doc_ref"), "action_scope": "new"})
    return not failed and str(head_type or "").upper() == "TR"


def definitions_for_run(run: dict) -> list[dict]:
    context = run.get("register_context") or {}
    scope = context.get("action") or run.get("action_scope")
    bound = {**run, "action_scope": scope, "doc_ref": context.get("doc") or run.get("doc_ref")}
    run["_register_edit_context"] = scope == "edit"
    if scope not in DOCUMENT_SCOPES:
        raise ToolError(422, "invalid_action_scope")
    step_type = _step_type(bound)
    if not step_type:
        raise ToolError(409, "toolset_unavailable")
    names = list(BASE_NAMES)
    from flowgate.workspace.question import tools as question_tools
    item_id = question_tools.responder_item(run)
    if item_id is not None:
        names = [name for name in names if name not in ("register_document", "create_question")]
    # One judgment for both halves: tool_registry.kind_for_step decides what
    # is advertised here, and remote_tool_service grants that same kind at call time, so an
    # API provider can never be handed a tool its live token would 403 on -- nor be denied one
    # its token would allow. The remote service still authenticates each live token and picks
    # the authorized root, so advertisement must not reject a valid non-Git project fallback.
    kind, _reason = tool_registry.kind_for_step(scope, step_type)
    allowed_ops = set(tool_registry.tool_names(kind, scope))
    tr_edit = scope == "edit" and step_type == "TR" and bool(run.get("doc_ref"))
    tr_review = scope == "review" and step_type == "TR" and bool(run.get("doc_ref"))
    names += [name for name, op in SOURCE_OPS.items() if op in allowed_ops]
    if tr_edit or _is_tr_new(bound):
        # 0652/0656: TR edit uses Self-check as its execution path; TR review validates the live
        # worktree plus read-only Self-check evidence. the earlier implementation: a TR(new) worker runs it too,
        # before its TR exists; the runs are owned by its token and linked on registration.
        names += list(SELF_CHECK_NAMES)
    elif tr_review:
        names += ["read_self_check"]
    if scope in ATTACHMENT_REQUEST_SCOPES and kind in ATTACHMENT_REQUEST_KINDS:
        names.append(ATTACHMENT_REQUEST_NAME)
    # Source Bundle and its TS worker tools (access/run_source_bundle, run_test) are
    # gone. Every step works on the live source tools; an official TS result comes only from
    # the server spec run.
    result = []
    for name in names:
        if name == ATTACHMENT_REQUEST_NAME:
            from flowgate.workspace.document.attachments.requests import (
                tools as attachment_request_tools,
            )

            result.append({"name": name, "description": attachment_request_tools.CARD_DESCRIPTION,
                           "schema": attachment_request_tools.CARD_SCHEMA, "completion": False})
            continue
        schema = REGISTER_SCHEMAS[scope] if name == "register_document" else SCHEMAS[name]
        if name == "register_document" and scope == "edit":
            from flowgate.flow.graph.ports import card_document_ports
            run["_register_edit_context"] = True
            if card_document_ports.registered(card_document_ports.CARD_DOCUMENT_EDIT):
                schema = card_document_ports.card_edit("schema", run, schema)
        result.append({"name": name, "description": DESCRIPTIONS[name], "schema": schema, "completion": name == "register_document"})
    result += question_tools.definitions(item_id)
    return result


def conflict_tool_definitions() -> list[dict]:
    """The tools a resolve_conflict API run may call besides ``resolve_git_conflict``.

    the same judgment as everywhere else -- ``tool_registry.kind_for_step``
    gives resolve_conflict the ``read`` kind, ``tool_names`` turns it into the operations
    the conflict mention's Remote source section lists, and ``remote_tool_service`` grants
    that same kind (read/grep scopes) to the run's token at call time and binds it to the
    conflict session's root. Plus ``read_help``, which the API prompt points to in place of
    the mention's help URL. Write/patch/remove are excluded even if a kind ever allowed them.
    """
    kind, _reason = tool_registry.kind_for_step(CONFLICT_SCOPE)
    allowed_ops = set(tool_registry.tool_names(kind, CONFLICT_SCOPE)) - _CONFLICT_NEVER_OPS
    names = ["read_help"] + [name for name, op in SOURCE_OPS.items() if op in allowed_ops]
    return [
        {"name": name, "description": DESCRIPTIONS[name], "schema": SCHEMAS[name], "completion": False}
        for name in names
    ]


def open_conflict_counts(run: dict) -> tuple[int, int]:
    """``(files, chunks)`` still carrying conflict markers in the run's merge session."""
    # a branch merge is addressed by project (see git_service.merge_session_owner_args).
    owner_group, owner_project = git_service.merge_session_owner_args(run["merge_id"], run["group_id"])
    conflicts = git_service.list_conflicts(
        owner_group, int(run["merge_id"]), **({"project_id": owner_project} if owner_project else {}),
    )
    counts = [int(f.get("conflict_count") or 0) for f in conflicts.get("files") or []]
    return sum(1 for n in counts if n > 0), sum(counts)


def validate(schema: dict, value: Any, path: str = "input") -> None:
    if schema.get("x-flowgate-lenient"):
        return                                  # T-B4d: no type / length / enum check (the name is allowlisted)
    if schema is READ_DOCUMENT_SCHEMA:
        normalize_read_document_input(value)
        return
    alternatives = schema.get("oneOf")
    if alternatives is not None:
        valid_count = 0
        for alternative in alternatives:
            try:
                validate(alternative, value, path)
                valid_count += 1
            except ToolError:
                pass
        if valid_count != 1:
            raise ToolError(422, "schema_validation_failed", f"{path} has invalid selector or range")
        return
    typ = schema.get("type")
    valid = ((typ == "object" and isinstance(value, dict)) or (typ == "array" and isinstance(value, list)) or
             (typ == "string" and isinstance(value, str)) or (typ == "integer" and isinstance(value, int) and not isinstance(value, bool)) or
             (typ == "boolean" and isinstance(value, bool)))
    if typ and not valid:
        raise ToolError(422, "schema_validation_failed", f"{path} has invalid type")
    if typ == "object":
        props = schema.get("properties", {})
        if schema.get("additionalProperties") is False and any(k not in props for k in value):
            raise ToolError(422, "schema_validation_failed", f"{path} has additional properties")
        for key in schema.get("required", []):
            if key not in value:
                raise ToolError(422, "schema_validation_failed", f"{path}.{key} is required")
        for key, item in value.items():
            if key in props:
                validate(props[key], item, f"{path}.{key}")
        if schema.get("x-flowgate-range") and value["start"] > value["end"]:
            raise ToolError(422, "schema_validation_failed", f"{path}.start must not exceed {path}.end")
    elif typ == "array":
        if len(value) < schema.get("minItems", 0) or len(value) > schema.get("maxItems", 10**9):
            raise ToolError(422, "schema_validation_failed", f"{path} has invalid length")
        for index, item in enumerate(value):
            validate(schema.get("items", {}), item, f"{path}[{index}]")
    elif typ == "string":
        if len(value) < schema.get("minLength", 0) or len(value) > schema.get("maxLength", 10**9) or ("enum" in schema and value not in schema["enum"]):
            raise ToolError(422, "schema_validation_failed", f"{path} has invalid value")
    elif typ == "integer" and value < schema.get("minimum", value):
        raise ToolError(422, "schema_validation_failed", f"{path} is below minimum")


def require_group_root(run: dict) -> Path:
    from flowgate.account.identity.repository import tokens as db_tokens
    from flowgate.flow.graph.ports import graph_source_hooks
    token_id = run.get("current_token_id") or run.get("token_id")
    token = db_tokens.get_by_id(token_id) if token_id else None
    if run.get("graph_exec_id") and not token:
        raise ToolError(409, "graph_worktree_unavailable")
    try:
        graph_source_hooks.reject_group_source(token, "api_group_source")
    except graph_source_hooks.GraphSourceError as exc:
        raise ToolError(409, exc.code, exc.message) from exc
    root = Path(str(run.get("source_root") or ""))
    project, group = run.get("project_id"), run.get("group_id")
    if not project or not group or not root.is_dir():
        raise ToolError(409, "group_worktree_unavailable")
    expected = git_service.effective_src_root(project, group)
    try:
        if expected is None or root.resolve(strict=True) != Path(expected).resolve(strict=True):
            raise ToolError(409, "group_worktree_unavailable")
    except (OSError, RuntimeError):
        raise ToolError(409, "group_worktree_unavailable")
    return root


def read_help(run: dict, raw_token: str, tool_input: dict) -> tuple[int, dict]:
    """Build the same personalized help views as the HTTP routes, without networking."""
    try:
        token_rec = token_service.verify(raw_token)
    except Exception as exc:  # a live run should always carry a valid token
        raise ToolError(401, "help_token_invalid") from exc
    locale = help_catalog.normalize_locale(str(token_rec.get("continuation_locale") or "ko"))
    base_url = str(run.get("api_base_url") or "/flowgate/api/v1").rstrip("/")
    ctx = help_catalog.resolve_context(token_rec, locale, base_url)
    envelope = {"ok": True, "version": help_catalog.VERSION, "base_url": ctx["base_url"], "locale": ctx["locale"]}
    item, child = tool_input.get("item"), tool_input.get("child")
    if item and "/" in item:
        item, slash_child = item.split("/", 1)
        if child and child != slash_child:
            raise ToolError(422, "schema_validation_failed", "Conflicting help child")
        child = slash_child
    if not item:
        assembled = help_catalog.build_index(ctx)
        return 200, {**envelope, "form": "index", "item_url": f"{base_url}/help/items/{{name}}", "child_url": f"{base_url}/help/items/{{name}}/{{child}}", "bulk_url": f"{base_url}/help?items={{name1}},{{name2}}", "detail_url": f"{base_url}/help?detail=true", "items": assembled["items"]}
    decision = help_catalog.decide_visibility(item, ctx)
    if decision.reason == "unknown_item":
        return 404, {"ok": False, "http_status": 404, "error_message": f"Unknown help item: {item}", "help_url": help_url()}
    if not decision.visible:
        return 403, {"ok": False, "http_status": 403, "error_message": f"Help item '{item}' is not available for this token", "help_url": help_url()}
    try:
        if child:
            if child not in {entry["name"] for entry in help_catalog.enumerate_children(item, ctx)}:
                return 404, {"ok": False, "http_status": 404, "error_message": f"Unknown child '{child}' of help item '{item}'", "help_url": help_url()}
            body = help_catalog.build_child(item, child, ctx)
        else:
            body = help_catalog.build_item(item, ctx)
    except help_catalog.HelpSupplierError:
        return 500, {"ok": False, "http_status": 500, "error_message": f"Failed to build help item '{item}'", "help_url": help_url()}
    return 200, {**envelope, **body}


def _snapshot_token(run: dict, raw_token: str) -> dict:
    try:
        token = token_service.verify(raw_token)
        snapshot_request_service.validate_request_authority(token, run)
        return token
    except snapshot_request_service.SnapshotRequestError as exc:
        raise ToolError(exc.status, exc.code, exc.message) from exc
    except Exception as exc:
        raise ToolError(403, "snapshot_request_forbidden", "a live AI run/token is required") from exc


def request_source_snapshot(run: dict, raw_token: str, tool_input: dict, remaining_sec: float = 0) -> tuple[int, dict]:
    raise ToolError(410, "snapshot_feature_retired", "Legacy Snapshot requests are retired; use the live source tools")
    token = _snapshot_token(run, raw_token)
    data = snapshot_request_service.request_data_for_run(run, token, tool_input)
    try:
        row = snapshot_request_service.create_request(data, str(token.get("issued_to") or "ai-worker"))
    except snapshot_request_service.SnapshotRequestError as exc:
        raise ToolError(exc.status, exc.code, exc.message) from exc
    reused = bool(row.get("reused_pending"))
    row = snapshot_request_service.wait_for_decision(row, remaining_sec)
    public = {key: row.get(key) for key in (
        "snapshot_id", "status", "scope", "requested_paths", "source_kind",
        "project_id", "group_id", "run_id", "chain_id", "token_id", "provider_id",
        "requested_provider_id", "actual_provider_name", "provider_source", "attempt_no",
        "fallback_used", "requested_at", "rejection_reason", "failure_code", "failure_reason",
    )}
    return (201 if not reused and row.get("status")=="requested" else 200), {
        "ok":True, "request_id":row.get("snapshot_id"), "status":row.get("status"),
        "request":public, "materialized":row.get("status")=="created",
        "requires_human_decision":row.get("status")=="requested",
        "reused_pending":reused, "wait_timed_out":row.get("wait_timed_out",False),
    }


def access_source_snapshot(run: dict, raw_token: str, tool_input: dict) -> tuple[int, dict]:
    _snapshot_token(run, raw_token)
    try:
        status, payload = snapshot_access_service.access(run, tool_input)
        if 200 <= status < 300:
            run["snapshot_reads"] = int(run.get("snapshot_reads") or 0) + 1
        return status, payload
    except snapshot_access_service.SnapshotAccessError as exc:
        return exc.status, exc.payload(str(tool_input.get("operation") or "access"))


def run_source_snapshot(
    run: dict, raw_token: str, tool_input: dict, remaining_sec: float,
) -> tuple[int, dict]:
    raise ToolError(410, "snapshot_feature_retired", "Legacy Snapshot execution is retired")
    _snapshot_token(run, raw_token)
    try:
        return snapshot_access_service.execute(
            run, tool_input, remaining_sec=remaining_sec,
            source_tool_calls=int(run.get("source_tool_calls") or 0),
            snapshot_reads=int(run.get("snapshot_reads") or 0),
        )
    except snapshot_access_service.SnapshotAccessError as exc:
        return exc.status, exc.payload("execute")


def source_call(run: dict, raw_token: str, name: str, tool_input: dict) -> tuple[int, dict]:
    # stage 3: a path-only guard from the shared source module; live source calls
    # never reach into the legacy Snapshot service.
    try:
        source_common.guard_artifact_promotion(name, tool_input)
    except source_common.PromotionBlocked as exc:
        return exc.status, exc.payload(name)
    # remote_tool_service is the sole live-token/root authority.  In particular, it
    # preserves worktree fail-closed mutation gates while allowing approved base-root
    # fallback projects; the API adapter must not second-guess that selection.
    status, payload = remote_tool_service.handle(SOURCE_OPS[name], raw_token, dict(tool_input))
    payload.pop("continuation", None)
    return status, payload


def test_root(run: dict) -> Path:
    """Use a verified worktree for integrated projects, otherwise the server-selected root."""
    project = run.get("project_id")
    try:
        integrated = bool((git_service.db_git.get_config(project) or {}).get("enabled"))
    except Exception as exc:
        # Unknown integration state must never be treated as non-Git: an integrated project may execute tests only in its verified group worktree.
        raise ToolError(409, "git_integration_lookup_failed") from exc
    if integrated:
        return require_group_root(run)
    root = Path(str(run.get("source_root") or ""))
    if not root.is_dir():
        raise ToolError(409, "source_root_unavailable")
    return root


# Worker-facing reasons: the cause is returned and the run stops; no other backend is tried.
SELF_CHECK_WORKER_REASONS = {
    "selfcheck_worktree_unavailable": "managed_worktree_missing",
    "selfcheck_disabled": "self_check_unavailable",
    "selfcheck_recovery_incomplete": "self_check_unavailable",
    "selfcheck_document_unavailable": "self_check_unavailable",
}


def _baseline_arg(tool_input: dict) -> dict:
    """read_self_check's optional baseline run, passed on only when it is named."""
    baseline_run_id = tool_input.get("baseline_run_id")
    return {"baseline_run_id": baseline_run_id} if baseline_run_id else {}


def self_check_call(run: dict, raw_token: str, name: str, tool_input: dict) -> tuple[int, dict]:
    """Bind Self-check calls to the current TR; review scope is evidence-read-only."""
    try:
        token = token_service.verify(raw_token)
    except Exception as exc:
        raise ToolError(401, "selfcheck_token_invalid") from exc
    # a Graph attempt token is not refused here; tr_self_check_service runs it in its
    # attempt tree (or answers 409 graph_attempt_inactive / graph_worktree_unavailable).
    doc_id = run.get("doc_ref")
    scope = run.get("action_scope")
    if scope == "new":
        return _draft_self_check_call(run, token, name, tool_input)
    if not (scope == token.get("action_scope") and scope in {"edit", "review"}
            and doc_id == token.get("doc_ref") and run.get("group_id") == token.get("group_id")
            and run.get("project_id") == token.get("project")
            and str((db_documents.get_by_id(doc_id) or {}).get("type_code") or "").upper() == "TR"):
        raise ToolError(403, "selfcheck_forbidden")
    if scope != "edit" and name in {"run_self_check", "cancel_self_check"}:
        raise ToolError(403, "selfcheck_forbidden")
    try:
        if name == "run_self_check":
            row = tr_self_check_service.start(doc_id, tool_input, token.get("issued_to"), token)
            return 202, {"ok": True, **row}
        if name == "read_self_check":
            run_id = tool_input.get("self_check_run_id")
            if run_id:
                return 200, {"ok": True, **tr_self_check_service.read(doc_id, run_id, **_baseline_arg(tool_input))}
            limit = tool_input.get("limit", 20)
            if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 100:
                raise ToolError(422, "schema_validation_failed", "input.limit must be between 1 and 100")
            return 200, {"ok": True, "runs": tr_self_check_service.list_runs(doc_id, limit)}
        if name == "cancel_self_check":
            return 200, {"ok": True, **tr_self_check_service.cancel(doc_id, tool_input["self_check_run_id"])}
        raise ToolError(422, "invalid_tool_call")
    except tr_self_check_service.SelfCheckError as exc:
        raise ToolError(exc.status, SELF_CHECK_WORKER_REASONS.get(exc.code, exc.code), exc.detail) from exc


def _draft_self_check_call(run: dict, token: dict, name: str, tool_input: dict) -> tuple[int, dict]:
    """TR(new) Self-check. The live token owns the runs; there is no TR id yet.

    The run must be the token's own run; draft_target then checks the token's sequence
    document, project/group and that the workflow head is a pending TR.
    """
    if not (token.get("action_scope") == "new" and run.get("doc_ref") == token.get("doc_ref")
            and run.get("group_id") == token.get("group_id") and run.get("project_id") == token.get("project")):
        raise ToolError(403, "selfcheck_forbidden")
    try:
        if name == "run_self_check":
            return 202, {"ok": True, **tr_self_check_service.start_draft(token, tool_input)}
        if name == "read_self_check":
            run_id = tool_input.get("self_check_run_id")
            if run_id:
                return 200, {"ok": True, **tr_self_check_service.read_draft(token, run_id, **_baseline_arg(tool_input))}
            limit = tool_input.get("limit", 20)
            if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 100:
                raise ToolError(422, "schema_validation_failed", "input.limit must be between 1 and 100")
            return 200, {"ok": True, "runs": tr_self_check_service.list_draft_runs(token, limit)}
        if name == "cancel_self_check":
            return 200, {"ok": True, **tr_self_check_service.cancel_draft(token, tool_input["self_check_run_id"])}
        raise ToolError(422, "invalid_tool_call")
    except tr_self_check_service.SelfCheckError as exc:
        raise ToolError(exc.status, SELF_CHECK_WORKER_REASONS.get(exc.code, exc.code), exc.detail) from exc


def attachment_request_call(run: dict, tool_input: Any) -> tuple[int, dict]:
    """the card worker's attachment upload request (in-process)."""
    from flowgate.workspace.document.attachments.requests import tools as attachment_request_tools

    return attachment_request_tools.call(run, tool_input)


def error_payload(name: str, exc: ToolError) -> tuple[int, dict]:
    code = "conflict" if exc.status == 409 else "invalid_request" if exc.status in (400, 422) else "unavailable"
    return exc.status, {"ok": False, "op": name, "error": {"code": code, "message": exc.message, "details": {"reason": exc.reason}}}
