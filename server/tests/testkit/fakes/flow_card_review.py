"""Stand-ins for the review submission tests: the records a review assignment reads to tell a new submission
(``stages.assignment.needs_new_submission``) from its own loop's rework, and the manual stage a take-over hands to.

Only this module swaps server attributes for these tests; ``tests/flow/card/test_review_rework_submission.py``
imports the fixture.

- ``review_records.document(row)``: the document row ``run_steps.document_row`` answers (its ``rejection_count`` is the
  count ``run_steps.rejection_count`` answers).
- ``review_records.written(doc_id, ai_run)``: the AI run whose token wrote the document's current revision
  (``run_steps.revision_ai_run``); None for a person's or an unknown write.
- ``review_records.loop_runs(attempt_id, stage, seq, *ai_runs)``: the AI runs of the assignment's ledger requests
  (``run_steps.assignment_ai_runs``: its review loop's hops).
- ``review_records.node(run_id, node_key, row)``: the node run row ``run_reads.node_run`` answers.
- ``review_records.handed``: the submissions a take-over handed to the manual stage, as ``(stage, doc_id)``
  (``manual.follow_person_result`` / ``manual.proceed_written_instruction_held``, nothing else run).
"""
from __future__ import annotations

import pytest


class ReviewRecords:
    def __init__(self):
        self.docs: dict = {}
        self.writers: dict = {}
        self.runs: dict = {}
        self.nodes: dict = {}
        self.handed: list = []

    def document(self, row: dict) -> dict:
        self.docs[row["doc_id"]] = dict(row)
        return self.docs[row["doc_id"]]

    def written(self, doc_id: str, ai_run) -> None:
        self.writers[doc_id] = ai_run

    def loop_runs(self, attempt_id: str, stage: str, seq: int, *ai_runs: str) -> None:
        self.runs[(attempt_id, stage, int(seq))] = frozenset(ai_runs)

    def node(self, run_id: str, node_key: str, row: dict) -> None:
        self.nodes[(run_id, node_key)] = dict(row)


@pytest.fixture
def review_records(monkeypatch) -> ReviewRecords:
    from flowgate.flow.card.settings.runtime import run_reads, run_steps
    from flowgate.flow.card.settings.stages import manual

    records = ReviewRecords()
    monkeypatch.setattr(run_steps, "document_row", lambda doc_id: records.docs.get(doc_id))
    monkeypatch.setattr(run_steps, "rejection_count", lambda doc: int((doc or {}).get("rejection_count") or 0))
    monkeypatch.setattr(run_steps, "revision_ai_run", lambda doc_id: records.writers.get(doc_id))
    monkeypatch.setattr(run_steps, "assignment_ai_runs",
                        lambda attempt_id, stage, seq: records.runs.get((attempt_id, stage, int(seq)), frozenset()))
    monkeypatch.setattr(run_steps, "written_by", lambda doc_id, token_id=None: {
        "author": "ai" if records.writers.get(doc_id) else "person", "provider_id": None})
    monkeypatch.setattr(run_reads, "node_run", lambda run_id, key: records.nodes.get((run_id, key)))
    monkeypatch.setattr(manual, "follow_person_result",
                        lambda flow_id, run_id, key, doc_id, attempt_id, **_kw: records.handed.append(("result", doc_id)))
    monkeypatch.setattr(manual, "proceed_written_instruction_held",
                        lambda flow_id, run_id, key, attempt_id, doc_id, author, jobs, mode=None:
                        records.handed.append(("instruction", doc_id)))
    return records
