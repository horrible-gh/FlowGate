"""FlowGate — process flow service (OutBox/InBox/approval/rejection/group)."""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import sqlite3
import time
from datetime import datetime
from typing import Any

from flowgate.infra import db
from flowgate.workspace.project.repository import groups as db_groups
from flowgate.workspace.project.repository import projects as db_projects
from flowgate.workspace.project.templates import provision as template_provision
from flowgate.workspace.document.core import header_lint as linter
from flowgate.workspace.project.numbering import service as numbering_service
from flowgate.infra.storage import paths as storage_paths
from flowgate.workspace.document.core.roots.live import is_live_root as _is_live_root
from flowgate.workspace.document.repository.document_type_labels import get_type_name, get_type_names_map
from flowgate.infra.git.credentials import GitServiceError
import LogAssist.log as perf_log

# Names of this module that live in the process_* modules next to it: every one of them,
# private ones included, stays importable from here.
from flowgate.workspace.document.workflow.process_constants import (  # noqa: F401 - re-exported
    _ALLOWED_PATH_PREFIXES, _BUG_TEMPLATE_SECTIONS, _build_bug_template_body, _get_next_label, _REPORT_TEMPLATE_MAP,
    _RULE_TEMPLATE_DIRS, APPROVABLE_TYPES, AUTO_RESULT_DRAFT_TYPES, CANCEL_FOLLOWUP_ACTION_LABELS,
    D005_CANCEL_TYPES, DC_REVIEW_PRESETS, GROUP_ACTION_REASON_OPTIONS, GROUP_HISTORY_EXCLUDED_STATUSES,
    GROUP_HISTORY_EXCLUDED_TYPES, GROUP_NEXT_ACTION_FLOW, GROUP_NEXT_ACTION_SOURCE_TYPES,
    GROUP_NEXT_ACTION_STAGE_BY_TYPE, LOCATION_LABELS, NEXT_TYPE_TEMPLATE_MAP, PREFIX_SUFFIX_MAX,
    REVIEW_REQUEST_TYPES, REVISION_REQUEST_TYPES, TYPE_ACTION_MESSAGES, TYPE_ACTIONS, VR_MIGRATION_TARGET_TYPES,
    WORKFLOW_ROOT_TYPES,
)
from flowgate.workspace.document.workflow.process_next_action import (  # noqa: F401 - re-exported
    _build_next_action_candidates, _build_next_action_context_fields, _build_reference_qa_items,
    _collect_next_stage_candidates, _find_in_allowed_storage_buckets, _find_latest_source_doc_for_stage,
    _get_project_roots, _parse_template_headings, _resolve_group_next_action_context, _resolve_requirement_context,
    _to_docs_root_relative,
)
from flowgate.workspace.document.workflow.process_helpers import (  # noqa: F401 - re-exported
    _build_group_action_note, _build_group_event_label, _build_next_action_label, _build_status_label,
    _can_close_group, _find_file_in_accept, _find_file_in_any_bucket, _find_file_in_bucket_tree,
    _find_file_in_reject, _find_file_location_in_any_bucket, _get_doc_memo_file, _get_group_action_reason_label,
    _get_next_ac_sequence, _get_reject_reason, _group_documents_with_actions, _normalize_group_reason_option,
    _parse_questions, _read_file_from_any_bucket, _read_memo_header, _resolve_storage_path, _safe_filename,
    _slugify, _split_header_and_body, _strip_status_header_inplace, document_write_ports,
)
from flowgate.workspace.document.workflow.process_requests import (  # noqa: F401 - re-exported
    cancel_document, create_answer, create_review_request, create_revision_request, resume_document,
)
from flowgate.workspace.document.workflow.process_approval import (  # noqa: F401 - re-exported
    approve_document, reject_document,
)
from flowgate.workspace.document.workflow.process_views import (  # noqa: F401 - re-exported
    _build_tv_tvr_sets, _compute_current_stage, build_clipboard_text, get_answer_form_data, get_group_detail,
    get_group_list, get_inbox_detail, get_inbox_list, get_outbox_list, get_settings_view,
)
from flowgate.workspace.document.workflow.process_groups import (  # noqa: F401 - re-exported
    _apply_group_terminal_action, _ensure_group_discard_type, _GROUP_DISCARD_TYPE, close_group, create_group,
    dispose_group, get_modules_for_project, get_projects_with_modules, is_group_disposed, update_group,
)
from flowgate.workspace.document.workflow.process_migration import (  # noqa: F401 - re-exported
    _batch_migrate, _build_migration_filename, _build_self_contained_sections, _cleanup_outbox_file,
    _cleanup_related_outbox_files, _collect_migration_targets, _create_ac_file, _create_auto_result_inbox_draft,
    _create_inbox_result_file, _create_rj_file, _get_migration_type_seq, _locate_file, _migrate_single_file,
    _render_design_template_section, _resolve_prefix_filename, _resolve_unique_filename,
)
from flowgate.workspace.document.workflow.process_dc import (  # noqa: F401 - re-exported
    _build_dc_approval_preview, _build_dc_artifact_memo_file_map, _build_dc_error_file_items, _build_dc_file_items,
    _build_dc_item_payload, _collect_approved_file_validation_issues, _collect_dc_artifact_memo_file_candidates,
    _collect_dc_bundle_mismatch_files, _collect_dc_ds_linked_files, _dc_approve_artifacts, _DC_ARTIFACT_TYPES,
    _dc_reject_all_artifacts, _make_dc_file_item, _normalize_approved_files, _read_dc_file_content,
    _resolve_dc_error_doc_id, resolve_bundle_targets, validate_approved_files,
)
from flowgate.workspace.document.workflow.process_tv_support import (  # noqa: F401 - re-exported
    _apply_aggregate, _build_tv_file_content, _build_tvr_file_content, _clear_impl_override, _compute_tv_aggregate,
    _find_test_report_path, _FOLLOWUP_VALUES, _move_test_report_to_archive, _parse_refs_csv, _parse_scenarios_json,
    _read_test_report_file, _resolve_tv_clear_impl, _run_clear, _sanitize_title, _sync_documents_status_from_tv,
    _t_doc_to_number, _transition_tv_status, _tv_doc_to_number, _tv_error, _TV_PERMIT_SCENARIO_APPEND,
    _TV_STATUS_TO_DOCUMENTS_STATUS, _TV_T_ALLOWED_STATUS, _TV_TVR_ELIGIBLE, _TVR_APPROVABLE_STATUSES,
    _tvr_doc_to_number, _write_test_report_file, TV_STATUS_CLOSED, TV_STATUS_DISCARDED, TV_STATUS_FAIL,
    TV_STATUS_OPEN, TV_STATUS_PASS, TV_STATUS_REJECT, TV_STATUS_RUNNING,
)
from flowgate.workspace.document.workflow.process_tv import (  # noqa: F401 - re-exported
    append_scenario, approve_tv, close_tv_force, create_tv, hold_to_skip, input_scenario_result, retry_clear,
    run_tv,
)
from flowgate.workspace.document.workflow.process_tvr import (  # noqa: F401 - re-exported
    _create_design_reopen_ds_draft, _create_rerun_t_inbox_draft, _followup_design_reopen, _followup_rerun_t,
    _maybe_archive_previous_set, _resolve_tvr_id_for_update, approve_tvr, create_tvr, get_tv_detail, get_tvr_detail,
    reject_tvr,
)
from flowgate.workspace.document.workflow.process_storage import (  # noqa: F401 - re-exported
    _FILE_TREE_NATURAL_RE, _file_tree_sort_key, _storage_create_target, create_storage_file, create_storage_folder,
    get_file_tree,
)
from flowgate.workspace.document.workflow.process_group_tree import (  # noqa: F401 - re-exported
    get_group_tree, get_group_tree_overview_summary, get_hidden_group_tree,
)

logger = logging.getLogger(__name__)


# ── OutBox service ────────────────────────────────────────────────────────────

def create_workflow_root(
    project: str, module: str, title: str,
    slug: str, priority: str, body: str,
    owner: str = "admin",
    group_id: str = "",
    new_group_name: str = "",
    doc_type: str = "R",
    template: str = "default",
    locale: str = "en",
    work_base_ref: str = "",
) -> dict:
    """Create an R/B workflow-root document and reserve its group/document ID."""
    # Validate input values
    errors: list[Any] = []
    doc_type = (doc_type or "R").strip().upper()
    if doc_type not in WORKFLOW_ROOT_TYPES:
        errors.append(f"Invalid workflow root type: '{doc_type}'")

    title = (title or "").strip()
    if not title:
        errors.append("title must be between 1 and 100 characters.")
    elif len(title) > linter.TITLE_MAX_LEN:
        errors.append(f"title must be at most {linter.TITLE_MAX_LEN} characters.")

    slug_input = (slug or "").strip()
    slug_value = ""
    if slug_input:
        slug_value = _slugify(slug_input)
        if slug_value == "untitled":
            errors.append("Please use English letters and numbers for the slug.")

    priority = (priority or "medium").strip().lower()
    if priority not in linter.VALID_PRIORITIES:
        errors.append(f"Invalid priority: '{priority}'")

    # Validate project/module
    allowed = db.get_allowed_projects()
    project_names, project_modules = linter._normalize_allowed_projects(allowed)

    if project_names and project not in project_names:
        errors.append(f"Unregistered project/module combination: {project}/{module}")
    elif project_modules:
        if (project, "") not in project_modules and (project, module) not in project_modules:
            errors.append(f"Unregistered project/module combination: {project}/{module}")

    # Group-related validation
    group_id = (group_id or "").strip()
    new_group_name = (new_group_name or "").strip()
    requested_work_base_ref = work_base_ref if isinstance(work_base_ref, str) else ""
    stored_work_base_ref = None

    if group_id and new_group_name:
        errors.append("Please specify either an existing group or a new group, not both.")
    if requested_work_base_ref and not group_id:
        # A new group's work_base_ref is validated up front because insert_group()
        # below needs an already-vetted value. An existing group's ref instead goes
        # through git_service.change_group_work_base_ref once that group is confirmed
        # in the "elif group_id:" branch -- the change path the PATCH work-base route
        # shares: extended lock, busy provision and
        # the conditional save under the group row lock, only the expected compare left out.
        try:
            from flowgate.delivery.gate.merge import review as git_service
            stored_work_base_ref = git_service.validate_group_work_base_ref(
                project, requested_work_base_ref
            )
        except GitServiceError as exc:
            error = {"code": exc.code, "message": exc.message}
            if exc.details:
                error["details"] = exc.details
            errors.append(error)

    if errors:
        return {"status": "error", "errors": errors}

    if stored_work_base_ref is None and not group_id:
        # a new Git group pins the project base AS OF NOW instead of
        # following whatever the project base becomes later.
        from flowgate.delivery.gate.merge import review as git_service
        try:
            stored_work_base_ref = git_service.default_work_base_ref_for_new_group(project)
        except GitServiceError as exc:
            error = {"code": exc.code, "message": exc.message}
            if exc.details:
                error["details"] = exc.details
            return {"status": "error", "errors": [error]}

    # Group handling logic
    final_group_id = None

    if new_group_name:
        # Create a new group
        try:
            group_code = numbering_service.reserve_group(project, module or "none")
            final_group_id = f"{project}.{module or 'none'}.{group_code}"
            db.insert_group(
                final_group_id, project, module or "none", new_group_name, priority,
                stored_work_base_ref,
            )
        except Exception as e:
            return {"status": "error", "errors": [str(e)]}
    elif group_id:
        # Validate the existing group
        existing_group = db.get_group(group_id)
        if not existing_group:
            errors.append(f"Group does not exist: {group_id}")
        elif existing_group.get("project_id") != project:
            errors.append(f"The group does not belong to this project: {group_id}")
        else:
            final_group_id = group_id
            # Use the existing group's module as the source of truth.
            # It takes precedence over the client-provided module.
            group_module = (existing_group.get("module") or "").strip()
            if group_module:
                module = group_module
            if requested_work_base_ref:
                try:
                    from flowgate.delivery.gate.merge import review as git_service
                    git_service.change_group_work_base_ref(
                        group_id, requested_work_base_ref, project_id=project
                    )
                except GitServiceError as exc:
                    error = {"code": exc.code, "message": exc.message}
                    if exc.details:
                        error["details"] = exc.details
                    errors.append(error)

        if errors:
            return {"status": "error", "errors": errors}
    else:
        # Group unspecified: automatically create a new group
        try:
            group_code = numbering_service.reserve_group(project, module or "none")
            final_group_id = f"{project}.{module or 'none'}.{group_code}"
            db.insert_group(
                final_group_id, project, module or "none", title, priority,
                stored_work_base_ref,
            )
        except Exception as e:
            return {"status": "error", "errors": [str(e)]}

    # A group owns exactly one workflow root, either R or B.
    existing_docs = db.get_documents_by_group_id(final_group_id)
    for _d in existing_docs:
        existing_type = str(_d.get("type_code") or _d.get("type") or "").strip().upper()
        if existing_type in WORKFLOW_ROOT_TYPES:
            code = (
                "group_r_already_exists"
                if doc_type == "R" and existing_type == "R"
                else "group_root_already_exists"
            )
            return {
                "status": "error",
                "errors": [{
                    "code": code,
                    "message": f"A workflow root ({existing_type}) already exists in this group.",
                }],
            }

    doc_code = numbering_service.reserve_document(
        final_group_id, doc_type, module=module or "none"
    )
    doc_number = doc_code
    auto_slug = _slugify(title)
    filename_slug = slug_value or auto_slug
    filename = f"{doc_code}_{filename_slug}.md"

    if doc_type == "B" and template != "none" and not (body or "").strip():
        body = _build_bug_template_body(locale)

    # Frontmatter is human-readable metadata, so use the short form.
    short_group_id = storage_paths.group_dir_name(final_group_id)
    project_label = storage_paths.project_dir_name(project)
    header_lines = [
        "---",
        f"group_id: {short_group_id}",
        f"type: {doc_type}",
        f"doc_number: {doc_number}",
        f"project: {project_label}",
        f"module: {module}",
        f"title: {title}",
        f"priority: {priority}",
        "target_id:",
        "next:",
        "---",
        "",
        body or "",
    ]
    content = "\n".join(header_lines)

    # Write the file to OutBox (AI worker communication channel — planned to switch
    # to an API in M016)
    outbox = db.outbox_dir(project)
    os.makedirs(outbox, exist_ok=True)
    filepath = os.path.join(outbox, filename)
    with document_write_ports.write_paths([filepath]), open(filepath, "w", encoding="utf-8") as f:
        f.write(content)

    # Write the body file into the storage documents tree
    # (the actual document base users see in Explorer)
    storage_filepath = storage_paths.document_path(
        project_id=project,
        group_code=final_group_id,
        doc_code=doc_number,
        filename=f"{filename_slug}.md",
        module=module or "none",
    )
    try:
        storage_filepath.parent.mkdir(parents=True, exist_ok=True)
        document_write_ports.write_gate("paths", [storage_filepath], lambda: storage_filepath.write_text(content, encoding="utf-8"))
    except Exception:
        if os.path.exists(filepath):
            document_write_ports.write_gate("paths", [filepath], lambda: os.remove(filepath))
        raise

    # Register in the DB
    doc_id = f"{final_group_id}.{doc_code}"
    try:
        db.insert_document(
            doc_id=doc_id,
            doc_type=doc_type,
            project=project,
            module=module,
            title=title,
            group_id=final_group_id,
            priority=priority,
            status="draft",
            direction="outbox",
            file_path=str(storage_filepath),
        )
    except Exception:
        if os.path.exists(filepath):
            document_write_ports.write_gate("paths", [filepath], lambda: os.remove(filepath))
        if storage_filepath.exists():
            document_write_ports.write_gate("paths", [storage_filepath], lambda: storage_filepath.unlink())
        raise
    db.insert_event(doc_id, "created", memo_file=filename)

    # from its registration on, the bug / requirement is the Flow's start card (a real draft card
    # holding this root, not a document node drawn like one). Never fails the registration.
    from flowgate.flow.graph.engine import root_start
    root_start.ensure_in_guard(final_group_id, None, locale)

    # groups-table registration was already handled above (for new groups)

    return {
        "status": "success",
        "doc_id": doc_id,
        "doc_number": doc_number,
        "group_id": final_group_id,
        "created_file": os.path.abspath(filepath),
        "message": TYPE_ACTION_MESSAGES[doc_type],
    }


def create_requirement(
    project: str, module: str, title: str,
    slug: str, priority: str, body: str,
    owner: str = "admin",
    group_id: str = "",
    new_group_name: str = "",
    doc_type: str = "R",
    template: str = "default",
    locale: str = "en",
    work_base_ref: str = "",
) -> dict:
    """Backward-compatible entry point for workflow-root creation."""
    return create_workflow_root(
        project=project,
        module=module,
        title=title,
        slug=slug,
        priority=priority,
        body=body,
        owner=owner,
        group_id=group_id,
        new_group_name=new_group_name,
        doc_type=doc_type,
        template=template,
        locale=locale,
        work_base_ref=work_base_ref,
    )
