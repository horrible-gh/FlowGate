"""Credential, permission and missing-doc_id checks of the RPC-style aliases (the one place that holds the doc_id contract)."""
import pytest

ALIASES = [
    ("PATCH", "/api/v1/documents/update", {"json": {"title": "x"}}),
    ("DELETE", "/api/v1/documents/delete", {"json": {}}),
    ("POST", "/api/v1/documents/transitions", {"json": {"to_state": "open"}}),
    ("PATCH", "/api/v1/documents/content", {"json": {"content": "text\n"}}),
    ("GET", "/api/v1/documents/content", {"params": {}}),
    ("GET", "/api/v1/documents/detail", {"params": {}}),
]


def call(client, document, method, path, kwargs):
    key = "json" if "json" in kwargs else "params"
    return client.request(method, path, **{key: {**kwargs[key], "doc_id": document["doc_id"]}})


@pytest.mark.parametrize("method,path,kwargs", ALIASES)
def test_rpc_alias_without_credentials_is_refused(api_client, document, method, path, kwargs):
    assert call(api_client(), document, method, path, kwargs).status_code == 401


@pytest.mark.parametrize("method,path,kwargs", ALIASES)
def test_rpc_alias_without_project_membership_is_refused(api_client, outsider, document, method, path, kwargs):
    assert call(api_client(outsider), document, method, path, kwargs).status_code == 403


@pytest.mark.parametrize("method,path,kwargs", ALIASES)
def test_rpc_alias_without_doc_id_is_refused(client, method, path, kwargs):
    key = "json" if "json" in kwargs else "params"

    assert client.request(method, path, **{key: kwargs[key]}).status_code == 422

