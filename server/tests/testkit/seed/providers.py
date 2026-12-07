"""AI providers, registered through the AI settings service."""
from __future__ import annotations

import itertools

_numbers = itertools.count(1)


def register_provider(*, name: str | None = None, kind: str = "custom",
                      cli_command: str = "testkit-ai --print") -> dict:
    """Register one enabled local CLI provider in the system AI settings and return its view row.

    Every project reaches it through the effective provider chain. The run never starts the command:
    the ``ai_executor`` fixture replaces the CLI and API executors.
    """
    from flowgate.account.settings.ai import service

    current = service.get_system_settings(include_catalog=False)["providers"]
    label = name or f"Testkit AI {next(_numbers)}"
    kept = [{key: row.get(key) for key in ("id", "name", "exec_type", "kind", "enabled", "cli_command",
                                           "api_base_url", "api_model")} for row in current]
    saved = service.save_system_settings(
        kept + [{"name": label, "exec_type": "cli", "kind": kind, "cli_command": cli_command, "enabled": True}],
        None, None)
    return next(row for row in saved["providers"] if row["name"] == label)
