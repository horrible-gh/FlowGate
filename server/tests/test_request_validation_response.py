"""HTTP regression coverage for the server's request validation handler."""

import pytest
from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient
from pydantic import BaseModel, field_validator

from flowgate.account.identity.users import system_users_routes as system_users
from routers.main import CONTEXT, app as server_app

API = f"{CONTEXT}/api/v1"


class ValidatedBody(BaseModel):
    label: str

    @field_validator("label")
    @classmethod
    def check_label(cls, value: str) -> str:
        if value == "reserved":
            raise ValueError("label is reserved")
        return value


@pytest.fixture
def client(monkeypatch):
    app = FastAPI()
    app.add_exception_handler(
        RequestValidationError, server_app.exception_handlers[RequestValidationError]
    )
    app.include_router(system_users.router, prefix=API)

    user_path = f"{API}/system/users"
    create_route = next(
        route for route in app.routes
        if route.path == user_path and "POST" in route.methods
    )
    app.dependency_overrides[create_route.dependant.dependencies[0].call] = (
        lambda: {"user_id": "test-admin"}
    )

    def create_user(actor, name, email, start, is_admin, workspace_id):
        return {"name": name, "email": email}

    monkeypatch.setattr(system_users.svc, "create_user", create_user)

    def validate(body: ValidatedBody):
        return body

    for path in ("/validation-test", "/agent/validation-test", "/system/agents/validation-test"):
        app.post(f"{API}{path}")(validate)

    with TestClient(app, raise_server_exceptions=False) as test_client:
        yield test_client


def test_system_user_extra_username_is_422(client):
    response = client.post(
        f"{API}/system/users",
        json={"name": "Example User", "email": "example@example.test", "username": "extra"},
    )

    assert response.status_code == 422, response.text
    error, = response.json()["detail"]
    assert error["loc"] == ["body", "username"]
    assert error["type"] == "extra_forbidden"
    assert error["msg"]
    assert "ctx" not in error


def test_system_user_missing_name_is_422(client):
    response = client.post(f"{API}/system/users", json={"email": "example@example.test"})

    assert response.status_code == 422, response.text
    error, = response.json()["detail"]
    assert error["loc"] == ["body", "name"]
    assert error["type"] == "missing"


def test_valid_system_user_is_201(client):
    payload = {"name": "Example User", "email": "example@example.test"}

    response = client.post(f"{API}/system/users", json=payload)

    assert response.status_code == 201, response.text
    assert response.json() == payload


def test_validator_value_error_is_serialized_in_422(client):
    response = client.post(f"{API}/validation-test", json={"label": "reserved"})

    assert response.status_code == 422, response.text
    error, = response.json()["detail"]
    assert error["loc"] == ["body", "label"]
    assert error["type"] == "value_error"
    assert error["ctx"]["error"] == "label is reserved"


@pytest.mark.parametrize("path", ["/agent/validation-test", "/system/agents/validation-test"])
def test_agent_validation_envelope_is_preserved(client, path):
    response = client.post(f"{API}{path}", json={"label": "reserved"})

    assert response.status_code == 422, response.text
    assert response.json() == {
        "ok": False,
        "error": {
            "code": "validation_failed",
            "message": "Invalid Agent field",
            "details": {"field": "label", "reason": "value_error"},
        },
    }
