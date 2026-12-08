"""Countable type registry, step expansion and the initial / recovery bodies of a work plan."""
from __future__ import annotations

from typing import Iterable, Optional

from flowgate.workspace.document.repository import templates as db_templates
from flowgate.workspace.document.core.constants import (
    WORK_PLAN_COUNTABLE_ORDER,
    WORK_PLAN_LOCKED_TYPES,
    WORK_PLAN_PAIR_MAP,
    WORK_PLAN_SHEET_TYPES,
    WORK_PLAN_TYPE_UNITS,
)
from flowgate.flow.workplan.plan.plan_constants import (
    BINDING_ADVISORY, COUNT_MAX, LOCKED_REASON_SERVER_ASSEMBLED, WP_VERSION_SUPPORTED,
)


# ── Type registry (decision 2: order comes from the table) ────────

def _best_rows_by_code(rows: Iterable[dict]) -> dict[str, dict]:
    """One row per countable code within a single project/global scope.

    'L' exists twice (design "logic" / general "log"). Only the design one is a
    countable design sheet; the series filter below drops the log row, and this guard
    also covers a future duplicate design/instruction row sharing a code.
    """
    best: dict[str, dict] = {}
    for row in rows:
        code = str(row.get("type_code") or "").upper()
        if code not in WORK_PLAN_TYPE_UNITS:
            continue
        series = str(row.get("series") or "")
        if series not in ("design", "instruction"):
            continue
        if code in best and best[code].get("series") == "design":
            continue
        best[code] = row
    return best


def list_countable_types(project_id: Optional[str] = None, locale: str = "ko") -> list[dict]:
    """Countable types in the order a work plan lists them.

    The set of countable codes and their units are facts about the workflow and live
    in documents.constants; the ORDER is read from document_types so that adding a
    design type does not require editing this file (decision 2).

    Ordering rule: sheets before sets; within sheets the design *instruction* (DS)
    leads the design series; within each group, the table's own sort_order decides.
    That reproduces DS · D · P · L · DB · N · T · TS from the current table without
    naming any of them here.

    project_id is no longer discarded. A project row overrides the global
    row for the same code (display name, sort_order, active flag) — including turning it
    off: an inactive project override drops the code from the registry rather than
    falling back to the still-active global row. A code that is merely missing or
    inactive after a successful DB read stays out of the registry; the
    WORK_PLAN_COUNTABLE_ORDER fallback below only fires when the DB read itself failed,
    so a plan can still be opened and read.
    """
    db_ok = True
    try:
        rows = db_templates.list_document_types(project_id=project_id, locale=locale)
    except Exception:  # noqa: BLE001 — a registry outage must not crash the reader
        rows = []
        db_ok = False

    global_best = _best_rows_by_code(row for row in rows if row.get("project_id") is None)
    project_best = (
        _best_rows_by_code(row for row in rows if row.get("project_id") is not None)
        if project_id else {}
    )

    by_code: dict[str, dict] = {}
    for code in set(global_best) | set(project_best):
        row = project_best.get(code) or global_best[code]
        if not row.get("is_active", 1):
            continue
        by_code[code] = {
            "code": code,
            "name": row.get("type_name") or code,
            "series": str(row.get("series") or ""),
            "sort_order": row.get("sort_order") or 0,
        }

    entries = list(by_code.values())
    if not db_ok:
        for code in WORK_PLAN_COUNTABLE_ORDER:
            if code not in by_code:
                entries.append({
                    "code": code,
                    "name": code,
                    "series": "design" if code in WORK_PLAN_SHEET_TYPES else "instruction",
                    "sort_order": WORK_PLAN_COUNTABLE_ORDER.index(code),
                })

    def _rank(entry: dict) -> tuple:
        unit = WORK_PLAN_TYPE_UNITS[entry["code"]]
        return (
            0 if unit == "sheet" else 1,
            0 if entry["series"] == "instruction" and unit == "sheet" else 1,
            entry["sort_order"],
            entry["code"],
        )

    ordered = sorted(entries, key=_rank)
    result = []
    for entry in ordered:
        code = entry["code"]
        item = {
            "code": code,
            "name": entry["name"],
            "series": entry["series"],
            "unit": WORK_PLAN_TYPE_UNITS[code],
            "countable": True,
        }
        pair = WORK_PLAN_PAIR_MAP.get(code)
        if pair:
            item["pair_code"] = pair
            item["pair_name"] = _type_name(rows, pair, locale, project_id) or pair
        result.append(item)
    return result


def _type_name(
    rows: Iterable[dict], code: str, locale: str, project_id: Optional[str] = None,
) -> Optional[str]:
    project_match: Optional[str] = None
    global_match: Optional[str] = None
    for row in rows:
        if str(row.get("type_code") or "").upper() != code:
            continue
        if project_id and row.get("project_id") == project_id:
            project_match = row.get("type_name")
        elif row.get("project_id") is None:
            global_match = row.get("type_name")
    return project_match or global_match


def annotate_types(rows: list[dict]) -> list[dict]:
    """Add ``unit``/``countable``/``pair_code`` to a document-type list response.

    without this the create dialog would have to hardcode the type codes
    and would need editing every time a type is added. Purely additive — existing
    keys are untouched.
    """
    names = {
        str(row.get("type_code") or "").upper(): row.get("type_name")
        for row in rows
        if row.get("type_name")
    }
    annotated = []
    for row in rows:
        item = dict(row)
        code = str(row.get("type_code") or "").upper()
        series = str(row.get("series") or "")
        countable = code in WORK_PLAN_TYPE_UNITS and series in ("design", "instruction")
        item["countable"] = countable
        item["unit"] = WORK_PLAN_TYPE_UNITS[code] if countable else None
        pair = WORK_PLAN_PAIR_MAP.get(code) if countable else None
        if pair:
            item["pair_code"] = pair
            # : the create dialog shows the pair's name too ("3 sets of work
            # instructions, work reports included"). It reuses names from the same response, so
            # the locale matches automatically, and when the pair type is absent from the list no
            # entry is built — better absent than showing a type code dressed up as a name.
            pair_name = names.get(pair)
            if pair_name:
                item["pair_name"] = pair_name
        annotated.append(item)
    return annotated


def _order_codes(project_id: Optional[str] = None) -> list[str]:
    return [entry["code"] for entry in list_countable_types(project_id)]


def type_order(counted_types: Iterable[str], project_id: Optional[str] = None) -> list[str]:
    """type_order: registry order first, then anything else by code.

    a stored plan can carry a code the active registry no longer lists (a
    since-deactivated project override, say). That code still needs a deterministic
    slot so read/save order never wobbles — WORK_PLAN_COUNTABLE_ORDER is the fallback
    rank, the same table list_countable_types falls back to on a DB outage.
    """
    wanted = list(counted_types)
    ordered = [code for code in _order_codes(project_id) if code in wanted]
    remainder = sorted(
        set(wanted) - set(ordered),
        key=lambda code: (
            WORK_PLAN_COUNTABLE_ORDER.index(code) if code in WORK_PLAN_COUNTABLE_ORDER
            else len(WORK_PLAN_COUNTABLE_ORDER),
            code,
        ),
    )
    return ordered + remainder


# ── Expansion ───────────────────────────────────────────────────

def make_key(type_code: str, ordinal: int) -> str:
    return f"{type_code}#{ordinal}"


def legacy_card_id(key: str, pair_key: Optional[str], pair_role: Optional[str]) -> str:
    """The card id a body without stored card ids implies: the instruction/single key.

    this value tells cards apart *inside one body* only. It does not
    claim that the same key in another revision is the same card (§3.8) — linking across
    revisions is O0's continuity check, not this function.
    """
    if pair_role == "result" and pair_key:
        return pair_key
    return key


def make_step(
    type_code: str,
    ordinal: int,
    pair_key: Optional[str],
    pair_role: str,
    card_id: Optional[str] = None,
) -> dict:
    locked = type_code in WORK_PLAN_LOCKED_TYPES
    key = make_key(type_code, ordinal)
    return {
        "key": key,
        # a freshly expanded body is deterministic — card_id = the card's key.
        "card_id": card_id or legacy_card_id(key, pair_key, pair_role),
        "type": type_code,
        "ordinal": ordinal,
        "pair_key": pair_key,
        "pair_role": pair_role,
        "provider_id": None,
        "provider_display_name": None,
        "note": None,
        "review_count": 0,
        "reviewer_provider_id": None,
        "reviewer_provider_display_name": None,
        "pre_instruction_text": None,
        "pre_instruction_attachment": None,
        "locked": locked,
        "locked_reason": LOCKED_REASON_SERVER_ASSEMBLED if locked else None,
        "origin": "system" if locked else "human",
    }


def expand_steps(
    counted_types: Iterable[str],
    quantities: dict,
    project_id: Optional[str] = None,
) -> list[dict]:
    steps: list[dict] = []
    for code in type_order(counted_types, project_id):
        quantity = quantities.get(code) or {}
        count = quantity.get("count")
        if not isinstance(count, int) or isinstance(count, bool) or count <= 0:
            continue
        if WORK_PLAN_TYPE_UNITS.get(code) == "set":
            result_code = WORK_PLAN_PAIR_MAP[code]
            for ordinal in range(1, count + 1):
                steps.append(make_step(code, ordinal, make_key(result_code, ordinal), "instruction"))
                steps.append(make_step(result_code, ordinal, make_key(code, ordinal), "result"))
        else:
            for ordinal in range(1, count + 1):
                steps.append(make_step(code, ordinal, None, "single"))
    return steps


def initial_body(
    counted_types: list[str],
    provider_candidates: list[dict],
    project_id: Optional[str] = None,
    *,
    quantities: Optional[dict[str, int]] = None,
    defaults: Optional[dict] = None,
    type_providers: Optional[dict[str, str]] = None,
) -> dict:
    """Build a creation-time plan. Types absent from ``quantities`` fall back to count 0
    — never guessed as 1. Callers that have a
    workflow_type_counts-derived value should merge it into ``quantities`` themselves
    before calling this, so an explicit request value still wins over the derivation.
    """
    ordered = type_order(counted_types, project_id)
    requested_quantities = quantities or {}
    canonical_quantities = {
        code: {
            "unit": WORK_PLAN_TYPE_UNITS.get(code, "sheet"),
            "count": requested_quantities.get(code, 0),
        }
        for code in ordered
    }
    requested_defaults = defaults or {}
    canonical_defaults = {
        "provider_id": requested_defaults.get("provider_id"),
        "note": requested_defaults.get("note", ""),
    }
    assignments = type_providers or {}
    provider_by_type: dict[str, Optional[str]] = {}
    for code in ordered:
        provider_id = assignments.get(code, canonical_defaults["provider_id"])
        provider_by_type[code] = provider_id
        if WORK_PLAN_TYPE_UNITS.get(code) == "set":
            paired = WORK_PLAN_PAIR_MAP.get(code)
            if paired:
                provider_by_type[paired] = provider_id

    display_names = {
        candidate.get("provider_id"): candidate.get("display_name")
        for candidate in provider_candidates
    }
    steps = expand_steps(ordered, canonical_quantities, project_id)
    for step in steps:
        if step.get("locked"):
            continue
        provider_id = provider_by_type.get(step.get("type"))
        step["provider_id"] = provider_id
        step["provider_display_name"] = display_names.get(provider_id) if provider_id else None
        step["origin"] = "human"

    return {
        "wp_version": WP_VERSION_SUPPORTED,
        "binding": BINDING_ADVISORY,
        "counted_types": ordered,
        "quantities": canonical_quantities,
        "provider_candidates": list(provider_candidates),
        "defaults": canonical_defaults,
        "steps": steps,
    }


def empty_recovery_body(project_id: Optional[str] = None) -> dict:
    """A valid but undecided plan, for recovering a work plan whose file is missing.

    Every countable type is on the table at 0 — "the plan exists, nothing is decided
    yet". The alternative (a Markdown stub, which is what generic recovery writes) would
    produce a canonical file the reader cannot open at all, and the alternative of
    guessing counts would put numbers nobody chose in front of a reviewer.
    """
    ordered = [entry["code"] for entry in list_countable_types(project_id)]
    quantities = {
        code: {"unit": WORK_PLAN_TYPE_UNITS.get(code, "sheet"), "count": 0}
        for code in ordered
    }
    return {
        "wp_version": WP_VERSION_SUPPORTED,
        "binding": BINDING_ADVISORY,
        "counted_types": ordered,
        "quantities": quantities,
        "provider_candidates": [],
        "defaults": {"provider_id": None, "note": ""},
        "steps": [],
    }


# ── Plans created outside the create dialog ──────────────
#
# The create dialog is not the only way a work-plan document appears. When the workflow head
# slot is WP, "make an empty document" creates one too, and that path takes only a title and
# writes a Markdown frontmatter skeleton. This module's reader cannot open that file, so
# opening the document shows only a JSON parse error instead of a table — the reported symptom.
#
# That path has no user-chosen quantities or providers. So no numbers are invented; they are
# read from where they are already settled: quantities from this group's workflow sequence
# (the design-document count and work-set count currently held), and providers from the
# project's run chain and per-doc-type assignment table (the very values a continuous run
# would pick for that step). So a freshly opened plan holds "what this group is set to do right now", with no unset cells.

def workflow_type_counts(items: Optional[Iterable[dict]]) -> dict[str, int]:
    """Convert workflow sequence slots into work-plan quantities.

    A paired report slot (NR/TR/TSR) belongs to the same set as its instruction slot. Even
    with only the report slot left and no instruction slot, that set must still count, so the larger of the two is used.
    """
    direct: dict[str, int] = {}
    paired: dict[str, int] = {}
    result_to_instruction = {
        result: instruction for instruction, result in WORK_PLAN_PAIR_MAP.items()
    }
    for item in items or []:
        code = str((item or {}).get("type") or "").strip().upper()
        if code in WORK_PLAN_TYPE_UNITS:
            direct[code] = direct.get(code, 0) + 1
        elif code in result_to_instruction:
            instruction = result_to_instruction[code]
            paired[instruction] = paired.get(instruction, 0) + 1
    return {
        code: min(max(direct.get(code, 0), paired.get(code, 0)), COUNT_MAX)
        for code in set(direct) | set(paired)
    }


def is_unwritten_plan(raw: Optional[str]) -> bool:
    """Has a plan never been written to this file (empty file / Markdown frontmatter skeleton)?

    Reviving is permitted only here. A file with content that is merely broken is for a human
    to inspect at source, not for the server to overwrite.
    """
    text = (raw or "").strip()
    if not text:
        return True
    if not text.startswith("---"):
        return False
    rest = text[3:]
    closing = rest.find("\n---")
    if closing < 0:
        return False
    return rest[closing + 4:].strip() == ""
