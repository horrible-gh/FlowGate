"""Canonical Test Basis for approved contract-2 specifications.

Basis v3: the Basis is what a run executed. A spec run copies
the Group worktree into its disposable root and fingerprints the bytes it copied
(``measure_run``); uncommitted and untracked Group work is part of it, and so are the
POSIX execute bits the copy keeps (a helper the Case runs). The Basis is kept
on the run and on the result record it produced -- not on the TS. A result is valid while
its Basis equals the Basis the live source has now (``resolve``), so a source, asset or
TS revision change makes earlier results stale without any invalidation step.

The scan, exclusion and hash rules are the source fingerprint module's. Decision paths
(run finalize, manual result submission, TSR gate) measure; display paths only reuse a
memo of the last measurement and say "unchecked" when it no longer fits. The one exception
is a commit (an ended card attempt's result): it never changes, so the first display path
that finds no memo of it measures it once (``source_fingerprint.measured_commit``).

The binding (git revision, dirty flag, measured time, run) is display information kept
beside the identity, never part of basis_id. v1/v2 Basis values (a HEAD tree or a Source
Bundle) are outdated: never valid again, never re-measured.

Test Asset Policy: ``asset_kind`` is the one rule the run's manifest, the
asset API and the locator share. Git tracking is not part of it: an asset must be in the
measured source with a hash and pass the path safety checks, so untracked test files a TR
created are assets too.

Execution contract: no language or test framework is assumed. An
automated Case says how it runs in one ``run_command`` (one program and its arguments); the
test files its arguments name are its targets. The command goes through the TR Self-check
command policy -- no shell, no operators, no inline code, the same deny list -- and the
shared process layer; its exit code is the verdict. ``automation_ref`` and ``run_cwd`` are
still read for Cases saved with them and are not written for new ones.
"""
from __future__ import annotations

import hashlib
import json
import os
import posixpath
import re
import stat
import threading
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

from flowgate.ai.source import source_fingerprint
from flowgate.delivery.verify.runs.basis_command import (  # noqa: F401
    PLACEHOLDER_JUNIT, PLACEHOLDER_NODE, PLACEHOLDER_TARGET, run_command,
)
from flowgate.infra.storage import paths as storage_paths

_LOCATOR = re.compile(r"^([A-Za-z0-9_./-]+)(?:::(\w+(?:::\w+)*))?$")

BASIS_VERSION = 3
SOURCE_KIND = "run_source"
ASSET_POLICY_VERSION = "test-asset-v2"
# 2: spec runs execute through the shared process layer (tr_self_check_executor).
RUNNER_GENERATION = 2

# "unchecked" is a display-only state: no memo fits the live source, nothing was measured.
VALID, STALE, UNVERIFIABLE, UNCHECKED = "valid", "stale", "unverifiable", "unchecked"
# Stale reasons, in the order they are reported.
REASON_BASIS_MISSING = "basis_missing"
REASON_BASIS_REPLACED = "basis_replaced"
REASON_BASIS_OUTDATED = "basis_version_outdated"
REASON_TS_REVISION = "ts_revision_changed"
# A test card scenario judges a case run by the case's definition version instead of the TS revision.
REASON_DEFINITION = "case_definition_changed"
REASON_SOURCE = "source_changed"
REASON_MANIFEST = "manifest_changed"
REASON_BUNDLE_POLICY = "bundle_policy_changed"
REASON_ASSET_POLICY = "asset_policy_changed"
REASON_PROFILE = "execution_profile_changed"
REASON_IDENTITY = "identity_changed"
# Unverifiable reasons are "source_unmeasurable:<source fingerprint failure code>".
REASON_UNMEASURABLE = "source_unmeasurable"
REASON_NOT_MEASURED = "source_not_measured"
# ``memo`` of the scenario case functions below: False measures (decision paths), True only recalls the last
# measurement, MEMO_REFRESH recalls it and measures once when the source changed since (the scenario window).
MEMO_REFRESH = "refresh"
# A TS whose Group has no worktree has no source to measure (compat): its results
# are recorded without a Basis and judged by the record alone.
NO_WORKTREE = "group_worktree_unavailable"

# ── Test Asset Policy ──────────────────────────────────────────────
# Roots match case-sensitively: ``tests``/``test`` at the top or under one module directory
# (server/tests, client_gui/tests ...) and the ``src/test`` layout (Maven/Gradle) at the top
# or under one module directory. Co-located roots only hold assets under ``__tests__``.
TEST_DIRS = ("tests", "test")
ASSET_ROOTS = (("tests",), ("test",), ("server", "tests"), ("client", "tests"))
COLOCATED_ROOTS = (("src",), ("client", "src"))
COLOCATED_DIR = "__tests__"
# Both kinds are test code and both run through the Case's run_command. The stored kind
# strings stay, so an existing manifest keeps its hash. KIND_RUNNABLE (.py) also keeps the
# pytest invocation of a Case saved before run_command existed.
KIND_RUNNABLE = "runnable_test"
KIND_UNSUPPORTED = "runner_unsupported_test"  # test code that runs through run_command only
KIND_FIXTURE = "fixture"
TEST_CODE_KINDS = (KIND_RUNNABLE, KIND_UNSUPPORTED)
ASSET_SUFFIXES = {
    ".py": KIND_RUNNABLE,
    **dict.fromkeys((".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".java", ".kt", ".kts",
                     ".groovy", ".scala", ".go", ".rs", ".rb", ".php", ".cs", ".fs", ".vb",
                     ".swift", ".dart"), KIND_UNSUPPORTED),
    **dict.fromkeys((".json", ".yaml", ".yml", ".toml", ".ini", ".txt", ".csv", ".xml",
                     ".html", ".patch", ".snap"), KIND_FIXTURE),
}


class BasisUnverifiable(ValueError):
    """The live source could not be measured; distinct from a stale Basis."""

    def __init__(self, code: str):
        self.code = code
        super().__init__(f"{REASON_UNMEASURABLE}:{code}")


class SourceNotMeasured(LookupError):
    """Display path: no memo fits the live source (``resolve(memo=True)`` never hashes)."""


def canonical_hash(value: dict | list) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")).hexdigest()


def asset_kind(path) -> str | None:
    """Test Asset Policy: the asset kind of a source-relative path, or None if it cannot be one.

    Lexical only (no disk access), so approval, the asset API and the locator agree on
    it. Refused: absolute, drive, backslash, colon, control characters, empty/``.``/``..``
    segments, paths outside the test roots (product source), a co-located file outside
    ``__tests__``, a suffix with no kind, and anything the source exclusion policy leaves
    out (an excluded directory on the way or a secret file name): an asset the run's copy
    never holds can be neither run nor judged.
    """
    if not isinstance(path, str) or not path or path.startswith("/") or "\\" in path or ":" in path:
        return None
    parts = path.split("/")
    if any(part in ("", ".", "..") or any(ord(c) < 32 or ord(c) == 127 for c in part)
           for part in parts):
        return None
    if source_fingerprint.excluded(path):
        return None
    head = tuple(parts)
    inside = any(len(parts) > len(root) and head[:len(root)] == root for root in ASSET_ROOTS)
    if not inside:
        dirs = parts[:-1]
        inside = any(len(dirs) > start and dirs[start] in TEST_DIRS or
                     len(dirs) > start + 1 and dirs[start] == "src" and dirs[start + 1] in TEST_DIRS
                     for start in (0, 1))
    if not inside:
        inside = any(len(parts) > len(root) + 1 and head[:len(root)] == root
                     and COLOCATED_DIR in parts[len(root):-1] for root in COLOCATED_ROOTS)
    if not inside:
        return None
    return ASSET_SUFFIXES.get(PurePosixPath(parts[-1]).suffix)


def _test_only_path(path: str) -> bool:
    """Eligibility check; the approved manifest remains the write authority."""
    return asset_kind(path) is not None


def safe_asset_file(root: Path, path: str) -> Path:
    """The on-disk file of an eligible asset, refusing anything that could escape ``root``.

    Every segment is checked with lstat: no symlink or reparse point anywhere on the way,
    the exact on-disk name (a case-insensitive filesystem would otherwise accept another
    spelling), directories on the way and a regular file at the end, and the resolved
    target must still be ``root / path``. ``ValueError`` carries the refusal code.
    """
    if asset_kind(path) is None:
        raise ValueError("test_asset_not_allowlisted")
    base = Path(root)
    current = base
    parts = path.split("/")
    for index, part in enumerate(parts):
        try:
            names = os.listdir(current)
        except OSError as exc:
            raise ValueError("test_asset_missing") from exc
        if part not in names:
            if any(name.casefold() == part.casefold() for name in names):
                raise ValueError("test_asset_path_case_mismatch")
            raise ValueError("test_asset_missing")
        current = current / part
        try:
            st = current.lstat()
        except OSError as exc:
            raise ValueError("test_asset_missing") from exc
        if source_fingerprint._linked(st):
            raise ValueError("test_asset_unsafe_path")
        last = index == len(parts) - 1
        if not (stat.S_ISREG(st.st_mode) if last else stat.S_ISDIR(st.st_mode)):
            raise ValueError("test_asset_unsafe_path" if last else "test_asset_missing")
    if current.resolve() != base.resolve().joinpath(*parts):
        raise ValueError("test_asset_unsafe_path")
    return current


def command_tests(command: dict) -> list[dict]:
    """The test files a checked command's arguments name, source-relative, in order.

    An argument (or the value of a ``--option=value``) is read as ``<path>[::<node>]``
    relative to the command's cwd; it counts when the path is test code under the Test
    Asset Policy, in any language. Nothing is looked up on disk.
    """
    found: list[dict] = []
    for arg in command["args"]:
        value = arg.split("=", 1)[1] if arg.startswith("-") and "=" in arg else arg
        match = None if value.startswith("-") else _LOCATOR.fullmatch(value)
        if not match:
            continue
        path = posixpath.normpath(posixpath.join(command["cwd"], match.group(1)))
        if asset_kind(path) in TEST_CODE_KINDS and all(item["path"] != path for item in found):
            found.append({"path": path, "node": match.group(2)})
    return found


def locator(case: dict) -> dict:
    """Automation Locator: binds a Case to what runs it.

    A Case without ``automation_ref`` is judged by its ``run_command`` alone: missing is
    ``command_missing``, refused by the policy ``command_invalid`` with the policy's reason,
    otherwise ``case_selectable``. Naming a test file is not required (``npm test``,
    ``go test ./...``, a script with arguments); the test files it does name go in ``tests``
    and the first one is its target.

    A Case saved with ``automation_ref`` keeps the result it had: the target must be test
    code under the Test Asset Policy, anything else (malformed, product source, a fixture)
    is ``unbound``. A valid ``run_command`` makes it ``case_selectable``; without one, a
    ``.py`` target keeps its pytest invocation (``case_selectable`` with a node,
    ``suite_only`` without) and any other target is ``command_missing``. Only
    ``case_selectable`` / ``suite_only`` Cases are run.
    """
    mode = case.get("execution_mode")
    if mode in ("ai", "manual", "external"):
        return {"capability": mode}
    raw = str(case.get("automation_ref") or "").strip()
    if not raw:
        if not str(case.get("run_command") or "").strip():
            return {"capability": "command_missing"}
        try:
            command = run_command(case.get("run_command"), case.get("run_cwd"))
        except ValueError as exc:
            return {"capability": "command_invalid", "reason": str(exc)}
        tests = command_tests(command)
        return {"capability": "case_selectable", **(tests[0] if tests else {}), "command": command,
                "tests": [item["path"] for item in tests]}
    match = _LOCATOR.fullmatch(raw)
    kind = asset_kind(match.group(1)) if match else None
    if kind not in TEST_CODE_KINDS:
        return {"capability": "unbound"}
    target = {"path": match.group(1), "node": match.group(2)}
    if str(case.get("run_command") or "").strip():
        try:
            command = run_command(case.get("run_command"), case.get("run_cwd"))
        except ValueError as exc:
            return {"capability": "command_invalid", **target, "reason": str(exc)}
        return {"capability": "case_selectable", **target, "command": command}
    if kind != KIND_RUNNABLE:
        return {"capability": "command_missing", **target}
    return {"capability": "case_selectable" if match.group(2) else "suite_only", **target}


def source_root(doc: dict) -> Path:
    root = storage_paths.resolve_project_src_root(
        doc.get("project_id"), doc.get("branch") or "main", group_id=doc.get("group_id")
    )
    if root is None or not root.is_dir():
        raise ValueError("source_root_missing")
    return root


def _roles(cases: list[dict]) -> dict[str, str]:
    roles: dict[str, str] = {}
    for case in cases:
        loc = locator(case)
        for path in loc.get("tests") or ([loc["path"]] if loc.get("path") else []):
            roles[path] = "test"
        for raw in re.split(r"[,\n]", str(case.get("test_assets") or "")):
            # Kept verbatim: the policy refuses a backslash path instead of rewriting it.
            path = raw.strip()
            if path:
                roles.setdefault(path, "fixture")
    return roles


def _manifest(roles: dict[str, str], hashes: dict[str, str], *, root: Path | None = None) -> list[dict]:
    """One manifest rule for the run's copy and the live measure; hashes come from the scan.

    With ``root`` (a run's copy; root is the live worktree it was copied from) every asset
    must pass the Test Asset Policy and be in the copy -- an asset missing from the source too is
    kept as a gap (null hash) for its Cases to be BLOCKED; Git tracking is not asked, so an
    untracked test file a TR created is an asset like a tracked one. Membership in the
    measured source stands for existence, hash and safety (the scan refuses links and
    specials and hashes what it holds). Without ``root`` (live measure) a gap is kept as a
    null hash, so it shows up as a manifest change.
    """
    manifest = []
    for path, role in sorted(roles.items()):
        kind = asset_kind(path)
        if root is not None:
            if kind is None:
                # Excluded by the source policy: refused explicitly, never copied or run.
                excluded = isinstance(path, str) and path and source_fingerprint.excluded(path)
                raise ValueError(("test_asset_not_captured: " if excluded else
                                  "product_source_or_invalid_test_asset: ") + path)
            if path not in hashes:
                folded = path.casefold()
                if any(name.casefold() == folded for name in hashes):
                    raise ValueError("test_asset_path_case_mismatch: " + path)
                if (root / path).is_file():
                    raise ValueError("test_asset_not_captured: " + path)
                # A missing file refuses no run: it is kept as a gap (a null hash, as the live measure keeps
                # it) and only the Cases that need it are BLOCKED (``missing_assets``); the others still run.
        manifest.append({"path": path, "content_hash": hashes.get(path) if kind else None,
                         "role": role, "kind": kind})
    return manifest


def missing_assets(basis: dict | None) -> set[str]:
    """The asset paths a run's copy did not hold (a test file or fixture missing from the source)."""
    return {item["path"] for item in (basis or {}).get("manifest") or []
            if item.get("kind") and item.get("content_hash") is None}


def case_missing_assets(case: dict, missing: set[str]) -> list[str]:
    """The asset paths of ``case`` (its test files and fixtures) among ``missing``, in path order."""
    return sorted(path for path in _roles([case]) if path in missing) if missing else []


def _identity(doc: dict, *, policy: str, fingerprint: str, manifest: list[dict]) -> dict:
    """A scenario case (``case_doc``) is identified by its definition version, a TS by its revision."""
    identity = {
        "basis_version": BASIS_VERSION,
        "ts_document_id": doc["doc_id"],
        "source": {"kind": SOURCE_KIND, "exclusion_policy_version": policy,
                   "content_fingerprint": fingerprint},
        "test_assets": {"policy_version": ASSET_POLICY_VERSION,
                        "manifest_hash": canonical_hash(manifest), "asset_count": len(manifest)},
        "execution_profile": {"runner_generation": RUNNER_GENERATION},
    }
    if doc.get("case_definition") is not None:
        identity["case_definition"] = doc["case_definition"]
    else:
        identity["ts_revision_no"] = doc.get("revision_no") or 0
    return identity


def _group_of(doc: dict) -> tuple[str, str]:
    project_id, group_id = doc.get("project_id"), doc.get("group_id")
    if not project_id or not group_id:
        raise source_fingerprint.SourceFingerprintError(NO_WORKTREE, "TS has no group worktree")
    return project_id, group_id


def worktree(doc: dict) -> Path:
    """The TS's exact Group worktree (raises SourceFingerprintError)."""
    return source_fingerprint.resolve_worktree(*_group_of(doc))


# ── the product source of a run: the measured source without its tests ─────────────────────────────────────────────
# Both memos hold facts that never change: the product fingerprint of a measured source (by that source's own
# fingerprint) and whether the product differs between two commits of a project. That two commits could not be compared
# is no such fact -- a fetch may bring the missing one -- and is never kept here.
_PRODUCT_MEMO: dict[tuple[str, str], str] = {}
_COMMITS_MEMO: dict[tuple[str, str, str], bool] = {}
_BRANCH_MEMO: dict[tuple, str] = {}                     # the commit a branch was at, by the time asked for
_PRODUCT_GUARD = threading.Lock()
_PRODUCT_LIMIT = 512
_COMMIT_ID = re.compile(r"[0-9a-f]{7,64}")


def _keep_fact(memo: dict, key, value):
    with _PRODUCT_GUARD:
        if key not in memo and len(memo) >= _PRODUCT_LIMIT:
            memo.pop(next(iter(memo)))
        memo[key] = value
    return value


def product_source(measured: dict) -> dict:
    """What a measured source holds besides its tests (Test Asset Policy), as one fingerprint with the policies it was
    made under: each file's bytes and whether it is executable, as a commit holds them. It only tells whether the
    product changed between two runs (``product_changed``): it is kept in a run's binding, never in the identity, so
    no ``basis_id`` and no verdict depends on it."""
    policy = measured["exclusion_policy_version"]
    key = (policy, measured["content_fingerprint"])
    fingerprint = _PRODUCT_MEMO.get(key)
    if fingerprint is None:
        fingerprint = _keep_fact(_PRODUCT_MEMO, key, canonical_hash(
            {path: [sha, path in measured["executables"]] for path, sha in measured["hashes"].items()
             if asset_kind(path) is None}))
    return {"exclusion_policy_version": policy, "asset_policy_version": ASSET_POLICY_VERSION,
            "fingerprint": fingerprint}


def _binding_of(run: dict) -> dict:
    return (run.get("basis_detail") or {}).get("binding") or {}


def _clean_commit(run: dict) -> str | None:
    """The commit whose very tree a run was made on; None without one, or when uncommitted work was (or may have been)
    part of its source."""
    commit, dirty = str(run.get("source_commit") or "").strip().lower(), run.get("source_dirty")
    return commit if dirty is not None and not dirty and _COMMIT_ID.fullmatch(commit) else None


def product_changed(doc: dict, before: dict, after: dict, *, untold: set | None = None) -> bool | None:
    """Whether the source besides its tests differs between two case runs: by the product fingerprints kept with them,
    or for a run made before those were kept by the commits both were made on (compared once per pair of commits).
    None when it cannot be told: the commits are asked for again next time. ``untold`` collects such pairs, so that
    one reading of many cases that shares it asks for each pair once."""
    first, second = (_binding_of(run).get("product_source") for run in (before, after))
    if first and second and all(first.get(key) == second.get(key)
                                for key in ("exclusion_policy_version", "asset_policy_version")):
        return first.get("fingerprint") != second.get("fingerprint")
    pair = (_clean_commit(before), _clean_commit(after))
    if None in pair:
        # uncommitted work: what it was is not known, only whether it reached the product (``source_now``)
        reached = [False if commit else _binding_of(run).get("product_uncommitted")
                   for commit, run in zip(pair, (before, after))]
        if None in reached or all(reached):
            return None
        if any(reached):
            return True
        pair = tuple(str(run.get("source_commit") or "").strip().lower() for run in (before, after))
        if not all(map(_COMMIT_ID.fullmatch, pair)):
            return None
    if pair[0] == pair[1]:
        return False
    key = (str(doc.get("project_id")), *pair)
    if key in _COMMITS_MEMO:
        return _COMMITS_MEMO[key]
    if untold is not None and key in untold:
        return None
    try:
        paths = source_fingerprint.changed_paths(worktree(doc), *pair)
    except Exception:  # noqa: BLE001 -- a missing commit or Git that cannot run leaves it untold, never a broken window
        if untold is not None:
            untold.add(key)
        return None
    return _keep_fact(_COMMITS_MEMO, key, _reach_product(paths))


def _reach_product(paths: list[str]) -> bool:
    return any(not source_fingerprint.excluded(path) and asset_kind(path) is None for path in paths)


def branch_commit(doc: dict, at: datetime | None = None, *, branch: str | None = None,
                  untold: set | None = None) -> str | None:
    """The commit a branch (the one of the TS's Group when None) was at, at the time ``at`` (now when None); None when
    it cannot be told (asked again next time; ``untold`` as in ``product_changed``)."""
    key = (str(doc.get("project_id")), str(doc.get("group_id")), branch, at and at.astimezone(timezone.utc).isoformat())
    if at is not None and key in _BRANCH_MEMO:
        return _BRANCH_MEMO[key]
    if untold is not None and key in untold:
        return None
    try:
        commit = source_fingerprint.commit_at(worktree(doc), at, branch)
    except Exception:  # noqa: BLE001 -- as in ``product_changed``
        commit = None
    if commit is None:
        if untold is not None:
            untold.add(key)
        return None
    return commit if at is None else _keep_fact(_BRANCH_MEMO, key, commit)


def source_now(doc: dict, source: Path | None = None) -> dict | None:
    """What ``source`` (the TS's Group worktree when None) holds now, as a verdict keeps it: ``{commit, dirty,
    product_source, product_uncommitted}`` (the last: whether its uncommitted work, files Git ignores left out, reaches
    more than the tests). None when it cannot be measured."""
    try:
        live = _measured_source(doc, MEMO_REFRESH, source)
        dirty = bool(live["source_dirty"])
        uncommitted = dirty and _reach_product(source_fingerprint.uncommitted_paths(source or worktree(doc)))
        return {"commit": live["source_revision"], "dirty": dirty, "product_source": product_source(live),
                "product_uncommitted": uncommitted}
    except Exception:  # noqa: BLE001 -- a verdict is taken without its source
        return None


def measure_run(doc: dict, cases: list[dict], target: Path, *, run_id: str | None = None,
                source: Path | None = None) -> dict:
    """Run Basis (preparing): copy the worktree to ``target`` and fingerprint it.

    The caller holds the Group's source lock around this call. A measurement failure is
    ``basis_capture_failed:<code>``; an asset the copy does not hold is refused with the
    manifest rule's code. Nothing is written to the DB or the TS here.
    """
    try:
        root = source if source is not None else worktree(doc)
        measured = source_fingerprint.copy_measured(root, target)
    except source_fingerprint.SourceFingerprintError as exc:
        raise ValueError("basis_capture_failed:" + exc.code) from exc
    manifest = _manifest(_roles(cases), measured["hashes"], root=root)
    identity = _identity(doc, policy=measured["exclusion_policy_version"],
                         fingerprint=measured["content_fingerprint"], manifest=manifest)
    project_id, group_id = _group_of(doc)
    binding = {"git_revision": measured["source_revision"],
               "source_dirty": bool(measured["source_dirty"]),
               "measured_at": datetime.now(timezone.utc).isoformat(),
               "project_id": project_id, "group_id": group_id, "run_id": run_id,
               "metrics": measured.get("metrics"), "product_source": product_source(measured)}
    return {"basis_id": canonical_hash(identity), **identity, "binding": binding,
            "manifest": manifest}


def _measured_source(doc: dict, memo: bool | str, source=None) -> dict:
    """The measurement of ``source`` -- a tree (the TS's Group worktree when None, a card attempt's own tree) or a
    commit (``source_fingerprint.CommitTree``: an ended card attempt's result, measured as a checkout of it).
    Raises as ``resolve``. A commit never changes: decision paths measure it, display paths reuse its measurement or,
    with none yet (the first look after the card ended or after a restart), measure it once -- so a display path
    never shows an ended card's run as unchecked for want of a memo. ``MEMO_REFRESH`` measures a tree that changed
    since its last measurement; when that fails the tree is not measured, as with no fitting memo."""
    if isinstance(source, source_fingerprint.CommitTree):
        try:
            if memo:
                return source_fingerprint.measured_commit(source)
            return source_fingerprint.measure_commit(source)
        except source_fingerprint.SourceFingerprintError as exc:
            raise BasisUnverifiable(exc.code) from exc
    try:
        root = source if source is not None else worktree(doc)
    except source_fingerprint.SourceFingerprintError as exc:
        raise BasisUnverifiable(exc.code) from exc
    if memo == MEMO_REFRESH:
        try:
            return source_fingerprint.measured_tree(root)
        except source_fingerprint.SourceFingerprintError as exc:
            raise SourceNotMeasured(REASON_NOT_MEASURED) from exc
    if memo:
        live = source_fingerprint.memo_lookup(root)
        if live is None:
            raise SourceNotMeasured(REASON_NOT_MEASURED)
        return live
    try:
        return source_fingerprint.measure(root)
    except source_fingerprint.SourceFingerprintError as exc:
        raise BasisUnverifiable(exc.code) from exc


def resolve(doc: dict, cases: list[dict], *, memo: bool = False, source: Path | None = None) -> dict:
    """The identity the live source has now (no binding).

    Decision paths measure (``memo=False``) and raise BasisUnverifiable when the source
    cannot be measured. Display paths (``memo=True``) never hash: the last measurement is
    reused while the scan is unchanged, otherwise SourceNotMeasured.
    """
    live = _measured_source(doc, memo, source)
    manifest = _manifest(_roles(cases), live["hashes"])
    identity = _identity(doc, policy=live["exclusion_policy_version"],
                         fingerprint=live["content_fingerprint"], manifest=manifest)
    return {"basis_id": canonical_hash(identity), **identity, "manifest": manifest,
            "probe": {"source_revision": live["source_revision"],
                      "source_dirty": live["source_dirty"]}}


# ── scenario cases: one Basis per case run ─────────────────────────────────────────────────────────────────────────

def case_doc(doc: dict, case_id: str, definition_version: int) -> dict:
    """The anchor document of a scenario, seen as one case at one definition version (``_identity``)."""
    return {**doc, "case_definition": {"case_id": case_id, "definition_version": int(definition_version)}}


def case_basis(doc: dict, run_basis: dict, case: dict) -> dict:
    """One case's Basis out of an engine run's Basis: the bytes the run measured, the case's own test assets and
    its definition (``case["definition"]``: ``{case_id, definition_version}``), so another case's change never
    makes it stale."""
    hashes = {item["path"]: item.get("content_hash") for item in run_basis.get("manifest") or []}
    manifest = [{"path": path, "content_hash": hashes.get(path) if asset_kind(path) else None, "role": role,
                 "kind": asset_kind(path)} for path, role in sorted(_roles([case]).items())]
    source = run_basis.get("source") or {}
    identity = _identity({**doc, "case_definition": case["definition"]},
                         policy=source.get("exclusion_policy_version"),
                         fingerprint=source.get("content_fingerprint"), manifest=manifest)
    return {"basis_id": canonical_hash(identity), **identity, "binding": dict(run_basis.get("binding") or {}),
            "manifest": manifest}


def case_live(doc: dict, cases: list[dict], *, memo: bool | str = False, source: Path | None = None) -> dict:
    """``{case["definition"]["case_id"]: live Basis}`` of several scenario cases from one measurement of the
    source (``resolve`` per case would measure it once per case). Raises as ``resolve``."""
    live = _measured_source(doc, memo, source)
    out = {}
    for case in cases:
        manifest = _manifest(_roles([case]), live["hashes"])
        identity = _identity({**doc, "case_definition": case["definition"]},
                             policy=live["exclusion_policy_version"], fingerprint=live["content_fingerprint"],
                             manifest=manifest)
        out[case["definition"]["case_id"]] = {
            "basis_id": canonical_hash(identity), **identity, "manifest": manifest,
            "probe": {"source_revision": live["source_revision"], "source_dirty": live["source_dirty"],
                      "product_source": product_source(live)}}
    return out


def case_live_states(doc: dict | None, cases: list[dict], *, memo: bool | str = False) -> dict:
    """``live_state`` of several scenario cases at once: ``{case_id: state}`` for ``judge`` and ``case_verdict``.
    Each state holds the same ``together`` (the cases, the attempt sources found and the trees measured for them so
    far), so ``case_verdict`` finds and measures a card attempt's tree once for all of them and not once per case."""
    together = {"cases": cases, "roots": {}, "lives": {}}
    return {key: {**state, "together": together} for key, state in _group_states(doc, cases, memo=memo).items()}


def _group_states(doc: dict | None, cases: list[dict], *, memo: bool | str) -> dict:
    """``case_live_states`` on the Group worktree."""
    def every(state: dict) -> dict:
        return {case["definition"]["case_id"]: state for case in cases}
    if not doc:
        return every({"live": None, "state": UNVERIFIABLE, "no_worktree": False,
                      "reasons": [REASON_UNMEASURABLE + ":ts_missing"]})
    try:
        lives = case_live(doc, cases, memo=memo)
    except SourceNotMeasured:
        return every({"live": None, "state": UNCHECKED, "reasons": [REASON_NOT_MEASURED], "no_worktree": False})
    except BasisUnverifiable as exc:
        return every({"live": None, "state": UNVERIFIABLE, "reasons": [str(exc)],
                      "no_worktree": exc.code == NO_WORKTREE})
    except Exception as exc:  # noqa: BLE001 -- a source that cannot be judged is unverifiable
        reason = REASON_UNMEASURABLE + ":" + (
            (str(exc).split(":", 1)[0] if isinstance(exc, (ValueError, TypeError)) else "") or type(exc).__name__)
        return every({"live": None, "state": UNVERIFIABLE, "reasons": [reason], "no_worktree": False})
    return {key: {"live": live, "state": None, "reasons": [], "no_worktree": False} for key, live in lives.items()}


_EXECUTION_SOURCE_UNAVAILABLE = REASON_UNMEASURABLE + ":execution_source_unavailable"


def _attempt_source(doc: dict, binding: dict, source_root, *, project: bool = False, ended_only: bool = False):
    """The source the card attempt a run was made in is judged on now: ``source_root(token)`` of the run's token, once
    that token is still ``doc``'s and its Group's (``project``: and the run's project is the document's). Raises when
    it is not or there is no such source -- a lost attempt binding. ``ended_only``: only the commit an ended attempt
    left (``judged_source(..., ended_only=True)``), None while the attempt has not ended."""
    from flowgate.account.identity.repository import tokens
    token = tokens.get_by_id(binding.get("execution_token_id"))
    if (not token or token.get("doc_ref") != doc["doc_id"] or token.get("group_id") != doc.get("group_id")
            or binding.get("group_id") != doc.get("group_id")
            or (project and binding.get("project_id") != doc.get("project_id"))):
        raise ValueError("execution_token_binding_changed")
    if ended_only:
        return source_root(token, ended_only=True) if source_root else None
    root = source_root(token) if source_root else None
    if root is None:
        raise ValueError("execution_source_missing")
    return root


def run_tree(doc: dict, stored: dict | None, source_root) -> Path:
    """The tree a case run is compared with now, as ``case_verdict`` picks it: its card attempt's (``source_root``), or
    the Group worktree for a run made in no card attempt. Raises when there is none, an ended attempt included."""
    binding = (stored or {}).get("binding") or {}
    if not binding.get("execution_token_id"):
        return worktree(doc)
    root = _attempt_source(doc, binding, source_root)
    if isinstance(root, source_fingerprint.CommitTree):
        raise ValueError("execution_attempt_ended")
    return root


def _definition_verdict(stored: dict, case: dict) -> dict:
    """The verdict of a run of a card that ended: only the case definition is judged. The run keeps the result and
    the review recorded for it however the Group worktree or the commit the card attempt left changes, and whether or
    not either can be reached; a case whose definition changed since waits for a new run (``definition_changed``)."""
    if stored.get("case_definition") != case.get("definition"):
        return _judged(STALE, [REASON_DEFINITION], stored)
    return _judged(VALID, [], stored)


def _found_once(source_root, together: dict):
    """``source_root`` asked once per card token for the cases of ``together``: finding an attempt's tree checks it with
    several git commands. A source that could not be found is not looked for again for the next of them: it raises the
    same."""
    roots = together["roots"]

    def found(token):
        key = token["token_id"]
        if key not in roots:
            try:
                roots[key] = source_root(token)
            except Exception as exc:  # noqa: BLE001 -- raised below, for this case and the next ones
                roots[key] = exc
        if isinstance(roots[key], Exception):
            raise roots[key]
        return roots[key]
    return source_root and found


def _tree_live(doc: dict, case: dict, together: dict, root: Path, *, memo: bool | str) -> dict:
    """The live Basis of ``case`` on ``root``, measured once for the cases of ``together``. A measurement that failed
    is not tried again for the next of them: it raises the same."""
    lives = together["lives"].get(str(root))
    if lives is None:
        try:
            lives = case_live(doc, together["cases"], memo=memo, source=root)
        except Exception as exc:  # noqa: BLE001 -- raised below, for this case and the next ones
            lives = exc
        together["lives"][str(root)] = lives
    if isinstance(lives, Exception):
        raise lives
    return lives[case["definition"]["case_id"]]


def case_verdict(doc: dict | None, stored: dict | None, case: dict, state: dict, *, memo: bool | str = False,
                 source_root=None, ended: bool = False) -> dict:
    """``judge`` of one case run's Basis: a source change is a rerun only while the card runs and only for the
    card's own source.

    ``ended``: the card the run belongs to has ended -- the card attempt the run was made in, or for a run made in no
    card attempt (a person's or an external checker's) the scenario's card. The caller reads it from the records
    (``graph_source_hooks.attempt_status`` / ``card_status``), never from a source, so a Group worktree or repository
    that cannot be reached does not change it. A run of a card that ended keeps what was recorded for it: no source
    is compared or measured, only its case definition is judged (``_definition_verdict``).

    Otherwise a run made in a card attempt is judged against that attempt's own tree, whatever the Group worktree
    holds or held: ``source_root(token)`` (``graph_source_hooks.judged_source``) gives it, so a change of the card's
    own tree makes the run stale (``source_changed``) and a change of the Group alone never does. An attempt the hook
    finds ended meanwhile (it gives the commit it left) is judged as ended. A lost attempt binding or a tree that
    cannot be measured fails closed (unverifiable). A run made in no card attempt is judged against the Group worktree
    (``state``, of ``case_live_states``: the cases judged together share one look for an attempt's source and one
    measurement of a tree)."""
    binding = (stored or {}).get("binding") or {}
    if stored and ended:
        return _definition_verdict(stored, case)
    if not binding.get("execution_token_id") or not doc:
        return judge(stored, state)
    unavailable = {"live": None, "state": UNVERIFIABLE, "reasons": [_EXECUTION_SOURCE_UNAVAILABLE],
                   "no_worktree": False}
    together = state.get("together") or {"cases": [case], "roots": {}, "lives": {}}
    try:
        root = _attempt_source(doc, binding, _found_once(source_root, together))
    except Exception:  # noqa: BLE001 -- a lost attempt binding fails closed
        return judge(stored, unavailable)
    if isinstance(root, source_fingerprint.CommitTree):   # the attempt ended since the caller read its record
        return _definition_verdict(stored, case)
    try:
        live = _tree_live(doc, case, together, root, memo=memo)
        return judge(stored, {"live": live, "state": None, "reasons": [], "no_worktree": False})
    except SourceNotMeasured:
        return judge(stored, {"live": None, "state": UNCHECKED, "reasons": [REASON_NOT_MEASURED],
                              "no_worktree": False})
    except Exception:  # noqa: BLE001 -- a source that cannot be measured fails closed
        return judge(stored, unavailable)


def outdated(basis: dict | None) -> bool:
    """A v1 (HEAD tree) or v2 (Source Bundle) Basis can no longer be judged valid."""
    return bool(basis) and (basis.get("basis_version") != BASIS_VERSION or
                            (basis.get("source") or {}).get("kind") != SOURCE_KIND)


def _doc_cases(doc: dict) -> list[dict]:
    from flowgate.delivery.verify.runs import service as test_run_service, spec as test_spec_service
    return test_spec_service.parse_spec(test_run_service._read_doc_content_or_empty(doc))["cases"]


def _judged(state: str, reasons: list[str], basis: dict | None, live: dict | None = None) -> dict:
    return {"state": state, "reasons": reasons, "basis_valid": state == VALID,
            "stale": state != VALID, "basis_id": (basis or {}).get("basis_id"),
            "live_basis_id": (live or {}).get("basis_id")}


def _stale_reasons(stored: dict, live: dict) -> list[str]:
    reasons = []
    if "case_definition" in stored or "case_definition" in live:
        if stored.get("case_definition") != live.get("case_definition"):
            reasons.append(REASON_DEFINITION)
    elif stored.get("ts_revision_no") != live.get("ts_revision_no"):
        reasons.append(REASON_TS_REVISION)
    source, live_source = stored.get("source") or {}, live.get("source") or {}
    if source.get("content_fingerprint") != live_source.get("content_fingerprint"):
        reasons.append(REASON_SOURCE)
    assets, live_assets = stored.get("test_assets") or {}, live.get("test_assets") or {}
    if (assets.get("manifest_hash"), assets.get("asset_count")) != (
            live_assets.get("manifest_hash"), live_assets.get("asset_count")):
        reasons.append(REASON_MANIFEST)
    if source.get("exclusion_policy_version") != live_source.get("exclusion_policy_version"):
        reasons.append(REASON_BUNDLE_POLICY)
    if assets.get("policy_version") != live_assets.get("policy_version"):
        reasons.append(REASON_ASSET_POLICY)
    if stored.get("execution_profile") != live.get("execution_profile"):
        reasons.append(REASON_PROFILE)
    return reasons or [REASON_IDENTITY]


def live_state(doc: dict | None, cases: list[dict] | None = None, *, memo: bool = False) -> dict:
    """Measure (or, for display, recall) the live Basis once for several judgements.

    ``{"live": <Basis>|None, "state": None|UNCHECKED|UNVERIFIABLE, "reasons": [...],
    "no_worktree": bool}``; ``state`` is None when ``live`` was obtained.
    """
    if not doc:
        return {"live": None, "state": UNVERIFIABLE, "no_worktree": False,
                "reasons": [REASON_UNMEASURABLE + ":ts_missing"]}
    try:
        if cases is None:
            cases = _doc_cases(doc)
        return {"live": resolve(doc, cases, memo=memo), "state": None, "reasons": [],
                "no_worktree": False}
    except SourceNotMeasured:
        return {"live": None, "state": UNCHECKED, "reasons": [REASON_NOT_MEASURED],
                "no_worktree": False}
    except BasisUnverifiable as exc:
        return {"live": None, "state": UNVERIFIABLE, "reasons": [str(exc)],
                "no_worktree": exc.code == NO_WORKTREE}
    except Exception as exc:  # noqa: BLE001 -- a source that cannot be judged is unverifiable
        reason = REASON_UNMEASURABLE + ":" + (
            (str(exc).split(":", 1)[0] if isinstance(exc, (ValueError, TypeError)) else "")
            or type(exc).__name__)
        return {"live": None, "state": UNVERIFIABLE, "reasons": [reason], "no_worktree": False}


def run_live_state(doc: dict | None, basis: dict | None, cases: list[dict] | None = None, *,
                   memo: bool = False) -> dict:
    """Compare an attempt execution with its live source, without trusting a saved path.

    The group baseline is captured before execution. If the group changes, judge that
    source (including a completed integration); otherwise judge the bound attempt.
    Both sources are freshly measured on decision paths. Lost bindings fail closed.
    """
    state = live_state(doc, cases, memo=memo)
    binding = (basis or {}).get("binding") or {}
    if not binding.get("execution_token_id") or not doc:
        return state
    live_id = (state.get("live") or {}).get("basis_id")
    if not live_id or live_id != binding.get("group_basis_id"):
        # A real group edit (the tested bytes reaching it included) or an unavailable measurement is not ignored.
        return state
    # The Group is still the baseline. ``held``: the run's Basis is that baseline (its attempt's tree held the Group's
    # own bytes) -- valid while the attempt is active, but once it ended the commit it left is judged all the same.
    held = live_id == basis.get("basis_id")
    from flowgate.flow.graph.ports import graph_source_hooks
    try:
        # the attempt's tree while it is active, the commit it left once it ended (a TS spec run; a scenario case
        # run of an ended attempt is never compared with a source, ``case_verdict``)
        root = _attempt_source(doc, binding, graph_source_hooks.judged_source, project=True, ended_only=held)
    except Exception:  # noqa: BLE001 -- a lost attempt binding fails closed unless the Group already holds the run
        return state if held else {"live": None, "state": UNVERIFIABLE, "reasons": [_EXECUTION_SOURCE_UNAVAILABLE],
                                   "no_worktree": False}
    if root is None:  # only ``held``: the attempt has not ended
        return state
    try:
        live = resolve(doc, cases if cases is not None else _doc_cases(doc), memo=memo, source=root)
        return {"live": live, "state": None, "reasons": [], "no_worktree": False}
    except SourceNotMeasured:
        return {"live": None, "state": UNCHECKED, "reasons": [REASON_NOT_MEASURED],
                "no_worktree": False}
    except Exception:  # noqa: BLE001 -- a source that cannot be measured fails closed
        return {"live": None, "state": UNVERIFIABLE, "reasons": [_EXECUTION_SOURCE_UNAVAILABLE],
                "no_worktree": False}


def judge(basis: dict | None, state: dict) -> dict:
    """Basis Verdict of one record's Basis against a ``live_state`` (valid/stale/...)."""
    live = state["live"]
    if basis and outdated(basis):
        return _judged(STALE, [REASON_BASIS_OUTDATED], basis, live)
    if live is None:
        if basis is None and state["no_worktree"]:
            # No Group worktree to measure: a record made without a Basis stands as recorded.
            return _judged(VALID, [], None)
        return _judged(state["state"], state["reasons"], basis)
    if not basis:
        return _judged(STALE, [REASON_BASIS_MISSING], None, live)
    if live["basis_id"] == basis.get("basis_id"):
        return _judged(VALID, [], basis, live)
    return _judged(STALE, _stale_reasons(basis, live), basis, live)


def verdict(doc: dict | None, basis: dict | None, cases: list[dict] | None = None, *,
            memo: bool = False) -> dict:
    """Basis Verdict: is ``basis`` (the Basis a run executed or a result was recorded
    under) the Basis the live source has now? valid / stale / unverifiable, and on display
    paths (``memo``) also unchecked. An outdated Basis is stale without measuring."""
    if basis and outdated(basis):
        return _judged(STALE, [REASON_BASIS_OUTDATED], basis)
    return judge(basis, run_live_state(doc, basis, cases, memo=memo))


def verdict_error(judged: dict, http_error, **context):
    """409 basis_stale / basis_unavailable for a non-valid verdict, else None."""
    if judged["state"] == VALID:
        return None
    code = "basis_stale" if judged["state"] == STALE else "basis_unavailable"
    return http_error(409, code, basis_state=judged["state"], reasons=judged["reasons"],
                      basis_id=judged["basis_id"], live_basis_id=judged["live_basis_id"],
                      **context)


def source_identity(basis: dict | None) -> dict:
    """The executed-source identity a result row records (server authority)."""
    basis = basis or {}
    source, binding = basis.get("source") or {}, basis.get("binding") or {}
    identity = {
        "kind": source.get("kind"), "basis_id": basis.get("basis_id"),
        "content_fingerprint": source.get("content_fingerprint"),
        "exclusion_policy_version": source.get("exclusion_policy_version"),
        "git_revision": binding.get("git_revision") or source.get("git_revision"),
        "tree": source.get("tree"),
    }
    return {key: value for key, value in identity.items() if value not in (None, "")}


def source_summary(basis: dict | None) -> dict:
    """Display fields of an execution Basis: what the run executed."""
    basis = basis or {}
    source, binding = basis.get("source") or {}, basis.get("binding") or {}
    fingerprint = source.get("content_fingerprint") or ""
    measured_at = binding.get("measured_at") or binding.get("captured_at")
    return {"kind": source.get("kind"), "fingerprint_prefix": fingerprint[:12] or None,
            "measured_at": measured_at, "captured_at": measured_at,
            "source_dirty": binding.get("source_dirty"),
            "git_revision": binding.get("git_revision"), "run_id": binding.get("run_id")}


def asset_manifest(doc: dict, cases: list[dict]) -> list[dict]:
    """The TS's test assets with their current on-disk hashes (asset API).

    Authority is the approved specification (automation_ref / test_assets), checked with
    the Test Asset Policy; only those few files are read, never the whole source.
    """
    root = source_root(doc)
    manifest = []
    for path, role in sorted(_roles(cases).items()):
        kind = asset_kind(path)
        content_hash = None
        if kind is not None:
            try:
                content_hash = hashlib.sha256(safe_asset_file(root, path).read_bytes()).hexdigest()
            except (ValueError, OSError):
                content_hash = None
        manifest.append({"path": path, "content_hash": content_hash, "role": role, "kind": kind})
    return manifest


def metadata_without_basis(doc: dict) -> str:
    """TS approval leaves no Basis -- the next run measures one.

    A Basis an earlier approval or run stored moves to ``superseded_test_basis`` (kept
    for audit) and is never judged again.
    """
    try:
        meta = json.loads(doc.get("meta") or "{}")
    except (TypeError, ValueError):
        meta = {}
    if not isinstance(meta, dict):
        meta = {}
    previous = meta.pop("test_basis", None)
    if previous:
        meta["superseded_test_basis"] = previous
    return json.dumps(meta, ensure_ascii=False)
