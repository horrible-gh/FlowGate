"""Header field constants and the group id parser shared by the header lint and the header normalizer.

Split out of ``header_lint``, which re-exports every name here.
"""
from __future__ import annotations

import re

VALID_TYPES = {
    "R", "B", "Q", "A", "AR", "DS",
    "D", "DB", "P", "L", "DC",
    "N", "NR", "T", "TR", "T2", "TR2",
    "TV", "TVR",
    "V", "VR",
    "M", "AC", "RJ",
    "CH",  # : conversation (chat) — auto-approve like M, non-gate
    "WP",  # work plan — advisory general-series document
}
REQUIRED_FIELDS = {"type", "project", "title"}
CONFIRM_REQUIRED = {"type", "target", "action"}
# NR/TR types require a referenced document ID
NR_TR_TYPES = {"NR", "TR"}
VALID_PRIORITIES = {"low", "medium", "high"}
VALID_TV_TYPES = {"internal", "external", "integration"}
VALID_PASS_CRITERIA = {"all", "partial"}
VALID_TVR_SUMMARY_STATUS = {"Pass", "Fail", "Closed", "Reject"}
VALID_BOOL_LITERALS = {"true", "false"}
TV_REQUIRED_FIELDS = {"tv_type"}
TVR_REQUIRED_FIELDS = {"summary_status"}
TV_TARGET_PREFIX = "T"
TVR_TARGET_PREFIX = "TV"
LIST_BLOCK_KEYS = {"approved_files", "refs"}
DICT_BLOCK_KEYS = {"clear_scope"}

TITLE_MAX_LEN = 100
INBOX_TARGET_TYPES = {"Q", "AR", "DS", "D", "DB", "P", "L", "DC", "N", "NR", "T", "TR", "T2", "TR2", "TV", "TVR", "V", "VR"}
NEXT_REQUIRED_TYPES = {"AR", "DS"}
NEXT_VALID_VALUES = {"D", "P", "L", "N", "T", "T2"}
GROUP_REQUIRED_EXEMPT = {"R"}
GROUP_SEQ_DIGITS = 4
TARGET_ID_DOC_ID_PATTERN = re.compile(r"^[A-Za-z0-9_]+-[A-Za-z0-9_]*-[A-Z]{1,2}[0-9]{3}$")
TARGET_ID_PREFIX_PATTERN = re.compile(
    r"^[A-Za-z0-9_]+-[A-Za-z0-9_]*-(?P<doc_type>[A-Z]{1,3})[0-9]{3}$"
)


def parse_group_id(group_id: str) -> dict | None:
    """Split group_id into project, module, and seq.

    group_id format: {project}.{module}.{seq:04d}
    (dot separator, seq is a 4-digit number).
    """
    if not group_id:
        return None

    parts = group_id.split(".")
    if len(parts) != 3:
        return None

    project, module, seq_str = parts

    if not seq_str.isdigit() or len(seq_str) != GROUP_SEQ_DIGITS:
        return None

    return {
        "project": project,
        "module": module,
        "seq": int(seq_str),
    }
