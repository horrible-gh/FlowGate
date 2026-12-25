"""The review gate (`review.py`).

This subsystem covers reviewer/executor selection, the review and rework hop
launch, verdict handling, automatic rejection with the findings text, the loop breakers
that make an unbounded `-1` round budget safe, and the document-scoped review loop's
checkpoint/restore.

Nothing about a review round is stored: rounds used, which stage is
running, whether a rejection already happened are all re-derived from `document_reviews`
plus the document's `revision_no` / `doc_review_status` on every read, which is what
makes a restart, a cold resume and an in-flight hop boundary agree for free.

Import direction: this module must not import `chain`. The handoff primitives
it needs back are reached through the `ai_invoke_service` seam.

The code lives in sibling modules, one per responsibility: `review_providers`,
`review_answers`, `review_reject`, `review_gate` and `review_hops` for the gate, and
`review_loop_view`, `review_loop_gate`, `review_loop_checkpoint` and `review_loop_history`
for the document-scoped loop. This file keeps every name importable from
`flowgate.ai.invoke.engine.review`, underscore names included.
"""

from __future__ import annotations
from flowgate.ai.prompt import terminal_prompt

import json
from datetime import datetime, timedelta, timezone
from typing import Optional

from flowgate.workspace.document.repository import document_reviews as db_reviews
from flowgate.workspace.document.repository import documents as db_docs
from flowgate.ai.invoke.repository import group_ai_leases as db_group_ai_leases
from flowgate.ai.providers import execution_policy as ai_execution_policy_service
from flowgate.account.settings.ai import service as ai_settings_service

from flowgate.ai.invoke.engine import oracle
from flowgate.ai.invoke.engine.runtime import (
    HOP_HANDOFF_FAILED_STOP_CODE,
    HOP_TIMEOUT_SEC,
    QUESTION_ANSWER_UNVERIFIED_STOP_CODE,
    REVIEW_COUNT_DEFAULT,
    REVIEW_HOP_KIND,
    REVIEW_NO_VERDICT_STOP_CODE,
    REVIEW_REASON_MAX_CHARS,
    REVIEW_REASON_MAX_FINDINGS,
    REVIEW_REJECT_DENIED_STOP_CODE,
    REVIEW_REJECT_FAILED_STOP_CODE,
    REVIEW_ROUNDS_NO_LIMIT,
    REVIEW_STALLED_STOP_CODE,
    REVIEW_STALL_ROUNDS,
    REVIEW_VERDICT_HOLD_STOP_CODE,
    REWORK_HOP_KIND,
    REWORKER_UNAVAILABLE_STOP_CODE,
    WORK_HOP_KIND,
    _http_error,
    _known_run_prompts,
    _known_run_raw_tokens,
    _redact_secrets,
    _svc,
    excerpt,
    logger,
)
from flowgate.ai.invoke.engine.oracle import map_lookup as _map_lookup, normalize_ws as _normalize_ws, review_findings as _review_findings, review_key as _review_key

from flowgate.ai.invoke.engine.review_gate import (
    _review_no_verdict_excerpt,
    REVIEW_PENDING_DOC_STATUSES,
    _pending_review_slot,
    _parse_rejection_history,
    _check_expected_progress,
    _log_review_annotation_failure,
    resolve_review_gate,
    _derive_review_gate,
)
from flowgate.ai.invoke.engine.review_providers import (
    db_wfseq,
    _enabled_provider_chain,
    _provider_enabled,
    _first_enabled_provider_id,
    _provider_name_of,
    _map_contains,
    normalize_review_count,
    _stored_review_policy_for_item_seq,
    resolve_review_count,
    resolve_round_limit,
    review_rounds_remain,
    resolve_reviewer,
    _stored_provider_for_item_seq,
    resolve_step_executor,
    QUESTION_RESPONDER_SOURCE_REVIEWER_OVERRIDE,
    QUESTION_RESPONDER_SOURCE_SEQUENCE_REVIEWER,
    QUESTION_RESPONDER_SOURCE_HEADER,
    QUESTION_RESPONDER_SOURCE_DEFAULT,
    question_responder_candidates,
    independent_question_responder,
    resolve_question_responder_with_source,
    resolve_question_responder,
)
from flowgate.ai.invoke.engine.review_answers import (
    REVIEW_HISTORY_UNREADABLE_STOP_CODE,
    ANSWER_CHECK_EXTRA_ROUNDS,
    ANSWERED_QUESTION_TEXT_MAX,
    AnswerRecordsUnreadable,
    _record_moment,
    _asked_about_slot,
    _asked_before_the_sequence,
    questions_on_slot,
    answered_questions_on_slot,
    _questions_on_assumption,
    _answer_deliveries,
    _answers_checked_by_reviews,
    _answer_checks_spent,
    _answer_check_gate,
    _clip_answered_text,
    _answered_questions_clause,
    _record_answer_delivery,
    _append_answered_questions,
)
from flowgate.ai.invoke.engine.review_reject import (
    REVIEW_REJECT_HEADING,
    REVIEW_LOCUS_UNSPECIFIED,
    build_auto_reject_reason,
    _review_already_rejected,
    _auto_reject,
    _attribute_rejection,
)
from flowgate.ai.invoke.engine.review_hops import (
    _latest_review_of,
    _user_pause_row_pending,
    _settle_gate_pass,
    _queue_gate_bundle,
    _start_graph_hop,
    _spawn_review_hop,
    _append_engine_review_clause,
    _reworker_unavailable_reason,
    _spawn_rework_hop,
    _materialize_work_plan_instruction_before_gate,
    _SLOT_PROGRESS_KEYS,
    _gate_after_settled_step,
    run_review_gate,
)
from flowgate.ai.invoke.engine.review_loop_view import (
    active_review_selection,
    _resumable_reviewer_overrides,
    DOCUMENT_NOT_SUBMITTED_CODE,
    compute_review_baseline,
    AUTHOR_REVISION_STOP_DETAIL,
    AUTHOR_REVISION_STOP_REASON,
    AUTHOR_REVISION_REWORK_START_CODE,
    author_revision_loop,
    admit_author_revision_loop,
    resolve_loop_provider,
    _document_loop_review_view,
    _document_loop_counted_rounds,
    loop_question_wait_sec,
    _loop_count_exclusions,
    loop_start,
    review_round,
    scenario_anchor,
    check_expected_progress,
    last_scenario_rejection,
    scenario_reworked,
    reworked_since_rejection,
)
from flowgate.ai.invoke.engine.review_loop_gate import (
    AUTO_REJECT_FAILED_STOP_DETAIL,
    ANSWER_REWORK_DONE_DETAIL,
    _answer_rework_only,
    resolve_document_review_loop_gate,
    _loop_deadline,
    loop_stage_timeout_sec,
)
from flowgate.ai.invoke.engine.review_loop_checkpoint import (
    REWORKED_KEY,
    leave_rejected,
    _insert_document_review_loop,
    _restore_document_review_loop,
    _checkpoint_document_review_loop,
    _classify_question_caused_review,
    recheck_review_hop_before_retry,
    CHECKPOINT_FAILURE_STOP_DETAIL,
    force_stop_loop_after_checkpoint_failure,
    ABANDONED_RUN_STOP_DETAIL,
    UNOWNED_LOOP_STOP_DETAIL,
    UNOWNED_LOOP_DEADLINE_STOP_DETAIL,
    force_stop_loop_after_abandon,
    _hop_left_open_questions,
    _checkpoint_document_review_loop_tx,
)
from flowgate.ai.invoke.engine.review_loop_history import (
    _loop_finding_count,
    _loop_rework_ledger,
    build_document_review_loop_history,
    document_review_loop_payload,
)
