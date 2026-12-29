"""Command / cwd / worktree / category checks for chat command requests.

The chat command path must not become an unrestricted shell, yet it has to allow what
the self-check policy deliberately forbids (``git`` and ordinary developer tools). So
this module reuses the self-check building blocks -- structured argv (no command
string is ever parsed), shell-operator and inline-execution refusal, worktree-contained
cwd, controlled PATH, the npm/pnpm/yarn launcher adapter and the scrubbed environment
-- and swaps only the deny list. An execute-mode chat follows the Self-check deny list
(System > Command execution) as well, with the differences listed under "execute mode".

Nothing here decides *whether* a command runs; that is the user's command policy
applied by ``commands``. This module only answers "is this a well-formed, non-shell
command bound to this worktree" and "what kind of command is it" (the category is
stored per request so per-category policies can be added later).

Every refusal is a :class:`CommandPolicyError` whose code becomes the 422 code of the
request.
"""
from __future__ import annotations

import shlex
from dataclasses import dataclass
from pathlib import Path

from flowgate.interaction.chat.session import backends
from flowgate.interaction.chat.session import command_options as options

POLICY_VERSION = "chat-command-v1"
TIMEOUT_DEFAULT_SEC = 300
TIMEOUT_MAX_SEC = 1800
ARGS_MAX = 256

# Shells, privilege escalation, host/service control, remote shells and network
# transfer tools, LOLBins and container/VM control. git, file utilities and
# build/test runners stay available: the user's approval policy governs those.
DENIED = frozenset({
    "cmd", "command", "powershell", "pwsh", "bash", "sh", "zsh", "fish", "wsl",
    "sudo", "su", "runas", "doas", "pkexec",
    "ssh", "scp", "sftp", "nc", "ncat", "netcat", "telnet", "ftp", "curl", "wget",
    "gh", "hub",
    "docker", "podman", "kubectl", "helm", "vagrant", "virsh", "qemu", "vboxmanage",
    "kill", "killall", "pkill", "taskkill", "sc", "systemctl", "service", "shutdown", "reboot", "poweroff",
    "apt", "apt-get", "dnf", "yum", "pacman", "brew", "choco", "winget", "scoop",
    "reg", "regedit", "schtasks", "wmic", "mshta", "rundll32", "regsvr32", "certutil", "bitsadmin",
    "cscript", "wscript", "msiexec", "installutil", "start", "open", "xargs", "env", "eval", "exec",
})

# `git -c alias.x=!cmd`, a custom ssh/pager/editor command or a hooks path would turn
# one approved git invocation into an arbitrary command the approval card never showed.
_GIT_CONFIG_EXEC_KEYS = ("alias.", "core.sshcommand", "core.pager", "core.editor", "core.hookspath",
                         "core.fsmonitor", "sequence.editor", "diff.external", "credential.helper",
                         "gpg.program", "uploadpack.packobjectshook")

_GIT_READ = frozenset({"status", "diff", "log", "show", "rev-parse", "ls-files", "blame",
                       "describe", "shortlog", "grep", "ls-tree", "cat-file", "reflog", "whatchanged",
                       "version", "help"})
_GIT_HIGH_IMPACT = frozenset({"push", "reset", "clean", "rebase", "filter-branch", "gc", "prune"})
# Programs whose main purpose is to write, move or delete files, in the order the System screen lists them.
# One that mostly reads and writes with an option only (sed -i) is judged by that option (options.in_place).
_FILE_CHANGERS = (
    "rm", "rmdir", "rd", "del", "erase", "mv", "move", "ren", "rename", "chmod", "chown", "chgrp", "attrib", "icacls",
    "setfacl", "cp", "copy", "xcopy", "robocopy", "rsync", "install", "mkdir", "md", "touch", "ln", "link", "unlink",
    "tee", "sponge", "patch", "dd", "truncate", "shred", "split", "csplit", "mktemp", "mkfifo", "mknod", "dos2unix",
    "tar", "cpio", "zip", "unzip", "gzip", "gunzip", "bzip2", "xz", "zstd", "7z",
    "ed", "ex", "vi", "vim", "nvim", "emacs", "nano",
)
_FILE_MUTATION = frozenset(_FILE_CHANGERS)
_TEST_BUILD = frozenset({"pytest", "py.test", "python", "python3", "py", "node", "npm", "pnpm", "yarn",
                         "npx", "vitest", "jest", "tsc", "vue-tsc", "eslint", "prettier", "ruff", "mypy",
                         "flake8", "black", "pylint", "tox", "nox", "cargo", "go", "mvn", "gradle",
                         "dotnet", "make", "cmake", "ctest", "deno", "bun", "uv", "poetry", "pip", "pip3"})
_READ = frozenset({"ls", "dir", "cat", "type", "head", "tail", "wc", "find", "findstr", "grep", "rg",
                   "tree", "pwd", "which", "where", "echo", "stat", "file", "du", "df",
                   # Identity readers (B 's whoami): they print, never change anything.
                   "whoami", "id", "uname"})

CATEGORIES = ("read", "test_build", "file_mutation", "git_read", "git_write", "other")
REQUEST_FIELDS = frozenset({"program", "args", "cwd", "timeout_seconds"})


class CommandPolicyError(ValueError):
    def __init__(self, code: str, message: str | None = None):
        super().__init__(message or code)
        self.code = code
        self.message = message or code


@dataclass(frozen=True)
class ChatCommand:
    program: str
    args: tuple[str, ...]
    cwd: str
    timeout_seconds: int
    category: str
    high_impact: bool


def _base():
    return backends.selfcheck_policy()


def _code(selfcheck_code: str) -> str:
    """Self-check error codes, re-spoken in this contract's vocabulary."""
    return "chat_command_" + str(selfcheck_code).removeprefix("selfcheck_")


def _git_subcommand(args: list[str]) -> tuple[str | None, list[str]]:
    """First non-option argument after git's own global options, plus the rest."""
    index = 0
    while index < len(args):
        arg = args[index]
        if arg in ("-c", "-C", "--git-dir", "--work-tree", "--namespace"):
            index += 2
            continue
        if arg.startswith("-"):
            index += 1
            continue
        return arg.lower(), args[index + 1:]
    return None, []


def _validate_git(args: list[str]) -> None:
    index = 0
    while index < len(args):
        arg = args[index]
        value = None
        if arg == "-c" and index + 1 < len(args):
            value = args[index + 1]
        elif arg.startswith("-c") and len(arg) > 2:
            value = arg[2:]
        elif arg.startswith("--config-env"):
            raise CommandPolicyError("chat_command_inline_execution", "git --config-env is not allowed")
        if arg in ("-C", "--git-dir", "--work-tree", "--exec-path") or arg.startswith(
            ("--git-dir=", "--work-tree=", "--exec-path=")
        ):
            # The command is bound to this conversation's worktree; pointing git at
            # another repository would bypass that binding.
            raise CommandPolicyError("chat_command_invalid_cwd", f"git {arg} is not allowed; use cwd instead")
        if value is not None:
            key = value.split("=", 1)[0].strip().lower()
            if any(key.startswith(prefix) for prefix in _GIT_CONFIG_EXEC_KEYS):
                raise CommandPolicyError("chat_command_inline_execution", f"git -c {key} is not allowed")
        index += 1


def classify(program: str, args: list[str]) -> tuple[str, bool]:
    """(category, high_impact) -- stored per request, shown on the approval card."""
    try:
        name = _base().canonical_name(program)
    except Exception:
        return "other", False
    low = [a.lower() for a in args]
    if name == "git":
        sub, rest = _git_subcommand(args)
        if sub in _GIT_READ or sub is None:
            return "git_read", False
        if sub == "branch" and not any(a in ("-d", "-D", "--delete", "-m", "-M", "--move", "-f", "--force") for a in rest):
            return "git_read", False
        if sub == "stash" and rest[:1] in (["list"], ["show"]):
            return "git_read", False
        high = sub in _GIT_HIGH_IMPACT or (sub == "checkout" and any(a in ("-f", "--force", ".") for a in rest)) \
            or (sub == "branch" and any(a in ("-D", "--force") for a in rest))
        return "git_write", bool(high)
    if name in _FILE_MUTATION:
        return "file_mutation", name in ("rm", "rmdir", "del", "erase")
    if name in _TEST_BUILD:
        return "test_build", any(a in ("publish", "deploy") for a in low)
    if name in _READ:
        return "read", False
    plain = options.plain_name(name)
    if plain in _FILE_MUTATION or options.in_place(plain, args):
        return "file_mutation", False
    return "other", False


def _denied(execute: bool) -> frozenset[str]:
    """The names refused before anything else: in execute mode without the ones unblocked on the System screen."""
    return DENIED - _base().unblocked() if execute else DENIED


def _check_execute_args(name: str, args: list[str]) -> None:
    """Execute mode: the argument rules of the program ``name`` stands for (python3.12 -c, php8.2 -r, perl -ne)."""
    base = _base()
    plain = options.plain_name(name)
    try:
        base.validate_args(plain, args)
    except base.PolicyError as exc:
        raise CommandPolicyError(_code(exc.code)) from exc
    hit = options.inline_code(plain, args)
    if hit:
        raise CommandPolicyError("chat_command_inline_execution", f"'{hit}' runs inline code, which is not allowed")
    if plain == "git":
        _validate_git(args)


def validate_request(payload: object, execute: bool = False) -> ChatCommand:
    """Shape and argv checks that need no filesystem. Unknown fields are refused.

    ``execute``: the request comes from an execute-mode chat. Names unblocked on the System screen pass, and inline
    code is refused for more interpreters; every other mode keeps the fixed list."""
    base = _base()
    if not isinstance(payload, dict):
        raise CommandPolicyError("chat_command_invalid_request", "the request must be an object")
    unknown = set(payload) - REQUEST_FIELDS
    if unknown:
        raise CommandPolicyError("chat_command_invalid_request",
                                 f"unknown field(s): {', '.join(sorted(map(str, unknown)))}")
    program = payload.get("program")
    args = payload.get("args", [])
    cwd = payload.get("cwd", ".")
    timeout = payload.get("timeout_seconds", TIMEOUT_DEFAULT_SEC)
    if args is None:
        args = []
    if cwd in (None, ""):
        cwd = "."
    if not isinstance(timeout, int) or isinstance(timeout, bool) or not 1 <= timeout <= TIMEOUT_MAX_SEC:
        raise CommandPolicyError("chat_command_invalid_timeout",
                                 f"timeout_seconds must be an integer between 1 and {TIMEOUT_MAX_SEC}")
    try:
        base.validate_program(program)
        base.validate_args(program, args)
    except base.PolicyError as exc:
        raise CommandPolicyError(_code(exc.code)) from exc
    if not isinstance(cwd, str) or "\0" in cwd:
        raise CommandPolicyError("chat_command_invalid_cwd")
    name = base.canonical_name(program)
    if name in _denied(execute):
        raise CommandPolicyError("chat_command_program_denied",
                                 f"'{program}' is not allowed for chat command execution")
    if name == "git":
        _validate_git(list(args))
    if execute:
        _check_execute_args(name, list(args))
    category, high_impact = classify(program, list(args))
    return ChatCommand(program, tuple(args), cwd.replace("\\", "/"), timeout, category, high_impact)


# ── execute mode ─────────────────────────────
# An execute-mode chat may run commands but must not change source. A command can write
# files whatever the token says, so the boundary is the command itself. What is known to
# change files, git state or packages, to publish, or to start another program in its
# place is refused; every other program runs without being registered. The refused names
# are the Self-check deny list as it applies now, with three differences:
#   * programs that change files stay refused when they are unblocked there;
#   * git reads and the test/build programs (make, npx) run although they are listed there;
#   * _FILE_CHANGERS, _STAND_INS and the writing options below are refused here only.
# Test/build runs keep their usual by-products (caches, reports, build output) -- the
# same allowance the self-check runner has -- and a program that runs a script file
# (python file.py, npm run x) is trusted; so is an unknown program, which may write
# files. The execute token never gets the chat commit point (source_access stays
# "read"), so nothing such a run leaves behind is committed by it.
EXECUTE_CATEGORIES = frozenset({"read", "git_read", "test_build", "other"})
# Shells the deny list lacks and programs that start the command given to them: any refused command could be
# started through one. In the order the System screen lists them.
_STAND_INS = (
    "dash", "ash", "ksh", "mksh", "csh", "tcsh", "yash", "rbash", "nu", "xonsh", "elvish",
    "timeout", "nohup", "nice", "ionice", "setsid", "stdbuf", "chrt", "taskset", "flock", "unshare", "nsenter",
    "chroot", "setarch", "setpriv", "runuser", "gosu", "strace", "ltrace", "time", "watch", "script", "parallel",
    "busybox", "toybox", "coreutils", "systemd-run", "at", "batch", "crontab", "socat", "ld.so", "ld-linux",
)
# One file that is many programs, chosen by the name it is started with (ls -> busybox).
_MANY_IN_ONE = frozenset({"busybox", "toybox", "coreutils"})
_FIND_WRITE = frozenset({"-delete", "-exec", "-execdir", "-ok", "-okdir", "-fprint", "-fprint0",
                         "-fprintf", "-fls"})
_GIT_BRANCH_LIST = frozenset({"--list", "-l", "-a", "--all", "-r", "--remotes", "--contains",
                              "--no-contains", "--merged", "--no-merged", "--points-at", "--show-current"})
_PACKAGE_TOOLS = frozenset({"npm", "pnpm", "yarn", "pip", "pip3", "uv", "poetry", "cargo", "go", "bun",
                            "deno", "dotnet", "mvn", "gradle"})
_PACKAGE_MUTATION = frozenset({"install", "i", "add", "remove", "rm", "uninstall", "un", "update", "upgrade",
                               "up", "ci", "link", "unlink", "init", "create", "new", "get", "prune", "dedupe",
                               "sync", "lock", "fmt", "fix", "tidy", "vendor"})
# `npm version` bumps package.json; `go version` / `cargo version` only print.
_VERSION_BUMPERS = frozenset({"npm", "pnpm", "yarn", "poetry"})
_PYTHONS = frozenset({"python", "python3", "py"})


def _writing_option(name: str, args: list[str]) -> str | None:
    """The argument that makes an otherwise read/test command write files, if any."""
    low = [a.lower() for a in args]
    if name in _PYTHONS and "-m" in low:
        index = low.index("-m")
        if index + 1 < len(args):
            # python -m pip install / python -m black ...: judge the module like the program.
            return _writing_option(low[index + 1], args[index + 2:])
        return None
    if name == "find":
        return next((a for a in low if a in _FIND_WRITE), None)
    if name in _PACKAGE_TOOLS:
        positional = [a for a in low if not a.startswith("-")]
        sub = positional[0] if positional else None
        if sub in _PACKAGE_MUTATION:
            return sub
        if sub is None and name == "yarn":
            return "yarn"                       # bare `yarn` installs
        if sub == "version" and name in _VERSION_BUMPERS:
            return "version"
        if sub == "audit" and "fix" in positional:
            return "audit fix"
        if name == "go" and sub == "mod":
            return "mod"
        return next((a for a in low if a in ("--fix", "--write")), None)
    if name == "prettier":
        return next((a for a in low if a in ("--write", "-w") or a.startswith("--write=")), None)
    if name == "eslint":
        return next((a for a in low if a == "--fix" or a.startswith("--fix=")), None)
    if name == "ruff":
        fix = next((a for a in low if a in ("--fix", "--unsafe-fixes", "--add-noqa") or a.startswith("--fix=")),
                   None)
        if fix:
            return fix
        if "format" in low and not any(a in ("--check", "--diff") for a in low):
            return "format"
        return None
    if name == "black":
        return None if any(a in ("--check", "--diff") for a in low) else "black"
    return options.tool_write(name, args)


def _git_read_writes(args: list[str]) -> str | None:
    """git_read invocations that still write: --output files, pager hooks, ref edits."""
    sub, rest = _git_subcommand(args)
    for arg in args:
        low = arg.lower()
        if low == "--output" or low.startswith("--output="):
            return arg
        # git grep -O<cmd> / --open-files-in-pager runs another program on the matches.
        if sub == "grep" and (arg.startswith("-O") or low.startswith("--open-files-in-pager")):
            return arg
    if sub == "branch" and not any(a in _GIT_BRANCH_LIST for a in rest) \
            and any(not a.startswith("-") for a in rest):
        return "branch"
    if sub == "reflog" and rest[:1] and rest[0].lower() in ("expire", "delete", "write"):
        return "reflog " + rest[0]
    return None


def execute_mode_refusal(command: ChatCommand) -> str | None:
    """Why an execute-mode chat may not run ``command`` (None: it may, under the user's policy).

    Refused: ``file_mutation`` and ``git_write`` commands, high-impact ones (publish/deploy),
    a shell or a program that starts another one in its place, an ``other`` program on the
    Self-check deny list unless it is unblocked there, inline code, and the known options that
    make a command write (``find -delete``, ``git diff --output``, ``git branch <new>``, package
    install/update, ``--fix``/``--write`` formatters, ...). Everything else is allowed, an unknown
    program included. A name with a version is judged as the program it stands for
    (``python3.12`` as ``python``). The answer is a short English reason for the refusal result.
    """
    try:
        name = _base().canonical_name(command.program)
    except Exception:
        return "the program could not be identified"
    args = list(command.args)
    plain = options.plain_name(name)
    category, high_impact = command.category, command.high_impact
    if plain != name and category == "other":
        category, high_impact = classify(plain, args)
    if category not in EXECUTE_CATEGORIES:
        return f"a {category} command changes files or git state; execute mode does not change source"
    if high_impact:
        return "a high-impact command is not allowed in execute mode"
    if name in _STAND_INS or plain in _STAND_INS or name.startswith("git-"):
        return f"'{command.program}' runs another program in its place; run that program itself"
    hit = None
    if category == "git_read":
        hit = _git_read_writes(args)
    elif category == "other":
        if not _base().denied_now().isdisjoint((name, plain)):
            return f"'{command.program}' is on the refused-program list of this server"
        if any(a.lower() in ("publish", "deploy") for a in args):
            return "a high-impact command is not allowed in execute mode"
        hit = next((a for a in args if a.lower().split("=", 1)[0] in ("--fix", "--write")), None)
    hit = hit or _writing_option(plain, args)
    if hit:
        return f"'{hit}' writes files; execute mode does not change source"
    try:
        _check_execute_args(name, args)
    except CommandPolicyError as exc:
        return exc.message
    return None


def resolved_refusal(command: ChatCommand, resolved) -> str | None:
    """Why an execute-mode chat may not run the file :func:`resolve` found for ``command`` (None: it may).

    A link or an alias is judged by the names of the file it was found as and of the real file at its end, with the
    same rules as the requested name. A file that is many programs in one (busybox) does what the name it was found
    under says, so only that name counts."""
    if resolved.origin == "known_launcher_adapter":
        return None         # npm/pnpm/yarn started through node: the requested name was judged
    base = _base()
    try:
        requested = base.canonical_name(command.program)
        found = base.canonical_name(Path(resolved.executable).name)
        real = base.canonical_name(Path(resolved.target or resolved.executable).name)
    except base.PolicyError:
        return "the program could not be identified"
    names = [found] if options.plain_name(real) in _MANY_IN_ONE else [found, real]
    args = list(command.args)
    for name in dict.fromkeys(names):
        if name == requested:
            continue
        reason = execute_mode_refusal(
            ChatCommand(name, command.args, command.cwd, command.timeout_seconds, *classify(name, args)))
        if reason:
            return f"'{command.program}' leads to '{name}': {reason}"
    return None


def execute_mode_view() -> dict:
    """What the System screen adds to the Self-check deny list about execute mode, from the rules above.

    ``execute_groups``: the names refused in execute mode only, without those already on the list. ``execute_marks``:
    the listed names execute mode treats its own way: ``always_blocked`` (refused although unblocked), ``read_only``
    (git: its reads run) and ``always_runs`` (runs although blocked)."""
    listed = _base().DENIED
    kinds = {"file_mutation": "always_blocked", "git_read": "read_only", "test_build": "always_runs",
             "read": "always_runs"}
    marks = {name: kinds.get(classify(name, [])[0]) for name in sorted(listed)}
    return {
        "execute_groups": [
            {"id": "execute_files", "names": [name for name in _FILE_CHANGERS if name not in listed]},
            {"id": "execute_run", "names": [name for name in _STAND_INS if name not in listed]},
        ],
        "execute_marks": {name: mark for name, mark in marks.items() if mark},
    }


def may_change_files(command: ChatCommand) -> bool:
    """Whether the worktree is compared around ``command`` to find what it changed.

    Only a ``read`` / ``git_read`` command without a writing option is known not to
    change files; comparing the whole worktree twice for a ``git status`` would only
    slow it down. Everything else (tests and builds included) is compared.
    """
    try:
        return command.category not in ("read", "git_read") or execute_mode_refusal(command) is not None
    except Exception:
        return True


def resolve(command: ChatCommand, worktree: Path, execute: bool = False):
    """Filesystem half: (resolved executable, absolute cwd, controlled PATH).

    ``execute`` as in :func:`validate_request`; such a caller then also asks :func:`resolved_refusal`."""
    base = _base()
    try:
        cwd = base.validate_cwd(worktree, command.cwd)
        path_value, _ = base.controlled_path(worktree)
        resolved = base.resolve_command(command.program, list(command.args), worktree, path_value,
                                        denied=_denied(execute), deny_git_helpers=False)
    except base.PolicyError as exc:
        raise CommandPolicyError(_code(exc.code)) from exc
    return resolved, cwd, path_value


def environment(path_value: str, runtime: Path) -> dict[str, str]:
    """The self-check scrubbed environment plus prompt-free git."""
    env = _base().scrubbed_env(path_value, runtime)
    env["GIT_TERMINAL_PROMPT"] = "0"
    return env


def display(program: str, args: list[str]) -> str:
    """The full command on one line, exactly as executed (never abbreviated)."""
    return " ".join(shlex.quote(str(part)) for part in [program, *args])
