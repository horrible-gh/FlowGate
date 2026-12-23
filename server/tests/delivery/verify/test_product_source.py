"""The product source of a run (``basis.product_source``): the measured source without its tests, kept in the run's
binding. It is no part of the identity, so the ``basis_id`` of a run made before it was kept stays the same."""
import os

import pytest

from flowgate.ai.source import source_fingerprint
from flowgate.delivery.verify.runs import basis
from testkit.fakes.flow_card_scenario import checkout_umask, commit_sources  # noqa: F401 -- fixtures

DOC = {"doc_id": "ts-1", "project_id": "p-1", "group_id": "g-1"}
DEFINITION = {"case_id": "case-1", "definition_version": 1}
CASE = {"case_id": "TC-1", "execution_mode": "automated", "run_command": "pytest -q tests/test_a.py",
        "definition": DEFINITION}


def _live(root):
    return basis.case_live(DOC, [CASE], source=root)["case-1"]


def _identity_before(root):
    """The identity of a case run as it was made up before the product source was kept."""
    measured = source_fingerprint.measure(root)
    manifest = [{"path": "tests/test_a.py", "content_hash": measured["hashes"]["tests/test_a.py"], "role": "test",
                 "kind": "runnable_test"}]
    return {"basis_version": 3, "ts_document_id": "ts-1",
            "source": {"kind": "run_source", "exclusion_policy_version": measured["exclusion_policy_version"],
                       "content_fingerprint": measured["content_fingerprint"]},
            "test_assets": {"policy_version": "test-asset-v2", "manifest_hash": basis.canonical_hash(manifest),
                            "asset_count": 1},
            "execution_profile": {"runner_generation": 2}, "case_definition": DEFINITION}


def test_the_basis_id_of_an_existing_run_stays_the_same_and_valid(commit_sources):  # noqa: F811
    root, _git = commit_sources
    identity = _identity_before(root)
    stored = {"basis_id": basis.canonical_hash(identity), **identity, "binding": {"group_id": "g-1"}}

    live = _live(root)

    assert live["basis_id"] == stored["basis_id"]
    assert basis.judge(stored, {"live": live, "state": None, "reasons": [], "no_worktree": False})["state"] == basis.VALID


def test_a_code_run_keeps_the_product_source_in_its_binding_only(store, commit_sources, tmp_path):  # noqa: F811
    root, _git = commit_sources
    run = basis.case_basis(DOC, basis.measure_run(DOC, [CASE], tmp_path / "copy", source=root), CASE)

    assert run["basis_id"] == basis.canonical_hash(_identity_before(root))
    assert run["binding"]["product_source"] == _live(root)["probe"]["product_source"]


@pytest.mark.parametrize("path, product", [
    ("server/app/main.py", True), ("server/app/added.py", True),
    ("tests/test_a.py", False), ("server/tests/test_added.py", False), ("tests/data.json", False)])
def test_only_a_file_that_is_no_test_asset_changes_the_product_source(commit_sources, path, product):  # noqa: F811
    root, _git = commit_sources
    before = _live(root)
    (root / path).parent.mkdir(parents=True, exist_ok=True)
    (root / path).write_text("changed = 1\n", encoding="utf-8")

    after = _live(root)

    assert after["basis_id"] != before["basis_id"]
    assert (after["probe"]["product_source"] != before["probe"]["product_source"]) is product


@pytest.mark.parametrize("path, mode, product", [
    pytest.param("server/app/main.py", 0o755, True, id="a file made executable"),
    pytest.param("run.sh", 0o644, True, id="a script no longer executable"),
    pytest.param("run.sh", 0o744, False, id="executable for its owner only, the same to Git"),
    pytest.param("tests/test_a.py", 0o755, False, id="a test file made executable")])
def test_an_execute_bit_counts_as_git_records_it(commit_sources, path, mode, product):  # noqa: F811
    if os.name == "nt":
        pytest.skip("no execute bits on Windows")
    root, _git = commit_sources
    before = _live(root)
    (root / path).chmod(mode)

    assert (_live(root)["probe"]["product_source"] != before["probe"]["product_source"]) is product


def test_fingerprints_of_another_policy_are_not_compared():
    def run(policy, fingerprint):
        return {"basis_detail": {"binding": {"product_source": {
            "exclusion_policy_version": "p", "asset_policy_version": policy, "fingerprint": fingerprint}}}}

    assert basis.product_changed(DOC, run("a", "1"), run("a", "2")) is True
    assert basis.product_changed(DOC, run("a", "1"), run("a", "1")) is False
    assert basis.product_changed(DOC, run("a", "1"), run("b", "2")) is None
