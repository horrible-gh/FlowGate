"""Reading existing TV/TVR documents whose originals sit outside the storage root."""
import pytest

from testkit import seed

BODY = "---\ntype: {type_code}\n---\n\n# Existing report\n"
FOLDERS = pytest.mark.parametrize("folder", [0, 1], ids=["current", "archive"])
TYPES = pytest.mark.parametrize("type_code", ["TV", "TVR"])


@pytest.fixture
def existing(flow, admin_user, storage_root, report_originals):
    """Create a TV/TVR row that names its original by the absolute path in the given folder."""

    def create(type_code, folder):
        original = report_originals[folder] / f"{flow['group_id']}.0001-{type_code}.md"
        original.write_text(BODY.format(type_code=type_code), encoding="utf-8")
        assert not original.is_relative_to(storage_root)
        return seed.documents.create_document(flow, admin_user, type_code=type_code, seq=1, file_path=str(original))

    return create


@FOLDERS
@TYPES
def test_console_content_route_returns_the_original(client, existing, type_code, folder):
    doc = existing(type_code, folder)

    response = client.get(f"/api/v1/documents/{doc['doc_id']}/content")

    assert response.status_code == 200, response.text
    assert response.json() == {"content": BODY.format(type_code=type_code)}


@FOLDERS
@TYPES
def test_worker_document_route_returns_the_original(client, existing, type_code, folder):
    doc = existing(type_code, folder)

    body = client.get(f"/api/v1/document/{doc['doc_id']}").json()

    assert body["type"] == type_code and body["content_state"] == "readable"
    assert body["content"] == BODY.format(type_code=type_code)


def test_deleted_original_is_reported_as_a_missing_file(client, existing, report_originals):
    doc = existing("TV", 0)
    next(report_originals[0].iterdir()).unlink()

    response = client.get(f"/api/v1/documents/{doc['doc_id']}/content")

    assert response.status_code == 404 and response.json()["reason"] == "file_not_found"
