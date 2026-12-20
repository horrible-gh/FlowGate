"""Remote tool constants and the pipeline stop error.

Split out of ``remote_tool`` so the op tables, size caps and ``_OpError`` have one home
that every other ``remote_tool_*`` module can import without reaching back.
"""
from __future__ import annotations

from datetime import timedelta, timezone
from typing import Optional

# The flow-graph ports are imported once, here: the layer rule counts every upward import statement,
# so the sibling remote_tool_* modules take these two names from this module instead of importing them again.
from flowgate.flow.graph.ports import card_document_ports as document_write_ports  # noqa: F401
from flowgate.flow.graph.ports import graph_source_hooks  # noqa: F401

# ── Constants ────────────────────────────────────────────────────────────────

OPS = ("read", "diff", "log", "show", "merge_preview", "write", "grep", "glob", "remove", "patch", "stat", "move", "resolve_base_dirty")
_WORKER_GRANT_PREFIX = "worker_"
# The source-writing step types live in tool_registry.SOURCE_WRITE_STEP_TYPES — the single judgement
# point. This module reaches them through tool_registry.kind_for_token.
# Types whose own document type decides their source scope, ignoring any workflow
# sequence they happen to sit in (see _worker_token_step_type).
_SELF_SCOPED_WORK_TYPES = {"CH"}

# directory names never worth walking for a source
# scan. `server/.venv` alone dominated the measured 40s grep — it is dependency
# code, not project source, and every byte of it was being read and regex-matched.
# Skipped for grep and glob only; read/write/remove address files directly and are
# unaffected, so an explicit path into one of these directories still works.
_SCAN_EXCLUDE_DIRS = frozenset({".venv", "venv", "node_modules", ".git", "__pycache__"})

# operation → required scope. glob shares the grep scope.
# patch/stat deliberately reuse the existing write/read scopes — no new
# scope value, so remote_tool_grant_scope needs no migration and an investigation token that
# only holds read/grep is barred from patch automatically.
OP_SCOPE = {
    "read": "read",
    "diff": "read",
    "log": "read",
    "show": "read",
    "merge_preview": "read",
    "write": "write",
    "grep": "grep",
    "glob": "grep",
    "remove": "remove",
    "patch": "write",
    "move": "write",
    "stat": "read",
    "resolve_base_dirty": "write",
}

# the mutating-op set used to be the literal ("write", "remove") repeated at
# three decision points (mutation source-root gate / explorer SSE / continuation ment). patch
# has to appear at all three, and a single constant is what stops a future op from reaching
# two of them and silently landing in the base checkout (0205). `stat` is NOT here — it reads.
_MUTATING_OPS = frozenset({"write", "remove", "patch", "move", "resolve_base_dirty"})

# ③ path validation: ops whose only path-bearing field is `path`. grep/glob carry a second
# pattern field and keep their own branches. Leaving patch/stat out would skip ③ entirely.
_PATH_VALIDATE_SINGLE_FIELD_OPS = frozenset({"read", "diff", "log", "write", "remove", "patch", "stat"})

# HTTP status → the plan error code.
ERROR_CODE_BY_STATUS = {
    401: "unauthorized",
    403: "forbidden",
    404: "not_found",
    409: "conflict",
    413: "too_large",
    422: "invalid_request",
    503: "unavailable",
}

# HTTP status → op_log result value (DB0007 §7.3·§7.5). 200 → success, 401 not logged.
RESULT_BY_STATUS = {
    403: "denied",
    422: "error",
    404: "not_found",
    409: "conflict",
    413: "too_large",
    503: "unavailable",
}

_MAX_WRITE_BYTES = 100 * 1024 * 1024   # 100 MB — write/patch result guard (413)
_MAX_READ_BYTES = 100 * 1024 * 1024    # 100 MB — read *window* guard
_GREP_FILE_SKIP_BYTES = 1024 * 1024    # 1 MB — skip large files when scanning
_STAT_SAMPLE_BYTES = 64 * 1024         # 64 KB — stat EOL/binary sample
_MAX_DIFF_BYTES = 1024 * 1024          # 1 MiB response cap for merge-base target patches
_MAX_LOG_COUNT = 1000                  # hard cap even when max_count is omitted
_MAX_CONFLICT_FILES = 200              # merge_preview conflict-file cap

_JST = timezone(timedelta(hours=9))


class _OpError(Exception):
    """Signals a fail-fast pipeline stop with an HTTP status (L0006 §7).

    ``details`` / ``message`` are optional (0205 P scenario 5): a write/remove
    rejected for a missing worktree carries a structured cause so the worker can
    cite exactly what is blocking it. Absent → the generic per-status envelope."""

    def __init__(
        self, status: int, *, details: Optional[dict] = None, message: Optional[str] = None
    ):
        super().__init__(f"remote tool op error: {status}")
        self.status = status
        self.details = details
        self.message = message
