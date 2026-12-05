"""Server runs of a specification TS: the whole scenario and one case."""


def test_routes_refuse_an_anonymous_caller(anonymous_client):
    assert anonymous_client.post("/api/v1/documents/ts/test-spec/runs").status_code == 401
    assert anonymous_client.post("/api/v1/documents/ts/test-spec/cases/TC-001/run").status_code == 401


def test_run_of_a_scenario_without_automated_cases_is_refused(client, spec_ts):
    response = client.post(f"/api/v1/documents/{spec_ts['doc_id']}/test-spec/runs")

    assert response.status_code == 422
    assert response.json()["error"] == "no_automated_bindings"


def test_run_of_a_manual_case_is_refused(client, spec_ts):
    response = client.post(f"/api/v1/documents/{spec_ts['doc_id']}/test-spec/cases/TC-001/run")

    assert response.status_code == 422
    assert response.json()["error"] == "case_not_selectable"


def test_run_of_an_unknown_case_is_not_found(client, spec_ts):
    response = client.post(f"/api/v1/documents/{spec_ts['doc_id']}/test-spec/cases/TC-777/run")

    assert response.status_code == 404
    assert response.json()["error"] == "case_not_found"


def test_run_of_an_executable_scenario_is_refused(client, legacy_ts):
    response = client.post(f"/api/v1/documents/{legacy_ts['doc_id']}/test-spec/runs")

    assert response.status_code == 422
    assert response.json()["error"] == "legacy_ts_requires_execution"


def test_run_of_an_unknown_document_is_not_found(client):
    assert client.post("/api/v1/documents/flowgate.none.0001.0001-TS/test-spec/runs").status_code == 404
    assert client.post("/api/v1/documents/flowgate.none.0001.0001-TS/test-spec/cases/TC-001/run").status_code == 404


def test_run_by_a_user_without_the_run_permission_is_refused(outsider_client, spec_ts):
    whole = outsider_client.post(f"/api/v1/documents/{spec_ts['doc_id']}/test-spec/runs")
    one = outsider_client.post(f"/api/v1/documents/{spec_ts['doc_id']}/test-spec/cases/TC-001/run")

    assert whole.status_code == 403
    assert one.status_code == 403


def test_run_of_the_whole_scenario_by_a_token_is_refused(api_client, worker_token, spec_ts):
    response = api_client(token=worker_token(spec_ts, "test_run")).post(
        f"/api/v1/documents/{spec_ts['doc_id']}/test-spec/runs")

    assert response.status_code == 403
    assert response.json()["error"] == "test_run_scope_forbidden"


def test_run_of_a_case_by_a_token_of_another_scope_is_refused(api_client, worker_token, spec_ts):
    response = api_client(token=worker_token(spec_ts, "edit")).post(
        f"/api/v1/documents/{spec_ts['doc_id']}/test-spec/cases/TC-001/run")

    assert response.status_code == 403
    assert response.json()["error"] == "test_run_scope_forbidden"
