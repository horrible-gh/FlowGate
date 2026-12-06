"""Encoding verdicts of chat turns: a worker's probe line, its fingerprint, and the trusted browser session.

A worker appends its turn at ``POST /conversation/<doc>/turn`` with a chat token; a signed-in user posts at
``POST /documents/<doc>/conversation/turn``.
"""
import pytest

from flowgate.account.identity.tokens import service as token_service
from testkit import seed
from testkit.seed import ai_source as source_seed

QUESTION_MARKS = "\u00ec\u0099\u009c \u00ec\u0095\u0088\u00eb\u0090\u0098\u00ec\u00a7\u0080??\n?? ??? ?\n????"


class Chat:
    """One conversation (CH) of a Flow and the means to give a worker a chat token for it."""

    def __init__(self, project: dict, flow: dict, owner: dict, doc_id: str):
        self.project, self.flow, self.owner, self.doc_id = project, flow, owner, doc_id

    def token(self, locale: str | None = None) -> dict:
        return token_service.issue(
            project=self.project["project_id"], group_id=self.flow["group_id"], action_scope="chat",
            doc_ref=self.doc_id, issued_to=self.owner["user_id"], continuation_locale=locale)


@pytest.fixture
def chat(storage_root, admin_user) -> Chat:
    project = seed.projects.create_project(admin_user)
    flow = seed.flows.create_flow(project)
    created = seed.conversations.create_conversation(flow, admin_user)
    return Chat(project, flow, admin_user, created["doc_id"])


@pytest.fixture
def worker_post(api_client, chat):
    """``worker_post(body, token=None, locale=None, **extra)``: the worker turn route; returns ``(token, response)``."""
    def send(body, *, token=None, locale=None, **extra):
        issued = token or chat.token(locale)
        payload = {"body": body, "idempotency_key": issued["token_id"], **extra}
        response = api_client(token=issued["raw_token"]).post(f"/api/v1/conversation/{chat.doc_id}/turn", json=payload)
        return issued, response
    return send


@pytest.mark.parametrize("sent, stored", [
    (QUESTION_MARKS + "\n{probe}", QUESTION_MARKS),
    ("?? ??? ?\n{probe}\n", "?? ??? ?"),
    ("U+FFFD looks like \u00ef\u00bf\u00bd\n{probe}", "U+FFFD looks like \u00ef\u00bf\u00bd"),
])
def test_worker_turn_with_matching_probe_keeps_question_marks_and_drops_the_probe(chat, worker_post, sent, stored):
    token = chat.token()
    _, response = worker_post(sent.format(probe=source_seed.probe_of(token)), token=token)
    assert response.status_code == 201, response.text
    assert response.json()["turn"]["body"] == stored


@pytest.mark.parametrize("locale", ["ko", "en", "ja"])
def test_worker_turn_with_broken_probe_is_refused_even_with_a_force_reason(chat, worker_post, api_client, locale):
    token = chat.token(locale)
    lost = source_seed.damaged(source_seed.probe_of(token), "cp949")
    _, response = worker_post(f"clean body\n{lost}", token=token,
                              force_encoding_reason="worker confirms intentional")
    assert response.status_code == 422
    message = response.json()["error_message"]
    assert "fg-probe:" in message
    if locale != "ko":
        assert not any("\u00ea\u00b0\u0080" <= ch <= "\u00ed\u009e\u00a3" for ch in message)
    # nothing was stored and the token is still usable for the corrected resend
    listed = api_client(token=token["raw_token"]).get(f"/api/v1/conversation/{chat.doc_id}/turns")
    assert listed.status_code == 200 and listed.json()["turns"] == []
    token_service.verify(token["raw_token"])


@pytest.mark.parametrize("text, status", [
    ("?? ??? ?", 422),
    ("\u00ec\u00a0\u0095\u00ec\u0083\u0081\u00ec\u00a0\u0081\u00ec\u009d\u00b8 \u00ed\u0095\u009c\u00ea\u00b8\u0080 \u00eb\u00b3\u00b8\u00eb\u00ac\u00b8\u00ec\u009e\u0085\u00eb\u008b\u0088\u00eb\u008b\u00a4", 201),
])
def test_worker_turn_without_probe_keeps_the_question_mark_rule(worker_post, text, status):
    _, response = worker_post(text)
    assert response.status_code == status, response.text


def test_worker_turn_with_matching_fingerprint_still_meets_the_hard_signals(worker_post):
    mangled = "\u00ed\u0095\u009c\u00ea\u00b8\u0080 \u00eb\u00ac\u00b8\u00ec\u009e\u00a5\u00ec\u009e\u0085\u00eb\u008b\u0088\u00eb\u008b\u00a4".encode("utf-8").decode("cp1252", errors="replace")
    _, refused = worker_post(mangled, body_sha256=source_seed.sha256_hex(mangled), body_chars=len(mangled))
    assert refused.status_code == 422
    clean = "\u00eb\u00ac\u00bc\u00ec\u009d\u008c\u00ed\u0091\u009c \u00eb\u0091\u0090 \u00ea\u00b0\u009c?? \u00ea\u00b4\u009c\u00ec\u00b0\u00ae\u00ec\u008a\u00b5\u00eb\u008b\u0088\u00eb\u008b\u00a4"
    _, accepted = worker_post(clean, body_sha256=source_seed.sha256_hex(clean), body_chars=len(clean))
    assert accepted.status_code == 201, accepted.text


def test_fingerprint_is_checked_against_the_file_including_the_probe_line(chat, worker_post):
    wrong = chat.token()
    _, refused = worker_post(f"\u00eb\u00b3\u00b8\u00eb\u00ac\u00b8\n{source_seed.probe_of(wrong)}", token=wrong, body_sha256=source_seed.sha256_hex("\u00eb\u00b3\u00b8\u00eb\u00ac\u00b8"))
    assert refused.status_code == 422
    token = chat.token()
    raw = f"\u00eb\u00b3\u00b8\u00eb\u00ac\u00b8\n{source_seed.probe_of(token)}"
    _, accepted = worker_post(raw, token=token, body_sha256=source_seed.sha256_hex(raw), body_chars=len(raw))
    assert accepted.status_code == 201, accepted.text
    assert accepted.json()["turn"]["body"] == "\u00eb\u00b3\u00b8\u00eb\u00ac\u00b8"


@pytest.mark.parametrize("text", ["\u00ec\u0099\u009c \u00ec\u0095\u0088\u00eb\u0090\u0098\u00ec\u00a7\u0080?? ?? ???", "\u00eb\u00ac\u00b8\u00ec\u009e\u00a5 \u00ef\u00bf\u00bd \u00ed\u008f\u00ac\u00ed\u0095\u00a8"])
def test_signed_in_user_turn_is_not_corruption_checked(api_client, chat, text):
    response = api_client(chat.owner).post(
        f"/api/v1/documents/{chat.doc_id}/conversation/turn",
        json={"body": text, "idempotency_key": "idem-key-session-a"})
    assert response.status_code == 201, response.text
    turn = response.json()["turn"]
    assert turn["speaker"] == "user" and turn["body"] == text


def test_dry_run_reports_the_probe_status_and_the_verdict(chat, worker_post):
    token = chat.token()
    _, matched = worker_post(f"?? ???\n{source_seed.probe_of(token)}", token=token, dry_run=True)
    assert matched.status_code == 200, matched.text
    assert matched.json()["corrupted"] is False and matched.json()["encoding_probe"] == "matched"
    _, broken = worker_post(f"text\n{source_seed.damaged(source_seed.probe_of(token), 'cp932')}", token=token, dry_run=True)
    assert broken.status_code == 200
    assert broken.json()["corrupted"] is True and broken.json()["encoding_probe"] == "broken"


def test_replay_of_a_consumed_token_matches_the_body_without_the_probe(chat, worker_post):
    token = chat.token()
    _, first = worker_post(f"reply\n{source_seed.probe_of(token)}", token=token)
    assert first.status_code == 201, first.text
    _, replay = worker_post("reply", token=token)
    assert replay.status_code == 200, replay.text
    assert replay.json()["turn"]["seq"] == first.json()["turn"]["seq"]
