"""A worker's report that names a document by its number is rejected at submission (F95).

The finder itself is covered in ``tests/modules/flow_gate/test_document_mentions_v02test_0095.py``; these cases
pin where it is called: the agent edit path (``AgentRule.validate_and_build``), with the text the AI sent and the
document being written, before anything is stored. Reuses the 0127 agent fixture (real SQLite, real token).
"""
from test_card_document_edit_0127 import env, F, D, HEADER  # noqa: F401 -- env is the fixture agent builds on
from test_card_document_edit_agent_0127 import agent, payload, assert_failure, errors  # noqa: F401
from flowgate.flow.card.identity import document_mentions
from flowgate.workspace.document.repository import documents

FOUND = [{"written": "0004-T", "doc_id": F + ".0004-T", "use": "F12-3(Task B)'s instruction"}]


def test_a_report_naming_a_document_number_is_rejected_and_nothing_is_stored(agent, monkeypatch):
    seen = []

    def find(flow_id, texts, locale=None, *, report_doc_id=None):
        seen.append((flow_id, list(texts), report_doc_id))
        return FOUND

    monkeypatch.setattr(document_mentions, "find", find)
    content = HEADER + "read 0004-T first\n"
    value = assert_failure(agent.post(payload(content=content)), 422, "invalid_content")
    # The finder got this Flow, the body as the AI sent it, and the document being written.
    assert seen and all(flow == F and doc == D and len(texts) == 1 and "read 0004-T first" in texts[0]
                        for flow, texts, doc in seen)
    error = errors(value)[0]
    assert error["field"] == "content" and error["reason"] == document_mentions.ERROR_REASON
    assert error["validation"]["documents"] == FOUND
    assert "0004-T → F12-3(Task B)'s instruction" in value["error_message"]
    assert error["validation"]["message"] == value["error_message"]
    assert documents.get_by_id(D)["revision_no"] == 0


def test_a_report_without_document_numbers_is_stored_as_before(agent, monkeypatch):
    monkeypatch.setattr(document_mentions, "find", lambda *a, **k: [])
    response = agent.post(payload())
    assert response.status_code == 200, response.text
    assert documents.get_by_id(D)["revision_no"] == 1


def test_the_real_finder_leaves_a_non_report_line_alone(agent):
    # D is the instruction line of its card: a number in it is not this check's business.
    response = agent.post(payload(content=HEADER + "see " + D.rsplit(".", 1)[-1] + "\n"))
    assert response.status_code == 200, response.text
