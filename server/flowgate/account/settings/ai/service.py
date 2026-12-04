"""AI settings service.

Owns the ordered AI-provider list ("routing chain": array order = fallback order) in two
scopes — global and per-project tri-state (inherit / disabled / custom) — plus the
effective-settings resolution the follow-up execution module (0116 line) will consume.
Actual invocation (fallback firing, invoke) is a later group; this module only registers,
stores and interprets settings.

Secret handling: api_key is write-only. Requests may carry it
(absent/null = keep, "" = delete, value = replace); serialized responses only ever carry
api_key_set + api_key_hint. The raw value is reachable solely via get_provider_secret(),
which must never be called from an HTTP serialization path.

This layer works in PLAINTEXT throughout: at-rest encryption is the db
layer's job, which encrypts on write and decrypts on read, so the keep/replace/delete
merge and the last-4 hint keep operating on the real value.

Ownership: AI is owned by the system (administrator)
or by one user. A project owns no connection rows and, since the discussion , keeps no AI policy
either: every enabled system AI is usable everywhere, so the effective chain is the same for
every project. A user's own AI is visible and editable only through that user's routes and never
enters the effective chain here: it runs on its owner's Agent, which the execution layer adds later.
"""
from __future__ import annotations

import re
import secrets
from flowgate.ai.providers.lifecycle import synchronized
from typing import Optional
from urllib.parse import urlsplit

from flowgate.ai.providers.repository import ai_provider_doctype_map as _doctype_db
from flowgate.ai.providers.repository import ai_providers as _ai_db
from flowgate.workspace.project.repository import projects as _projects_db
from flowgate.ai.providers.repository import user_ai_defaults as _user_default_db
from flowgate.delivery.verify.runs import command as _tcs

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
PROJECT_ACCESS = _ai_db.PROJECT_ACCESS
EXEC_LOCATIONS = _ai_db.EXEC_LOCATIONS

_ID_ALPHABET = "0123456789abcdefghijklmnopqrstuvwxyz"

_DEFAULT_BASE_URLS = {
    "claude": "https://api.anthropic.com",
    "openai": "https://api.openai.com/v1",
}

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
# shell=True — and the follow-up magic-tool UI fills the name in from a text box (the earlier implementation
# §4). Quoting it is not a usable defence here, because one catalog serves both POSIX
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


# Version/model lists are suggestions, not an allowlist. Efforts remain CLI enums.
_CLI_SELECTION_PATTERN = r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}"
_CLI_SELECTION_RE = re.compile(_CLI_SELECTION_PATTERN)
_CLI_MODEL_CATALOG = {
    "claude": {
        "versions": ("5.5",),
        "models": ("opus", "sonnet", "haiku"),
        "efforts": ("low", "medium", "high", "xhigh"),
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
            "suggestions": {key: list(entry[key]) for key in ("versions", "models")},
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
    for field, value in (("version", version), ("model", model)):
        if not _CLI_SELECTION_RE.fullmatch(value):
            raise _invalid_cli_selection(field, "invalid_format")
    if effort not in entry["efforts"]:
        raise _invalid_cli_selection("effort", "unsupported_value")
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
    entry = _CLI_MODEL_CATALOG[kind]
    pattern = re.escape(_CLI_MODEL_TEMPLATES[kind][0])
    fields = {"executable": _CLI_EXECUTABLE_PATTERN, "minutes": r"[1-9][0-9]{0,4}"}
    fields["effort"] = "|".join(map(re.escape, entry["efforts"]))
    fields["version"] = _CLI_SELECTION_PATTERN
    fields["model"] = _CLI_SELECTION_PATTERN
    # The first component is non-greedy because '-' also separates components.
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

    Every 0519 preset now leads with `--model` (the earlier implementation: the human rejection wanted the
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


class AiSettingsValidationError(Exception):
    """Carries the P0003 422 error array (code: validation_failed)."""

    def __init__(self, errors: list[dict]):
        super().__init__("validation_failed")
        self.errors = errors


class AiSettingsConflict(Exception):
    """A request the ownership model no longer allows (409 with a stable code)."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def get_catalog() -> dict:
    """Enum lists the editor renders from, plus host-OS context and per-kind
    example CLI commands so the UI can offer an OS-appropriate starting point instead of the
    static `claude -p` placeholder. `host_os`/`host_shell` describe the machine that will
    actually run cli_command via shell=True — the same values the connection test injects as
    FLOWGATE_OS / FLOWGATE_SHELL.

    `cli_permission_skip` is how the editor renders the permission-skip
    opt-in without owning a second copy of the flags: `default_enabled` is the answer to
    "what does a new provider start as" (false), `rules` drives detect/apply on the command
    string, and `examples` is `cli_examples` with the skip already applied.

    `cli_presets` is what a model_name-driven "magic tool" needs to build a
    canonical command without knowing any CLI's flags itself: default_model to prefill, and
    whether this kind has a permission-skip form at all. `custom` never appears here — it is
    the escape hatch for an arbitrary command, so it has no canonical shape to advertise.
    """
    return {
        "exec_types": list(EXEC_TYPES),
        "kinds": {"cli": list(KINDS_CLI), "api": list(KINDS_API)},
        "host_os": _tcs.current_os(),
        "host_shell": _tcs.current_shell(),
        "cli_examples": {k: dict(v) for k, v in _CLI_COMMAND_EXAMPLES.items()},
        "cli_presets": {
            kind: {
                "default_model": preset["default_model"],
                "supports_permission_skip": kind in _PERMISSION_SKIP_RULES,
            }
            for kind, preset in _CLI_PRESETS.items()
        },
        "cli_permission_skip": {
            "default_enabled": False,
            "rules": {
                kind: {
                    "skip": rule["skip"],
                    "safe": rule["safe"],
                    "markers": list(rule["markers"]),
                }
                for kind, rule in _PERMISSION_SKIP_RULES.items()
            },
            "examples": _unattended_cli_examples(),
        },
    }


# ── Validation ──────────────────────────────────────────────────

def is_valid_api_base_url(value: Optional[str]) -> bool:
    """`http(s)://host[...]` with no whitespace, user info, query or fragment: the transport
    appends `/v1/messages` or `/chat/completions` to it, so anything else can never work."""
    text = (value or "").strip()
    if not text or any(ch.isspace() for ch in text):
        return False
    try:
        parts = urlsplit(text)
        parts.port  # noqa: B018 - raises ValueError on a malformed port
    except ValueError:
        return False
    return (parts.scheme in ("http", "https") and bool(parts.hostname)
            and "@" not in parts.netloc and not parts.query and not parts.fragment)


def validate_settings(
    providers: Optional[list[dict]],
    default_provider_id: Optional[str],
    default_provider_index: Optional[int],
    mode: Optional[str],
) -> list[dict]:
    """Collect ALL errors (no early stop on the first one)."""
    errors: list[dict] = []

    if mode is not None and mode not in MODES:
        errors.append({"field": "mode", "reason": "unknown_mode"})

    # inherit/disabled do not validate providers (null allowed).
    if mode in ("inherit", "disabled"):
        return errors

    if providers is None:
        errors.append({"field": "providers", "reason": "required"})
        return errors

    if len(providers) > PROVIDERS_MAX:
        errors.append({"field": "providers", "reason": "too_many"})

    names_seen: set[str] = set()
    for index, p in enumerate(providers):
        name = (p.get("name") or "").strip()
        if name == "":
            errors.append({"index": index, "field": "name", "reason": "required"})
        elif len(name) > NAME_MAX:
            errors.append({"index": index, "field": "name", "reason": "too_long"})
        elif name.lower() in names_seen:
            errors.append({"index": index, "field": "name", "reason": "duplicate_name"})
        else:
            names_seen.add(name.lower())

        access = p.get("project_access")
        if access is not None and access not in PROJECT_ACCESS:
            errors.append({"index": index, "field": "project_access", "reason": "unknown_project_access"})

        location = p.get("exec_location")
        if location is not None and location not in EXEC_LOCATIONS:
            errors.append({"index": index, "field": "exec_location", "reason": "unknown_exec_location"})

        exec_type = p.get("exec_type")
        if exec_type not in EXEC_TYPES:
            errors.append({"index": index, "field": "exec_type", "reason": "unknown_exec_type"})
        elif exec_type == "cli":
            if p.get("kind") not in KINDS_CLI:
                errors.append({"index": index, "field": "kind", "reason": "unknown_kind"})
            cli_command = p.get("cli_command") or ""
            if cli_command.strip() == "":
                errors.append({"index": index, "field": "cli_command", "reason": "required_for_cli"})
            elif len(cli_command) > CLI_COMMAND_MAX:
                errors.append({"index": index, "field": "cli_command", "reason": "too_long"})
        else:  # exec_type == "api"
            if p.get("kind") not in KINDS_API:
                errors.append({"index": index, "field": "kind", "reason": "unknown_kind"})
            api_model = p.get("api_model") or ""
            if api_model.strip() == "":
                errors.append({"index": index, "field": "api_model", "reason": "required_for_api"})
            elif len(api_model) > API_MODEL_MAX:
                errors.append({"index": index, "field": "api_model", "reason": "too_long"})
            api_base_url = p.get("api_base_url")
            if api_base_url is not None and len(api_base_url) > API_BASE_URL_MAX:
                errors.append({"index": index, "field": "api_base_url", "reason": "too_long"})
            elif (api_base_url or "").strip() and not is_valid_api_base_url(api_base_url):
                errors.append({"index": index, "field": "api_base_url", "reason": "invalid_url"})
            api_key = p.get("api_key")
            if api_key is not None and len(api_key) > API_KEY_MAX:
                errors.append({"index": index, "field": "api_key", "reason": "too_long"})
            # Blank api_base_url falls back to the per-kind default URL — not an error.

    # Default selection: id wins over index; both null = auto-pick at save (L §4.1).
    if default_provider_id is not None:
        payload_ids = [p.get("id") for p in providers if p.get("id") is not None]
        if default_provider_id not in payload_ids:
            errors.append({"field": "default_provider_id", "reason": "bad_default"})
    elif default_provider_index is not None:
        if default_provider_index < 0 or default_provider_index >= len(providers):
            errors.append({"field": "default_provider_index", "reason": "bad_default"})

    return errors


# ── Internal helpers ─────────────────────────────────────────────────────────

def _issue_id(taken_ids: set[str]) -> str:
    for _ in range(ID_RETRY_MAX):
        candidate = ID_PREFIX + "".join(
            secrets.choice(_ID_ALPHABET) for _ in range(ID_SUFFIX_LEN)
        )
        if candidate not in taken_ids:
            return candidate
    raise RuntimeError("id_collision_exhausted")  # 36^6 space — practically unreachable


def _resolve_base_url(p: dict) -> Optional[str]:
    if p.get("exec_type") == "cli":
        return None
    base_url = (p.get("api_base_url") or "").strip()
    if base_url:
        return p["api_base_url"]
    return _DEFAULT_BASE_URLS.get(p.get("kind"))


def _merge_api_key(old_row: Optional[dict], incoming: Optional[str]):
    """absent/null = keep, "" = delete, value = replace.

    "Keep" on a row whose stored key no longer decrypts (0371) has no plaintext to
    carry over, so it returns the db layer's keep-stored sentinel instead of None —
    a request that never mentioned api_key must not delete one.
    """
    if incoming is None:
        if old_row is None:
            return None
        if old_row.get("api_key_unreadable"):
            return _ai_db.KEEP_STORED_SECRET
        return old_row.get("api_key")
    if incoming == "":
        return None
    return incoming


def _to_view(row: dict) -> dict:
    api_key = row.get("api_key")
    # rows arrive decrypted, so the hint is still the real last 4 characters.
    # `unreadable` is the one case where a key IS stored but its plaintext is gone
    # (master key changed/lost) — reporting api_key_set=False there would read as
    # "no key configured" and hide the loss behind an ordinary-looking screen.
    unreadable = bool(row.get("api_key_unreadable"))
    view = {
        "id": row["provider_id"],
        "name": row["name"],
        "exec_type": row["exec_type"],
        "kind": row["kind"],
        "enabled": bool(row["enabled"]),
        "cli_command": row.get("cli_command"),
        "api_base_url": row.get("api_base_url"),
        "api_model": row.get("api_model"),
        "api_key_set": api_key is not None or unreadable,
        "api_key_hint": api_key[-HINT_LEN:] if api_key else None,
        "owner_scope": row.get("owner_scope") or _ai_db.OWNER_SYSTEM,
        "exec_location": row.get("exec_location") or "local",
        "target_agent_id": row.get("target_agent_id"),
    }
    if unreadable:
        view["api_key_unreadable"] = True
    return view


def _resolve_default(
    default_provider_id: Optional[str],
    default_provider_index: Optional[int],
    saved_rows: list[dict],
    id_map: dict[str, str],
) -> Optional[str]:
    """Settle the default at save time. id_map translates a payload id
    that was re-issued (unknown/foreign id treated as new row, L §5) to its saved id."""
    saved_ids = [r["provider_id"] for r in saved_rows]
    if default_provider_id is not None:
        mapped = id_map.get(default_provider_id, default_provider_id)
        if mapped in saved_ids:
            return mapped
    elif default_provider_index is not None:
        return saved_rows[default_provider_index]["provider_id"]
    for r in saved_rows:
        if r["enabled"]:
            return r["provider_id"]
    if saved_rows:
        return saved_rows[0]["provider_id"]
    return None


def _pick_default(default_id: Optional[str], chain: list[dict]) -> Optional[str]:
    """Settle the default at read time: a stale/disabled selection falls
    back to the chain head without rewriting the stored value."""
    if not chain:
        return None
    if default_id is not None and any(p["id"] == default_id for p in chain):
        return default_id
    return chain[0]["id"]


def _merge_rows(existing: dict[str, dict], providers: list[dict],
                with_access: bool, owner_user_id: Optional[str] = None) -> tuple[list[dict], dict[str, str]]:
    """Payload -> stored rows with final ids and merged keys. Ids are global (PK), so a new id
    is checked against every owner's rows, not only this list's."""
    taken = set(existing) | _ai_db.all_provider_ids()
    rows: list[dict] = []
    id_map: dict[str, str] = {}
    for index, p in enumerate(providers):
        old = existing.get(p.get("id")) if p.get("id") else None
        if old is not None:
            provider_id = old["provider_id"]
        else:
            provider_id = _issue_id(taken)
            if p.get("id"):
                id_map[p["id"]] = provider_id
        taken.add(provider_id)
        exec_type = p["exec_type"]
        rows.append({
            "provider_id": provider_id,
            "name": (p.get("name") or "").strip(),
            "exec_type": exec_type,
            "kind": p.get("kind"),
            "enabled": 1 if p.get("enabled", True) else 0,
            "cli_command": p.get("cli_command") if exec_type == "cli" else None,
            "api_model": p.get("api_model") if exec_type == "api" else None,
            "api_base_url": _resolve_base_url(p),
            "api_key": _merge_api_key(old, p.get("api_key")),
            "sort_order": index,
            "project_access": (p.get("project_access") or (old or {}).get("project_access") or "all")
            if with_access else None,
            "exec_location": p.get("exec_location") or (old or {}).get("exec_location") or "local",
        })
    _validate_target_agents(existing, providers, rows, owner_user_id)
    return rows, id_map


def _validate_target_agents(existing: dict[str, dict], providers: list[dict],
                            rows: list[dict], owner_user_id: Optional[str]) -> None:
    """Validate the effective saved mode, preserving omitted fields and legacy NULLs.

    Ownership/existence errors deliberately share a reason. Availability is checked
    only for a new assignment; online state belongs to execution. F130: a remote API
    connection needs a target Agent too, and a new assignment needs one that reports the
    ``ai_api`` capability (its model calls run on that Agent).
    """
    from flowgate.ai.agents.registry import AgentError, AgentService

    errors = []
    registry = AgentService(_ai_db.get_store(), owner_user_id=owner_user_id)
    for index, (incoming, row) in enumerate(zip(providers, rows)):
        old = existing.get(incoming.get("id")) or {}
        remote = row["exec_location"] == "remote" and row["exec_type"] in ("cli", "api")
        remote_api = remote and row["exec_type"] == "api"
        target = incoming.get("target_agent_id", old.get("target_agent_id"))
        target = (target or "").strip() or None
        row["target_agent_id"] = target if remote else None
        if not remote:
            continue
        unchanged = (old.get("exec_type") == row["exec_type"]
                     and old.get("exec_location") == "remote"
                     and old.get("target_agent_id") == target)
        reason = None
        if target is None:
            if not unchanged:
                reason = "required_for_remote_api" if remote_api else "required_for_remote_cli"
        else:
            try:
                agent = registry.get(target)
            except AgentError as exc:
                if exc.status != 404:
                    raise
                reason = "invalid_target_agent"
            else:
                if not unchanged and (not agent["enabled"]
                                      or agent["registration_status"] != "registered"):
                    reason = "target_agent_unavailable"
                elif (not unchanged and remote_api
                      and not (agent.get("effective_capabilities") or {}).get("ai_api")):
                    reason = "target_agent_no_api"
        if reason:
            errors.append({"index": index, "field": "target_agent_id", "reason": reason})
    if errors:
        raise AiSettingsValidationError(errors)


def _save_scope(
    project_id: Optional[str],
    providers: list[dict],
    default_provider_id: Optional[str],
    default_provider_index: Optional[int],
    mode: Optional[str],
    updated_by: Optional[str],
) -> tuple[list[dict], Optional[str]]:
    """Full-replace + key-preserving merge. Returns (saved rows, default id)."""
    existing = {r["provider_id"]: r for r in _ai_db.list_scope(project_id)}
    rows, id_map = _merge_rows(existing, providers, with_access=project_id is None)
    default_id = _resolve_default(default_provider_id, default_provider_index, rows, id_map)
    _ai_db.replace_scope(
        project_id, rows, set(existing), default_id, mode=mode, updated_by=updated_by,
    )
    return rows, default_id


def _scope_updated_at(project_id: Optional[str]) -> Optional[str]:
    rows = _ai_db.list_scope(project_id)
    stamps = [r["updated_at"] for r in rows if r.get("updated_at")]
    if project_id is not None:
        state = _ai_db.get_project_ai_state(project_id)
        if state and state.get("ai_mode") and state.get("updated_at"):
            stamps.append(state["updated_at"])
    return max(stamps) if stamps else None


def _require_project(project_id: str) -> None:
    if _projects_db.get_by_id(project_id) is None:
        raise LookupError(f"Project not found: {project_id}")


# ── Global scope (system endpoints) ────────────────────────────────────

def get_system_settings(include_catalog: bool = True) -> dict:
    rows = _ai_db.list_scope(None)
    result = {
        "ok": True,
        "providers": [_to_view(r) for r in rows],
        "default_provider_id": _ai_db.get_system_default_provider_id(),
        "updated_at": _scope_updated_at(None),
    }
    from flowgate.ai.providers import execution_policy as _exec_policy
    result["execution_policy"] = _exec_policy.execution_policy_payload()
    if include_catalog:
        result["catalog"] = get_catalog()
    return result


@synchronized
def save_system_settings(
    providers: Optional[list[dict]],
    default_provider_id: Optional[str],
    default_provider_index: Optional[int],
    updated_by: Optional[str] = None,
) -> dict:
    errors = validate_settings(providers, default_provider_id, default_provider_index, None)
    if errors:
        raise AiSettingsValidationError(errors)
    _save_scope(None, providers or [], default_provider_id, default_provider_index,
                mode=None, updated_by=updated_by)
    return get_system_settings(include_catalog=False)


def get_visible_system_ai() -> dict:
    """The system AI every signed-in user sees read-only on the AI 관리 screen (flowgate.v02.0017
    ): one list with the user's own AI. Name, kind and execution mode only — the
    command line, URL and key hint stay on the administrator's route."""
    hidden = ("cli_command", "api_base_url", "api_key_hint")
    return {
        "ok": True,
        "providers": [
            {k: v for k, v in _to_view(r).items() if k not in hidden}
            for r in _ai_db.list_scope(None)
        ],
        "default_provider_id": _ai_db.get_system_default_provider_id(),
    }


# ── User scope (a user's own AI) ─────────────────────────────────────────────

def get_user_settings(owner_user_id: str, include_catalog: bool = True) -> dict:
    """The caller's own AI. Only the owner's routes reach this (owner_user_id = caller)."""
    rows = _ai_db.list_user(owner_user_id)
    stamps = [r["updated_at"] for r in rows if r.get("updated_at")]
    result = {
        "ok": True,
        "providers": [_to_view(r) for r in rows],
        # The caller's default AI (None = follow the system default) and the system default it
        # falls back to (the earlier change the discussion ).
        "default_provider_id": _user_default_db.get(owner_user_id),
        "system_default_provider_id": _ai_db.get_system_default_provider_id(),
        "updated_at": max(stamps) if stamps else None,
    }
    if include_catalog:
        result["catalog"] = get_catalog()
    return result


@synchronized
def save_user_default(owner_user_id: str, provider_id: Optional[str]) -> dict:
    """Pick the caller's default AI: a system AI or one of the caller's own. None (or "") goes
    back to following the system default."""
    provider_id = (provider_id or "").strip() or None
    if provider_id is not None:
        allowed = ({r["provider_id"] for r in _ai_db.list_scope(None)}
                   | {r["provider_id"] for r in _ai_db.list_user(owner_user_id)})
        if provider_id not in allowed:
            raise AiSettingsValidationError([{"field": "default_provider_id", "reason": "bad_default"}])
    _user_default_db.save(owner_user_id, provider_id)
    return get_user_settings(owner_user_id, include_catalog=False)


@synchronized
def save_user_settings(owner_user_id: str, providers: Optional[list[dict]]) -> dict:
    """Full-replace the caller's own AI list. Rows of other owners are never matched: an id
    that is not one of the caller's rows is treated as a new row and gets a fresh id."""
    errors = validate_settings(providers, None, None, None)
    if errors:
        raise AiSettingsValidationError(errors)
    existing = {r["provider_id"]: r for r in _ai_db.list_user(owner_user_id)}
    rows, _id_map = _merge_rows(existing, providers or [], with_access=False, owner_user_id=owner_user_id)
    _validate_personal_api_endpoints(existing, rows)
    _ai_db.replace_user_scope(owner_user_id, rows, set(existing))
    return get_user_settings(owner_user_id, include_catalog=False)


def _validate_personal_api_endpoints(existing: dict[str, dict], rows: list[dict]) -> None:
    """F130: this server calls a user's own local API connection at the address its owner
    typed, so a new or changed one must point to a public internet address: a loopback,
    private, link-local or other non-public host (``localhost`` included) is refused as
    ``api_base_url: private_address``. An unchanged row is not looked up again; every call
    is guarded anyway (providers.endpoint_guard). System AI is not checked."""
    from flowgate.ai.providers import endpoint_guard

    errors = []
    for index, row in enumerate(rows):
        if row["exec_type"] != "api" or (row.get("exec_location") or "local") != "local":
            continue
        old = existing.get(row["provider_id"]) or {}
        if (old.get("exec_type") == "api" and (old.get("exec_location") or "local") == "local"
                and old.get("api_base_url") == row.get("api_base_url")):
            continue
        if endpoint_guard.url_blocked(row.get("api_base_url")):
            errors.append({"index": index, "field": "api_base_url",
                           "reason": endpoint_guard.REASON_PRIVATE})
    if errors:
        raise AiSettingsValidationError(errors)


# ── Display order over system AI and my AI ────────────
#
# One list per user over every system AI and the user's own AI (local or remote, enabled or not),
# so the AI 관리 screen can drag any card above any other. Every selection list reads it
# (admission.list_runtime_providers). For an ordinary user it is display only: the fallback
# chain keeps the system order. For an administrator the two are linked (decision of
# ): when a save changes the order of the system AI among
# themselves, the system order (= fallback order) is saved in the same transaction.

def _order_candidates(owner_user_id: str) -> tuple[list[str], list[str]]:
    """(system ids in fallback order, the user's own ids in their order)."""
    return ([r["provider_id"] for r in _ai_db.list_scope(None)],
            [r["provider_id"] for r in _ai_db.list_user(owner_user_id)])


def _effective_order(saved: list[str], default_order: list[str]) -> list[str]:
    """Saved ids that still exist first, then every id the saved list does not name, in
    default order (an AI added after the last save goes after the ordered ones)."""
    known = set(default_order)
    head = [pid for pid in dict.fromkeys(saved) if pid in known]
    placed = set(head)
    return head + [pid for pid in default_order if pid not in placed]


def _with_system_order(order: list[str], system_ids: list[str]) -> list[str]:
    """Keep every slot a system AI holds in ``order`` but fill those slots with the system AI in
    fallback order. An administrator's list always shows the fallback order this way, so a list
    saved before another administrator's reorder cannot quietly undo it on the next drag."""
    system_set = set(system_ids)
    slots = [index for index, pid in enumerate(order) if pid in system_set]
    result = list(order)
    for index, pid in zip(slots, system_ids):
        result[index] = pid
    return result


def get_user_ai_order(owner_user_id: str, *, link_system_order: bool = False) -> dict:
    """The caller's effective display order (every system AI and own AI exactly once)."""
    from flowgate.ai.providers.repository import user_ai_order as _order_db

    system_ids, user_ids = _order_candidates(owner_user_id)
    saved = _order_db.list_ids(owner_user_id)
    order = _effective_order(saved, system_ids + user_ids)
    if link_system_order:
        order = _with_system_order(order, system_ids)
    return {
        "ok": True,
        "order": order,
        "customized": bool(saved),
        "linked_to_fallback": link_system_order,
    }


def apply_user_order(user_id: Optional[str], providers: list[dict]) -> list[dict]:
    """Sort chain entries / views (dicts with "id") by the user's display order. Without a saved
    order (or on any read failure) the list is returned unchanged -- system AI first, then own AI."""
    if not user_id or not providers:
        return providers
    try:
        from flowgate.ai.providers.repository import user_ai_order as _order_db
        saved = _order_db.list_ids(user_id)
    except Exception:  # noqa: BLE001 -- an order must never stop a selection list
        return providers
    if not saved:
        return providers
    rank = {pid: index for index, pid in enumerate(saved)}
    tail = len(rank)
    return [p for _, p in sorted(enumerate(providers), key=lambda pair: (rank.get(pair[1].get("id"), tail), pair[0]))]


@synchronized
def save_user_ai_order(owner_user_id: str, order: Optional[list], *, link_system_order: bool = False) -> dict:
    """Save the caller's display order. ``order`` names system AI and the caller's own AI; an
    id that is neither is a 422. Ids it leaves out keep their default place after the named ones.

    ``link_system_order`` (administrators): the system AI's relative order in ``order`` becomes the
    system order (= fallback order) in the same transaction, only when it actually changed.
    """
    from flowgate.ai.providers.repository import user_ai_order as _order_db

    if not isinstance(order, list) or not all(isinstance(pid, str) for pid in order):
        raise AiSettingsValidationError([{"field": "order", "reason": "not_a_list"}])
    if len(order) > PROVIDERS_MAX * 2:
        raise AiSettingsValidationError([{"field": "order", "reason": "too_many", "max": PROVIDERS_MAX * 2}])
    if len(set(order)) != len(order):
        raise AiSettingsValidationError([{"field": "order", "reason": "duplicate_id"}])
    system_ids, user_ids = _order_candidates(owner_user_id)
    allowed = set(system_ids) | set(user_ids)
    for index, pid in enumerate(order):
        if pid not in allowed:
            raise AiSettingsValidationError([{"index": index, "field": "order", "reason": "unknown_provider"}])

    full = _effective_order(order, system_ids + user_ids)
    system_set = set(system_ids)
    new_system = [pid for pid in full if pid in system_set]
    system_changed = link_system_order and new_system != system_ids
    store = _ai_db.get_store()
    with store.transaction() as s:
        _order_db.replace(s, owner_user_id, full)
        if system_changed:
            _ai_db.reorder_system(s, new_system)
    result = get_user_ai_order(owner_user_id, link_system_order=link_system_order)
    result["system_order_changed"] = system_changed
    return result


# ── Pre-rev7 project routes (v0.1 screens) ────────────────────────────────────

def get_project_settings(project_id: str, include_catalog: bool = True) -> dict:
    """Pre-rev7 read shape for existing callers (v0.1 screens). A project has no AI settings of
    its own any more, so `mode` is always "inherit" and `providers` is the system list."""
    _require_project(project_id)
    result = {
        "ok": True,
        "mode": MODE_DEFAULT,
        "providers": [_to_view(r) for r in _ai_db.list_scope(None)],
        "default_provider_id": None,
        "updated_at": _scope_updated_at(None),
        "effective": _effective_view(),
    }
    if include_catalog:
        result["catalog"] = get_catalog()
    return result


def save_project_settings(
    project_id: str,
    mode: str,
    providers: Optional[list[dict]],
    default_provider_id: Optional[str],
    default_provider_index: Optional[int],
    updated_by: Optional[str] = None,
) -> dict:
    """Pre-rev7 write. Only "inherit" is accepted, and it changes nothing: a project can neither
    own AI nor switch AI off (the project AI policy is retired, the discussion )."""
    _require_project(project_id)
    if mode not in MODES:
        raise AiSettingsValidationError([{"field": "mode", "reason": "unknown_mode"}])
    if mode != MODE_DEFAULT:
        raise AiSettingsConflict("project_ai_policy_retired")
    return get_project_settings(project_id, include_catalog=False)


def build_preset_command_for_project(
    project_id: str,
    kind: Optional[str],
    model_name: Optional[str],
    *,
    skip_permissions: bool = False,
) -> Optional[str]:
    """build_preset_command(), gated behind the same project-exists contract every other
    project route enforces. Raises LookupError for an
    unknown project so the router can answer 404 the same way it already does elsewhere."""
    _require_project(project_id)
    return build_preset_command(kind, model_name, skip_permissions=skip_permissions)


# ── Effective resolution ────────────────────────────────────────

def is_personal_runnable(row: Optional[dict]) -> bool:
    """A user's own AI that a run can execute (enabled): a remote CLI or a remote API assigned
    to an Agent (F130: that Agent makes the API calls), or (F130) a local API, which this
    server calls for its owner, toward public addresses only (providers.personal_api). A
    personal local CLI would run a program and a shell on this server, so it stays out
    exactly as before (it never appears in a selection list or a run)."""
    if not (row and (row.get("owner_scope") or _ai_db.OWNER_SYSTEM) == _ai_db.OWNER_USER
            and row.get("enabled")):
        return False
    exec_type = row.get("exec_type") or "cli"
    if exec_type == "api" and (row.get("exec_location") or "local") == "local":
        return True
    return bool(exec_type in ("cli", "api") and row.get("exec_location") == "remote"
                and row.get("target_agent_id"))


def _chain_entry(row: dict) -> dict:
    from flowgate.ai.providers.provider_capability import provider_capabilities
    view = _to_view(row)
    return {**view, "capabilities": provider_capabilities(view)}


def personal_selectable(user_id: Optional[str]) -> list[dict]:
    """The caller's own runnable AI as chain entries, in their order.

    Selection lists and explicit choices append these after the effective (system) chain. They
    are never part of resolve_effective / resolve_global, so every fallback chain, default and
    name lookup that reads those stays system AI only, exactly as before. The workspace
    allowlist governs shared AI; a list built for the owner exempts the owner's own AI from it
    (approved (A)) -- project access and Agent ownership are still checked at run start."""
    if not user_id:
        return []
    return [_chain_entry(r) for r in _ai_db.list_user(user_id) if is_personal_runnable(r)]


def personal_default_id(user_id: Optional[str], personal: list[dict]) -> Optional[str]:
    """The user's default AI when it is one of their own runnable AI, else None."""
    default_id = _user_default_db.get(user_id) if user_id else None
    return default_id if default_id in {p["id"] for p in personal} else None


def _effective_view(user_id: Optional[str] = None) -> dict:
    """Every enabled system AI, in system order. No project narrows it (the discussion )."""
    rows = _ai_db.list_scope(None)

    chain = [_chain_entry(r) for r in rows if r["enabled"]]
    # Default (the earlier change the discussion ): the user's pick when the chain has it, otherwise
    # the system default, otherwise the chain head (_pick_default).
    default_id = _user_default_db.get(user_id) if user_id else None
    if default_id not in {p["id"] for p in chain}:
        default_id = _ai_db.get_system_default_provider_id()
    return {
        "source": "system",
        "providers": chain,
        "default_provider_id": _pick_default(default_id, chain),
        # rows BEFORE the enabled filter. An empty chain has two very
        # different causes — "nothing was ever registered" (a fresh install that
        # skipped the provider seed) and "everything registered is switched off" —
        # and the caller cannot tell them apart from `providers` alone. Callers that
        # only need the chain can keep ignoring this key.
        "registered_count": len(rows),
    }


def resolve_global(user_id: Optional[str] = None) -> dict:
    """Effective chain without a project (AI evaluation, AI groups). providers order = fallback
    order; disabled rows are excluded; api_key never appears (use get_provider_secret).
    With user_id, default_provider_id is that user's default when the chain has it."""
    return {"ok": True, **_effective_view(user_id)}


def selectable_provider(project_id: Optional[str], provider_id: Optional[str],
                        requester_user_id: Optional[str]) -> Optional[dict]:
    """The chain entry an EXPLICIT choice of requester_user_id names, or None
. A system AI must be in the project's effective chain; a user's
    own AI must be runnable and owned by the requester (no requester = never a user's AI)."""
    if not provider_id:
        return None
    effective = resolve_effective(project_id) if project_id else resolve_global()
    hit = next((p for p in effective.get("providers") or [] if p.get("id") == provider_id), None)
    if hit is not None or not requester_user_id:
        return hit
    row = _ai_db.get_user_row(provider_id)
    if not is_personal_runnable(row) or row.get("owner_user_id") != requester_user_id:
        return None
    return _chain_entry(row)


def provider_selectable_any_owner(project_id: Optional[str], provider_id: Optional[str]) -> bool:
    """Is provider_id an AI some requester could still run? For checks that run without a
    requester (resume / review-gate re-checks): a user's own runnable AI counts, and the
    run start that follows (admission.start_run, requester = issued_to) refuses it with
    provider_unavailable unless the requester owns it -- it is never swapped for another AI."""
    if not provider_id:
        return False
    effective = resolve_effective(project_id) if project_id else resolve_global()
    if any(p.get("id") == provider_id for p in effective.get("providers") or []):
        return True
    return is_personal_runnable(_ai_db.get_user_row(provider_id))


# ── A card's AI (flowgate.v02test.0138): the AI's owner + project RBAC, not the run starter ──
#
# A card run's requester (issued_to) is whoever started the Flow run, but several people place cards in one
# Flow (project RBAC). A card may therefore run the personal AI its settings name even when the run starter
# is someone else, as long as that AI's OWNER may work in the project -- the same rule the Agent Job layer
# applies (agents.jobs._requester_allowed). It still executes on the owner's own Agent, and only the owner can
# put their AI on a card (availability.ACCOUNT at every card AI write). Chat, Q&A and every other explicit
# choice keep the owner-only rule (selectable_provider / get_runnable_row), and no fallback chain reads this.

CARD_ORIGIN_KINDS = frozenset(("card_assigned", "card_legacy_attempt", "card_qa"))


def is_card_run(graph_exec_id: Optional[str], invocation_origin: Optional[dict]) -> bool:
    """A run a card started for its own configured AI. Both values are server-internal (no route passes
    invocation_origin), so a client cannot claim this."""
    return bool(graph_exec_id) and (invocation_origin or {}).get("origin_kind") in CARD_ORIGIN_KINDS


def run_is_card(run: Optional[dict]) -> bool:
    return bool(run) and is_card_run(run.get("graph_exec_id"), run.get("invocation_origin"))


def personal_owner_refusal(owner_user_id: Optional[str], project_id: Optional[str]) -> Optional[str]:
    """Why a personal AI's owner may not run it in project_id, or None. Mirrors
    agents.jobs.AgentJobService._requester_allowed: an active account, an active project and
    project.document.read (or an administrator). Unreadable = refused (fail closed)."""
    if not owner_user_id:
        return "owner_missing"
    try:
        from flowgate.infra.db.connection import get_store
        store = get_store()
        user = store._fetch_one("SELECT is_active, is_admin FROM users WHERE user_id = ?", [owner_user_id])
        if not user or not user["is_active"]:
            return "owner_inactive"
        if not project_id:
            return None
        project = store._fetch_one("SELECT is_active FROM projects WHERE project_id = ?", [project_id])
        if not project or not project["is_active"]:
            return "project_inactive"
        from flowgate.account.identity.rbac.permission import has_permission
        if user["is_admin"] or has_permission(owner_user_id, project_id, "project.document.read"):
            return None
        return "owner_no_project_access"
    except Exception:  # noqa: BLE001
        import logging
        logging.getLogger(__name__).warning("ai-settings: personal AI owner check failed", exc_info=True)
        return "owner_check_unreadable"


def card_personal_refusal(project_id: Optional[str], provider_id: Optional[str]) -> Optional[str]:
    """Why a card run may not execute the personal AI provider_id, or None when it may."""
    row = _ai_db.get_user_row(provider_id) if provider_id else None
    if row is None:
        return "not_a_personal_ai"
    if not row.get("enabled"):
        return "ai_disabled"
    if not is_personal_runnable(row):
        return "personal_not_runnable"
    return personal_owner_refusal(row.get("owner_user_id"), project_id)


def card_personal_row(project_id: Optional[str], provider_id: Optional[str]) -> Optional[dict]:
    """The stored row of a personal AI a card run may execute (whoever started the run), else None."""
    if card_personal_refusal(project_id, provider_id) is not None:
        return None
    return _ai_db.get_user_row(provider_id)


def card_personal_provider(project_id: Optional[str], provider_id: Optional[str]) -> Optional[dict]:
    """card_personal_row() as a chain entry."""
    row = card_personal_row(project_id, provider_id)
    return _chain_entry(row) if row is not None else None


def run_selectable_provider(run: dict, provider_id: Optional[str]) -> Optional[dict]:
    """selectable_provider() for a running run's next hop / retry: the requester's explicit choice, or -- for
    a card run -- the card's personal AI judged by its owner."""
    hit = selectable_provider(run.get("project_id"), provider_id, run.get("issued_to"))
    if hit is None and run_is_card(run):
        hit = card_personal_provider(run.get("project_id"), provider_id)
    return hit


def run_runnable_row(run: dict, provider_id: str) -> Optional[dict]:
    """ai_providers.get_runnable_row() for a run, with the same card rule as run_selectable_provider()."""
    row = _ai_db.get_runnable_row(provider_id, run.get("issued_to"))
    if row is None and run_is_card(run):
        row = card_personal_row(run.get("project_id"), provider_id)
    return row


def personal_runnable_names() -> dict[str, str]:
    """id -> name of every user's runnable own AI. Display lookups only (no owner check)."""
    from flowgate.infra.db.connection import get_store
    rows = get_store()._fetch_all(
        "SELECT provider_id, name, owner_scope, enabled, exec_type, exec_location, target_agent_id "
        "FROM ai_providers WHERE project_id IS NULL AND owner_scope = 'user' AND deleted_at IS NULL", [])
    return {r["provider_id"]: r["name"] for r in rows if is_personal_runnable(r)}


def resolve_effective(project_id: str, user_id: Optional[str] = None) -> dict:
    """resolve_global() behind the project-exists check the project routes and the run path
    rely on (LookupError for an unknown project).

    flowgate.v02.0020 (워크스페이스 › 공용 정책 › 사용할 수 있는 AI): when the project's workspace
    allows only selected AI, the chain keeps just the approved ones. Every run start, provider
    pin and runtime provider list reads this chain, so a revoked AI cannot start a new run in
    that workspace; a run already started is not stopped."""
    _require_project(project_id)
    result = resolve_global(user_id)
    from flowgate.account.identity.workspaces import service as workspace_service

    allowed = workspace_service.allowed_resource_ids(project_id, "provider")
    if allowed is None:
        return result
    chain = [p for p in result.get("providers") or [] if p["id"] in allowed]
    default_id = result.get("default_provider_id")
    return {
        **result,
        "providers": chain,
        "default_provider_id": _pick_default(default_id, chain),
        "workspace_policy": "allowlist",
    }


def get_provider_secret(project_id: Optional[str], provider_id: str) -> Optional[str]:
    """Raw api_key for internal execution use. NEVER route this into an HTTP response,
    and never log the value (length-only logging allowed; the earlier implementation).

    Raises api_key_crypto.ApiKeyCryptoError when the stored value is encrypted but the
    master key cannot read it — fail-closed, never "no key configured".
    """
    return _ai_db.get_secret(project_id, provider_id)


def get_user_provider_secret(owner_user_id: str, provider_id: str) -> Optional[str]:
    """Raw api_key of a user's own API AI (F130): for the Job input of that owner's Agent
    (remote API), or for this server's call of their local API (personal_api). Same rules as
    get_provider_secret: never into a response or a log."""
    return _ai_db.get_user_secret(owner_user_id, provider_id)


# ── Per-document-type provider assignment ─────────
#
# The continuous chain's hop-provider resolver: a project-scoped "document type -> provider"
# map the chain consults at each step boundary. An empty map reproduces today's
# single-provider behavior (every doc type resolves to the effective default), so the
# feature is additive and fully backward-compatible (backward compatibility).

def _norm_doctype(code: Optional[str]) -> str:
    return (code or "").strip().upper()


def validate_doctype_assignments(
    project_id: str, assignments: Optional[list[dict]],
) -> list[dict]:
    """Collect ALL assignment errors (no early stop), mirroring validate_settings.

    A valid assignment names a non-empty doc_type (unique in the payload) and a provider_id
    that is in this project's EFFECTIVE enabled chain — the same set the run engine can
    actually launch, so the UI cannot pin a provider a hop could never use.
    """
    errors: list[dict] = []
    if not assignments:
        return errors
    if len(assignments) > DOCTYPE_ASSIGN_MAX:
        errors.append({"field": "assignments", "reason": "too_many"})

    enabled_ids = {p["id"] for p in (_effective_view().get("providers") or [])}
    seen: set[str] = set()
    for index, a in enumerate(assignments):
        doc_type = _norm_doctype(a.get("doc_type"))
        if doc_type == "":
            errors.append({"index": index, "field": "doc_type", "reason": "required"})
        elif len(doc_type) > DOCTYPE_CODE_MAX:
            errors.append({"index": index, "field": "doc_type", "reason": "too_long"})
        elif doc_type in seen:
            errors.append({"index": index, "field": "doc_type", "reason": "duplicate_doc_type"})
        else:
            seen.add(doc_type)

        provider_id = (a.get("provider_id") or "").strip()
        if provider_id == "":
            errors.append({"index": index, "field": "provider_id", "reason": "required"})
        elif provider_id not in enabled_ids:
            # Not in the effective enabled chain (disabled, deleted, or foreign scope).
            errors.append({"index": index, "field": "provider_id", "reason": "unknown_provider"})
    return errors


def _doctype_view(project_id: str) -> dict:
    """Serialized assignment map + the effective provider list the UI renders options from."""
    effective = _effective_view()
    return {
        "ok": True,
        "project": project_id,
        "assignments": [
            {"doc_type": r["doc_type"], "provider_id": r["provider_id"]}
            for r in _doctype_db.list_for_project(project_id)
        ],
        "providers": [
            {"id": p["id"], "name": p["name"], "exec_type": p["exec_type"], "kind": p["kind"], "capabilities": p["capabilities"]}
            for p in (effective.get("providers") or [])
        ],
        "default_provider_id": effective.get("default_provider_id"),
    }


def get_doctype_providers(project_id: str) -> dict:
    """Current assignment map for a project (404 via LookupError if the project is unknown)."""
    _require_project(project_id)
    return _doctype_view(project_id)


def save_doctype_providers(
    project_id: str,
    assignments: Optional[list[dict]],
    updated_by: Optional[str] = None,
) -> dict:
    """Full-replace the project's assignment map. Raises AiSettingsValidationError (422)
    on any invalid row; an empty/None list clears the map."""
    _require_project(project_id)
    errors = validate_doctype_assignments(project_id, assignments)
    if errors:
        raise AiSettingsValidationError(errors)
    rows = [
        {"doc_type": _norm_doctype(a.get("doc_type")), "provider_id": (a.get("provider_id") or "").strip()}
        for a in (assignments or [])
    ]
    _doctype_db.replace_for_project(project_id, rows)
    return _doctype_view(project_id)


def resolve_doctype_provider(project_id: str, doc_type: str) -> Optional[str]:
    """The hop provider decider: the provider_id assigned to *doc_type*, or None
    when there is no rule OR the assigned provider is not in the effective enabled chain.

    None means "use the default/fallback" — so an unmapped type, a disabled assignment, or
    any lookup hiccup all degrade to today's behavior. Never raises: a resolution failure in
    the continuous hot path must not stall an otherwise-healthy chain (fallback)."""
    normalized = _norm_doctype(doc_type)
    if not normalized:
        return None
    try:
        provider_id = _doctype_db.get_provider_for_type(project_id, normalized)
        if not provider_id:
            return None
        chain = _effective_view().get("providers") or []
        if any(p.get("id") == provider_id for p in chain):
            return provider_id
    except Exception:  # noqa: BLE001 — degrade to default, never break the hop
        return None
    return None
