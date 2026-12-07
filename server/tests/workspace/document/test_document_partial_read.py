"""Partial reads of one document: meta, outline and section (the AI-token slimming is in test_document_ai_slimming.py)."""
import pytest

from testkit import seed

BODY = ("# Plan\n\nIntro text\n\n"
        "## Alpha\n\nalpha line one\nalpha line two\n\n"
        "## Beta\n\nbeta line\n")
ROUTES = ["meta", "outline", "section?section=Alpha"]


def outline(client, document, **params):
    response = client.get(f"/api/v1/document/{document['doc_id']}/outline", params=params)
    assert response.status_code == 200, response.json()
    return response.json()


def section(client, document, **params):
    return client.get(f"/api/v1/document/{document['doc_id']}/section", params=params)


@pytest.fixture
def body_document(document, save_body):
    save_body(document, BODY)
    return document


# ── meta ────────────────────────────────────────────────────────────────────

def test_meta_describes_the_document_without_its_body(client, body_document):
    response = client.get(f"/api/v1/document/{body_document['doc_id']}/meta")

    assert response.status_code == 200
    body = response.json()
    assert "content" not in body
    assert body["doc_id"] == body_document["doc_id"] and body["type"] == "T" and body["status"] == "draft"
    assert body["body"]["present"] is True and body["body"]["chars"] == len(BODY)
    assert body["body"]["section_total"] == 3 and body["content_state"] == "readable"
    assert body["body"]["outline_url"].endswith("/outline")
    assert body["answers_count"] == 0 and body["ai_review_history"] == [] and body["card"] is None


def test_meta_of_a_document_without_a_file_still_answers(client, document):
    response = client.get(f"/api/v1/document/{document['doc_id']}/meta")

    assert response.status_code == 200
    body = response.json()
    assert body["body"]["present"] is False and body["content_state"] == "file_path_missing"
    assert body["title"] == "Deploy instruction"


# ── outline ─────────────────────────────────────────────────────────────────

def test_outline_lists_the_headings_with_coordinates(client, body_document):
    body = outline(client, body_document)

    assert [(i["level"], i["title"]) for i in body["items"]] == [(1, "Plan"), (2, "Alpha"), (2, "Beta")]
    assert body["section_total"] == 3 and body["truncated"] is False and body["max_level"] == 6
    assert body["items"][0]["has_children"] is True and body["items"][1]["has_children"] is False
    assert body["items"][1]["heading_path"] == ["Plan", "Alpha"]
    assert body["document_chars"] == len(BODY) and "text" not in body


def test_outline_max_level_hides_deeper_headings(client, body_document):
    body = outline(client, body_document, max_level=1)

    assert [i["title"] for i in body["items"]] == ["Plan"] and body["section_total"] == 3


@pytest.mark.parametrize("requested,applied", [(0, 1), (99, 6)])
def test_outline_max_level_out_of_range_is_clamped(client, body_document, requested, applied):
    assert outline(client, body_document, max_level=requested)["max_level"] == applied


def test_outline_of_a_document_without_headings_is_empty(client, document, save_body):
    save_body(document, "just prose\n")

    body = outline(client, document)

    assert body["items"] == [] and body["section_total"] == 0


def test_outline_of_a_document_without_a_file_is_not_found(client, document):
    response = client.get(f"/api/v1/document/{document['doc_id']}/outline")

    assert response.status_code == 404
    assert response.json()["content_state"] == "file_path_missing"


# ── section ─────────────────────────────────────────────────────────────────

def test_section_by_name_returns_the_heading_and_its_text(client, body_document):
    response = client.get(f"/api/v1/document/{body_document['doc_id']}/section", params={"section": "Alpha"})

    assert response.status_code == 200
    body = response.json()
    assert body["resolved_by"] == "section" and body["ambiguous"] is False
    assert body["text"] == "## Alpha\n\nalpha line one\nalpha line two\n\n"
    assert body["heading"] == "## Alpha" and body["truncated"] is False and body["next_locator"] is None
    assert body["chars"] == len(body["text"])


def test_section_with_children_includes_the_sub_sections(client, body_document):
    whole = section(client, body_document, section="Plan").json()
    alone = section(client, body_document, section="Plan", include_children="false").json()

    assert "beta line" in whole["text"] and "beta line" not in alone["text"]
    assert alone["text"] == "# Plan\n\nIntro text\n\n"


def test_section_by_id_matches_the_outline_entry(client, body_document):
    alpha = outline(client, body_document)["items"][1]

    body = section(client, body_document, section_id=alpha["section_id"]).json()

    assert body["resolved_by"] == "section_id" and body["text"].startswith("## Alpha")
    assert body["locator"]["char_start"] == alpha["char_start"]


def test_section_by_lines_returns_exactly_those_lines(client, body_document):
    body = section(client, body_document, lines="5-8").json()

    assert body["resolved_by"] == "lines" and body["text"] == "## Alpha\n\nalpha line one\nalpha line two\n"
    assert body["lines"] == 4 and body["heading"] == "## Alpha"


def test_section_by_chars_widens_to_whole_lines(client, body_document):
    start = BODY.index("alpha line one") + 2

    body = section(client, body_document, chars=f"{start}-{start + 5}").json()

    assert body["resolved_by"] == "chars" and body["text"] == "alpha line one\n"


def test_section_over_the_cap_stops_at_a_whole_line_and_points_at_the_rest(client, body_document):
    body = section(client, body_document, section="Plan", max_chars=30).json()

    assert body["truncated"] is True and body["text"].endswith("\n") and len(body["text"]) <= 30
    assert body["next_locator"]["line_start"] == body["locator"]["line_end"] + 1


def test_following_next_locator_rebuilds_the_section_without_a_gap_or_an_overlap(client, body_document):
    whole = section(client, body_document, section="Plan").json()["text"]
    pieces, params = [], {"section": "Plan", "max_chars": 30}
    for _ in range(20):
        part = section(client, body_document, **params).json()
        pieces.append(part["text"])
        if not part["truncated"]:
            break
        nxt = part["next_locator"]
        params = {"chars": f"{nxt['char_start']}-{nxt['char_end']}", "max_chars": 30}

    assert len(pieces) > 1 and part["truncated"] is False and part["next_locator"] is None
    assert "".join(pieces) == whole == BODY


def test_following_next_locator_by_lines_continues_at_the_next_line(client, body_document):
    head = section(client, body_document, section="Plan", max_chars=30).json()
    nxt = head["next_locator"]

    tail = section(client, body_document, lines=f"{nxt['line_start']}-999").json()

    assert tail["text"].startswith(BODY.splitlines(keepends=True)[head["locator"]["line_end"]])
    assert head["text"] + tail["text"] == BODY


def test_section_name_is_matched_loosely(client, body_document):
    assert section(client, body_document, section="  alpha ").json()["heading"] == "## Alpha"


def test_section_with_a_repeated_name_serves_the_first_and_reports_the_rest(client, document, save_body):
    save_body(document, "# Notes\n\n## Same\n\nfirst\n\n## Same\n\nsecond\n")

    body = section(client, document, section="Same").json()

    assert body["ambiguous"] is True and len(body["candidates"]) == 2 and "first" in body["text"]


def test_section_that_does_not_exist_lists_similar_headings(client, body_document):
    response = section(client, body_document, section="Alpa")

    assert response.status_code == 404
    body = response.json()
    assert body["section_total"] == 3 and body["candidates"][0]["heading_path"] == ["Plan", "Alpha"]


def test_section_id_that_does_not_exist_is_not_found(client, body_document):
    response = section(client, body_document, section_id="s999")

    assert response.status_code == 404 and response.json()["candidates"] == []


@pytest.mark.parametrize("params", [
    {},
    {"section": "Alpha", "lines": "1-2"},
    {"lines": "abc"},
    {"lines": "5-2"},
    {"lines": "99-100"},
    {"chars": "9-3"},
    {"chars": "9999-99999"},
    {"section": "Alpha", "max_chars": 0},
])
def test_section_with_an_invalid_locator_is_refused(client, body_document, params):
    assert section(client, body_document, **params).status_code == 422


# ── checks shared by the three reads ────────────────────────────────────────

@pytest.mark.parametrize("route", ROUTES)
def test_partial_read_without_credentials_is_refused(api_client, body_document, route):
    response = api_client().get(f"/api/v1/document/{body_document['doc_id']}/{route}")

    assert response.status_code == 401


@pytest.mark.parametrize("route", ROUTES)
def test_partial_read_without_project_membership_is_refused(api_client, outsider, body_document, route):
    response = api_client(outsider).get(f"/api/v1/document/{body_document['doc_id']}/{route}")

    assert response.status_code == 403


@pytest.mark.parametrize("route", ROUTES)
def test_partial_read_with_a_malformed_id_is_hidden_as_not_found(client, route):
    response = client.get(f"/api/v1/document/not-a-document/{route}")

    assert response.status_code == 404 and response.json() == {"detail": "Resource not found"}


@pytest.mark.parametrize("route", ROUTES)
def test_partial_read_of_a_missing_document_is_not_found(client, flow, route):
    assert client.get(f"/api/v1/document/{flow['group_id']}.0099-T/{route}").status_code == 404


@pytest.mark.parametrize("route", ROUTES)
def test_partial_read_of_a_stale_revision_is_a_conflict_with_the_fingerprint(client, body_document, route):
    separator = "&" if "?" in route else "?"
    response = client.get(f"/api/v1/document/{body_document['doc_id']}/{route}{separator}revision_no=7")

    assert response.status_code == 409
    body = response.json()
    assert body["requested_revision_no"] == 7 and body["current_revision_no"] == 0
    assert len(body["content_sha256"]) == 64


@pytest.mark.parametrize("route", ROUTES)
def test_partial_read_of_the_current_revision_succeeds(client, body_document, route):
    separator = "&" if "?" in route else "?"
    response = client.get(f"/api/v1/document/{body_document['doc_id']}/{route}{separator}revision_no=0")

    assert response.status_code == 200


def test_partial_read_with_a_worker_token_of_another_flow_is_refused(api_client, body_document, admin_user):
    other = seed.flows.create_flow({"project_id": body_document["project_id"]})
    elsewhere = seed.documents.create_document(other, admin_user, type_code="N")
    token = seed.tokens.issue_worker_token(elsewhere, admin_user)["raw_token"]

    response = api_client(token=token).get(f"/api/v1/document/{body_document['doc_id']}/outline")

    assert response.status_code == 403



def test_section_name_accepts_the_english_alias_of_a_korean_heading(client, document, save_body):
    save_body(document, "# Report\n\n## 변경 파일\n\n- server/app.py\n")

    body = section(client, document, section="Changed Files").json()

    assert body["heading"] == "## 변경 파일" and body["resolved_by"] == "section"
    assert body["text"] == "## 변경 파일\n\n- server/app.py\n"


def test_stale_revision_is_a_conflict_even_when_the_section_is_missing_too(client, body_document):
    response = section(client, body_document, section_id="s99", revision_no=7)

    assert response.status_code == 409
    body = response.json()
    assert body["requested_revision_no"] == 7 and body["current_revision_no"] == 0 and len(body["content_sha256"]) == 64
