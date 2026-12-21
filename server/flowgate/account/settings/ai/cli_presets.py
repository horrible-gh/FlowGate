"""AI settings: CLI command presets, model names in them and the permission-skip (unattended) flags.

Split out of ``service``; ``service`` re-exports every name defined here.
"""
from __future__ import annotations

import re
from typing import Optional

from flowgate.account.settings.ai.limits import API_MODEL_MAX, AiSettingsValidationError

# Per-kind canonical preset: the ONE place that knows what a
# claude/codex/copilot command line looks like. The per-OS example catalog below, the
# settings screen's suggestion, and the model-name-driven "magic tool" command a client can
# ask for are all derived from this dict — never a second hand-written copy.
#
# `safe_template`/`skip_template` are the two ends of "preset + permission state → safe /
# unattended command"; the model name is the only blank left to fill in.
# `custom` is deliberately absent — it is the escape hatch for an arbitrary command, so
# there is no canonical shape to hand out.
#
# Codex's skip_template is not "the safe template with one flag flipped": an unattended run
# has nobody to answer an approval prompt, so the sandbox itself has to widen from
# `workspace-write` to `danger-full-access`, and the workspace-write-only `-c
# sandbox_workspace_write.network_access=true` config token is dropped because it does not
# apply to that sandbox. That is more than the generic marker toggle
# (_PERMISSION_SKIP_RULES / set_permission_skip below) is meant to do to an arbitrary
# hand-typed command, so it is modeled here instead of being forced through that helper
# ("Codex").
_CLI_PRESETS: dict[str, dict[str, str]] = {
    "claude": {
        "default_model": "claude-opus-4-8",
        "safe_template": "claude --model {model} -p -",
        "skip_template": "claude --model {model} --dangerously-skip-permissions -p -",
    },
    "codex": {
        "default_model": "gpt-5.6-sol",
        "safe_template": (
            "codex --model {model} --ask-for-approval on-request --sandbox workspace-write "
            "exec --skip-git-repo-check "
            "-c sandbox_workspace_write.network_access=true --json -"
        ),
        "skip_template": (
            "codex --model {model} --ask-for-approval never --sandbox danger-full-access "
            "exec --skip-git-repo-check --json -"
        ),
    },
    "copilot": {
        # --no-ask-user is FlowGate's own non-interactive contract for a CLI it drives over
        # a pipe, not part of the permission-skip toggle — so it belongs in both forms
        # rather than living behind the skip flag ("Copilot"). {model} leads every
        # template: the human rejection said the model name has to be the
        # first thing visible on the line, not buried after the CLI's own flags.
        "default_model": "claude-sonnet-5",
        "safe_template": "copilot --model {model} --no-ask-user --output-format=json",
        "skip_template": (
            "copilot --model {model} --allow-all --no-ask-user --output-format=json"
        ),
    },
}


# A model name stops being free text the moment it lands in a preset: the string built
# below becomes a provider's cli_command, which FlowGate eventually spawns with
# shell=True — and the preset command builder UI fills the name in from a text box.
# Quoting is not a usable defence here, because one catalog serves both POSIX
# shells and cmd.exe and their quoting rules disagree (shlex.quote's single quotes are
# literal characters to cmd.exe). So the identifier itself is constrained instead: an
# allowlist of what real model ids are actually made of, and anything carrying whitespace
# or a shell operator (`;` `&` `|` `$` backtick `>` `<` quotes parens ...) is refused
# rather than escaped.
MODEL_NAME_MAX = API_MODEL_MAX
_MODEL_NAME_RE = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._:/@-]*\Z")


def is_valid_model_name(model_name: Optional[str]) -> bool:
    """True when *model_name* is safe to interpolate into a preset command line.

    Deliberately an allowlist, not a blocklist of bad characters: vendor model ids are
    alphanumerics with `.`, `-` and `_`, plus the `/`, `:` and `@` that routed or dated ids
    (`anthropic/claude-sonnet-5`, `...-v2:0`, `gpt-5.6-sol@2026-01`) use. Anything else is
    not a model name, whatever else it might be.
    """
    name = (model_name or "").strip()
    if not name or len(name) > MODEL_NAME_MAX:
        return False
    return bool(_MODEL_NAME_RE.match(name))


# Version/model/effort lists are suggestions, not an allowlist.
_CLI_SELECTION_PATTERN = r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}"
_CLI_SELECTION_RE = re.compile(_CLI_SELECTION_PATTERN)
_CLI_MODEL_CATALOG = {
    "claude": {
        "versions": ("5.5",),
        "models": ("opus", "sonnet", "haiku"),
        "efforts": ("low", "medium", "high", "xhigh", "max"),
        "defaults": {"version": "5.5", "model": "opus", "effort": "high", "executable": "claude"},
    },
    "codex": {
        "versions": ("6.2", "6.1"),
        "models": ("luna", "terra", "sol", "astra"),
        "efforts": ("low", "medium", "high", "xhigh"),
        "defaults": {"version": "6.2", "model": "sol", "effort": "high", "executable": "codex"},
    },
    "gemini": {
        "versions": ("3.8",),
        "models": ("flash", "pro"),
        "efforts": ("low", "medium", "high"),
        "defaults": {"version": "3.8", "model": "flash", "effort": "medium", "executable": "agy"},
    },
}
_CLI_MODEL_TEMPLATES = {
    "claude": (
        "{executable} --model claude-{model}-{version} --effort {effort} "
        "--dangerously-skip-permissions -p -",
        "Claude {model} {version}",
    ),
    "codex": (
        "{executable} --ask-for-approval never --sandbox danger-full-access exec "
        "--skip-git-repo-check --json --model gpt-{version}-{model} "
        "-c model_reasoning_effort={effort} -",
        "Codex GPT-{version} {model}",
    ),
    "gemini": (
        "{executable} --output-format stream-json --dangerously-skip-permissions "
        "--model gemini-{version}-{model}-{effort} --print-timeout {minutes}m",
        "Gemini {version} {model}",
    ),
}
_CLI_EXECUTABLE_PATTERN = r"(?:[A-Za-z]:)?[A-Za-z0-9_./\\][A-Za-z0-9_./\\-]*"
_CLI_EXECUTABLE_RE = re.compile(_CLI_EXECUTABLE_PATTERN)


def get_cli_model_catalog() -> dict:
    return {
        kind: {
            **{key: list(entry[key]) for key in ("versions", "models", "efforts")},
            "defaults": dict(entry["defaults"]),
            "suggestions": {key: list(entry[key]) for key in ("versions", "models", "efforts")},
        }
        for kind, entry in _CLI_MODEL_CATALOG.items()
    }


def _invalid_cli_selection(field: str, reason: str) -> AiSettingsValidationError:
    return AiSettingsValidationError([{"field": field, "reason": reason}])


def compose_cli_preset(
    kind: str, *, version: str | None = None, model: str | None = None,
    effort: str | None = None, executable: str | None = None,
    timeout_seconds: int | None = None,
) -> dict:
    entry = _CLI_MODEL_CATALOG.get(kind)
    if entry is None:
        raise _invalid_cli_selection("kind", "unsupported_kind")
    defaults = entry["defaults"]
    version = defaults["version"] if version is None else version
    model = defaults["model"] if model is None else model
    effort = defaults["effort"] if effort is None else effort
    executable = (executable or "").strip() or defaults["executable"]
    for field, value in (("version", version), ("model", model), ("effort", effort)):
        if not _CLI_SELECTION_RE.fullmatch(value):
            raise _invalid_cli_selection(field, "invalid_format")
    if (len(executable) > MODEL_NAME_MAX or executable.endswith("\\")
            or not _CLI_EXECUTABLE_RE.fullmatch(executable)):
        raise _invalid_cli_selection("executable", "invalid_executable")
    if timeout_seconds is not None and (
        type(timeout_seconds) is not int or not 1 <= timeout_seconds <= 604800
    ):
        raise _invalid_cli_selection("timeout_seconds", "invalid_timeout")
    return {
        "cli_command": build_preset_command(
            kind, None, selection=(version, model, effort, executable),
            timeout_seconds=timeout_seconds,
        ),
        "name": _CLI_MODEL_TEMPLATES[kind][1].format(version=version, model=model.title()),
        "selection": {
            "kind": kind, "version": version, "model": model, "effort": effort,
            "executable": executable,
        },
    }


def _cli_model_pattern(kind: str, *, numeric_version: bool = False) -> re.Pattern:
    pattern = re.escape(_CLI_MODEL_TEMPLATES[kind][0])
    fields = {"executable": _CLI_EXECUTABLE_PATTERN, "minutes": r"[1-9][0-9]{0,4}"}
    fields["effort"] = _CLI_SELECTION_PATTERN
    fields["version"] = _CLI_SELECTION_PATTERN
    fields["model"] = _CLI_SELECTION_PATTERN
    # The first component is non-greedy because '-' also separates components. codex/gemini
    # commands can therefore split one way only (gemini: last '-' part is the effort).
    # Claude's numeric version suffix takes precedence, including legacy 5-5 ids.
    if kind == "claude":
        fields["model"] += "?"
        if numeric_version:
            fields["version"] = r"[0-9]+(?:-[0-9]+)*(?:[._][A-Za-z0-9]+)*"
    else:
        fields["version"] += "?"
    for field, value in fields.items():
        pattern = pattern.replace(re.escape("{" + field + "}"), f"(?P<{field}>{value})")
    return re.compile(pattern)


_CLI_MODEL_PATTERNS = [("claude", _cli_model_pattern("claude", numeric_version=True))]
_CLI_MODEL_PATTERNS += [(kind, _cli_model_pattern(kind)) for kind in _CLI_MODEL_CATALOG]


def parse_cli_preset(cli_command: str, *, kind: str | None = None) -> dict | None:
    for preset_kind, pattern in _CLI_MODEL_PATTERNS:
        if kind is not None and kind != preset_kind:
            continue
        match = pattern.fullmatch(cli_command)
        if match:
            selection = match.groupdict()
            minutes = selection.pop("minutes", None)
            executable = selection["executable"]
            if len(executable) > MODEL_NAME_MAX or executable.endswith("\\"):
                return None
            if preset_kind == "claude":
                selection["version"] = re.sub(r"(?<=\d)-(?=\d)", ".", selection["version"])
            if minutes is not None and int(minutes) > 10080:
                return None
            try:
                result = compose_cli_preset(
                    preset_kind, **selection, timeout_seconds=int(minutes) * 60 if minutes else None,
                )
            except AiSettingsValidationError:
                continue
            if result["cli_command"] == cli_command:
                return result["selection"]
    return None


def build_preset_command(
    kind: Optional[str], model_name: Optional[str], *, skip_permissions: bool = False,
    selection: tuple[str, str, str, str] | None = None,
    timeout_seconds: int | None = None,
) -> Optional[str]:
    """The canonical command for *kind* + *model_name* + permission state — what the
    model_name-driven "magic tool" hands a client instead of it owning any CLI's flags
. None for a kind with no preset (`custom`, or anything unrecognized).

    A blank/whitespace model name falls back to the preset's own default_model rather than
    baking an empty `--model` into the command.

    A model name that is not an identifier raises AiSettingsValidationError (field
    `model_name`, reason `invalid_model_name`) — see is_valid_model_name above. None
    stays reserved for "this kind has no preset", so the two failures never blur into one
    ambiguous return value, and a caller that wants to pre-check without catching can ask
    is_valid_model_name() first.
    """
    if selection is not None:
        version, model, effort, executable = selection
        template = _CLI_MODEL_TEMPLATES[kind][0]
        # The editor can pass its existing execution limit in seconds. AGY accepts whole minutes.
        minutes = 30 if timeout_seconds is None else (timeout_seconds + 59) // 60
        return template.format(
            executable=executable, version=version.replace(".", "-") if kind == "claude" else version,
            model=model, effort=effort, minutes=minutes,
        )
    preset = _CLI_PRESETS.get(kind or "")
    if preset is None:
        return None
    model = (model_name or "").strip() or preset["default_model"]
    if not is_valid_model_name(model):
        # Defined below in the validation section; it carries the same {field, reason}
        # array the settings API already answers 422 with, so the magic-tool route gets
        # the ordinary error shape for free.
        raise AiSettingsValidationError(
            [{"field": "model_name", "reason": "invalid_model_name"}]
        )
    template = preset["skip_template"] if skip_permissions else preset["safe_template"]
    return template.format(model=model)


# Per-kind × host-OS example CLI commands.
# Before this, the only guidance the product offered was the static claude-shaped
# placeholder `claude -p` (client i18n `placeholder_cli_command`), which stayed put even
# after picking Codex/Copilot — so operators pasted the CLIs' Linux-written docs verbatim
# and they broke under cmd.exe. The catalog now carries a starting point per kind, keyed by
# host OS ("nt"/"posix"), so the UI can surface the example that matches THIS host.
#
# These are seeds, not verified truth: the codex/copilot strings are the POSIX-documented
# forms from the requirement, reused for "nt" until an operator confirms a Windows form via the
# provider connection test (test-provider endpoint). "custom" gets no example by design —
# it is the escape hatch for arbitrary commands.
#
# the claude row was the old i18n placeholder promoted verbatim, so it
# carried no model, and the codex row was missing `--skip-git-repo-check`, which
# `codex exec` requires whenever cwd is not a git repo; see CODEX_SKIP_GIT_FLAG below.
#
# that same fix also parked `--dangerously-skip-permissions` (claude) and
# `--ask-for-approval never` (codex) in here, and this dict is what the installer seeds and
# what the settings screen offers — so every provider created the easy way ran with
# permission confirmation switched OFF, a decision nobody consciously made because it was
# spelled as a word inside a free-text command box. These examples now carry the SAFE form.
# The permissive form still exists and is one checkbox (editor) or one flag (seed) away —
# see _PERMISSION_SKIP_RULES / set_permission_skip below — it just has to be asked for.
#
# derived from _CLI_PRESETS' safe_template + default_model instead of a second
# hand-written copy, so fixing a command in the preset reaches this catalog too.
_CLI_COMMAND_EXAMPLES: dict[str, dict[str, str]] = {
    kind: {"posix": build_preset_command(kind, None), "nt": build_preset_command(kind, None)}
    for kind in _CLI_PRESETS
}
_CLI_COMMAND_EXAMPLES["custom"] = {"posix": "", "nt": ""}


# ── Permission confirmation ───────────────────────────────────
#
# Neither CLI is configured through a FlowGate setting here: "ask before you act" is a flag
# inside the free-text cli_command. "Default off" therefore has to mean two concrete things
# — every string this module hands out carries the safe form, and switching the skip back
# on is a deliberate act (the editor checkbox, the seed's --skip-permissions) instead of a
# side effect of accepting a suggestion.
#
#   skip     the canonical permissive token this module writes.
#   safe     what takes its place when the skip is switched off. Empty means "just drop it";
#            codex keeps asking only if some policy is named, so its safe form spells out
#            the CLI's own default rather than leaving the flag out.
#   markers  every spelling that means "permission checks are off" — detection only, so a
#            hand-written or legacy command is still reported for what it is.
#
# Rows already in ai_providers.cli_command are deliberately NOT rewritten: that string is
# operator configuration, and editing it behind their back would be its own surprise (and
# would break the one host that needs the skip). Existing installs keep running exactly as
# before; what changes is where NEW providers start.
_PERMISSION_SKIP_RULES: dict[str, dict] = {
    "gemini": {
        "skip": "--dangerously-skip-permissions",
        "safe": "",
        "markers": ("--dangerously-skip-permissions",),
    },
    "claude": {
        "skip": "--dangerously-skip-permissions",
        "safe": "",
        "markers": ("--dangerously-skip-permissions",),
    },
    "codex": {
        "skip": "--ask-for-approval never",
        "safe": "--ask-for-approval on-request",
        "markers": (
            "--ask-for-approval never",
            "--ask-for-approval=never",
            "--dangerously-bypass-approvals-and-sandbox",
            "--yolo",
        ),
    },
    # copilot joins the same abstraction. Its flag is a plain on/off switch (no
    # codex-style "name the policy that still asks"), so safe is simply "absent".
    "copilot": {
        "skip": "--allow-all",
        "safe": "",
        "markers": ("--allow-all",),
    },
}


def _token_re(token: str) -> "re.Pattern":
    """Match *token* as whole shell words, tolerating any run of whitespace inside it.

    The boundaries are shell boundaries, not \\b: `--yolo` must not match inside
    `--yolo-mode`, and `--ask-for-approval never` must not match `--ask-for-approval
    never-mind`.
    """
    body = r"\s+".join(re.escape(word) for word in token.split())
    return re.compile(r"(?<![^\s])" + body + r"(?![^\s])")


def _drop_token(cmd: str, token: str) -> str:
    """Remove *token* together with the whitespace that separated it from what came before."""
    return re.sub(r"\s*" + _token_re(token).pattern, "", cmd).strip()


_LEADING_MODEL_FLAG_RE = re.compile(r"\A\S+(?:\s+--model\s+\S+)?")


def _insert_after_program(cmd: str, token: str) -> str:
    """Put *token* directly after the executable name — and after a leading `--model`
    pair, if the command already starts with one.

    Both CLIs take these as global options that precede the subcommand (`codex ... exec`),
    and a working command usually ends in a bare `-` meaning "prompt on stdin" — appending
    there would hand the flag to the wrong parsing stage.

    Every 0519 preset now leads with `--model` (the human rejection wanted the
    model name to be the first thing visible on the line), so "right after the program name"
    has to mean "right after that pair too" — otherwise toggling permission-skip on a
    preset-shaped command would silently knock the model name out of the leftmost slot, and
    toggling it back off would not reproduce the original string.
    """
    head = _LEADING_MODEL_FLAG_RE.match(cmd).group(0)
    rest = cmd[len(head):].strip()
    if not rest:
        return f"{head} {token}"
    return f"{head} {token} {rest}"


def permission_skip_rule(kind: Optional[str]) -> Optional[dict]:
    """The rule for *kind*, or None for a kind with no known flag (`custom`, or anything
    unrecognized; copilot joined the abstraction in the earlier implementation).

    None means "this screen has nothing to offer here" — not "this CLI always asks".
    """
    return _PERMISSION_SKIP_RULES.get(kind or "")


def has_permission_skip(kind: Optional[str], cli_command: Optional[str]) -> bool:
    """True when *cli_command* tells this CLI not to ask before it reads, writes or runs."""
    rule = permission_skip_rule(kind)
    cmd = (cli_command or "").strip()
    if rule is None or not cmd:
        return False
    return any(_token_re(marker).search(cmd) for marker in rule["markers"])


def set_permission_skip(
    kind: Optional[str], cli_command: Optional[str], enabled: bool,
) -> str:
    """Return *cli_command* with permission confirmation off (*enabled*) or back on.

    Rewrites in place wherever it can — an `--ask-for-approval never` becomes
    `--ask-for-approval on-request` right where it stands — so toggling twice hands the
    original string back. A kind with no known flag, or an empty command, is returned as is:
    inventing a flag for a CLI we have not verified would be worse than leaving it alone.
    """
    cmd = (cli_command or "").strip()
    rule = permission_skip_rule(kind)
    if rule is None or not cmd:
        return cmd

    if enabled:
        if has_permission_skip(kind, cmd):
            return cmd
        safe = rule["safe"]
        if safe and _token_re(safe).search(cmd):
            return _token_re(safe).sub(lambda _m: rule["skip"], cmd, count=1)
        return _insert_after_program(cmd, rule["skip"])

    if not has_permission_skip(kind, cmd):
        return cmd
    for marker in rule["markers"]:
        cmd = _drop_token(cmd, marker)
    # Dropping codex's flag would leave the policy unnamed, which is not the same promise as
    # "it asks" — so the safe policy is spelled out, but only on a command that really did
    # carry a skip. Switching an already-safe command "off" must be a no-op.
    safe = rule["safe"]
    if safe and safe.split()[0] not in cmd:
        cmd = _insert_after_program(cmd, safe)
    return cmd.strip()


def _unattended_cli_examples() -> dict[str, dict[str, str]]:
    """The examples above with permission confirmation switched off.

    Derived, never a second copy: a fix to a preset reaches both forms, and the editor's
    checkbox and this catalog can never disagree about what "off" looks like.

    derived from the preset's OWN skip form (`skip_template`), not from running
    the generic marker toggle over the safe example. For copilot the two agree exactly and
    for claude they differ only in where the flag lands, but codex's unattended form also
    widens the sandbox to
    `danger-full-access` and drops the workspace-write-only `-c
    sandbox_workspace_write.network_access=true` token — which set_permission_skip() must
    not do to an arbitrary operator-typed command, and therefore cannot produce here
    either. Publishing the toggle's output as the example would have advertised a
    permissive codex command that still claims `--sandbox workspace-write`.
    set_permission_skip() stays exactly as it was for the editor checkbox; only what this
    catalog derives FROM changed.
    """
    examples: dict[str, dict[str, str]] = {}
    for kind, per_os in _CLI_COMMAND_EXAMPLES.items():
        if kind not in _PERMISSION_SKIP_RULES:
            continue
        canonical = build_preset_command(kind, None, skip_permissions=True)
        examples[kind] = {
            # A rule kind with no preset (none today) still gets an answer, from the same
            # generic toggle the editor uses — better a derived example than a hole.
            host_os: canonical if canonical is not None
            else set_permission_skip(kind, command, True)
            for host_os, command in per_os.items()
        }
    return examples


# Fixing the example above only helps providers registered AFTER the fix — rows already in
# `ai_providers.cli_command` keep the broken string, which is exactly the provider that
# produced the regression. So the flag is also injected at spawn time, by both the invoke path
# and the connection probe, through normalize_cli_command.
CODEX_SKIP_GIT_FLAG = "--skip-git-repo-check"


def normalize_cli_command(kind: Optional[str], cli_command: str) -> str:
    """Return *cli_command* with the per-kind flags a run cannot work without.

    `codex exec` refuses to start unless cwd is inside a git
    repository, and reports it as::

        Not inside a trusted directory and --skip-git-repo-check was not specified.

    on stderr with exit 1, in well under a second — which the invoke path then classifies as
    `fast_fail` ("exit immediately") and burns as a provider failure. FlowGate has
    three ways to end up outside a repo: the scratch-dir fallback when the source mirror is
    missing (ai_invoke_service._cli_execute), a project whose mirror exists but is not a git
    checkout, and the probe's tempfile.mkdtemp() cwd — the last of which made the 0281
    connection test report `command_failed` for every codex provider, however correct.

    The flag only suppresses a precondition check, so appending it is harmless when cwd IS a
    repo. It is appended at the end rather than spliced after `exec`: verified equivalent on
    codex, and appending needs no parsing of an operator-authored string.
    Callers that already carry the flag are left untouched.
    """
    cmd = (cli_command or "").strip()
    if not cmd:
        return cmd
    if kind == "gemini":
        for flag in ("--input-format", "--output-format"):
            if not re.search(rf"(?:^|\s){flag}(?:[=\s]|$)", cmd):
                cmd += f" {flag} stream-json"
        return cmd
    if kind != "codex":
        return cmd
    if CODEX_SKIP_GIT_FLAG in cmd:
        return cmd
    return f"{cmd} {CODEX_SKIP_GIT_FLAG}"
