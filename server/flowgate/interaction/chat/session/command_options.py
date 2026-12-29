"""Program names and arguments as the execute-mode rules read them. Pure: no setting, no filesystem.

``command_policy`` holds the rules and the refused names; this module answers four questions about one argv:

* which program a name stands for (``python3.12`` -> ``python``, ``nodejs`` -> ``node``): :func:`plain_name`
* does an argument carry code instead of naming a script (``perl -ne``): :func:`inline_code`
* does an argument make a reading program write its input files (``sed -i``): :func:`in_place`
* does a package tool, formatter or finder write or start another program (``composer install``): :func:`tool_write`

Each answer is the argument that decides, or None. The tables name what is refused; a program that is not in them is
not judged here.
"""
from __future__ import annotations

import re
from typing import NamedTuple

NONE: frozenset[str] = frozenset()

# ── names ────────────────────────────────────────────────────────────────────

# Debian's alternatives: vi -> vim.basic, nc -> nc.openbsd.
_VARIANT = re.compile(r"\.(?:basic|tiny|nox|gtk\d*|athena|motif|openbsd|traditional|distrib)$")
_VERSION = re.compile(r"[-.]?\d+(?:\.\d+)*[a-z]?$")
_ALIASES = {
    "nodejs": "node", "pypy": "python", "luajit": "lua", "bundler": "bundle", "fdfind": "fd",
    "gawk": "awk", "mawk": "awk", "nawk": "awk", "original-awk": "awk", "gsed": "sed", "gsort": "sort",
    "gtar": "tar", "bsdtar": "tar", "mamba": "conda", "micromamba": "conda", "tofu": "terraform",
    "flutter": "dart", "autopep": "autopep8",
}


def plain_name(name: str) -> str:
    """``name`` without its version or variant tail, and under its usual name.

    A tail is cut only when three letters or more stay: ``md5`` is not ``md``.
    """
    if name.startswith(("ld-linux", "ld-musl")):
        return "ld-linux"
    base = _VARIANT.sub("", name)
    cut = _VERSION.sub("", base)
    if len(cut) >= 3:
        base = cut
    return _ALIASES.get(base, base)


# ── short options ────────────────────────────────────────────────────────────

def _letters(arg: str, wanted: str, valued: str, attached: str) -> tuple[bool, bool]:
    """``(a wanted letter is set, the next argument is a value)`` for one ``-abc`` argument.

    ``valued`` letters take the rest of the argument or the next one, ``attached`` letters only the rest."""
    for index, letter in enumerate(arg[1:], 1):
        if letter in wanted:
            return True, False
        if letter in valued:
            return False, index == len(arg) - 1
        if letter in attached or arg[index + 1:index + 2] == ":":
            return False, False
    return False, False


def _short_option(args: list[str], wanted: str, *, valued: str = "", attached: str = "",
                  anywhere: bool = False) -> str | None:
    """The argument that sets one of the ``wanted`` letters; ``anywhere``: options may follow the file names."""
    value_next = False
    for arg in args:
        if value_next:
            value_next = False
            continue
        if arg == "--":
            break
        if not arg.startswith("-") or arg == "-":
            if anywhere:
                continue
            break
        if arg.startswith("--"):
            continue
        hit, value_next = _letters(arg, wanted, valued, attached)
        if hit:
            return arg
    return None


# ── inline code ──────────────────────────────────────────────────────────────

class _Inline(NamedTuple):
    exact: frozenset[str] = NONE         # whole options that carry code (--eval, --eval=...)
    short: str = ""                      # letters that carry code, alone or in a group (-ne)
    valued: str = ""
    attached: str = ""
    long_valued: frozenset[str] = NONE   # long options whose value is the next argument
    anywhere: bool = False               # ``exact`` counts after the script name as well
    through: frozenset[str] = NONE       # subcommands whose own options follow


# Beside the options the Self-check policy already refuses (python -c, node -e, perl -e, ruby -e, php -r).
_INLINE_CODE = {
    "php": _Inline(frozenset({"--run", "--process-begin", "--process-code", "--process-end"}), "rBRE", "bcdfFgStTz",
                   long_valued=frozenset({"--bindpath", "--define", "--docroot", "--file", "--global", "--php-ini",
                                          "--process-file", "--rclass", "--rc", "--re", "--rextension", "--rextinfo",
                                          "--rf", "--rfunction", "--ri", "--rz", "--rzendextension", "--server",
                                          "--timing", "--zend-extension"})),
    "perl": _Inline(short="eE", valued="I", attached="imMxCFDV"),
    "ruby": _Inline(short="e", valued="CEIrX", attached="Fix",
                    long_valued=frozenset({"--disable", "--enable", "--encoding", "--external-encoding",
                                           "--internal-encoding"})),
    "lua": _Inline(short="e", valued="l", attached="jOb"),
    "julia": _Inline(frozenset({"-e", "-E", "--eval", "--print"}), "eE", "JCptLHm", anywhere=True),
    "osascript": _Inline(frozenset({"-e"}), "e", "ls", anywhere=True),
    "bun": _Inline(frozenset({"-e", "--eval", "-p", "--print"}), "ep", "rcdl",
                   long_valued=frozenset({"--conditions", "--config", "--cwd", "--define", "--env-file",
                                          "--extension-order", "--import", "--loader", "--main-fields", "--port",
                                          "--preload", "--require", "--tsconfig-override"}),
                   through=frozenset({"run"})),
    "rscript": _Inline(frozenset({"-e"}), anywhere=True),
    "r": _Inline(frozenset({"-e"}), anywhere=True),
    "elixir": _Inline(frozenset({"-e", "--eval", "--rpc-eval"}), anywhere=True),
    "erl": _Inline(frozenset({"-eval"}), anywhere=True),
    "groovy": _Inline(frozenset({"-e", "-ne", "-pe"}), anywhere=True),
    "scala": _Inline(frozenset({"-e", "--execute-script", "--script-snippet"}), anywhere=True),
    "swift": _Inline(frozenset({"-e"}), anywhere=True),
}


def inline_code(name: str, args: list[str]) -> str | None:
    """The argument that carries code for the interpreter ``name`` (a plain name)."""
    rule = _INLINE_CODE.get(name)
    if rule is None:
        return None
    leading, value_next = True, False
    for arg in args:
        if value_next:
            value_next = False
            continue
        if arg == "--":
            break
        if not arg.startswith("-") or arg == "-":
            if leading and arg in rule.through:
                continue
            if not rule.anywhere:
                break
            leading = False
            continue
        if arg.split("=", 1)[0] in rule.exact:
            return arg
        if not leading:
            continue
        if arg.startswith("--"):
            value_next = arg in rule.long_valued
            continue
        hit, value_next = _letters(arg, rule.short, rule.valued, rule.attached)
        if hit:
            return arg
    return None


# ── writing in place ─────────────────────────────────────────────────────────

def _long(args: list[str], *starts: str) -> str | None:
    """The first long option (before ``--``) that begins with one of ``starts``."""
    for arg in args:
        if arg == "--":
            break
        if arg.startswith(starts):
            return arg
    return None


# gawk's long options with a value, under their letters. It accepts any unambiguous beginning (--inc=inplace).
_AWK_LONG = {"assign": "v", "exec": "E", "field-separator": "F", "file": "f", "include": "i", "load": "l",
             "locale": "Z", "source": "e"}


def _awk_in_place(args: list[str]) -> str | None:
    """gawk's ``inplace`` library, loaded with ``-i`` or ``-f``. The options end at ``--``, after ``-E`` and at the
    first other argument (the program text or a file): what follows is never an option, whatever it looks like."""
    rest = iter(args)
    for arg in rest:
        if arg in ("-", "--") or not arg.startswith("-"):
            break
        option = value = ""
        if not arg.startswith("--"):
            at = next((i for i, letter in enumerate(arg) if letter in "FfveEilZWdDLop"), None)
            if at is None or arg[at] in "dDLop":        # no value, or one that is only ever attached
                continue
            option, value = arg[at], arg[at + 1:] or next(rest, "")
            if option == "W":                           # -W include=inplace is --include=inplace
                arg = "--" + value
        if arg.startswith("--"):
            word, joined, value = arg[2:].partition("=")
            option = next((letter for name, letter in _AWK_LONG.items() if name.startswith(word)), "")
            if option and not joined:
                value = next(rest, "")
        if option in ("i", "f") and re.split(r"[/\\]", value)[-1].removesuffix(".awk") == "inplace":
            return f"-{option} inplace"
        if option == "E":
            break
    return None


def in_place(name: str, args: list[str]) -> str | None:
    """The argument with which ``name`` (a plain name), a program that reads otherwise, writes files."""
    if name == "sed":
        return _short_option(args, "iI", valued="efl", anywhere=True) or _long(args, "--i")
    if name == "perl":
        return _short_option(args, "i", valued="I", attached="eEmMxCFDV")
    if name == "ruby":
        return _short_option(args, "i", valued="CEIrX", attached="eFx")
    if name == "sort":
        return _short_option(args, "o", valued="kStT", anywhere=True) or _long(args, "--o")
    if name == "awk":
        return _awk_in_place(args)
    if name == "yq":
        return _short_option(args, "i", valued="oIp", anywhere=True) or _long(args, "--inplace", "--in-place")
    if name == "xxd":
        return _long(args, "-r", "--r")
    return None


# ── package tools, formatters, finders ───────────────────────────────────────

# Composer, RubyGems and Bundler accept any unambiguous beginning of a subcommand (composer inst).
_ABBREVIATED = frozenset({"composer", "gem", "bundle"})
_SUBCOMMANDS = {
    "composer": frozenset({"install", "update", "upgrade", "require", "remove", "uninstall", "reinstall", "bump",
                           "create-project", "dump-autoload", "dumpautoload", "global", "init", "self-update"}),
    "gem": frozenset({"install", "uninstall", "update", "cleanup", "pristine", "push", "unpack", "yank"}),
    "bundle": frozenset({"install", "update", "add", "remove", "lock", "cache", "package", "clean", "binstubs", "init",
                         "inject", "pristine"}),
    "pipenv": frozenset({"install", "uninstall", "update", "upgrade", "sync", "lock", "clean"}),
    "pdm": frozenset({"install", "add", "remove", "update", "sync", "lock", "init", "fix"}),
    "conda": frozenset({"install", "create", "remove", "uninstall", "update", "upgrade", "clean", "init", "rename"}),
    "nuget": frozenset({"install", "update", "add", "delete", "push", "init", "spec"}),
    "luarocks": frozenset({"install", "remove", "purge", "build", "make", "init", "upload"}),
    "dart": frozenset({"create", "upgrade", "downgrade"}),
    "terraform": frozenset({"apply", "destroy", "import", "init"}),
}
# Second words that write: conda env create, dart pub get.
_NESTED = {
    ("conda", "env"): frozenset({"create", "update", "remove"}),
    ("dart", "pub"): frozenset({"get", "add", "remove", "upgrade", "downgrade", "cache", "global", "unpack"}),
    ("r", "cmd"): frozenset({"install", "remove"}),
}
_VALUED = {
    "composer": frozenset({"-d", "--working-dir"}),
    "bundle": frozenset({"--gemfile", "--path", "--jobs", "-j", "--retry", "--with", "--without"}),
    "luarocks": frozenset({"--tree", "--server", "--only-server", "--lua-version", "--lua-dir"}),
    "pdm": frozenset({"-c", "--config", "-p", "--project"}),
    "pipenv": frozenset({"--python"}),
}
_MIX_WRITES = frozenset({"deps.get", "deps.update", "deps.clean", "deps.unlock", "archive.install", "archive.uninstall",
                         "escript.install", "escript.uninstall", "local.hex", "local.rebar", "hex.publish", "new"})
_ONLY_TELLS = frozenset({"--version", "-v", "--help", "-h"})


def _words(name: str, args: list[str]) -> list[str]:
    """The arguments that are neither options nor values of the options before the subcommand, in lower case."""
    valued, found, value_next = _VALUED.get(name, NONE), [], False
    for arg in args:
        if value_next:
            value_next = False
        elif arg.startswith("-"):
            value_next = arg in valued
        else:
            found.append(arg.lower())
    return found


def _package_write(name: str, args: list[str]) -> str | None:
    words = _words(name, args)
    first = words[0] if words else ""
    if name in ("cpan", "cpanm"):
        return name
    if name == "bundle" and not first:
        return None if any(arg in _ONLY_TELLS for arg in args) else name      # bare ``bundle`` installs
    if name == "mix":
        # ``mix do deps.get, compile`` runs several tasks.
        return next((word for word in words if word.rstrip(",") in _MIX_WRITES), None)
    if first and name in _ABBREVIATED:
        return first if any(sub.startswith(first) for sub in _SUBCOMMANDS[name]) else None
    if first in _SUBCOMMANDS.get(name, NONE):
        return first
    if len(words) > 1 and words[1] in _NESTED.get((name, first), NONE):
        return f"{first} {words[1]}"
    return None


# What Go (strconv.ParseBool) and LLVM read as "off" in -w=<value>. Every other value counts as "on".
_OFF = frozenset({"0", "f", "F", "false", "FALSE", "False"})
_GO_VALUED = {
    "gofmt": frozenset({"r", "cpuprofile"}),
    "shfmt": frozenset({"i", "indent", "ln", "language-dialect", "filename", "detect", "exp.recover"}),
}


def _go_switch(args: list[str], switch: tuple[str, ...], valued: frozenset[str] = NONE,
               unset: str | None = None) -> str | None:
    """The argument that turns a yes/no flag of a Go program on, ``unset`` when none sets it, None when it is off.

    Read as Go's ``flag`` package does: one dash or two, ``-w`` or ``-w=<value>``, the last one counts, and the flags
    end at ``--`` or the first file name."""
    found, value_next = unset, False
    for arg in args:
        if value_next:
            value_next = False
            continue
        if arg in ("-", "--") or not arg.startswith("-"):
            break
        flag, joined, value = arg.removeprefix("-").removeprefix("-").partition("=")
        if flag in switch:
            found = None if joined and value in _OFF else arg
        else:
            value_next = not joined and flag in valued
    return found


def _terraform_fmt(args: list[str]) -> str | None:
    """``fmt`` when ``terraform fmt`` writes: it does unless ``-check`` is on or ``-write`` is off."""
    if _words("terraform", args)[:1] != ["fmt"]:
        return None
    flags = args[[arg.lower() for arg in args].index("fmt") + 1:]
    writes = not _go_switch(flags, ("check",)) and _go_switch(flags, ("write",), unset="fmt")
    return "fmt" if writes else None


def _format_write(name: str, args: list[str]) -> str | None:
    if name in _GO_VALUED:
        return _go_switch(args, ("w", "write"), _GO_VALUED[name])
    if name == "terraform":
        return _terraform_fmt(args)
    if name == "clang-format":
        options = args[:args.index("--")] if "--" in args else args
        return next((a for a in options if a in ("-i", "--i")
                     or a.startswith(("-i=", "--i=")) and a.split("=", 1)[1] not in _OFF), None)
    if name == "autopep8":
        return _short_option(args, "i", valued="jp", anywhere=True) or _long(args, "--in-")
    if name == "yapf":
        return _short_option(args, "i", valued="el", anywhere=True) or _long(args, "--in-")
    if name == "rubocop":
        return (_short_option(args, "aAx", valued="cCfors", anywhere=True)
                or _long(args, "--autocorrect", "--auto-correct", "--auto-gen-config", "--fix-layout"))
    words = _words(name, args)
    if name == "php-cs-fixer" and words[:1] == ["fix"] and "--dry-run" not in args:
        return "fix"
    return None


def tool_write(name: str, args: list[str]) -> str | None:
    """The subcommand or option with which ``name`` (a plain name) installs, formats in place or, for ``fd``, runs
    another program on what it finds."""
    if name == "fd":
        return _short_option(args, "xX", valued="dteEcjSoC", anywhere=True) or _long(args, "--exec")
    return _package_write(name, args) or _format_write(name, args)
