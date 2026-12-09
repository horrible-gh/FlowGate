"""AI Evaluation runs: a judge AI scores a target AI on a real Scratch task
(migration 129).

lifecycle   pending -> preparing -> running -> reviewing -> completed
            any active state -> failed | cancelled
Result (score, per-criterion scores, review) is separate from the lifecycle.
Migration 130: an optional human review on a completed evaluation (its score, when present, is
the final score) and reusable evaluation sets (ai_evaluation_sets).
Migration 135 (the earlier change the discussion ): evaluations and sets belong to no project; there is
one list for the whole system.
Migration 200: a set can carry fixed starting files and criteria plus a revision; an evaluation
records the set revision it ran and the task package it actually used.
Migration 226: a set can carry fixed checks ({files, command}); an evaluation records the server's
check run result (check_run).
Migration 227: an evaluation records its target stage limit (target_limit_sec; NULL = 1800) and,
when the target stage timed out, its timing (target_timing).
Migration 228: an evaluation records the rounds of a text-answer target that worked in rounds
(target_rounds: {count, ended_by, rounds}; NULL = it did not work in rounds).
"""
from __future__ import annotations

import hashlib
import json
import re
import uuid
from typing import Optional

from flowgate.infra.db.connection import get_store, now_iso

ACTIVE = ("pending", "preparing", "running", "reviewing")
TERMINAL = ("completed", "failed", "cancelled")
LIFECYCLES = ACTIVE + TERMINAL
_SECRET_PATTERN = re.compile(r"(?i)(authorization\s*[:=]\s*(?:bearer\s+)?|api[_ -]?key\s*[:=]\s*)[^\s,;]+")


class AlreadyRunning(Exception):
    def __init__(self, evaluation_id: str):
        self.evaluation_id = evaluation_id
        super().__init__(evaluation_id)


def _dedupe(target_id: str, judge_id: str) -> str:
    return hashlib.sha256(f"{target_id}\0{judge_id}".encode()).hexdigest()


def redact(text: Optional[str], limit: int) -> Optional[str]:
    if text is None:
        return None
    return _SECRET_PATTERN.sub(lambda m: m.group(1) + "[redacted]", text)[:limit]


# An evaluation whose target or judge is a user's own AI is visible to its creator only.
_USER_AI = ("EXISTS (SELECT 1 FROM ai_providers p WHERE p.owner_scope = 'user' "
            "AND p.provider_id IN (e.target_provider_id, e.judge_provider_id))")

# Evaluation row plus the linked set's current revision (NULL when no set or it was deleted).
_SELECT = ("SELECT e.*, s.revision AS evaluation_set_current_revision, "
           f"CASE WHEN {_USER_AI} THEN 1 ELSE 0 END AS user_ai FROM ai_evaluations e "
           "LEFT JOIN ai_evaluation_sets s ON s.set_id = e.evaluation_set_id")


def _visible(viewer_id: Optional[str]) -> tuple[str, list]:
    """WHERE fragment for evaluations viewer_id may read (None: system-AI evaluations only)."""
    if viewer_id is None:
        return f"NOT {_USER_AI}", []
    return f"(e.created_by = ? OR NOT {_USER_AI})", [viewer_id]


def is_visible(row: dict, viewer_id: Optional[str]) -> bool:
    return not row.get("user_ai") or (viewer_id is not None and row.get("created_by") == viewer_id)


def get(evaluation_id: str) -> Optional[dict]:
    return get_store()._fetch_one(_SELECT + " WHERE e.evaluation_id = ?", [evaluation_id])


def scores(evaluation_ids: list[str]) -> dict[str, list[dict]]:
    if not evaluation_ids:
        return {}
    marks = ", ".join("?" for _ in evaluation_ids)
    rows = get_store()._fetch_all(
        "SELECT evaluation_id, criterion_key, position, criterion_description, score, rationale "
        f"FROM ai_evaluation_scores WHERE evaluation_id IN ({marks}) ORDER BY position",
        list(evaluation_ids))
    grouped: dict[str, list[dict]] = {eid: [] for eid in evaluation_ids}
    for row in rows:
        grouped[row["evaluation_id"]].append(row)
    return grouped


def final_score(row: dict) -> Optional[int]:
    """Human score when a person reviewed the evaluation, otherwise the judge's total."""
    human = row.get("human_score")
    return human if human is not None else row.get("total_score")


def create_pending(*, target_id: str, target_name: Optional[str],
                   judge_id: str, judge_name: Optional[str], created_by: Optional[str],
                   evaluation_set: Optional[dict] = None, target_limit_sec: Optional[int] = None) -> dict:
    key = _dedupe(target_id, judge_id)
    store = get_store()
    evaluation_id = "aie_" + uuid.uuid4().hex
    now = now_iso()
    try:
        with store.transaction():
            active = store._fetch_one(
                "SELECT evaluation_id FROM ai_evaluations WHERE active_dedupe_key = ?", [key])
            if active:
                raise AlreadyRunning(active["evaluation_id"])
            store._execute("""INSERT INTO ai_evaluations
                (evaluation_id, target_provider_id, target_provider_name,
                 judge_provider_id, judge_provider_name, lifecycle, active_dedupe_key,
                 evaluation_set_id, evaluation_set_name, evaluation_set_revision, target_limit_sec,
                 created_by, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, 'pending', ?, ?, ?, ?, ?, ?, ?, ?)""",
                [evaluation_id, target_id, target_name, judge_id, judge_name, key,
                 (evaluation_set or {}).get("set_id"), (evaluation_set or {}).get("name"),
                 (evaluation_set or {}).get("revision"), target_limit_sec, created_by, now, now])
    except AlreadyRunning:
        raise
    except Exception:
        # A competing insert may have won the active key; inspect from a new transaction.
        active = store._fetch_one(
            "SELECT evaluation_id FROM ai_evaluations WHERE active_dedupe_key = ?", [key])
        if active:
            raise AlreadyRunning(active["evaluation_id"])
        raise
    return get(evaluation_id)


def advance(evaluation_id: str, lifecycle: str, **fields) -> bool:
    """Move an active evaluation to the next active stage, writing stage output fields.
    Conditional on still being active, so a cancel that already won is never overwritten."""
    if lifecycle not in ACTIVE:
        raise ValueError("advance() only moves between active states")
    allowed = {"task_title", "task_summary", "task_instruction", "target_report",
               "artifacts", "scratch_ref", "started_at", "task_package", "check_run"}
    if set(fields) - allowed:
        raise ValueError("unknown evaluation field")
    now = now_iso()
    sets = ["lifecycle = ?", "updated_at = ?"] + [f"{name} = ?" for name in fields]
    params = [lifecycle, now] + [
        json.dumps(value, ensure_ascii=False)
        if name in ("artifacts", "task_package", "check_run") and value is not None else value
        for name, value in fields.items()]
    marks = ", ".join("?" for _ in ACTIVE)
    return get_store()._execute_affected(
        f"UPDATE ai_evaluations SET {', '.join(sets)} "
        f"WHERE evaluation_id = ? AND lifecycle IN ({marks})",
        params + [evaluation_id, *ACTIVE]) == 1


def max_serial_for_date(date_str: str) -> int:
    """Highest NNNNNN serial an evaluation already used today as its Scratch run id.

    Evaluations mint their Scratch folder from the same run-id counter as AI runs but
    never write ai_invoke_runs or a lease, so without this the counter floor misses them
    and the first evaluation after a restart reuses a folder that already exists.
    """
    rows = get_store()._fetch_all(
        "SELECT scratch_ref FROM ai_evaluations WHERE scratch_ref LIKE ?", [f"aiv_{date_str}_%"])
    highest = 0
    for row in rows:
        try:
            highest = max(highest, int(str(row["scratch_ref"]).rsplit("_", 1)[-1]))
        except (TypeError, ValueError):
            continue
    return highest


def write_criteria(evaluation_id: str, criteria: list[dict]) -> None:
    store = get_store()
    with store.transaction():
        store._execute("DELETE FROM ai_evaluation_scores WHERE evaluation_id = ?", [evaluation_id])
        for position, item in enumerate(criteria, start=1):
            store._execute(
                "INSERT INTO ai_evaluation_scores (evaluation_id, criterion_key, position, "
                "criterion_description, score, rationale) VALUES (?, ?, ?, ?, NULL, NULL)",
                [evaluation_id, item["key"], position, redact(item.get("description"), 2000)])


def complete(evaluation_id: str, *, total_score: int, review_summary: str,
             item_scores: list[dict]) -> bool:
    """Write every per-criterion score, the total and the review, and settle completed --
    all in one transaction, and only if the evaluation is still reviewing."""
    store = get_store()
    now = now_iso()
    with store.transaction():
        won = store._execute_affected(
            """UPDATE ai_evaluations SET lifecycle = 'completed', total_score = ?, review_summary = ?,
                   active_dedupe_key = NULL, finished_at = ?, updated_at = ?
               WHERE evaluation_id = ? AND lifecycle = 'reviewing'""",
            [total_score, redact(review_summary, 8000), now, now, evaluation_id]) == 1
        if not won:
            return False
        for item in item_scores:
            store._execute(
                "UPDATE ai_evaluation_scores SET score = ?, rationale = ? "
                "WHERE evaluation_id = ? AND criterion_key = ?",
                [item["score"], redact(item.get("rationale"), 4000), evaluation_id, item["key"]])
    return True


def finish(evaluation_id: str, *, lifecycle: str, reason_code: str,
           failure_stage: Optional[str] = None, diagnostic_summary: Optional[str] = None,
           target_timing: Optional[dict] = None) -> bool:
    if lifecycle not in ("failed", "cancelled"):
        raise ValueError("finish() settles failed/cancelled only")
    now = now_iso()
    marks = ", ".join("?" for _ in ACTIVE)
    return get_store()._execute_affected(
        f"""UPDATE ai_evaluations SET lifecycle = ?, reason_code = ?, failure_stage = ?,
               diagnostic_summary = ?, target_timing = ?, active_dedupe_key = NULL, finished_at = ?,
               updated_at = ?
           WHERE evaluation_id = ? AND lifecycle IN ({marks})""",
        [lifecycle, reason_code, failure_stage, redact(diagnostic_summary, 2000),
         json.dumps(target_timing) if target_timing is not None else None, now, now,
         evaluation_id, *ACTIVE]) == 1


def save_target_rounds(evaluation_id: str, target_rounds: Optional[dict]) -> None:
    """Record the text-answer target's rounds so far (JSON like check_run). Written after every round
    and when the rounds end, whatever the lifecycle: a failed or cancelled run keeps its rounds."""
    get_store()._execute(
        "UPDATE ai_evaluations SET target_rounds = ?, updated_at = ? WHERE evaluation_id = ?",
        [json.dumps(target_rounds, ensure_ascii=False) if target_rounds is not None else None, now_iso(),
         evaluation_id])


def set_human_review(evaluation_id: str, *, score: Optional[int],
                     comment: Optional[str], reviewer_id: Optional[str]) -> bool:
    """Record (or clear, with score and comment both None) the human review. Completed only."""
    cleared = score is None and not comment
    now = now_iso()
    return get_store()._execute_affected(
        """UPDATE ai_evaluations SET human_score = ?, human_comment = ?, human_reviewer_id = ?,
               human_reviewed_at = ?, updated_at = ?
           WHERE evaluation_id = ? AND lifecycle = 'completed'""",
        [score, None if cleared else redact(comment, 8000), None if cleared else reviewer_id,
         None if cleared else now, now, evaluation_id]) == 1


def history(*, target_id: Optional[str] = None, limit: int = 20,
            before: Optional[tuple[str, str]] = None, viewer_id: Optional[str] = None) -> list[dict]:
    if not 1 <= limit <= 101:
        raise ValueError("limit must be 1..101")
    visible, params = _visible(viewer_id)
    where = [visible]
    if target_id is not None:
        where.append("e.target_provider_id = ?")
        params.append(target_id)
    if before is not None:
        where.append("(e.created_at < ? OR (e.created_at = ? AND e.evaluation_id < ?))")
        params.extend([before[0], before[0], before[1]])
    params.append(limit)
    return get_store()._fetch_all(
        _SELECT + " WHERE " + " AND ".join(where) +
        " ORDER BY e.created_at DESC, e.evaluation_id DESC LIMIT ?", params)


def _like(text: str) -> str:
    return "%" + text.lower().replace("!", "!!").replace("%", "!%").replace("_", "!_") + "%"


def group_keys(*, limit: int, before: Optional[tuple[str, str]] = None, q: Optional[str] = None,
               target_id: Optional[str] = None, viewer_id: Optional[str] = None) -> list[dict]:
    """One row per group, newest activity first: a set (all its evaluations) or one evaluation
    whose set is missing. Activity = latest updated_at of the set or its visible evaluations."""
    if not 1 <= limit <= 101:
        raise ValueError("limit must be 1..101")
    visible, visible_params = _visible(viewer_id)
    set_join, set_where, set_params = f" AND {visible}", [], list(visible_params)
    adhoc_where = ["NOT EXISTS (SELECT 1 FROM ai_evaluation_sets s2 WHERE s2.set_id = e.evaluation_set_id)",
                   visible]
    adhoc_params: list = list(visible_params)
    if target_id is not None:
        set_join += " AND e.target_provider_id = ?"
        set_params.append(target_id)
        adhoc_where.append("e.target_provider_id = ?")
        adhoc_params.append(target_id)
    if q:
        set_where.append("LOWER(s.name) LIKE ? ESCAPE '!'")
        set_params.append(_like(q))
        adhoc_where.append("LOWER(COALESCE(e.task_title, '')) LIKE ? ESCAPE '!'")
        adhoc_params.append(_like(q))
    having = " HAVING COUNT(e.evaluation_id) > 0" if target_id is not None else ""
    latest = ("CASE WHEN MAX(e.updated_at) IS NULL OR s.updated_at > MAX(e.updated_at) "
              "THEN s.updated_at ELSE MAX(e.updated_at) END")
    sql = (
        "SELECT kind, group_key, latest_at FROM ("
        f"SELECT 'set' AS kind, s.set_id AS group_key, {latest} AS latest_at "
        "FROM ai_evaluation_sets s LEFT JOIN ai_evaluations e "
        f"ON e.evaluation_set_id = s.set_id{set_join}"
        + (" WHERE " + " AND ".join(set_where) if set_where else "") +
        f" GROUP BY s.set_id, s.updated_at{having} "
        "UNION ALL "
        "SELECT 'adhoc' AS kind, e.evaluation_id AS group_key, e.updated_at AS latest_at "
        "FROM ai_evaluations e WHERE " + " AND ".join(adhoc_where) +
        ") g")
    params = set_params + adhoc_params
    if before is not None:
        sql += " WHERE (g.latest_at < ? OR (g.latest_at = ? AND g.group_key < ?))"
        params.extend([before[0], before[0], before[1]])
    sql += " ORDER BY g.latest_at DESC, g.group_key DESC LIMIT ?"
    params.append(limit)
    return get_store()._fetch_all(sql, params)


def evaluations_for_groups(set_ids: list[str], evaluation_ids: list[str],
                           target_id: Optional[str] = None, viewer_id: Optional[str] = None) -> list[dict]:
    """Evaluations of the given sets plus the given single evaluations, newest first."""
    if not set_ids and not evaluation_ids:
        return []
    ors, params = [], []
    if set_ids:
        ors.append(f"e.evaluation_set_id IN ({', '.join('?' for _ in set_ids)})")
        params.extend(set_ids)
    if evaluation_ids:
        ors.append(f"e.evaluation_id IN ({', '.join('?' for _ in evaluation_ids)})")
        params.extend(evaluation_ids)
    visible, visible_params = _visible(viewer_id)
    sql = _SELECT + " WHERE (" + " OR ".join(ors) + ") AND " + visible
    params.extend(visible_params)
    if target_id is not None:
        sql += " AND e.target_provider_id = ?"
        params.append(target_id)
    return get_store()._fetch_all(sql + " ORDER BY e.created_at DESC, e.evaluation_id DESC", params)


def latest_completed(target_ids: list[str], viewer_id: Optional[str] = None) -> list[dict]:
    """Newest completed evaluation per target connection (one row per target id)."""
    ids = sorted({tid for tid in target_ids if tid})
    if not ids:
        return []
    marks = ", ".join("?" for _ in ids)
    visible, visible_params = _visible(viewer_id)
    rows = get_store()._fetch_all(
        "SELECT e.evaluation_id, e.target_provider_id, e.total_score, e.human_score, e.finished_at "
        f"FROM ai_evaluations e WHERE e.lifecycle = 'completed' AND e.target_provider_id IN ({marks}) "
        f"AND {visible} ORDER BY e.finished_at DESC, e.evaluation_id DESC", ids + visible_params)
    latest: dict[str, dict] = {}
    for row in rows:
        latest.setdefault(row["target_provider_id"], row)
    return list(latest.values())


def active_for_providers(ids: list[str], *, store=None) -> list[dict]:
    """Capability evaluations only (not ai_evaluation_runs connection tests)."""
    ids = sorted(set(ids))
    if not ids:
        return []
    marks = ", ".join("?" for _ in ids)
    states = ", ".join("?" for _ in ACTIVE)
    return (store or get_store())._fetch_all(
        f"SELECT evaluation_id FROM ai_evaluations WHERE lifecycle IN ({states}) "
        f"AND (target_provider_id IN ({marks}) OR judge_provider_id IN ({marks}))",
        list(ACTIVE) + ids + ids)


def active_count(viewer_id: Optional[str] = None) -> int:
    marks = ", ".join("?" for _ in ACTIVE)
    visible, visible_params = _visible(viewer_id)
    row = get_store()._fetch_one(
        f"SELECT COUNT(*) AS n FROM ai_evaluations e WHERE e.lifecycle IN ({marks}) AND {visible}",
        list(ACTIVE) + visible_params)
    return int(row["n"]) if row else 0


def recover_orphans() -> int:
    """At boot no worker from the previous process can still own an active evaluation."""
    now = now_iso()
    marks = ", ".join("?" for _ in ACTIVE)
    return get_store()._execute_affected(
        f"""UPDATE ai_evaluations SET lifecycle = 'failed', reason_code = 'internal_error',
               diagnostic_summary = 'Evaluation interrupted by server restart.',
               active_dedupe_key = NULL, finished_at = ?, updated_at = ?
           WHERE lifecycle IN ({marks})""", [now, now, *ACTIVE])


# ── Evaluation sets (reusable tasks) ─────────────────────────────────────────────

_SET_COLUMNS = ("set_id, name, name_key, name_key_hash, instruction, constraints, "
                "sample_files, criteria, checks, revision, created_by, created_at, updated_at")
_SET_INSERT = ("INSERT INTO ai_evaluation_sets (set_id, name, name_key, name_key_hash, instruction, "
               "constraints, sample_files, criteria, checks, revision, created_by, created_at, updated_at) "
               "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?)")


def list_sets() -> list[dict]:
    return get_store()._fetch_all(
        f"SELECT {_SET_COLUMNS} FROM ai_evaluation_sets ORDER BY name_key, set_id", [])


def get_set(set_id: str) -> Optional[dict]:
    return get_store()._fetch_one(
        f"SELECT {_SET_COLUMNS} FROM ai_evaluation_sets WHERE set_id = ?", [set_id])


def get_set_by_name_hash(name_key_hash: str) -> Optional[dict]:
    return get_store()._fetch_one(
        f"SELECT {_SET_COLUMNS} FROM ai_evaluation_sets WHERE name_key_hash = ?", [name_key_hash])


def _set_insert_params(row: dict, now: str) -> list:
    return [row["set_id"], row["name"], row["name_key"], row["name_key_hash"], row["instruction"],
            row["constraints"], row.get("sample_files"), row.get("criteria"), row.get("checks"),
            row.get("created_by"), now, now]


def create_set(row: dict) -> None:
    get_store()._execute(_SET_INSERT, _set_insert_params(row, now_iso()))


def update_set(set_id: str, row: dict, *, bump: bool = False) -> None:
    """sample_files / criteria / checks are written only when present in `row` (None clears them)."""
    names = ["name", "name_key", "name_key_hash", "instruction", "constraints"]
    names += [name for name in ("sample_files", "criteria", "checks") if name in row]
    sets = [f"{name} = ?" for name in names] + ["updated_at = ?"]
    if bump:
        sets.append("revision = revision + 1")
    get_store()._execute(
        f"UPDATE ai_evaluation_sets SET {', '.join(sets)} WHERE set_id = ?",
        [row[name] for name in names] + [now_iso(), set_id])


def fix_set_package(set_id: str, revision: int, *, sample_files: str, criteria: str,
                    checks: Optional[str] = None) -> bool:
    """Fix the files/criteria/checks of a set that is still unfixed at the revision the evaluation ran."""
    return get_store()._execute_affected(
        "UPDATE ai_evaluation_sets SET sample_files = ?, criteria = ?, checks = ?, updated_at = ? "
        "WHERE set_id = ? AND revision = ? AND sample_files IS NULL AND criteria IS NULL",
        [sample_files, criteria, checks, now_iso(), set_id, revision]) == 1


class NotSaveable(Exception):
    pass


def create_set_from_evaluation(row: dict, evaluation_id: str, previous_set_id: Optional[str]) -> None:
    """Create a fixed set and link the completed evaluation to its revision 1, atomically.
    Raises NotSaveable when the evaluation changed meanwhile."""
    store = get_store()
    now = now_iso()
    with store.transaction():
        store._execute(_SET_INSERT, _set_insert_params(row, now))
        previous = "evaluation_set_id IS NULL" if previous_set_id is None else "evaluation_set_id = ?"
        linked = store._execute_affected(
            "UPDATE ai_evaluations SET evaluation_set_id = ?, evaluation_set_name = ?, "
            "evaluation_set_revision = 1, updated_at = ? "
            f"WHERE evaluation_id = ? AND lifecycle = 'completed' AND {previous}",
            [row["set_id"], row["name"], now, evaluation_id]
            + ([] if previous_set_id is None else [previous_set_id]))
        if linked != 1:
            raise NotSaveable(evaluation_id)


def delete_set(set_id: str) -> None:
    # Evaluations keep evaluation_set_id/name as a snapshot of what they ran.
    get_store()._execute("DELETE FROM ai_evaluation_sets WHERE set_id = ?", [set_id])
