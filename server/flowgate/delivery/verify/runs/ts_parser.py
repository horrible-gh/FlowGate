"""TS document grammar: test cases, setup and teardown steps, and the assert check of a case."""
from __future__ import annotations

import json
import re
from typing import Optional

from flowgate.delivery.verify.runs.run_state import (
    MAX_CASES_PER_TS, MAX_SERVICES, MAX_SETUP_STEPS, MAX_TEARDOWN_STEPS, OUTPUT_TAIL_CHARS,
)


class TestCaseParseError(ValueError):
    def __init__(self, code: str, detail: str) -> None:
        super().__init__(detail)
        self.code = code
        self.detail = detail


# English aliases for the TS grammar. The parser accepts both names below and
# normalises field names through the aliases, so downstream logic keeps using the Korean canonical keys.
TEST_CASES_SECTION_NAMES = ("테스트 케이스", "Test Cases")
SETUP_SECTION_NAMES = ("테스트 준비", "Setup")
TEARDOWN_SECTION_NAMES = ("테스트 정리", "Teardown")

_FIELD_ALIASES = {
    "expect": "기대",
    "expected": "기대",
    "start": "기동",
    "wait": "대기",
}
_DISPLAY_FIELD = {"기대": "expect", "기동": "start", "대기": "wait"}

# the `assert` field key is never translated (like `cmd`),
# so it is not part of _FIELD_ALIASES/_DISPLAY_FIELD above.
_ASSERT_MODES = (
    "exit_code",
    "stdout_equals",
    "stdout_contains",
    "stdout_not_contains",
    "json_equals",
    "json_subset",
)


def _validate_assert_field(case_no: str, raw: str) -> None:
    """Validate an `assert: <mode>:<spec>` field at parse time (§1).

    Mode-name validity, the exit_code `:<N>` grammar, and JSON-literal syntax are
    checked here — dotted-path resolution and JSON stdout parsing depend on the
    command's actual output, so those stay a grading-time mismatch (§2's
    _evaluate_case_assertion), not a 422.
    """
    mode, sep, spec = raw.partition(":")
    mode = mode.strip()
    if mode not in _ASSERT_MODES:
        raise TestCaseParseError(
            "invalid_case_block", f"{case_no}: unknown assert mode '{mode}'"
        )
    if mode == "exit_code":
        if not sep:
            raise TestCaseParseError(
                "invalid_case_block",
                f"{case_no}: assert exit_code requires <mode>:<N>",
            )
        try:
            int(spec.strip())
        except ValueError as exc:
            raise TestCaseParseError(
                "invalid_case_block",
                f"{case_no}: assert exit_code value is not an integer: {spec.strip()!r}",
            ) from exc
    if mode == "json_equals":
        if "=" not in spec:
            raise TestCaseParseError(
                "invalid_case_block",
                f"{case_no}: assert json_equals requires <path>=<value>",
            )
        _, _, value_part = spec.partition("=")
        try:
            json.loads(value_part)
        except ValueError as exc:
            raise TestCaseParseError(
                "invalid_case_block",
                f"{case_no}: assert json_equals value is not valid JSON: {exc}",
            ) from exc
    elif mode == "json_subset":
        try:
            parsed = json.loads(spec)
        except ValueError as exc:
            raise TestCaseParseError(
                "invalid_case_block",
                f"{case_no}: assert json_subset value is not valid JSON: {exc}",
            ) from exc
        if not isinstance(parsed, dict):
            raise TestCaseParseError(
                "invalid_case_block",
                f"{case_no}: assert json_subset value must be a JSON object",
            )


def _normalize_field(field: str) -> str:
    return _FIELD_ALIASES.get(field.strip().lower(), field.strip())


def parse_test_cases(content: str) -> list[dict]:
    lines = (content or "").splitlines()
    headings = {f"## {name}" for name in TEST_CASES_SECTION_NAMES}
    section_start: Optional[int] = None
    for idx, line in enumerate(lines):
        if line.strip() in headings:
            section_start = idx + 1
            break
    if section_start is None:
        raise TestCaseParseError(
            "no_test_cases",
            "No '## Test Cases' section or zero valid case blocks.",
        )

    section: list[str] = []
    for line in lines[section_start:]:
        if line.startswith("## ") and not line.startswith("### "):
            break
        section.append(line)

    blocks: list[tuple[str, list[str]]] = []
    title: Optional[str] = None
    body: list[str] = []
    for line in section:
        if line.startswith("### "):
            if title is not None:
                blocks.append((title, body))
            title = line[4:].strip()
            body = []
        elif title is not None:
            body.append(line)
    if title is not None:
        blocks.append((title, body))

    if not blocks:
        raise TestCaseParseError(
            "no_test_cases",
            "No '## Test Cases' section or zero valid case blocks.",
        )
    if len(blocks) > MAX_CASES_PER_TS:
        raise TestCaseParseError(
            "invalid_case_block", f"case count exceeds {MAX_CASES_PER_TS}"
        )

    cases: list[dict] = []
    seen: set[str] = set()
    heading_re = re.compile(r"^(TC-\d+):\s*(.+)$")
    field_re = re.compile(r"^-\s*([^:]+):\s*(.*)$")
    for heading, block_lines in blocks:
        match = heading_re.match(heading)
        if match is None:
            raise TestCaseParseError(
                "invalid_case_block",
                f"{heading}: heading must be '### TC-{{n}}: {{title}}'",
            )
        case_no, case_title = match.group(1), match.group(2).strip()
        if case_no in seen:
            raise TestCaseParseError(
                "invalid_case_block", f"{case_no}: duplicate case number"
            )
        seen.add(case_no)

        fields: dict[str, str] = {}
        for line in block_lines:
            m = field_re.match(line.strip())
            if m:
                fields[_normalize_field(m.group(1))] = m.group(2).strip()
        cmd = _strip_wrapping_backticks(fields.get("cmd", "")).strip()
        expect = fields.get("기대", "").strip()
        if not cmd:
            raise TestCaseParseError(
                "invalid_case_block", f"{case_no}: required field 'cmd' missing"
            )
        if "\n" in cmd or "\r" in cmd:
            raise TestCaseParseError(
                "invalid_case_block", f"{case_no}: cmd must be a single line"
            )
        if not expect:
            raise TestCaseParseError(
                "invalid_case_block", f"{case_no}: required field 'expect' missing"
            )
        assert_raw = fields.get("assert", "").strip()
        if assert_raw:
            _validate_assert_field(case_no, assert_raw)
        cases.append(
            {
                "kind": "case",
                "case_no": case_no,
                "title": case_title,
                "cmd": cmd,
                "expect": expect,
                "assert_mode": assert_raw or None,
            }
        )
    return cases


def parse_test_plan(content: str) -> dict:
    return {
        "setup": _parse_step_section(
            content,
            SETUP_SECTION_NAMES,
            allowed={"cmd": "setup", "기동": "service", "대기": "wait"},
            prefix="SETUP",
            max_steps=MAX_SETUP_STEPS,
        ),
        "cases": parse_test_cases(content),
        "teardown": _parse_step_section(
            content,
            TEARDOWN_SECTION_NAMES,
            allowed={"cmd": "teardown"},
            prefix="CLEAN",
            max_steps=MAX_TEARDOWN_STEPS,
        ),
    }


def _parse_step_section(
    content: str,
    section_names: tuple[str, ...],
    *,
    allowed: dict[str, str],
    prefix: str,
    max_steps: int,
) -> list[dict]:
    section = _extract_h2_section(content, section_names)
    if section is None:
        return []

    # Error output is locale-neutral English. Parser aliases may remain Korean
    # internally, but must never leak into an en/ja API response.
    section_name = section_names[-1]
    allowed_display = "/".join(_DISPLAY_FIELD.get(k, k) for k in allowed)
    field_re = re.compile(r"^-\s*([^:]+):\s*(.*)$")
    steps: list[dict] = []
    service_count = 0
    for idx, raw in enumerate(section, start=1):
        line = raw.strip()
        if not line:
            continue
        if not line.startswith("-"):
            continue
        m = field_re.match(line)
        if m is None:
            raise TestCaseParseError(
                "invalid_case_block",
                f"{section_name}: step {len(steps) + 1} has no recognized field "
                f"(allowed: {allowed_display})",
            )
        field = _normalize_field(m.group(1))
        if field not in allowed:
            if section_name == "Teardown":
                detail = "Teardown: only 'cmd' is allowed"
            else:
                detail = (
                    f"{section_name}: step {len(steps) + 1} has no recognized field "
                    f"(allowed: {allowed_display})"
                )
            raise TestCaseParseError("invalid_case_block", detail)
        value = _strip_wrapping_backticks(m.group(2).strip()).strip()
        if not value:
            display_field = _DISPLAY_FIELD.get(field, field)
            raise TestCaseParseError(
                "invalid_case_block",
                f"{section_name}: step {len(steps) + 1} has empty '{display_field}'",
            )
        if "\n" in value or "\r" in value:
            raise TestCaseParseError(
                "invalid_case_block",
                f"{section_name}: step {len(steps) + 1} must be a single line",
            )
        kind = allowed[field]
        if kind == "service":
            service_count += 1
            if service_count > MAX_SERVICES:
                raise TestCaseParseError(
                    "invalid_case_block", f"{section_name}: service count exceeds {MAX_SERVICES}"
                )
        steps.append(
            {
                "kind": kind,
                "case_no": f"{prefix}-{len(steps) + 1}",
                "title": "",
                "cmd": value,
                "expect": "",
            }
        )
        if len(steps) > max_steps:
            raise TestCaseParseError(
                "invalid_case_block", f"{section_name}: step count exceeds {max_steps}"
            )
    return steps


def _extract_h2_section(content: str, section_names: tuple[str, ...]) -> Optional[list[str]]:
    lines = (content or "").splitlines()
    start: Optional[int] = None
    headers = {f"## {name}" for name in section_names}
    for idx, line in enumerate(lines):
        if line.strip() in headers:
            start = idx + 1
            break
    if start is None:
        return None
    section: list[str] = []
    for line in lines[start:]:
        if line.startswith("## ") and not line.startswith("### "):
            break
        section.append(line)
    return section


def _strip_wrapping_backticks(value: str) -> str:
    if len(value) >= 2 and value[0] == "`" and value[-1] == "`":
        return value[1:-1]
    return value


def _evaluate_case_assertion(
    assert_mode: str, exit_code: Optional[int], stdout: str
) -> tuple[str, str]:
    """Native comparator for a case's `assert: <mode>:<spec>` field (§2).

    Returns (actual, comparison_result) where comparison_result is the literal
    "match"/"mismatch" — never raises. exit_code/json_equals/json_subset specs are
    already validated at parse time (_validate_assert_field), so the int()/json.loads()
    calls below never actually fail for an admitted run; the fallbacks stay only as a
    defensive backstop.
    """
    mode, _, spec = assert_mode.partition(":")
    mode = mode.strip()
    if mode == "exit_code":
        try:
            expected = int(spec.strip())
        except ValueError:
            return "<invalid assert spec>", "mismatch"
        return str(exit_code), "match" if exit_code == expected else "mismatch"
    if mode == "stdout_equals":
        return _truncate_actual(stdout), "match" if stdout == spec else "mismatch"
    if mode == "stdout_contains":
        return _truncate_actual(stdout), "match" if spec in stdout else "mismatch"
    if mode == "stdout_not_contains":
        return _truncate_actual(stdout), "match" if spec not in stdout else "mismatch"
    if mode == "json_equals":
        path, _, value_raw = spec.partition("=")
        try:
            expected = json.loads(value_raw)
        except ValueError:
            return "<invalid assert spec>", "mismatch"
        try:
            parsed = json.loads(stdout)
        except ValueError:
            return "<non-json output>", "mismatch"
        try:
            actual_value = _resolve_dotted_path(parsed, path)
        except (KeyError, IndexError, TypeError):
            return "<path not found>", "mismatch"
        return _serialize_actual(actual_value), "match" if actual_value == expected else "mismatch"
    if mode == "json_subset":
        try:
            expected = json.loads(spec)
        except ValueError:
            return "<invalid assert spec>", "mismatch"
        try:
            parsed = json.loads(stdout)
        except ValueError:
            return "<non-json output>", "mismatch"
        return _serialize_actual(parsed), "match" if _is_json_subset(expected, parsed) else "mismatch"
    # Unreachable in practice: parse_test_cases._validate_assert_field already rejected
    # any mode outside _ASSERT_MODES before a run could be admitted.
    return "<unknown assert mode>", "mismatch"


def _truncate_actual(value: str) -> str:
    return value[-OUTPUT_TAIL_CHARS:]


def _serialize_actual(value) -> str:
    text = json.dumps(value, ensure_ascii=False) if isinstance(value, (dict, list)) else str(value)
    return text[-OUTPUT_TAIL_CHARS:]


def _resolve_dotted_path(obj, path: str):
    """Navigate a `.`-separated dotted path (numeric segments index into lists)."""
    current = obj
    for segment in path.split("."):
        if isinstance(current, list):
            if not re.fullmatch(r"-?\d+", segment):
                raise KeyError(path)
            current = current[int(segment)]
        elif isinstance(current, dict):
            if segment not in current:
                raise KeyError(path)
            current = current[segment]
        else:
            raise TypeError(path)
    return current


def _is_json_subset(expected, actual) -> bool:
    """True if every key/value in ``expected`` also matches in ``actual`` (recursive)."""
    if isinstance(expected, dict):
        if not isinstance(actual, dict):
            return False
        return all(
            key in actual and _is_json_subset(value, actual[key])
            for key, value in expected.items()
        )
    return expected == actual
