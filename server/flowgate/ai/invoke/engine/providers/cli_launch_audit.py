"""The launch-decision audit event of a provider CLI spawn.

Moved out of ``cli`` unchanged; ``cli`` re-exports every name, so ``cli.<name>`` and
``from flowgate.ai.invoke.engine.providers.cli import <name>`` keep working.
"""

from __future__ import annotations

import json
import os

from flowgate.ai.invoke.engine.runtime import _RUN_ID_RE, _svc, logger


_CLI_LAUNCH_AUDIT_SCHEMA = "flowgate.external-cli-launch.v1"


def _shell_kind() -> str:
    return "windows_cmd" if os.name == "nt" else "posix_sh"


def _stable_provider_kind(provider: dict) -> str:
    kind = str(provider.get("kind") or "").lower()
    return kind if kind in {"codex", "claude"} else "other"


def _audit_cli_launch(decision: dict) -> None:
    """Emit exactly one secret-free, line-safe launch decision event."""
    allowed = {
        "schema", "event", "decision", "reason", "run_id", "provider_kind",
        "cwd_source", "spawn_cwd", "agent_cwd", "cwd_transition",
        "shell_kind", "is_unc",
    }
    event = {key: decision.get(key) for key in allowed}
    event["schema"] = _CLI_LAUNCH_AUDIT_SCHEMA
    event["event"] = "external_cli_launch_decision"
    try:
        logger.info("ai-invoke cli spawn decision %s", json.dumps(event, ensure_ascii=True))
    except Exception:
        pass  # logging must never affect the launch outcome


def _blocked_cli_launch(run: dict, provider: dict, reason: str) -> dict:
    return {
        "decision": "blocked", "reason": reason,
        "run_id": run.get("run_id") if _RUN_ID_RE.fullmatch(str(run.get("run_id") or "")) else "<invalid>",
        "provider_kind": _stable_provider_kind(provider),
        "cwd_source": None, "spawn_cwd": None, "agent_cwd": None,
        "cwd_transition": None, "shell_kind": _svc()._shell_kind(),
        "is_unc": None,
    }
