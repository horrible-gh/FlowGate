"""Names an admin may not register as a FlowGate environment variable.

BUILTIN_NAMES are filled in by the server at run time (job id, scratch dir, __now__), so a
stored row could never take effect. The reserved set also blocks names that would shadow
the server's own configuration or the PATH that FlowGate builds itself.
"""
from __future__ import annotations

BUILTIN_NAMES: tuple[str, ...] = ("AGENT_JOB_ID", "FLOWGATE_SCRATCH", "__now__")

_RESERVED_PREFIXES: tuple[str, ...] = ("FLOWGATE_", "DB_", "__")
_RESERVED_NAMES: frozenset[str] = frozenset(
    {"SECRET_KEY", "PATH", "PATHEXT"} | {name.upper() for name in BUILTIN_NAMES}
)


def is_reserved_env_name(name: str) -> bool:
    """True when ``name`` (case-insensitive) is a builtin or otherwise blocked name."""
    upper = (name or "").strip().upper()
    if not upper:
        return False
    return upper in _RESERVED_NAMES or upper.startswith(_RESERVED_PREFIXES)
