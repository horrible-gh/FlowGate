"""Specification TS / TSR test-report model.

redefines the two test documents without adding a third type:

* **TS** — a human-approved, structured *test specification*. Each case carries a Case ID,
  category, requirement/AC reference, precondition, input, procedure, expected result, check
  points, execution mode and a required flag. The shell ``cmd/expect/assert/setup/teardown``
  grammar is NOT part of it.
* **TSR** — a *test report*: one PASS/FAIL/BLOCKED/NOT_RUN verdict per TS Case ID, with the
  actual result, evidence, defect/reference and source identity, plus an overall verdict the
  server computes from the required cases.

The two TS grammars are separated by an explicit contract marker in the document's own
frontmatter (``test_contract_version: 2``), never by creation time or by guessing from the
body. A TS without the marker is a legacy executable TS (contract 1) and keeps
using ``test_run_service.parse_test_plan`` and the server-side runner unchanged (§5).

This module is pure: parsing, validation, result normalisation (explicit payload and JUnit
XML), Case ID mapping, overall computation and report rendering. Persistence and workflow
effects live in ``test_run_service``.
"""
from __future__ import annotations

import re
from typing import Any, Iterable, Optional

# The parts of this model live in the modules imported below; every name stays importable from here.
from flowgate.delivery.verify.runs.spec_normalize import (  # noqa: F401
    _clip, _normalize_evidence, _normalize_source_identity, chat_caller, chat_caller_line, human_result_by,
    normalize_result_by, normalize_results, normalize_source_identity, normalize_status, parse_junit_xml,
)
from flowgate.delivery.verify.runs.spec_report import (  # noqa: F401
    PENDING, _PENDING_STRINGS, _REPORT_STRINGS, _cell, render_pending_report_markdown, render_report_markdown,
    scenario_words,
)
from flowgate.delivery.verify.runs.spec_rows import (  # noqa: F401
    _CASE_META_KEYS, _SEVERITY, _counts, case_basis_stale, case_result_counts, case_row_to_meta, compute_overall,
    current_source_rows, evidence_counts, fill_case_basis, gate_error_code, load_result_meta, map_results,
    normalize_evidence_tag, normalize_remark, normalize_remark_reply, normalize_remark_state, record_rows_on_source,
    remark_counts, shape_remark, stored_case_to_row,
)
from flowgate.delivery.verify.runs.spec_terms import (  # noqa: F401
    CASE_EXECUTIONS, CASE_RESULTS, CASE_REVIEW_KEYS, CASE_REVIEW_RESULTS, CASE_TIMEOUT_DEFAULT, CASE_TIMEOUT_RANGE,
    CATEGORIES, CHECKERS, CHECK_METHODS, CONTRACT_KEY, CONTRACT_LEGACY, CONTRACT_SPEC, EVIDENCE_KINDS,
    EVIDENCE_TAG_KEY, EVIDENCE_TAG_KINDS, EXECUTION_MODES, MAX_EVIDENCE_PER_RESULT, MAX_FIELD_CHARS,
    MAX_JUNIT_BYTES, MAX_REMARK_CHARS, MAX_REMARK_REPLY_CHARS, MAX_RESULTS, MAX_REVIEW_NOTE_CHARS, MAX_SPEC_CASES,
    OPTIONAL_SPEC_FIELDS, READ_ONLY_SPEC_FIELDS, REMARK_AUTHOR_KINDS, REMARK_PHASES, REMARK_STATES,
    REQUIRED_CASE_FIELDS, REQUIRED_SPEC_FIELDS, RESULT_ACTOR_KINDS, SPEC_FIELDS, SPEC_SECTION_NAMES, STATUSES,
    SUPPORTED_CONTRACTS, SpecResultError, _CASE_HEADING_RE, _CHECK_BY_MODE, _FALSE_WORDS, _FIELD_ALIASES, _FIELD_RE,
    _JUNIT_ID_RE, _LEGACY_FIELDS, _MODE_BY_CHECKER, _NUMBERED_ID_RE, _RESULT_BY_STATUS, _SIGNATURE_KEYS,
    _SPEC_SECTION_BY_LOCALE, _STATUS_BY_RESULT, _TRUE_WORDS, _err, case_check, case_execution_of, case_id_key,
    case_result_of, case_review_result_of, case_signature, check_of_mode, merged_content, mode_of_check,
    normalize_case_id, parse_bool, status_of_case_result,
)


# ── Contract marker ──────────────────────────────────────────────────────────────


def split_frontmatter(content: str) -> tuple[dict, str, str]:
    """Return ``(fields, frontmatter_block, body)``.

    ``frontmatter_block`` is the raw ``---`` … ``---`` text (without trailing newline) or an
    empty string, so an editor can round-trip it untouched.
    """
    text = (content or "").replace("\r\n", "\n")
    lines = text.split("\n")
    if not lines or lines[0].strip() != "---":
        return {}, "", text
    end = next((i for i in range(1, len(lines)) if lines[i].strip() == "---"), None)
    if end is None:
        return {}, "", text
    block = "\n".join(lines[: end + 1])
    body = "\n".join(lines[end + 1:])
    fields: dict = {}
    for line in lines[1:end]:
        key, sep, value = line.partition(":")
        if sep and key.strip() and not key.startswith((" ", "\t")):
            fields[key.strip()] = value.strip().strip('"').strip("'")
    return fields, block, body


def detect_contract_version(content: str) -> Optional[int]:
    """1 for a TS without the marker (legacy executable), else the declared integer.

    Returns ``None`` when the marker is present but not an integer — the caller reports it
    as ``unsupported_contract`` rather than falling back to the legacy parser.
    """
    fields, _block, _body = split_frontmatter(content)
    raw = fields.get(CONTRACT_KEY)
    if raw is None or raw == "":
        return CONTRACT_LEGACY
    try:
        return int(str(raw).strip())
    except ValueError:
        return None


def is_spec_content(content: str) -> bool:
    return detect_contract_version(content) == CONTRACT_SPEC


def case_errors(content: str) -> list[dict]:
    """Why a TS body holds no case a run can take ([] = it holds one or more).

    A specification (contract 2) needs ``parse_spec`` to read one or more cases with no error; a TS without the
    contract marker (legacy executable) needs its ``## Test Cases`` blocks to parse. A description with no case block
    is neither -- it used to pass as a "legacy" TS and leave a scenario of zero cases.
    """
    text = content or ""
    version = detect_contract_version(text)
    if version == CONTRACT_SPEC:
        parsed = parse_spec(text)
        if parsed["errors"]:
            return parsed["errors"]
        return [] if parsed["cases"] else [_err("no_cases", "The specification has no '### <Case ID>: <title>' case.")]
    if version != CONTRACT_LEGACY:
        return parse_spec(text)["errors"]
    from flowgate.delivery.verify.runs import service as test_run_service  # noqa: PLC0415 — the legacy parser
    try:
        cases = test_run_service.parse_test_cases(text)
    except test_run_service.TestCaseParseError as exc:
        return [_err("no_cases", f"No test case: {exc}. Write the scenario as a specification "
                                 f"({CONTRACT_KEY}: {CONTRACT_SPEC}) with a '## {SPEC_SECTION_NAMES[0]}' section "
                                 "and one or more '### TC-001: <title>' cases.")]
    return [] if cases else [_err("no_cases", "No test case.")]


def has_cases(content: str) -> bool:
    """The TS body holds one or more cases a run can take (``case_errors`` is empty)."""
    return not case_errors(content)


def ensure_spec_frontmatter(block: str) -> str:
    """Return a frontmatter block that declares contract 2, keeping every other line."""
    if not block:
        return f"---\n{CONTRACT_KEY}: {CONTRACT_SPEC}\n---"
    lines = block.split("\n")
    inner = [ln for ln in lines[1:-1] if not ln.split(":", 1)[0].strip() == CONTRACT_KEY]
    return "\n".join(["---", *inner, f"{CONTRACT_KEY}: {CONTRACT_SPEC}", "---"])


# ── Specification parsing / validation ──────────────────────────────────────────


def _section_lines(body: str) -> Optional[list[str]]:
    lines = body.split("\n")
    headings = {f"## {name}" for name in SPEC_SECTION_NAMES}
    start = next((i + 1 for i, ln in enumerate(lines) if ln.strip() in headings), None)
    if start is None:
        return None
    out: list[str] = []
    for line in lines[start:]:
        if line.startswith("## ") and not line.startswith("### "):
            break
        out.append(line)
    return out


def parse_spec(content: str) -> dict:
    """Parse a specification TS. Never raises; every problem is an entry in ``errors``.

    Returns ``{"contract_version", "title", "cases", "errors"}``. ``cases`` holds the
    cases that could be read (even when other cases have errors) so an editor can show and
    fix them; approval/result admission require ``errors == []``.
    """
    version = detect_contract_version(content)
    _fields, _block, body = split_frontmatter(content)
    title = next(
        (ln[2:].strip() for ln in body.split("\n") if ln.startswith("# ")), ""
    )
    errors: list[dict] = []
    if version != CONTRACT_SPEC:
        errors.append(_err(
            "unsupported_contract",
            f"{CONTRACT_KEY} must be {CONTRACT_SPEC} for a specification TS "
            f"(found {version!r}).",
        ))
        return {"contract_version": version, "title": title, "cases": [], "errors": errors}

    section = _section_lines(body)
    if section is None:
        errors.append(_err(
            "missing_spec_section",
            "No '## Test Specification' (## 시험 사양 / ## 試験仕様) section.",
        ))
        return {"contract_version": version, "title": title, "cases": [], "errors": errors}

    blocks: list[tuple[str, list[str]]] = []
    heading: Optional[str] = None
    lines: list[str] = []
    for line in section:
        if line.startswith("### "):
            if heading is not None:
                blocks.append((heading, lines))
            heading, lines = line[4:].strip(), []
        elif heading is not None:
            lines.append(line)
    if heading is not None:
        blocks.append((heading, lines))
    if not blocks:
        errors.append(_err("no_cases", "The specification has no '### <Case ID>: <title>' case."))
        return {"contract_version": version, "title": title, "cases": [], "errors": errors}
    if len(blocks) > MAX_SPEC_CASES:
        errors.append(_err("too_many_cases", f"At most {MAX_SPEC_CASES} cases are allowed."))

    cases: list[dict] = []
    seen: dict[str, str] = {}
    for heading, block_lines in blocks[:MAX_SPEC_CASES]:
        match = _CASE_HEADING_RE.match(heading)
        if match is None:
            errors.append(_err(
                "invalid_case_heading",
                f"'{heading}': a case heading must be '### <Case ID>: <title>' "
                "(e.g. '### TC-001: ...').",
            ))
            continue
        case_id = normalize_case_id(match.group(1))
        case_title = match.group(2).strip()
        key = case_id_key(case_id)
        if key in seen:
            errors.append(_err(
                "duplicate_case_id",
                f"{case_id}: duplicate Case ID (already used by {seen[key]}).",
                case_id=case_id,
            ))
            continue
        seen[key] = case_id
        values: dict[str, str] = {}
        current: Optional[str] = None
        for raw in block_lines:
            if not raw.strip():
                continue
            stripped = raw.strip()
            field_match = _FIELD_RE.match(stripped) if not raw.startswith((" ", "\t")) else None
            if field_match:
                name = field_match.group(1).strip()
                lowered = name.lower()
                if lowered in _LEGACY_FIELDS or name in _LEGACY_FIELDS:
                    errors.append(_err(
                        "legacy_field_in_spec",
                        f"{case_id}: '{name}' is a legacy executable-TS field and is not "
                        f"allowed in a specification TS ({CONTRACT_KEY}: {CONTRACT_SPEC}).",
                        case_id=case_id, field=name,
                    ))
                    current = None
                    continue
                canonical = _FIELD_ALIASES.get(lowered) or _FIELD_ALIASES.get(name)
                if canonical is None:
                    errors.append(_err(
                        "unknown_field",
                        f"{case_id}: unknown field '{name}'.", case_id=case_id, field=name,
                    ))
                    current = None
                    continue
                values[canonical] = field_match.group(2).strip()
                current = canonical
            elif current is not None:
                # Continuation line (indented, or a bare numbered step) of the last field.
                joined = values.get(current, "")
                values[current] = f"{joined}\n{stripped}" if joined else stripped
        case = _build_case(case_id, case_title, values, errors)
        cases.append(case)

    return {"contract_version": version, "title": title, "cases": cases, "errors": errors}


def _build_case(case_id: str, title: str, values: dict, errors: list[dict]) -> dict:
    if not title:
        errors.append(_err("missing_field", f"{case_id}: title is required.",
                           case_id=case_id, field="title"))
    # A case that names its execution_mode and no check is an earlier case: it keeps the
    # rules it was written under. Every other case is judged as a case.
    earlier = "execution_mode" in values and "check" not in values
    for field in (REQUIRED_SPEC_FIELDS if earlier else REQUIRED_CASE_FIELDS):
        if not (values.get(field) or "").strip():
            errors.append(_err("missing_field", f"{case_id}: required field '{field}' missing.",
                               case_id=case_id, field=field))
    check, checker = case_check(values)
    if not earlier:
        if check and check not in CHECK_METHODS:
            errors.append(_err(
                "invalid_check",
                f"{case_id}: check must be one of {', '.join(CHECK_METHODS)} (got '{check}').",
                case_id=case_id, field="check",
            ))
        raw_checker = (values.get("checker") or "").strip().lower()
        if raw_checker and raw_checker not in CHECKERS:
            errors.append(_err(
                "invalid_checker",
                f"{case_id}: checker must be one of {', '.join(CHECKERS)} (got '{raw_checker}').",
                case_id=case_id, field="checker",
            ))
            checker = None
    category = (values.get("category") or "").strip().lower()
    if category and category not in CATEGORIES:
        errors.append(_err(
            "invalid_category",
            f"{case_id}: category must be one of {', '.join(CATEGORIES)} (got '{category}').",
            case_id=case_id, field="category",
        ))
    mode = (values.get("execution_mode") or "").strip().lower()
    if earlier and mode and mode not in EXECUTION_MODES:
        errors.append(_err(
            "invalid_execution_mode",
            f"{case_id}: execution_mode must be one of {', '.join(EXECUTION_MODES)} "
            f"(got '{mode}').",
            case_id=case_id, field="execution_mode",
        ))
    if not earlier:
        # The runner and the gate still read execution_mode; it follows the check.
        mode = mode_of_check(check, checker) or ""
    if check not in CHECK_METHODS:
        check, checker = "", None
    required_raw = values.get("required")
    required = parse_bool(required_raw) if required_raw not in (None, "") else None
    if required_raw not in (None, "") and required is None:
        errors.append(_err(
            "invalid_required",
            f"{case_id}: required must be true or false (got '{required_raw}').",
            case_id=case_id, field="required",
        ))
    timeout_raw = (values.get("timeout_sec") or "").strip()
    timeout = case_timeout_value(timeout_raw)
    if timeout_raw and timeout is None:
        errors.append(_err(
            "invalid_timeout",
            f"{case_id}: timeout_sec must be a whole number of seconds (got '{timeout_raw}').",
            case_id=case_id, field="timeout_sec",
        ))
    for field, value in values.items():
        if len(value) > MAX_FIELD_CHARS:
            errors.append(_err("field_too_long",
                               f"{case_id}: '{field}' exceeds {MAX_FIELD_CHARS} characters.",
                               case_id=case_id, field=field))
    return {
        "case_id": case_id,
        "title": title,
        "category": category or None,
        "requirement": values.get("requirement") or "",
        "content": merged_content(values),
        "check": check or None,
        "checker": checker,
        "execution_mode": mode or None,
        "required": True if required is None else required,
        "precondition": values.get("precondition") or "",
        "input": values.get("input") or "",
        "procedure": values.get("procedure") or "",
        "expected": values.get("expected") or "",
        "check_points": values.get("check_points") or "",
        "automation_ref": values.get("automation_ref") or "",
        "run_command": values.get("run_command") or "",
        "run_cwd": values.get("run_cwd") or "",
        # Only a code case runs a command; a manual case keeps no time limit.
        "timeout_sec": timeout if check == "code" or mode == "automated" else None,
        "test_assets": values.get("test_assets") or "",
    }


def case_timeout_value(raw: Any) -> Optional[int]:
    """Seconds of a written time limit, moved inside CASE_TIMEOUT_RANGE; None if not a number."""
    if isinstance(raw, bool):
        return None
    if isinstance(raw, int):
        number = raw
    else:
        text = str(raw if raw is not None else "").strip()
        if not re.fullmatch(r"[+-]?\d+", text):
            return None
        number = int(text)
    low, high = CASE_TIMEOUT_RANGE
    return min(high, max(low, number))


def case_timeout(case: dict, fallback: Optional[int] = None) -> int:
    """The seconds one code case may run: its own limit, else ``fallback``, else the default."""
    own = case_timeout_value(case.get("timeout_sec")) if case.get("timeout_sec") not in (None, "") else None
    if own is not None:
        return own
    if fallback is not None:
        return case_timeout_value(fallback) or CASE_TIMEOUT_DEFAULT
    return CASE_TIMEOUT_DEFAULT


def validate_cases_payload(cases: Any) -> tuple[list[dict], list[dict]]:
    """Validate a structured-editor payload by rendering and re-parsing it.

    One grammar, one validator: the editor never has a second, looser rule set than the
    document body it produces.
    """
    if not isinstance(cases, list):
        return [], [_err("invalid_payload", "cases must be a list.")]
    if not cases:
        # Deleting the last case leaves an empty specification to author again; approval
        # and result intake still refuse it through parse_spec's ``no_cases``.
        return [], []
    body = render_spec_body(cases, title="validation")
    parsed = parse_spec(f"---\n{CONTRACT_KEY}: {CONTRACT_SPEC}\n---\n{body}")
    return parsed["cases"], parsed["errors"]


_RUN_SETTINGS = ("execution_mode", "automation_ref", "run_command", "run_cwd")


def unrunnable_case_errors(cases: list[dict], previous: list[dict]) -> list[dict]:
    """The editor's run check: an automated Case it changed must be runnable.

    Only a Case that is new or whose execution settings differ from ``previous`` (the
    stored cases) is judged, so a save never fails on a Case it did not touch. The judgment
    is the Automation Locator's -- the same one the run uses. Each refusal is a
    ``run_command`` field error with the locator's capability as its code.
    """
    from flowgate.delivery.verify.runs import basis as test_basis_service

    stored = {case_id_key(case["case_id"]): case for case in previous}
    errors = []
    for case in cases:
        if case.get("execution_mode") != "automated":
            continue
        before = stored.get(case_id_key(case["case_id"]))
        if before is not None and all((before.get(key) or "") == (case.get(key) or "")
                                      for key in _RUN_SETTINGS):
            continue
        loc = test_basis_service.locator(case)
        if loc["capability"] in ("case_selectable", "suite_only"):
            continue
        detail = f" ({loc['reason']})" if loc.get("reason") else ""
        errors.append(_err(loc["capability"], f"{case['case_id']}: run_command cannot run "
                           f"({loc['capability']}){detail}.", case_id=case["case_id"],
                           field="run_command"))
    return errors


# ── Canonical rendering (structured editor → document body) ─────────────────────


def _render_value(value: Any) -> str:
    text = str(value if value is not None else "").replace("\r\n", "\n").strip()
    if "\n" not in text:
        return text
    first, *rest = text.split("\n")
    return "\n".join([first, *(f"  {line.strip()}" for line in rest)])


def render_spec_body(cases: Iterable[dict], *, title: str, locale: str = "ko",
                     intro: str = "") -> str:
    """Canonical Markdown body (no frontmatter) for a list of structured cases."""
    section = _SPEC_SECTION_BY_LOCALE.get(locale) or _SPEC_SECTION_BY_LOCALE["ko"]
    out = [f"# {title}".rstrip(), ""]
    if intro.strip():
        out.extend([intro.strip(), ""])
    out.extend([f"## {section}", ""])
    for case in cases:
        if not isinstance(case, dict):
            continue
        case_id = normalize_case_id(str(case.get("case_id") or ""))
        out.append(f"### {case_id}: {str(case.get('title') or '').strip()}".rstrip())
        check, checker = case_check(case)
        for field in SPEC_FIELDS:
            value = case.get(field)
            if field == "content":
                value = merged_content(case)
            elif field == "check":
                value = check
            elif field == "checker":
                value = checker
            elif field in ("run_command", "timeout_sec") and check == "manual":
                # A manual case has no command (nor its time limit); one left from before is dropped.
                value = ""
            elif field == "required":
                # Every case counts; only a case kept as optional says so.
                parsed = parse_bool(value)
                if value in (None, "") or parsed is True:
                    continue
                value = "false" if parsed is False else str(value)
            if field in OPTIONAL_SPEC_FIELDS and not str(value or "").strip():
                continue
            out.append(f"- {field}: {_render_value(value)}".rstrip())
        out.append("")
    return "\n".join(out).rstrip() + "\n"


def render_spec_document(cases: Iterable[dict], *, title: str, frontmatter_block: str = "",
                         locale: str = "ko", intro: str = "", trailing_body: str = "") -> str:
    block = ensure_spec_frontmatter(frontmatter_block)
    content = f"{block}\n{render_spec_body(cases, title=title, locale=locale, intro=intro)}"
    suffix = trailing_body.strip("\n")
    return content if not suffix.strip() else f"{content.rstrip()}\n\n{suffix}\n"


def replace_spec_cases(content: str, cases: Iterable[dict], *, title: str, locale: str = "ko") -> str:
    """Replace only the specification section; prose outside it is never re-rendered."""
    _fields, block, body = split_frontmatter(content)
    lines = body.splitlines(keepends=True)
    headings = {f"## {name}" for name in SPEC_SECTION_NAMES}
    start = next((i for i, line in enumerate(lines) if line.strip() in headings), None)
    section = render_spec_body(cases, title=title, locale=locale).split("\n", 2)[2]
    if start is None:
        prefix = body if any(line.startswith("# ") for line in lines) else f"# {title}\n\n" + body
        if prefix and not prefix.endswith("\n"):
            prefix += "\n"
        body = prefix + "\n" + section
    else:
        end = next((i for i in range(start + 1, len(lines)) if lines[i].startswith("## ")), len(lines))
        body = "".join(lines[:start]) + section + "".join(lines[end:])
    return ensure_spec_frontmatter(block) + "\n" + body


def brief_parts(content: str) -> tuple[str, str, str]:
    """Keep frontmatter/title and every H2 section apart from editable introductory prose."""
    _fields, block, body = split_frontmatter(content)
    lines = body.splitlines(keepends=True)
    first_section = next((i for i, line in enumerate(lines) if line.startswith("## ")), len(lines))
    title = next((i for i in range(first_section) if lines[i].startswith("# ")), None)
    start = title + 1 if title is not None else 0
    end = next((i for i in range(start, len(lines)) if lines[i].startswith("## ")), len(lines))
    prefix = (block + "\n" if block else "") + "".join(lines[:start])
    return prefix, "".join(lines[start:end]).strip(), "".join(lines[end:])


def replace_brief(content: str, text: str) -> str:
    prefix, _old, suffix = brief_parts(content)
    return prefix + "\n" + text.strip() + "\n\n" + suffix


def spec_trailing_body(content: str) -> str:
    """Preserve everything after the spec's next H2, using the parser's boundary.

    No spec section means the whole body remains intro; never duplicate it here.
    The suffix comes from the current server document, not an editor's old copy.
    """
    _fields, _block, body = split_frontmatter(content)
    lines = body.split("\n")
    headings = {f"## {name}" for name in SPEC_SECTION_NAMES}
    start = next((i + 1 for i, line in enumerate(lines) if line.strip() in headings), None)
    if start is None:
        return ""
    end = next((i for i in range(start, len(lines))
                if lines[i].startswith("## ") and not lines[i].startswith("### ")), None)
    return "" if end is None else "\n".join(lines[end:]).strip("\n")


def spec_intro(content: str) -> str:
    """Free text between the H1 title and the specification section (kept on re-render)."""
    _fields, _block, body = split_frontmatter(content)
    lines = body.split("\n")
    headings = {f"## {name}" for name in SPEC_SECTION_NAMES}
    out: list[str] = []
    started = not any(line.startswith("# ") for line in lines)
    for line in lines:
        if not started:
            if line.startswith("# "):
                started = True
            continue
        if line.strip() in headings:
            break
        out.append(line)
    return "\n".join(out).strip()
