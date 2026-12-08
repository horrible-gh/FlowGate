"""Submission body helpers of the inbound endpoint: the display title, the body fingerprints, reading and
writing the submitted body, document code matching and the frontmatter guard.

Split out of ``routes.py``, which re-exports every name defined here.
"""
from __future__ import annotations

import hashlib
import os
import pathlib
import re
from typing import Optional

from fastapi.responses import JSONResponse

from flowgate.workspace.document.core import header_lint as _linter
from flowgate.workspace.project.templates import provision as template_provision
from flowgate.workspace.document.repository import documents as db_docs
from flowgate.workspace.document.core.type_code import doc_code_type as canonical_doc_code_type, DOC_CODE_RE

from flowgate.workspace.document.inbox.routes_common import _fail, document_write_ports


# ── Failure response helper (D020 §3-5) ────────────────────────────────────────────────

def _extract_title_from_content(content: Optional[str]) -> Optional[str]:
    """Extract display title from document body.

    Priority:
      1. `title:` line inside a frontmatter (`---` block), excluding placeholder `<Title here>`
      2. First `# Heading` line in the body
    Returns None if extraction fails.
    """
    if not content:
        return None
    lines = content.splitlines()
    if lines and lines[0].strip() == "---":
        for line in lines[1:]:
            stripped = line.strip()
            if stripped == "---":
                break
            if stripped.lower().startswith("title:"):
                value = stripped[len("title:"):].strip()
                if value and value != "<Title here>":
                    return value
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("# "):
            return stripped[2:].strip()
    return None


# ── Duplicate-body guard ──────────────────────────────────────
# The investigation proved the server faithfully writes whatever body the submitter
# sends; the contamination it surfaced — four separate NR documents in different
# groups all carrying 0082's 5 KB report body, each with its own correct title —
# happened in the submission (worker/client) layer, not here. Since that layer is an
# ad-hoc AI worker assembling a POST from scratch files rather than one fixed client,
# the durable defense lives at the gate: refuse to let a *substantial* body land
# byte-identical to an existing document in a *different* group (the contamination
# signature). Short bodies (approval stubs, one-line memos, boilerplate) legitimately
# repeat across groups and are exempt, so the guard fires only on the signature.

_DUP_MIN_CHARS_DEFAULT = 1024  # bodies shorter than this never trip the guard


def _dup_min_chars() -> int:
    """Minimum stripped body length for the cross-group duplicate guard (env-tunable).

    Mirrors _content_max()/_dryrun_max(): a policy threshold lives in config, not the
    DB schema. The observed contamination was 5397 bytes — far above any reasonable
    threshold — so 1024 leaves a wide margin while exempting approval stubs.
    """
    try:
        return int(os.environ.get("FLOWGATE_INBOX_DUP_MIN_CHARS", _DUP_MIN_CHARS_DEFAULT))
    except (ValueError, TypeError):
        return _DUP_MIN_CHARS_DEFAULT


def _content_fingerprint(text: Optional[str]) -> Optional[str]:
    """sha256 hex of a substantial body, else None.

    Returns None for non-str input and for short bodies (< _dup_min_chars stripped
    chars): approval stubs ("Investigation Directive has been approved."), short memos
    and shared boilerplate legitimately repeat across groups and must never trip the
    cross-group duplicate guard. The contamination this catches is a full report copied
    verbatim, always well above the threshold.
    """
    if not isinstance(text, str):
        return None
    if len(text.strip()) < _dup_min_chars():
        return None
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _normalize_body(text: str) -> str:
    """Whitespace-insensitive canonical form for near-duplicate detection.

    Collapses every run of whitespace (spaces, tabs, newlines) to a single space
    and strips the ends. The byte-exact guard (`content_sha256`) misses a clone
    that only differs by reflow / indentation / trailing-newline churn — the
    natural next evasion once exact-match is enforced (NR0003 §5.1c). Normalizing
    away whitespace catches those while staying conservative: it does not touch
    word characters, so two genuinely different reports never collide.
    """
    return re.sub(r"\s+", " ", text).strip()


def _content_fingerprints(text: Optional[str]) -> dict:
    """Both body fingerprints for a substantial body, else an empty dict.

    Returns ``{"content_sha256": <exact>, "content_sha256_norm": <normalized>}``
    so the duplicate-body guard can match either a byte-exact clone or a
    whitespace-only near-duplicate (NR0003 §5.1c). The two keys are always
    present together or not at all, gated by the same `_dup_min_chars` threshold
    that exempts short approval stubs / boilerplate.
    """
    exact = _content_fingerprint(text)
    if exact is None or not isinstance(text, str):
        return {}
    return {
        "content_sha256": exact,
        "content_sha256_norm": hashlib.sha256(
            _normalize_body(text).encode("utf-8")
        ).hexdigest(),
    }


def _find_body_twin(
    fingerprints: dict, *, exclude_group_id: Optional[str]
) -> Optional[dict]:
    """Existing doc whose body matches by exact OR normalized fingerprint, else None.

    Exact match is tried first (names the true byte-identical original); the
    normalized match is the near-duplicate backstop. Both stay cross-group only
    (`exclude_group_id`) — the observed contamination signature is cross-group,
    and legitimate large bodies do recur within a single group's own thread.
    """
    if not fingerprints:
        return None
    exact = fingerprints.get("content_sha256")
    if exact:
        twin = db_docs.find_by_content_fingerprint(exact, exclude_group_id=exclude_group_id)
        if twin is not None:
            return twin
    norm = fingerprints.get("content_sha256_norm")
    if norm:
        twin = db_docs.find_by_content_fingerprint(
            norm, exclude_group_id=exclude_group_id, key="content_sha256_norm"
        )
        if twin is not None:
            return twin
    return None


def _submission_text(doc_path: Optional[str], content: Optional[str]) -> Optional[str]:
    if doc_path is not None:
        # newline="" disables universal-newline decoding: a CRLF file has to
        # reach the normalizer, the fingerprints and the writer as the CRLF
        # bytes the caller actually sent. Translating them to LF here (and
        # back on write) is a silent rewrite of a submission nobody asked to
        # change — the earlier implementation 2.1's "already-correct input stays byte-for-byte".
        with open(doc_path, "r", encoding="utf-8", newline="") as fh:
            return fh.read()
    return content


def _write_submission_body(stored_path: pathlib.Path, body: str) -> None:
    """Persist a submission body verbatim — no newline translation.

    ``Path.write_text(..., encoding="utf-8")`` opens in text mode, where every
    "\\n" becomes os.linesep on write. On Windows that stores an LF body as CRLF
    and an already-CRLF body as CRCRLF, so the bytes on disk stop being the
    bytes the guards checked and a no-op CRLF resubmission is corrupted. The
    read side (_submission_text) is symmetric: newline="" there too.
    """
    with document_write_ports.write_paths([stored_path]), open(stored_path, "w", encoding="utf-8", newline="") as fh:
        fh.write(body)


def _doc_id_suffix(doc_id: str) -> str:
    return doc_id.rsplit(".", 1)[-1] if "." in doc_id else doc_id.rsplit("-", 1)[-1]


def _group_short_code(group_id: str) -> str:
    return group_id.rsplit(".", 1)[-1] if "." in group_id else group_id.rsplit("-", 1)[-1]


def _doc_code_alternates(code: str) -> set[str]:
    code = code.strip()
    alts = {code}
    m = DOC_CODE_RE.fullmatch(code.upper())
    # Compact IDs are ambiguous for type codes containing digits (T2/TR2).
    if m and m["type"].isalpha():
        alts.add(f"{m['type']}{m['seq']}")
    m = re.fullmatch(r"([A-Za-z]+)(\d+)", code)
    if m and m.group(1).upper().isalpha():
        alts.add(f"{m.group(2)}-{m.group(1).upper()}")
    return alts


def _doc_code_type(code: str) -> Optional[str]:
    code = code.strip()
    canonical = canonical_doc_code_type(code)
    if canonical:
        return canonical
    m = re.fullmatch(r"([A-Za-z]+)\d+", code)
    if m:
        return m.group(1).upper()
    return None


def _frontmatter_identity_mismatch(
    text: Optional[str],
    *,
    expected_project: str,
    expected_module: str,
    expected_group_id: str,
    expected_doc_type: str,
    expected_doc_id: Optional[str] = None,
    expected_target_id: Optional[str] = None,
) -> Optional[str]:
    """Return an identity mismatch description for a submitted frontmatter, if any.

    The duplicate-body guard catches exact body clones. This guard catches the more
    durable contamination signal: a submitted body whose own YAML frontmatter declares
    another document's identity. Missing identity fields are left to existing document
    validation; present conflicting fields are rejected.
    """
    # BOM-aware: `text.lstrip().startswith("---")` is not, because U+FEFF is not
    # whitespace, so a BOM-prefixed foreign frontmatter used to skip this guard
    # entirely while the normalizer happily recognized the very same block.
    if not _linter.looks_like_frontmatter(text):
        return None
    header, parse_error = _linter.parse_yaml_header(text)
    if parse_error or not isinstance(header, dict):
        return None

    mismatches: list[str] = []

    def _present(value: object) -> Optional[str]:
        if value is None:
            return None
        s = str(value).strip()
        if not s or s in {"<auto>", "<AUTO>", "<Title here>"}:
            return None
        return s

    declared_project = _present(header.get("project"))
    if declared_project and declared_project != expected_project:
        mismatches.append(f"project={declared_project!r} expected {expected_project!r}")

    declared_module = _present(header.get("module"))
    if declared_module and declared_module != expected_module:
        mismatches.append(f"module={declared_module!r} expected {expected_module!r}")

    for key in ("group_id", "group"):
        declared_group = _present(header.get(key))
        if declared_group and declared_group not in {expected_group_id, _group_short_code(expected_group_id)}:
            mismatches.append(f"{key}={declared_group!r} expected {expected_group_id!r}")

    declared_type = _present(header.get("type"))
    if declared_type and declared_type != expected_doc_type:
        mismatches.append(f"type={declared_type!r} expected {expected_doc_type!r}")

    declared_doc_number = _present(header.get("doc_number"))
    if declared_doc_number:
        if expected_doc_id:
            expected_code = _doc_id_suffix(expected_doc_id)
            if declared_doc_number not in _doc_code_alternates(expected_code):
                mismatches.append(
                    f"doc_number={declared_doc_number!r} expected {expected_code!r}"
                )
        else:
            declared_code_type = _doc_code_type(declared_doc_number)
            if declared_code_type and declared_code_type != expected_doc_type:
                mismatches.append(
                    f"doc_number={declared_doc_number!r} has type {declared_code_type!r} "
                    f"expected {expected_doc_type!r}"
                )

    declared_target_id = _present(header.get("target_id"))
    if declared_target_id and expected_target_id and declared_target_id != expected_target_id:
        # the mention's header instructs the SHORT form
        # ("target_id: the regression") while expected_target_id is the canonical id, so an
        # unmanned worker that followed the instruction verbatim was structurally
        # 409'd. Accept the same alternate spellings doc_number already gets.
        expected_code = _doc_id_suffix(expected_target_id)
        if declared_target_id not in _doc_code_alternates(expected_code):
            mismatches.append(f"target_id={declared_target_id!r} expected {expected_target_id!r}")

    return "; ".join(mismatches) if mismatches else None


# task 2.3: a partial/unclosed --- frontmatter parse must no longer
# fail-open as "no identity declared". This runs before the existing
# identity-mismatch comparison so an ambiguous parse is rejected explicitly.
_FRONTMATTER_MALFORMED_COPY = {
    "ko": (
        "제출한 본문의 YAML 프론트매터(--- ... ---)를 확실하게 해석할 수 없습니다. "
        "닫히지 않았거나, 여러 key: value가 한 줄에 뭉쳐 들어와 일부만 인식됩니다. "
        "문서는 등록되지 않았습니다. 프론트매터의 줄바꿈을 바로잡아 다시 제출하세요."
    ),
    "en": (
        "The submitted body's YAML frontmatter (--- ... ---) could not be parsed "
        "reliably. It may be unclosed, or several key: value pairs are collapsed "
        "onto one line and only partially recognized. The document was not "
        "registered. Fix the frontmatter's line breaks and resubmit."
    ),
    "ja": (
        "送信された本文の YAML フロントマター（--- ... ---）を確実に解析できません。"
        "閉じられていないか、複数の key: value が1行にまとまり一部しか認識されません。"
        "文書は登録されていません。フロントマターの改行を直して再送してください。"
    ),
}


def _frontmatter_submission_guard(
    text: Optional[str],
    *,
    expected_project: str,
    expected_module: str,
    expected_group_id: str,
    expected_doc_type: str,
    expected_doc_id: Optional[str] = None,
    expected_target_id: Optional[str] = None,
    locale: str = "ko",
) -> Optional[JSONResponse]:
    """422 for an ambiguous/malformed --- frontmatter, 409 for a declared
    identity conflict, else None (nothing to reject).

    `_frontmatter_identity_mismatch` alone silently returns None (no
    mismatch) both when there is genuinely no conflict AND when the parse
    failed/partially succeeded — the two cases must not be conflated (NR0003:
    a collapsed frontmatter line that starts with an unchecked key, e.g.
    title, currently 200s with no identity fields ever compared). This runs
    `frontmatter_parse_is_ambiguous` first so the ambiguous case is rejected
    explicitly instead of falling through to "no mismatch found".
    """
    # Same BOM-aware test as the identity comparison below (and as the
    # normalizer): all three must agree on what counts as frontmatter, or a
    # BOM-prefixed malformed body walks past whichever one disagrees.
    if not _linter.looks_like_frontmatter(text):
        return None
    if _linter.frontmatter_parse_is_ambiguous(text):
        normalized_locale = template_provision.normalize_locale(locale)
        return _fail(
            422,
            _FRONTMATTER_MALFORMED_COPY.get(normalized_locale)
            or _FRONTMATTER_MALFORMED_COPY["ko"],
        )
    mismatch = _frontmatter_identity_mismatch(
        text,
        expected_project=expected_project,
        expected_module=expected_module,
        expected_group_id=expected_group_id,
        expected_doc_type=expected_doc_type,
        expected_doc_id=expected_doc_id,
        expected_target_id=expected_target_id,
    )
    if mismatch is not None:
        return _fail(
            409,
            "Frontmatter identity mismatch: submitted content declares another "
            f"document identity ({mismatch}). Re-send with this "
            "document's own content.",
        )
    return None


def _normalize_submission_body(text: str, *, where: str) -> tuple[str, list[dict]]:
    """Repair a collapsed next-document header. Best effort, never a gate.

    T0004 2.3 asks for the error *kinds* to be split from the *policy*. Repair
    is not a gate: an unexpected failure here must not turn an otherwise valid
    submission into a 500. It must not be invisible either — it is logged, the
    un-repaired original is returned, and the frontmatter gate below still runs
    on that text, so a malformed body is still rejected rather than stored.
    """
    try:
        return _linter.normalize_submission_header(text)
    except Exception as exc:  # noqa: BLE001 — deliberate: see docstring
        import LogAssist.log as logger

        logger.error(
            f"[inbox {where}] submission-header normalization failed "
            f"({type(exc).__name__}: {exc}); continuing with the un-normalized body"
        )
        return text, []


def _frontmatter_guard_internal_error(where: str, exc: BaseException) -> JSONResponse:
    """The frontmatter guard IS the gate, so an internal failure stops here.

    The previous ``except Exception: body_for_guards = <raw submission>`` around
    this call swallowed every error out of the ambiguity verdict and the
    identity comparison, restored the original body and went on to store it —
    no log, no error response, malformed input silently accepted. That is the
    fail-open T0004 2.3 explicitly prohibits. Failures here are observable and
    terminal, and stay distinct from the repair failure above, which is not a
    gate and does not reject anything.
    """
    import LogAssist.log as logger

    logger.error(
        f"[inbox {where}] frontmatter submission guard failed "
        f"({type(exc).__name__}: {exc}); submission rejected, nothing was stored"
    )
    return _fail(
        500,
        "Internal error while validating the submitted frontmatter. Nothing was "
        "registered. Retry the submission; if it keeps failing, report this "
        "document id.",
    )
