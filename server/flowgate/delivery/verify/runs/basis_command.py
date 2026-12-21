"""The execution command of an automated Case: ``run_command`` and the placeholders it may carry."""
from __future__ import annotations

import shlex

from flowgate.delivery.report.self_check import policy as command_policy


# run_command placeholders, replaced when the Case runs: the target path (relative to
# run_cwd), its ``::`` node, and a scratch file a JUnit XML reporter may write. Target and
# node are only filled for a Case saved with ``automation_ref``.
PLACEHOLDER_TARGET = "{target}"
PLACEHOLDER_NODE = "{node}"
PLACEHOLDER_JUNIT = "{junit}"


def run_command(text, cwd) -> dict:
    """The Case's execution command as ``{program, args, cwd}``, checked lexically.

    ``text`` is split like a POSIX argument list (quotes group, nothing is interpreted) and
    never reaches a shell. Program and arguments must pass the TR Self-check command policy:
    one executable name, no shell operator, no inline code, nothing on its deny list
    (shells, git, network, delete, package publish ...; a name unblocked on the System > AI
    run screen is let through). The executable is resolved in the
    run's copy when the Case runs. ``cwd`` is relative to the source root. Refusals are
    ``ValueError(<code>)``.
    """
    try:
        tokens = shlex.split(str(text or ""), posix=True)
    except ValueError as exc:
        raise ValueError("command_unparsable") from exc
    if not tokens:
        raise ValueError("command_missing")
    program, args = tokens[0], tokens[1:]
    try:
        name = command_policy.canonical_name(program)
        if name in command_policy.denied_now() or name.startswith("git-"):
            raise command_policy.PolicyError("selfcheck_program_denied")
        command_policy.validate_args(program, args)
    except command_policy.PolicyError as exc:
        raise ValueError(exc.code) from exc
    folder = str(cwd or "").strip() or "."
    if (folder.startswith("/") or "\\" in folder or ":" in folder
            or any(part in ("", "..") or any(ord(c) < 32 or ord(c) == 127 for c in part)
                   for part in folder.split("/"))):
        raise ValueError("command_invalid_cwd")
    return {"program": program, "args": args, "cwd": folder}
