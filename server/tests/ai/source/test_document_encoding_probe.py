"""Encoding verdicts of worker-submitted documents: the probe line, fingerprints and trusted origins.

The submission side is ``POST /inbox`` (action ``new``, dry run) with a worker token; the card document edit
side is ``common_checks`` of the card document edit rules, which the Designer, the agent and chat edits share.
"""
import hashlib

import pytest

from flowgate.account.identity.tokens import service as token_service
from flowgate.ai.source import encoding_probe
from flowgate.flow.card.document_edit.contracts import Origin
from flowgate.flow.card.document_edit.errors import GraphApiError
from flowgate.flow.card.document_edit.rules import common_checks
from testkit import seed

TOKEN_ID = "tok-v02gui-0009-doc"
PROBE = encoding_probe.probe_for(TOKEN_ID)
QUESTION_BODY = (
    "# \u00ec\u00a7\u0088\u00eb\u00ac\u00b8 \u00ec\u00a0\u0095\u00eb\u00a6\u00ac\n\n"
    "\u00ec\u0099\u009c \u00ec\u0095\u0088\u00eb\u0090\u0098\u00ec\u00a7\u0080??\n"
    "?? ??? ?\n"
    "What now????\n"
    "\u00e6\u0097\u00a5\u00e6\u009c\u00ac\u00e8\u00aa\u009e\u00e3\u0082\u0082\u00e5\u0090\u008c\u00e3\u0081\u0098\u00ef\u00bc\u009f\u00ef\u00bc\u009f \u00e9\u00a7\u0085 \u00e8\u00be\u00bc \u00f0\u00a0\u00ae\u00b7 \u00f0\u009f\u0098\u0080\n"
)
DOC = {"doc_id": "flowgate.v02gui.0009.0003-NR", "project_id": "flowgate", "type_code": "NR", "revision_no": 1}


def sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def lose_glyph(probe: str, replacement: str = "??") -> str:
    return probe.replace(encoding_probe.PROBE_GLYPH, replacement)


# -- encoding_probe.split_document_probe ---------------------------------------------

@pytest.mark.parametrize("sent, stored", [
    (QUESTION_BODY + PROBE + "\n", QUESTION_BODY),
    (QUESTION_BODY + PROBE, QUESTION_BODY),
    ("a\r\nb\r\n" + PROBE + "\r\n\n", "a\r\nb\r\n"),
    ("no newline" + "\n" + PROBE, "no newline\n"),
    (PROBE + "\n", ""),
])
def test_document_split_keeps_everything_before_the_probe_line(sent, stored):
    text, status, received = encoding_probe.split_document_probe(sent, PROBE)
    assert status == encoding_probe.PROBE_MATCHED
    assert text == stored
    assert received == PROBE


def test_document_split_leaves_absent_and_broken_text_untouched():
    broken = QUESTION_BODY + lose_glyph(PROBE) + "\n"
    assert encoding_probe.split_document_probe(broken, PROBE)[:2] == (broken, encoding_probe.PROBE_BROKEN)
    assert encoding_probe.split_document_probe(QUESTION_BODY, PROBE)[:2] == (QUESTION_BODY, encoding_probe.PROBE_ABSENT)


# -- card document edit (Designer / chat / agent) ------------------------------------

@pytest.mark.parametrize("origin, trusted", [
    (Origin(), True),                                                    # Designer session
    (Origin("wp_deploy"), True),
    (Origin("recovery"), True),
    (Origin("agent", token_id=TOKEN_ID), False),
    (Origin("chat", token_id=TOKEN_ID), False),                          # CLI chat: the worker's own transport
    (Origin("chat", token_id=TOKEN_ID, server_call_id="call-1"), True),  # API run, FlowGate posts
    (None, False),
])
def test_transport_trust_follows_the_origin_of_the_edit(origin, trusted):
    assert common_checks.transport_trusted(origin) is trusted


def test_designer_edit_with_question_marks_is_accepted():
    common_checks.encoding_guard(QUESTION_BODY, DOC, None, "ko", origin=Origin())


def test_worker_edit_without_probe_keeps_the_question_mark_rule():
    with pytest.raises(GraphApiError):
        common_checks.encoding_guard(QUESTION_BODY, DOC, None, "ko", origin=Origin("agent", token_id=TOKEN_ID))


def test_worker_edit_with_probe_is_accepted_and_stored_without_it():
    origin = Origin("agent", token_id=TOKEN_ID)
    probe = common_checks.split_probe(QUESTION_BODY + PROBE + "\n", origin)
    assert probe.text == QUESTION_BODY and probe.status == encoding_probe.PROBE_MATCHED
    common_checks.encoding_guard(probe.text, DOC, {"body_sha256": sha(probe.raw)}, "ko", origin=origin, probe=probe)


def test_worker_edit_with_broken_probe_is_refused():
    origin = Origin("chat", token_id=TOKEN_ID)
    probe = common_checks.split_probe(QUESTION_BODY + lose_glyph(PROBE, "?") + "\n", origin)
    assert probe.status == encoding_probe.PROBE_BROKEN
    with pytest.raises(GraphApiError):
        common_checks.encoding_guard(probe.text, DOC, None, "ko", origin=origin, probe=probe)


def test_trusted_origin_never_strips_text():
    text = QUESTION_BODY + PROBE + "\n"
    assert common_checks.split_probe(text, Origin()).text == text


# -- POST /inbox action=new ----------------------------------------------------------

class Intake:
    """A Flow with a predecessor document and the means to submit a new document with a worker token."""

    def __init__(self, project, flow, owner, predecessor, api_client):
        self.project, self.flow, self.owner, self.predecessor = project, flow, owner, predecessor
        self.api = api_client

    def token(self) -> dict:
        return token_service.issue(
            project=self.project["project_id"], group_id=self.flow["group_id"], action_scope="new",
            doc_ref=self.predecessor["doc_id"], issued_to=self.owner["user_id"])

    def submit(self, content, *, token=None, **extra):
        """POST a dry-run ``new`` of a memo with ``content``; returns the response."""
        issued = token or self.token()
        body = {"action": "new", "project": self.project["project_id"], "module": self.flow.get("module") or "none",
                "group_name": self.flow["group_id"], "prev_doc_id": self.predecessor["doc_id"], "doc_type": "M",
                "title": "\u00eb\u00ac\u00bc\u00ec\u009d\u008c\u00ed\u0091\u009c \u00eb\u00ac\u00b8\u00ec\u0084\u009c", "content": content, "dry_run": True}
        body.update(extra)
        return self.api(token=issued["raw_token"]).post("/api/v1/inbox", json=body)


@pytest.fixture
def intake(storage_root, admin_user, api_client) -> Intake:
    project = seed.projects.create_project(admin_user)
    flow = seed.flows.create_flow(project)
    predecessor = seed.documents.create_document(flow, admin_user, type_code="R", status="open")
    return Intake(project, flow, admin_user, predecessor, api_client)


def test_inbox_new_with_probe_accepts_question_marks(intake):
    token = intake.token()
    sent = QUESTION_BODY + encoding_probe.probe_for(token["token_id"]) + "\n"
    response = intake.submit(sent, token=token, body_sha256=sha(sent), body_chars=len(sent))
    assert response.status_code == 200, response.text
    assert response.json()["dry_run"] is True


def test_inbox_new_accepts_a_fingerprint_computed_with_or_without_the_probe_line(intake):
    token = intake.token()
    sent = QUESTION_BODY + encoding_probe.probe_for(token["token_id"]) + "\n"
    for basis in (sent, QUESTION_BODY):
        response = intake.submit(sent, token=token, body_sha256=sha(basis), body_chars=len(basis))
        assert response.status_code == 200, response.text


def test_inbox_new_with_a_wrong_fingerprint_names_the_file_as_sent(intake):
    token = intake.token()
    sent = QUESTION_BODY + encoding_probe.probe_for(token["token_id"]) + "\n"
    response = intake.submit(sent, token=token, body_sha256=sha("other"))
    assert response.status_code == 422
    assert sha(sent) in response.json()["error_message"]


def test_inbox_new_probe_does_not_cover_the_separate_title_field(intake):
    token = intake.token()
    sent = QUESTION_BODY + encoding_probe.probe_for(token["token_id"]) + "\n"
    response = intake.submit(sent, token=token, title="?? ??? ?")
    assert response.status_code == 422


def test_inbox_new_without_probe_keeps_the_question_mark_rule(intake):
    response = intake.submit(QUESTION_BODY)
    assert response.status_code == 422


def test_inbox_new_with_broken_probe_is_refused_even_with_a_force_reason(intake):
    token = intake.token()
    sent = QUESTION_BODY + lose_glyph(encoding_probe.probe_for(token["token_id"])) + "\n"
    response = intake.submit(sent, token=token, force_encoding_reason="really needs to go through")
    assert response.status_code == 422
    assert "probe" in response.json()["error_message"]


def test_inbox_new_without_probe_but_with_fingerprint_still_meets_the_hard_signals(intake):
    body = "clean line\nbroken \u00ef\u00bf\u00bd line\n"
    refused = intake.submit(body, body_sha256=sha(body))
    assert refused.status_code == 422
    forced = intake.submit(body, body_sha256=sha(body), force_encoding_reason="genuinely part of the document")
    assert forced.status_code == 200, forced.text
