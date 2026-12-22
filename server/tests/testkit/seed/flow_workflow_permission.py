"""Callers of the permission tests of the two-form workflow routes, and what a refused call must leave unchanged."""
from testkit import seed
from testkit.seed import flow_workflow

STEP = {"id": 1, "type": "T", "label": "Build it"}
SESSION = [("anonymous", 401), ("outsider", 403), ("viewer", 403)]
BEARER = [("anonymous", 401), ("outsider-worker", 403), ("outsider", 403), ("viewer", 403)]
BEARER_READ = [("anonymous", 401), ("outsider-worker", 403), ("outsider", 403), ("viewer", 200)]


def session_caller(api_client, outsider, viewer, who):
    return {"anonymous": api_client(), "outsider": api_client(outsider), "viewer": api_client(viewer)}[who]


def bearer_caller(api_client, outsider, viewer, document, who):
    if who == "anonymous":
        return api_client()
    if who == "outsider-worker":
        return api_client(token=seed.tokens.issue_worker_token(document, outsider)["raw_token"])
    return api_client({"outsider": outsider, "viewer": viewer}[who])


def decided_state(client, doc):
    return client.get(f"/api/v1/workflow/{doc['doc_id']}/head").json()


def workflow_state(client, doc):
    """What a write route could change: the head, the sequence rows, the document status and the tokens of the project."""
    stored = flow_workflow.stored_document(doc["doc_id"])
    sequence = client.get(f"/api/v1/workflow/{doc['doc_id']}/sequence")
    return {
        "head": decided_state(client, doc),
        "sequence": sequence.json() if sequence.status_code == 200 else sequence.status_code,
        "status": (stored["status"], stored["doc_review_status"]),
        "tokens": seed.tokens.count_in_project(doc["project_id"]),
    }
