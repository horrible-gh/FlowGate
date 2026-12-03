"""Policy for advisory TR self-check commands.  No command string is parsed."""
from __future__ import annotations

import logging
import os
import re
import shutil
import stat as _stat
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger(__name__)

POLICY_VERSION = "tr-selfcheck-v2"
OPERATORS = frozenset({"|", "||", "&&", ";", ">", ">>", "<", "&"})
# The programs refused by name, in the groups the System > AI run screen shows them in. A program
# that is not listed here is not refused by name (it only has to be found and pass the argument
# rules below).
DENY_GROUPS: dict[str, tuple[str, ...]] = {
    "shell": ("cmd", "command", "powershell", "pwsh", "bash", "sh", "zsh", "fish", "wsl"),
    "vcs": ("git", "gh", "hub", "svn", "hg", "fossil"),
    "network": ("curl", "wget", "ssh", "scp", "sftp", "nc", "ncat", "netcat", "telnet", "ftp"),
    "container": ("docker", "podman", "kubectl", "helm", "vagrant", "virsh", "qemu", "vboxmanage"),
    "files": ("rm", "rmdir", "del", "erase", "mv", "move", "chmod", "chown", "chgrp", "attrib", "icacls"),
    "privilege": ("sudo", "su", "runas", "doas", "pkexec"),
    "process": ("kill", "killall", "pkill", "taskkill", "sc", "systemctl", "service", "shutdown", "reboot", "poweroff"),
    "packages": ("apt", "apt-get", "dnf", "yum", "pacman", "brew", "choco", "winget", "scoop"),
    "windows": ("reg", "regedit", "schtasks", "wmic", "mshta", "rundll32", "regsvr32", "certutil", "bitsadmin",
                "cscript", "wscript", "msiexec", "installutil"),
    "launch": ("start", "open", "xargs", "env", "eval", "exec"),
    "instant": ("npx", "pnpx", "pipx", "uvx", "corepack", "bunx"),
    "build": ("make", "just", "task"),
}
DENIED = frozenset(name for names in DENY_GROUPS.values() for name in names)
# Groups nobody can unblock: a shell, a privilege tool or a program that runs another program in
# its place would run anything, whatever else stays on the list.
LOCKED_GROUPS = ("shell", "privilege", "launch")
LOCKED = frozenset(name for group in LOCKED_GROUPS for name in DENY_GROUPS[group])
UNBLOCKABLE = DENIED - LOCKED
# Unblocked, these fetch a package from the network and run it; the screen marks them.
FETCH_AND_RUN = DENY_GROUPS["instant"]
UNBLOCKED_KEY = "selfcheck_unblocked"
INTERPRETERS = {
    "python": {"-c"}, "python3": {"-c"}, "py": {"-c"},
    "node": {"-e", "--eval", "-p", "--print"},
    "perl": {"-e"}, "ruby": {"-e"}, "php": {"-r"},
}
HOST_KEYS = ("SYSTEMROOT", "WINDIR", "PATHEXT", "LANG", "LC_ALL", "LC_CTYPE", "JAVA_HOME", "DOTNET_ROOT", "GOROOT")
# Names the callers set themselves after scrubbed_env(): the chat command environment()
# (interaction/chat/session|runtime/command_policy.py) sets GIT_TERMINAL_PROMPT=0 and the Self-check
# run sets proof.MARKER_ENV. A registered variable with one of these names, in any letter case, is
# left out so the caller's value is the only spelling (names are case-insensitive on Windows).
CALLER_KEYS = ("GIT_TERMINAL_PROMPT", "FG_SELFCHECK_RUN_ID")

# the host-wide resource cap. Every Self-check run of a host
# (same instance_registry.node_key) reserves R logical processors (at least 1, whatever the
# program), the active and protected runs' reservations never sum above the cap, and the run's
# whole process tree is limited to its R processors by the operating system (executor).
#   cap            min(HOST_LIMIT_ENV or HOST_LIMIT_DEFAULT, logical processors of this server)
#   serial reserve what a parallel share (the part above 1) must leave free, inside the cap
#   share          the request's parallel_share, default 1, at most SHARE_MAX (lowered to the cap)
HOST_LIMIT_DEFAULT = 4
SERIAL_RESERVE_DEFAULT = 1
SHARE_DEFAULT = 1
SHARE_MAX = 64
HOST_LIMIT_ENV = "FLOWGATE_SELFCHECK_HOST_LIMIT"
SERIAL_RESERVE_ENV = "FLOWGATE_SELFCHECK_SERIAL_RESERVE"
# The run's worker slot pool (D 3.5 (3)): a directory inside the run's own runtime folder holding
# R slot files, named to every process of the run through its environment. Read by
# server/tests/conftest.py; any other program ignores them.
SLOT_DIR_ENV = "FLOWGATE_SELFCHECK_SLOT_DIR"
SLOTS_ENV = "FLOWGATE_SELFCHECK_SLOTS"
SLOT_ENV_KEYS = (SLOT_DIR_ENV, SLOTS_ENV)


class PolicyError(ValueError):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class ResolvedCommand:
    executable: str
    argv_prefix: tuple[str, ...]
    name: str
    origin: str
    path: str
    # The real file ``executable`` led to when it was checked (links followed). A stored command that
    # runs later (a queued Self-check run) runs only if its path still leads there (``confirm_target``).
    target: str = ""
    # ``(st_dev, st_ino)`` of ``target`` when it was checked. The Self-check spawn runs this very file
    # (``executor.ExecTarget``): the process starts from the checked file, not from a path the
    # operating system resolves again at the spawn.
    target_id: tuple[int, int] | None = None


def validate_program(program: str) -> str:
    if not isinstance(program, str) or not program or program in (".", ".."):
        raise PolicyError("selfcheck_invalid_program")
    if any(ord(c) < 32 or ord(c) == 127 for c in program):
        raise PolicyError("selfcheck_invalid_program")
    if "/" in program or "\\" in program or ":" in program or Path(program).is_absolute():
        raise PolicyError("selfcheck_invalid_program")
    return program


def unblocked() -> frozenset[str]:
    """The names of DENIED an administrator unblocked on the System > AI run screen (none by
    default). A locked or unknown name in the saved row is ignored, so the row can never open
    more than the screen may."""
    from flowgate.account.settings.system import runtime_values
    raw = runtime_values.stored_text(UNBLOCKED_KEY)
    if not raw:
        return frozenset()
    return frozenset(part.strip().lower() for part in raw.split(",")) & UNBLOCKABLE


def denied_now() -> frozenset[str]:
    """The names refused right now: DENIED without the unblocked ones."""
    return DENIED - unblocked()


def canonical_name(program: str) -> str:
    name = validate_program(program).lower()
    if os.name == "nt":
        for suffix in (".exe", ".com", ".cmd", ".bat", ".ps1"):
            if name.endswith(suffix):
                return name[:-len(suffix)]
    return name


def validate_args(program: str, args: list[str]) -> None:
    if not isinstance(args, list) or len(args) > 256 or any(
        not isinstance(a, str) or len(a) > 8192 or "\0" in a for a in args
    ):
        raise PolicyError("selfcheck_invalid_args")
    if any(a in OPERATORS for a in args):
        raise PolicyError("selfcheck_shell_operator")
    name = canonical_name(program)
    flags = INTERPRETERS.get(name, set())
    for arg in args:
        if arg == "--":
            break
        if arg in flags or (name == "deno" and arg == "eval"):
            raise PolicyError("selfcheck_inline_execution")
        # Python -cX and node --eval=X are still inline execution.
        if name in {"python", "python3", "py"} and re.match(r"^-[A-Za-z]*c(?:$|.+)", arg):
            raise PolicyError("selfcheck_inline_execution")
        if name == "node" and (arg.startswith(("--eval=", "--print=", "-e", "-p"))):
            raise PolicyError("selfcheck_inline_execution")
        if name in {"perl", "ruby"} and arg.startswith("-e"):
            raise PolicyError("selfcheck_inline_execution")
        if name == "php" and arg.startswith("-r"):
            raise PolicyError("selfcheck_inline_execution")
    low = [a.lower() for a in args]
    if name in {"npm", "pnpm", "yarn", "pip", "pip3", "cargo", "poetry", "mvn", "gradle", "dotnet", "go"}:
        if any(a in {"publish", "deploy", "login", "logout", "token", "auth", "whoami", "config"} for a in low):
            raise PolicyError("selfcheck_package_mutation")
        if any(a in {"-g", "--global", "--user", "--break-system-packages", "--prefix", "--root", "--target", "--isolated", "exec", "dlx"} for a in low):
            raise PolicyError("selfcheck_package_mutation")


def validate_cwd(worktree: Path, cwd: str) -> Path:
    if not isinstance(cwd, str) or not cwd or "\0" in cwd or Path(cwd).is_absolute() or re.match(r"^[A-Za-z]:", cwd):
        raise PolicyError("selfcheck_invalid_cwd")
    root = worktree.resolve(strict=True)
    try:
        target = (root / cwd).resolve(strict=True)
    except OSError as exc:
        raise PolicyError("selfcheck_invalid_cwd") from exc
    if target != root and root not in target.parents or not target.is_dir():
        raise PolicyError("selfcheck_invalid_cwd")
    return target


def registered_dirs() -> list[str]:
    """The folders registered on the System settings PATH screen, in their saved order.

    Read on each call so an edit applies to the next command. When the store is not ready or
    the query fails there are none (one warning line), as ``process_runner._registered_env``.
    """
    try:
        from flowgate.workspace.project.repository import system_paths

        return list(system_paths.list_dirs() or [])
    except Exception as exc:
        logger.warning("controlled PATH: registered PATH folders unavailable, using defaults only (%s)",
                       type(exc).__name__)
        return []


def _path_entry(*forms: Path) -> Path | None:
    """The first of ``forms`` that is one PATH entry (its text holds no ``os.pathsep``)."""
    for form in forms:
        if os.pathsep not in str(form):
            return form
    return None


def controlled_path(worktree: Path, host_path: str | None = None) -> tuple[str, list[Path]]:
    """The PATH a Self-check / chat / spec run command is resolved and run with.

    Order: the registered PATH folders (saved order) -> the worktree's ``.venv`` / ``venv`` /
    ``node_modules/.bin`` -> ``host_path`` (the server PATH when None). A folder appears once,
    at its first place; folders are compared by their resolved path. A registered folder must
    be an absolute path to an existing directory and may lie outside the worktree; the worktree
    folders found automatically must still resolve inside it.

    Each folder must stay one PATH entry. A registered folder goes in as registered (the System
    settings screen refuses ``os.pathsep`` in it), not as its resolved path: a link whose target
    name holds ``os.pathsep`` would otherwise split into several entries. The other folders keep
    their resolved path and fall back to the path they were given when the resolved one would
    split; a folder neither form can express is left out.
    """
    root = worktree.resolve(strict=True)
    safe: list[Path] = []
    seen: set[Path] = set()

    def keep(resolved: Path, *forms: Path) -> None:
        entry = _path_entry(*forms)
        if entry is not None and resolved not in seen:
            seen.add(resolved)
            safe.append(entry)

    for raw in registered_dirs():
        if not isinstance(raw, str) or not raw or "\0" in raw or not Path(raw).is_absolute():
            continue
        try:
            registered = Path(raw)
            resolved = registered.resolve(strict=True)
            if resolved.is_dir():
                keep(resolved, registered)
        except (OSError, ValueError):
            pass
    folders = [root / name / ("Scripts" if os.name == "nt" else "bin") for name in (".venv", "venv")]
    folders.append(root / "node_modules" / ".bin")
    for folder in folders:
        try:
            resolved = folder.resolve(strict=True)
            if resolved.is_dir() and (resolved == root or root in resolved.parents):
                keep(resolved, resolved, folder)
        except OSError:
            pass
    for raw in (host_path if host_path is not None else os.environ.get("PATH", "")).split(os.pathsep):
        if not raw or not Path(raw).is_absolute():
            continue
        try:
            resolved = Path(raw).resolve(strict=True)
            if resolved.is_dir():
                keep(resolved, resolved, Path(raw))
        except OSError:
            pass
    return os.pathsep.join(map(str, safe)), safe


def resolve_command(program: str, args: list[str], worktree: Path, path_value: str,
                    denied: frozenset | None = None, deny_git_helpers: bool = True) -> ResolvedCommand:
    # ``denied``/``deny_git_helpers`` let the chat
    # command policy reuse this exact resolution (argv checks, PATH control, launcher
    # adapter) with its own deny list. The default is the Self-check policy: DENIED without
    # the names unblocked on the System > AI run screen.
    if denied is None:
        denied = denied_now()
    name = canonical_name(program)
    if name in denied or (deny_git_helpers and name.startswith("git-")):
        raise PolicyError("selfcheck_program_denied")
    validate_args(program, args)
    resolved = shutil.which(program, path=path_value)
    if not resolved:
        raise PolicyError("selfcheck_executable_not_found")
    # The program runs from the path PATH found it at (made absolute, links not followed): a venv
    # ``python3`` is a link to the base interpreter and uses the venv's packages only when started
    # through the venv path. The deny list still sees every name it goes by: the requested one
    # (above), the found file's and the real file's at the end of its links.
    found = Path(os.path.abspath(resolved))
    real = found.resolve(strict=True)
    for seen in (found.name, real.name):
        seen_name = canonical_name(seen)
        if seen_name in denied or (deny_git_helpers and seen_name.startswith("git-")):
            raise PolicyError("selfcheck_program_denied")
    real_id = _checked_file(real)
    suffix = real.suffix.lower()
    if suffix in {".cmd", ".bat", ".ps1"}:
        if os.name != "nt" or program.lower() not in {"npm", "pnpm", "yarn"} or suffix != ".cmd":
            raise PolicyError("selfcheck_launcher_unsupported")
        launcher_file = {"npm": "npm-cli.js", "pnpm": "pnpm.cjs", "yarn": "yarn.js"}[name]
        expected_root = (real.parent / "node_modules" / name).resolve()
        launcher = (expected_root / "bin" / launcher_file).resolve()
        if not launcher.is_file() or expected_root not in launcher.parents:
            raise PolicyError("selfcheck_launcher_unsupported")
        node_path = shutil.which("node", path=path_value)
        if not node_path:
            raise PolicyError("selfcheck_launcher_unsupported")
        node = Path(node_path).resolve(strict=True)
        if not node.is_file() or node.suffix.lower() != ".exe" or node.stem.lower() != "node":
            raise PolicyError("selfcheck_launcher_unsupported")
        return ResolvedCommand(str(node), (str(launcher),), name, "known_launcher_adapter", path_value, str(node),
                               _checked_file(node))
    if os.name == "nt" and suffix not in {".exe", ".com"}:
        raise PolicyError("selfcheck_launcher_unsupported")
    root = worktree.resolve(strict=True)
    origin = "project_local" if any(root == p or root in p.parents for p in (found, real)) else "host_path"
    return ResolvedCommand(str(found), (), name, origin, path_value, str(real), real_id)


def _checked_file(real: Path) -> tuple[int, int]:
    """``(st_dev, st_ino)`` of the real file just checked. The file itself must be a regular file
    (``lstat``: a link put in its place after its name was checked is refused, not followed)."""
    try:
        info = os.lstat(real)
    except OSError as exc:
        raise PolicyError("selfcheck_executable_not_found") from exc
    if not _stat.S_ISREG(info.st_mode):
        raise PolicyError("selfcheck_executable_not_found")
    return info.st_dev, info.st_ino


def _same_file(path: Path, target_id) -> bool:
    try:
        info = os.lstat(path)
    except OSError:
        return False
    return _stat.S_ISREG(info.st_mode) and (info.st_dev, info.st_ino) == tuple(target_id)


def confirm_target(command: ResolvedCommand, denied: frozenset | None = None,
                   deny_git_helpers: bool = True) -> None:
    """Refuse a stored command whose executable path no longer leads to the real file that was
    checked (``command.target``). A queued Self-check run starts minutes after
    ``resolve_command`` and the operating system follows the links of the found path only at the
    spawn, so a link retargeted while the run waited would run a file the deny list never saw.
    A changed target is refused: ``selfcheck_program_denied`` when the file it leads to now goes
    by a refused name, ``selfcheck_executable_not_found`` otherwise (the checked file is no longer
    what the path runs). An unchanged target is not checked again: its names were checked.
    With ``command.target_id`` the target must also still be the very file that was checked (same
    device and inode): a file replaced in its place is refused like a changed link.

    This is the check before the wait ends. The spawn itself (``executor.spawn`` with
    ``executor.ExecTarget``) starts the process from the checked file, so a change made after this
    check is refused there (``executor.TargetChanged``) instead of being run."""
    try:
        real = Path(command.executable).resolve(strict=True)
    except OSError as exc:
        raise PolicyError("selfcheck_executable_not_found") from exc
    if command.target and str(real) == command.target and real.is_file() and (
            command.target_id is None or _same_file(real, command.target_id)):
        return
    if denied is None:
        denied = denied_now()
    try:
        seen = canonical_name(real.name)
    except PolicyError:
        seen = ""
    if seen and (seen in denied or (deny_git_helpers and seen.startswith("git-"))):
        raise PolicyError("selfcheck_program_denied")
    raise PolicyError("selfcheck_executable_not_found")


def processor_ids() -> list[int]:
    """The logical processors this server may run on, lowest first, inside the first processor
    group on Windows (a Job's affinity is one group's mask). Empty when it cannot be read."""
    if os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.GetCurrentProcess.restype = wintypes.HANDLE
            kernel32.GetProcessAffinityMask.argtypes = [wintypes.HANDLE, ctypes.POINTER(ctypes.c_size_t),
                                                        ctypes.POINTER(ctypes.c_size_t)]
            kernel32.GetProcessAffinityMask.restype = wintypes.BOOL
            process_mask, system_mask = ctypes.c_size_t(), ctypes.c_size_t()
            if not kernel32.GetProcessAffinityMask(kernel32.GetCurrentProcess(), ctypes.byref(process_mask),
                                                   ctypes.byref(system_mask)):
                return []
            mask = process_mask.value
            return [bit for bit in range(ctypes.sizeof(ctypes.c_size_t) * 8) if mask >> bit & 1]
        except Exception:
            return []
    try:
        return sorted(os.sched_getaffinity(0))
    except (AttributeError, OSError):
        count = os.cpu_count() or 0
        return list(range(count))


def _env_int(name: str, host: dict | None) -> int | None:
    raw = (os.environ if host is None else host).get(name)
    try:
        return int(str(raw).strip()) if raw not in (None, "") else None
    except ValueError:
        return None


def _saved(key: str) -> int | None:
    from flowgate.account.settings.system import runtime_values
    return runtime_values.stored_int(key)


def host_capacity(host: dict[str, str] | None = None) -> tuple[int, int]:
    """``(cap, serial reserve)`` of this host. A configured cap above the logical processor count
    is the processor count (D 3.5 (1)); the reserve stays inside the cap."""
    processors = len(processor_ids()) or 1
    if host is None:
        # F127-3: the cap is the Self-check command line's concurrency x CPU (System > Command
        # execution), within the processors; an old selfcheck_host_limit / FLOWGATE_SELFCHECK_HOST_LIMIT
        # only stands in for the line's concurrency while none is saved (command_limits.limits).
        from flowgate.infra.process import command_limits
        line = command_limits.limits(command_limits.SELFCHECK)
        cap = command_limits.selfcheck_pool(line.cpu, line.concurrency, processors)
    else:
        # An explicit ``host`` mapping is a caller naming its own values.
        configured = _env_int(HOST_LIMIT_ENV, host)
        cap = max(1, min(configured if configured and configured > 0 else HOST_LIMIT_DEFAULT, processors))
    reserve = None if host is not None else _saved("selfcheck_serial_reserve")
    reserve = _env_int(SERIAL_RESERVE_ENV, host) if reserve is None else reserve
    reserve = SERIAL_RESERVE_DEFAULT if reserve is None else reserve
    return cap, max(0, min(reserve, cap - 1))


def validate_share(value) -> int:
    """The request's ``parallel_share``: omitted = SHARE_DEFAULT, else an integer 1..SHARE_MAX.
    Not tied to the program: a pytest run and a type check asking the same share are equal."""
    if value is None:
        return SHARE_DEFAULT
    if not isinstance(value, int) or isinstance(value, bool) or not 1 <= value <= SHARE_MAX:
        raise PolicyError("selfcheck_invalid_share")
    return value


def slot_pool_env(run_root: Path, slots: int) -> dict[str, str]:
    """Create the run's worker slot pool (``slot-0`` .. ``slot-<R-1>``) inside its runtime folder
    and return the two variables that name it. The files are only lock targets."""
    if not isinstance(slots, int) or isinstance(slots, bool) or slots < 1:
        raise PolicyError("selfcheck_invalid_share")
    pool = run_root / "slots"
    pool.mkdir(parents=True, exist_ok=True)
    for index in range(slots):
        (pool / f"slot-{index}").touch(exist_ok=True)
    return {SLOT_DIR_ENV: str(pool), SLOTS_ENV: str(slots)}


def registered_variables() -> dict[str, str]:
    """The variables registered on the System settings Variables tab, server-secret names
    (process_runner's child_env rule) and values a child process cannot carry left out.
    Read on each call so an edit applies to the next run; empty when the lookup fails."""
    try:
        from flowgate.infra.process.process_runner import _is_server_secret
        from flowgate.workspace.project.repository import env_vars
        values = dict(env_vars.get_all_as_map() or {})
    except Exception:
        return {}
    return {key: value for key, value in values.items()
            if isinstance(key, str) and isinstance(value, str) and key and "=" not in key
            and "\0" not in key and "\0" not in value and not _is_server_secret(key.upper())}


def scrubbed_env(path_value: str, run_root: Path, host: dict[str, str] | None = None) -> dict[str, str]:
    # Without an explicit ``host`` the registered variables are applied over the inherited
    # HOST_KEYS (one spelling per upper-cased name); the isolation keys set below always win and
    # neither they nor CALLER_KEYS take a registered value in any spelling.
    registered = registered_variables() if host is None else {}
    host = os.environ if host is None else host
    env = {key: host[key] for key in HOST_KEYS if key in host and len(host[key]) < 4096 and "\0" not in host[key]}
    folders = {name: run_root / name for name in ("home", "tmp", "cache", "config", "data", "bin")}
    for folder in folders.values():
        folder.mkdir(parents=True, exist_ok=True)
    fixed = {"PATH": path_value, "HOME": str(folders["home"]), "USERPROFILE": str(folders["home"]),
        "APPDATA": str(folders["config"]), "LOCALAPPDATA": str(folders["data"]),
        "XDG_CACHE_HOME": str(folders["cache"]), "XDG_CONFIG_HOME": str(folders["config"]),
        "XDG_DATA_HOME": str(folders["data"]), "TMP": str(folders["tmp"]), "TEMP": str(folders["tmp"]),
        "TMPDIR": str(folders["tmp"]), "PIP_CACHE_DIR": str(folders["cache"] / "pip"),
        "NPM_CONFIG_CACHE": str(folders["cache"] / "npm"), "GOBIN": str(folders["bin"]),
        "PIP_REQUIRE_VIRTUALENV": "1"}
    fixed_names = {key.upper() for key in fixed} | {key.upper() for key in CALLER_KEYS}
    applied: dict[str, tuple[str, str]] = {}
    for key, value in registered.items():
        if key.upper() not in fixed_names:
            applied[key.upper()] = (key, value)
    env = {key: value for key, value in env.items() if key.upper() not in applied}
    env.update(applied.values())
    env.update(fixed)
    return env
