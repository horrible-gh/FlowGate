"""FlowGate — Internal helpers of the process flow service: headers, questions and group notes.

Split out of ``process.py``, which re-exports every name defined here.
"""
from __future__ import annotations
from flowgate.flow.graph.ports import card_document_ports as document_write_ports  # noqa: F401 - re-exported

import re

from flowgate.workspace.document.core import header_lint as linter
from flowgate.workspace.document.workflow.process_constants import GROUP_ACTION_REASON_OPTIONS


# ── Internal helpers ──────────────────────────────────────────────────────────

def _slugify(text: str) -> str:
    """Convert a title into a filename-safe form."""
    text = text.strip().lower()
    text = re.sub(r"[\s-]+", "_", text)
    text = re.sub(r"[^a-z0-9_]", "", text)
    text = re.sub(r"_+", "_", text).strip("_")
    return text[:50] or "untitled"


def _split_header_and_body(content: str) -> tuple[dict | None, str]:
    header, _ = linter.parse_yaml_header(content)
    stripped = content.strip()
    if not stripped.startswith("---"):
        return header, stripped
    end_idx = stripped.find("---", 3)
    if end_idx == -1:
        return header, stripped
    body = stripped[end_idx + 3:].strip()
    return header, body


def _parse_questions(content: str) -> list[str]:
    """Extract questions from '### Q' sections in a Q document body."""
    _, body = _split_header_and_body(content)
    questions: list[str] = []
    current_lines: list[str] = []
    in_q_section = False
    for line in body.split("\n"):
        if line.strip() == "### Q":
            if in_q_section:
                q_text = "\n".join(current_lines).strip()
                if q_text:
                    questions.append(q_text)
            current_lines = []
            in_q_section = True
        elif line.strip() == "### A" and in_q_section:
            q_text = "\n".join(current_lines).strip()
            if q_text:
                questions.append(q_text)
            current_lines = []
            in_q_section = False
        elif in_q_section:
            current_lines.append(line)
    if in_q_section:
        q_text = "\n".join(current_lines).strip()
        if q_text:
            questions.append(q_text)
    return questions


def _normalize_group_reason_option(reason_option: str) -> tuple[str, str]:
    """Normalize the option value for group close/discard reasons."""
    option_map = {
        item["value"]: item["label"]
        for item in GROUP_ACTION_REASON_OPTIONS
    }
    key = (reason_option or "").strip()
    if key in option_map:
        return key, option_map[key]
    return "other", option_map["other"]


def _build_group_action_note(
    *,
    action_label: str,
    at: str,
    reason_value: str,
    reason_label: str,
    reason_detail: str,
    warning: str,
) -> str:
    """Build the note string for a group close/discard event."""
    lines = [
        f"{action_label}: {at}",
        f"Reason option: {reason_label} ({reason_value})",
    ]
    if reason_detail:
        lines.append(f"Detailed reason: {reason_detail}")
    if warning:
        lines.append(f"Note: {warning}")
    return "\n".join(lines)


def _can_close_group(group_id: str, docs: list[dict]) -> tuple[bool, str]:
    """Determine whether the group can be closed."""
    tr_docs = [d for d in docs if d.get("type") == "TR"]
    if not tr_docs:
        return False, "There are no TR documents in the group"

    for tr in tr_docs:
        status = tr.get("status", "")
        if status not in ("accepted", "closed", "rejected"):
            return False, f"There is an incomplete TR: {tr.get('doc_id', '')}"

    return True, ""
