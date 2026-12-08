"""Canonical form, serialization, paths and atomic writing of a work plan body."""
from __future__ import annotations

import json
import os
import tempfile
from typing import Any

from flowgate.flow.graph.ports import card_document_ports as document_write_ports
from flowgate.flow.workplan.plan import card_stages
from flowgate.flow.workplan.plan.plan_constants import (
    BINDING_ADVISORY, DOCUMENT_FILENAME, PRE_INSTRUCTION_ATTACHMENT_FIELD_ORDER, STEP_FIELD_ORDER,
    WP_VERSION_SUPPORTED,
)


# ── Canonical form (decisions 3 and 4) ────────────────────────────

def _canonical_step_value(step: dict, field: str) -> Any:
    value = step.get(field)
    if field == "pre_instruction_text" and value == "":
        return None
    if field == "pre_instruction_attachment" and isinstance(value, dict):
        return {
            name: value.get(name)
            for name in PRE_INSTRUCTION_ATTACHMENT_FIELD_ORDER
        }
    return value


def canonicalize(body: dict) -> dict:
    """Fixed key order, `x_` extras preserved at the end of their own object."""
    out: dict[str, Any] = {}
    out["wp_version"] = WP_VERSION_SUPPORTED
    if body.get("card_stage_model") == card_stages.MODEL:
        out["card_stage_model"] = card_stages.MODEL
    out["binding"] = BINDING_ADVISORY
    out["counted_types"] = list(body.get("counted_types") or [])
    quantities = body.get("quantities") or {}
    out["quantities"] = {
        code: {
            "unit": quantities[code].get("unit"),
            "count": quantities[code].get("count"),
            **{k: v for k, v in quantities[code].items() if str(k).startswith("x_")},
        }
        for code in out["counted_types"]
        if code in quantities
    }
    out["provider_candidates"] = [
        {
            "provider_id": entry.get("provider_id"),
            "display_name": entry.get("display_name"),
            "group_label": entry.get("group_label"),
            **{k: v for k, v in entry.items() if str(k).startswith("x_")},
        }
        for entry in (body.get("provider_candidates") or [])
    ]
    defaults = body.get("defaults") or {}
    out["defaults"] = {
        "provider_id": defaults.get("provider_id"),
        "note": defaults.get("note", ""),
        **{k: v for k, v in defaults.items() if str(k).startswith("x_")},
    }
    out["steps"] = [
        {
            **{
                field: _canonical_step_value(step, field)
                for field in STEP_FIELD_ORDER
                if field != "instruction_mode" or field in step
            },
            **{k: v for k, v in step.items() if str(k).startswith("x_")},
        }
        for step in (body.get("steps") or [])
    ]
    for name, value in body.items():
        if str(name).startswith("x_"):
            out[name] = value
    return out


def dumps(body: dict) -> str:
    """UTF-8 JSON, 2-space indent, fixed key order, one trailing newline."""
    return json.dumps(body, ensure_ascii=False, indent=2, sort_keys=False) + "\n"


# ── Where a plan's canonical file lives ──────────────────────────────────────

def canonical_path_for_doc(doc: dict):
    """Where this document's canonical file SHOULD be, not where the document record points."""
    from flowgate.infra.storage import paths as storage_paths

    group_id = doc.get("group_id") or ""
    doc_id = doc.get("doc_id") or ""
    doc_code = doc_id[len(group_id) + 1:] if doc_id.startswith(group_id + ".") else doc_id
    return storage_paths.document_path(
        project_id=doc.get("project_id"),
        group_code=group_id,
        doc_code=doc_code,
        filename=DOCUMENT_FILENAME,
        module=doc.get("module") or "none",
        branch=(doc.get("branch") or "main") or "main",
    )


def plan_path_for_doc(doc: dict):
    """Path of the canonical JSON file one work-plan document reads and writes.

    if the place that reads a plan (the document route) and the place that
    records applications (the sequence save) each computed the path, they would eventually point at different files. It is computed here only.
    """
    from flowgate.infra.storage import paths as storage_paths

    stored = (doc.get("file_path") or "").strip()
    branch = (doc.get("branch") or "main").strip() or "main"
    if stored:
        resolved = storage_paths.resolve_storage_path(stored, doc.get("project_id"), branch=branch)
        if resolved is not None:
            return resolved
        # The file may not exist yet (a reverted tree). Instead of answering "this is not a work
        # plan", it falls back to where the canonical file should be.
        loose = storage_paths.resolve_storage_dir(stored, doc.get("project_id"))
        if loose is not None:
            return loose
    return canonical_path_for_doc(doc)


def body_stores_card_ids(parsed: Any) -> bool:
    """Whether a body *as stored* (not as read) carries card ids.

    load_body() fills ``card_id = key`` for a legacy body, so after reading the two are
    indistinguishable. O0's continuity check needs the difference: it is the boundary between
    revisions whose keys are only legacy ids and revisions whose ids the server assigned.
    """
    if not isinstance(parsed, dict) or not isinstance(parsed.get("steps"), list):
        return False
    return any(
        isinstance(step, dict) and step.get("card_id") is not None
        for step in parsed["steps"]
    )


def write_body_atomically(path, body: dict) -> None:
    """Write through a temp file in the same directory, then replace.

    A half-written canonical file would make the document unopenable, and the
    review pipeline reads this very file to decide whether the document has a body.
    """
    with document_write_ports.write_paths([path]):
        path.parent.mkdir(parents=True, exist_ok=True)
        handle, tmp_name = tempfile.mkstemp(
            dir=str(path.parent), prefix=path.name + ".", suffix=".tmp"
        )
        try:
            with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(dumps(body))
            os.replace(tmp_name, str(path))
        except BaseException:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise
