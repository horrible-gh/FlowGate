"""The words of the specification TS model: its constants, the result error and the case helpers built on them."""
from __future__ import annotations

import re
from typing import Any, Optional

CONTRACT_LEGACY = 1
CONTRACT_SPEC = 2
SUPPORTED_CONTRACTS = (CONTRACT_LEGACY, CONTRACT_SPEC)
CONTRACT_KEY = "test_contract_version"

# The H2 section holding the cases. Grammar tokens: every spelling below parses in every
# locale; the canonical renderer picks the one matching the document locale.
SPEC_SECTION_NAMES = ("시험 사양", "Test Specification", "試験仕様")
_SPEC_SECTION_BY_LOCALE = {"ko": "시험 사양", "en": "Test Specification", "ja": "試験仕様"}

CATEGORIES = ("normal", "negative", "boundary", "regression")
# automated = the server runs its code; ai = an AI worker checks it and records the result;
# manual = a person checks it; external = recorded from outside. Only automated is server-run.
EXECUTION_MODES = ("automated", "ai", "manual", "external")
STATUSES = ("PASS", "FAIL", "BLOCKED", "NOT_RUN")

# ── Scenario-case shape ────────────────────────────────────────────────────
# A case is checked one of two ways: ``code`` (the server runs its command) or ``manual``
# (someone checks it by hand and records the result). For a manual case ``checker`` says who
# checks it. The four execution modes above are still read: a document or a stored result
# written with them maps onto the two checks, and is written back in the new words on save.
CHECK_METHODS = ("code", "manual")
CHECKERS = ("ai", "human", "external")
_CHECK_BY_MODE = {
    "automated": ("code", None), "ai": ("manual", "ai"),
    "manual": ("manual", "human"), "external": ("manual", "external"),
}
_MODE_BY_CHECKER = {"ai": "ai", "human": "manual", "external": "external"}
# The result of a case as the screens and the APIs word it. The stored verdict column keeps
# its four tokens (the gate reads them); ``BLOCKED`` is read and shown as ``skip``.
CASE_RESULTS = ("not_run", "pass", "fail", "skip")
_RESULT_BY_STATUS = {"NOT_RUN": "not_run", "PASS": "pass", "FAIL": "fail", "BLOCKED": "skip"}
_STATUS_BY_RESULT = {value: key for key, value in _RESULT_BY_STATUS.items()}
RESULT_ACTOR_KINDS = ("ai", "human")
# The two values of a case. ``execution`` is what was done with it: ``not_run``, ``done`` (its check
# ran to the end, whatever it showed), ``broken`` (it could not run or broke off) or ``skipped`` (left out on
# purpose, with its skip reason). The execution AI and the server's case run write it through the stored verdict column:
# PASS / FAIL read as done, BLOCKED with a skip reason as skipped, BLOCKED without one as broken, NOT_RUN as not_run.
# ``review_result`` is the review AI's judgement of the case: ``not_run``, ``pass`` or ``fail``,
# with its note. A case stored before it, and a case run again since, reads not_run.
CASE_EXECUTIONS = ("not_run", "done", "broken", "skipped")
CASE_REVIEW_RESULTS = ("not_run", "pass", "fail")
CASE_REVIEW_KEYS = ("review_result", "review_note", "reviewed_by", "reviewed_at")
MAX_REVIEW_NOTE_CHARS = 4000
# A remark on a case: who wrote it, in which AI stage, and whether it is still open.
REMARK_PHASES = ("case_write", "test_run")
REMARK_STATES = ("open", "resolved")
REMARK_AUTHOR_KINDS = ("ai", "human")
MAX_REMARK_CHARS = 4000
MAX_REMARK_REPLY_CHARS = 500
# The tag a flow attachment carries when it is a case's evidence (meta field ``test_evidence``).
EVIDENCE_TAG_KEY = "test_evidence"
EVIDENCE_TAG_KINDS = ("input", "log", "output")
EVIDENCE_KINDS = (
    "text", "log", "structured", "file", "attachment", "screenshot", "url", "manual_note",
)

MAX_SPEC_CASES = 200
MAX_RESULTS = 1000
MAX_FIELD_CHARS = 4000
MAX_EVIDENCE_PER_RESULT = 20
MAX_JUNIT_BYTES = 5 * 1024 * 1024

# Canonical field keys (grammar tokens, never translated — the same convention as ``cmd``)
# in render order, plus the aliases a human or an AI may type.
# ``content`` / ``check`` / ``checker`` are the case fields. A case is written with them;
# ``requirement`` / ``precondition`` / ``execution_mode`` are read from a document saved
# before them and are not written again (their text is carried in ``content`` / ``check``).
SPEC_FIELDS = (
    "content", "procedure", "expected", "check", "checker", "run_command", "run_cwd",
    "timeout_sec", "required", "category", "input", "check_points", "automation_ref",
    "test_assets",
)
# a code case's own time limit in seconds. A value outside the range is moved to the nearest
# edge; a case without one runs with its test card's code run time (``auto_case_timeout_sec``),
# else the runner's own default, else this system default (2 minutes). A new case starts from
# the user's own default (``run_defaults``).
CASE_TIMEOUT_RANGE = (60, 1800)
CASE_TIMEOUT_DEFAULT = 120
# Read from an earlier document, never rendered.
READ_ONLY_SPEC_FIELDS = ("requirement", "precondition", "execution_mode")
# Optional fields rendered only when set, so a document without them round-trips unchanged.
# run_command is the program and arguments that run an automated Case; the
# test files it names, if any, are recorded in the run's basis. automation_ref (a target) and run_cwd (where it runs) are kept for Cases
# saved with them; the editor no longer writes them for a new command.
OPTIONAL_SPEC_FIELDS = (
    "content", "checker", "run_command", "category", "input", "check_points",
    "automation_ref", "run_cwd", "timeout_sec", "test_assets",
)
# ``required`` is not listed: an absent flag means required (stop the next step on failure),
# the same default the structured editor gives a new case and the client reads.
REQUIRED_SPEC_FIELDS = (
    "category", "requirement", "execution_mode", "procedure", "expected", "check_points",
)
# What a case written with ``check`` must carry; the list above stays the rule of a case
# still written with ``execution_mode`` (an earlier document reads exactly as it did).
REQUIRED_CASE_FIELDS = ("procedure", "expected", "check")
_FIELD_ALIASES = {
    "category": "category", "kind": "category", "분류": "category", "分類": "category",
    "requirement": "requirement", "requirements": "requirement",
    "requirement_ref": "requirement", "covers": "requirement", "대상": "requirement",
    "검증 대상": "requirement", "요구사항": "requirement", "対象": "requirement",
    "execution_mode": "execution_mode", "mode": "execution_mode",
    "content": "content", "내용": "content", "内容": "content",
    "check": "check", "확인": "check", "확인 방식": "check", "確認": "check",
    "checker": "checker", "확인자": "checker", "確認者": "checker",
    "실행 방식": "execution_mode", "実行方式": "execution_mode",
    "required": "required", "필수": "required", "必須": "required",
    "precondition": "precondition", "preconditions": "precondition",
    "전제조건": "precondition", "전제": "precondition", "前提条件": "precondition",
    "前提": "precondition",
    "input": "input", "inputs": "input", "입력": "input", "입력/조건": "input",
    "入力": "input",
    "procedure": "procedure", "steps": "procedure", "절차": "procedure",
    "시험 절차": "procedure", "手順": "procedure",
    "expected": "expected", "expect": "expected", "기대": "expected",
    "기대 결과": "expected", "期待結果": "expected", "期待": "expected",
    "check_points": "check_points", "checkpoints": "check_points",
    "확인 관점": "check_points", "確認観点": "check_points",
    "automation_ref": "automation_ref", "자동화 참조": "automation_ref",
    "실행 대상": "automation_ref", "実行対象": "automation_ref",
    "run_command": "run_command", "실행 명령": "run_command", "実行コマンド": "run_command",
    "run_cwd": "run_cwd", "실행 위치": "run_cwd", "実行場所": "run_cwd",
    "timeout_sec": "timeout_sec", "timeout": "timeout_sec", "시간 제한": "timeout_sec",
    "時間制限": "timeout_sec",
    "test_assets": "test_assets", "시험 자산": "test_assets",
}
# Legacy executable-TS field names. Inside a contract-2 TS they are a boundary violation,
# not a silently ignored extra: the whole point of the marker is that a specification TS is
# never half-read as an executable one ("legacy parser fallback must not misread").
_LEGACY_FIELDS = {"cmd", "assert", "기동", "start", "대기", "wait"}

_TRUE_WORDS = {"true", "yes", "y", "1", "required", "필수", "必須", "o"}
_FALSE_WORDS = {"false", "no", "n", "0", "optional", "선택", "任意", "x"}

_CASE_HEADING_RE = re.compile(r"^([A-Za-z][A-Za-z0-9]*(?:-[A-Za-z0-9]+)+)\s*:\s*(.*)$")
_FIELD_RE = re.compile(r"^-\s*([^:]+?)\s*:\s?(.*)$")
_NUMBERED_ID_RE = re.compile(r"^([A-Z][A-Z0-9]*)-0*(\d+)$")
_JUNIT_ID_RE = re.compile(r"(?<![A-Za-z0-9])TC[-_]?(\d+)(?![0-9])", re.IGNORECASE)


class SpecResultError(ValueError):
    """A result submission that cannot be accepted (422)."""

    def __init__(self, code: str, detail: str, errors: Optional[list] = None) -> None:
        super().__init__(detail)
        self.code = code
        self.detail = detail
        self.errors = errors or []


def normalize_case_id(raw: str) -> str:
    return (raw or "").strip().upper()


def case_id_key(case_id: str) -> str:
    """Matching key: ``TC-1`` / ``tc-001`` / ``TC-0001`` are the same case."""
    norm = normalize_case_id(case_id).replace("_", "-")
    match = _NUMBERED_ID_RE.match(norm)
    if match:
        return f"{match.group(1)}-{int(match.group(2))}"
    return norm


def parse_bool(raw: Any) -> Optional[bool]:
    if isinstance(raw, bool):
        return raw
    word = str(raw or "").strip().lower()
    if word in _TRUE_WORDS:
        return True
    if word in _FALSE_WORDS:
        return False
    return None


def _err(code: str, message: str, *, case_id: Optional[str] = None,
         field: Optional[str] = None) -> dict:
    return {"code": code, "case_id": case_id, "field": field, "message": message}


def check_of_mode(mode: Any) -> tuple[Optional[str], Optional[str]]:
    """``(check, checker)`` of an execution mode; ``(None, None)`` for an unknown one."""
    return _CHECK_BY_MODE.get(str(mode or "").strip().lower(), (None, None))


def mode_of_check(check: Any, checker: Any = None) -> Optional[str]:
    """The execution mode the runner reads for a check (a manual case defaults to ``ai``)."""
    word = str(check or "").strip().lower()
    if word == "code":
        return "automated"
    if word == "manual":
        return _MODE_BY_CHECKER.get(str(checker or "").strip().lower(), "ai")
    return None


def merged_content(case: dict) -> str:
    """The case's content; an earlier case reads its requirement and precondition as one."""
    own = str(case.get("content") or "").strip()
    if own:
        return own
    return "\n".join(part for part in (
        str(case.get("requirement") or "").strip(), str(case.get("precondition") or "").strip(),
    ) if part)


def case_check(case: dict) -> tuple[str, Optional[str]]:
    """``(check, checker)`` of a case dict in either wording; ``check`` wins when both are set.

    An unknown word is returned as it is so the validator can name it.
    """
    check = str(case.get("check") or "").strip().lower()
    checker = str(case.get("checker") or "").strip().lower() or None
    if check:
        return check, (checker if check == "manual" else None)
    mode = str(case.get("execution_mode") or "").strip().lower()
    derived, who = check_of_mode(mode)
    return (derived or mode), (checker or who if derived == "manual" else None)


def case_execution_of(status: Any, skip_reason: Any = None) -> str:
    """execution (``CASE_EXECUTIONS``) of a stored verdict and its skip reason."""
    token = str(status or "NOT_RUN").strip().upper()
    if token in ("PASS", "FAIL"):
        return "done"
    if token == "BLOCKED":
        return "skipped" if str(skip_reason or "").strip() else "broken"
    return "not_run"


def case_review_result_of(value: Any) -> str:
    """result (``CASE_REVIEW_RESULTS``) of a stored case; anything else, or nothing, reads not_run."""
    word = str(value or "").strip().lower()
    return word if word in CASE_REVIEW_RESULTS else "not_run"


_SIGNATURE_KEYS = ("title", "expected", "content", "procedure", "input", "check_points", "automation_ref",
                   "run_command")


def case_signature(case: dict) -> tuple:
    """What a case says, read the same way from a scenario's case and from a stored row: a case whose signature is
    unchanged in a new revision of its scenario keeps its last record (``spec_results.record_spec_results``)."""
    check, checker = case_check(case)
    values = {key: case.get(key) for key in _SIGNATURE_KEYS}
    values["content"] = merged_content(case)
    return (tuple(str(values.get(key) or "").strip() for key in _SIGNATURE_KEYS)
            + (bool(case.get("required")), check or "", checker or ""))


def case_result_of(status: Any) -> str:
    """``not_run`` / ``pass`` / ``fail`` / ``skip`` of a stored verdict (BLOCKED reads as skip)."""
    return _RESULT_BY_STATUS.get(str(status or "NOT_RUN").strip().upper(), "not_run")


def status_of_case_result(result: Any) -> Optional[str]:
    """The stored verdict of a case result word; ``None`` for an unknown one."""
    return _STATUS_BY_RESULT.get(str(result or "").strip().lower())
