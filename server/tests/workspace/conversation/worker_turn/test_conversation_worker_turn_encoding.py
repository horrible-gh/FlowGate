"""POST /api/v1/conversation/{doc_id}/turn: the encoding checks, the probe line and the body fingerprint."""
import hashlib

import pytest

from flowgate.ai.source import encoding_probe


# Text a lossy transport leaves behind: it carries the Unicode replacement character.
BROKEN = "broken " + chr(0xFFFD) + " text"


def payload(token, body="done", **extra):
    return {"body": body, "idempotency_key": token["token_id"], **extra}


# ── encoding checks ─────────────────────────────────────────────────────────

def test_body_with_a_replacement_character_is_refused_and_the_token_stays_usable(worker_client, conversation, chat_token):
    refused = worker_client.post(f"/api/v1/conversation/{conversation['doc_id']}/turn",
                                 json=payload(chat_token, body=BROKEN))

    assert refused.status_code == 422
    assert refused.json()["ok"] is False and refused.json()["error_message"]
    retry = worker_client.post(f"/api/v1/conversation/{conversation['doc_id']}/turn", json=payload(chat_token))
    assert retry.status_code == 201 and retry.json()["turn"]["seq"] == 1


def test_body_ending_with_a_damaged_probe_is_refused(worker_client, conversation, chat_token):
    response = worker_client.post(f"/api/v1/conversation/{conversation['doc_id']}/turn",
                                  json=payload(chat_token, body="hello\nfg-probe:wrong"))

    assert response.status_code == 422
    assert "fg-probe:wrong" in response.json()["error_message"]


def test_matching_probe_line_is_removed_from_the_stored_turn(worker_client, conversation, chat_token):
    probe = encoding_probe.probe_for(chat_token["token_id"])

    response = worker_client.post(f"/api/v1/conversation/{conversation['doc_id']}/turn",
                                  json=payload(chat_token, body=f"hello\n{probe}\n"))

    assert response.status_code == 201
    assert response.json()["turn"]["body"] == "hello"


@pytest.mark.parametrize("wrong", [{"body_sha256": "0" * 64}, {"body_chars": 999}, {"body_chars": "many"}])
def test_fingerprint_that_does_not_match_the_body_is_refused(worker_client, conversation, chat_token, wrong):
    response = worker_client.post(f"/api/v1/conversation/{conversation['doc_id']}/turn",
                                  json=payload(chat_token, body="hello", **wrong))

    assert response.status_code == 422


def test_fingerprint_that_matches_the_body_is_accepted(worker_client, conversation, chat_token):
    response = worker_client.post(
        f"/api/v1/conversation/{conversation['doc_id']}/turn",
        json=payload(chat_token, body="hello", body_chars=5, body_sha256=hashlib.sha256(b"hello").hexdigest()))

    assert response.status_code == 201


def test_force_reason_lets_a_mismatching_body_through(worker_client, conversation, chat_token):
    response = worker_client.post(
        f"/api/v1/conversation/{conversation['doc_id']}/turn",
        json=payload(chat_token, body="hello", body_sha256="0" * 64, force_encoding_reason="shell pipe lost characters"))

    assert response.status_code == 201



# ── encoding probe and fingerprint: what the probe line proves ──────────────

QUESTION_MARKS = "why not??\n?? ??? ?\n????"
LITERAL_REPLACEMENT = "U+FFFD looks like " + chr(0xFFFD)
KOREAN = "한글 문장입니다"
MOJIBAKE = KOREAN.encode("utf-8").decode("cp1252", errors="replace")   # UTF-8 bytes read as a Windows code page


def probe_line(token):
    return encoding_probe.probe_for(token["token_id"])


def damaged_probe_line(token):
    return probe_line(token).encode("cp949", errors="replace").decode("cp949")


def sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def turn_post(worker_client, conversation, token, body, **extra):
    return worker_client.post(f"/api/v1/conversation/{conversation['doc_id']}/turn", json=payload(token, body=body, **extra))


@pytest.mark.parametrize("body", [QUESTION_MARKS, LITERAL_REPLACEMENT], ids=["question-marks", "replacement-character"])
def test_a_matching_probe_proves_the_path_and_lets_suspicious_text_through(worker_client, conversation, chat_token, body):
    response = turn_post(worker_client, conversation, chat_token, f"{body}\n{probe_line(chat_token)}")

    assert response.status_code == 201
    assert response.json()["turn"]["body"] == body


def test_a_damaged_probe_is_refused_even_with_a_force_reason(worker_client, conversation, chat_token):
    response = turn_post(worker_client, conversation, chat_token, f"clean body\n{damaged_probe_line(chat_token)}",
                         force_encoding_reason="worker confirms this is intentional")

    assert response.status_code == 422 and "fg-probe:" in response.json()["error_message"]


def test_without_a_probe_question_marks_are_refused_but_clean_text_is_accepted(worker_client, conversation, chat_token):
    refused = turn_post(worker_client, conversation, chat_token, "?? ??? ?")
    accepted = turn_post(worker_client, conversation, chat_token, KOREAN)

    assert refused.status_code == 422
    assert accepted.status_code == 201 and accepted.json()["turn"]["body"] == KOREAN


def test_without_a_probe_text_that_was_decoded_with_the_wrong_code_page_is_refused(worker_client, conversation, chat_token):
    response = turn_post(worker_client, conversation, chat_token, MOJIBAKE)

    assert response.status_code == 422 and response.json()["ok"] is False


def test_a_matching_fingerprint_does_not_excuse_mis_decoded_text_but_clean_question_marks_pass(
        worker_client, conversation, chat_token):
    clean = "two question marks?? are fine"

    mangled = turn_post(worker_client, conversation, chat_token, MOJIBAKE, body_sha256=sha(MOJIBAKE), body_chars=len(MOJIBAKE))
    accepted = turn_post(worker_client, conversation, chat_token, clean, body_sha256=sha(clean), body_chars=len(clean))

    assert mangled.status_code == 422 and accepted.status_code == 201


def test_the_fingerprint_is_checked_against_the_body_including_the_probe_line(worker_client, conversation, chat_token):
    raw = f"{KOREAN}\n{probe_line(chat_token)}"

    stripped_hash = turn_post(worker_client, conversation, chat_token, raw, body_sha256=sha(KOREAN))
    whole_hash = turn_post(worker_client, conversation, chat_token, raw, body_sha256=sha(raw), body_chars=len(raw))

    assert stripped_hash.status_code == 422
    assert whole_hash.status_code == 201 and whole_hash.json()["turn"]["body"] == KOREAN


def test_dry_run_reports_whether_the_probe_matched_or_broke(worker_client, client, conversation, chat_token):
    matched = turn_post(worker_client, conversation, chat_token, f"?? ???\n{probe_line(chat_token)}", dry_run=True)
    broken = turn_post(worker_client, conversation, chat_token, f"text\n{damaged_probe_line(chat_token)}", dry_run=True)

    assert matched.status_code == broken.status_code == 200
    assert (matched.json()["corrupted"], matched.json()["encoding_probe"]) == (False, "matched")
    assert (broken.json()["corrupted"], broken.json()["encoding_probe"]) == (True, "broken")
    assert client.get(f"/api/v1/documents/{conversation['doc_id']}/conversation/turns").json()["turns"] == []


def test_a_repeat_with_the_probe_line_replays_the_turn_stored_without_it(worker_client, conversation, chat_token):
    body = f"reply\n{probe_line(chat_token)}"
    first = turn_post(worker_client, conversation, chat_token, body)

    again = turn_post(worker_client, conversation, chat_token, body)

    assert first.status_code == 201 and again.status_code == 200
    assert again.json()["replayed"] is True and again.json()["turn"]["body"] == "reply"


@pytest.mark.parametrize("reason", ["too short", "          ", "a b c d e f"], ids=["eight-characters", "blank", "six-letters-and-spaces"])
def test_a_force_reason_under_ten_characters_is_not_a_bypass(worker_client, conversation, chat_token, reason):
    response = turn_post(worker_client, conversation, chat_token, MOJIBAKE, force_encoding_reason=reason)

    assert response.status_code == 422


def test_a_matching_fingerprint_is_trusted_over_the_question_mark_heuristic(worker_client, conversation, chat_token):
    body = "?? ??? ?"

    unproven = turn_post(worker_client, conversation, chat_token, body)
    fingerprinted = turn_post(worker_client, conversation, chat_token, body, body_sha256=sha(body), body_chars=len(body))

    assert unproven.status_code == 422
    assert fingerprinted.status_code == 201 and fingerprinted.json()["turn"]["body"] == body
