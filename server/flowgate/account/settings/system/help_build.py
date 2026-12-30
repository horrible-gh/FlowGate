"""Builds the help site (``manual/dist``) when the server starts.

The setup scripts and the service unit build it too, but an installation that is only updated and restarted runs
neither: its unit may be older than the help site. So the server builds it by itself, in the background. A failed
build leaves the previous site in place; without one, the download answers why (``state``).
"""
from __future__ import annotations

import os
import threading
from pathlib import Path

import LogAssist.log as logger
from flowgate.infra.process import process_runner

MANUAL_DIR = Path(__file__).resolve().parents[5] / "manual"
SWITCH = "FLOWGATE_HELP_BUILD"      # "off" = the server never builds it
TIMEOUT_SECONDS = 600
REASON_CHARS = 300

_running = threading.Event()
_reason = ""


def state() -> dict[str, str]:
    """Why there is no build to give: one is being made, or the reason the last one failed, when known."""
    if _running.is_set():
        return {"code": "help_building"}
    return {"code": "help_not_built", **({"reason": _reason} if _reason else {})}


def _command() -> str:
    if os.name != "nt":
        return "bash build.sh"
    # build.sh in the words of cmd.exe: the packages are installed only when missing or out of date.
    installed, wanted = MANUAL_DIR / "node_modules" / ".package-lock.json", MANUAL_DIR / "package-lock.json"
    current = installed.is_file() and installed.stat().st_mtime >= wanted.stat().st_mtime
    return "npm run build" if current else "npm ci --include=dev && npm run build"


def _reason_in(output: str) -> str:
    """The line of ``output`` that says what went wrong: the first one that names an error, else the last one."""
    lines = [line.strip() for line in output.splitlines() if line.strip()]
    named = [line for line in lines if any(word in line.lower() for word in ("error", "failed", "not found", "denied"))]
    return (named or lines[-1:] or ["no output"])[0][:REASON_CHARS]


def _build() -> None:
    global _reason
    try:
        timed_out, exit_code, output = process_runner.run_command(_command(), MANUAL_DIR, TIMEOUT_SECONDS, None)
        if timed_out:
            _reason = f"no result within {TIMEOUT_SECONDS} seconds"
        else:
            _reason = "" if exit_code == 0 else _reason_in(output)
    except Exception as exc:  # noqa: BLE001 -- the help site never stops the server
        _reason = f"{type(exc).__name__}: {exc}"[:REASON_CHARS]
    finally:
        _running.clear()
    if _reason:
        logger.warning(f"[startup] help site build failed: {_reason}")
    else:
        logger.info("[startup] help site built")


def start() -> threading.Thread | None:
    """Build on a daemon thread. ``None`` without the sources (a container image brings the built site) or when off."""
    if os.environ.get(SWITCH, "").strip().lower() == "off" or not (MANUAL_DIR / "build.sh").is_file():
        return None
    _running.set()
    thread = threading.Thread(target=_build, name="startup-help-build", daemon=True)
    thread.start()
    return thread
