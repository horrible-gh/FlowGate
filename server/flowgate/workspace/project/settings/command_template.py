"""Command substitution engine.

``${NAME}`` is replaced when NAME matches ``[A-Za-z_][A-Za-z0-9_]*``. Lookup order:
builtins passed by the caller -> the ``__`` dynamic handler -> registered variables.
Shell syntax such as ``${VAR:-x}``, ``${#x}`` or ``${VAR:-${NAME}}`` is never touched: a
``${`` whose body is not a bare name is copied verbatim up to its own closing brace, the
way the shell finds it (quotes, backslash escapes, nested ``${...}``/``$(...)`` and
backquotes inside the expansion are honoured). ``$${NAME}`` is emitted as a literal
``${NAME}`` (the escape for a variable the shell should expand).
Registered variables are only read when a name is left after the builtins, so a template
without variables never touches the store.

Masking: a run whose command took a registered value gets a SecretMask. It hides the
secret values captured when the command was resolved together with the values secret at
the time of masking, so a secret changed or deleted while the command runs stays hidden.
Each value is also hidden in its JSON-escaped forms (structured CLI output). StreamMasker
applies a mask to output written in pieces (a value split between two reads, or holding a
newline, is still hidden whole).
"""
from __future__ import annotations

import json
import locale
import re
import time
from datetime import datetime, timezone
from typing import Callable, Iterable, Mapping, Optional

from flowgate.workspace.project.repository.env_vars import get_all_as_map, secret_values

_NAME_PATTERN = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
MASK = "••••"
_MASK_MIN_LEN = 4


class UnresolvedVariableError(Exception):
    """The template names variables that are neither builtin nor registered."""

    def __init__(self, names: list[str]):
        self.names = list(names)
        super().__init__("unknown_variable: " + ", ".join(self.names))


def _resolve_dynamic(name: str) -> str | None:
    """Handler for the __ prefix. Current implementation: only supports __now__."""
    if name == "__now__":
        return datetime.now(timezone.utc).isoformat(timespec="seconds")
    return None


def _closing_brace(text: str, pos: int) -> Optional[int]:
    """Index of the ``}`` closing a ``${`` expansion whose body starts at ``pos``; None if
    it never closes.

    The shell's own reading: a ``}`` inside single or double quotes, after a backslash or
    inside a nested ``$(...)`` / backquote does not close anything; a nested ``${`` (also
    inside double quotes) needs its own ``}``; an unquoted ``{`` pairs with a ``}``."""
    # frames: [closer, quote, depth]; quote is None, "'", '"' or "`"
    stack: list[list] = [["}", None, 1]]
    n = len(text)
    while pos < n:
        frame = stack[-1]
        closer, quote = frame[0], frame[1]
        ch = text[pos]
        if quote == "'":
            if ch == "'":
                frame[1] = None
            pos += 1
            continue
        if ch == "\\":
            pos += 2
            continue
        if quote == "`":
            if ch == "`":
                frame[1] = None
            pos += 1
            continue
        if text.startswith("${", pos):
            stack.append(["}", None, 1])
            pos += 2
            continue
        if text.startswith("$(", pos):
            stack.append([")", None, 1])
            pos += 2
            continue
        if quote == '"':
            if ch == '"':
                frame[1] = None
            pos += 1
            continue
        if ch in ("'", '"', "`"):
            frame[1] = ch
        elif closer == "}" and ch == "{":
            frame[2] += 1
        elif closer == ")" and ch == "(":
            frame[2] += 1
        elif ch == closer:
            frame[2] -= 1
            if frame[2] == 0:
                stack.pop()
                if not stack:
                    return pos
        pos += 1
    return None


def _substitute(template: str, on_name: Callable[[str, str], str]) -> str:
    """``template`` with every top-level ``${NAME}`` replaced by ``on_name(NAME, original)``."""
    out: list[str] = []
    i, n = 0, len(template)
    while i < n:
        j = template.find("$", i)
        if j < 0:
            out.append(template[i:])
            break
        out.append(template[i:j])
        escape = template.startswith("$${", j)
        start = j + 1 if escape else j          # index of the "${"
        if not template.startswith("${", start):
            out.append("$")
            i = j + 1
            continue
        end = _closing_brace(template, start + 2)
        if end is None:                          # unterminated: the rest stays as written
            out.append(template[j:])
            break
        whole = template[j:end + 1]
        body = template[start + 2:end]
        if not _NAME_PATTERN.fullmatch(body):
            out.append(whole)                    # shell syntax: left exactly as written
        elif escape:
            out.append(whole[1:])                # $${NAME} -> ${NAME}
        else:
            out.append(on_name(body, whole))
        i = end + 1
    return "".join(out)


def _variants(value: str) -> set[str]:
    """``value`` and the forms a JSON encoder writes it in."""
    forms = {value}
    for ensure_ascii in (False, True):
        escaped = json.dumps(value, ensure_ascii=ensure_ascii)[1:-1]
        forms.add(escaped)
        forms.add(escaped.replace("/", "\\/"))
    return forms


def _mask_values(values: Iterable[str]) -> list[str]:
    """Every maskable form of ``values`` (4+ characters), longest first."""
    forms: set[str] = set()
    for value in values:
        if value and len(value) >= _MASK_MIN_LEN:
            forms |= _variants(value)
    return sorted(forms, key=len, reverse=True)


def _apply(text: str, forms: list[str]) -> str:
    for form in forms:
        text = text.replace(form, MASK)
    return text


def mask_secrets(text: str) -> str:
    """``text`` with every secret variable value (4+ characters) replaced by ••••."""
    if not text:
        return text
    return _apply(text, _mask_values(secret_values()))


def no_mask(text: str) -> str:
    """Masking stand-in for output no registered variable was substituted into."""
    return text


class SecretMask:
    """The mask of one run's output: the secret values captured when its command was
    resolved plus the values secret when it is applied."""

    def __init__(self, captured: Iterable[str] = ()):
        self._captured = frozenset(v for v in captured if v)

    def merged(self, other: Callable[[str], str]) -> "SecretMask":
        """One mask hiding what both hide (another SecretMask's captured values too)."""
        return SecretMask(self._captured | getattr(other, "_captured", frozenset()))

    def values(self) -> frozenset[str]:
        return self._captured | frozenset(secret_values())

    def __call__(self, text: str) -> str:
        if not text:
            return text
        return _apply(text, _mask_values(self.values()))


def combine_masks(first: Callable[[str], str], second: Callable[[str], str]) -> Callable[[str], str]:
    """The mask for output that carries what both commands/directories took."""
    if first is no_mask:
        return second
    if second is no_mask:
        return first
    if isinstance(first, SecretMask):
        return first.merged(second)
    if isinstance(second, SecretMask):
        return second.merged(first)
    return mask_secrets


def output_mask(value) -> Callable[[str], str]:
    """The mask resolve_for_run handed back (a callable is returned as is); for a plain
    flag, mask_secrets when True, otherwise the identity."""
    if callable(value):
        return value
    return mask_secrets if value else no_mask


def resolve_detail(template: str, builtins: Optional[Mapping[str, str]] = None) -> dict:
    """``{resolved, unresolved, registered, mask}``: ``registered`` is True when a
    registered variable's value went into the result (the only way a secret value can get
    there); ``mask`` is then a SecretMask holding the secret values read around that
    lookup, otherwise no_mask."""
    builtins = builtins or {}
    var_map: Optional[dict[str, str]] = None
    captured: set[str] = set()
    unresolved: list[str] = []
    registered = False

    def on_name(name: str, original: str) -> str:
        nonlocal var_map, registered
        if name in builtins:
            value = builtins[name]
            return "" if value is None else str(value)
        if name.startswith("__"):
            val = _resolve_dynamic(name)
            if val is not None:
                return val
            unresolved.append(name)
            return original
        if var_map is None:
            # the secret list is read right before and after the values, so the value
            # substituted here is in the run's mask even if it changes while it runs
            captured.update(secret_values())
            var_map = get_all_as_map()
            captured.update(secret_values())
        if name in var_map:
            registered = True
            return var_map[name]
        unresolved.append(name)
        return original

    resolved = _substitute(template or "", on_name)
    return {"resolved": resolved, "unresolved": list(dict.fromkeys(unresolved)),
            "registered": registered,
            "mask": SecretMask(captured) if registered else no_mask}


def resolve_template(template: str, builtins: Optional[Mapping[str, str]] = None) -> dict:
    """
    Replace ${var_name} patterns in the template.

    Returns: {resolved: str, unresolved: list[str]}
    Priority: builtins > '__' dynamic handler > registered variables (system > user).
    """
    result = resolve_detail(template, builtins)
    return {"resolved": result["resolved"], "unresolved": result["unresolved"]}


def resolve_for_run(template: str, builtins: Optional[Mapping[str, str]] = None):
    """(resolved, mask) before anything runs, or UnresolvedVariableError naming every
    unknown variable. ``mask`` is no_mask unless a registered variable was substituted;
    then it is the SecretMask every recorded output of the run goes through."""
    result = resolve_detail(template, builtins)
    if result["unresolved"]:
        raise UnresolvedVariableError(result["unresolved"])
    return result["resolved"], result["mask"]


def resolve_or_raise(template: str, builtins: Optional[Mapping[str, str]] = None) -> str:
    """The resolved template, or UnresolvedVariableError naming every unknown variable."""
    return resolve_for_run(template, builtins)[0]


_MASK_BYTES = MASK.encode("utf-8")
_STREAM_REFRESH_SEC = 1.0


class StreamMasker:
    """Applies a SecretMask to bytes written in pieces (a service log).

    feed() returns what is safe to write now and keeps back the last bytes that could be
    the start of a value; finish() returns the rest. Values are matched as UTF-8 and as
    the locale encoding, in every JSON form, so neither a read boundary nor a newline
    inside a value lets it through. The value list is re-read at most once a second."""

    def __init__(self, mask: Callable[[str], str]):
        self._mask = mask
        self._carry = b""
        self._pattern: Optional[re.Pattern] = None
        self._longest = 0
        self._loaded_at: Optional[float] = None

    def _refresh(self) -> None:
        now = time.monotonic()
        if self._loaded_at is not None and now - self._loaded_at < _STREAM_REFRESH_SEC:
            return
        self._loaded_at = now
        values = self._mask.values() if hasattr(self._mask, "values") else secret_values()
        encodings = {"utf-8", (locale.getpreferredencoding(False) or "utf-8").lower()}
        forms: set[bytes] = set()
        for form in _mask_values(values):
            for encoding in encodings:
                try:
                    forms.add(form.encode(encoding))
                except (UnicodeError, LookupError):
                    continue
        ordered = sorted((f for f in forms if f), key=len, reverse=True)
        self._pattern = re.compile(b"|".join(re.escape(f) for f in ordered)) if ordered else None
        self._longest = len(ordered[0]) if ordered else 0

    def _run(self, data: bytes, final: bool) -> bytes:
        self._refresh()
        if self._pattern is None:
            self._carry = b""
            return data
        # a value starting before ``limit`` ends inside ``data``: it can be decided now
        limit = len(data) if final else max(0, len(data) - (self._longest - 1))
        out: list[bytes] = []
        pos = 0
        for match in self._pattern.finditer(data):
            if match.start() >= limit:
                break
            out.append(data[pos:match.start()])
            out.append(_MASK_BYTES)
            pos = match.end()
        cut = max(pos, limit)
        out.append(data[pos:cut])
        self._carry = data[cut:]
        return b"".join(out)

    def feed(self, data: bytes) -> bytes:
        return self._run(self._carry + data, final=False)

    def finish(self) -> bytes:
        return self._run(self._carry, final=True)
