"""The read-only gates of a v0.2 completion (T-3; the discussion seq 9 T-3, seq 11 replacement 3).

Before a node's result is completed (``card_settings.runtime.auto_approval.approve``) or a card's instruction is approved
(``instruction.approve``), the document passes the gates the v0.1 approval asked — never the v0.1 approval itself:

    require_body       a readable, non-blank body after the front matter
    require_test_gate  a TSR's test gate, a TS's specification contract (a contract v2 TS validates) — the v0.1
                       ``_require_test_gate_for_approval``; a card's TS instruction asks it too (the earlier change the earlier implementation
                       rework, rej_01M6DQW6YF0SCQ5D P1: ``instruction.approve``)
    require_gates      the body, then the test gate (a node's result)
    tsr_refusal        why a TSR is not a finished result yet, or None (F172-15: a recorded FAIL is a finished result)
    body_complete    the body judgement as a yes / no (``card_documents.lines.has_body``: whether a card line is written)
    text_complete    the same judgement of a body text already read (the card line read)
    fileless         a type the body gate never asked a file of

The rules themselves are the v0.1 ones, called through ``run_records`` (never changed); what judges a card document
"approvable" in v0.2 is this module (T-3: ``card_documents.document_access``'s approvability judgement is replaced by it).
"""
from __future__ import annotations

from typing import Optional

from flowgate.flow.card.completion import run_records as legacy

GateRefused = legacy.GateRefused
LOCALE = "ko"


def require_body(doc: dict, locale: str = LOCALE) -> None:
    legacy.require_body(doc, locale)


CASE_RESULTS_MISSING = "test_case_results_missing"
REPORT_RUN_MISMATCH = "test_report_run_mismatch"


def tsr_refusal(doc: dict) -> Optional[str]:
    """F172-15: why a v0.2 TSR is not a finished result yet, else None. An approval is "the review is done", not "the
    test passed": the gate opens on a recorded result (PASS or FAIL, ``tsr_gate_state``'s ``passed`` / ``recorded``)
    only when every case of that result has its result written — a PASS decided by its required cases with an
    optional case NOT_RUN is no finished result either — and that result is the one the report was written from
    (``run_records.report_run_id``: a report written from a run on another source, or from no run, never stands on a
    result of the source the gate measures now). A FAIL stays a FAIL in its report. No result, a running one, a
    BLOCKED or NOT_RUN verdict, a missing case result, a stale result (a source changed since) or a report of another
    run keeps it closed — ``test_gate_<overall>``, ``test_gate_<basis state>:<reasons>``, ``test_case_results_missing``,
    ``test_report_run_mismatch``. Never the v0.1 approval (``_require_test_gate_for_approval`` asks PASS)."""
    return _tsr_judgement(doc)[0]


def _tsr_judgement(doc: dict) -> tuple[Optional[str], dict]:
    gate = legacy.tsr_gate_state(doc)
    if not gate.get("applies"):
        return None, gate
    if gate.get("passed") or gate.get("recorded"):
        run_id = gate.get("run_id")
        if not legacy.case_results_complete(run_id):
            return CASE_RESULTS_MISSING, gate
        if legacy.report_run_id(doc) != run_id:
            return REPORT_RUN_MISMATCH, gate
        return None, gate
    if gate.get("basis_reasons"):
        reasons = ",".join(gate["basis_reasons"])
        return "test_gate_" + str(gate.get("basis_state") or "unverifiable") + ":" + reasons, gate
    return "test_gate_" + str(gate.get("overall") or "incomplete").lower(), gate


def _require_tsr(doc: dict, locale: str) -> None:
    reason, gate = _tsr_judgement(doc)
    if reason is not None:
        # No finished result stands behind the report: the v0.1 words with the verdict NOT_RUN.
        overall = "NOT_RUN" if reason in (CASE_RESULTS_MISSING, REPORT_RUN_MISMATCH) else gate.get("overall")
        raise GateRefused(legacy.tsr_refusal_text(overall, locale))


def require_test_gate(doc: dict, locale: str = LOCALE) -> None:
    """A TSR's test gate (``tsr_refusal``: a recorded FAIL passes), a TS's specification contract (the v0.1 rule)."""
    if str(doc.get("type_code") or "").upper() == "TSR":
        _require_tsr(doc, locale)
        return
    legacy.require_test_gate(doc, locale)


def require_gates(doc: dict, locale: str = LOCALE) -> None:
    """A node result's gates: its body, then a TSR's test gate. Raises ``GateRefused``."""
    legacy.require_body(doc, locale)
    require_test_gate(doc, locale)


def body_complete(doc: Optional[dict]) -> bool:
    if not doc:
        return False
    try:
        legacy.require_body(doc)
    except GateRefused:
        return False
    return True


def text_complete(doc: dict, text: str) -> bool:
    return legacy.approvable_text(doc, text)


def fileless(doc: Optional[dict]) -> bool:
    return legacy.fileless_type((doc or {}).get("type_code"))


__all__ = ["GateRefused", "require_body", "require_test_gate", "require_gates", "tsr_refusal", "body_complete",
           "text_complete", "fileless"]
