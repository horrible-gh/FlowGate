"""Agent program downloads: six fixed targets, only files that exist, signed-in users only."""
import pytest

from flowgate.ai.agents.programs import PROGRAMS


@pytest.fixture
def programs_root(tmp_path, monkeypatch):
    monkeypatch.setenv("FLOWGATE_STORAGE_DIR", str(tmp_path))
    for target, content in (("linux-amd64", b"linux-build"), ("windows-amd64", b"win")):
        folder = tmp_path / "agent-programs" / target
        folder.mkdir(parents=True)
        (folder / PROGRAMS[target]).write_bytes(content)
    return tmp_path


def test_list_holds_only_the_targets_with_a_file(worker_client, programs_root):
    response = worker_client.get("/api/v1/me/agent-programs")

    assert response.status_code == 200
    assert response.json() == {"programs": [
        {"target": "windows-amd64", "filename": "flowgate-agent.exe", "size": 3},
        {"target": "linux-amd64", "filename": "flowgate-agent", "size": 11},
    ]}


def test_download_answers_the_file_as_an_attachment(worker_client, programs_root):
    response = worker_client.get("/api/v1/me/agent-programs/linux-amd64")

    assert response.status_code == 200
    assert response.content == b"linux-build"
    assert response.headers["Content-Disposition"] == 'attachment; filename="flowgate-agent"'


@pytest.mark.parametrize("target", ["linux-arm64", "linux-386", "..", "%2E%2E%2Fsecret"])
def test_a_missing_file_or_an_unlisted_name_is_not_found(worker_client, programs_root, target):
    assert worker_client.get(f"/api/v1/me/agent-programs/{target}").status_code == 404


@pytest.mark.parametrize("path", ["/api/v1/me/agent-programs", "/api/v1/me/agent-programs/linux-amd64"])
def test_an_anonymous_request_is_refused(anonymous_client, programs_root, path):
    assert anonymous_client.get(path).status_code == 401
