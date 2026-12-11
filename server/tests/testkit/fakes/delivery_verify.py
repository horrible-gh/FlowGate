"""Stand-ins for scenario text and the test-run evidence storage boundary."""
import pytest


@pytest.fixture
def empty_scenario(monkeypatch):
    from flowgate.delivery.verify.runs import service

    monkeypatch.setattr(service, "_read_doc_content_or_empty", lambda doc: "")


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
