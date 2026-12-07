"""Every server package has a test folder and every HTTP route has a test that requests and verifies it.

Known gaps are listed per package in ``allowlist/<package>.txt``. A gap that is not listed fails,
and so does a listed gap that no longer exists. Against the earlier version of a list (git) no
entry may be new: the lists only shrink.
"""
import os
from pathlib import Path

import pytest

from config import settings
from testkit import git, rules

TESTS = Path(__file__).resolve().parents[1]
SERVER = TESTS.parent
ALLOWLIST = Path(__file__).resolve().parent / "allowlist"
PACKAGES = rules.server_packages(SERVER)
# CI compares with the merge base; a working tree with uncommitted edits compares with HEAD.
BASE_REF = os.environ.get("FLOWGATE_ALLOWLIST_BASE") or None


@pytest.fixture(scope="module")
def gaps(app):
    routes = rules.app_routes(app, settings.CONTEXT)
    return rules.coverage_gaps(TESTS, SERVER, routes, settings.CONTEXT, rules.structure_roots(SERVER))


@pytest.mark.parametrize("package", PACKAGES)
def test_package_gaps_are_exactly_its_allowlist(gaps, package):
    name = rules.package_file_name(package)
    previous = rules.previous_allowlist_text(ALLOWLIST / f"{name}.txt", BASE_REF)

    lines = rules.package_allowlist_problems(ALLOWLIST, package, gaps[package], previous)

    if lines:
        pytest.fail(f"== {name}\n" + "\n".join(lines)
                    + f"\n(+ add to / - remove from tests/architecture/allowlist/{name}.txt)", pytrace=False)


def test_every_allowlist_file_belongs_to_a_server_package():
    assert rules.stray_allowlist_files(ALLOWLIST, PACKAGES) == []


def test_every_route_of_the_app_belongs_to_a_server_package(app):
    owners = {getattr(route.endpoint, "__module__", "") for route in app.routes
              if getattr(route, "methods", None) and getattr(route, "endpoint", None) is not None}

    outside = sorted(module for module in owners
                     if module.split(".")[0] in ("flowgate", "routers")
                     and rules.package_of_module(module) not in PACKAGES)

    assert outside == []


def test_package_of_a_handler_module():
    assert rules.package_of_module("flowgate.flow.graph.api.routes") == "flow/graph"
    assert rules.package_of_module("flowgate.shared.slug") == "shared"
    assert rules.package_of_module("flowgate.app.health") == "boot"
    assert rules.package_of_module("routers.main") == "boot"
    assert rules.package_of_module("fastapi.openapi.docs") is None
    assert rules.package_file_name("flow/graph") == "flow_graph"


def write_test(root: Path, name: str, body: str) -> None:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")


def test_route_is_covered_by_a_request_whose_response_is_asserted(tmp_path):
    write_test(tmp_path, "flow/graph/test_draft.py", (
        "def test_a(client, api_client, flow):\n"
        "    listed = client.get('/api/v1/flows')\n"
        "    assert listed.status_code == 200\n"
        "    assert client.post(f\"/api/v1/flows/{flow['group_name']}/draft?dry=1\", json={}).status_code == 200\n"
        "    body = api_client().request('DELETE', '/api/v1/flows/abc').json()\n"
        "    assert body['error'] == 'unauthorized'\n"
        "    assert_status(client.put('/api/v1/flows/abc', json={}), 422)\n"))

    calls = rules.contract_calls(tmp_path)

    assert rules.route_is_called("GET /api/v1/flows", calls)
    assert rules.route_is_called("POST /api/v1/flows/{group_name}/draft", calls)
    assert rules.route_is_called("DELETE /api/v1/flows/{group_name}", calls)
    assert rules.route_is_called("PUT /api/v1/flows/{group_name}", calls)
    assert not rules.route_is_called("GET /api/v1/flows/{group_name}", calls)
    assert not rules.route_is_called("POST /api/v1/flows/{group_name}", calls)


UNVERIFIED = {
    "lookup on an object that is not a client": (
        "def test_a(client):\n    data = {}\n    assert data.get('/auth/me') is None\n"),
    "response thrown away": (
        "def test_a(client):\n    client.get('/auth/me')\n    assert True\n"),
    "response bound to a name no assertion reads": (
        "def test_a(client):\n    response = client.get('/auth/me')\n    assert client is not None\n"),
    "request outside a test function": (
        "def helper(client):\n    response = client.get('/auth/me')\n    assert response.status_code == 200\n"),
    "response only returned": (
        "def test_a(client):\n    return client.get('/auth/me')\n"),
}


@pytest.mark.parametrize("case", sorted(UNVERIFIED))
def test_request_without_a_verified_response_does_not_cover_a_route(tmp_path, case):
    write_test(tmp_path, "account/identity/test_me.py", UNVERIFIED[case])

    assert rules.contract_calls(tmp_path) == set()


def test_calls_written_with_the_context_prefix_match_too(tmp_path):
    write_test(tmp_path, "boot/test_health.py",
               "def test_a(client):\n    assert client.get('/flowgate/health').status_code == 200\n")

    assert rules.route_is_called("GET /health", rules.contract_calls(tmp_path), "/flowgate")


def test_package_without_test_files_and_unverified_route_are_gaps(tmp_path):
    server = tmp_path / "server"
    (server / "flowgate" / "flow" / "graph").mkdir(parents=True)
    (server / "flowgate" / "shared").mkdir()
    tests = server / "tests"
    write_test(tests, "shared/test_slug.py", (
        "def test_a(client):\n"
        "    assert client.get('/api/v1/slug').status_code == 200\n"
        "    client.post('/api/v1/slug')\n"))
    routes = {"shared": {"GET /api/v1/slug", "POST /api/v1/slug"}, "flow/graph": {"GET /api/v1/flows"}}

    gaps = rules.coverage_gaps(tests, server, routes)

    assert gaps["shared"] == {"folder": False, "routes": {"POST /api/v1/slug"}}
    assert gaps["flow/graph"] == {"folder": True, "routes": {"GET /api/v1/flows"}}
    assert gaps["boot"] == {"folder": True, "routes": set()}


GAP = {"folder": True, "routes": {"GET /api/v1/flows"}}
LISTED = "# ceiling: 2\nfolder\nroute GET /api/v1/flows\n"


def allowlist_lines(tmp_path, text: str, gap: dict, previous=None) -> list:
    (tmp_path / "flow_graph.txt").write_text(text, encoding="utf-8")
    return rules.package_allowlist_problems(tmp_path, "flow/graph", gap, previous)


def test_allowlist_equal_to_the_gaps_passes(tmp_path):
    assert allowlist_lines(tmp_path, LISTED, GAP) == []
    assert allowlist_lines(tmp_path, LISTED, GAP, previous=LISTED) == []


def test_gap_missing_from_the_allowlist_is_reported(tmp_path):
    assert allowlist_lines(tmp_path, "# ceiling: 1\nfolder\n", GAP) == ["+ route GET /api/v1/flows"]
    assert rules.package_allowlist_problems(tmp_path / "none", "flow/graph", GAP) == [
        "+ folder", "+ route GET /api/v1/flows"]


def test_allowlist_entry_without_a_gap_must_be_removed(tmp_path):
    assert allowlist_lines(tmp_path, LISTED, {"folder": False, "routes": set()}) == [
        "- folder", "- route GET /api/v1/flows"]


def test_allowlist_cannot_grow_past_its_ceiling(tmp_path):
    grown = {"folder": True, "routes": {"GET /api/v1/flows", "POST /api/v1/flows"}}
    text = "# ceiling: 2\nfolder\nroute GET /api/v1/flows\nroute POST /api/v1/flows\n"

    assert allowlist_lines(tmp_path, text, grown) == ["! 3 entries exceed the ceiling 2: the list may only shrink"]


def test_entry_swapped_for_a_new_one_is_reported_although_the_count_fits(tmp_path):
    swapped = {"folder": True, "routes": {"POST /api/v1/flows"}}

    lines = allowlist_lines(tmp_path, "# ceiling: 2\nfolder\nroute POST /api/v1/flows\n", swapped, previous=LISTED)

    assert lines == ["! new exception 'route POST /api/v1/flows': the list may only shrink; write the test instead"]


def test_entries_and_ceiling_raised_together_are_reported(tmp_path):
    grown = {"folder": True, "routes": {"GET /api/v1/flows", "POST /api/v1/flows"}}
    text = "# ceiling: 3\nfolder\nroute GET /api/v1/flows\nroute POST /api/v1/flows\n"

    assert allowlist_lines(tmp_path, text, grown, previous=LISTED) == [
        "! new exception 'route POST /api/v1/flows': the list may only shrink; write the test instead",
        "! ceiling raised from 2 to 3: the list may only shrink"]


def test_shrunk_allowlist_passes_against_its_earlier_version(tmp_path):
    shrunk = {"folder": False, "routes": {"GET /api/v1/flows"}}

    assert allowlist_lines(tmp_path, "# ceiling: 1\nroute GET /api/v1/flows\n", shrunk, previous=LISTED) == []


def test_earlier_version_of_an_allowlist_is_read_from_git(tmp_path):
    repository = tmp_path / "repository"
    listed = repository / "allowlist" / "flow_graph.txt"
    listed.parent.mkdir(parents=True)
    git.run(["init", "-b", "main", str(repository)], tmp_path)
    listed.write_text(LISTED, encoding="utf-8")
    git.run(["add", "-A"], repository)
    git.run(["commit", "-m", "list"], repository)
    listed.write_text("# ceiling: 2\nfolder\nroute POST /api/v1/flows\n", encoding="utf-8")
    created = listed.with_name("flow_card.txt")
    created.write_text("# ceiling: 1\nfolder\n", encoding="utf-8")

    assert rules.previous_allowlist_text(listed) == LISTED
    assert rules.previous_allowlist_text(listed, "main") == LISTED
    assert rules.previous_allowlist_text(created) is None            # new file: nothing to compare with
    assert rules.previous_allowlist_text(listed, "no-such-ref") is None
    assert rules.allowlist_growth(rules.Allowlist(listed), rules.previous_allowlist_text(listed)) == [
        "! new exception 'route POST /api/v1/flows': the list may only shrink; write the test instead"]


def test_allowlist_needs_a_ceiling_and_well_formed_lines(tmp_path):
    assert allowlist_lines(tmp_path, "folder\nroute GET /api/v1/flows\n", GAP) == ["! missing '# ceiling: N' line"]
    assert allowlist_lines(tmp_path, "# ceiling: 3\nfolder\nroute GET /api/v1/flows\nflows\n", GAP) == [
        "! line 4: not 'folder' or 'route METHOD /path'"]


def test_allowlist_file_for_no_package_is_stray(tmp_path):
    (tmp_path / "flow_graph.txt").write_text("", encoding="utf-8")
    (tmp_path / "flow_gone.txt").write_text("", encoding="utf-8")

    assert rules.stray_allowlist_files(tmp_path, ["flow/graph"]) == ["flow_gone.txt"]
