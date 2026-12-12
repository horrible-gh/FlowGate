"""AI evaluations in a given lifecycle stage, and evaluation sets.

An evaluation is moved stage by stage with the repository transitions the worker itself uses, so no worker
thread runs; the worker is exercised through ``fakes.ai_evaluation`` instead.
"""
from __future__ import annotations

import itertools

_numbers = itertools.count(1)
STAGES = ("pending", "preparing", "running", "reviewing", "completed", "failed", "cancelled")


def create_evaluation(target: dict, judge: dict, *, stage: str = "completed", total_score: int = 80,
                      criterion_score: "int | dict | None" = None, created_by: str | None = None,
                      evaluation_set: dict | None = None) -> dict:
    """An evaluation of ``target`` by ``judge`` that has reached ``stage``; returns its stored row.

    A ``completed`` one carries the six criterion scores (``criterion_score`` each, default ``total_score``; a dict gives each criterion its own).
    ``failed`` fails in the running stage with reason ``execution_failed``; ``cancelled`` is cancelled by a user.
    """
    from flowgate.ai.evaluation import service
    from flowgate.ai.evaluation.repository import ai_evaluations as repo
    from flowgate.infra.db.connection import now_iso

    if stage not in STAGES:
        raise ValueError(f"unknown stage {stage!r}")
    row = repo.create_pending(target_id=target["id"], target_name=target["name"], judge_id=judge["id"],
                              judge_name=judge["name"], created_by=created_by, evaluation_set=evaluation_set)
    evaluation_id = row["evaluation_id"]
    number = next(_numbers)
    if stage == "pending":
        return row
    repo.advance(evaluation_id, "preparing", scratch_ref=f"aiv_seed_{number:06d}", started_at=now_iso())
    if stage != "preparing":
        repo.advance(evaluation_id, "running", task_title=f"Task {number}", task_summary="Summary",
                     task_instruction="Do the task.")
    if stage in ("reviewing", "completed"):
        repo.advance(evaluation_id, "reviewing", target_report="Done.", artifacts=[])
    if stage == "completed":
        repo.write_criteria(evaluation_id, [{"key": key, "description": f"{key} standard"}
                                            for key in service.CRITERION_KEYS])
        score = total_score if criterion_score is None else criterion_score
        scores = score if isinstance(score, dict) else {key: score for key in service.CRITERION_KEYS}
        repo.complete(evaluation_id, total_score=total_score, review_summary="Solid work.",
                      item_scores=[{"key": key, "score": scores[key], "rationale": f"{key} rationale"}
                                   for key in service.CRITERION_KEYS])
    elif stage == "failed":
        repo.finish(evaluation_id, lifecycle="failed", reason_code="execution_failed", failure_stage="running")
    elif stage == "cancelled":
        repo.finish(evaluation_id, lifecycle="cancelled", reason_code="cancelled_by_user", failure_stage="running")
    return repo.get(evaluation_id)


def create_set(name: str | None = None, *, instruction: str = "Write a function that adds two numbers.",
               constraints: list[str] | None = None) -> dict:
    """An evaluation set made through the evaluation service; returns its view."""
    from flowgate.ai.evaluation import service

    return service.create_set({"name": name or f"Set {next(_numbers)}", "instruction": instruction,
                               "constraints": constraints or []}, None)


def check_command_run(evaluation_id: str) -> dict | None:
    """The command queue run of the evaluation's checks (``argv``, ``cwd``, ``cmd_line``, ``env_ref``, ``status`` ...),
    or None when the server queued none. Its ``cwd`` is the evaluation directory the checks ran in."""
    from flowgate.infra.db.connection import get_store
    from flowgate.infra.process import command_runs

    row = get_store()._fetch_one("SELECT run_id FROM command_runs WHERE source_ref = ?",
                                 [f"ai_evaluation:{evaluation_id}"])
    return command_runs.get(row["run_id"]) if row else None
