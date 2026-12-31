"""Agent program downloads: the six bundled targets, byte for byte the recorded builds, signed-in users only."""
import hashlib

import pytest

from flowgate.ai.agents.programs import PROGRAMS

TARGETS = ["windows-amd64", "windows-arm64", "darwin-arm64", "darwin-amd64", "linux-amd64", "linux-arm64"]


def test_list_holds_the_six_bundled_targets(worker_client):
    response = worker_client.get("/api/v1/me/agent-programs")

    assert response.status_code == 200
    programs = response.json()["programs"]
    assert [program["target"] for program in programs] == TARGETS
    assert all(set(program) == {"target", "filename", "size"} for program in programs)


@pytest.mark.parametrize("target", TARGETS)
def test_download_answers_the_recorded_build_as_an_attachment(worker_client, target):
    response = worker_client.get(f"/api/v1/me/agent-programs/{target}")

    entry = PROGRAMS[target]
    assert response.status_code == 200
    assert len(response.content) == entry["size"]
    assert hashlib.sha256(response.content).hexdigest() == entry["sha256"]
    filename = "flowgate-agent.exe" if target.startswith("windows") else "flowgate-agent"
    assert response.headers["Content-Disposition"] == f'attachment; filename="{filename}"'


@pytest.mark.parametrize("target", ["linux-386", "manifest.json", "..", "%2E%2E%2Fsecret"])
def test_an_unlisted_name_is_not_found(worker_client, target):
    assert worker_client.get(f"/api/v1/me/agent-programs/{target}").status_code == 404


@pytest.mark.parametrize("path", ["/api/v1/me/agent-programs", "/api/v1/me/agent-programs/linux-amd64"])
def test_an_anonymous_request_is_refused(anonymous_client, path):
    assert anonymous_client.get(path).status_code == 401
