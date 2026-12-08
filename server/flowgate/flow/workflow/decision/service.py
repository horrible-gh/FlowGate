"""Workflow decision (decide) + advance-to-next-step service (T301 — R016 T-C).

P002 §2 decision save + P002 §3 advance-to-next-step.
No auto-mode. No auto_advance flag (R016 correction).
doc_class (R/Q/B) input + response.
"""
from __future__ import annotations
from flowgate.ai.prompt import terminal_prompt

import json as _json
import importlib
import logging
import re
from contextlib import contextmanager
from typing import Optional

from flowgate.workspace.document.repository import documents as db_documents
from flowgate.workspace.project.repository import groups as db_groups
from flowgate.flow.workflow.repository import workflow_sequences as db_wfseq
from flowgate.flow.workflow.repository.workflow_sequences import is_started_row, protected_row_ids
from flowgate.infra.db.connection import get_store, in_transaction
from flowgate.workspace.document.repository.document_type_labels import get_type_name
from flowgate.workspace.document.core.constants import (
    INSTRUCTION_AUTO_TYPES,
    SERVER_ASSEMBLED_DOC_TYPES,
    is_server_assembled_type,
)
from flowgate.workspace.project.numbering import service as numbering_service
from flowgate.account.identity.tokens import service as token_service
from flowgate.ai.prompt.mention import service as mention_service
from flowgate.ai.providers import execution_policy as ai_execution_policy_service

# ── Auto report attachment ────────────────────────────────────────────────────────
# Single source of truth for "every instruction step carries its report step" on the
# decision path. Both callers of /workflow/decide funnel through decide_workflow():
#   - the client WorkflowDecisionModal (already expands via its own AUTO_MAP), and
#   - an AI worker that POSTs a bare sequence directly (the review: previously omitted the
#     reports entirely because the expansion only existed in the client).
# Mirrors the client AUTO_MAP (N→NR, T→TR, TS→TSR). V→VR is intentionally excluded: VR
# is not a registered document_type, so attaching it would create an unprocessable step.
AUTO_REPORT_MAP = {"N": "NR", "T": "TR", "T2": "TR2", "TS": "TSR"}

# report types the SERVER assembles by itself. A TSR is built
# from a test run's result, not from an instruction a person handed down the chain, so neither
# the instruction's note nor its provider may be written onto it. work_plan_sequence_service's
# attach_auto_rows() has enforced exactly that since commit 0009e926 and imports this same
# constant. The type used to be spelled out as a bare "TSR" literal on two separate lines of
# expand_steps_with_reports below, and commit 178b21b2 changed only one of
# them — which is how the two sibling functions came to disagree about the same row. One name,
# read in both places, is the fix that keeps the next edit from splitting them again.
#
# that one name now lives in documents.constants, because the same fact
# also decides whether a person may CREATE the document (next-empty / inbox action:new /
# the ordinary 'new' token). Kept exported under this name — work_plan_sequence_service
# imports it from here.
SERVER_ASSEMBLED_REPORT_TYPES = SERVER_ASSEMBLED_DOC_TYPES


class SequenceChanged(Exception):
    """The sequence moved between reading it and saving it (0399 P0013 ② / L0011 §2.11).

    Carries both fingerprints because the caller has to tell the person *that* it moved,
    and the two values are what makes the report checkable rather than a bare apology.
    """

    def __init__(self, doc_id: str, expected: str, current: str):
        super().__init__(f"sequence_changed:{doc_id}")
        self.doc_id = doc_id
        self.expected = expected
        self.current = current


class PlanRevisionChanged(Exception):
    """The poured work plan changed in the meantime (0403 NR0004 F2).

    The counterpart of the workflow fingerprint (SequenceChanged), which only catches "the
    sequence moved". When only the plan changed — someone else or an AI saved the same WP and
    bumped its revision — the fingerprint was unchanged, the save passed, and the stale plan
    from when the dialog opened went silently into the sequence instead of the current one.
    """

    def __init__(self, wp_doc_id: str, expected: int, current: int):
        super().__init__(f"wp_changed:{wp_doc_id}")
        self.wp_doc_id = wp_doc_id
        self.expected = expected
        self.current = current

class ProtectedRowModified(Exception):
    """An echo of a protected row tried to change what makes it that row (NR0003 O1).

    ``type``/``source_doc_id``/``source_revision_no``/``source_wp_card_id`` of a started row
    or of a protected report row are fixed; a payload that sends a different value is
    refused instead of silently re-typing history.
    """

    def __init__(self, doc_id: str, item_id: int, fields: list[str]):
        super().__init__(f"protected_row_modified:{doc_id}:{item_id}")
        self.doc_id = doc_id
        self.item_id = item_id
        self.fields = fields


class ProtectedRowEchoAmbiguous(Exception):
    """A report item without ``item_id`` and without its instruction, while a protected
    report row of the same type exists (NR0003 O1 fail-closed rule).

    It may be the protected row sent back by an old caller, or a genuinely new row; either
    guess loses something (a duplicate report or a dropped one), so nothing is guessed.
    """

    def __init__(self, doc_id: str, item_index: int, type_code: str, protected_item_ids: list[int]):
        super().__init__(f"protected_row_echo_ambiguous:{doc_id}:{item_index}")
        self.doc_id = doc_id
        self.item_index = item_index
        self.type_code = type_code
        self.protected_item_ids = protected_item_ids


class SequenceItemStale(Exception):
    """An item names an ``item_id`` the sequence no longer has (NR0003 O1)."""

    def __init__(self, doc_id: str, item_index: int, item_id):
        super().__init__(f"sequence_item_stale:{doc_id}:{item_id}")
        self.doc_id = doc_id
        self.item_index = item_index
        self.item_id = item_id


_log = logging.getLogger(__name__)


# ── Continuous-chain instruction auto-completion ────────
# Instruction-series steps ("do this": N/T) are fillable from a fixed server template
# and carry no AI deliverable — only their paired report (NR/TR) does. In the unmanned
# continuous chain we therefore auto-create + auto-approve any instruction head server-side
# (reusing documents.create_next_approved_core, the exact managed auto-approved-document mechanics)
# instead of spending an AI worker cycle minting + processing a mention for it. The worker
# mention is then issued only at the following report head. This removes the redundant
# instruction cycles per R→…→TR lap that caused the regression's "token двойной/two-fold" symptom.
#
# TS (test-scenario instruction) is INTENTIONALLY EXCLUDED here: unlike N/T, a
# test-scenario directive carries meaningful, deliverable content that the AI must author
# itself, so TS must be token-issued — when the head reaches TS the auto-complete loop stops
# and advance_workflow mints a worker token+mention for it (the AI writes TS, it is then
# auto-approved on submit like any non-{M,CH} doc, and the chain proceeds to TSR). Note this
# differs from AUTO_REPORT_MAP, which still pairs TS→TSR for sequence STRUCTURE (TS remains a
# decided step whose report is auto-attached) — only the auto-APPROVAL of TS is removed.
# DS likewise excluded — it is neither here nor in AUTO_REPORT_MAP.
CONTINUATION_INSTRUCTION_AUTO_APPROVED = "auto_approved"
CONTINUATION_INSTRUCTION_AI_DIRECT = "ai_direct"
CONTINUATION_INSTRUCTION_MODES = {
    CONTINUATION_INSTRUCTION_AUTO_APPROVED,
    CONTINUATION_INSTRUCTION_AI_DIRECT,
}


def normalize_continuation_instruction_mode(mode: Optional[str]) -> str:
    """Return the continuous-chain N/T handling mode, preserving legacy auto behavior."""
    if mode in CONTINUATION_INSTRUCTION_MODES:
        return mode
    return CONTINUATION_INSTRUCTION_AUTO_APPROVED


def instruction_mode_fallback_applied(mode: Optional[str]) -> bool:
    """Did normalisation actually fire because the request omitted the mode or sent an
    unknown value (work items 2 and 3).

    Backward compatibility stays: external and legacy requests still fold to ``auto_approved``.
    What is no longer silent is **the fact that the fold happened**. When a report like 0406's
    arrives — "the N/T got no note" — it must be possible to tell afterwards whether
    the user chose auto_approved or some entry point omitted the mode and the server chose.
    """
    return mode not in CONTINUATION_INSTRUCTION_MODES


def has_work_plan_instruction_document(item: Optional[dict]) -> bool:
    """True when a sequence row carries a WorkPlan instruction document (text and/or file).

    Presence only -- the server materializer validates and reads the file itself and fails
    closed on a broken reference, so this predicate never swallows a bad attachment.
    """
    if not item:
        return False
    if str(item.get("pre_instruction_text") or "").strip():
        return True
    if isinstance(item.get("pre_instruction_attachment"), dict):
        return True
    return bool(str(item.get("pre_instruction_attachment_json") or "").strip())


def is_auto_handled_step(
    *,
    head_type: Optional[str],
    item_seq: Optional[int],
    instruction_mode: Optional[str],
    auto_approve_item_seqs: Optional[list] = None,
    source_doc_id: Optional[str] = None,
    has_instruction_document: bool = False,
) -> bool:
    """The §2 auto-handling predicate — the single source of truth, reused by ai_invoke_service so the
    provider/note/docs-target accounting never drifts from the auto-complete loop's own
    decision.

    eligible = head.type in {N, T}
    auto = eligible and (
        instruction_mode == auto_approved
        or (instruction_mode == ai_direct and head.item_seq in auto_approve_item_seqs)
    )
    """
    eligible = (head_type or "").upper() in INSTRUCTION_AUTO_TYPES
    if not eligible:
        return False
    # a WorkPlan-backed N/T whose step carries its instruction document is
    # server-materialized from that document exactly like the manual [승인 문서 생성]
    # path, so the next worker receives the real T/N.  Legacy/non-WorkPlan rows keep their
    # contract below.
    # (historical final contract, rej_01M3AVQVHD6PSTBE): a WorkPlan N/T
    # with NO instruction document used to stay a real authoring hop under auto_approved
    # too, because copying steps[].note into the canonical body produced a self-referential
    # document ("a work order that says: write a work order"). That was a
    # deliberate, human-approved contract, not a bug.
    # (explicit human override, NOT a regression fix): the user re-confirmed the
    # risk and asked steps.note to become a real fallback body source, so under
    # auto_approved a WorkPlan N/T is ALWAYS server-materialized regardless of whether it
    # carries an instruction document -- documents.py's source resolution (instruction
    # file/pre_instruction_text > steps[].note > legacy generated instruction) decides what
    # the body actually contains. ``has_instruction_document`` is kept in the signature for
    # every existing caller's compatibility but no longer gates this branch.  ai_direct is
    # untouched: it keeps the T/N as a real authoring hop even when the step carries a
    # document or a note -- those go to that authoring worker as input only (admission's
    # _inject_hop_notes) and its output follows the ordinary review/approval flow.  The
    # manual [승인지시서 생성] path does not consult this predicate at all.
    mode = normalize_continuation_instruction_mode(instruction_mode)
    if str(source_doc_id or "").upper().endswith("-WP"):
        return mode == CONTINUATION_INSTRUCTION_AUTO_APPROVED
    if mode == CONTINUATION_INSTRUCTION_AUTO_APPROVED:
        return True
    if mode == CONTINUATION_INSTRUCTION_AI_DIRECT:
        return item_seq is not None and item_seq in set(auto_approve_item_seqs or [])
    return False

# ── Per-item_seq [검수] selection (group 0414 P0007 / L0008 §1.1) ──────────────────
# Two session-scoped maps chosen in ContinuousWorkDialog's [검수] tab: how many times each
# step's output is reviewed, and who reviews it. Same key space as
# continuation_provider_overrides / continuation_note_overrides — the MODE-AWARE worker
# item_seq (_hop_worker_item_seq's slot), so an auto_approved N/T folds to its paired NR/TR.
#
# Values are NOT narrowed in the pydantic model: a narrowed dict[str, int] would
# split the error envelope in two (FastAPI's default vs validation_failed) and force every
# unmanned caller to parse both. One envelope, produced here.

REVIEW_COUNT_DEFAULT = 0
def _server_opened_tsr_head(seq_id, head: dict) -> bool:
    """a TSR head whose report the server opened when its TS was approved.

    Approving a specification TS (contract 2) queues its test run and opens the TSR "test
    running" at once. That report is the server's, not a worker's draft in
    progress, so an unmanned chain still takes the test hand-off below and rides the run.
    """
    if (head.get("type") or "").upper() != "TSR":
        return False
    pred_doc_id = db_wfseq.get_predecessor_result_doc_id(seq_id, head.get("id"))
    pred_doc = db_documents.get_by_id(pred_doc_id) if pred_doc_id else None
    if (pred_doc is None or (pred_doc.get("type_code") or "").upper() != "TS"
            or pred_doc.get("doc_review_status") != "approved"):
        return False
    from flowgate.delivery.verify.runs import service as test_run_service
    return test_run_service.ts_contract_version(pred_doc) == 2


# TSR is assembled by the server (its content is stitched from the TS run), so like an
# auto-handled N/T it has no worker output anybody could review.
REVIEW_SERVER_ASSEMBLED_TYPES = {"TSR"}


# ── Corrupted-label guard ──────────────────────────────
# root cause: instruction-step labels (N/T/TS) are user/AI submitted verbatim and
# can arrive already mangled by a lossy submission environment — Korean encoded through an
# ascii-replace path (Windows cp932 console / encode('ascii', errors='replace')), so each
# Hangul glyph becomes a single ASCII '?' (0x3F). The server/DB store the value faithfully,
# so the corruption surfaces in the ContinuousWorkDialog as a run of "?????". Auto-report
# labels are immune because they come from get_type_name() (a DB lookup), not the payload.
#
# We treat a label as corrupted when it is pure ASCII (a real Hangul label is multibyte) and
# the '?' characters dominate its visible content. When that happens we fall back to the
# document type's display name — graceful degradation that is always meaningful and never
# worse than the glyph-less "?????" the user reported. A normal ASCII label that merely ends
# in a question mark ("Done?") stays untouched because '?' does not dominate.
_CORRUPT_MIN_MARKS = 2
_CORRUPT_RATIO = 0.5

# a run of 4+ consecutive '?' is corruption on its
# own, independent of the isascii()/ratio checks below. Those checks alone miss two
# real cases: (a) a line that still carries live non-ASCII text (Hangul/Japanese/
# emoji) alongside a corrupted run -- isascii() is False so the whole line was exempt;
# (b) a pure-ASCII line where the corrupted run is diluted by enough surrounding text
# that the run/visible-char ratio never reaches 0.5. "왜 실패했지???" (3 marks) stays
# clean; the the earlier implementation corpus's corrupted examples all carry 4+ consecutive marks.
_CORRUPT_RUN_LENGTH = 4
_CORRUPT_RUN_RE = re.compile(r"\?{" + str(_CORRUPT_RUN_LENGTH) + r",}")


def _label_is_corrupted(label: Optional[str]) -> bool:
    """True when ``label`` looks like ascii-replace mojibake (Hangul lost to '?')."""
    if not label:
        return False
    if _CORRUPT_RUN_RE.search(label):
        return True
    if not label.isascii():
        return False  # real multibyte text survived — not the ascii-replace signature
    marks = label.count("?")
    if marks < _CORRUPT_MIN_MARKS:
        return False
    visible = len(label.replace(" ", ""))
    if visible == 0:
        return False
    return marks / visible >= _CORRUPT_RATIO


def _text_is_corrupted(text: Optional[str]) -> bool:
    """True when any line of ``text`` looks like ascii-replace mojibake.

    `_label_is_corrupted` was tuned for short step labels — the
    ASCII + '?' ratio drowns in a long body that mixes frontmatter, code blocks and
    English identifiers with the corrupted Hangul (measured 0.404 on the reporting
    document's own body, below the 0.5 threshold). Applying the same rule per line
    instead catches it: a single corrupted line trips regardless of how long the
    surrounding clean text is. Reuses `_label_is_corrupted` line-by-line so the
    threshold constants stay defined exactly once (the review / this group's
    test_conversation_dry_run_0360.py:196-204 constraint).
    """
    if not text:
        return False
    return any(_label_is_corrupted(line) for line in text.splitlines())


# one escape hatch shared by all five real-registration paths — a
# non-trivial reason (>=10 non-whitespace characters) lets a genuinely-flagged payload
# through. A mere flag would be checked off reflexively; writing a sentence is not.
_FORCE_ENCODING_MIN_CHARS = 10


def force_encoding_reason_accepted(reason: Optional[str]) -> bool:
    return len("".join((reason or "").split())) >= _FORCE_ENCODING_MIN_CHARS


_CORRUPTED_LABEL_MESSAGES = {
    "ko": (
        "단계 이름이 깨진 글자(예: ??????)로 보입니다: {label!r}. "
        "단계 이름을 UTF-8로 다시 만들어 보내세요. 정말 이대로 저장해야 하면 "
        "force_encoding_reason에 사유(공백 제외 10자 이상)를 적어 다시 보내세요."
    ),
    "en": (
        "The step label looks like corrupted text (e.g. ??????): {label!r}. "
        "Rebuild the step label in UTF-8 and resend. If you really must save it "
        "as-is, resend with force_encoding_reason (10+ non-whitespace characters)."
    ),
    "ja": (
        "段階名が文字化け（例: ??????）しているようです: {label!r}。"
        "段階名をUTF-8で作り直して送り直してください。どうしてもこのまま保存する"
        "必要がある場合は、force_encoding_reason に理由（空白を除き10文字以上）を"
        "書いて送り直してください。"
    ),
}


def corrupted_label_message(label: Optional[str], locale: str = "ko") -> str:
    """Why the label was rejected AND how to get it through."""
    template = _CORRUPTED_LABEL_MESSAGES.get(locale) or _CORRUPTED_LABEL_MESSAGES["ko"]
    return template.format(label=label)


def _reject_corrupted_labels(
    items: list[dict], force_encoding_reason: Optional[str], locale: str = "ko"
) -> None:
    """Raise on the first corrupted step label unless the escape hatch is filled in.

    replaces the old silent `_safe_label` swap on the WRITE paths. The
    swap told the sender nothing and threw away what they meant to write, which is the
    opposite of proposal 3's "reject on the spot". The READ paths keep the swap — rows that
    are already corrupted in the DB must stay readable.
    """
    if force_encoding_reason_accepted(force_encoding_reason):
        return
    for item in items:
        if _label_is_corrupted(item.get("label")):
            raise ValueError(
                "corrupted_label:" + corrupted_label_message(item.get("label"), locale)
            )


def _safe_label(label: Optional[str], type_: Optional[str], locale: str = "ko") -> str:
    """Return ``label`` unless it is corrupted, in which case the type display name."""
    if _label_is_corrupted(label):
        fallback = get_type_name((type_ or "").upper(), locale)
        if fallback:
            return fallback
    return label or ""


# ── Names that live in the sibling modules ─────────────────────────────────────────
# The rest of this service is split into modules next to this file. They import the base rules
# above from here, so this module hands their names out on first use instead of importing them
# while it loads (that would be an import cycle). ``from <this module> import name`` and
# ``<this module>.name`` keep working for every name the service ever had.
_MOVED_NAMES = {
    "continuation_options": (
        "provider_view_of",
        "resolve_row_provider",
        "normalize_continuation_auto_approve_item_seqs",
        "validate_continuation_auto_approve_item_seqs",
        "_review_item_seq_key",
        "normalize_continuation_review_count_overrides",
        "REVIEWER_DEFAULT_KEY",
        "normalize_continuation_reviewer_overrides",
        "validate_continuation_review_item_seqs",
        "unavailable_reviewer_provider_ids",
        "CONTINUATION_TO_END",
    ),
    "sequence_query": (
        "_resolve_doc_class",
        "_compare_plan_revision",
        "plan_revision_freshness",
        "get_workflow_sequence",
        "_normalized_sequence_note",
        "assert_sequence_notes_fit",
        "assert_sequence_item_sources",
        "assert_sequence_item_providers",
    ),
    "decide_save": (
        "_log_force_encoding_reason",
        "expand_steps_with_reports",
        "_best_effort_savepoint",
        "decide_workflow",
    ),
    "advance": (
        "_auto_complete_instruction_heads",
        "advance_workflow",
        "_log_auto_handled_heads",
    ),
    "decision_requests": (
        "request_review",
        "request_workflow_decision",
        "request_sequence_edit",
        "continuation_kickoff_after_decide",
    ),
    "sequence_plan": (
        "_verify_expected_plan",
        "_load_plan_body",
        "_classify_plan_rows",
        "_record_plan_application",
        "_start_created_sequence",
        "_EXECUTION_METADATA_FIELDS",
        "_restore_omitted_execution_metadata",
    ),
    "sequence_edit": (
        "_PROTECTED_IDENTITY_FIELDS",
        "_PROTECTED_ECHO_SETTING_FIELDS",
        "_identity_value",
        "split_protected_echoes",
        "assert_no_ambiguous_report_items",
        "_echo_setting_updates",
        "edit_workflow_pending",
    ),
}
_MOVED_NAME_MODULES = {name: module for module, names in _MOVED_NAMES.items() for name in names}


def __getattr__(name: str):
    module_name = _MOVED_NAME_MODULES.get(name)
    if module_name is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    value = getattr(importlib.import_module(f"{__package__}.{module_name}"), name)
    globals()[name] = value
    return value


def __dir__():
    return sorted(set(globals()) | set(_MOVED_NAME_MODULES))


# ``from <this module> import *`` used to take every public name in the module dict. The moved names
# only enter the dict on first use, so list them here; the star import then reads them through
# ``__getattr__``.
__all__ = sorted(
    {name for name in globals() if not name.startswith("_")}
    | {name for name in _MOVED_NAME_MODULES if not name.startswith("_")}
)
