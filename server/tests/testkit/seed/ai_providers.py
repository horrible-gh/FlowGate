"""AI provider rows beyond ``seed.providers``: API and remote CLI connections, edits, and the rows around them.

The builders call the settings and repository entry points the server itself uses. They cover what a test
cannot reach through a route of this package: a connection test row in a given state, a finished test run
of a document, a user's own repeat ceiling, a capability evaluation and a review loop that protect a provider.
"""
from __future__ import annotations

import itertools

_numbers = itertools.count(1)

KEEP = ("id", "name", "exec_type", "kind", "enabled", "cli_command", "api_base_url", "api_model", "exec_location")


def _saved_rows() -> list[dict]:
    from flowgate.account.settings.ai import service

    return [{key: row.get(key) for key in KEEP} for row in service.get_system_settings(include_catalog=False)["providers"]]


def _save(rows: list[dict]) -> dict:
    from flowgate.account.settings.ai import service

    return service.save_system_settings(rows, None, None)


def register_api_provider(*, name: str | None = None, kind: str = "openai", api_key: str | None = "sk-test-key-0001",
                          api_base_url: str = "https://api.example.test/v1", api_model: str = "model-a",
                          enabled: bool = True) -> dict:
    """Register one system API connection (enabled unless told otherwise); ``api_key=None`` leaves out the key."""
    label = name or f"Testkit API {next(_numbers)}"
    row = {"name": label, "exec_type": "api", "kind": kind, "enabled": enabled, "api_base_url": api_base_url,
           "api_model": api_model}
    if api_key is not None:
        row["api_key"] = api_key
    saved = _save(_saved_rows() + [row])
    return next(item for item in saved["providers"] if item["name"] == label)


def register_remote_cli(*, name: str | None = None) -> dict:
    """Register one enabled CLI connection that runs on an Agent (``exec_location`` remote).

    The Agent is a real registered row; the settings service would also want it online, which a
    connection test never looks at, so the row is stored through the provider repository.
    """
    from flowgate.account.settings.ai import service
    from flowgate.ai.agents.registry import AgentService
    from flowgate.ai.providers.repository import ai_providers as repository
    from testkit.seed import providers

    local = providers.register_provider(name=name or f"Testkit Remote CLI {next(_numbers)}")
    agent = AgentService().create({"name": f"agent for {local['name']}"})
    stored = repository.list_scope(None)
    existing = {row["provider_id"] for row in stored}
    for row in stored:
        if row["provider_id"] == local["id"]:
            row["exec_location"] = "remote"
            row["target_agent_id"] = agent["agent_id"]
    repository.replace_scope(None, stored, existing, repository.get_system_default_provider_id())
    return next(item for item in service.get_system_settings(include_catalog=False)["providers"]
                if item["id"] == local["id"])


def register_remote_api(agent: dict, *, name: str | None = None) -> dict:
    """Register one enabled API connection with a key that runs on ``agent`` (``exec_location`` remote).

    Stored through the provider repository like ``register_remote_cli``, so the Agent's state is left to the
    call (the settings service would want it online and capable already).
    """
    from flowgate.account.settings.ai import service
    from flowgate.ai.providers.repository import ai_providers as repository

    local = register_api_provider(name=name or f"Testkit Remote API {next(_numbers)}")
    stored = repository.list_scope(None)
    existing = {row["provider_id"] for row in stored}
    for row in stored:
        if row["provider_id"] == local["id"]:
            row["exec_location"] = "remote"
            row["target_agent_id"] = agent["agent_id"]
    repository.replace_scope(None, stored, existing, repository.get_system_default_provider_id())
    return next(item for item in service.get_system_settings(include_catalog=False)["providers"]
                if item["id"] == local["id"])


def update_provider(provider_id: str, **fields) -> dict:
    """The saved provider with ``fields`` changed (``enabled``, ``cli_command``, ``api_model`` ...)."""
    rows = _saved_rows()
    for row in rows:
        if row["id"] == provider_id:
            row.update(fields)
    saved = _save(rows)
    return next(item for item in saved["providers"] if item["id"] == provider_id)


def remove_provider(provider_id: str) -> dict:
    """Save the system list without ``provider_id`` (raises ``ProviderInUseError`` while live work uses it)."""
    return _save([row for row in _saved_rows() if row["id"] != provider_id])


def connection_test_row(project: dict, provider: dict, *, lifecycle: str = "pending",
                        verdict: str | None = None, reason_code: str | None = None,
                        diagnostic_summary: str | None = None) -> dict:
    """A stored connection test of ``provider`` in ``lifecycle``, as the start route would have left it.

    The row carries the provider's current fingerprint, so it reads as not stale. No worker owns it.
    """
    from flowgate.ai.evaluation.repository import ai_evaluation_runs as runs
    from flowgate.ai.providers import connection_test

    subject = connection_test.resolve_subject(project["project_id"], provider["id"])
    row = runs.create_pending(project_id=project["project_id"], provider_id=provider["id"],
                              provider_name=provider["name"], fingerprint=subject.fingerprint,
                              version=subject.version, created_by=None)
    if lifecycle in ("running", "completed", "failed", "cancelled"):
        runs.mark_running(project["project_id"], row["evaluation_id"])
    if lifecycle in ("completed", "failed", "cancelled"):
        runs.finish(project["project_id"], row["evaluation_id"], lifecycle=lifecycle, verdict=verdict,
                    reason_code=reason_code, diagnostic_summary=diagnostic_summary)
    return runs.get(project["project_id"], row["evaluation_id"])


def active_capability_evaluation(target: dict, judge: dict) -> dict:
    """A capability evaluation of ``target`` judged by ``judge`` that is still pending."""
    from flowgate.ai.evaluation.repository import ai_evaluations

    return ai_evaluations.create_pending(target_id=target["id"], target_name=target["name"],
                                         judge_id=judge["id"], judge_name=judge["name"], created_by=None)


def capability_evaluation_in(target: dict, judge: dict, state: str) -> dict:
    """A capability evaluation of ``target`` judged by ``judge`` standing in ``state``; returns the stored row.

    ``pending`` is as created; ``preparing``, ``running`` and ``reviewing`` are active stages; ``completed`` (with a
    score), ``failed`` and ``cancelled`` are ended.
    """
    from flowgate.ai.evaluation.repository import ai_evaluations

    evaluation_id = active_capability_evaluation(target, judge)["evaluation_id"]
    if state in ("preparing", "running", "reviewing"):
        assert ai_evaluations.advance(evaluation_id, state)
    elif state == "completed":
        assert ai_evaluations.advance(evaluation_id, "reviewing")
        assert ai_evaluations.complete(evaluation_id, total_score=80, review_summary="original", item_scores=[])
    elif state in ("failed", "cancelled"):
        assert ai_evaluations.finish(evaluation_id, lifecycle=state, reason_code="fixture")
    elif state != "pending":
        raise ValueError(f"unknown evaluation state {state}")
    return ai_evaluations.get(evaluation_id)


def evaluation_row(evaluation_id: str) -> dict:
    """The stored capability evaluation."""
    from flowgate.ai.evaluation.repository import ai_evaluations

    return ai_evaluations.get(evaluation_id)


def active_review_loop(run: dict, provider: dict, rework_provider: dict | None = None) -> dict:
    """A document review loop of the finished ``run`` (a run detail) that is still in its review stage.

    ``provider`` reviews; ``rework_provider`` (default ``provider``) reworks.
    """
    from flowgate.ai.invoke.repository import ai_invoke_document_review_loops as loops
    from flowgate.infra.db.connection import now_iso

    stamp = now_iso()
    reworker = rework_provider or provider
    return loops.insert({
        "run_id": run["run_id"], "group_id": run["group_id"], "doc_ref": run["doc_ref"],
        "review_count": 1, "reviewer_provider_id": provider["id"], "review_criteria": "document_type_default",
        "rework_provider_id": reworker["id"], "rework_timeout_sec": 1800, "failure_restart_max_attempts": 0,
        "total_timeout_sec": 3600, "review_baseline_id": 0, "baseline_revision_no": 0, "starts_with_rework": False,
        "started_at": stamp, "deadline_at": stamp, "current_stage": "review"})


def set_user_repeat_max(user: dict, value: int | None) -> None:
    """The user's own repeat-count ceiling (``None`` restores the system default)."""
    from flowgate.ai.providers.repository import user_ai_preferences

    user_ai_preferences.patch(user["user_id"], {"repeat_count_max": value})


def set_system_repeat_max(value: str) -> None:
    """The stored system ``ai_repeat_count_max`` (a raw value, so a corrupt one can be stored too)."""
    from flowgate.account.settings.repository import system_settings

    system_settings.set_value("ai_repeat_count_max", value, "integer")


def store_title_choices(user: dict, provider_id: str) -> None:
    """The user's and the system's title AI stored as ``provider_id`` unchecked, as an older removal left them."""
    from flowgate.account.settings.repository import system_settings
    from flowgate.ai.providers.repository import user_ai_preferences

    user_ai_preferences.patch(user["user_id"], {"title_provider": provider_id})
    system_settings.set_value("ai_title_provider", provider_id)


def stored_choices(user: dict) -> dict:
    """The rows as stored: the user's title AI and AI order, and the system's title AI (``None``: no row)."""
    from flowgate.account.settings.repository import system_settings
    from flowgate.ai.providers.repository import user_ai_preferences
    from flowgate.infra.db.connection import get_store

    order = get_store()._fetch_all("SELECT provider_id FROM user_ai_order WHERE user_id = ? ORDER BY sort_order",
                                   [user["user_id"]])
    return {"title": user_ai_preferences.get(user["user_id"])["title_provider"],
            "order": [row["provider_id"] for row in order],
            "system_title": system_settings.get_value("ai_title_provider")}


def finished_test_run(doc_id: str, *, status: str = "failed", error: str | None = None, passed: int = 0, failed: int = 0,
             cases: list[dict] | None = None, runner_id: str = "testkit") -> dict:
    """A finished test run of ``doc_id``. A case is ``{"kind", "cmd", "output_tail", "exit_code"}``.

    Runs of one document are read newest first, so build them oldest first.
    """
    from flowgate.delivery.verify.repository import ts_runs

    items = [{**case, "case_no": f"C{index}"} for index, case in enumerate(cases or [], 1)]
    run = ts_runs.insert_run(doc_id=doc_id, revision_no=1, triggered_via="ui", runner_id=runner_id, cases=items)
    for stored, case in zip(ts_runs.list_cases(run["run_id"]), cases or []):
        ts_runs.mark_case_finished(case_id=stored["id"], result="fail" if case.get("exit_code") else "pass",
                                   exit_code=case.get("exit_code"), duration_ms=1,
                                   output_tail=case.get("output_tail", ""))
    ts_runs.finish_run(run_id=run["run_id"], status=status, case_passed=passed, case_failed=failed, error=error)
    return ts_runs.get_run(run["run_id"])


def chain_test_run_token(document: dict, issued_to: dict) -> dict:
    """The consumed ``test_run`` token of an unmanned chain on ``document`` (it carries a continuation target)."""
    from flowgate.account.identity.repository import tokens as db_tokens
    from flowgate.account.identity.tokens import service

    issued = service.issue(project=document["project_id"], group_id=document.get("group_id"),
                           action_scope="test_run", doc_ref=document["doc_id"], issued_to=issued_to["user_id"],
                           continuation_target_seq=1)
    db_tokens.consume(issued["token_id"])
    return issued


def end_capability_evaluation(evaluation: dict) -> None:
    """The capability evaluation ends (cancelled), so it no longer protects its two providers."""
    from flowgate.ai.evaluation.repository import ai_evaluations

    if not ai_evaluations.finish(evaluation["evaluation_id"], lifecycle="cancelled", reason_code="cancelled_by_user"):
        raise AssertionError(f"evaluation {evaluation['evaluation_id']} was not active")


def stop_review_loop(loop: dict) -> None:
    """The review loop of ``active_review_loop`` stops on a passed review, so it no longer protects its providers."""
    from flowgate.ai.invoke.repository import ai_invoke_document_review_loops as loops

    stopped, _latest = loops.checkpoint(
        loop["run_id"], expected_round_no=loop["round_no"], expected_stage="review",
        expected_updated_at=loop["updated_at"], current_stage="stopped", stop_reason="review_passed")
    if not stopped:
        raise AssertionError(f"review loop of {loop['run_id']} was not stopped")


def reopen_flow(admin_user: dict, docs: list, sequence: tuple = ("T", "TS", "TSR", "TR")) -> dict:
    """A Flow holding ``docs`` as ``(seq, type, review status)`` rows and a decided workflow sequence.

    The sequence slots follow ``sequence`` in order; a slot whose type has a document points at it.
    Returns the ids by type (``ids["TS"]``, ``ids["TS_seq"]``) plus ``group_id``, ``project_id``,
    ``user_id``, ``root`` (the R or B document) and ``sequence_id``.
    """
    from flowgate.flow.workflow.repository import workflow_sequences as sequences
    from flowgate.workspace.document.repository import documents
    from testkit import seed

    project = seed.projects.create_project(admin_user)
    flow = seed.flows.create_flow(project)
    ids = {"group_id": flow["group_id"], "project_id": project["project_id"], "user_id": admin_user["user_id"]}
    for seq, type_code, review_status in docs:
        created = seed.documents.create_document(flow, admin_user, type_code=type_code, title=type_code,
                                                 status="open", seq=seq)
        documents.update(created["doc_id"], {"doc_review_status": review_status, "revision_no": 1})
        ids[type_code], ids[type_code + "_seq"] = created["doc_id"], seq
    root = ids.get("R") or ids["B"]
    sequences.insert_sequence(root)
    row = sequences.get_sequence_by_doc_id(root)
    for order, type_code in enumerate(sequence, start=1):
        sequences.insert_sequence_item(row["id"], order, type_code, type_code, "doc", order)
    for item in sequences.get_sequence_items(row["id"]):
        if ids.get(item["type"]):
            sequences.set_item_result_doc_id(item["id"], ids[item["type"]])
    ids["root"], ids["sequence_id"] = root, row["id"]
    return ids


def set_document_revision(doc_id: str, revision_no: int) -> None:
    """The document is now at ``revision_no`` (as if it had been edited after a test run)."""
    from flowgate.workspace.document.repository import documents

    documents.update(doc_id, {"revision_no": revision_no})


def append_pending_slot(ids: dict, type_code: str, label: str, order: int) -> None:
    """One more workflow slot without a result document at the end of the decided sequence."""
    from flowgate.flow.workflow.repository import workflow_sequences as sequences

    sequences.insert_sequence_item(ids["sequence_id"], order, type_code, label, "doc", order)


# ── Agents and the remote runs that target them ─────────────────────────────────────────────────

AGENT_WORKDIR = "/tmp/flowgate/${AGENT_JOB_ID}"
REMOTE_API_BASE = "https://api.example.test/v1"
REMOTE_CLI_API_BASE = "https://flowgate.example.test/flowgate/api/v1"
REMOTE_CLI_COMMAND = "claude --secret-flag-0129 -p"
REMOTE_CLI_TOKEN = "fgt_secret_token_0129_value"
REMOTE_CLI_SCRATCH = "/srv/flowgate/scratch/run-0129"
REMOTE_CLI_TOKEN_SCRATCH = "/srv/flowgate/scratch/token-0129"


def heartbeat(agent: dict, *, ai_cli: bool = True, ai_api: bool = True, os_name: str = "linux") -> None:
    """The Agent reports in (online) with the capabilities ``ai_cli`` and ``ai_api``."""
    from flowgate.ai.agents.registry import AgentService

    AgentService().heartbeat(agent["credential"], {
        "agent_id": agent["agent_id"], "protocol_version": 1, "agent_version": "test", "os": os_name,
        "architecture": "x86_64", "reported_capabilities": {"ai_cli": ai_cli, "ai_api": ai_api, "storage": False}})


def add_agent(*, owner: str | None = None, ai_cli: bool = True, ai_api: bool = True, os_name: str = "linux",
              workdir: str | None = AGENT_WORKDIR, register: bool = True) -> dict:
    """A created Agent (``agent_id``, ``credential``); registered and online unless ``register`` is False.

    Needs ``FLOWGATE_AGENT_PEPPER`` in the environment, which ``ai/providers/conftest.py`` sets.
    """
    import uuid

    from flowgate.ai.agents.registry import AgentService

    service = AgentService(owner_user_id=owner) if owner else AgentService()
    agent = service.create({"name": "Agent " + uuid.uuid4().hex[:8], "remote_workdir": workdir})
    found = {"agent_id": agent["agent_id"], "credential": None}
    if register:
        token = service.issue(agent["agent_id"])["enrollment_token"]
        found["credential"] = AgentService().enroll({"enrollment_token": token,
                                                     "protocol_version": 1})["agent_credential"]
        heartbeat(found, ai_cli=ai_cli, ai_api=ai_api, os_name=os_name)
    return found


def remote_api_provider(target: str | None, **fields) -> dict:
    """A provider dict of a remote API connection that runs on the Agent ``target``."""
    return {"id": "aip_remote_api", "name": "Remote API", "exec_type": "api", "kind": "openai",
            "exec_location": "remote", "target_agent_id": target, "api_base_url": REMOTE_API_BASE,
            "api_model": "glm", **fields}


def remote_cli_provider(target: str | None, **fields) -> dict:
    """A provider dict of a remote CLI connection that runs on the Agent ``target``."""
    return {"id": "aip_remote", "name": "Remote", "exec_type": "cli", "kind": "claude",
            "cli_command": REMOTE_CLI_COMMAND, "exec_location": "remote", "target_agent_id": target, **fields}


def _run_row(**fields) -> dict:
    import threading
    import time
    import uuid

    return {"run_id": "run_" + uuid.uuid4().hex[:10], "project_id": None, "graph_exec_id": None, "group_id": None,
            "token_id": None, "cancel_event": threading.Event(), "started_mono": time.monotonic(),
            "timed_out": False, **fields}


def remote_api_run(**fields) -> dict:
    """The run dict the invoke engine hands to the remote API transport."""
    return _run_row(**{"issued_to": None, **fields})


def api_worker_run(**fields) -> dict:
    """The run dict of a document run as the provider chain and the API tool loop read it (no document is bound)."""
    return remote_api_run(**{
        "raw_token": None, "doc_ref": None, "action_scope": "new", "mode": "single", "docs_target": 1,
        "timeout_sec": 600, "fallback_history": [], "provider": None, "provider_id": None, **fields})


def remote_cli_run(**fields) -> dict:
    """The run dict the invoke engine hands to ``remote.execute`` for a remote CLI attempt."""
    return _run_row(**{
        "api_base_url": REMOTE_CLI_API_BASE, "scratch_dir": REMOTE_CLI_SCRATCH,
        "token_scratch_dir": REMOTE_CLI_TOKEN_SCRATCH, "raw_token": REMOTE_CLI_TOKEN, "fallback_history": [],
        "attempt_no": 1, "completion_oracle": lambda: False, **fields})


def change_review_stage(loop: dict, stage: str) -> dict:
    """The review loop moves to ``stage`` (``review`` or ``rework``); returns the loop as stored afterwards."""
    from flowgate.ai.invoke.repository import ai_invoke_document_review_loops as loops

    changed, latest = loops.checkpoint(loop["run_id"], expected_round_no=loop["round_no"],
                                       expected_stage=loop["current_stage"], expected_updated_at=loop["updated_at"],
                                       current_stage=stage)
    if not changed:
        raise AssertionError(f"review loop of {loop['run_id']} did not move to {stage}")
    return latest


def review_loop_request(review_count: int, failure_restart_max_attempts: int) -> dict:
    """The ``document_review_loop`` part of a start request."""
    return {"reviewer_provider_id": "reviewer", "review_criteria": "document_type_default",
            "rework_provider_id": "reworker", "rework_timeout_sec": 1800, "rework_message": "fix every finding",
            "total_timeout_sec": 3600, "review_count": review_count,
            "failure_restart_max_attempts": failure_restart_max_attempts}


def plain_reopen_docs(*extra: tuple, root_status: str = "wf_in_progress") -> list:
    """R, T, TS and a later TR, all approved, plus the ``extra`` rows ``(seq, type)`` (for ``reopen_flow``)."""
    base = [(1, "R", root_status), (2, "T", "approved"), (3, "TS", "approved"), (5, "TR", "approved")]
    return base + [(seq, type_code, "approved") for seq, type_code in extra]


def review_status(doc_id: str) -> str:
    """The document's ``doc_review_status``."""
    from flowgate.workspace.document.repository import documents

    return documents.get_by_id(doc_id)["doc_review_status"]


def slot_of(ids: dict, type_code: str) -> dict:
    """The workflow slot of ``type_code`` in the decided sequence of ``reopen_flow`` ids."""
    from flowgate.flow.workflow.repository import workflow_sequences as sequences

    return next(item for item in sequences.get_sequence_items(ids["sequence_id"]) if item["type"] == type_code)
