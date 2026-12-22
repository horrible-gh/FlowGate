"""Storage path pattern definitions.

Calculates the project document root and module/group/subgroup/document
folder paths.
"""
from __future__ import annotations

import logging
import os
import re
from pathlib import Path
from typing import Literal, Optional

from flowgate.infra.git.branch_namespace import FG_BRANCH_PREFIX

_log = logging.getLogger(__name__)


def _sanitize_part(s: str) -> str:
    """Normalize a filesystem path segment (only Korean/Latin/digits/underscore/hyphen allowed)."""
    return re.sub(r"[^\w\-]", "_", s, flags=re.UNICODE) or "_"


def default_storage_root() -> Path:
    """Return the default storage root relative to the server's working directory."""
    return Path.cwd() / "storage"


def _project_override_root(project_id: Optional[str]) -> Optional[Path]:
    """Read the storage_root_override value from project settings.

    Returns None on failure. Uses lazy import to avoid circular imports with
    config/db modules.
    """
    override = _project_override_value(project_id)
    return Path(override) if override else None


def _project_override_value(project_id: Optional[str]) -> Optional[str]:
    """Stored storage_root_override, stripped; None when unset, blank, or unreadable."""
    if not project_id:
        return None
    try:
        from flowgate.workspace.project.repository import projects as _proj  # lazy
    except Exception:
        return None
    try:
        settings = _proj.get_settings(project_id)
    except Exception:
        return None
    if not settings:
        return None
    override = (settings.get("storage_root_override") or "").strip()
    return override or None


def _system_storage_root() -> Optional[Path]:
    """Read the system_settings.storage_root value.

    Returns None on failure. Uses lazy import to avoid circular imports.
    """
    value = _system_storage_root_value()
    return Path(value) if value else None


def _system_storage_root_value() -> Optional[str]:
    """Stored system_settings.storage_root, stripped; None when missing, blank, or unreadable."""
    try:
        from flowgate.account.settings.repository import system_settings as _sys  # lazy
    except Exception:
        return None
    try:
        value = _sys.get_value("storage_root")
    except Exception:
        return None
    if not value:
        return None
    return value.strip() or None


def resolve_storage_root(project_id: Optional[str] = None) -> tuple[Path, str]:
    """Return ``(root, source)`` by the storage root priority.

    A thin view over _resolve_storage_root(), the single resolution behind
    get_storage_root(), describe_storage_root() and get_storage_root_info().
    ``source`` is one of ``env``, ``project_override``, ``system_setting`` or
    ``default``.
    """
    root, source, _, _ = _resolve_storage_root(project_id)
    return root, _DESCRIBE_SOURCE[source]


def describe_storage_root(project_id: Optional[str] = None) -> dict:
    """Stored vs effective storage root for settings screens.

    ``configured_value`` is the stored system_settings.storage_root and
    ``project_override`` the stored project storage_root_override; both are
    None (never "") when unset, so a client cannot mistake "unset" for a path.
    ``effective_value``/``effective_source`` come from resolve_storage_root(),
    the same resolution every storage path uses. A project override shadowed by
    FLOWGATE_STORAGE_DIR is still reported, with ``env_override`` true.
    """
    root, source = resolve_storage_root(project_id)
    return {
        "project_id": project_id,
        "configured_value": _system_storage_root_value(),
        "project_override": _project_override_value(project_id),
        "effective_value": str(root),
        "effective_source": source,
        "env_override": source == "env",
    }


StorageRootSource = Literal["environment", "project", "system", "default"]


def _resolve_storage_root(
    project_id: Optional[str] = None,
    *,
    include_shadowed: bool = False,
) -> tuple[Path, StorageRootSource, Optional[Path], Optional[Path]]:
    """Resolve the effective root and, when requested, shadowed configured values."""
    env_value = os.environ.get("FLOWGATE_STORAGE_DIR", "").strip()
    env_root = Path(env_value) if env_value else None
    project_root: Optional[Path] = None
    system_root: Optional[Path] = None

    # Preserve get_storage_root()'s short-circuiting: lower-priority database
    # settings are only read when needed, unless a caller explicitly needs the
    # complete configured/effective contract.
    if env_root is None or include_shadowed:
        project_root = _project_override_root(project_id)
    if (env_root is None and project_root is None) or include_shadowed:
        system_root = _system_storage_root()

    if env_root is not None:
        return env_root, "environment", project_root, system_root
    if project_root is not None:
        return project_root, "project", project_root, system_root
    if system_root is not None:
        return system_root, "system", project_root, system_root
    return default_storage_root(), "default", project_root, system_root


# describe_storage_root()/resolve_storage_root() source names for each
# _resolve_storage_root() source.
_DESCRIBE_SOURCE: dict[str, str] = {
    "environment": "env",
    "project": "project_override",
    "system": "system_setting",
    "default": "default",
}


def get_storage_root(
    project_id: Optional[str] = None,
    create: bool = False,
) -> Path:
    """Return the storage root path by priority.

    ① FLOWGATE_STORAGE_DIR environment variable
    ② project_settings.storage_root_override (when project_id is given)
    ③ system_settings.storage_root
    ④ default_storage_root()
    """
    root, _, _, _ = _resolve_storage_root(project_id)
    if create:
        root.mkdir(parents=True, exist_ok=True)
    return root


def get_storage_root_info(project_id: Optional[str] = None) -> dict[str, object]:
    """Return the additive configured/effective/source contract for settings UI."""
    root, source, project_root, system_root = _resolve_storage_root(
        project_id, include_shadowed=True
    )
    return {
        "project_id": project_id,
        "configured": {
            "system": str(system_root) if system_root is not None else None,
            "project": str(project_root) if project_root is not None else None,
        },
        "effective": str(root),
        "source": source,
        "overrides": {
            "environment": source == "environment",
            "project": project_root is not None,
        },
    }


def _slugify_project_name(name: str) -> str:
    """Convert a project name to a directory-safe slug, preserving Korean/Unicode."""
    slug = name.strip()
    slug = re.sub(r"\s+", "_", slug)
    slug = re.sub(r"[^\w\-]", "", slug, flags=re.UNICODE)
    slug = slug.strip("_-")
    return slug


def project_dir_name(project_id: str) -> str:
    """Project directory name = sanitized project_id."""
    if not project_id:
        return project_id
    return _sanitize_part(project_id)


# Flow and line branches are kept apart from the other branches under ``src/<project>/``. The Git branch names
# themselves do not change (``flowgate.infra.git.worktree.service`` names them); only their folders follow this rule.
_FG_FLOW_PREFIX = FG_BRANCH_PREFIX + "flow/"
_FG_LINE_PREFIX = FG_BRANCH_PREFIX + "line/"
# A Flow branch named before ``fg/`` (``<project>_<module>_<number>``) and its lines (``<that name>_<NN>``), told by
# the name alone. The part before the number is kept whole.
_LEGACY_FLOW_RE = re.compile(r"([^/]+)_([0-9]{4,})")
_LEGACY_LINE_RE = re.compile(r"([^/]+)_([0-9]{4,})_([0-9]{2})")


def _src_branch_dir(branch: str) -> Path:
    """The folder of ``branch`` relative to ``{storage_root}/src/{project_name}/``.

    - ``fg/flow/<module>/<number>``          → ``flows/<module>/<number>/flow``
    - ``fg/line/<module>/<number>/<NN>``     → ``flows/<module>/<number>/line/<NN>``
    - ``<prefix>_<number>`` (older Flow)     → ``flows/<prefix>/<number>/flow``
    - ``<prefix>_<number>_<NN>`` (older line) → ``flows/<prefix>/<number>/line/<NN>``
    - any other name (an ``fg/flow/`` or ``fg/line/`` name of another shape too) → ``branches/<branch>``

    ``<number>`` of an older name has 4 or more digits and ``<NN>`` exactly 2; an older name has no ``/``.
    """
    parts = branch.split("/")
    if branch.startswith(_FG_FLOW_PREFIX) and len(parts) == 4 and all(parts):
        return Path("flows", parts[2], parts[3], "flow")
    if branch.startswith(_FG_LINE_PREFIX) and len(parts) == 5 and all(parts):
        return Path("flows", parts[2], parts[3], "line", parts[4])
    line = _LEGACY_LINE_RE.fullmatch(branch)
    if line:
        return Path("flows", line.group(1), line.group(2), "line", line.group(3))
    flow = _LEGACY_FLOW_RE.fullmatch(branch)
    if flow:
        return Path("flows", flow.group(1), flow.group(2), "flow")
    return Path("branches") / branch


def src_root(project_name: str, branch: str = 'main') -> Path:
    """Source exploration root path of ``branch``: its checkout or worktree.

    ``{storage_root}/src/{project_name}/`` + ``_src_branch_dir(branch)``:
    a Flow or line branch under ``flows/<module>/<number>/`` (``flow`` or ``line/<NN>``),
    every other branch under ``branches/<branch>`` (e.g. ``branches/main``, ``branches/feature/v0.2.0``).
    """
    return get_storage_root() / 'src' / project_name / _src_branch_dir(branch)


# System setting ``flow_work_dir``: the ``work`` folder a Flow branch and its line branches share. The value names the
# ``work`` folder itself (``test/flow``, ``test/line/<NN>``, ... below it are not part of the setting). A blank or
# missing value means DEFAULT_FLOW_WORK_DIR. The ``flow/`` and ``line/<NN>`` worktrees stay where src_root() puts them.
FLOW_WORK_DIR_KEY = "flow_work_dir"
DEFAULT_FLOW_WORK_DIR = "${FLOWGATE_STORAGE_ROOT}/${FLOWGATE_FLOWS_BASE}/${FLOWGATE_GROUP}/${FLOWGATE_FLOW_NUMBER}/work"
FLOW_WORK_DIR_VARIABLES = ("FLOWGATE_STORAGE_ROOT", "FLOWGATE_FLOWS_BASE", "FLOWGATE_GROUP", "FLOWGATE_FLOW_NUMBER")
_FLOW_WORK_VAR_RE = re.compile(r"\$\{(" + "|".join(FLOW_WORK_DIR_VARIABLES) + r")\}")


def flow_of_branch(branch: str) -> Optional[tuple[str, str]]:
    """``(module, number)`` of a Flow or line branch, by the same rule as ``_src_branch_dir``; None for any other branch.

    A line branch answers with its Flow's module and number, so a Flow and its lines resolve to the same Flow.
    """
    folder = _src_branch_dir(branch).parts
    if len(folder) < 3 or folder[0] != "flows":
        return None
    return folder[1], folder[2]


def _flow_work_dir_value() -> Optional[str]:
    """Stored system_settings.flow_work_dir, stripped; None when missing, blank, or unreadable."""
    try:
        from flowgate.account.settings.repository import system_settings as _sys  # lazy
    except Exception:
        return None
    try:
        value = _sys.get_value(FLOW_WORK_DIR_KEY)
    except Exception:
        return None
    return (value or "").strip() or None


def expand_flow_work_dir(template: str, project_name: str, module: str, number: str) -> Path:
    """``template`` with each ``${FLOWGATE_...}`` variable of FLOW_WORK_DIR_VARIABLES replaced; other text is kept.

    - ``FLOWGATE_STORAGE_ROOT``: get_storage_root()
    - ``FLOWGATE_FLOWS_BASE``: ``src/{project_name}/flows``
    - ``FLOWGATE_GROUP``: the Flow's module (e.g. ``v02test``)
    - ``FLOWGATE_FLOW_NUMBER``: the Flow's number (e.g. ``0186``)
    """
    def value(name: str) -> str:
        if name == "FLOWGATE_STORAGE_ROOT":
            return str(get_storage_root())
        if name == "FLOWGATE_FLOWS_BASE":
            return f"src/{project_name}/flows"
        if name == "FLOWGATE_GROUP":
            return module
        return number

    return Path(_FLOW_WORK_VAR_RE.sub(lambda match: value(match.group(1)), template))


def flow_work_dir_template() -> str:
    """The ``flow_work_dir`` value in force, variables not yet replaced: the setting, or DEFAULT_FLOW_WORK_DIR."""
    return _flow_work_dir_value() or DEFAULT_FLOW_WORK_DIR


def flow_work_dir(project_name: str, branch: str) -> Optional[Path]:
    """The ``work`` folder of the Flow that ``branch`` belongs to; None when ``branch`` is not a Flow or line branch.

    The system setting ``flow_work_dir`` with its variables replaced (expand_flow_work_dir), or
    DEFAULT_FLOW_WORK_DIR when the setting is blank or missing — by default
    ``{storage_root}/src/{project_name}/flows/<module>/<number>/work``, next to the ``flow`` and ``line`` worktrees.
    A Flow branch and its line branches get the same folder. Nothing is created on disk.
    """
    flow = flow_of_branch(branch)
    if flow is None:
        return None
    module, number = flow
    return expand_flow_work_dir(flow_work_dir_template(), project_name, module, number)


def _group_worktree_on_disk(
    project_id: Optional[str], group_id: Optional[str]
) -> Optional[Path]:
    """The group's branch worktree path when it physically exists, else None.

    (structural fix for the regression): recovery used by
    resolve_project_src_root / classify_src_root when the git ledger's
    worktree_registered flag has been cleared — merge/push cleanup resets it to
    0 (git_integration.unregister_worktree), which is what silently dropped every
    post-merge / in-flight re-run to the base(main) tree. The flag gates
    slot *accounting*, not which tree the runner must read: while the group's branch
    worktree is still on disk it stays authoritative, so a fix-verification suite is
    checked against the tree that actually holds the fix. Mirrors the gates of
    git_service.effective_src_root_ex (integration on, state, branch, project
    name, directory present) EXCEPT the registration flag. Pure lookup — never
    raises; a genuinely pruned directory returns None so the caller still falls back.

    "present" additionally requires the worktree's `.git` link. A
    teardown interrupted mid-delete leaves the directory standing with its link and
    most of its files gone, and that corpse must not be recovered as authoritative.
    """
    if not project_id or not group_id:
        return None
    try:
        from flowgate.delivery.gate.merge import review as git_service  # lazy — import cycle

        cfg = git_service.db_git.get_config(project_id)
        if cfg is None or not cfg.get("enabled"):
            return None
        state = git_service.db_git.get_state(group_id)
        if not state:
            return None
        branch = (state.get("branch") or "").strip()
        if not branch:
            return None
        project_name = git_service._project_name(project_id)
        if not project_name:
            return None
        wt = src_root(project_name, branch)
        # "still on disk" has to mean a real tree, not a directory
        # that happens to exist. An interrupted `worktree remove` leaves the path
        # in place minus its `.git` link and most of its content, and recovering
        # ONTO that corpse is worse than the fallback this guard was written to
        # avoid — the suite runs against a tree missing the modules under test.
        if wt.is_dir() and git_service._worktree_link_ok(wt):
            return wt.resolve()
    except Exception:
        _log.warning(
            "on-disk worktree recovery failed for group %s", group_id, exc_info=True
        )
    return None


def resolve_project_src_root(
    project_id: Optional[str],
    fallback_branch: str = "main",
    group_id: Optional[str] = None,
) -> Optional[Path]:
    """Resolve a project's source mirror root from its *project_id*.

    ``src_root()`` takes the human-facing project_name, so callers holding only
    a project_id must translate through the projects table and take the branch
    from project settings (falling back to *fallback_branch*). Passing a
    project_id straight into ``src_root()`` resolves a nonexistent directory
    whenever project_id != project_name.
    Returns None when the project row or its name is missing.

    when *group_id* is given and the project is git-integrated with a
    registered worktree for that group, the group worktree path wins.
    Every other case — no group, no config, disabled, missing worktree —
    falls back to the ordinary project-branch folder below (fallback first).
    """
    if not project_id:
        return None
    if group_id:
        try:
            from flowgate.delivery.gate.merge import review as git_service  # lazy — import cycle

            wt = git_service.effective_src_root(project_id, group_id)
            if wt is not None:
                return wt
        except Exception:
            # B: worktree resolution must never break the fallback
            # path — but swallowing it silently made a git-integrated group run in
            # base(main) with no trace anywhere. Fall back loudly.
            _log.warning(
                "worktree resolution failed for group %s (project %s) — falling back "
                "to the base project-branch tree",
                group_id,
                project_id,
                exc_info=True,
            )
        # (structural fix for the regression / the review): effective_src_root
        # returns None once the ledger's worktree_registered flag is cleared (merge/
        # push cleanup), which used to drop the run to the base(main) tree even while
        # the group's branch worktree was still on disk — so a fix-verification suite
        # ran against a tree lacking the very fix it verifies. Recover the on-disk
        # branch worktree before falling back; a pruned directory — or one left
        # broken by an interrupted teardown — falls through.
        recovered = _group_worktree_on_disk(project_id, group_id)
        if recovered is not None:
            _log.info(
                "resolve_project_src_root: group %s using on-disk worktree %s despite "
                "cleared registration ledger (post-merge recovery)",
                group_id,
                recovered,
            )
            return recovered
    try:
        from flowgate.workspace.project.repository import projects as _proj  # lazy — import cycle
    except Exception:
        return None
    try:
        row = _proj.get_by_id(project_id)
    except Exception:
        return None
    project_name = (row.get("project_name") or "").strip() if row else ""
    if not project_name:
        return None
    branch = (fallback_branch or "main").strip() or "main"
    try:
        settings = _proj.get_settings(project_id)
    except Exception:
        settings = None
    if settings:
        configured = (settings.get("branch") or "").strip()
        if configured:
            branch = configured
    return src_root(project_name, branch).resolve()


def classify_src_root(
    project_id: Optional[str],
    group_id: Optional[str],
    root: Optional[Path],
) -> str:
    """Classify an *already resolved* src root into a ``SRC_ROOT_*`` kind.

    callers persist and display the root they actually used, so
    a "the tests ran in main" report becomes checkable instead of arguable. Kind is
    ``git_service.SRC_ROOT_WORKTREE`` when *root* is the group's worktree, else the
    ``SRC_ROOT_*`` reason the worktree was skipped.

    Deliberately classifies the root it is *given* rather than re-deriving it: when
    the two disagree (a test double, a caller that resolved elsewhere) the answer is
    ``"unknown"``, never a confident lie. Never raises — bookkeeping must not be able
    to fail a run.
    """
    if root is None:
        return "unknown"
    try:
        from flowgate.delivery.gate.merge import review as git_service  # lazy — import cycle

        wt, reason = git_service.effective_src_root_ex(project_id, group_id)
        if wt is not None:
            return reason if Path(root).resolve(strict=False) == wt else "unknown"
        # effective_src_root_ex still reports the ledger fallback reason
        # (e.g. worktree_unregistered after merge/cleanup) even though the run may have
        # executed in the group's on-disk branch worktree via the recovery above.
        # Classify by the root ACTUALLY used so the TSR reads "worktree", not the
        # stale ledger reason.
        recovered = _group_worktree_on_disk(project_id, group_id)
        if recovered is not None and Path(root).resolve(strict=False) == recovered:
            return git_service.SRC_ROOT_WORKTREE
        return reason
    except Exception:
        _log.warning(
            "src_root classification failed for group %s", group_id, exc_info=True
        )
        return "unknown"


def project_root(
    project_id: str,
    storage_root: Optional[Path] = None,
    *,
    branch: str = "main",
) -> Path:
    """Project document root path.

    {storage_root}/documents/{project_name_slug}/{branch}/
    """
    root = storage_root or get_storage_root(project_id)
    return root / "documents" / project_dir_name(project_id) / branch


def module_path(
    project_id: str,
    module: str = "none",
    storage_root: Optional[Path] = None,
    *,
    branch: str = "main",
) -> Path:
    """Module folder path.

    {project_root}/{module}/
    """
    return project_root(project_id, storage_root, branch=branch) / (module or "none")


def group_dir_name(group_id: str) -> str:
    """Group directory name = sanitized last segment (group_num) of group_id."""
    if not group_id:
        return group_id
    if "." in group_id:
        return _sanitize_part(group_id.rsplit(".", 1)[-1])
    if "-" in group_id:
        return _sanitize_part(group_id.rsplit("-", 1)[-1])
    return _sanitize_part(group_id)


def group_path(
    project_id: str,
    group_code: str,
    storage_root: Optional[Path] = None,
    module: str = "none",
    *,
    branch: str = "main",
) -> Path:
    """Group folder path.

    {project_root}/{module}/{group_seq}/
    """
    return module_path(project_id, module, storage_root, branch=branch) / group_dir_name(group_code)


def subgroup_path(
    project_id: str,
    group_code: str,
    subgroup_code: str,
    storage_root: Optional[Path] = None,
    module: str = "none",
    *,
    branch: str = "main",
) -> Path:
    """Subgroup folder path.

    {project_root}/{module}/{group_seq}/{subgroup_seq}/
    """
    return group_path(project_id, group_code, storage_root, module, branch=branch) / group_dir_name(subgroup_code)


def document_path(
    project_id: str,
    group_code: str,
    doc_code: str,
    filename: str,
    subgroup_code: Optional[str] = None,
    storage_root: Optional[Path] = None,
    module: str = "none",
    *,
    branch: str = "main",
) -> Path:
    """Document file path.

    With subgroup:    {project_root}/{module}/{group_code}/{subgroup_code}/{doc_code}_{filename}
    Without subgroup: {project_root}/{module}/{group_code}/{doc_code}_{filename}
    """
    if subgroup_code:
        base = subgroup_path(project_id, group_code, subgroup_code, storage_root, module, branch=branch)
    else:
         base = group_path(project_id, group_code, storage_root, module, branch=branch)
    return base / f"{doc_code}_{filename}"


# ── Storage-relative path persistence ──────────────
# Single source of truth: writers persist storage-root-relative POSIX paths,
# readers resolve them back through resolve_storage_path(). This makes path
# columns invariant across host/OS migration (the the regression root cause: Windows
# absolute paths like ``E:\...`` were stored verbatim and broke on Linux).
# These two functions absorb the legacy resolve variants
# (documents._document_file_path, document_routes._fallback_file_path).

_DRIVE_RE = re.compile(r"^[A-Za-z]:")


def _is_relative_to(path: Path, base: Path) -> bool:
    try:
        path.relative_to(base)
        return True
    except ValueError:
        return False


# Originals of existing TV/TVR documents stay under this repository folder, outside the storage root.
_REPORT_ORIGINALS_BASE = Path(__file__).resolve().parents[4] / "_documents" / "FlowGate"


def report_original_dirs() -> tuple[Path, Path]:
    """The folders holding the originals of existing TV/TVR documents: current, then archived."""
    return (_REPORT_ORIGINALS_BASE / "90_test_reports",
            _REPORT_ORIGINALS_BASE / "98_archive" / "90_test_reports")


def _allowed_roots(project_id: Optional[str] = None) -> list[Path]:
    """Filesystem jail: storage root, the TV/TVR original folders and the special storage subtrees.

    Lazy-imports db to avoid a circular import (db/__init__ imports this module
    at load time). Mirrors the allow-list previously inlined in
    documents._document_file_path.
    """
    roots = [get_storage_root(project_id).resolve()]
    roots.extend(folder.resolve() for folder in report_original_dirs())
    try:
        from flowgate.infra import db  # lazy — avoid import cycle
        for attr in (
            "STORAGE_DIR",
            "DESIGN_REOPEN_DIR",
        ):
            val = getattr(db, attr, None)
            if val:
                roots.append(Path(val).resolve())
    except Exception:
        pass
    return roots


def _within_allowed_roots(path: Path, project_id: Optional[str] = None) -> bool:
    resolved = path.resolve(strict=False)
    return any(
        resolved == root or _is_relative_to(resolved, root)
        for root in _allowed_roots(project_id)
    )


def within_allowed_roots(path: Path, project_id: Optional[str] = None) -> bool:
    """Public wrapper over ``_within_allowed_roots`` — the storage filesystem jail.

    settled directive 5: the predicate itself is private, and the
    document-attachment paths need exactly this judgement. Importing a
    private name across modules would make the reuse boundary invisible, so the boundary is
    named here instead. Same behaviour, no second copy of the rule.
    """
    return _within_allowed_roots(path, project_id)


def to_storage_relative(abs_path, project_id: Optional[str] = None) -> str:
    """Write helper → storage-root-relative POSIX path for DB persistence.

    Idempotent: a value that is already relative is returned normalized (so this
    can never double-relativize a path that was loaded from the DB). Absolute
    paths outside the storage root are preserved as POSIX with a warning — this
    should not happen for managed files.
    """
    raw = str(abs_path).replace("\\", "/")
    p_in = Path(abs_path)
    # Already storage-relative (no leading slash, no drive letter) → no-op.
    if not p_in.is_absolute() and not _DRIVE_RE.match(raw):
        return Path(raw).as_posix()
    root = get_storage_root(project_id).resolve()
    p = p_in.resolve(strict=False)
    try:
        return p.relative_to(root).as_posix()
    except ValueError:
        _log.warning("path outside storage root: %s (root=%s)", p, root)
        return p.as_posix()


def _apply_branch_segment(stored: str, branch: str) -> Optional[str]:
    """Insert or remove the branch segment after ``/documents/<project>/``.

    Absorbs document_routes._fallback_file_path: handles paths that predate (or
    double-count) the branch directory level.
    """
    if not stored or not branch:
        return None
    norm = stored.replace("\\", "/")
    # Match an optional prefix, the documents/<project>/ segment, then the rest.
    # Works for both canonical relative ("documents/<proj>/...") and legacy
    # absolute ("/home/.../documents/<proj>/...") forms.
    m = re.search(r"(.*?)(documents/[^/]+/)(.*)", norm)
    if not m:
        return None
    prefix, doc_seg, after_project = m.group(1), m.group(2), m.group(3)
    if not after_project:
        return None
    first_seg = after_project.split("/")[0]
    if first_seg == branch:
        rest = "/".join(after_project.split("/")[1:])
        return prefix + doc_seg + rest
    return prefix + doc_seg + branch + "/" + after_project


def resolve_storage_path(
    stored: str,
    project_id: Optional[str] = None,
    branch: str = "main",
) -> Optional[Path]:
    """Read helper → resolve a stored file path to a real, jailed Path, or None.

    Handles, in order:
      ① legacy ``/storage/...`` prefix (old process_service form),
      ② legacy absolute path (POSIX or ``C:`` Windows drive),
      ③ canonical storage-relative path (the new standard),
      ④ branch-segment drift (absorbs _fallback_file_path).
    Returns None when nothing resolves to a file inside the allowed roots.
    """
    return locate_storage_path(stored, project_id, branch)[0]


def locate_storage_path(stored: str, project_id: Optional[str] = None, branch: str = "main"):
    """Return (path, state), preserving the legacy resolver's candidate order."""
    any_inside = False
    for candidate, inside in storage_path_candidates(stored, project_id, branch):
        if inside:
            any_inside = True
            if candidate.is_file():
                return candidate, "readable"
    return None, "file_not_found" if any_inside else "path_unresolved"


def storage_path_candidates(stored: str, project_id: Optional[str] = None, branch: str = "main"):
    """Yield (resolved path, inside allowed roots) in the existing reader's order.

    Identity checks also need candidates outside the read jail. Keep this lazy so
    a successful primary read never evaluates the fallback or changes its result.
    """
    if not stored:
        return
    root = get_storage_root(project_id).resolve()
    for cand in storage_candidate_paths(stored, root, branch):
        yield cand, _within_allowed_roots(cand, project_id)


def _resolve_path(path: Path) -> Path:
    return path.resolve(strict=False)


def storage_candidate_paths(stored: str, root: Path, branch: str = "main", resolve=_resolve_path):
    """The resolved paths ``storage_path_candidates`` yields, against an already resolved storage ``root``.

    a caller that walks every document row (the card document write gate) resolves
    each project's root once for the walk instead of reading the storage settings per row, and asks the jail
    only about a row it matched. Same paths, same order, same laziness as ``storage_path_candidates``.
    ``resolve`` (default ``Path.resolve(strict=False)``) lets such a walk share work between rows
    (``memo_resolver``).
    """
    if not stored:
        return
    s = stored.strip().replace("\\", "/")
    if s.startswith("/storage/"):
        cand = root / s[len("/storage/"):]
    elif Path(s).is_absolute() or _DRIVE_RE.match(s):
        cand = Path(s)
    else:
        cand = root / s
    yield resolve(cand)
    fb = _apply_branch_segment(s, branch)
    if fb:
        yield resolve(Path(fb) if (Path(fb).is_absolute() or _DRIVE_RE.match(fb)) else root / fb)


def memo_resolver():
    """A ``Path.resolve(strict=False)`` for one walk over many paths that share their directories.

    (measured on a 9,106-row store on Windows): resolving every candidate of every
    document row was ~75 % of a write gate walk (18k realpath calls, several filesystem calls each), and a walk
    runs several times per document creation, so a chat create took ~17 s and a placed card's draft save ~34 s
    — beyond the GUI's 30 s. Each distinct parent directory is now resolved once per walk and the file name is
    joined to it; the name's directory entry (one listing per directory) says whether the name is itself a link,
    and then — or for a name the join cannot keep as is ('.', '..', a trailing dot / space) — the path is resolved
    in full, exactly as before. Paths compare by ``os.path.normcase``, so the name's on-disk case does not matter.
    """
    parents: dict = {}
    listings: dict = {}

    def links_in(directory: Path) -> set:
        found = listings.get(directory)
        if found is None:
            found = set()
            try:
                with os.scandir(directory) as entries:
                    for entry in entries:
                        if entry.is_symlink() or getattr(entry, "is_junction", lambda: False)():
                            found.add(os.path.normcase(entry.name))
            except OSError:
                pass  # missing / unreadable directory: nothing in it is a link we could follow
            listings[directory] = found
        return found

    def resolve(path: Path) -> Path:
        name = path.name
        if not name or name in (".", "..") or name[-1] in ". ":
            return path.resolve(strict=False)
        parent = parents.get(path.parent)
        if parent is None:
            parent = parents[path.parent] = path.parent.resolve(strict=False)
        if os.path.normcase(name) in links_in(parent):
            return path.resolve(strict=False)
        return parent / name

    return resolve



def resolve_storage_dir(stored: str, project_id: Optional[str] = None) -> Optional[Path]:
    """Resolve a stored *directory* path (e.g. tokens.scratch_dir) to an absolute Path.

    Directory analogue of resolve_storage_path: no ``is_file`` check and it
    tolerates a not-yet-created directory. Relative values join the storage root;
    legacy absolute values pass through. Used so consumers that need a usable OS
    path (the doc_path security jail, worker scratch staging) keep working after
    the column is stored relative.
    """
    if not stored:
        return None
    s = stored.strip().replace("\\", "/")
    if Path(s).is_absolute() or _DRIVE_RE.match(s):
        return Path(s).resolve(strict=False)
    root = get_storage_root(project_id).resolve()
    return (root / s).resolve(strict=False)
