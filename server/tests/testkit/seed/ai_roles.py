"""AI role rows: account role defaults, personal AI, provider switches, cards and role invocation records.

Cards come from the real graph draft save (which also gives them their role init); the account role
defaults are written through the role store; invocation records are plain dicts that satisfy the
``ai_role_invocations`` constraints and are stored with ``record_store.write_record``.
"""
from __future__ import annotations

import itertools

_numbers = itertools.count(1)
STAMP = "2026-01-05T09:00:00.000+00:00"


def role_value(value: str | None) -> dict:
    """Request value of one role: a provider id is ``assigned``, ``None`` is ``not_used``."""
    if value is None:
        return {"kind": "not_used"}
    return {"kind": "assigned", "provider_id": value}


def roles_body(instruction: str | None = None, execution: str | None = None, review: str | None = None) -> dict:
    """The ``PUT /me/ai-roles`` body for three role values."""
    return {"roles": {"instruction": role_value(instruction), "execution": role_value(execution),
                      "review": role_value(review)}}


def account_roles(user: dict, *, instruction: str | None = None, execution: str | None = None,
                  review: str | None = None):
    """Store the account's three role defaults (``None`` = not used) and return the stored row."""
    from flowgate.ai.roles import availability, role_store

    def value(provider_id):
        if provider_id is None:
            return role_store.RoleValue("not_used")
        return role_store.RoleValue("assigned", provider_id, availability.display_name(provider_id))

    return role_store.save_account_roles(
        user["user_id"],
        {"instruction": value(instruction), "execution": value(execution), "review": value(review)})


def personal_ai(owner: dict, *, name: str | None = None, enabled: bool = True) -> str:
    """Register a personal local CLI AI of ``owner`` and return its provider id."""
    from flowgate.account.settings.ai import service
    from flowgate.ai.providers.repository import ai_providers

    label = name or f"Personal AI {next(_numbers)}"
    kept = [{"id": row["provider_id"], "name": row["name"], "exec_type": row["exec_type"], "kind": row["kind"],
             "enabled": bool(row["enabled"]), "cli_command": row.get("cli_command")}
            for row in ai_providers.list_user(owner["user_id"])]
    service.save_user_settings(owner["user_id"], kept + [
        {"name": label, "exec_type": "cli", "kind": "custom", "cli_command": "testkit-ai --print",
         "enabled": enabled}])
    return next(row["provider_id"] for row in ai_providers.list_user(owner["user_id"]) if row["name"] == label)


def set_enabled(provider_id: str, enabled: bool) -> None:
    """Switch one system AI on or off, leaving the others as they are."""
    from flowgate.account.settings.ai import service

    current = service.get_system_settings(include_catalog=False)["providers"]
    rows = []
    for row in current:
        kept = {key: row.get(key) for key in ("id", "name", "exec_type", "kind", "enabled", "cli_command",
                                              "api_base_url", "api_model")}
        if row.get("id") == provider_id:
            kept["enabled"] = enabled
        rows.append(kept)
    service.save_system_settings(rows, None, None)


def cards(flow: dict, user: dict, count: int = 1, *, node_type: str = "custom",
          doc_type: str | None = None) -> list[dict]:
    """Place ``count`` cards of one kind on a Flow without a draft; returns the stored draft nodes."""
    from testkit.seed import cards as card_seed

    return card_seed.add_cards(flow, user, [f"Role card {number}" for number in range(1, count + 1)],
                               node_type=node_type, doc_type=doc_type)


def invocation_record(**fields) -> dict:
    """A valid running launch record of a legacy card attempt (the run's first launch).

    ``fields`` override any column; the work unit (``unit_kind`` / ``unit_key_hash``) follows the
    overridden target unless it is given.
    """
    from flowgate.ai.roles import record_store

    number = next(_numbers)
    record = {
        "inv_id": f"inv-{number}", "create_seq": number, "ai_run_id": f"run-{number}", "launch_no": 1,
        "hop_no": 1, "origin_kind": "card_legacy_attempt", "inv_role": "execution", "purpose": "result_write",
        "target_group_id": "flow-roles", "target_graph_run_id": "graph-run-1", "target_node_key": "node-1",
        "target_attempt_id": "attempt-1", "target_stage": "result",
        "requested_model_state": "none", "requested_model_reason": "cli_no_model_arg",
        "confirmed_model_truncated": 0, "result": "running", "link_kind": "root",
        "created_at": STAMP, "updated_at": STAMP, "started_at": STAMP,
    }
    record.update(fields)
    if "unit_key_hash" not in fields:
        record["unit_kind"], parts = record_store.unit_key(record)
        record["unit_key_hash"] = record_store.unit_key_hash(parts)
    return record


def ended(record: dict, result: str = "succeeded", **fields) -> dict:
    """``record`` as the run ends it: unverifiable model evidence and an end time."""
    return {**record, "result": result, "ended_at": STAMP, "confirmed_model_state": "unverifiable",
            "unverifiable_reason": "custom_command", **fields}


def refused_record(**fields) -> dict:
    """A launch record of a start refused at admission (nothing launched, no run)."""
    return invocation_record(
        ai_run_id=None, launch_no=None, hop_no=None, result="admission_refused", result_detail="ai_disabled",
        requested_model_state="not_parsed", requested_model_reason="not_launched", ended_at=STAMP,
        confirmed_model_state="unverifiable", unverifiable_reason="no_result", **fields)


def stage_attempt(flow: dict, *, node_key: str = "node-1") -> dict:
    """A confirmed revision, a running Graph run of ``flow`` and one active attempt of ``node_key``: the rows a stage
    assignment hangs on (its foreign keys). Returns ``{"attempt_id", "run_id", "group_id", "node_key"}``."""
    from flowgate.infra.db.connection import get_store

    number = next(_numbers)
    run_id, attempt_id, group_id = f"run-stage-{number}", f"attempt-stage-{number}", flow["group_id"]
    store = get_store()
    store._execute(
        "INSERT INTO graph_revisions (group_id, revision_no, source_draft_version, confirmed_at) VALUES (?, 1, 1, ?)",
        [group_id, STAMP])
    store._execute(
        "INSERT INTO graph_runs (run_id, group_id, revision_no, status, started_at, last_event_seq, policy_source, "
        "policy_set_id, policy_set_version, policy_digest, updated_at) VALUES (?, ?, 1, 'running', ?, 0, 'system_default', "
        "'policy', '1', ?, ?)", [run_id, group_id, STAMP, "0" * 64, STAMP])
    store._execute(
        "INSERT INTO graph_node_attempts (attempt_id, run_id, node_key, revision_no, status, created_at) "
        "VALUES (?, ?, ?, 1, 'active', ?)", [attempt_id, run_id, node_key, STAMP])
    return {"attempt_id": attempt_id, "run_id": run_id, "group_id": group_id, "node_key": node_key}


def unnamed_execution(attempt: dict) -> str:
    """A requested Graph execution of ``attempt`` that no AI run has taken yet (``ai_run_id`` is NULL); its id."""
    from flowgate.infra.db.connection import get_store

    exec_id = f"exec-{next(_numbers)}"
    get_store()._execute(
        "INSERT INTO graph_attempt_runs (exec_id, attempt_id, run_id, kind, status, created_at, request_json) "
        "VALUES (?, ?, ?, 'write', 'requested', ?, '{}')", [exec_id, attempt["attempt_id"], attempt["run_id"], STAMP])
    return exec_id


def assignment_row(attempt: dict, *, stage: str = "result", seq: int | None = None, **fields) -> dict:
    """A valid stage assignment of an AI (``stage`` is ``result`` or ``result_review``; a review is ``seq`` 1 unless
    given). ``fields`` override any column."""
    review = stage == "result_review"
    row = {
        "attempt_id": attempt["attempt_id"], "stage": stage, "seq": (seq or 1) if review else 0,
        "run_id": attempt["run_id"], "group_id": attempt["group_id"], "node_key": attempt["node_key"],
        "role": "review" if review else "execution", "actor": "ai", "provider_id": "prov_first",
        "provider_name": "First AI", "source": "account_default", "decided_at": STAMP, "stage_state": "active",
    }
    if review:
        row.update(review_rounds=2, author="ai", author_provider_id="prov_author", basis_doc_id="doc-basis",
                   basis_revision_no=1, basis_rejection_count=0)
    row.update(fields)
    return row
