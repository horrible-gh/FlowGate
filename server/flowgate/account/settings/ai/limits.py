"""AI settings: the size limits, the enum values and the two error types.

Split out of ``service``; ``service`` re-exports every name defined here.
"""
from __future__ import annotations


# ── Parameters ────────────────────────────────────────────────────
NAME_MAX = 100
# Raised 500 -> 4000: real commands (a `claude` one-liner carrying sandbox
# settings) run past 500. The DB column is TEXT, so this cap is policy only — it exists to
# keep the value renderable in the UI/logs, not because storage or the shell needs it.
CLI_COMMAND_MAX = 4000
API_BASE_URL_MAX = 500
API_MODEL_MAX = 200
API_KEY_MAX = 1000
# Owned AI per scope (the system list, or one user's own list). Raised 20 -> 300 (the earlier change
# ); client_gui features/ai/limits.ts mirrors it so the screen blocks the 301st entry too.
PROVIDERS_MAX = 300
# Per-document-type provider assignment (implementation). A project's
# workflow has a handful of worker doc types (NR/TR/TSR/TS, ...); cap generously so the map
# stays renderable without constraining any real sequence.
DOCTYPE_ASSIGN_MAX = 50
DOCTYPE_CODE_MAX = 40
HINT_LEN = 4
ID_PREFIX = "aip_"
ID_SUFFIX_LEN = 6
ID_RETRY_MAX = 5
EXEC_TYPES = ("cli", "api")
KINDS_CLI = ("claude", "copilot", "codex", "gemini", "custom")
KINDS_API = ("claude", "openai", "custom")
MODES = ("inherit", "disabled", "custom")
MODE_DEFAULT = "inherit"


class AiSettingsValidationError(Exception):
    """Carries the 422 error array (code: validation_failed)."""

    def __init__(self, errors: list[dict]):
        super().__init__("validation_failed")
        self.errors = errors


class AiSettingsConflict(Exception):
    """A request the ownership model no longer allows (409 with a stable code)."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code
