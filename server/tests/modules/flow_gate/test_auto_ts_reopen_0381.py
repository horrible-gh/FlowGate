from __future__ import annotations

import json
import os
import sqlite3
import sys
from contextlib import contextmanager
from pathlib import Path
from typing import Optional
from unittest.mock import MagicMock

import pytest

os.environ["TESTING"] = "1"
os.environ.setdefault("SECRET_KEY", "test-secret-key-for-testing-only-32c")
_SERVER_DIR = Path(__file__).resolve().parents[3]
_SCHEMA_DIR = _SERVER_DIR / "sql" / "migrations" / "sqlite"
sys.path.insert(0, str(_SERVER_DIR))


class _MockDB:
    def __init__(self, db_path: str):
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON")

    def execute(self, sql: str, params=None):
        self._conn.execute(sql, params or [])
        self._conn.commit()

    def fetch_one(self, sql: str, params=None):
        row = self._conn.execute(sql, params or []).fetchone()
        return dict(row) if row else None

    def fetch_all(self, sql: str, params=None):
        return [dict(row) for row in self._conn.execute(sql, params or []).fetchall()]

    @contextmanager
    def begin_transaction(self):
        self._conn.execute("BEGIN")
        txn = _MockTxn(self._conn)
        try:
            yield txn
            self._conn.commit()
        except Exception:
            self._conn.rollback()
            raise

    def close(self):
        self._conn.close()


class _MockTxn:
    def __init__(self, conn):
        self._conn = conn
        self._last_cursor = None

    def execute(self, sql: str, params=None):
        self._last_cursor = self._conn.execute(sql, params or [])

    def fetch_one(self):
        row = self._last_cursor.fetchone() if self._last_cursor is not None else None
        return dict(row) if row else None

    def fetch_all(self):
        if self._last_cursor is None:
            return []
        return [dict(row) for row in self._last_cursor.fetchall()]


@pytest.fixture
def auto_store(tmp_path, monkeypatch):
    mock_db = _MockDB(str(tmp_path / "auto-reopen.db"))
    for sql_file in sorted(_SCHEMA_DIR.glob("*.sql")):
        mock_db._conn.executescript(sql_file.read_text(encoding="utf-8"))
    mock_db._conn.commit()
    storage_root = tmp_path / "storage"
    storage_root.mkdir()
    monkeypatch.setenv("FLOWGATE_STORAGE_DIR", str(storage_root))

    from flowgate.infra.db import connection as conn_mod

    original_store = conn_mod.STORE

    class _PatchedStore(conn_mod.FlowGateStore):
        def __init__(self):
            self._db = mock_db
            self._sq = None

    conn_mod.STORE = _PatchedStore()
    yield storage_root
    conn_mod.STORE = original_store
    mock_db.close()


def _seed_group(
    storage_root: Path,
    suffix: str,
    *,
    root_done: bool = False,
    with_ac: bool = False,
    with_tsr: bool = False,
    with_phantom: bool = False,
) -> dict:
    from flowgate.workspace.document.repository import documents as db_docs
    from flowgate.workspace.project.repository import groups as db_groups
    from flowgate.workspace.project.repository import projects
    from flowgate.account.identity.repository import users
    from flowgate.flow.workflow.repository import workflow_sequences as db_wfseq
    from flowgate.infra.storage import paths as storage_paths

    project_id = f"auto0381{suffix}"
    group_id = f"auto0381.default.{suffix}"
    user_id = f"usr_auto_{suffix}"
    projects.create({"project_id": project_id, "project_name": f"Auto {suffix}"})
    users.create({
        "user_id": user_id,
        "username": f"auto{suffix}",
        "email": f"auto{suffix}@test.com",
        "password": "hashed",
    })
    db_groups.create({
        "group_id": group_id,
        "project_id": project_id,
        "module": "default",
        "title": f"Auto reopen {suffix}",
    })

    specs = [
        (1, "R", "Root", "wf_done" if root_done else "wf_in_progress"),
        (2, "T", "Task", "approved"),
        (3, "TS", "Scenario", "approved"),
        (5, "TR", "Later task report", "approved"),
    ]
    if with_tsr:
        specs.append((4, "TSR", "Prior report", "approved"))
    if with_ac:
        specs.append((6, "AC", "Final approval", "approved"))
    if with_phantom:
        specs.append((7, "P", "Phantom", "approved"))

    ids = {"project_id": project_id, "group_id": group_id, "user_id": user_id}
    for seq, type_code, title, review_status in specs:
        doc_code = f"{seq:04d}-{type_code}"
        doc_id = f"{group_id}.{doc_code}"
        file_path = None
        if type_code != "AC":
            path = storage_paths.document_path(
                project_id=project_id,
                group_code=group_id,
                doc_code=doc_code,
                filename="document.md",
                module="default",
            )
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(f"---\ntitle: {title}\n---\n# {title}\n", encoding="utf-8")
            file_path = storage_paths.to_storage_relative(path, project_id)
        db_docs.create({
            "doc_id": doc_id,
            "project_id": project_id,
            "module": "default",
            "group_id": group_id,
            "type_code": type_code,
            "seq": seq,
            "title": title,
            "owner_id": user_id,
            "file_path": file_path,
        })
        db_docs.update(doc_id, {"doc_review_status": review_status})
        ids[type_code] = doc_id

    db_wfseq.insert_sequence(ids["R"])
    sequence = db_wfseq.get_sequence_by_doc_id(ids["R"])
    for order, type_code in enumerate(("T", "TS", "TSR", "TR"), start=1):
        db_wfseq.insert_sequence_item(
            sequence["id"], order, type_code, type_code, "doc", order
        )
    for item in db_wfseq.get_sequence_items(sequence["id"]):
        result_doc_id = ids.get(item["type"])
        if result_doc_id:
            db_wfseq.set_item_result_doc_id(item["id"], result_doc_id)
    return ids


def _create_run(ts_doc_id: str, runner_id: str, *, result: str = "fail", finish: bool = True):
    from flowgate.workspace.document.repository import documents as db_docs
    from flowgate.delivery.verify.repository import ts_runs as db_runs

    doc = db_docs.get_by_id(ts_doc_id)
    run = db_runs.insert_run(
        doc_id=ts_doc_id,
        revision_no=doc.get("revision_no") or 0,
        triggered_via="ui",
        runner_id=runner_id,
        cases=[{"case_no": "TC-1", "title": "case", "cmd": "false", "expect": "pass"}],
    )
    case = db_runs.list_cases(run["run_id"])[0]
    db_runs.mark_case_finished(
        case_id=case["id"], result=result, exit_code=1 if result == "fail" else 0,
        duration_ms=1, output_tail="red" if result == "fail" else "green",
    )
    if finish:
        db_runs.finish_run(
            run_id=run["run_id"], status="failed" if result == "fail" else "passed",
            case_passed=0 if result == "fail" else 1,
            case_failed=1 if result == "fail" else 0,
        )
    return db_runs.get_run(run["run_id"])


def _auto(ids: dict, run: dict, rework_instruction=None):
    from flowgate.flow.workflow.decision import rework
    from flowgate.workspace.document.core.mutation_policy import system_principal

    return rework.auto_reopen_failed_ts(
        ts_doc_id=ids["TS"],
        target_seq=3,
        actor_user_id=ids["user_id"],
        reason="test_run_code_failure",
        run_id=run["run_id"],
        mutation_context=system_principal(
            user_id=ids["user_id"], group_id=ids["group_id"], run_id=run["run_id"]
        ),
        rework_instruction=rework_instruction,
    )


def test_1_unmanned_code_red_reopens_preserves_run_and_notifies_once(auto_store, monkeypatch):
    from flowgate.workspace.document.repository import documents as db_docs
    from flowgate.delivery.verify.repository import ts_runs as db_runs
    from flowgate.flow.workflow.repository import workflow_return_points as db_rp
    from flowgate.infra.db.connection import get_store
    from flowgate.delivery.verify.runs import service as test_run_service
    from flowgate.flow.workflow.decision import rework

    ids = _seed_group(auto_store, "u1")
    run = _create_run(ids["TS"], ids["user_id"])
    monkeypatch.setattr(rework.git_service, "reopen_group_git", MagicMock())
    time_machine_reopen = MagicMock(wraps=rework.reopen_to_target)
    monkeypatch.setattr(rework, "reopen_to_target", time_machine_reopen)
    outcome = _auto(ids, run)

    time_machine_reopen.assert_called_once()
    assert time_machine_reopen.call_args.kwargs["doc_id"] == ids["TS"]
    assert time_machine_reopen.call_args.kwargs["target_seq"] == 3
    assert outcome["auto_reopened"] is True
    assert db_docs.get_by_id(ids["TS"])["doc_review_status"] == "pending_review"
    assert db_docs.get_by_id(ids["TR"])["doc_review_status"] == "pending_review"
    assert db_rp.get_by_group(ids["group_id"]) is not None
    assert db_runs.get_run(run["run_id"])["tsr_doc_id"] is None
    assert len(db_runs.list_cases(run["run_id"])) == 1

    monkeypatch.setattr(
        test_run_service,
        "_continuation_token_for_doc",
        lambda *_: {"issued_to": ids["user_id"], "continuation_target_seq": 9},
    )
    doc = db_docs.get_by_id(ids["TS"])
    test_run_service._maybe_notify_chain_failure(doc, run, auto_reopen=outcome)
    test_run_service._maybe_notify_chain_failure(doc, run, auto_reopen=outcome)
    rows = get_store()._fetch_all(
        "SELECT metadata FROM workflow_events WHERE event_type = 'continuous_work_failed'"
    )
    assert len(rows) == 1
    metadata = json.loads(rows[0]["metadata"])
    assert metadata["auto_reopened"] is True
    assert metadata["target_doc_id"] == ids["TS"]
    assert metadata["target_seq"] == 3
    assert metadata["run_id"] == run["run_id"]


def test_1b_rework_instruction_lands_only_on_the_reopened_ts(auto_store, monkeypatch):
    """T3 rework handoff: the classification-specific instruction and
    evidence must be readable off the reopened TS document itself (rejection_reason /
    rejection_history), not just implied by a bare reason string, and must not leak onto
    sibling documents (e.g. the TR at a later seq) swept into the same rewind."""
    from flowgate.workspace.document.repository import documents as db_docs
    from flowgate.flow.workflow.decision import rework

    ids = _seed_group(auto_store, "u1b")
    run = _create_run(ids["TS"], ids["user_id"])
    monkeypatch.setattr(rework.git_service, "reopen_group_git", MagicMock())

    instruction = (
        "PRODUCT_DEFECT: modify the product source guided by the evidence below...\n\n"
        "- run_id: " + run["run_id"]
    )
    outcome = _auto(ids, run, rework_instruction=instruction)
    assert outcome["auto_reopened"] is True

    ts_doc = db_docs.get_by_id(ids["TS"])
    assert ts_doc["doc_review_status"] == "pending_review"
    assert ts_doc["rejection_reason"] == instruction
    history = json.loads(ts_doc["rejection_history"])
    assert history[-1]["reason"] == instruction
    assert history[-1]["rejected_by"] == ids["user_id"]
    assert history[-1]["ai_response"] is None

    tr_doc = db_docs.get_by_id(ids["TR"])
    assert tr_doc["doc_review_status"] == "pending_review"
    assert not tr_doc.get("rejection_reason")
    assert json.loads(tr_doc["rejection_history"] or "[]") == []


def _drive_code_red_broadcasts(monkeypatch, *, continuation_token, recovery="code"):
    """Run the CODE-RED hook with the SSE bus captured, for one token flavour.

    ``recovery`` mirrors what the real ``engine_recipe_service.handle_run_failure`` returns:
    "skip" for a manual/UI run (no consumed chain token) and "code" for an unmanned/continuous
    one — the classification-pending branch that "code" now takes needs its
    own DB writes stubbed out since these tests never touch a real store.
    """
    from flowgate.delivery.verify.repository import ts_runs as db_test_runs
    from flowgate.ai.providers import engine_recipe as engine_recipe_service
    from flowgate.delivery.report.review import failure_origin_review as failure_origin_review_service
    from flowgate.delivery.verify.runs import service as test_run_service
    from flowgate.flow.workflow.decision import rework

    doc = {"doc_id": "g.0003-TS", "group_id": "g", "project_id": "p", "seq": 3, "owner_id": "u"}
    run = {"run_id": "run-ui", "runner_id": "u", "status": "failed"}
    emitted: list[tuple[str, dict]] = []
    monkeypatch.setattr(test_run_service, "_broadcast", lambda kind, _doc, payload: emitted.append((kind, payload)))
    monkeypatch.setattr(engine_recipe_service, "classify_failure", lambda *_: engine_recipe_service.CODE)
    monkeypatch.setattr(engine_recipe_service, "handle_run_failure", lambda *_: recovery)
    monkeypatch.setattr(test_run_service, "_continuation_token_for_doc", lambda *_a, **_k: continuation_token)
    monkeypatch.setattr(test_run_service, "_maybe_notify_chain_failure", lambda *_a, **_k: None)
    monkeypatch.setattr(db_test_runs, "set_failure_origin_pending", lambda *_a: None)
    monkeypatch.setattr(db_test_runs, "set_failure_origin_hold", lambda *_a: None)
    monkeypatch.setattr(failure_origin_review_service, "dispatch_failure_origin_review", lambda **_k: None)
    monkeypatch.setattr(
        rework,
        "auto_reopen_failed_ts",
        lambda **_kw: {"auto_reopened": True, "target_doc_id": doc["doc_id"], "target_seq": 3, "run_id": run["run_id"]},
    )

    test_run_service._emit_finished(doc, run, None)
    test_run_service._handle_terminal_case_failure(doc, run, [{"result": "fail", "kind": "case"}])
    return emitted


def test_2_manual_code_red_emits_post_rework_refresh(monkeypatch):
    # A manual/UI run carries no consumed chain token, so the real
    # engine_recipe_service.handle_run_failure returns "skip" here — CODE reds outside an
    # Unmanned chains still reopen immediately (preserves manual/UI behavior),
    # unlike the continuous code path covered by test_11 below.
    emitted = _drive_code_red_broadcasts(monkeypatch, continuation_token=None, recovery="skip")
    assert [kind for kind, _ in emitted] == [
        "test_run_finished", "group_view_refresh", "group_view_refresh"
    ]
    payload = emitted[-1][1]
    assert payload["reason"] == "test_run_code_failure_auto_reopen"
    assert payload["doc_id"] == "g.0003-TS"
    assert payload["target_seq"] == 3
    assert payload["run_id"] == "run-ui"
    # The user-facing sentence is the client's to render: a server-side Korean string here
    # would be invisible to the en/ja bundles and untranslatable.
    assert not any(
        any("가" <= ch <= "힣" for ch in str(value)) for value in payload.values()
    )


def test_11_unmanned_code_red_defers_reopen_then_refreshes_once_classified(monkeypatch):
    """The unmanned chain is watched on screen too.

    _emit_finished broadcasts this run's group_view_refresh BEFORE the rewind commits, so
    a browser that only sees that one keeps rendering the TS as approved. Gating the
    post-rewind refresh on "manual runs only" made the unmanned chain — the main automation
    path — silently keep the stale, pre-rewind screen until a hand reload.

    T3 inserted failure-origin classification between a continuous CODE red and
    its reopen, so the second refresh no longer fires inside _handle_terminal_case_failure
    itself (it only dispatches the classifier and parks the run) — it fires once
    resume_failure_origin_branch performs the now-classified reopen. Both halves are checked
    here so the original guarantee (the unmanned chain never keeps a stale screen) still holds.
    """
    from flowgate.delivery.verify.repository import ts_runs as db_test_runs
    from flowgate.delivery.verify.runs import service as test_run_service

    emitted = _drive_code_red_broadcasts(
        monkeypatch,
        continuation_token={"issued_to": "u", "continuation_target_seq": 9},
    )
    assert [kind for kind, _ in emitted] == ["test_run_finished", "group_view_refresh"]

    monkeypatch.setattr(test_run_service, "count_code_rework_cycles", lambda _doc_id: 0)
    monkeypatch.setattr(db_test_runs, "list_cases", lambda _run_id: [])
    doc = {"doc_id": "g.0003-TS", "group_id": "g", "project_id": "p", "seq": 3, "owner_id": "u"}
    classified_run = {
        "run_id": "run-ui", "runner_id": "u", "status": "failed",
        "doc_id": "g.0003-TS", "failure_origin": "product_defect",
    }
    test_run_service.resume_failure_origin_branch(doc, classified_run)

    refresh_reasons = [payload.get("reason") for kind, payload in emitted if kind == "group_view_refresh"]
    assert refresh_reasons == ["test_run_finished", "test_run_code_failure_auto_reopen"]


def test_3_unmanned_infra_repair_never_reopens(monkeypatch):
    from flowgate.ai.providers import engine_recipe as engine_recipe_service
    from flowgate.delivery.verify.runs import service as test_run_service
    from flowgate.flow.workflow.decision import rework

    auto = MagicMock()
    notify = MagicMock()
    monkeypatch.setattr(rework, "auto_reopen_failed_ts", auto)
    monkeypatch.setattr(engine_recipe_service, "classify_failure", lambda *_: engine_recipe_service.INFRA)
    monkeypatch.setattr(engine_recipe_service, "handle_run_failure", lambda *_: "repair")
    monkeypatch.setattr(test_run_service, "_maybe_notify_chain_failure", notify)
    result = test_run_service._handle_terminal_case_failure(
        {"doc_id": "g.0003-TS"}, {"run_id": "infra-1"}, []
    )
    assert result is None
    auto.assert_not_called()
    notify.assert_not_called()


def test_4_ui_infra_skip_never_reopens(monkeypatch):
    from flowgate.ai.providers import engine_recipe as engine_recipe_service
    from flowgate.delivery.verify.runs import service as test_run_service
    from flowgate.flow.workflow.decision import rework

    auto = MagicMock()
    notify = MagicMock()
    monkeypatch.setattr(rework, "auto_reopen_failed_ts", auto)
    monkeypatch.setattr(engine_recipe_service, "classify_failure", lambda *_: engine_recipe_service.INFRA)
    monkeypatch.setattr(engine_recipe_service, "handle_run_failure", lambda *_: "skip")
    monkeypatch.setattr(test_run_service, "_maybe_notify_chain_failure", notify)
    test_run_service._handle_terminal_case_failure(
        {"doc_id": "g.0003-TS"}, {"run_id": "infra-ui"}, []
    )
    auto.assert_not_called()
    assert notify.call_args.kwargs["auto_reopen"] is None


def test_5_report_assembly_failure_does_not_enter_rework(auto_store, monkeypatch, tmp_path):
    from flowgate.delivery.verify.repository import ts_runs as db_runs
    from flowgate.delivery.verify.runs import service as test_run_service

    ids = _seed_group(auto_store, "report")
    run = _create_run(ids["TS"], ids["user_id"], result="pass", finish=False)
    monkeypatch.setattr(test_run_service.storage_paths, "resolve_project_src_root", lambda *_a, **_k: tmp_path)
    monkeypatch.setattr(test_run_service, "_record_source_root", lambda *_: None)
    monkeypatch.setattr(test_run_service, "_allocate_port", lambda: 19001)
    monkeypatch.setattr(test_run_service, "_scratch_dir", lambda *_: tmp_path / "scratch")
    monkeypatch.setattr(test_run_service, "_execute_setup", lambda *_: (False, None))
    monkeypatch.setattr(
        test_run_service,
        "_execute_case",
        lambda _d, _r, case, *_a: db_runs.mark_case_finished(
            case_id=case["id"], result="pass", exit_code=0, duration_ms=1, output_tail="green"
        ),
    )
    monkeypatch.setattr(test_run_service, "_execute_teardown", lambda *_: None)
    monkeypatch.setattr(test_run_service, "_finalize_services", lambda *_: None)
    monkeypatch.setattr(test_run_service, "_remove_scratch", lambda *_: None)
    monkeypatch.setattr(test_run_service, "assemble_tsr", MagicMock(side_effect=RuntimeError("report")))
    monkeypatch.setattr(test_run_service.test_command_service, "reflect_from_passed_run", lambda *_: None)
    monkeypatch.setattr(test_run_service.engine_recipe_service, "reflect_from_passed_run", lambda *_: None)
    monkeypatch.setattr(test_run_service, "_emit_finished", lambda *_: None)
    monkeypatch.setattr(test_run_service, "_maybe_notify_chain_failure", lambda *_: None)
    rework_hook = MagicMock()
    monkeypatch.setattr(test_run_service, "_handle_terminal_case_failure", rework_hook)

    test_run_service._execute_run_inner(run)
    finished = db_runs.get_run(run["run_id"])
    assert finished["status"] == "failed"
    assert finished["error"] == "report_assembly_failed"
    rework_hook.assert_not_called()


def test_6_duplicate_and_stale_completion_are_noops(auto_store, monkeypatch):
    from flowgate.workspace.document.repository import documents as db_docs
    from flowgate.flow.workflow.decision import rework

    monkeypatch.setattr(rework.git_service, "reopen_group_git", MagicMock())
    ids = _seed_group(auto_store, "race1")
    run = _create_run(ids["TS"], ids["user_id"])
    assert _auto(ids, run)["auto_reopened"] is True
    duplicate = _auto(ids, run)
    assert duplicate["auto_reopened"] is False
    assert duplicate["auto_reopen_skipped"] == "duplicate_completion"

    stale_ids = _seed_group(auto_store, "race2")
    stale_run = _create_run(stale_ids["TS"], stale_ids["user_id"])
    db_docs.update(stale_ids["TS"], {"revision_no": 1})
    stale = _auto(stale_ids, stale_run)
    assert stale["auto_reopened"] is False
    assert stale["auto_reopen_skipped"] == "stale_revision"
    assert db_docs.get_by_id(stale_ids["TS"])["doc_review_status"] == "approved"
















# ── production-shape replay (the rewind must fire on REAL runs) ──
#
# Tests 1-11 build a synthetic group. The rejections said the opposite of what those
# The reported symptom was that actual test runs still left the instruction approved.
# below are seeded from rows read out of the live database instead, so a shape that
# only exists in production cannot pass here and fail there.

_PROD_DOCS = [
    # (seq, type_code, review_status, status, has_file) — timeweaver.agent.0003, read live.
    (1, "B", "wf_done", "open", True),          # The root is a B (bug), not an R.
    (2, "N", "approved", "open", True),
    (3, "NR", "approved", "open", True),
    (4, "T", "approved", "open", True),
    (5, "TR", "approved", "open", True),
    (6, "TS", "approved", "open", True),        # <- the failing test-scenario instruction
    (7, "TSR", "approved", "open", True),
    (8, "AC", "approved", "draft", False),      # file-less, status 'draft'
]
_PROD_SEQUENCE = [
    (1, "N", "조사지시"), (2, "NR", "조사레포트"), (3, "T", "작업지시"),
    (4, "TR", "작업레포트"), (5, "TS", "테스트시나리오지시"), (6, "TSR", "테스트레포트"),
]
# Verbatim from test_run_cases of trun_20260801_000006 / trun_20260728_000005 /
# trun_20260727_000001 — three genuine REDs whose own case output names a missing module.
_PROD_MODULE_ERROR_TAIL = (
    r"ImportError while loading conftest 'C:\src\server\tests\conftest.py'." "\r\n"
    r"E   ModuleNotFoundError: No module named 'time_weaver'" "\r\n"
)
_PROD_NPM_SETUP_TAIL = (
    "up to date, audited 938 packages in 6s\n53 vulnerabilities (4 low, 24 moderate)\n"
    "npm warn EBADENGINE Unsupported engine {\n"
)


def _seed_production_group(storage_root: Path, suffix: str) -> dict:
    """Rebuild the exact document/sequence shape of a live group that went RED."""
    from flowgate.workspace.document.repository import documents as db_docs
    from flowgate.workspace.project.repository import groups as db_groups
    from flowgate.workspace.project.repository import projects
    from flowgate.account.identity.repository import users
    from flowgate.flow.workflow.repository import workflow_sequences as db_wfseq
    from flowgate.infra.storage import paths as storage_paths

    project_id = f"prod0381{suffix}"
    group_id = f"prod0381.agent.{suffix}"
    user_id = "4d96c7c2-c0be-4f4e-8594-bd65d2a8fa39"   # the live owner_id
    projects.create({"project_id": project_id, "project_name": f"Prod {suffix}"})
    users.create({
        "user_id": user_id, "username": f"prod{suffix}",
        "email": f"prod{suffix}@test.com", "password": "hashed",
    })
    db_groups.create({
        "group_id": group_id, "project_id": project_id,
        "module": "agent", "title": "production replay",
    })

    ids = {"project_id": project_id, "group_id": group_id, "user_id": user_id}
    for seq, type_code, review_status, status, has_file in _PROD_DOCS:
        doc_code = f"{seq:04d}-{type_code}"
        doc_id = f"{group_id}.{doc_code}"
        file_path = None
        if has_file:
            path = storage_paths.document_path(
                project_id=project_id, group_code=group_id, doc_code=doc_code,
                filename="document.md", module="agent",
            )
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(f"---\ntitle: {type_code}\n---\n# {type_code}\n", encoding="utf-8")
            file_path = storage_paths.to_storage_relative(path, project_id)
        db_docs.create({
            "doc_id": doc_id, "project_id": project_id, "module": "agent",
            "group_id": group_id, "type_code": type_code, "seq": seq,
            "title": type_code, "owner_id": user_id, "file_path": file_path,
        })
        db_docs.update(doc_id, {"doc_review_status": review_status, "status": status})
        ids[type_code] = doc_id

    db_wfseq.insert_sequence(ids["B"])
    sequence = db_wfseq.get_sequence_by_doc_id(ids["B"])
    for item_seq, type_code, label in _PROD_SEQUENCE:
        db_wfseq.insert_sequence_item(
            sequence["id"], item_seq, type_code, label, "B", item_seq - 1
        )
    for item in db_wfseq.get_sequence_items(sequence["id"]):
        if ids.get(item["type"]):
            db_wfseq.set_item_result_doc_id(item["id"], ids[item["type"]])
    return ids


def _run_production_red(monkeypatch, tmp_path, ids, cases, setup=None):
    """Drive the real worker entry point over production-shaped cases. No classifier mock."""
    from flowgate.delivery.verify.repository import ts_runs as db_runs
    from flowgate.delivery.verify.runs import service as test_run_service
    from flowgate.flow.workflow.decision import rework

    setup = setup or []
    monkeypatch.setattr(rework.git_service, "reopen_group_git", MagicMock())
    run = db_runs.insert_run(
        doc_id=ids["TS"], revision_no=0, triggered_via="ui", runner_id=ids["user_id"],
        setup=[{"kind": "setup", "case_no": s["case_no"], "title": "", "cmd": "build", "expect": ""}
               for s in setup],
        cases=[{"case_no": c["case_no"], "title": c["case_no"], "cmd": "run", "expect": "pass"}
               for c in cases],
    )

    monkeypatch.setattr(test_run_service.storage_paths, "resolve_project_src_root", lambda *_a, **_k: tmp_path)
    monkeypatch.setattr(test_run_service, "_record_source_root", lambda *_: None)
    monkeypatch.setattr(test_run_service, "_allocate_port", lambda: 19003)
    monkeypatch.setattr(test_run_service, "_scratch_dir", lambda *_: tmp_path / "scratch")

    setup_by_no = {s["case_no"]: s for s in setup}

    def _fake_setup(_doc, run_row, steps, *_a):
        for step in steps:
            spec = setup_by_no[step["case_no"]]
            db_runs.mark_case_finished(
                case_id=step["id"], result=spec["result"], exit_code=spec.get("exit_code"),
                duration_ms=11, output_tail=spec.get("output_tail") or "",
            )
        return (False, None)   # the environment build itself did not abort the run

    monkeypatch.setattr(test_run_service, "_execute_setup", _fake_setup)

    by_no = {c["case_no"]: c for c in cases}

    def _fake_case(_doc, _run, case, *_a):
        spec = by_no[case["case_no"]]
        db_runs.mark_case_finished(
            case_id=case["id"], result=spec["result"],
            exit_code=spec.get("exit_code"), duration_ms=7,
            output_tail=spec.get("output_tail") or "",
        )

    monkeypatch.setattr(test_run_service, "_execute_case", _fake_case)
    monkeypatch.setattr(test_run_service, "_execute_teardown", lambda *_: None)
    monkeypatch.setattr(test_run_service, "_finalize_services", lambda *_: None)
    monkeypatch.setattr(test_run_service, "_remove_scratch", lambda *_: None)
    monkeypatch.setattr(test_run_service, "_broadcast", lambda *_a, **_k: None)

    test_run_service._execute_run_inner(run)
    return db_runs.get_run(run["run_id"])








# ── the workflow SEQUENCE itself, not just the document row ───────────────────
#
# Everything above proves documents.doc_review_status flips. The rejection is about the
# The other half of the requirement: rewind from the test report to before the
# test-scenario instruction was approved. The current step is derived, never stored — it is
# workflow_sequences.get_effective_head (linked-but-unapproved slot wins over the first
# unlinked slot) and the workflow_head_index that DocHeader renders. A RED assembles no
# test report, so before the rewind the head sits on the empty TSR slot; that is the state
# being reported. These two tests pin the head MOVING OFF it, through the real worker.


def _sequence_head(ids: dict) -> Optional[dict]:
    from flowgate.flow.workflow.repository import workflow_sequences as db_wfseq

    root_id = ids.get("R") or ids["B"]
    sequence = db_wfseq.get_sequence_by_doc_id(root_id)
    return db_wfseq.get_effective_head(sequence["id"])


def _slot_status(ids: dict, type_code: str) -> Optional[str]:
    from flowgate.flow.workflow.repository import workflow_sequences as db_wfseq

    root_id = ids.get("R") or ids["B"]
    sequence = db_wfseq.get_sequence_by_doc_id(root_id)
    for item in db_wfseq.get_sequence_items(sequence["id"]):
        if item["type"] == type_code:
            return item.get("status")
    return None


def _run_red_on_seeded_group(monkeypatch, tmp_path, ids):
    """Real `_execute_run_inner` over one failing case. Only OS execution is stubbed."""
    from flowgate.delivery.verify.repository import ts_runs as db_runs
    from flowgate.delivery.verify.runs import service as test_run_service
    from flowgate.flow.workflow.decision import rework

    monkeypatch.setattr(rework.git_service, "reopen_group_git", MagicMock())
    run = db_runs.insert_run(
        doc_id=ids["TS"], revision_no=0, triggered_via="ui", runner_id=ids["user_id"],
        cases=[{"case_no": "TC-1", "title": "assert", "cmd": "run", "expect": "pass"}],
    )
    monkeypatch.setattr(test_run_service.storage_paths, "resolve_project_src_root", lambda *_a, **_k: tmp_path)
    monkeypatch.setattr(test_run_service, "_record_source_root", lambda *_: None)
    monkeypatch.setattr(test_run_service, "_allocate_port", lambda: 19004)
    monkeypatch.setattr(test_run_service, "_scratch_dir", lambda *_: tmp_path / "scratch")
    monkeypatch.setattr(test_run_service, "_execute_setup", lambda *_: (False, None))
    monkeypatch.setattr(test_run_service, "_execute_case", lambda _d, _r, case, *_a: db_runs.mark_case_finished(
        case_id=case["id"], result="fail", exit_code=1, duration_ms=3,
        output_tail="AssertionError: expected 2 got 3",
    ))
    monkeypatch.setattr(test_run_service, "_execute_teardown", lambda *_: None)
    monkeypatch.setattr(test_run_service, "_finalize_services", lambda *_: None)
    monkeypatch.setattr(test_run_service, "_remove_scratch", lambda *_: None)
    monkeypatch.setattr(test_run_service, "_broadcast", lambda *_a, **_k: None)
    test_run_service._execute_run_inner(run)
    return db_runs.get_run(run["run_id"])






# ── The link the previous revisions were missing ──────────────────────────────
# Everything above proves the DATABASE moved. None of it proves the SCREEN moved:
# the workflow strip's colour and the action bar's buttons are computed in the
# browser from the document-detail payload, so a server assertion can be green while
# The strip still paints [테스트시나리오지시] green (complete), and the action bar shows
# no 승인/반려. Pin the exact payload the browser receives. (The v0.1 client
# spec that rendered the real components from the same fixture went away with client/ in
# the fixture now lives with the server tests.)

_UI_CONTRACT_FIXTURE = (
    Path(__file__).resolve().parents[2] / "fixtures" / "autoReopenWorkflowHead.0381.json"
)
_UI_CONTRACT_KEYS = (
    "doc_id", "type_code", "project_id", "group_id", "doc_review_status",
    "workflow_steps", "workflow_root_type", "workflow_head_index", "workflow_head_type",
    "workflow_head_status", "workflow_head_doc_id", "workflow_head_doc_review_status",
    "workflow_self_index", "next_step_exists",
)


def _ui_contract_payload(doc_id: str) -> dict:
    """The document-detail subset DocHeader exposes to the workflow strip / action bar."""
    from flowgate.workspace.document.repository import documents as db_docs
    from flowgate.workspace.document.core import routes as doc_routes

    doc = db_docs.get_by_id(doc_id)
    view = dict(doc_routes._parse_doc_workflow(doc))
    for key in ("doc_id", "type_code", "project_id", "group_id", "doc_review_status"):
        view.setdefault(key, doc.get(key))
        if view.get(key) is None:
            view[key] = doc.get(key)
    return {key: view.get(key) for key in _UI_CONTRACT_KEYS}




# ── The reported failure: the setup phase aborts ──
#
# Read out of the preview server's own database (flowgate_test): 15 consecutive runs of
# test.test.0042.0006-TS between 06:54 and 09:38 on 2026-08-03, every one of them
#   status=failed, error='setup_failed', triggered_via='ui', case_passed=0, case_failed=0
# with SETUP-1 exiting 1 on "The system cannot find the path specified." Not one test case
# ever ran, so nothing above this line could fire: error='setup_failed' is in
# _INFRA_ERROR_CODES, and the setup branch never called rewind. The test-scenario
# instruction stayed approved through all 15 attempts, exactly as reported.

_LIVE_SETUP_CMD = (
    r"cd server && python -m venv .venv && .venv\Scripts\python -m pip install -q -r "
    r"requirements.txt && mariadb-install-db --datadir=\"{SCRATCH}\mariadb\" "
    r"--password=flowgate --port={PORT} --silent && cd ..\client && npm install"
)
_LIVE_SETUP_TAIL = "The system cannot find the path specified.\r\n"


def _run_setup_abort(monkeypatch, tmp_path, ids, *, triggered_via="ui"):
    """Real `_execute_run_inner` whose setup phase aborts, exactly like the live rows."""
    from flowgate.delivery.verify.repository import ts_runs as db_runs
    from flowgate.delivery.verify.runs import service as test_run_service
    from flowgate.flow.workflow.decision import rework

    monkeypatch.setattr(rework.git_service, "reopen_group_git", MagicMock())
    run = db_runs.insert_run(
        doc_id=ids["TS"], revision_no=0, triggered_via=triggered_via, runner_id=ids["user_id"],
        setup=[{"kind": "setup", "case_no": "SETUP-1", "title": "",
                "cmd": _LIVE_SETUP_CMD, "expect": ""}],
        cases=[{"case_no": "TC-1", "title": "contract", "cmd": "pytest -q", "expect": "pass"}],
    )
    monkeypatch.setattr(test_run_service.storage_paths, "resolve_project_src_root", lambda *_a, **_k: tmp_path)
    monkeypatch.setattr(test_run_service, "_record_source_root", lambda *_: None)
    monkeypatch.setattr(test_run_service, "_allocate_port", lambda: 19005)
    monkeypatch.setattr(test_run_service, "_scratch_dir", lambda *_: tmp_path / "scratch")

    def _aborting_setup(_doc, run_row, steps, *_a):
        for step in steps:
            db_runs.mark_case_finished(
                case_id=step["id"], result="fail", exit_code=1, duration_ms=2900,
                output_tail=_LIVE_SETUP_TAIL,
            )
        return (True, "setup_failed")          # the stage aborts — no case is ever started

    monkeypatch.setattr(test_run_service, "_execute_setup", _aborting_setup)
    monkeypatch.setattr(test_run_service, "_execute_case", MagicMock())
    monkeypatch.setattr(test_run_service, "_execute_teardown", lambda *_: None)
    monkeypatch.setattr(test_run_service, "_finalize_services", lambda *_: None)
    monkeypatch.setattr(test_run_service, "_remove_scratch", lambda *_: None)
    monkeypatch.setattr(test_run_service, "_broadcast", lambda *_a, **_k: None)

    test_run_service._execute_run_inner(run)
    return db_runs.get_run(run["run_id"])






# ── the reporter's own group, rebuilt row by row ──────────────────────────────

_LIVE_0042_DOCS = [
    # (seq, type_code, review_status, status) — read from flowgate_test.documents,
    # group test.test.0042, the group every one of the 15 failed runs belongs to.
    (1, "R", "wf_in_progress", "closed"),
    (2, "N", "approved", "open"),
    (3, "NR", "approved", "open"),
    (4, "T", "approved", "open"),
    (5, "TR", "approved", "open"),
    (6, "TS", "approved", "draft"),          # Approved review state, but lifecycle status is draft.
]
_LIVE_0042_SEQUENCE = [
    (1, "N", "調査指示"), (2, "NR", "調査レポート"), (3, "T", "タスク指示"),
    (4, "TR", "タスクレポート"), (5, "TS", "テストシナリオ指示"), (6, "TSR", "テストレポート"),
]


def _seed_live_0042(storage_root: Path, suffix: str) -> dict:
    """test.test.0042 exactly as it stands in the preview database — no TSR doc, no AC."""
    from flowgate.workspace.document.repository import documents as db_docs
    from flowgate.workspace.project.repository import groups as db_groups
    from flowgate.workspace.project.repository import projects
    from flowgate.account.identity.repository import users
    from flowgate.flow.workflow.repository import workflow_sequences as db_wfseq
    from flowgate.infra.storage import paths as storage_paths

    project_id = f"live0042{suffix}"
    group_id = f"live0042.test.{suffix}"
    user_id = "140e7511-cac3-4d73-8833-b5063e0a7d33"      # the reporter's own user_id
    projects.create({"project_id": project_id, "project_name": "live 0042"})
    users.create({"user_id": user_id, "username": f"live{suffix}",
                  "email": f"live{suffix}@test.com", "password": "hashed"})
    db_groups.create({"group_id": group_id, "project_id": project_id,
                      "module": "test", "title": "live 0042"})

    ids = {"project_id": project_id, "group_id": group_id, "user_id": user_id}
    for seq, type_code, review_status, status in _LIVE_0042_DOCS:
        doc_code = f"{seq:04d}-{type_code}"
        doc_id = f"{group_id}.{doc_code}"
        path = storage_paths.document_path(
            project_id=project_id, group_code=group_id, doc_code=doc_code,
            filename="document.md", module="test",
        )
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"---\ntitle: {type_code}\n---\n# {type_code}\n", encoding="utf-8")
        db_docs.create({
            "doc_id": doc_id, "project_id": project_id, "module": "test",
            "group_id": group_id, "type_code": type_code, "seq": seq,
            "title": type_code, "owner_id": user_id,
            "file_path": storage_paths.to_storage_relative(path, project_id),
        })
        db_docs.update(doc_id, {"doc_review_status": review_status, "status": status})
        ids[type_code] = doc_id

    db_wfseq.insert_sequence(ids["R"])
    sequence = db_wfseq.get_sequence_by_doc_id(ids["R"])
    for item_seq, type_code, label in _LIVE_0042_SEQUENCE:
        db_wfseq.insert_sequence_item(
            sequence["id"], item_seq, type_code, label, "R", item_seq - 1
        )
    for item in db_wfseq.get_sequence_items(sequence["id"]):
        if ids.get(item["type"]):
            db_wfseq.set_item_result_doc_id(item["id"], ids[item["type"]])
    return ids
