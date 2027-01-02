"""A root R <-> B conversion titles the new document for its type, in the row and in the body's front matter."""
import pytest

from flowgate.infra.storage import paths
from flowgate.workspace.document.core.roots import front_matter_identity as identity
from testkit import seed
from testkit.seed import flow_card, flow_workflow

NAMES = {"ko": {"R": "요구사항", "B": "버그"}, "ja": {"R": "要件", "B": "バグレポート"},
         "en": {"R": "Requirement", "B": "Bug"}}
DIRECTIONS = [("R", "B"), ("B", "R")]


def convert(client, doc_id, new_type):
    response = client.patch(f"/api/v1/documents/{doc_id}/root-type", json={"new_type": new_type})
    assert response.status_code == 200, response.text
    return response.json()["conversion"]["mode"], response.json()["data"]


def body_path(doc):
    path, _state = paths.locate_storage_path(doc["file_path"], doc["project_id"], doc.get("branch") or "main")
    return path


def add_child(flow, user, root):
    """A document pointing at the root: its conversion then keeps the root (succession)."""
    seed.documents.create_document(flow, user, type_code="N", seq=90, triggered_by=root["doc_id"])


@pytest.mark.parametrize("locale", NAMES)
@pytest.mark.parametrize("old_type, new_type", DIRECTIONS, ids=["to-bug", "to-requirement"])
def test_number_swap_titles_the_new_document_and_removes_the_old_one(
        client, flow, admin_user, storage_root, locale, old_type, new_type):
    title = NAMES[locale][new_type]
    old = flow_card.standalone_document(flow, admin_user, title=NAMES[locale][old_type], type_code=old_type)
    old_file = body_path(old)

    mode, new = convert(client, old["doc_id"], new_type)

    assert (mode, new["title"]) == ("number_swap", title)
    assert flow_card.document(new["doc_id"])["title"] == title
    assert f"\ntitle: {title}\n" in flow_card.body_text(new["doc_id"])
    assert flow_card.document(old["doc_id"]) is None
    assert not old_file.exists() and body_path(new).is_file()


@pytest.mark.parametrize("locale", NAMES)
@pytest.mark.parametrize("old_type, new_type", DIRECTIONS, ids=["to-bug", "to-requirement"])
def test_succession_titles_the_new_document_and_keeps_the_original(
        client, flow, admin_user, storage_root, locale, old_type, new_type):
    title = NAMES[locale][new_type]
    old = flow_card.standalone_document(flow, admin_user, title=NAMES[locale][old_type], type_code=old_type)
    add_child(flow, admin_user, old)
    old_file = body_path(old)
    old_bytes = old_file.read_bytes()

    mode, new = convert(client, old["doc_id"], new_type)

    assert (mode, new["title"]) == ("succession", title)
    assert flow_card.document(new["doc_id"])["title"] == title
    assert f"\ntitle: {title}\n" in flow_card.body_text(new["doc_id"])
    assert flow_card.document(old["doc_id"])["title"] == NAMES[locale][old_type]
    assert old_file.read_bytes() == old_bytes


@pytest.mark.parametrize("child", [False, True], ids=["number-swap", "succession"])
@pytest.mark.parametrize("title, expected", [("Login · Requirement", "Login · Bug"), ("Fix login", "Fix login")],
                         ids=["suffix", "own-title"])
def test_only_the_default_part_of_a_title_changes(client, flow, admin_user, storage_root, child, title, expected):
    old = flow_card.standalone_document(flow, admin_user, title=title, type_code="R")
    if child:
        add_child(flow, admin_user, old)

    _mode, new = convert(client, old["doc_id"], "B")

    assert new["title"] == expected
    assert f"\ntitle: {expected}\n" in flow_card.body_text(new["doc_id"])


@pytest.mark.parametrize("child", [False, True], ids=["number-swap", "succession"])
@pytest.mark.parametrize("title, expected", [
    ('"Login · Requirement', '"Login · Bug'),
    ("| · Requirement", "| · Bug"),
], ids=["unclosed-quote", "block-mark"])
def test_a_title_line_that_must_stay_is_left_when_it_equals_the_old_title(
        client, flow, admin_user, storage_root, child, title, expected):
    old = flow_card.standalone_document(flow, admin_user, title=title, type_code="R")
    if child:
        add_child(flow, admin_user, old)

    _mode, new = convert(client, old["doc_id"], "B")

    assert new["title"] == expected
    assert f"\ntitle: {title}\n" in flow_card.body_text(new["doc_id"])


@pytest.mark.parametrize("header, expected", [
    ("", ""),
    ("---\ntype: R\n---\n", "---\ntype: B\n---\n"),
    ("---\ntitle: Something else\n---\n", "---\ntitle: Bug\n---\n"),
    ("---\ntitle: 'Requirement'\n---\n", "---\ntitle: 'Bug'\n---\n"),
    ('---\ntitle: "Other"  # memo\n---\n', '---\ntitle: "Bug"  # memo\n---\n'),
    ("---\ntitle: Requirement\ntitle: Requirement\n---\n", "---\ntitle: Requirement\ntitle: Requirement\n---\n"),
    ('---\ntitle: "Requirement\n---\n', '---\ntitle: "Requirement\n---\n'),
], ids=["no-front-matter", "no-title", "different", "single-quoted", "double-quoted", "duplicated", "unclosed"])
def test_front_matter_title_never_stops_a_conversion(client, flow, admin_user, storage_root, header, expected):
    old = flow_workflow.filed_document(flow, admin_user, type_code="R", title="Requirement",
                                       body=header + "The body.\n")

    _mode, new = convert(client, old["doc_id"], "B")

    assert new["title"] == "Bug"
    assert flow_card.body_text(new["doc_id"]) == expected + "The body.\n"


@pytest.mark.parametrize("before, old_title, new_title, after", [
    (b"\xef\xbb\xbf---\r\ntitle: Requirement \r\nx: 1\r\n---\r\ntitle: Requirement\r\n", "Requirement", "Bug",
     b"\xef\xbb\xbf---\r\ntitle: Bug \r\nx: 1\r\n---\r\ntitle: Requirement\r\n"),
    (b"---\ntitle: [x] #1 \xc2\xb7 Requirement\n---\n", "[x] #1 \u00b7 Requirement", "[x] #1 \u00b7 Bug",
     b"---\ntitle: [x] #1 \xc2\xb7 Bug\n---\n"),
    (b"---\ntitle: Other # memo\n---\n", "Requirement", "Bug", b"---\ntitle: Bug # memo\n---\n"),
    (b"---\ntitle:\n---\n", "Requirement", "Bug", b"---\ntitle: Bug\n---\n"),
    (b"---\ntitle: 'a'\n---\n", "a", "it's", b"---\ntitle: 'it''s'\n---\n"),
    (b'---\ntitle: "a"\n---\n', "a", 'say "b"', b'---\ntitle: "say \\"b\\""\n---\n'),
    (b"---\ntitle: Requirement\n  continued\n---\n", "Requirement", "Bug", None),
    (b"---\ntitle: |\n  Requirement\n---\n", "Requirement", "Bug", None),
    (b"---\ntitle: Requirement\n", "Requirement", "Bug", None),
    (b"# title: Requirement\n", "Requirement", "Bug", None),
    # The line is exactly the old title, and still one of the shapes that stay.
    (b'---\ntitle: "Login \xc2\xb7 Requirement\n---\n', '"Login \u00b7 Requirement', '"Login \u00b7 Bug', None),
    (b"---\ntitle: 'Login \xc2\xb7 Requirement\n---\n", "'Login \u00b7 Requirement", "'Login \u00b7 Bug", None),
    (b"---\ntitle: | \xc2\xb7 Requirement\n---\n", "| \u00b7 Requirement", "| \u00b7 Bug", None),
    (b"---\ntitle: > \xc2\xb7 Requirement\n---\n", "> \u00b7 Requirement", "> \u00b7 Bug", None),
    (b'---\ntitle: "Login" \xc2\xb7 Requirement\n---\n', '"Login" \u00b7 Requirement', '"Login" \u00b7 Bug',
     b'---\ntitle: "Login" \xc2\xb7 Bug\n---\n'),
], ids=["bom-crlf", "server-unquoted", "comment", "empty", "single-escape", "double-escape", "two-lines",
        "block", "no-end", "no-front-matter", "unclosed-double-old-title", "unclosed-single-old-title",
        "literal-old-title", "folded-old-title", "closed-quote-old-title"])
def test_rewrite_title_changes_only_the_value(before, old_title, new_title, after):
    assert identity.rewrite_title(before, old_title, new_title) == (before if after is None else after)
