"""Flow attachment window of a person: list, upload, download, delete, zip and pending AI requests."""
import hashlib
import io
from zipfile import ZipFile

import pytest

from flowgate.workspace.document.attachments import registry
from testkit import seed
from testkit.fakes import infra_db

ONE, TWO = b"one", b"two"
KEY = "unknown-key"
ROUTES = [
    ("GET", "/attachments", {}),
    ("POST", "/attachments", {"files": {"file": ("a.txt", b"x")}}),
    ("GET", f"/attachments/{KEY}", {}),
    ("DELETE", f"/attachments/{KEY}", {"params": {"expected_sha256": "0" * 64}}),
    ("POST", "/attachments-zip", {"json": {"keys": [KEY]}}),
    ("GET", "/attachment-requests", {}),
]


def base(flow):
    return f"/api/v1/flows/{flow['group_id']}"


def put(client, flow, name="sample.txt", data=ONE, **form):
    return client.post(f"/api/v1/flows/{flow['group_id']}/attachments", files={"file": (name, data)}, data=form)


def stored(client, flow, name="sample.txt", data=ONE, **form):
    response = put(client, flow, name, data, **form)
    assert response.status_code == 201, response.json()
    return response.json()


def listed(client, flow):
    response = client.get(f"/api/v1/flows/{flow['group_id']}/attachments")
    assert response.status_code == 200, response.json()
    return response.json()["attachments"]


def digest(data):
    return hashlib.sha256(data).hexdigest()


@pytest.fixture
def window(flow, document):
    """A Flow that owns one document, which is where the window stores its files."""
    return flow


# ── GET /flows/{flow_id}/attachments and POST (upload) ──────────────────────

def test_uploaded_file_is_listed_with_its_key_source_and_origin(client, window, document):
    saved = stored(client, window)

    assert saved["filename"] == "sample.txt" and saved["link"] == "fg-attachment:" + saved["key"]
    body = client.get(f"/api/v1/flows/{window['group_id']}/attachments").json()
    assert body["flow_id"] == window["group_id"] and body["project_id"] == window["project_id"]
    [item] = body["attachments"]
    assert item["key"] == saved["key"] and item["display_name"] == "sample.txt"
    assert item["origin"] == "upload" and item["source_type"] == "T" and item["source_title"] == document["title"]
    assert item["content_sha256"] == digest(ONE)


def test_list_of_a_flow_without_files_is_empty(client, window):
    assert listed(client, window) == []


def test_flow_without_a_document_has_no_window_to_list_or_fill(client, flow):
    listing = client.get(f"/api/v1/flows/{flow['group_id']}/attachments")
    upload = put(client, flow)

    assert listing.status_code == upload.status_code == 409
    assert listing.json()["error"]["code"] == upload.json()["error"]["code"] == "FLOW_DOCUMENT_MISSING"


def test_taken_name_asks_before_it_is_kept_beside_the_first_file(client, window):
    first = stored(client, window)

    asked = put(client, window, data=TWO)
    both = stored(client, window, data=TWO, conflict="keep_both")

    assert asked.status_code == 409 and asked.json()["error"]["code"] == "ATTACHMENT_NAME_CONFLICT"
    assert asked.json()["error"]["details"]["key"] == first["key"]
    assert both["filename"] == "sample (2).txt"
    assert sorted(item["display_name"] for item in listed(client, window)) == ["sample (2).txt", "sample.txt"]


def test_file_replaced_by_an_identical_one_in_the_same_second_counts_as_replaced(store, client, window, document):
    stored(client, window)
    row = registry.registry_get(document["doc_id"], "sample.txt")
    same = {name: row[name] for name in ("doc_id", "filename", "original_filename", "size", "content_type",
                                         "content_sha256", "uploaded_by", "uploaded_at")}

    with infra_db.mysql_rules(store):
        replaced = [registry.registry_replace(**same, expected_sha256=digest(ONE)) for _repeat in range(2)]
        changed_meanwhile = registry.registry_replace(**same, expected_sha256=digest(TWO))

    assert (replaced, changed_meanwhile) == ([1, 1], 0)


def test_documents_of_the_flow_with_the_same_file_name_appear_together_under_distinct_keys(
        client, window, document, attach, admin_user):
    other = seed.documents.create_document(window, admin_user, type_code="N")
    attach(document, name="same.txt", data=ONE)
    attach(other, name="same.txt", data=TWO)

    items = listed(client, window)

    assert [item["display_name"] for item in items] == ["same.txt", "same (2).txt"]
    assert len({item["key"] for item in items}) == 2
    assert {item["doc_id"] for item in items} == {document["doc_id"], other["doc_id"]}
    downloads = [client.get(f"/api/v1/flows/{window['group_id']}/attachments/{item['key']}").content for item in items]
    assert downloads == [ONE, TWO]


def test_overwrite_with_the_current_hash_replaces_the_bytes(client, window):
    first = stored(client, window)

    replaced = put(client, window, data=TWO, conflict="overwrite", key=first["key"], expected_sha256=digest(ONE))

    assert replaced.status_code == 201 and replaced.json()["key"] == first["key"]
    assert client.get(f"/api/v1/flows/{window['group_id']}/attachments/{first['key']}").content == TWO
    assert listed(client, window)[0]["content_sha256"] == digest(TWO)


@pytest.mark.parametrize("expected", [digest(b"other"), ""])
def test_overwrite_with_a_stale_or_missing_hash_is_refused_and_keeps_the_bytes(client, window, expected):
    first = stored(client, window)

    refused = put(client, window, data=TWO, conflict="overwrite", key=first["key"], expected_sha256=expected)

    assert refused.status_code == 409 and refused.json()["error"]["code"] == "ATTACHMENT_CHANGED"
    assert client.get(f"/api/v1/flows/{window['group_id']}/attachments/{first['key']}").content == ONE


def test_upload_with_an_unknown_conflict_choice_is_refused(client, window):
    refused = put(client, window, conflict="replace")

    assert refused.status_code == 422 and refused.json()["error"]["code"] == "INVALID_REQUEST"
    assert listed(client, window) == []


def test_upload_without_a_file_part_is_refused(client, window):
    assert client.post(f"/api/v1/flows/{window['group_id']}/attachments", data={"conflict": "ask"}).status_code == 422


def test_upload_of_a_reserved_name_is_refused(client, window):
    refused = put(client, window, name="__wp_pre_instruction__plan.txt")

    assert refused.status_code == 400 and refused.json()["error"]["code"] == "INVALID_FILENAME"
    assert listed(client, window) == []


def test_upload_over_the_size_limit_is_refused_and_stores_nothing(client, window):
    from flowgate.account.settings.repository import system_settings

    system_settings.set_value("attach_upload_max_mb", "1", "integer")

    refused = put(client, window, name="big.bin", data=b"x" * (1048576 + 1))

    assert refused.status_code == 413 and refused.json()["error"]["code"] == "ATTACHMENT_TOO_LARGE"
    assert refused.json()["error"]["details"]["limit_bytes"] == 1048576
    assert listed(client, window) == []


def test_upload_under_a_raised_size_limit_passes(client, window):
    from flowgate.account.settings.repository import system_settings

    system_settings.set_value("attach_upload_max_mb", "2", "integer")

    stored(client, window, name="big.bin", data=b"x" * (1048576 + 1))


def test_limit_saved_through_settings_5mb_refuses_over_and_50mb_takes_21mb(client, window):
    def save(value):
        response = client.patch("/api/v1/system/settings", json={"updates": {"attach_upload_max_mb": value}})
        assert response.status_code == 200 and response.json()["updated"][0]["setting_value"] == value

    save("5")
    refused = put(client, window, name="over.bin", data=b"x" * (5 * 1048576 + 1))
    save("50")
    accepted = put(client, window, name="big.bin", data=b"x" * (21 * 1048576))

    assert refused.status_code == 413 and refused.json()["error"]["code"] == "ATTACHMENT_TOO_LARGE"
    assert refused.json()["error"]["details"]["limit_bytes"] == 5 * 1048576
    assert accepted.status_code == 201, accepted.json()
    assert [item["display_name"] for item in listed(client, window)] == ["big.bin"]


def test_upload_while_an_ai_run_owns_the_flow_is_accepted(client, window, ai_running):

    ai_running()
    stored(client, window)

    assert [item["display_name"] for item in listed(client, window)] == ["sample.txt"]


def test_changes_in_an_archived_flow_are_refused_but_the_window_stays_readable(client, window, admin_user):
    from flowgate.workspace.project.repository import groups

    saved = stored(client, window)
    assert groups.set_archive(window["group_id"], True, admin_user["user_id"])

    upload = put(client, window, name="late.txt")
    removal = client.delete(f"/api/v1/flows/{window['group_id']}/attachments/{saved['key']}", params={"expected_sha256": digest(ONE)})

    assert upload.status_code == removal.status_code == 409
    assert upload.json()["error"]["code"] == "attachment_target_not_mutable"
    assert upload.json()["error"]["details"]["reason"] == "flow_archived"
    assert [item["display_name"] for item in listed(client, window)] == ["sample.txt"]


# ── GET /flows/{flow_id}/attachments/{key} ──────────────────────────────────

def test_download_returns_the_bytes_under_the_display_name(client, window):
    saved = stored(client, window, name="notes.txt", data=ONE)

    response = client.get(f"/api/v1/flows/{window['group_id']}/attachments/{saved['key']}")

    assert response.status_code == 200 and response.content == ONE
    assert "notes.txt" in response.headers["content-disposition"]
    assert response.headers["x-content-type-options"] == "nosniff"


# ── DELETE /flows/{flow_id}/attachments/{key} ───────────────────────────────

def test_delete_removes_the_file_from_the_window(client, window):
    saved = stored(client, window)

    response = client.delete(f"/api/v1/flows/{window['group_id']}/attachments/{saved['key']}", params={"expected_sha256": digest(ONE)})

    assert response.status_code == 200
    assert response.json() == {"flow_id": window["group_id"], "key": saved["key"], "deleted": True}
    assert listed(client, window) == []
    assert client.get(f"/api/v1/flows/{window['group_id']}/attachments/{saved['key']}").status_code == 404


def test_delete_without_the_expected_hash_is_refused(client, window):
    saved = stored(client, window)

    assert client.delete(f"/api/v1/flows/{window['group_id']}/attachments/{saved['key']}").status_code == 422
    assert len(listed(client, window)) == 1


def test_delete_with_a_stale_hash_is_refused_and_keeps_the_file(client, window):
    saved = stored(client, window)

    response = client.delete(f"/api/v1/flows/{window['group_id']}/attachments/{saved['key']}", params={"expected_sha256": digest(TWO)})

    assert response.status_code == 409 and response.json()["error"]["code"] == "ATTACHMENT_CHANGED"
    assert client.get(f"/api/v1/flows/{window['group_id']}/attachments/{saved['key']}").content == ONE


@pytest.mark.parametrize("method,params", [("GET", {}), ("DELETE", {"expected_sha256": "0" * 64})])
def test_unknown_key_is_not_found(client, window, method, params):
    response = client.request(method, f"/api/v1/flows/{window['group_id']}/attachments/{KEY}", params=params)

    assert response.status_code == 404 and response.json()["error"]["code"] == "ATTACHMENT_NOT_FOUND"


# ── POST /flows/{flow_id}/attachments-zip ───────────────────────────────────

def test_zip_holds_the_chosen_files_under_their_display_names(client, window):
    first = stored(client, window)
    second = stored(client, window, data=TWO, conflict="keep_both")

    response = client.post(f"/api/v1/flows/{window['group_id']}/attachments-zip", json={"keys": [first["key"], second["key"]]})

    assert response.status_code == 200 and response.headers["content-type"] == "application/zip"
    with ZipFile(io.BytesIO(response.content)) as archive:
        assert archive.read("sample.txt") == ONE and archive.read("sample (2).txt") == TWO


def test_zip_without_keys_is_refused(client, window):
    assert client.post(f"/api/v1/flows/{window['group_id']}/attachments-zip", json={}).status_code == 422


def test_zip_with_an_unknown_key_is_not_found(client, window):
    response = client.post(f"/api/v1/flows/{window['group_id']}/attachments-zip", json={"keys": [KEY]})

    assert response.status_code == 404 and response.json()["error"]["code"] == "ATTACHMENT_NOT_FOUND"


def test_zip_of_more_files_than_a_document_may_hold_is_refused(client, window):
    from flowgate.workspace.document.attachments.constants import ATTACH_MAX_COUNT_PER_DOC

    response = client.post(f"/api/v1/flows/{window['group_id']}/attachments-zip", json={"keys": [str(n) for n in range(ATTACH_MAX_COUNT_PER_DOC + 1)]})

    assert response.status_code == 422 and response.json()["error"]["code"] == "INVALID_REQUEST"


# ── GET /flows/{flow_id}/attachment-requests ────────────────────────────────

def test_pending_requests_of_a_flow_without_any_are_empty(client, window):
    response = client.get(f"/api/v1/flows/{window['group_id']}/attachment-requests")

    assert response.status_code == 200 and response.json() == {"requests": []}


# ── refusals every window route shares ──────────────────────────────────────

@pytest.mark.parametrize("method,suffix,kwargs", ROUTES)
def test_window_route_without_credentials_is_refused(api_client, window, method, suffix, kwargs):
    assert api_client().request(method, base(window) + suffix, **kwargs).status_code == 401


@pytest.mark.parametrize("method,suffix,kwargs", ROUTES)
def test_window_route_without_project_membership_is_refused(api_client, outsider, window, method, suffix, kwargs):
    response = api_client(outsider).request(method, base(window) + suffix, **kwargs)

    assert response.status_code == 403 and set(response.json()) == {"detail"}


@pytest.mark.parametrize("method,suffix,kwargs", ROUTES)
def test_window_route_of_an_unknown_flow_is_not_found(client, flow, method, suffix, kwargs):
    response = client.request(method, f"/api/v1/flows/{flow['project_id']}.none.9999{suffix}", **kwargs)

    assert response.status_code == 404 and response.json() == {"detail": "Resource not found"}
