"""Front matter identity fields of a converted root.

The judgement (``root_conversion.judge_root_conversion``) and the rewrite of the staged body share
``check``: both read the same ``type`` / ``doc_number`` values with the same rules. A rewrite changes
only the bytes of those two values; the key, the space after the colon, a comment, the line ending
(LF, CRLF, none), the BOM, every other line and the body after the front matter keep every byte.

Accepted values are one-line YAML scalars: plain (``type: R``, ``type: R  # memo``), single quoted
(``'R'``, ``''`` for a quote) and double quoted (``"the earlier implementation"``, only ``\\"`` / ``\\\\`` escapes).
Anything else — an empty value, a block scalar, a flow collection, an anchor / alias / tag, an
unclosed quote, a value continued on the next line, a lone ``\\r`` line ending — is unsafe, as are
a duplicated key, a value naming another document and a front matter without its end delimiter.
A file without a start delimiter has no identity fields and is copied as it is.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field as dc_field
from typing import Optional

from flowgate.shared.type_code import DOC_CODE_RE

BOM = b"\xef\xbb\xbf"
IDENTITY_KEYS = ("type", "doc_number")
_KEY_RE = re.compile(rb"^([A-Za-z_][A-Za-z0-9_-]*)[ \t]*:(?=[ \t\r\n]|$)")
_START, _ENDS = b"---", (b"---", b"...")


@dataclass(frozen=True)
class Scalar:
    value: str
    start: int          # value span inside its line, quotes included (bytes)
    end: int
    style: str          # "plain" | "single" | "double"


@dataclass
class IdentityCheck:
    safe: bool
    reason: Optional[str] = None
    field: Optional[str] = None
    bom: bytes = b""
    lines: list = dc_field(default_factory=list)
    fields: dict = dc_field(default_factory=dict)        # key -> (line index, Scalar)


class IdentityUnsafe(ValueError):
    def __init__(self, check: IdentityCheck):
        super().__init__(check.reason)
        self.check = check


def doc_code_alternates(code: str) -> set[str]:
    """Both spellings of one document number (``the earlier implementation`` and ``the requirement``), the rule of
    ``api.inbox_routes._doc_code_alternates``."""
    code = (code or "").strip()
    alts = {code}
    m = DOC_CODE_RE.fullmatch(code.upper())
    if m and m["type"].isalpha():
        alts.add(f"{m['type']}{m['seq']}")
    m = re.fullmatch(r"([A-Za-z]+)(\d+)", code)
    if m and m.group(1).upper().isalpha():
        alts.add(f"{m.group(2)}-{m.group(1).upper()}")
    return alts


def _compact(code: str) -> str:
    m = DOC_CODE_RE.fullmatch(code.upper())
    return f"{m['type']}{m['seq']}" if m else code


def _split_lines(body: bytes) -> list[bytes]:
    """Split after each LF; every line keeps its own line ending (LF, CRLF or none)."""
    out, start = [], 0
    while start < len(body):
        end = body.find(b"\n", start)
        if end < 0:
            out.append(body[start:])
            break
        out.append(body[start:end + 1])
        start = end + 1
    return out


def _content(line: bytes) -> bytes:
    if line.endswith(b"\r\n"):
        return line[:-2]
    return line[:-1] if line.endswith(b"\n") else line


def _delimiter(line: bytes) -> bytes:
    text = _content(line)
    return text[:-1] if text.endswith(b"\r") else text


def _rest_is_blank_or_comment(rest: bytes) -> bool:
    stripped = rest.lstrip(b" \t")
    return not stripped or (stripped.startswith(b"#") and len(stripped) < len(rest))


def _parse_scalar(line: bytes, colon_end: int) -> Optional[Scalar]:
    text = _content(line)
    if b"\r" in text:                                   # a lone CR line ending
        return None
    start = colon_end
    while start < len(text) and text[start:start + 1] in (b" ", b"\t"):
        start += 1
    if start >= len(text):
        return None
    head = text[start:start + 1]
    if head in (b"|", b">", b"[", b"{", b"&", b"*", b"!", b"#"):
        return None
    try:
        if head == b"'":
            i, chars = start + 1, []
            while i < len(text):
                if text[i:i + 1] == b"'":
                    if text[i + 1:i + 2] == b"'":
                        chars.append(b"'")
                        i += 2
                        continue
                    if not _rest_is_blank_or_comment(text[i + 1:]):
                        return None
                    return Scalar(b"".join(chars).decode("utf-8"), start, i + 1, "single")
                chars.append(text[i:i + 1])
                i += 1
            return None
        if head == b'"':
            i, chars = start + 1, []
            while i < len(text):
                ch = text[i:i + 1]
                if ch == b"\\":
                    nxt = text[i + 1:i + 2]
                    if nxt not in (b'"', b"\\"):
                        return None
                    chars.append(nxt)
                    i += 2
                    continue
                if ch == b'"':
                    if not _rest_is_blank_or_comment(text[i + 1:]):
                        return None
                    return Scalar(b"".join(chars).decode("utf-8"), start, i + 1, "double")
                chars.append(ch)
                i += 1
            return None
        cut = len(text)
        for marker in (b" #", b"\t#"):
            at = text.find(marker, start)
            if at >= 0:
                cut = min(cut, at)
        value = text[start:cut].rstrip(b" \t")
        if not value:
            return None
        return Scalar(value.decode("utf-8"), start, start + len(value), "plain")
    except UnicodeDecodeError:
        return None


def check(data: bytes, type_code: str, doc_code: str) -> IdentityCheck:
    """Read the identity fields of ``data`` (the body of the document ``type_code`` / ``doc_code``)."""
    bom, body = (BOM, data[len(BOM):]) if data.startswith(BOM) else (b"", data)
    lines = _split_lines(body)
    if not lines or _delimiter(lines[0]) != _START:
        return IdentityCheck(True, bom=bom, lines=lines)
    end = next((i for i in range(1, len(lines)) if _delimiter(lines[i]) in _ENDS), None)
    if end is None:
        return IdentityCheck(False, "missing_end_delimiter", bom=bom, lines=lines)
    fields: dict = {}
    for i in range(1, end):
        m = _KEY_RE.match(lines[i])
        key = m.group(1).decode("ascii") if m else None
        if key not in IDENTITY_KEYS:
            continue
        if key in fields:
            return IdentityCheck(False, "duplicate_key", key, bom=bom, lines=lines)
        scalar = _parse_scalar(lines[i], m.end())
        if scalar is None or (i + 1 < end and lines[i + 1][:1] in (b" ", b"\t")):
            return IdentityCheck(False, "unsupported_scalar", key, bom=bom, lines=lines)
        value = scalar.value.strip()
        if key == "type" and value.upper() != (type_code or "").strip().upper():
            return IdentityCheck(False, "identity_mismatch", key, bom=bom, lines=lines)
        if key == "doc_number" and value not in doc_code_alternates(doc_code):
            return IdentityCheck(False, "identity_mismatch", key, bom=bom, lines=lines)
        fields[key] = (i, scalar)
    return IdentityCheck(True, bom=bom, lines=lines, fields=fields)


def scalars(data: bytes, keys) -> Optional[dict]:
    """The one-line scalar values of ``keys`` in the front matter of ``data``, read by the rules of ``check``.

    T-B1d (2.11.3, ``parse_front_matter_scalars``): ``{}`` when there is no front matter; None when
    the front matter cannot be read safely (no end delimiter, a duplicated key, a value that is not a one-line
    scalar). A key that is absent is left out.
    """
    body = data[len(BOM):] if data.startswith(BOM) else data
    lines = _split_lines(body)
    if not lines or _delimiter(lines[0]) != _START:
        return {}
    end = next((i for i in range(1, len(lines)) if _delimiter(lines[i]) in _ENDS), None)
    if end is None:
        return None
    found: dict = {}
    for i in range(1, end):
        m = _KEY_RE.match(lines[i])
        key = m.group(1).decode("ascii") if m else None
        if key not in keys:
            continue
        if key in found:
            return None
        scalar = _parse_scalar(lines[i], m.end())
        if scalar is None or (i + 1 < end and lines[i + 1][:1] in (b" ", b"\t")):
            return None
        found[key] = scalar.value.strip()
    return found


def _closing_quote_end(text: bytes, start: int) -> Optional[int]:
    """The position after the quote closing the value opened at ``start``; None when the line does not close it."""
    quote, i = text[start:start + 1], start + 1
    while i < len(text):
        ch = text[i:i + 1]
        if quote == b'"' and ch == b"\\":
            i += 2
        elif ch != quote:
            i += 1
        elif quote == b"'" and text[i + 1:i + 2] == quote:
            i += 2
        else:
            return i + 1
    return None


def _title_span(text: bytes, colon_end: int, old_title: Optional[str]) -> Optional[tuple[int, int, str]]:
    """(start, end, style) of the value of a one-line ``title:``; None when it must stay as it is."""
    if b"\r" in text:
        return None
    start = colon_end
    while text[start:start + 1] in (b" ", b"\t"):
        start += 1
    head = text[start:start + 1]
    quoted = head in (b"'", b'"')
    end = _closing_quote_end(text, start) if quoted else None
    # A block mark and an unclosed quote stay, even on a line that is exactly the old title.
    if head in (b"|", b">") or (quoted and end is None):
        return None
    # The server writes the title unquoted, so a line that is exactly the old title is all value,
    # whatever ``#`` or ``[`` it holds.
    if old_title and text[start:].rstrip(b" \t") == old_title.encode("utf-8"):
        return start, len(text.rstrip(b" \t")), "plain"
    if quoted:
        if not _rest_is_blank_or_comment(text[end:]):
            return None
        return start, end, "single" if head == b"'" else "double"
    if head == b"#":
        return start, start, "plain"
    marks = [at for at in (text.find(marker, start) for marker in (b" #", b"\t#")) if at >= 0]
    return start, start + len(text[start:min(marks, default=len(text))].rstrip(b" \t")), "plain"


def rewrite_title(data: bytes, old_title: Optional[str], new_title: Optional[str]) -> bytes:
    """``data`` with the front matter ``title:`` value set to ``new_title``. Never refuses.

    Nothing is added: without a front matter or a ``title:`` key the bytes stay. They also stay for a
    front matter without its end, a duplicated key, a value over several lines and an unclosed quote.
    The quote style and every other byte are kept. ``old_title`` tells an unquoted server-written value.
    """
    if not new_title or any(ch in new_title for ch in "\r\n"):
        return data
    bom, body = (BOM, data[len(BOM):]) if data.startswith(BOM) else (b"", data)
    lines = _split_lines(body)
    if not lines or _delimiter(lines[0]) != _START:
        return data
    end = next((i for i in range(1, len(lines)) if _delimiter(lines[i]) in _ENDS), None)
    if end is None:
        return data
    found = [(i, m) for i, m in ((i, _KEY_RE.match(lines[i])) for i in range(1, end))
             if m and m.group(1) == b"title"]
    if len(found) != 1:
        return data
    i, m = found[0]
    following = next((line for line in lines[i + 1:end] if _content(line).strip()), b"")
    if following[:1] in (b" ", b"\t") or following.startswith(b"- "):
        return data
    text = _content(lines[i])
    span = _title_span(text, m.end(), old_title)
    if span is None:
        return data
    start, stop, style = span
    if style == "single":
        value = "'" + new_title.replace("'", "''") + "'"
    elif style == "double":
        value = '"' + new_title.replace("\\", "\\\\").replace('"', '\\"') + '"'
    else:
        value = new_title
    head, tail = lines[i][:start], lines[i][stop:]
    if head.endswith(b":"):                       # an empty value: YAML needs the space
        head += b" "
    if tail.startswith(b"#"):                     # and a comment needs one before it
        tail = b" " + tail
    lines[i] = head + value.encode("utf-8") + tail
    return bom + b"".join(lines)


def rewrite(data: bytes, type_code: str, doc_code: str, new_type: str, new_code: str) -> bytes:
    """``data`` with only the identity values replaced; raises ``IdentityUnsafe`` when that is not safe."""
    found = check(data, type_code, doc_code)
    if not found.safe:
        raise IdentityUnsafe(found)
    if not found.fields:
        return data
    lines = list(found.lines)
    for key, (i, scalar) in found.fields.items():
        if key == "type":
            value = new_type
        else:
            value = new_code if DOC_CODE_RE.fullmatch(scalar.value.strip().upper()) else _compact(new_code)
        quoted = {"single": f"'{value}'", "double": f'"{value}"'}.get(scalar.style, value)
        lines[i] = lines[i][:scalar.start] + quoted.encode("utf-8") + lines[i][scalar.end:]
    result = found.bom + b"".join(lines)
    again = check(result, new_type, new_code)
    if not again.safe or set(again.fields) != set(found.fields):
        raise IdentityUnsafe(again if not again.safe else IdentityCheck(False, "identity_mismatch"))
    return result
