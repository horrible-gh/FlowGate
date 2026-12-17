"""Stand-ins for scenario text and the test-run evidence storage boundary."""
import json

import pytest


@pytest.fixture
def empty_scenario(monkeypatch):
    from flowgate.delivery.verify.runs import service

    monkeypatch.setattr(service, "_read_doc_content_or_empty", lambda doc: "")


@pytest.fixture
def scenario_text(monkeypatch):
    """Make every scenario read as ``text``: call the returned setter with the scenario's markdown."""
    from flowgate.delivery.verify.runs import service

    def set_text(text):
        monkeypatch.setattr(service, "_read_doc_content_or_empty", lambda doc: text)

    return set_text

@pytest.fixture
def recorded_evidence(monkeypatch):
    """Record files and the observation that production evidence.record_execution writes."""
    from flowgate.delivery.verify.runs import evidence

    def record(exit_code, output, duration_ms=13, output_raw=None):
        case = "TC-001"
        files, observed = {}, {}
        monkeypatch.setattr(evidence.test_runs, "list_cases", lambda run_id: [{"id": 7, "case_no": case}])
        monkeypatch.setattr(evidence.test_runs, "update_case_observation", lambda **kw: observed.update(kw))
        monkeypatch.setattr(evidence, "attempt_for", lambda doc_id, case_id, run_id=None: 1)

        def upload(flow_id, part, user, mode, test_evidence):
            files[part.filename] = part.file.read()

        monkeypatch.setattr(evidence.flow, "upload", upload)
        evidence.record_execution({"doc_id": "TS-1", "group_id": "g1"},
                                  {"run_id": "run-1", "runner_id": "u1", "locale": "en"},
                                  case, exit_code, duration_ms, output, output_raw)
        return files, observed

    return record


@pytest.fixture
def scenario_attempt_lookup(monkeypatch):
    """Set the attempt lookup result or a callable that represents a failing lookup."""
    from flowgate.flow.card.document_edit.agent import scenario_save

    def set_result(result):
        lookup = result if callable(result) else lambda token: result
        monkeypatch.setattr(scenario_save, "one_stage_attempt", lookup)

    return set_result


@pytest.fixture
def report_lists(monkeypatch):
    """Make a scenario's report a recorded result that lists the evidence ``keys``; ``None`` makes it unreadable."""
    from flowgate.delivery.verify.runs import card_changes, evidence

    def set_keys(keys):
        def rows(doc, run, stored):
            if keys is None:
                raise RuntimeError("report projection failed")
            return [{"evidence": [{"kind": "file", "value": "fg-attachment:" + key} for key in keys]}]

        monkeypatch.setattr(evidence.test_runs, "latest_spec_run", lambda doc_id, revision_no=None: {"run_id": "run-x"})
        monkeypatch.setattr(evidence.test_runs, "list_cases", lambda run_id: [])
        monkeypatch.setattr(card_changes, "current_rows", rows)

    return set_keys


@pytest.fixture
def evidence_with_room(monkeypatch):
    """Run production evidence.record_execution for an exit-0 case of TC-001 when the scenario has room for ``room``
    more evidence files; returns the files kept as (name, kind) and the run's ``evidence_errors``."""
    from flowgate.delivery.verify.runs import evidence
    from flowgate.workspace.document.attachments.errors import AttachmentError

    def record(room):
        kept, meta = [], {}
        monkeypatch.setattr(evidence.test_runs, "list_cases", lambda run_id: [{"id": 7, "case_no": "TC-001"}])
        monkeypatch.setattr(evidence.test_runs, "update_case_observation", lambda **kw: None)
        monkeypatch.setattr(evidence.test_runs, "get_run", lambda run_id: None)
        monkeypatch.setattr(evidence.test_runs, "set_run_result_meta",
                            lambda run_id, raw: meta.update(json.loads(raw)))
        monkeypatch.setattr(evidence, "attempt_for", lambda doc_id, case_id, run_id=None: 1)

        def upload(flow_id, part, user, mode, test_evidence):
            if len(kept) >= room:
                raise AttachmentError(409, "ATTACHMENT_LIMIT_REACHED", "full", reason="evidence_limit")
            kept.append((part.filename, test_evidence["kind"]))

        monkeypatch.setattr(evidence.flow, "upload", upload)
        evidence.record_execution({"doc_id": "TS-1", "group_id": "g1"},
                                  {"run_id": "run-1", "runner_id": "u1", "locale": "en"},
                                  "TC-001", 0, 13, "hello", b"hello")
        return kept, meta.get("evidence_errors", [])

    return record


@pytest.fixture
def report_rebuilds(monkeypatch):
    """Watch the scenario report rebuild (``card_changes.regenerate``, which still runs): ``calls`` holds, per rebuild,
    the scenario and the evidence keys it had at that moment; ``fail(True)`` makes the rebuild raise until
    ``fail(False)``."""
    from types import SimpleNamespace

    from flowgate.delivery.verify.runs import card_changes, evidence

    real, state, calls = card_changes.regenerate, {"fail": False}, []

    def regenerate(doc):
        calls.append((doc["doc_id"], [row["key"] for row in evidence.tagged(doc)]))
        if state["fail"]:
            raise RuntimeError("report rebuild failed")
        return real(doc)

    monkeypatch.setattr(card_changes, "regenerate", regenerate)
    return SimpleNamespace(calls=calls, fail=lambda on: state.update(fail=on))


class _GoneRouteTarget:
    """Simulate a target disappearing after the access check, before the route reads it."""

    @staticmethod
    def get_by_id(_doc_id):
        return None

    @staticmethod
    def get_run(_run_id):
        return None


@pytest.fixture
def hide_route_targets(monkeypatch):
    """Hide only the route's own document and run reads when called."""
    from flowgate.delivery.verify.runs import routes

    def hide():
        monkeypatch.setattr(routes, "db_docs", _GoneRouteTarget)
        monkeypatch.setattr(routes, "db_test_runs", _GoneRouteTarget)

    return hide


@pytest.fixture
def held_evidence_removal(monkeypatch):
    """Pause deletion after the server has accepted the batch and claimed its requests."""
    import threading

    from flowgate.delivery.verify.runs import evidence

    reached, release = threading.Event(), threading.Event()
    remove = evidence.remove_approved

    def held(*args, **kwargs):
        reached.set()
        assert release.wait(60), "evidence removal was never released"
        return remove(*args, **kwargs)

    monkeypatch.setattr(evidence, "remove_approved", held)
    yield reached, release
    release.set()


@pytest.fixture
def fail_evidence_claim_once(monkeypatch):
    """One request encounters a database failure on its first claim. Retries use the real store."""
    from flowgate.delivery.verify.repository import evidence_delete_requests as requests

    claim = requests.claim

    def fail_once(request_id):
        def attempt(key, *args, **kwargs):
            if key == request_id:
                monkeypatch.setattr(requests, "claim", claim)
                raise RuntimeError("database temporarily unavailable")
            return claim(key, *args, **kwargs)

        monkeypatch.setattr(requests, "claim", attempt)

    return fail_once


@pytest.fixture
def single_recovery_page(monkeypatch):
    """Limit each page to one request so recovery has to read multiple pages."""
    from flowgate.delivery.verify.runs import delete_requests

    monkeypatch.setattr(delete_requests, "RECOVER_PAGE", 1)
