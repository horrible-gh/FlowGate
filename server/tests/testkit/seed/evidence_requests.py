"""Evidence files and delete requests made through the HTTP API."""


def upload(client, ts, name, data):
    response = client.post(f"/api/v1/documents/{ts['doc_id']}/test-spec/cases/TC-001/evidence",
                           files={"file": (name, data, "text/plain")}, data={"kind": "output", "attempt": "1"})
    assert response.status_code == 201, response.text
    return response.json()["key"]


def items(ts, keys):
    return {"items": [{"ts_doc_id": ts["doc_id"], "key": key} for key in keys]}


def requested(api_client, run, ts, keys):
    response = api_client(token=run.token).post("/api/v1/evidence-delete-requests", json=items(ts, keys))
    assert response.status_code == 201, response.text
    return response.json()["requests"]


def evidence_keys(client, ts):
    response = client.get(f"/api/v1/documents/{ts['doc_id']}/test-spec/evidence")
    assert response.status_code == 200, response.text
    return [item["key"] for item in response.json()["attachments"]]


def decide(client, request_id, decision="delete"):
    return client.post(f"/api/v1/evidence-delete-requests/{request_id}/decision", json={"decision": decision})
