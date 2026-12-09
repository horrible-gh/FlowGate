"""The confinement of a command a text-answer evaluation target has the server run (F155-19).

    python -I -X utf8 target_sandbox.py <evaluation folder> <runtime folder> -- -m unittest [args...]
    python -I -X utf8 target_sandbox.py <evaluation folder> <runtime folder> -- <script>.py [args...]

Standard library only: it runs in a child interpreter started with ``-I`` (no PYTHON* variables,
no user site, not the server's folders on sys.path). Before the target's code runs, an audit hook
(PEP 578) is installed for the rest of the process. From then on:
- files are read only in the evaluation folder (never checks/), the runtime folder (its HOME and
  temp) and the Python standard library / site-packages; they are written only in the evaluation
  folder (never in checks/, instruction.md or expected-constraints.json) and the runtime folder.
  Paths are resolved through existing symlinks; links cannot be made; the FlowGate server folder is
  never readable;
- starting processes, signalling other processes, the network, ctypes/cffi, tracing and the
  gc inspection that could reach the hook are refused.
The hook is reachable from no name the target's code can see and decides only with immutable
values and builtins captured before that code runs, so patching modules does not change it.
It is an in-process guard, not an OS boundary: the server runs target commands only in evaluations
whose target and judge it trusts (``service._trusted_target_commands``).
"""
import os
import sys

USAGE = ("usage: target_sandbox.py <evaluation folder> <runtime folder> -- "
         "(-m unittest [args...] | <script>.py [args...])")
PROTECTED = ("checks", "instruction.md", "expected-constraints.json")   # never written
HIDDEN = ("checks",)                                                  # never read either
BLOCKED_EVENTS = frozenset({
    "os.system", "os.exec", "os.spawn", "os.posix_spawn", "os.fork", "os.forkpty", "os.startfile",
    "os.kill", "os.killpg", "os.symlink", "os.link", "os.add_dll_directory", "pty.spawn",
    "signal.pthread_kill", "subprocess.Popen", "resource.setrlimit", "resource.prlimit",
    "gc.get_objects", "gc.get_referrers", "gc.get_referents", "sys._current_frames",
    "sys.settrace", "sys.setprofile", "sys.monitoring.register_callback", "webbrowser.open",
})
BLOCKED_PREFIXES = ("ctypes.", "_winapi.", "winreg.", "_posixsubprocess.", "subprocess.")
BLOCKED_IMPORTS = frozenset({"ctypes", "_ctypes", "cffi", "_cffi_backend", "_posixsubprocess"})
# event: (positions of the paths it writes, positions of its dir_fd arguments)
WRITE_EVENTS = {
    "os.remove": ((0,), (1,)), "os.rmdir": ((0,), (1,)), "os.mkdir": ((0,), (2,)),
    "os.rename": ((0, 1), (2, 3)), "os.chmod": ((0,), (2,)), "os.chown": ((0,), (3,)),
    "os.utime": ((0,), (3,)), "os.truncate": ((0,), ()), "os.chflags": ((0,), ()),
    "os.lchflags": ((0,), ()), "os.setxattr": ((0,), ()), "os.removexattr": ((0,), ()),
    "os.mkfifo": ((0,), (2,)), "os.mknod": ((0,), (3,)), "shutil.rmtree": ((0,), (1,)),
    "shutil.chown": ((0,), ()), "shutil.move": ((0, 1), ()), "shutil.copyfile": ((1,), ()),
    "shutil.copymode": ((1,), ()), "shutil.copystat": ((1,), ()), "shutil.copytree": ((1,), ()),
    "shutil.make_archive": ((0,), ()), "shutil.unpack_archive": ((1,), ()),
    "tempfile.mkstemp": ((0,), ()), "tempfile.mkdtemp": ((0,), ()),
}
# event: positions of the paths it reads
READ_EVENTS = {
    "os.listdir": (0,), "os.scandir": (0,), "os.chdir": (0,), "os.getxattr": (0,), "os.listxattr": (0,),
    "shutil.copyfile": (0,), "shutil.copymode": (0,), "shutil.copystat": (0,), "shutil.copytree": (0,),
    "shutil.unpack_archive": (0,),
}


def _resolver():
    """real(path): the absolute path with every existing symlink resolved (None when it cannot be
    told). Only builtins captured here are used, so later patching cannot change the answer."""
    getcwd, os_error = os.getcwd, OSError
    if os.name == "nt":
        import nt
        full, final, range_ = nt._getfullpathname, nt._getfinalpathname, range

        def plain(path):
            if path.startswith("\\\\?\\UNC\\"):
                return "\\\\" + path[8:]
            return path[4:] if path.startswith("\\\\?\\") else path

        def real(path):
            path, rest = full(path), ""
            for _ in range_(256):
                try:
                    return (plain(final(path)) + rest).casefold()
                except os_error:
                    head, sep, tail = path.rpartition("\\")
                    if not sep or not tail:
                        return None
                    rest, path = "\\" + tail + rest, head + "\\" if head.endswith(":") else head
            return None

        return real, "\\"

    lstat, readlink = os.lstat, os.readlink

    def real(path):
        if not path.startswith("/"):
            path = getcwd() + "/" + path
        pending = [part for part in path.split("/") if part and part != "."]
        pending.reverse()
        parts, hops = [], 0
        while pending:
            part = pending.pop()
            if part == "..":
                if parts:
                    parts.pop()
                continue
            parts.append(part)
            candidate = "/" + "/".join(parts)
            try:
                mode = lstat(candidate).st_mode
            except os_error:
                continue
            if mode & 0o170000 == 0o120000:
                hops += 1
                if hops > 64:
                    return None
                link = readlink(candidate)
                parts.pop()
                if link.startswith("/"):
                    parts = []
                extra = [item for item in link.split("/") if item and item != "."]
                extra.reverse()
                pending.extend(extra)
        return "/" + "/".join(parts)

    return real, "/"


def _python_dirs() -> list[str]:
    """The folders the interpreter itself reads: standard library, lib-dynload, site-packages."""
    import site
    import sysconfig
    paths = sysconfig.get_paths()
    found = [paths[name] for name in ("stdlib", "platstdlib", "purelib", "platlib") if paths.get(name)]
    found.append(os.path.dirname(os.__file__))
    try:
        found.extend(site.getsitepackages())
    except AttributeError:
        pass
    found.extend(entry for entry in sys.path if entry and (
        entry.endswith(".zip") or os.path.basename(entry) in ("lib-dynload", "site-packages", "dist-packages")))
    return found


def _install(workspace: str, runtime: str) -> None:
    real, sep = _resolver()
    # Everything the hook uses is a local of this call: target code that reaches this module's
    # globals (through frames) or patches builtins changes nothing the hook reads.
    isinstance_, type_, str_, bytes_, int_, bool_ = isinstance, type, str, bytes, int, bool
    len_, tuple_, refuse, import_error = len, tuple, PermissionError, ImportError
    copy_str, decode = str.__getitem__, bytes.decode
    full_slice, encoding, fspath, devnull = slice(None), sys.getfilesystemencoding(), os.fspath, os.devnull
    blocked_events, blocked_prefixes, blocked_imports = BLOCKED_EVENTS, BLOCKED_PREFIXES, BLOCKED_IMPORTS
    write_events = {event: spec for event, spec in WRITE_EVENTS.items()}
    read_events = {event: spec for event, spec in READ_EVENTS.items()}
    socket_address_events = ("socket.bind", "socket.connect", "socket.sendto", "socket.sendmsg")
    af_unix = getattr(__import__("socket"), "AF_UNIX", None)
    import pathlib
    path_types = tuple({pathlib.PurePath, pathlib.Path, pathlib.PurePosixPath, pathlib.PureWindowsPath,
                        type(pathlib.Path())})
    write_flags = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND

    def resolved(items):
        out = []
        for item in items:
            value = real(item)
            if value is not None:
                out.append(value.rstrip(sep) or sep)
        return tuple(out)

    roots_write = resolved([workspace, runtime])
    protected = resolved([os.path.join(workspace, name) for name in PROTECTED])
    hidden = resolved([os.path.join(workspace, name) for name in HIDDEN])
    server = resolved([os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.realpath(__file__)))))])
    python = resolved(_python_dirs())

    def under(path, roots, strict=False):
        for root in roots:
            if path == root:
                if not strict:
                    return True
            elif path.startswith(root if root.endswith(sep) else root + sep):
                return True
        return False

    python_in_server = tuple(root for root in python if under(root, server))

    def is_path_type(value):
        for kind in path_types:
            if value is kind:
                return True
        return False

    def text(path):
        """The path as an exact str, or None when it is not a plain path."""
        if path is None:
            return "."
        if isinstance_(path, str_):
            return copy_str(path, full_slice)
        if isinstance_(path, bytes_):
            return decode(path, encoding, "surrogateescape")
        if is_path_type(type_(path)):
            value = fspath(path)
            return copy_str(value, full_slice) if isinstance_(value, str_) else None
        return None

    def allowed(path, write):
        if isinstance_(path, int_) and not isinstance_(path, bool_):
            return True  # an open descriptor: it was checked when it was opened
        value = text(path)
        if value is None or "\0" in value:
            return False
        if value == devnull:
            return True
        value = real(value)
        if value is None or under(value, hidden) or (write and under(value, protected)):
            return False
        if under(value, roots_write, strict=write):
            return True
        if write:
            return False
        # The server folder stays closed even where a Python folder holds it (an installed server);
        # a virtualenv inside the server folder is still readable as the interpreter's own.
        if under(value, python_in_server):
            return True
        return not under(value, server) and under(value, python)

    def hook(event, args):
        if not isinstance_(event, str_):
            return
        event = copy_str(event, full_slice)
        if event in blocked_events or event.startswith(blocked_prefixes):
            raise refuse(f"evaluation sandbox: {event} is not allowed")
        args = tuple_(args)
        count = len_(args)
        if event == "open":
            path, mode, flags = (args + (None, None, None))[:3]
            write = isinstance_(flags, int_) and (flags & write_flags) != 0
            if not write and isinstance_(mode, str_):
                for char in "wax+":
                    if char in mode:
                        write = True
            if not allowed(path, write):
                raise refuse(f"evaluation sandbox: {'writing' if write else 'reading'} {path!r} is not allowed")
        elif event.startswith("socket."):
            # Only local Unix sockets inside the allowed folders (asyncio's self-pipe): no network.
            if event == "socket.__new__":
                ok = af_unix is not None and count > 1 and isinstance_(args[1], int_) and args[1] == af_unix
            elif event in socket_address_events:
                address = args[1] if count > 1 else None
                ok = (isinstance_(address, str_) or isinstance_(address, bytes_)) and allowed(
                    address, event == "socket.bind")
            else:
                ok = False
            if not ok:
                raise refuse(f"evaluation sandbox: {event} is not allowed")
        elif event == "import":
            if count and isinstance_(args[0], str_) and copy_str(args[0], full_slice) in blocked_imports:
                raise import_error(f"evaluation sandbox: importing {args[0]} is not allowed")
        elif event == "object.__setattr__":
            if count and is_path_type(args[0]):
                raise refuse("evaluation sandbox: pathlib classes cannot be changed")
        elif event == "sqlite3.connect":
            database = text(args[0]) if count else None
            if database not in ("", ":memory:") and (database is None or database[:5].lower() == "file:"
                                                      or not allowed(database, True)):
                raise refuse("evaluation sandbox: this database path is not allowed")
        else:
            spec = write_events.get(event)
            if spec is not None:
                for position in spec[1]:
                    if position < count and args[position] is not None and args[position] != -1:
                        raise refuse(f"evaluation sandbox: {event} with dir_fd is not allowed")
                for position in spec[0]:
                    if position < count and args[position] is not None and not allowed(args[position], True):
                        raise refuse(f"evaluation sandbox: {event} on {args[position]!r} is not allowed")
            for position in read_events.get(event, ()):
                if position < count and not allowed(args[position], False):
                    raise refuse(f"evaluation sandbox: {event} on {args[position]!r} is not allowed")

    sys.addaudithook(hook)


def main(argv: list[str]) -> int:
    if len(argv) < 4 or argv[2] != "--":
        print(USAGE, file=sys.stderr)
        return 2
    workspace, runtime, command = os.path.realpath(argv[0]), os.path.realpath(argv[1]), argv[3:]
    if not os.path.isdir(workspace) or not os.path.isdir(runtime):
        print(USAGE, file=sys.stderr)
        return 2
    os.chdir(workspace)
    sys.dont_write_bytecode = True
    import runpy
    # Loaded before the hook, so the modules the standard library needs for them are already there;
    # the process start itself stays refused (audit events, and the low-level call is replaced).
    import subprocess  # noqa: F401
    if os.name != "nt":
        import _posixsubprocess

        def refused(*_args, **_kwargs):
            raise PermissionError("evaluation sandbox: starting a process is not allowed")

        _posixsubprocess.fork_exec = refused
        if hasattr(subprocess, "_fork_exec"):
            subprocess._fork_exec = refused
    if command[:2] == ["-m", "unittest"]:
        sys.argv = ["python -m unittest", *command[2:]]
        sys.path.insert(0, workspace)
        _install(workspace, runtime)
        runpy.run_module("unittest", run_name="__main__", alter_sys=True)
        return 0
    script = os.path.join(workspace, command[0])
    sys.argv = [command[0], *command[1:]]
    sys.path.insert(0, os.path.dirname(script))
    _install(workspace, runtime)
    runpy.run_path(script, run_name="__main__")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
