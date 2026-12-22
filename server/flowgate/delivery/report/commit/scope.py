"""TR work-scope check.

Catches, at TR submission time, the accident of an AI worker working somewhere other than
its assigned worktree (usually the origin repo, main). It reads the self-declared changed-
files section of the TR body and compares it with what the server actually observed inside

the worktree assigned to that group. Two design principles:

* **It never infers a culprit.** The check runs only inside this task's worktree, so
  another worker polluting the origin repo cannot affect this task's verdict.
* **The self-declaration is not trusted; it is used as the thing to compare against.**

The body carries only repo-relative paths,
so the body alone cannot say whether ``server/a.py`` was edited on main or in the worktree.
TRV-002 therefore covers only format violations whose **notation itself confesses** being
out of scope (absolute paths, ``..``). A relative path edited elsewhere is not found in the
assigned worktree and so is caught by TRV-003 (declared but unconfirmed). Real blocking of
location violations therefore takes effect at the enforce stage.

The check runs before a document number is reserved. Storage depends on the verdict.

* Pass/warn — stored in the created TR's ``documents.meta['tr_scope']`` and read from
  the document detail (only possible when a document exists).
* Reject — with no document, it is left in ``events`` as an ``action_code='tr_scope_rejected'``
  event. It attaches to the group timeline, so "how often and why" stays queryable afterwards.

Adding no new table is deliberate: what must be recorded is a per-group time-series fact,
``events`` already has that shape, and nothing in this requirement justifies one more
migration across three dialects.
"""
from __future__ import annotations

import json
import re
from typing import Iterable, Optional

from flowgate.delivery.gate.repository import git_integration as db_git
from flowgate.delivery.gate.merge import review as git_service
# proposal 3: the exclusion-rule logic lives in path_exclusion_rules alone.
# This module stays canonical by name — the two names below are re-exports.
from flowgate.ai.source.path_exclusion_rules import (  # noqa: F401
    exclusion_reason,
    is_excluded_path,
)
from flowgate.delivery.report.commit.scope_notice import (  # noqa: F401 (re-exported)
    TRV_MISSING_SECTION, TRV_OUT_OF_SCOPE, TRV_UNCONFIRMED, TRV_UNREPORTED, TRV_FORMAT, TRV_NO_SCOPE,
    _CODE_LABELS_BY_LOCALE, CODE_LABELS, _code_label, SECTION_HEADING, SECTION_HEADING_EN, NONE_MARKER,
    _MAX_LISTED, _SUPPORTED_NOTICE_LOCALES, _normalize_notice_locale, _spelling_changed_files, _spelling_none,
    _BULLET_EMPTY, _BULLET_MORE, _bullet_list, _NOTICE, build_notice, _TR_SECTION_GUIDE_TEMPLATES,
    tr_section_guide, TR_SECTION_GUIDE, _TR_SECTION_PLACEHOLDER_TEMPLATES, tr_section_placeholder,
    TR_SECTION_PLACEHOLDER,
)

# ── Enforcement stages ──────────────────────────────────────────
STAGE_OBSERVE = "observe"
STAGE_WARN = "warn"
STAGE_ENFORCE = "enforce"

# Verdicts
VERDICT_PASS = "pass"
VERDICT_WARN = "warn"
VERDICT_REJECT = "reject"
VERDICT_SKIPPED = "skipped"

MAX_ITEMS = 200
FINALIZE_UNREPORTED_LIST_MAX = _MAX_LISTED

# ── Exclusion rules (→ merged with the screen rules in the review) ──
#
# The rule bodies moved to path_exclusion_rules. The the regression incident came from exactly
# two sets of rules where the screen hid a file the check still flagged — the worker was
# blocked by a file they could not even see. `is_excluded_path` here is a re-export of that
# shared module (see the import above), and git_service's screen filter calls the same one.


# ── Declared-list parser ────────────────────────────────────────

# both the Korean heading and the English alias "Changed Files" are accepted — only
# the spellings grow; the canonical name (SECTION_HEADING, used in resubmit guidance) stays Korean.
_HEADING_RE = re.compile(r"^\s{0,3}#{2,6}\s*(변경\s*파일|Changed\s+Files)\s*$", re.IGNORECASE)
_NEXT_HEADING_RE = re.compile(r"^\s{0,3}#{1,6}\s")
_HORIZONTAL_RULE_RE = re.compile(r"^\s{0,3}(?:-{3,}|\*{3,}|_{3,})\s*$")
_ITEM_RE = re.compile(r"^\s*[-*]\s+(.+?)\s*$")
_NONE_VARIANTS = frozenset({
    NONE_MARKER, f"- {NONE_MARKER}",
    "none", "None", "N/A", "- none", "- None", "- N/A",
})


class ReportedFiles:
    """Result of parsing the changed-files section."""

    def __init__(self) -> None:
        self.found: bool = False
        self.declared_none: bool = False
        self.paths: list[str] = []          # normalised relative paths (deduped, order kept)
        self.out_of_scope: list[str] = []   # absolute path / '..' escape — TRV-002
        self.format_errors: list[str] = []  # one-line human-readable explanation — TRV-005


_FORMAT_ERROR_STRINGS = {
    "ko": {
        "empty_item": "빈 항목",
        "unreadable_path": "경로로 읽을 수 없음: {text}",
        "looks_like_prose": "경로가 아니라 설명으로 보임: {text}",
        "not_a_list_line": "목록 형식이 아닌 줄: {text}",
        "too_many_items": "항목이 {count}개입니다. 최대 {max}개까지 받습니다.",
    },
    "en": {
        "empty_item": "empty item",
        "unreadable_path": "cannot be read as a path: {text}",
        "looks_like_prose": "looks like prose, not a path: {text}",
        "not_a_list_line": "not a list-formatted line: {text}",
        "too_many_items": "{count} items — at most {max} are accepted.",
    },
    "ja": {
        "empty_item": "空の項目",
        "unreadable_path": "パスとして読み取れません: {text}",
        "looks_like_prose": "パスではなく説明文のようです: {text}",
        "not_a_list_line": "リスト形式ではない行です: {text}",
        "too_many_items": "{count} 件の項目があります。最大 {max} 件までです。",
    },
}


def _format_error(key: str, locale: str, **kwargs) -> str:
    """Format a localized scope error, preserving the Korean fallback wording."""
    strings = _FORMAT_ERROR_STRINGS.get(locale) or _FORMAT_ERROR_STRINGS["ko"]
    return strings[key].format(**kwargs)


def _normalize_reported_path(
    raw: str, locale: str = "ko"
) -> tuple[Optional[str], Optional[str], Optional[str]]:
    """One entry → ``(normalised path, out-of-scope reason, format-error reason)``; exactly one is set."""
    text = raw.strip()
    # Backtick/quote wrapping is a common harmless variation, so it is stripped and accepted.
    # A trailing explanation (`path — what was fixed`) is cut too. Being strict here would
    # reject an honest declaration over formatting, which is not the accident this catches.
    for separator in (" — ", " – ", " -- ", " - ", " : ", "\t"):
        if separator in text:
            text = text.split(separator, 1)[0].strip()
    text = text.strip("`").strip('"').strip("'").strip()
    if not text:
        return None, None, _format_error("empty_item", locale)
    normalized = text.replace("\\", "/")
    if normalized.startswith("/") or (len(normalized) >= 2 and normalized[1] == ":"):
        return None, text, None  # absolute path = confession (TRV-002)
    if ".." in normalized.split("/"):
        return None, text, None  # parent escape = confession (TRV-002)
    while normalized.startswith("./"):
        normalized = normalized[2:]
    normalized = re.sub(r"/{2,}", "/", normalized).strip("/")
    if not normalized:
        return None, None, _format_error("unreadable_path", locale, text=text)
    if " " in normalized and "/" not in normalized:
        # A prose line was written into the list instead of a path.
        return None, None, _format_error("looks_like_prose", locale, text=text)
    return normalized, None, None


def parse_reported_files(body: str, locale: str = "ko") -> ReportedFiles:
    """Read the changed-files section out of a TR body. Never raises."""
    result = ReportedFiles()
    lines = (body or "").splitlines()
    start = -1
    for index, line in enumerate(lines):
        if _HEADING_RE.match(line):
            start = index + 1
            break
    if start < 0:
        return result
    result.found = True

    body_lines: list[str] = []
    for line in lines[start:]:
        if _NEXT_HEADING_RE.match(line) or _HORIZONTAL_RULE_RE.match(line):
            break
        body_lines.append(line)

    seen: set[str] = set()
    for line in body_lines:
        stripped = line.strip()
        if not stripped:
            continue
        if stripped in _NONE_VARIANTS:
            result.declared_none = True
            continue
        match = _ITEM_RE.match(line)
        if not match:
            result.format_errors.append(
                _format_error("not_a_list_line", locale, text=stripped[:120])
            )
            continue
        normalized, out_of_scope, format_error = _normalize_reported_path(match.group(1), locale)
        if out_of_scope is not None:
            if out_of_scope not in result.out_of_scope:
                result.out_of_scope.append(out_of_scope)
        elif format_error is not None:
            result.format_errors.append(format_error)
        elif normalized is not None and normalized not in seen:
            seen.add(normalized)
            result.paths.append(normalized)

    if len(result.paths) > MAX_ITEMS:
        result.format_errors.append(
            _format_error("too_many_items", locale, count=len(result.paths), max=MAX_ITEMS)
        )
    return result


# ── Enforcement-stage lookup ─────────────────────────────────────────────────

def resolve_stage(project_id: str) -> Optional[str]:
    """The project's enforcement stage. ``None`` when git integration is absent or off = not checked.

    A project with integration off has no concept of a group worktree at all. Leaving
    TRV-006 (scope undeterminable) attached there would only pile up warnings nobody can
    fix, so the check is not even attempted.
    """
    try:
        cfg = db_git.get_config(project_id)
    except Exception:  # noqa: BLE001 — a settings lookup failure must not block TR intake
        return None
    if cfg is None or not cfg.get("enabled"):
        return None
    stage = (cfg.get("tr_scope_stage") or STAGE_OBSERVE).strip() or STAGE_OBSERVE
    return stage if stage in db_git.TR_SCOPE_STAGE_VALUES else STAGE_OBSERVE


# ── Measurement basis: group worktree or Graph attempt ──
#
# A Graph (v0.2) attempt token's remote CRUD writes into the attempt's own worktree, which
# reaches the group branch only after the card is approved. Measuring the group worktree
# before that made every honest declaration TRV-003 (approval blocked → no merge → nothing
# detected). A mapped token is therefore measured on its attempt tree from its input_commit;
# an unmapped (v0.1) token keeps the group worktree. An attempt that cannot be resolved is
# TRV-006 — it is never measured against the group worktree instead.

SCOPE_SOURCE_GROUP = "group"
SCOPE_SOURCE_GRAPH_ATTEMPT = "graph_attempt"
ATTEMPT_RESOLUTION_ERROR = "graph_attempt_resolution_error"


def resolve_attempt_scope(token: Optional[dict], project_id: str, group_id: str) -> Optional[dict]:
    """The attempt basis for ``evaluate(attempt_scope=...)``. Never raises.

    ``None`` — the token is not mapped to a Graph attempt (v0.1): measure the group worktree.
    ``{"attempt_id", "root", "input_commit", "input_source"}`` — measure that tree from that floor.
    ``{"attempt_id", "root": None, "input_commit": None, "error": {"code", "reason"}}`` — the
    attempt could not be resolved (or whether the token is mapped could not be told): TRV-006.
    """
    from flowgate.flow.graph.ports import graph_source_hooks

    try:
        attempt_id = graph_source_hooks.binding(token)
    except Exception:  # noqa: BLE001 — an unknown mapping is not proof of a v0.1 token
        return _unresolved_attempt(None, ATTEMPT_RESOLUTION_ERROR, "binding_lookup_failed")
    if not attempt_id:
        return None
    try:
        scope = graph_source_hooks.attempt_scope(token, project_id=project_id, group_id=group_id)
    except graph_source_hooks.GraphSourceError as exc:
        return _unresolved_attempt(attempt_id, exc.code, (exc.details or {}).get("reason"))
    except Exception:  # noqa: BLE001 — a validation helper must never 500 a TR
        return _unresolved_attempt(attempt_id, ATTEMPT_RESOLUTION_ERROR, None)
    if not scope:
        return _unresolved_attempt(attempt_id, ATTEMPT_RESOLUTION_ERROR, "attempt_unbound")
    return scope


def _unresolved_attempt(attempt_id: Optional[str], code: str, reason: Optional[str]) -> dict:
    return {"attempt_id": attempt_id, "root": None, "input_commit": None,
            "error": {"code": code, "reason": reason}}


def _measure(project_id: str, group_id: str, attempt_scope: Optional[dict]) -> tuple[dict, dict]:
    """(actual changes, scope fields) for the chosen basis. Group basis is the unchanged 0299 path."""
    if attempt_scope is None:
        actual = git_service.collect_scope_changes(project_id, group_id)
        return actual, {"scope_source": SCOPE_SOURCE_GROUP, "attempt_id": None, "input_commit": None}
    fields = {
        "scope_source": SCOPE_SOURCE_GRAPH_ATTEMPT,
        "attempt_id": attempt_scope.get("attempt_id"),
        "input_commit": attempt_scope.get("input_commit"),
    }
    error = attempt_scope.get("error")
    if error or not attempt_scope.get("root") or not attempt_scope.get("input_commit"):
        error = error or {"code": ATTEMPT_RESOLUTION_ERROR, "reason": "attempt_scope_incomplete"}
        fields["attempt_error"] = error
        return {
            "available": False, "reason": error.get("code") or ATTEMPT_RESOLUTION_ERROR,
            "worktree": None, "branch": None, "paths": [], "entries": [],
        }, fields
    actual = git_service.collect_scope_changes_at(attempt_scope["root"], attempt_scope["input_commit"])
    return actual, fields


# ── Comparison verdict ───────────────────────────────────

def evaluate(
    project_id: str,
    group_id: str,
    body: str,
    locale: str = "ko",
    prior_declared: Optional[Iterable[str]] = None,
    attempt_scope: Optional[dict] = None,
) -> dict:
    """Judge a TR body. Side-effect free — dry-run and real registration call this same function.

    The returned dict is carried verbatim into the dry-run response, document meta and event
    metadata. ``locale`` only picks the language of the ``notice`` attached on rejection
    (T2/TR2); the verdict itself is language-independent. ``prior_declared`` holds paths
    already declared by earlier TRs in the same group and is merged only into the undeclared
    verdict — it does not affect this body's unconfirmed verdict. ``attempt_scope``
    is ``resolve_attempt_scope``'s value: None measures the group worktree as before; an
    attempt measures its root from its ``input_commit``; an unresolved attempt is TRV-006.
    ``scope_source``/``attempt_id``/``input_commit`` in the result say which basis was used.
    """
    stage = resolve_stage(project_id)
    if stage is None:
        return {
            "verdict": VERDICT_SKIPPED, "stage": None, "codes": [],
            "reason": "git_integration_off",
        }

    reported = parse_reported_files(body, _normalize_notice_locale(locale))
    codes: list[str] = []

    # 1) section missing / empty
    if not reported.found:
        codes.append(TRV_MISSING_SECTION)
    elif not reported.paths and not reported.declared_none and not reported.out_of_scope:
        codes.append(TRV_MISSING_SECTION)

    # 2) format errors
    if reported.format_errors:
        codes.append(TRV_FORMAT)

    # 3) out-of-scope declaration — only where the notation itself confesses (N0005 Q1)
    if reported.out_of_scope:
        codes.append(TRV_OUT_OF_SCOPE)

    actual, scope_fields = _measure(project_id, group_id, attempt_scope)
    actual_entries = {
        e.get("path"): e for e in (actual.get("entries") or [])
        if e.get("path") and not is_excluded_path(e["path"])
    }
    detected = [p for p in actual.get("paths") or [] if not is_excluded_path(p)]
    declared = [p for p in reported.paths if not is_excluded_path(p)]

    unconfirmed: list[str] = []
    unreported: list[str] = []
    file_manifest: list[dict] = []
    if not actual.get("available"):
        # 4) scope undeterminable — judging stops here. Comparing while blind to the
        #    worktree would stamp every declaration TRV-003 and mislead the worker.
        codes.append(TRV_NO_SCOPE)
    else:
        detected_set = set(detected)
        declared_set = set(declared)
        prior_declared_set = {
            path for path in (prior_declared or [])
            if isinstance(path, str) and not is_excluded_path(path)
        }
        # 5) declared but unconfirmed — this is where "worked in the wrong place" is caught.
        #    Paths declared by earlier TRs are no evidence about this body's honesty.
        unconfirmed = sorted(declared_set - detected_set)
        # 6) undeclared — real changes accumulate per group, so declarations are compared cumulatively.
        unreported = sorted(detected_set - (declared_set | prior_declared_set))
        if unconfirmed:
            codes.append(TRV_UNCONFIRMED)
        if unreported:
            codes.append(TRV_UNREPORTED)
        # 7) file-level manifest: one row per ACTUAL changed path, built from
        #    the same detected/declared/prior_declared sets above so it can never drift
        #    from unconfirmed/unreported. reporting_state is mutually exclusive and a
        #    current-TR declaration always wins over a prior one — prior-reported must
        #    never be used to explain away this body's own unconfirmed report.
        for path in detected:
            entry = actual_entries.get(path) or {}
            in_current = path in declared_set
            in_prior = path in prior_declared_set
            reporting_state = (
                "reported" if in_current
                else "prior-reported" if in_prior
                else "unreported"
            )
            file_manifest.append({
                "path": path,
                "actual_status": entry.get("status"),
                "old_path": entry.get("old_path"),
                "reported_in_current_tr": in_current,
                "reported_in_prior_tr": in_prior,
                "reporting_state": reporting_state,
            })

    verdict = _verdict_for(codes, stage)
    result: dict = {
        "verdict": verdict,
        "stage": stage,
        "codes": codes,
        "reported": declared,
        "detected": detected,
        "out_of_scope": reported.out_of_scope,
        "unconfirmed": unconfirmed,
        "unreported": unreported,
        "format_errors": reported.format_errors,
        "branch": actual.get("branch"),
        "worktree": actual.get("worktree"),
        "scope_reason": actual.get("reason"),
        "file_manifest": file_manifest,
        # the floor the manifest was measured against (None when unavailable).
        "work_base_ref": actual.get("work_base_ref"),
        "scope_base_sha": actual.get("scope_base_sha"),
        "work_base_error": actual.get("work_base_error"),
        # which tree the manifest was measured on (graph_attempt | group).
        **scope_fields,
    }
    if verdict == VERDICT_REJECT:
        result["notice"] = build_notice(result, locale)
    return result


def _verdict_for(codes: list[str], stage: str) -> str:
    """Reason codes + enforcement stage → final disposition (verdict matrix).

    When several reasons fire at once the heaviest disposition wins — one reject means reject.
    """
    if not codes:
        return VERDICT_PASS
    # TRV-002 always rejects, whatever the stage. A declared path pointing outside scope is
    # a confession, not an inference, and letting it pass leaves it in the origin repo.
    if TRV_OUT_OF_SCOPE in codes:
        return VERDICT_REJECT
    # TRV-006 always passes, whatever the stage — a server-side problem is not the worker's
    # fault. TRV-006 alone, with no other reason, stops at a warning.
    blocking = [c for c in codes if c != TRV_NO_SCOPE]
    if not blocking:
        return VERDICT_WARN
    if stage == STAGE_ENFORCE:
        return VERDICT_REJECT
    if stage == STAGE_WARN:
        return VERDICT_WARN
    return VERDICT_PASS  # observe — recorded only, nothing surfaces to the worker


def group_declared_paths(group_id: str, exclude_doc_id: Optional[str] = None) -> list[str]:
    """Return the union of paths reported by mutating documents in a group."""
    # Local imports keep this low-level comparison service free of import cycles during
    # router initialization.
    from flowgate.workspace.document.repository import documents as db_docs
    from flowgate.ai.source.tools import registry as tool_registry

    declared: set[str] = set()
    for document in db_docs.get_documents_by_group_id(group_id):
        if str(document.get("type_code") or "").upper() not in tool_registry.MUTATING_STEP_TYPES:
            continue
        if exclude_doc_id and document.get("doc_id") == exclude_doc_id:
            continue
        verdict = verdict_from_meta(document.get("meta"))
        reported = verdict.get("reported") if verdict else None
        if not isinstance(reported, dict):
            continue
        for path in reported.get("items") or []:
            if isinstance(path, str) and path and not is_excluded_path(path):
                declared.add(path)
    return sorted(declared)


def evaluate_group_unreported(project_id: str, group_id: str) -> dict:
    """Re-evaluate the live group worktree for final-approval scope mismatches.

    Unlike a stored submission verdict this always collects the current worktree. Git-off
    projects and unavailable worktrees are explicitly skipped, matching ``evaluate``.
    """
    if resolve_stage(project_id) is None:
        return {"checked": False, "reason": "git_integration_off", "unreported": []}

    actual = git_service.collect_scope_changes(project_id, group_id)
    if not actual.get("available"):
        skipped = {
            "checked": False,
            "reason": actual.get("reason") or "scope_unavailable",
            "unreported": [],
        }
        work_base_error = actual.get("work_base_error")
        if work_base_error is not None:
            # an unverified/diverged work-base floor is
            # not "nothing to check" -- final approval must stop on it instead of
            # passing a group whose change set could not be measured.
            skipped["blocking"] = True
            skipped["work_base_error"] = work_base_error
        return skipped

    entries = {
        entry.get("path"): entry
        for entry in (actual.get("entries") or [])
        if entry.get("path") and not is_excluded_path(entry["path"])
    }
    detected = {
        path for path in (actual.get("paths") or [])
        if isinstance(path, str) and path and not is_excluded_path(path)
    }
    unresolved = []
    for path in sorted(detected - set(group_declared_paths(group_id))):
        entry = entries.get(path) or {}
        unresolved.append({
            "path": path,
            "actual_status": entry.get("status") or "M",
            "old_path": entry.get("old_path"),
        })
    return {
        "checked": True,
        "reason": None,
        "branch": actual.get("branch"),
        "worktree": actual.get("worktree"),
        "unreported": unresolved,
    }


# ── Document-detail lookup ───────────────────────────────────────

def verdict_from_meta(meta) -> Optional[dict]:
    """``documents.meta`` → the stored work-scope verdict, or None when absent.

    Depending on the dialect, meta arrives as TEXT (a JSON string) or as a dict, so both are
    accepted. A TR predating the check has no such key, and then the screen hides the area.
    """
    meta = _meta_dict(meta)
    if meta is None:
        return None
    value = meta.get("tr_scope")
    return value if isinstance(value, dict) else None


def _meta_dict(meta) -> Optional[dict]:
    """``documents.meta`` (JSON text or dict) → a dict, or None when absent or unreadable."""
    if isinstance(meta, str):
        try:
            meta = json.loads(meta)
        except (ValueError, TypeError):
            return None
    return meta if isinstance(meta, dict) else None


# A TS/TSR created once source writing became TR-only (``SOURCE_WRITE_STEP_TYPES``) carries
# this marker in meta. It is what tells such a read-only document apart from an older TS/TSR,
# which keeps its work-scope card (stored verdict or the unevaluated one below) as before.
SOURCE_ACCESS_META_KEY = "source_access"
SOURCE_ACCESS_READ = "read"


def _tool_registry():
    """``flowgate.ai.source.tools.registry`` (its step type sets), imported when first needed."""
    from flowgate.ai.source.tools import registry as tool_registry

    return tool_registry


def read_only_source_marker(type_code) -> dict:
    """Meta entries to stamp on a document created now: the read-only marker for a type that
    stays in ``MUTATING_STEP_TYPES`` (its stored records are still read) but may no longer
    change source. Empty for every other type."""
    tool_registry = _tool_registry()
    code = str(type_code or "").upper()
    if code in tool_registry.MUTATING_STEP_TYPES and code not in tool_registry.SOURCE_WRITE_STEP_TYPES:
        return {SOURCE_ACCESS_META_KEY: SOURCE_ACCESS_READ}
    return {}


def stamp_read_only_source(type_code, meta):
    """``meta`` (JSON text, dict or None) with ``read_only_source_marker`` applied, as JSON text.

    Returned unchanged for a type that gets no marker, and for meta text that cannot be read
    (it is not this function's to rewrite)."""
    marker = read_only_source_marker(type_code)
    if not marker:
        return meta
    parsed = _meta_dict(meta)
    if parsed is None and meta not in (None, ""):
        return meta
    return json.dumps({**(parsed or {}), **marker}, ensure_ascii=False)


def is_read_only_source(meta) -> bool:
    """True when ``documents.meta`` carries the read-only marker (a TS/TSR created read-only)."""
    parsed = _meta_dict(meta)
    return parsed is not None and parsed.get(SOURCE_ACCESS_META_KEY) == SOURCE_ACCESS_READ


def unevaluated_verdict(type_code, body: Optional[str], meta=None) -> Optional[dict]:
    """A display-only verdict for documents with no stored one.

    ``meta['tr_scope']`` is computed once at submission time and frozen, so a document
    submitted while its type was not yet checked (a TS from before TS became a target) has
    no key at all. If the screen then hides the whole area, the user cannot tell "this kind
    of document is not checked" from "this one was never checked" — the work-scope card
    vanishing entirely from the sidebar is exactly that symptom.

    So for a target type (``MUTATING_STEP_TYPES``) it reads only the body's declared list,
    without touching git, and builds an ``evaluated: False`` verdict. Document detail is
    fetched on every request, so the worktree comparison (``evaluate``) is NOT redone here:
    it must remain a record of submission time, and must not change on every read.

    rev3: when the body had no changed-files section, rev2 returned None and hid the card.
    That is why rev2 was rejected again for the same reason: a TS submitted before it became
    a target was never told to write that section, so **its absence is normal**, and the
    screen ended up as empty as in rev1. Now the card is drawn even without the section, and
    ``scope_reason`` separates "there is no section" from "the section exists but was not compared".
    's requirement to "offer the work-scope check in the sidebar too" does not mean
    offering it only when a declared list exists.

    The same holds when ``body`` is None (the body file is unreadable) — it draws zero declarations.

    TS/TSR may no longer change source, but an older TS/TSR keeps exactly the card above
    (with or without a section). Only a document whose ``meta`` carries the read-only marker
    (``is_read_only_source``: created after the change) gets no card — it never had a
    change set to show.
    """
    tool_registry = _tool_registry()
    code = str(type_code or "").upper()
    if code not in tool_registry.MUTATING_STEP_TYPES:
        return None
    if code not in tool_registry.SOURCE_WRITE_STEP_TYPES and is_read_only_source(meta):
        return None
    reported = parse_reported_files(body or "")
    declared = [path for path in reported.paths if not is_excluded_path(path)]
    return {
        "verdict": VERDICT_SKIPPED,
        "evaluated": False,
        "stage": None,
        "codes": [],
        "branch": None,
        "scope_reason": "not_evaluated" if reported.found else "not_evaluated_no_section",
        "reported": {"count": len(declared), "items": declared[:MAX_ITEMS]},
    }
