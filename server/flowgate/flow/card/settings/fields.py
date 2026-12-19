"""Card run settings: the settings of each card kind and the values they take.

Pure. The 0053 CH agreement (§4 "settings as drawn") and the v7 settings blocks name the items:

- run cards (research N, work T / T2, design D / P / L / DB, custom): instruction use / omit, instruction AI
  , run AI, restart, review AI, review count, and the advanced time limit and review
  basis;
- test cards (TS): instruction and the scenario writing block (writer AI, review AI, review count). The run block shows each case's mode, which lives on the case inside the TS
  document (0549 contract 2), so the card stores nothing for it;
- requirement cards (R / B): AI delegation off / on, its scope, AI Team and the safety limits —
  values only, no delegation engine (0053 CH: out of this scope);
- check cards (gate, the earlier change the earlier implementation, the design): the archive flag, Git apply mode, the merge target remote
  (null | origin), push and keep branch. ``usage`` is no setting any more (no UI, no new write; a stored value is
  kept as history only) and an old ``merge_target`` branch name lives on as ``legacy_merge_target`` (migration 158).
  ``merge_target_branch`` is the local branch the card merges into (null: the
  group's work base is inherited). Its kind ``LOCAL_BRANCH`` checks the value alone (a string, no surrounding blanks,
  no control character, never rewritten); whether that branch may be the target is the save's repository check
  (``settings.write`` -> ``merge_target.judge_check_target``). ``merge_target`` keeps its remote meaning;
- work plan cards (WP, the earlier change the earlier implementation): the AI pre-instruction writing switch, and the run block the
  v7 plan settings draw (work AI, restart, review AI, review count, the advanced time limit and review basis).
  (revised): the run block is no longer values only. A plan card whose writer is
  an AI (``settings.uses_ai``: an explicit person assignee -> a person; else the card's work AI ``run_ai`` -> AI; else
  an explicit AI assignee -> AI; else a person, the default) runs as one AI run of its own: ``run_plan`` hands on its
  work AI, time limit and restarts (no instruction stage, no result type: the AI writes the WP itself, the type the
  result binder binds), and ``after_result`` gives it the run cards' review / approval. A plan card a person writes is
  unchanged: its result waits for a person's approval of the card. the earlier change WP-4 (a new path): a plan card a
  person writes takes the same ``after_result`` once its result is bound (``review_stage.person_result``) — every
  submission (the result, a new revision, a ``mark_revised``) gets one AI review with no AI rework (count 1 or more and
  until it passes run the same), or with review 'none' the automatic approval under the run issuer's authority; any
  other end waits for a person's approval as before. Still no engine reads the switch (no
  pre-instruction writer exists), and the run block is not the Steps' own AI / review AI inside the WP document body
  (``provider_id`` / ``reviewer_provider_id``), which nothing here reads or changes. Turning the switch off deletes no
  Step's pre-instruction.

A field with no stored value shows its default. Run and plan cards also pass their execution defaults
to the engine, so storing nothing and storing the default run the same way. A time field or run count (``source_fields``)
of a new card holds its creator's own default instead (``card_init``, source ``default``); only a card stored before that has none.
``None`` as a default means "decided elsewhere": the node's assignee AI, the project's default reviewer, or the final
approval dialog that asks the Git choice.

How a run applies them (``run_plan``, ``instruction_stage``, ``result_doc_type``, ``after_result``,
``review_loop``):

- instruction use (the default; the earlier change the earlier implementation, the discussion / 6 / 10 O2): a run card runs in two
  stages. The instruction stage writes the card's instruction (N, T, T2, DS, a Custom card's T) with the
  instruction AI — ``instruction_ai``, else ``run_ai``, else the node's assignee AI — once, with no review,
  and approves it; an instruction that already has a body is not written again, only approved. The result
  stage then writes the card's report (NR, TR, TR2, the design document D / P / L / DB, a Custom card's TR)
  with the run AI, the instruction attached as a reference; that report is the node's result and the review
  below applies to it alone. So a work card that wrote only its T now goes on to its TR, and a design card
  that wrote only its design document now writes its DS first. A test card (TS) has no instruction stage of its
  own: its instruction AI writes an empty brief before the cases (``brief_stage``), reviewed by its instruction
  review AI / count;
- instruction omit: the AI writes the card's report instead of the instruction-led node's own type
  (N -> NR, T -> TR, v0.1 AUTO_REPORT_MAP) and that report is the node's result. A Custom card runs as a
  work instruction, so it folds like a work card: T -> TR. A design card
  (D / P / L / DB) already writes its own document after the DS instruction, a test card's TS never
  folds (its TSR is server-assembled, as in v0.1), and an apply card's report (TR2) names the T2 it
  applies (``source_t2_doc_id``) while omit leaves the card no instruction document (the v7 settings
  hint; v0.1 folds a T2 only after it has materialized and approved that T2), so omit changes nothing
  for them;
- review count not 0: when the node's AI run has ended, the card's review AI reviews the result with
  the v0.1 document review loop (review count, review basis, rework by the run AI); every review hop
  is told the review basis (``review_basis_note``);
- a passed review or no review approves the result. Review count exhaustion alone follows
  ``after_review_exhausted`` (continue by default, stop optionally; a test card stops by default). Failures, holds and human
  revision waits never qualify for exhaustion approval. A stored ``after_review`` value is not a field any more, so nothing reads it
  (migration 147 deletes the rows).

Value checks that need the server (the repeat count range, an AI or AI Team that exists) are passed in.
"""
from __future__ import annotations

import contextlib
import contextvars
import re
from dataclasses import dataclass
from typing import Any, Callable, Iterable, Optional

from flowgate.delivery.verify.runs import spec as _case_spec     # standard library only: no import cycle
from flowgate.flow.card.documents.slots import (BRIEF_SETTING, CUSTOM_DOC_TYPES, PRE_APPROVAL_SETTING, brief_omitted,
                                                instruction_and_report)

# the review loop a result writer's answered questions start (``question_wait``
# ``work`` phase) begins with a rework hop by the card's run AI — the writer works again with the answers — and only then
# reviews. ``review_loop`` marks the loop it builds inside ``answer_rework()`` (``ANSWER_REWORK_KEY``); the loop request
# (``execution.request_loop`` / ``request_loop_locked``) and the admission start it in rework, and that first rework is
# no review round (rounds are counted by review hops).
ANSWER_REWORK_KEY = "answer_rework"
# on a card that approves its result at once (``after_result`` = ``APPROVE``, an assigned ``no_review``):
# the writer still works again with the answers, then the card approves — no review it does not have. The loop
# (``answer_rework_loop``) has one rework hop; its gate stops it as passed once that rework succeeded
# (``review.resolve_document_review_loop_gate``, told by the loop request's ``ANSWER_REWORK_ONLY_KEY``).
ANSWER_REWORK_ONLY_KEY = "answer_rework_only"
_ANSWER_REWORK: contextvars.ContextVar[bool] = contextvars.ContextVar("fg_answer_rework", default=False)


@contextlib.contextmanager
def answer_rework():
    """Every card review loop built inside starts with the answers' rework (rule 1)."""
    token = _ANSWER_REWORK.set(True)
    try:
        yield
    finally:
        _ANSWER_REWORK.reset(token)


def answer_rework_active() -> bool:
    return _ANSWER_REWORK.get()

RUN, TEST, REQUIREMENT, CHECK, PLAN = "run", "test", "requirement", "check", "plan"
CARD_KINDS = (RUN, TEST, REQUIREMENT, CHECK, PLAN)

# Value kinds.
CHOICE, AI, REPEAT, LIMIT, TEAM, BRANCH, FLAG = (
    "choice", "ai", "repeat", "limit", "team", "branch", "flag")
# (1-A): the verification (self-check) run count of a run card. A card with no stored value runs with
# 10 runs; the field's ``choices`` are the combo's presets, and any whole number of ``VERIFY_RUNS_MIN`` or
# more is also a value (the combo's custom entry). The run time is the seconds field ``verify_run_sec``.
VERIFY_RUNS = "verify_runs"
# an exact local branch name with no repository context (no BRANCH pattern, no choices).
LOCAL_BRANCH = "local_branch"

# The run time limit choices (minutes): the AI invoke dialogs' list, inside the engine's
# STEP_TIMEOUT_MIN_SEC..STEP_TIMEOUT_MAX_SEC (checked by the tests against the engine).
TIME_LIMIT_MINUTES = (30, 45, 60, 90, 120, 180, 240)
# card execution defaults, shared by display and dispatch.
DEFAULT_TIME_LIMIT_MINUTES = 240
DEFAULT_TIME_LIMIT_SEC = DEFAULT_TIME_LIMIT_MINUTES * 60
DEFAULT_RESTART_COUNT = 3
LIMIT_MIN, LIMIT_MAX = 1, 999
# Maximum verification count (a whole number of 1 or more). The per-verification maximum time is the seconds
# field ``verify_run_sec`` (60..1800, ``SECOND_RANGES``: the self-check run's own ceiling, ``tr_self_check_service``).
VERIFY_RUN_CHOICES = (1, 2, 3, 5, 10)
VERIFY_RUNS_MIN = 1                     # no upper bound: the earlier implementation 'a whole number of 1 or more'
DEFAULT_VERIFY_MAX_RUNS = 10
TEXT_MAX_LEN = 191
# The v0.1 document review loop names of the two review bases.
REVIEW_CRITERIA = {"type": "document_type_default", "last": "last_rejection_only"}

_RUN_DOC_TYPES = frozenset({"N", "T", "T2", "D", "P", "L", "DB"})
# The instruction stage of a run card (``instruction_stage``) and its stage names (``graph_node_runs.stage``).
INSTRUCTION_STAGE, RESULT_STAGE = "instruction", "result"
# The report an instruction-led card writes with its instruction omitted (v0.1 AUTO_REPORT_MAP). T2 is
# not here: its TR2 names the T2 it applies, and an omitted instruction leaves no T2 to name.
REPORT_TYPES = {"N": "NR", "T": "TR"}
# What follows a node's AI result (``after_result``).
REVIEW, APPROVE = "review", "approve"
# The v0.1 document review loop's own value sets (its request model and table CHECKs): the rework
# hop budget, the loop budget and the failure restarts it accepts.
LOOP_REWORK_TIMEOUTS_SEC = (1800, 3600, 7200)
LOOP_TOTAL_TIMEOUT_SEC = 14400
LOOP_FAILURE_RESTARTS = (-1, 0, 1, 2)
# ``merge_target`` is the remote the merge goes to (null = local only), never a branch name. The branch
# to merge into is the group's own work base branch. Only origin is supported.
MERGE_TARGET_REMOTES = ("origin",)
# Stored values of a check card that are history only: no field reads or writes them. ``usage`` is the
# removed mid / end switch; ``legacy_merge_target`` holds the old branch-name ``merge_target`` (migration 158).
LEGACY_CHECK_FIELDS = ("usage", "legacy_merge_target", "archive")
_ROOT_TYPES = frozenset({"R", "B"})
_PLAN_TYPES = frozenset({"WP"})
_BRANCH_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]*$")


@dataclass(frozen=True)
class Field:
    name: str
    kind: str
    default: Any = None
    choices: tuple = ()


# the check card's local merge branch (null: the group's work base).
MERGE_TARGET_BRANCH = Field("merge_target_branch", LOCAL_BRANCH)
_INSTRUCTION = Field("instruction", CHOICE, "use", ("use", "omit"))
_BRIEF = Field("instruction", CHOICE, "omit", ("use", "omit"))     # a test card's brief, omitted by default
_INSTRUCTION_AI = Field("instruction_ai", AI)    # None: the run AI, else the node's assignee AI
_RUN_AI = Field("run_ai", AI)                    # None: the node's assignee AI
_REVIEW_AI = Field("review_ai", AI)              # None: the project's default reviewer
_REVIEW_COUNT = Field("review_count", REPEAT, 0)
# Stored values of a test card's attempts opened in two stages before its own cycle; no longer card settings.
CASE_REVIEW_COUNT = Field("case_review_count", REPEAT, _REVIEW_COUNT.default)
SCENARIO_PRE_APPROVAL = Field(PRE_APPROVAL_SETTING, FLAG, False)
_RESTART = Field("restart", REPEAT, DEFAULT_RESTART_COUNT)
_TIME_LIMIT = Field("time_limit_sec", "seconds", DEFAULT_TIME_LIMIT_SEC)
_REVIEW_BASIS = Field("review_basis", CHOICE, "type", tuple(REVIEW_CRITERIA))
_AFTER_EXHAUSTED = Field("after_review_exhausted", CHOICE, "continue", ("continue", "stop"))
# a test card stops on an exhausted review count unless set otherwise (F198): it waits for a rerun or a person's ✓
_AFTER_EXHAUSTED_TEST = Field(_AFTER_EXHAUSTED.name, CHOICE, "stop", _AFTER_EXHAUSTED.choices)
# The creator's own default (``run_defaults``) a new card of the kind copies into ``after_review_exhausted``; a plan
# card copies none and keeps the field default.
EXHAUSTED_DEFAULT_NAME = {RUN: "after_review_exhausted_run", TEST: "after_review_exhausted_test"}
# (1-A): a run card's verification options (the run AI's advanced ⚙). No stored value = 10 runs and
# the runner's default time (``verify_limits.resolve_verify_limits``, a card made before the copy); the system default is 300 seconds.
VERIFY_MAX_RUNS = Field("verify_max_runs", VERIFY_RUNS, DEFAULT_VERIFY_MAX_RUNS, VERIFY_RUN_CHOICES)
DEFAULT_VERIFY_RUN_SEC = 300
DEFAULT_AI_JUDGE_RUN_SEC = 300
VERIFY_RUN_SEC = Field("verify_run_sec", "seconds", DEFAULT_VERIFY_RUN_SEC)
# A test card's code run time (``auto_case_timeout_sec``, the ⚙ "Code run time"): the limit of a ``check: code``
# case the server runs when the case has no ``timeout_sec`` of its own (a case's own value wins). A new card copies its
# creator's own "Code case time limit"; no stored value (a card made before the copy) = the runner's own one (``run_defaults`` ``code_case_timeout_sec``), else the system's 120 seconds.
# ``ai_judge_run_sec`` (the ⚙ "Manual check time") is one ``check: manual`` judgement; × the manual case count = the AI check limit.
SECOND_RANGES = {"time_limit_sec": (1800, 14400), "verify_run_sec": (60, 1800),
                 "auto_case_timeout_sec": (60, 1800), "ai_judge_run_sec": (60, 1800)}
# A seconds field whose own default is kept under another name in ``run_defaults`` (the runner's own defaults).
SECONDS_DEFAULT_NAME = {"auto_case_timeout_sec": "code_case_timeout_sec"}
CODE_RUN_SEC = Field("auto_case_timeout_sec", "seconds", _case_spec.CASE_TIMEOUT_DEFAULT)
LEGACY_SECONDS = {"time_limit": "time_limit_sec", "verify_run_minutes": "verify_run_sec"}
# The run counts a new card copies from its creator's own defaults like the times; the fields that keep a source.
COUNT_FIELDS = ("verify_max_runs", "restart")
SOURCE_FIELDS = tuple(SECOND_RANGES) + COUNT_FIELDS


def seconds_settings(stored: dict) -> dict:
    """Read old rows during rolling upgrades; explicit seconds always win."""
    out = dict(stored)
    for old, new in LEGACY_SECONDS.items():
        value = out.pop(old, None)
        if new not in out and type(value) is int:
            out[new] = value * 60
    return out


def setting_input(name: str, value: Any) -> tuple[str, Any]:
    if name in LEGACY_SECONDS:
        return LEGACY_SECONDS[name], value * 60 if type(value) is int else value
    return name, value


def default_name(name: str) -> str:
    """The ``run_defaults`` name a seconds field copies from."""
    return SECONDS_DEFAULT_NAME.get(name, name)


def seconds_value(stored: dict, name: str, default: int) -> int:
    value = seconds_settings(stored).get(name)
    low, high = SECOND_RANGES[name]
    return max(low, min(high, value)) if type(value) is int else default
# the work plan card's AI pre-instruction writing switch. Off by default: nothing writes a
# pre-instruction by itself today, so storing nothing and storing off mean the same.
PRE_INSTRUCTION_AUTO = Field("pre_instruction_auto", FLAG, False)
_FIELDS = {
    RUN: (
        _INSTRUCTION, _INSTRUCTION_AI, _RUN_AI, _RESTART, _REVIEW_AI, _REVIEW_COUNT, _TIME_LIMIT, _REVIEW_BASIS, _AFTER_EXHAUSTED,
        VERIFY_MAX_RUNS, VERIFY_RUN_SEC,
        Field("instruction_review_ai", AI), Field("instruction_review_count", REPEAT, 0),
        Field("instruction_note", "stage_text", ""), Field("run_note", "stage_text", ""),
        Field("run_pre_instruction", "stage_text", ""),
    ),
    TEST: (
        # the roles and numbers of a work card: its execution AI runs the cases itself (``test_cycle``)
        # and its review AI ⚙: the review basis and what follows an exhausted review count, as a work card's
        _BRIEF, _INSTRUCTION_AI, _RUN_AI, _RESTART, _REVIEW_AI, _REVIEW_COUNT, _TIME_LIMIT, _REVIEW_BASIS,
        _AFTER_EXHAUSTED_TEST, VERIFY_RUN_SEC,
        Field("result_cause", CHOICE, "ai", ("ai", "human")),
        Field("follow_scope", CHOICE, "summary", ("summary", "full")),
        Field("instruction_review_ai", AI), Field("instruction_review_count", REPEAT, 0),
    ),
    # Historical delegation values stay stored, but are no longer writable settings.
    REQUIREMENT: (),
    CHECK: (
        Field("auto_approve", FLAG, False),
        Field("merge_mode", CHOICE, None, ("merge", "commit", "hold")),
        Field("merge_target", CHOICE, None, MERGE_TARGET_REMOTES),
        MERGE_TARGET_BRANCH,
        Field("push", FLAG, False),
        Field("keep_branch", FLAG, False),
    ),
    PLAN: (PRE_INSTRUCTION_AUTO, _RUN_AI, _RESTART, _REVIEW_AI, _REVIEW_COUNT, _TIME_LIMIT, _REVIEW_BASIS, _AFTER_EXHAUSTED,
           VERIFY_RUN_SEC),
}


# Hold (the node is not opened by a Graph run while on). Every card has it, whatever its kind (also a card
# kind with no run settings), so it is not one of a kind's fields: no run plan hands it on, and its write rules are the
# Graph run's (``settings.write`` -> ``flowgate.flow.graph.run.hold``), not the card settings lock.
HOLD = Field("hold", FLAG, False)


class InvalidValue(ValueError):
    """The value does not fit the field (``reason`` names why)."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def card_kind(node_type: Optional[str], doc_type: Optional[str]) -> Optional[str]:
    """The settings kind of a card, or None (an unknown type has no settings). a work plan
    card keeps the plan settings (the earlier change the earlier implementation, the earlier implementation revision: its run block runs an AI writer, see the head
    of this module)."""
    if node_type == "custom":
        return RUN                               # a palette [+] card works like research / work
    if node_type == "gate":
        return CHECK
    if node_type != "document":
        return None
    t = str(doc_type or "").strip().upper()
    if t in _ROOT_TYPES:
        return REQUIREMENT
    if t == "TS":
        return TEST
    if t in _PLAN_TYPES:
        return PLAN
    return RUN if t in _RUN_DOC_TYPES else None


def fields_of(kind: Optional[str]) -> tuple:
    return _FIELDS.get(kind or "", ())


def time_fields(kind: Optional[str]) -> tuple:
    """The run time (seconds) fields of a card kind, copied from the creator's own defaults."""
    return tuple(f.name for f in fields_of(kind) if f.kind == "seconds")


def source_fields(kind: Optional[str]) -> tuple:
    """The time fields and run counts of a card kind: copied from the creator's own defaults, each with a source."""
    return time_fields(kind) + tuple(f.name for f in fields_of(kind) if f.name in COUNT_FIELDS)


def after_exhausted_default(kind: Optional[str]) -> str:
    """What follows an exhausted review count on a card of ``kind`` that stores no value of its own."""
    field = field_of(kind, _AFTER_EXHAUSTED.name)
    return field.default if field else _AFTER_EXHAUSTED.default


def field_of(kind: Optional[str], name: str) -> Optional[Field]:
    if name == HOLD.name:
        return HOLD                                # every card
    return next((f for f in fields_of(kind) if f.name == name), None)


def check_value(field: Field, value: Any, *, repeat_choices: Iterable[int],
                team_exists: Callable[[str], bool], ai_exists: Callable[[str], bool]) -> Any:
    """The value to store (normalized), or ``InvalidValue``. ``None`` is never passed here."""
    if field.kind == "seconds":
        if type(value) is not int:
            raise InvalidValue("not_an_integer")
        low, high = SECOND_RANGES[field.name]
        return max(low, min(high, value))
    if field.kind == "stage_text":
        if not isinstance(value, str) or len(value) > 100_000 or "\x00" in value:
            raise InvalidValue("invalid_text")
        return value
    if field.kind == CHOICE:
        if not isinstance(value, str) or value not in field.choices:
            raise InvalidValue("not_a_choice")
        return value
    if field.kind == REPEAT:
        if isinstance(value, bool) or not isinstance(value, int) or value not in tuple(repeat_choices):
            raise InvalidValue("not_a_choice")
        return value
    if field.kind == VERIFY_RUNS:
        if isinstance(value, bool) or not isinstance(value, int) or value < VERIFY_RUNS_MIN:
            raise InvalidValue("out_of_range")
        return value
    if field.kind == LIMIT:
        if isinstance(value, bool) or not isinstance(value, int) or not LIMIT_MIN <= value <= LIMIT_MAX:
            raise InvalidValue("out_of_range")
        return value
    if field.kind == FLAG:
        if not isinstance(value, bool):
            raise InvalidValue("not_a_boolean")
        return value
    if field.kind == LOCAL_BRANCH:
        return _local_branch(value)
    text = _text(value)
    if field.kind == AI and not ai_exists(text):
        raise InvalidValue("unknown_ai")          # the node token names it (tokens.provider_id FK)
    if field.kind == TEAM and not team_exists(text):
        raise InvalidValue("unknown_team")
    if field.kind == BRANCH and (not _BRANCH_RE.match(text) or ".." in text or text.endswith((".", "/", ".lock"))):
        raise InvalidValue("invalid_branch")
    return text


def _text(value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise InvalidValue("not_a_text")
    text = value.strip()
    if len(text) > TEXT_MAX_LEN or any(ord(c) < 32 for c in text):
        raise InvalidValue("invalid_text")
    return text


def _local_branch(value: Any) -> str:
    """the exact name, unchanged — a non-empty string with no surrounding whitespace and no
    control character. Git's own name rules and the branch's existence are the save's repository check."""
    if not isinstance(value, str) or not value:
        raise InvalidValue("not_a_text")
    if value != value.strip():
        raise InvalidValue("surrounding_whitespace")
    if any(ord(c) < 32 or ord(c) == 127 for c in value):
        raise InvalidValue("control_character")
    return value


def choices_of(field: Field, repeat_choices: Iterable[int]) -> Optional[list]:
    """The selectable values of a field, or None (free value: an AI, a team, a branch, a number)."""
    if field.kind in (CHOICE, VERIFY_RUNS):
        return list(field.choices)
    if field.kind == REPEAT:
        return list(repeat_choices)
    if field.kind == FLAG:
        return [True, False]
    return None


def view(kind: Optional[str], stored: dict, repeat_choices: Iterable[int], defaults: Optional[dict] = None,
         sources: Optional[dict] = None) -> dict:
    """``field -> {value, stored, default, choices}`` in display order (shown value = stored, else default); 0061
    the card's Hold last, for every card. A time field the card has not stored shows ``value`` null: its ``default``
    (``defaults``: the viewer's own time defaults, by field name; else the system's) is what a run would use.
    A run count (``COUNT_FIELDS``) not stored shows the system's value it runs with; its ``default`` is the viewer's own.
    With ``sources`` (``field -> default | card``) a time field or run count also has ``source`` (null: nothing stored)."""
    legacy = {new: old for old, new in LEGACY_SECONDS.items()}
    stored = seconds_settings(stored)
    choices = tuple(repeat_choices)
    defaults = defaults or {}
    out = {}
    for f in fields_of(kind) + (HOLD,):
        has = f.name in stored and (f != _BRIEF or stored.get(BRIEF_SETTING) is True)
        own = f.name in SOURCE_FIELDS
        default = defaults.get(SECONDS_DEFAULT_NAME.get(f.name, f.name), f.default) if own else f.default
        if f.kind == "seconds":
            value = None
        elif f == CASE_REVIEW_COUNT:
            value = stored.get(_REVIEW_COUNT.name, f.default)
        else:
            value = f.default
        out[f.name] = {"value": _shown(kind, f, stored[f.name], default) if has else value, "stored": has,
                       "default": default, "choices": choices_of(f, choices)}
        if own and sources is not None:
            out[f.name]["source"] = (sources.get(f.name) or sources.get(legacy.get(f.name)) or "card") if has else None
    return out


def _shown(kind: Optional[str], field: Field, value: Any, default: Any = None) -> Any:
    """The value a stored one is shown as. A check card's switches are never null (a null push / keep branch /
    archive reads as false), and a stored choice that is not one of the field's choices (an old merge target branch
    name that migration 158 has not moved yet) is not shown as a setting: the default stands."""
    if field.kind == "seconds":
        return seconds_value({field.name: value}, field.name, field.default if default is None else default)
    if kind != CHECK:
        return value
    if field.kind == FLAG and value is None:
        return bool(field.default)
    if field.kind == CHOICE and value not in field.choices:
        return field.default
    return value


def legacy_view(kind: Optional[str], stored: dict) -> dict:
    """``{name: stored value}`` of the history-only values a card keeps: read-only, never a setting,
    never handed to a run. Empty for any kind but a check card, and for a check card that stored none."""
    if kind != CHECK:
        return {}
    return {name: stored[name] for name in LEGACY_CHECK_FIELDS if name in stored}


def _omitted(stored: dict) -> bool:
    return stored.get("instruction") == "omit"


def instruction_stage(node_type: Optional[str], doc_type: Optional[str], stored: dict) -> Optional[str]:
    """The instruction type a run card's AI run writes first (instruction use: N / T / T2 / DS, a Custom
    card's T), else None: no instruction stage (instruction omitted, a test / requirement / plan card)."""
    if _omitted(stored) or node_type not in ("document", "custom"):
        return None
    pair = instruction_and_report(node_type, doc_type)
    return pair[0] if pair else None


def instruction_provider(stored: dict) -> Optional[str]:
    """The AI of the instruction stage: the card's instruction AI, else its run AI; None = the node's assignee."""
    return stored.get("instruction_ai") or stored.get("run_ai") or None


def brief_writer(stored: dict) -> Optional[str]:
    """A test card's instruction AI, the writer of its empty brief before the cases are written; None when the brief
    is omitted (the value is kept, unused) or no instruction AI is set."""
    stored = stored if isinstance(stored, dict) else {}
    value = stored.get(_INSTRUCTION_AI.name)
    if brief_omitted(stored) or not isinstance(value, str) or not value.strip():
        return None
    return value.strip()


def result_doc_type(node_type: Optional[str], doc_type: Optional[str], stored: dict,
                    one_stage: bool = False) -> Optional[str]:
    """The type the node's AI writes as the node's result and the Graph binds, when the card changes it,
    else None (the node's own type).

    - instruction use: a run card's result is its report (NR / TR / TR2 / the design document, a Custom
      card's TR), written after the instruction stage — except for a card run
      opened before that (``one_stage``: its node run has no stage, migration 148), whose AI was told to
      write the node's own type and still does;
    - instruction omitted: an instruction-led card whose report stands alone (N / T, and a Custom card,
      which runs as its work instruction T) writes its report instead; the others are unchanged.
    """
    if node_type not in ("document", "custom"):
        return None
    if not _omitted(stored):
        if one_stage:
            return None
        pair = instruction_and_report(node_type, doc_type)
        return pair[1] if pair else None
    own = CUSTOM_DOC_TYPES[0] if node_type == "custom" else doc_type
    return REPORT_TYPES.get(str(own or "").strip().upper())


def _count(value: Any) -> Optional[int]:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def after_result(kind: Optional[str], stored: dict) -> Optional[str]:
    """What follows a node's AI result: the card's AI review (``REVIEW``: review count not 0), else an
    approval at once (``APPROVE``: no review); None for a card kind without a run (a person decides).
    a work plan card's AI result too; requirement and check cards stay None."""
    if kind not in (RUN, TEST, PLAN):
        return None
    if _count(stored.get("review_count")) not in (None, 0):
        return REVIEW
    return APPROVE


def review_loop(stored: dict, *, reviewer: str, reworker: Optional[str]) -> dict:
    """The v0.1 document review loop request of a card's review (``after_result`` = ``REVIEW``).

    Review count and basis are the card's; the reviewer is its review AI (resolved by the caller,
    the project default when the card names none) and the rework goes to the AI that runs the node.
    WP-4: a work plan a person writes has no rework AI (``reworker`` None): its author revises, and
    each submission is reviewed once (its caller asks ``review_count`` 1, whatever the card's count of 1 or more, or
    until it passes: the same for a person's WP). The count of an AI card's loop (review + rework pairs) is unchanged.
    The rework hop gets the longest loop budget within the card's time limit, failure restarts follow
    the card's restart within the loop's own range, and the loop as a whole gets its longest budget.
    The stored time limit also applies when the card copied it from a default.
    """
    limit = seconds_value(stored, "time_limit_sec", _TIME_LIMIT.default)
    rework = max([s for s in LOOP_REWORK_TIMEOUTS_SEC if s <= limit] or [LOOP_REWORK_TIMEOUTS_SEC[0]])
    restart = _count(stored.get("restart", _RESTART.default))
    if restart is None or restart < -1:
        restart = 0
    elif restart > LOOP_FAILURE_RESTARTS[-1]:
        restart = LOOP_FAILURE_RESTARTS[-1]
    basis = stored.get("review_basis") if stored.get("review_basis") in REVIEW_CRITERIA else "type"
    loop = {"review_count": stored["review_count"], "reviewer_provider_id": reviewer,
            "review_criteria": REVIEW_CRITERIA[basis], "rework_provider_id": reworker,
            "rework_timeout_sec": rework, "rework_message": "", "failure_restart_max_attempts": restart,
            "total_timeout_sec": LOOP_TOTAL_TIMEOUT_SEC}
    if reworker and answer_rework_active():
        loop[ANSWER_REWORK_KEY] = True          # (a loop with no rework AI has no writer to send back)
    return loop


def answer_rework_loop(stored: dict, *, reworker: str, reviewer: Optional[str] = None) -> dict:
    """the loop of a card with no review whose writer's questions were answered
    — one rework hop by ``reworker`` (the writer) with the answers, then it ends passed and the card's own next step
    (its approval) follows. No review hop runs and no review round is counted; the loop row still names a reviewer
    (the card's review AI or the project default, else the writer) and one review because its columns require them."""
    with answer_rework():
        loop = review_loop({**stored, "review_count": 1}, reviewer=reviewer or reworker, reworker=reworker)
    loop[ANSWER_REWORK_ONLY_KEY] = True
    return loop


# What a review hop is told to review against (``review_basis_note``), by the loop's review criteria.
_TYPE_BASIS_NOTE = ("Review basis: document type. Review the target document against all of the "
                    "requirements and pass criteria of its document type.")
_LAST_BASIS_NOTE = ("Review basis: last rejection only. Review ONLY whether every reason of the document's "
                    "last rejection below is resolved, and raise no issue that the last rejection did not "
                    "name; this replaces evaluating it against all of its requirements and pass criteria.\n\n"
                    "Last rejection:\n{reason}")
_LAST_BASIS_NONE_NOTE = ("Review basis: last rejection only. The document has no rejection yet, so this "
                         "review uses the document type basis: review it against all of the requirements "
                         "and pass criteria of its document type.")


def review_basis_note(criteria: Optional[str], last_rejection: Optional[str]) -> str:
    """What every review hop of a card's review is told to review against: the document type's
    requirements and pass criteria (``type``), or only the document's last rejection (``last``) -- and,
    while the document has no rejection yet, the document type's, said so."""
    if criteria != REVIEW_CRITERIA["last"]:
        return _TYPE_BASIS_NOTE
    reason = (last_rejection or "").strip()
    return _LAST_BASIS_NOTE.format(reason=reason) if reason else _LAST_BASIS_NONE_NOTE


def run_plan(kind: Optional[str], stored: dict, node_type: Optional[str] = None,
             doc_type: Optional[str] = None, defaults: Optional[dict] = None) -> dict:
    """What a node's AI start takes from its card (``card_settings_ports.run_settings``).

    Stored values are handed on, with the run/plan execution defaults when those fields are absent.
    The two stages of instruction use are also the default: ``instruction``
    (the instruction stage's type and AI) and the report as ``result_doc_type``.
    a work plan card hands on its work AI, time limit and restarts as a run card
    does; it has no instruction stage and no result type of its own (``instruction_stage`` / ``result_doc_type`` are
    None for WP), so its AI runs the result stage alone and writes the WP the result binder binds.
    """
    if kind not in (RUN, TEST, PLAN):
        return {}
    stored = seconds_settings(stored)
    plan: dict = {"settings": {f.name: stored[f.name] for f in fields_of(kind) if f.name in stored and f.name not in ("result_cause", "follow_scope")}}
    written = result_doc_type(node_type, doc_type, stored)
    if written:
        plan["result_doc_type"] = written
    instruction = instruction_stage(node_type, doc_type, stored) if kind == RUN else None
    if instruction:
        plan["instruction"] = {"doc_type": instruction, "provider_id": instruction_provider(stored)}
    if stored.get("run_ai"):
        plan["provider_id"] = stored["run_ai"]
    if kind in (RUN, PLAN, TEST):
        # Do not persist defaults or replace explicit values (including zero / unlimited restarts).
        # ``defaults``: the runner's own time defaults, else the system's.
        limit = seconds_value(stored, "time_limit_sec", (defaults or {}).get("time_limit_sec", _TIME_LIMIT.default))
        restart = stored.get("restart", _RESTART.default)
        plan["step_timeout_sec"] = limit
        if isinstance(restart, int) and not isinstance(restart, bool):
            plan["restart_max"] = restart
    return plan
