"""Work plan (WP) domain service — the earlier change.

One validator, one writer, two callers. The human API (documents/routers/work_plan.py)
and the AI inbox branch (api/inbox_routes.py) both come through this module, because
makes that the whole point of the design: "the validator and the save service are
the only channel for both the human and the AI path". Two validators would drift within a release.

Contracts implemented here
  * canonical JSON schema, key order, unknown-field policy
  * ``{"code", "message", "errors": [{loc, key, code, msg}]}`` failures
  * create / read / save shapes (the routes only marshal)
  * inbox flavour: same verdicts, inbox's own failure envelope
  * every threshold; this module is the only place they are written
  * quantity → step expansion (the definition of the canonical body)
  * layered validation; a layer with errors never runs the next one

Deliberately NOT here: apply/preview/fill and the applications journal
. Those need the workflow sequence and belong to the next task set.
"""
from __future__ import annotations
from flowgate.ai.prompt import terminal_prompt
from flowgate.flow.graph.ports import card_document_ports as document_write_ports

import json
import os
import re
import secrets
import tempfile
import unicodedata
from pathlib import Path
from typing import Any, Iterable, Optional

from flowgate.workspace.document.repository import document_revisions as db_revisions
from flowgate.workspace.document.repository import templates as db_templates
from flowgate.workspace.document.core.constants import (
    STEP_NOTE_MAX_CHARS,
    WORK_PLAN_COUNTABLE_ORDER,
    WORK_PLAN_LOCKED_TYPES,
    WORK_PLAN_PAIR_MAP,
    WORK_PLAN_SHEET_TYPES,
    WORK_PLAN_STEP_TYPES,
    WORK_PLAN_TYPE,
    WORK_PLAN_TYPE_UNITS,
)
from flowgate.workspace.document.core.type_code import STEP_KEY_RE as KEY_PATTERN
from flowgate.flow.workplan.plan import card_stages

# The definitions below were moved to the plan_* modules of this folder; every name stays importable from here.
from flowgate.flow.workplan.plan.plan_constants import (  # noqa: F401
    BINDING_ADVISORY, CANDIDATE_FIELD_ORDER, CARD_ID_MAX_CHARS, CARD_ID_PATTERN, CARD_ID_RESERVED_PREFIX,
    CONTROL_CHARS, COUNT_MAX, COUNT_MIN, DEFAULTS_FIELD_ORDER, DOCUMENT_FILENAME, ERRORS_REPORTED_MAX,
    FALLBACK_LOCALE, HELP_TEMPLATE_PATH, LOCALES, LOCKED_REASON_SERVER_ASSEMBLED, LOCKED_REASON_VALUES,
    NOTE_MAX_CHARS, OPTIONAL_STEP_FIELDS, ORIGINS, PAIR_ROLES, PRE_INSTRUCTION_ATTACHMENT_FIELD_ORDER,
    PRE_INSTRUCTION_CONTROL_CHARS, PRE_INSTRUCTION_TEXT_MAX_CHARS, PROVIDER_CANDIDATES_MAX,
    PROVIDER_ID_PATTERN, SHA256_PATTERN, STEPS_MAX, STEP_FIELD_ORDER, TITLE_TEMPLATES, TOP_LEVEL_ORDER,
    WP_VERSION_SUPPORTED, _TITLE_PREFIXES, review_count_absolute_max, review_count_choices, step_contract,
)
from flowgate.flow.workplan.plan.plan_errors import (  # noqa: F401
    RevisionSnapshotError, WorkPlanUnreadable, WorkPlanValidationError, _EMPTY_SELECTION_WHAT, _ERROR_COPY,
    _HEADLINE, _INBOX_NOT_JSON, _INBOX_NOT_JSON_WHERE, _INBOX_PREFIX, _copy, _error, _is_retired_type,
    _meta_object, empty_selection_error, error_response, inbox_error_message, inbox_not_json_message,
    metadata_with_title_locale, normalize_locale, render_errors, resolve_title_locale,
)
from flowgate.flow.workplan.plan.plan_types import (  # noqa: F401
    _best_rows_by_code, _order_codes, _type_name, annotate_types, empty_recovery_body, expand_steps,
    initial_body, is_unwritten_plan, legacy_card_id, list_countable_types, make_key, make_step, type_order,
    workflow_type_counts,
)
from flowgate.flow.workplan.plan.plan_providers import (  # noqa: F401
    _assigned_provider, _effective_chain, _registered_provider_ids, _registered_providers, _used_provider_ids,
    provider_group_label, provider_status, snapshot_candidates,
)
from flowgate.flow.workplan.plan.plan_checks import (  # noqa: F401
    _candidate_ids, _check_defaults, _check_provider_candidates, _is_int, _note_errors,
    _pre_instruction_attachment_shape_errors, _pre_instruction_text_errors, _structure_errors,
    _unknown_fields, card_id_is_valid, upgrade_v1_to_v2,
)
from flowgate.flow.workplan.plan.plan_canonical import (  # noqa: F401
    _canonical_step_value, body_stores_card_ids, canonical_path_for_doc, canonicalize, dumps,
    plan_path_for_doc, write_body_atomically,
)
from flowgate.flow.workplan.plan.plan_card_ids import (  # noqa: F401
    _BASE36, _fixed_order_keys, assign_card_ids, card_type_of_step, new_card_id,
)
from flowgate.flow.workplan.plan.plan_template import (  # noqa: F401
    TEMPLATE_HEADING, TEMPLATE_RULES, _contract_rule_lines, canonical_step_examples,
    capability_warning_findings, contract_example, template_body, template_payload,
)


def _check_step_shape(step: Any, loc: str) -> list[dict]:
    if not isinstance(step, dict):
        return [_error("type_invalid", loc, field=loc)]
    errors = _unknown_fields(step, STEP_FIELD_ORDER, loc)
    key = step.get("key")
    if not isinstance(key, str) or not KEY_PATTERN.match(key):
        errors.append(_error("key_format_invalid", f"{loc}.key", value=key))
        key = None
    for field in STEP_FIELD_ORDER:
        if field in OPTIONAL_STEP_FIELDS:
            continue
        if field not in step:
            errors.append(_error("missing_field", f"{loc}.{field}", key, field=f"{loc}.{field}"))
    card_id = step.get("card_id")
    if card_id is not None and not card_id_is_valid(card_id):
        errors.append(_error(
            "card_id_invalid", f"{loc}.card_id", key, value=card_id, max=CARD_ID_MAX_CHARS,
        ))
    mode = step.get("instruction_mode")
    if mode is not None and (mode not in ("use", "omit") or not instruction_mode_allowed(step)):
        errors.append(_error("enum_not_allowed", f"{loc}.instruction_mode", key,
                             field=f"{loc}.instruction_mode"))
    type_code = step.get("type")
    if type_code not in WORK_PLAN_STEP_TYPES:
        errors.append(_error("enum_not_allowed", f"{loc}.type", key, field=f"{loc}.type"))
    if not _is_int(step.get("ordinal")):
        errors.append(_error("type_invalid", f"{loc}.ordinal", key, field=f"{loc}.ordinal"))
    pair_key = step.get("pair_key")
    if pair_key is not None and (not isinstance(pair_key, str) or not KEY_PATTERN.match(pair_key)):
        errors.append(_error("key_format_invalid", f"{loc}.pair_key", key, value=pair_key))
    if step.get("pair_role") not in PAIR_ROLES:
        errors.append(_error("enum_not_allowed", f"{loc}.pair_role", key, field=f"{loc}.pair_role"))
    if step.get("origin") not in ORIGINS:
        errors.append(_error("enum_not_allowed", f"{loc}.origin", key, field=f"{loc}.origin"))
    if not isinstance(step.get("locked"), bool):
        errors.append(_error("type_invalid", f"{loc}.locked", key, field=f"{loc}.locked"))
    locked_reason = step.get("locked_reason")
    if locked_reason is not None and locked_reason != LOCKED_REASON_SERVER_ASSEMBLED:
        errors.append(_error("enum_not_allowed", f"{loc}.locked_reason", key,
                             field=f"{loc}.locked_reason"))
    provider_id = step.get("provider_id")
    if provider_id is not None and (
        not isinstance(provider_id, str) or not PROVIDER_ID_PATTERN.match(provider_id)
    ):
        errors.append(_error("provider_id_format_invalid", f"{loc}.provider_id", key,
                             value=provider_id))
    display = step.get("provider_display_name")
    if display is not None and not isinstance(display, str):
        errors.append(_error("type_invalid", f"{loc}.provider_display_name", key,
                             field=f"{loc}.provider_display_name"))
    elif provider_id is None and display is not None:
        # provider-unspecified is the pair (provider_id=null,
        # provider_display_name=null) — never id=null with a leftover display name.
        errors.append(_error("provider_display_name_without_provider_id",
                             f"{loc}.provider_display_name", key))
    errors.extend(_note_errors(step.get("note"), f"{loc}.note", key))
    if "review_count" in step:
        review_count = step.get("review_count")
        if (
            not _is_int(review_count)
            or review_count < -1
            or review_count > review_count_absolute_max()
        ):
            errors.append(_error("review_count_invalid", f"{loc}.review_count", key))
    reviewer_id = step.get("reviewer_provider_id")
    if "reviewer_provider_id" in step and reviewer_id is not None and (
        not isinstance(reviewer_id, str) or not PROVIDER_ID_PATTERN.match(reviewer_id)
    ):
        errors.append(_error(
            "provider_id_format_invalid", f"{loc}.reviewer_provider_id", key,
            value=reviewer_id,
        ))
    reviewer_display = step.get("reviewer_provider_display_name")
    if "reviewer_provider_display_name" in step:
        if reviewer_display is not None and not isinstance(reviewer_display, str):
            errors.append(_error(
                "type_invalid", f"{loc}.reviewer_provider_display_name", key,
                field=f"{loc}.reviewer_provider_display_name",
            ))
        elif reviewer_id is None and reviewer_display is not None:
            errors.append(_error(
                "reviewer_display_name_without_provider_id",
                f"{loc}.reviewer_provider_display_name", key,
            ))
    if "pre_instruction_text" in step:
        errors.extend(_pre_instruction_text_errors(
            step.get("pre_instruction_text"), f"{loc}.pre_instruction_text", key,
        ))
    if "pre_instruction_attachment" in step:
        errors.extend(_pre_instruction_attachment_shape_errors(
            step.get("pre_instruction_attachment"),
            f"{loc}.pre_instruction_attachment",
            key,
        ))
    return errors


def validate(
    body: Any,
    *,
    project_id: Optional[str] = None,
    doc_id: Optional[str] = None,
    action: str = "save",
    enforce_provider_scope: bool = True,
    allow_pre_instruction_attachments: bool = True,
) -> dict:
    """Run every layer of the earlier implementation and return the canonical body.

    Raises WorkPlanValidationError carrying all errors of the first failing layer.
    Layers are not merged on purpose (decision 5): reporting "the count is out
    of range" together with "the steps do not match the counts" would show two places
    to fix where there is only one.

    enforce_provider_scope=False is used only when reading a plan *already on
    disk* (load_body). A plan that passed validation when written must not become entirely
    unopenable just because a provider was later deleted from the project — the editor already
    handles a vanished provider as a greyed name (unavailable_provider). Format checks still run.
    """
    def fail(errors: list[dict]):
        raise WorkPlanValidationError(errors, action=action)

    # ── layer 1: can it be read at all ──────────────────────────────────────
    if not isinstance(body, dict):
        fail([_error("json_parse_failed", "")])
    version = body.get("wp_version")
    if not _is_int(version):
        fail([_error("wp_version_invalid", "wp_version")])
    if version > WP_VERSION_SUPPORTED:
        fail([_error("wp_version_unsupported", "wp_version", value=version)])
    # v1 is promoted only in memory. Reads never rewrite the file or bump a revision;
    # the next successful canonical save is the persistence boundary.
    body = upgrade_v1_to_v2(body)

    # ── layer 2: top-level fields ───────────────────────────────────────────
    errors: list[dict] = []
    expected_types = {
        "binding": str,
        "counted_types": list,
        "quantities": dict,
        "provider_candidates": list,
        "defaults": dict,
        "steps": list,
    }
    for field, expected in expected_types.items():
        if field not in body:
            errors.append(_error("missing_field", field, field=field))
        elif not isinstance(body[field], expected):
            errors.append(_error("type_invalid", field, field=field))
    errors.extend(_unknown_fields(body, TOP_LEVEL_ORDER, ""))
    if "card_stage_model" in body and body["card_stage_model"] != card_stages.MODEL:
        errors.append(_error("enum_not_allowed", "card_stage_model", field="card_stage_model"))
    if body.get("binding") != BINDING_ADVISORY:
        errors.append(_error("binding_not_allowed", "binding"))
    if errors:
        fail(errors)

    counted_types = body["counted_types"]
    quantities = body["quantities"]

    # ── layer 3: the quantity boxes ─────────────────────────────────────────
    if not counted_types:
        errors.append(_error("empty_selection", "counted_types", what_key="counted_types"))
    known_codes = set(WORK_PLAN_TYPE_UNITS)
    seen_codes: set[str] = set()
    for index, code in enumerate(counted_types):
        if not isinstance(code, str) or code not in known_codes:
            errors.append(_error("unknown_type_code", f"counted_types[{index}]", code=code))
            continue
        if code in seen_codes:
            errors.append(_error("duplicate_type", f"counted_types[{index}]", code=code))
        seen_codes.add(code)
    if set(quantities) != {c for c in counted_types if isinstance(c, str)}:
        errors.append(_error("quantities_key_mismatch", "quantities"))
    for code, quantity in quantities.items():
        loc = f"quantities.{code}"
        if not isinstance(quantity, dict):
            errors.append(_error("type_invalid", loc, field=loc))
            continue
        errors.extend(_unknown_fields(quantity, ("unit", "count"), loc))
        expected_unit = WORK_PLAN_TYPE_UNITS.get(code)
        if expected_unit and quantity.get("unit") != expected_unit:
            errors.append(_error("unit_mismatch", f"{loc}.unit", code=code, expected=expected_unit))
        count = quantity.get("count")
        if not _is_int(count):
            errors.append(_error("count_not_integer", f"{loc}.count"))
        elif count < COUNT_MIN or count > COUNT_MAX:
            errors.append(_error("count_out_of_range", f"{loc}.count",
                                 min=COUNT_MIN, max=COUNT_MAX))
        elif count > 0 and enforce_provider_scope and _is_retired_type(code):
            # F99-5: a write (create / save / inbox) never expands a new T2 (→ TR2) card.
            # A plan already on disk (load_body, enforce_provider_scope=False) still opens.
            errors.append(_error("type_retired", f"{loc}.count", code=code))
    if errors:
        fail(errors)

    # ── layer 4: providers ──────────────────────────────────────────────────
    # the registered list is read once per validation. The candidate list itself is
    # not widened here — candidates are "the AI-delegation range", the registered list is "what a human may pick".
    registered_providers = (
        _registered_providers(project_id) if enforce_provider_scope else []
    )
    registered_ids = {
        str(provider["id"]) for provider in registered_providers if provider.get("id")
    }
    errors.extend(_check_provider_candidates(body["provider_candidates"]))
    errors.extend(_check_defaults(
        body["defaults"], body["provider_candidates"], registered_ids, enforce_provider_scope,
    ))
    if errors:
        fail(errors)

    # ── layer 5: one step at a time ─────────────────────────────────────────
    steps = body["steps"]
    for index, step in enumerate(steps):
        errors.extend(_check_step_shape(step, f"steps[{index}]"))
    seen_keys: set[str] = set()
    for index, step in enumerate(steps):
        if not isinstance(step, dict):
            continue
        key = step.get("key")
        if not isinstance(key, str):
            continue
        if key in seen_keys:
            errors.append(_error("duplicate_key", f"steps[{index}].key", key, value=key))
        seen_keys.add(key)
    # a body with no card_id anywhere is a legacy body — fill
    # card_id = key in memory. A body where only some steps carry one is not a legacy body
    # and not a complete one either; the save path assigns ids before this runs
    # (assign_card_ids), so a partial body here is refused rather than guessed at.
    with_card_id = [
        step for step in steps
        if isinstance(step, dict) and step.get("card_id") is not None
    ]
    if not with_card_id:
        steps = [
            {**step, "card_id": legacy_card_id(
                step.get("key"), step.get("pair_key"), step.get("pair_role"),
            )} if isinstance(step, dict) else step
            for step in steps
        ]
        body = {**body, "steps": steps}
    else:
        for index, step in enumerate(steps):
            if isinstance(step, dict) and step.get("card_id") is None:
                errors.append(_error(
                    "card_id_missing", f"steps[{index}].card_id", step.get("key"),
                ))
    if errors:
        fail(errors)

    # ── layer 6: do the steps match the counts and the card structure ──────
    # (mixed mode): the array order IS the plan order, so the steps
    # are no longer compared with expand_steps() position by position. What is fixed is the
    # set of keys a quantity box expands to, and two structural invariants:
    #   (a) an instruction is immediately followed by its result, and a result never stands
    #       alone — a set card moves as one unit;
    #   (b) inside one type, ordinals appear in order 1..n.
    expected_steps = expand_steps(counted_types, quantities, project_id)
    if body.get("card_stage_model") == card_stages.MODEL:
        expected_steps = card_stages.upgrade({"steps": expected_steps})["steps"]
    expected_by_key = {step["key"]: step for step in expected_steps}
    if {s["key"] for s in steps} != set(expected_by_key) or len(steps) != len(expected_steps):
        errors.append(_error("steps_quantity_mismatch", "steps"))
    if len(steps) > STEPS_MAX:
        errors.append(_error("steps_too_many", "steps", max=STEPS_MAX))
    if errors:
        fail(errors)
    errors.extend(_structure_errors(steps, expected_by_key))
    if errors:
        fail(errors)

    # ── layer 7: what the values mean ───────────────────────────────────────
    # an unlocked step's provider need only be a candidate or currently registered.
    selectable_ids = _candidate_ids(body["provider_candidates"]) | registered_ids
    reviewer_names = {
        str(provider["id"]): provider.get("name")
        for provider in registered_providers
        if provider.get("id")
    }
    allowed_review_counts = set(review_count_choices())
    for index, step in enumerate(steps):
        loc = f"steps[{index}]"
        key = step.get("key")
        expected = expected_by_key[key]
        if (
            step.get("type") != expected["type"]
            or step.get("ordinal") != expected["ordinal"]
            or step.get("pair_key") != expected["pair_key"]
            or step.get("pair_role") != expected["pair_role"]
        ):
            errors.append(_error("step_shape_mismatch", loc, key))
        if (
            step.get("locked") != expected["locked"]
            or step.get("locked_reason") != expected["locked_reason"]
        ):
            errors.append(_error("locked_flag_mismatch", f"{loc}.locked", key))

        review_count = step.get("review_count")
        reviewer_id = step.get("reviewer_provider_id")
        reviewer_display = step.get("reviewer_provider_display_name")
        pre_text = step.get("pre_instruction_text")
        pre_attachment = step.get("pre_instruction_attachment")

        if enforce_provider_scope and review_count not in allowed_review_counts:
            errors.append(_error("review_count_invalid", f"{loc}.review_count", key))
        if review_count == 0 and (reviewer_id is not None or reviewer_display is not None):
            errors.append(_error("reviewer_not_allowed", f"{loc}.reviewer_provider_id", key))
        elif reviewer_id is not None and enforce_provider_scope:
            if reviewer_id not in reviewer_names:
                errors.append(_error(
                    "reviewer_provider_unavailable",
                    f"{loc}.reviewer_provider_id", key,
                ))
            else:
                # The saved display name is a server snapshot, never trusted request copy.
                step["reviewer_provider_display_name"] = reviewer_names[reviewer_id]

        if expected["locked"]:
            if step.get("provider_id") is not None:
                errors.append(_error("provider_not_allowed", f"{loc}.provider_id", key))
            if (step.get("note") or "").strip():
                errors.append(_error("note_not_allowed", f"{loc}.note", key))
            if review_count != 0 or reviewer_id is not None or reviewer_display is not None:
                errors.append(_error("reviewer_not_allowed", f"{loc}.review_count", key))
            if pre_text not in (None, "") or pre_attachment is not None:
                errors.append(_error("pre_instruction_not_allowed",
                                     f"{loc}.pre_instruction_text", key))
            if step.get("origin") != "system":
                errors.append(_error("origin_not_allowed", f"{loc}.origin", key))
        else:
            if step.get("provider_id") is not None:
                if enforce_provider_scope and step["provider_id"] not in selectable_ids:
                    errors.append(_error(
                        "provider_not_candidate", f"{loc}.provider_id", key,
                        value=step["provider_id"],
                    ))
            if step.get("pair_role") == "result" and not (
                body.get("card_stage_model") == card_stages.MODEL and step.get("type") in card_stages.DESIGN_TYPES
            ) and (
                pre_text not in (None, "") or pre_attachment is not None
            ):
                errors.append(_error(
                    "pre_instruction_not_allowed", f"{loc}.pre_instruction_text", key,
                ))

        if pre_attachment is not None:
            if not allow_pre_instruction_attachments:
                errors.append(_error(
                    "pre_instruction_attachment_ai_forbidden",
                    f"{loc}.pre_instruction_attachment", key,
                ))
            elif enforce_provider_scope:
                from flowgate.flow.workplan.plan import attachment as wp_attach

                ref_code = wp_attach.validate_reference(doc_id, pre_attachment)
                if ref_code:
                    errors.append(_error(
                        ref_code, f"{loc}.pre_instruction_attachment", key,
                    ))
    if errors:
        fail(errors)

    return canonicalize(body)


# ── Reading a stored plan ────────────────────────────────

def load_body(
    path,
    project_id: Optional[str] = None,
    doc_id: Optional[str] = None,
) -> dict:
    """Read + validate a canonical file. Raises WorkPlanUnreadable, never a 500.

    project_id now reaches validate so a project's own countable-type
    registry (order, overrides) decides layer 6/7, not just the global one — every
    caller of this function passes the document's own project_id.
    """
    try:
        raw = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        raise WorkPlanUnreadable("file_missing", str(exc)) from exc
    try:
        parsed = json.loads(raw)
    except (json.JSONDecodeError, ValueError) as exc:
        raise WorkPlanUnreadable("not_json", str(exc), raw=raw) from exc
    if not isinstance(parsed, dict):
        raise WorkPlanUnreadable("not_json", "top level is not an object", raw=raw)
    version = parsed.get("wp_version")
    if _is_int(version) and version > WP_VERSION_SUPPORTED:
        raise WorkPlanUnreadable(
            "wp_version_unsupported", f"wp_version={version}", raw=raw
        )
    try:
        # reads do not re-ask about provider scope. The save already did, and if a
        # deleted provider blocked the plan from opening, the "vanished provider" marker could never be seen.
        return validate(
            parsed,
            project_id=project_id,
            doc_id=doc_id,
            enforce_provider_scope=False,
        )
    except WorkPlanValidationError as exc:
        first = render_errors(exc.errors, FALLBACK_LOCALE)[0]
        raise WorkPlanUnreadable(
            "schema_invalid", f"{first['loc']}: {first['msg']}", raw=raw
        ) from exc


def resolve_revision_snapshot(
    row: dict,
    *,
    project_id: Optional[str],
    doc_id: Optional[str] = None,
) -> Path:
    """Resolve and validate one stored WP recovery source, or fail closed."""
    from flowgate.infra.storage import paths as storage_paths

    if doc_id is not None and row.get("doc_id") != doc_id:
        raise RevisionSnapshotError("revision snapshot belongs to another document")
    stored = str(row.get("backup_path") or "").strip()
    resolved = storage_paths.resolve_storage_path(stored, project_id)
    if resolved is None:
        raise RevisionSnapshotError("revision snapshot path is missing or outside storage")
    try:
        load_body(resolved, project_id=project_id, doc_id=doc_id)
    except WorkPlanUnreadable as exc:
        raise RevisionSnapshotError(
            f"revision snapshot is not a readable work plan: {exc.reason}"
        ) from exc
    return resolved


def ensure_revision_snapshot(
    doc: dict,
    canonical_path,
    *,
    created_by: str,
    revision_no: int = 0,
    edit_reason: str = "user_comment",
) -> dict:
    """Preserve the exact canonical WP bytes as one durable revision snapshot.

    Repeated calls return the existing row after validating its path and body. They
    never rewrite its file, even when the live canonical has since changed. An
    unexplained file at the deterministic destination is not adopted as a baseline.
    """
    from flowgate.infra.storage import paths as storage_paths

    doc_id = str(doc.get("doc_id") or "")
    project_id = doc.get("project_id")
    canonical = Path(canonical_path).resolve(strict=False)
    if (
        not doc_id
        or not canonical.is_file()
        or not storage_paths.within_allowed_roots(canonical, project_id)
    ):
        raise RevisionSnapshotError("canonical work plan path is missing or outside storage")

    try:
        existing = db_revisions.get_single_by_doc_revision(doc_id, int(revision_no))
    except db_revisions.RevisionAmbiguityError as exc:
        raise RevisionSnapshotError(str(exc)) from exc
    if existing is not None:
        resolve_revision_snapshot(existing, project_id=project_id, doc_id=doc_id)
        return existing

    suffix = canonical.suffix or ".json"
    revisions_dir = canonical.parent / "revisions"
    destination = revisions_dir / f"{doc_id}.r{int(revision_no)}{suffix}"
    if not storage_paths.within_allowed_roots(destination, project_id):
        raise RevisionSnapshotError("revision snapshot destination is outside storage")

    try:
        source_bytes = canonical.read_bytes()
        revisions_dir.mkdir(parents=True, exist_ok=True)
        destination = destination.resolve(strict=False)
        if not storage_paths.within_allowed_roots(destination, project_id):
            raise RevisionSnapshotError("revision snapshot destination is outside storage")
        with document_write_ports.write_paths([destination]), destination.open("xb") as fh:
            fh.write(source_bytes)
            fh.flush()
            os.fsync(fh.fileno())
    except FileExistsError as exc:
        raise RevisionSnapshotError(
            "revision snapshot file exists without an unambiguous database row"
        ) from exc
    except RevisionSnapshotError:
        raise
    except (OSError, UnicodeError) as exc:
        raise RevisionSnapshotError(f"revision snapshot write failed: {exc}") from exc

    try:
        # Validate the bytes that were actually made durable, not a regenerated body.
        try:
            load_body(destination, project_id=project_id, doc_id=doc_id)
        except WorkPlanUnreadable as exc:
            raise RevisionSnapshotError(
                f"revision snapshot is not a readable work plan: {exc.reason}"
            ) from exc
        row, created = db_revisions.create_once({
            "doc_id": doc_id,
            "revision_no": int(revision_no),
            "backup_path": storage_paths.to_storage_relative(destination, project_id),
            "edit_reason": edit_reason,
            "linked_doc_id": None,
            "created_by": created_by,
        })
        if not created:
            # A competing process won the DB identity. Its source is authoritative;
            # this call's unreferenced file must not become a second candidate.
            winner = resolve_revision_snapshot(
                row, project_id=project_id, doc_id=doc_id,
            )
            if winner.resolve(strict=False) != destination:
                try:
                    destination.unlink()
                except OSError:
                    pass
        return row
    except BaseException:
        try:
            destination.unlink()
        except OSError:
            pass
        raise


# ── Derived views (computed on read, never stored) ───────────────

INSTRUCTION_MODE_PAIR_TYPES = ("N", "T")
INSTRUCTION_MODE_DESIGN_TYPES = ("D", "P", "L", "DB")


def instruction_mode_allowed(step: dict) -> bool:
    """The step carries its card's instruction choice (``instruction_mode``): an N/T instruction step, or a
    D/P/L/DB design step, whose own pre-instruction is the card's Design instruction (DS) line."""
    return (card_stages.is_instruction(step) or (step.get("type") in INSTRUCTION_MODE_PAIR_TYPES and step.get("pair_role") == "instruction")
            or (step.get("type") in INSTRUCTION_MODE_DESIGN_TYPES and step.get("pair_role") == "single"))


def instruction_omitted(step: dict) -> bool:
    """A stored N/T instruction remains intact but contributes no execution stage. An omitted design card's step
    is not this: it is the card's Design document and still runs; only the card's Design instruction stage goes."""
    return (instruction_mode_allowed(step) and step.get("pair_role") == "instruction"
            and step.get("instruction_mode") == "omit")


def _carries_instruction_mode(step: Any) -> bool:
    return isinstance(step, dict) and instruction_mode_allowed(step) and isinstance(step.get("card_id"), str)


def instruction_mode_changes(previous: Optional[dict], plan: dict) -> list[tuple[int, dict]]:
    """``(index, step)`` of the plan's steps carrying an instruction choice (N/T instruction, D/P/L/DB design)
    whose card had another instruction choice in ``previous`` (the body the save replaces; no field counts as
    ``use``). A card the previous body did not have is new and has no run, so it is never listed (the earlier implementation: a started
    card's choice is locked on save)."""
    before = {
        step["card_id"]: step.get("instruction_mode") or "use"
        for step in ((previous or {}).get("steps") or []) if _carries_instruction_mode(step)
    }
    return [
        (index, step) for index, step in enumerate(plan.get("steps") or [])
        if _carries_instruction_mode(step) and step["card_id"] in before
        and before[step["card_id"]] != (step.get("instruction_mode") or "use")
    ]


def instruction_mode_defaults(previous: Optional[dict], plan: dict) -> dict:
    """``plan`` with ``instruction_mode: "use"`` written on each step carrying an instruction choice that has none
    (no field or null) while its card had an explicit choice in ``previous`` (the body the save replaces).

    No field reads as ``use`` wherever a plan is shown or counted, but the deploy leaves a card's setting alone on no
    field (a legacy plan never chose). Once a plan has chosen for a card, a body that drops the field (a JSON import,
    an AI edit, an older revision restored) withdraws that choice: it is stored as ``use``, so the read, the counts
    and the deploy agree. The field is the step's last canonical field, before its ``x_`` fields."""
    if (previous or {}).get("card_stage_model") == card_stages.MODEL:
        plan = card_stages.upgrade(plan)
    chosen = {
        step["card_id"] for step in ((previous or {}).get("steps") or [])
        if _carries_instruction_mode(step) and step.get("instruction_mode") in ("use", "omit")
    }
    if not chosen:
        return plan
    steps, changed = [], False
    for step in plan.get("steps") or []:
        if (_carries_instruction_mode(step) and step["card_id"] in chosen
                and step.get("instruction_mode") is None):
            fields = {k: v for k, v in step.items() if k != "instruction_mode" and not str(k).startswith("x_")}
            extensions = {k: v for k, v in step.items() if str(k).startswith("x_")}
            step = {**fields, "instruction_mode": "use", **extensions}
            changed = True
        steps.append(step)
    return {**plan, "steps": steps} if changed else plan


def instruction_mode_started_errors(changes: list[tuple[int, dict]], locked: set) -> list[dict]:
    """The field errors (``instruction_mode_started``) of the changed steps whose card is in ``locked``."""
    return [
        _error("instruction_mode_started", f"steps[{index}].instruction_mode", step.get("key"),
               value=step["card_id"], field=f"steps[{index}].instruction_mode")
        for index, step in changes if step["card_id"] in locked
    ]


# ``plan_summary`` and ``plan_requests`` use the validator, the loader and the instruction helpers above and import this
# module, so importing them here would be an import cycle. Their names are exported on first access instead.
_SUMMARY_NAMES = frozenset({
    "_NOTE_CHANGED_TEMPLATES", "_QUANTITY_SET_TEMPLATES", "_quantities_line", "assignment_summary",
    "change_summary", "derived_title", "totals", "unassigned_step_count",
})
_REQUESTS_NAMES = frozenset({
    "auto_plan_body", "load_previous_body", "request_work_plan_fill",
})


def __getattr__(name: str):
    if name in _SUMMARY_NAMES:
        from flowgate.flow.workplan.plan import plan_summary

        return getattr(plan_summary, name)
    if name in _REQUESTS_NAMES:
        from flowgate.flow.workplan.plan import plan_requests

        return getattr(plan_requests, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


# ``from ...plan.service import *`` imported every public module-level name before the split. With a module
# ``__getattr__`` the lazily exported public names are not in ``globals()``, so list them explicitly: every public name
# defined or imported here (what a wildcard import took without ``__all__``) plus the public lazy names above.
__all__ = sorted(
    {name for name in globals() if not name.startswith("_")}
    | {name for name in _SUMMARY_NAMES | _REQUESTS_NAMES if not name.startswith("_")}
)
