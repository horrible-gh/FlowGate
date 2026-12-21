"""Supersede evidence that searches the whole submitted file: whether a dropped side's lines
are carried elsewhere (``_carried_evidence``) and the findings of a declared supersede
(``_supersede_findings``).

Split out of ``conflict.py``, which imports every name here back, so
``flowgate.delivery.gate.merge.conflict`` still exports them. This module must not import
``conflict`` (that would add an import cycle).
"""
from __future__ import annotations

import difflib
from typing import Optional

from flowgate.delivery.gate.merge import conflict_companions
from flowgate.delivery.gate.merge.conflict_chunks import _SUPERSEDE_SIDES, _chunk_added_lines, _supersede_evidence


# One side rewrote the function the other side added lines to. The kept
# side then carries those lines somewhere else in the file, or in a reworded form, and the
# in-place evidence above can never see them. A dropped line is "carried" only by a line of the
# SUBMITTED file at least this similar (an exact copy included) - stricter than the in-place
# ratio because the whole file is searched, not the line's own place.
_SUPERSEDE_CARRIED_LINE_MIN_RATIO = 0.7


def _carried_evidence(kept: list[str], dropped: list[str], base: list[str], submitted_lines: list[str]) -> dict:
    """Does the SUBMITTED FILE still carry ``dropped``'s changes?

    The second way a declaration can hold, tried only after the in-place evidence failed: one
    side rewrote the code the other side added lines to (a function split in two, say), so
    those lines cannot sit in the chunk any more. Every meaningful line the dropped side added
    over ``base`` must then have a counterpart somewhere in the submitted file: an exact copy
    (``preserved`` - the line was moved) or a line at least
    ``_SUPERSEDE_CARRIED_LINE_MIN_RATIO`` similar (``changed`` - reworded for its new place;
    several dropped lines may share one counterpart, e.g. three literal log lines folded into
    one parameterised line). A line with neither is ``removed`` and rejects the declaration,
    so a side is still never dropped silently - the answer names the lines to add back.
    """
    del kept  # the kept side is part of the submitted file; the whole file is the evidence
    pool = [line.strip() for line in submitted_lines if line.strip()]
    exact = set(pool)
    preserved: list[str] = []
    changed: list[dict] = []
    removed: list[str] = []
    best_for: dict[str, Optional[str]] = {}
    for line in _chunk_added_lines(dropped, base):
        text = line.strip()
        if not text:
            continue
        if text in exact:
            preserved.append(line)
            continue
        if text not in best_for:
            best, best_ratio = None, _SUPERSEDE_CARRIED_LINE_MIN_RATIO
            for candidate in exact:
                matcher = difflib.SequenceMatcher(None, text, candidate, autojunk=False)
                if matcher.real_quick_ratio() < best_ratio or matcher.quick_ratio() < best_ratio:
                    continue
                ratio = matcher.ratio()
                if ratio >= best_ratio:
                    best, best_ratio = candidate, ratio
            best_for[text] = best
        if best_for[text] is None:
            removed.append(line)
        else:
            changed.append({"line": line, "replacement": best_for[text]})
    return {"preserved": preserved, "changed": changed, "removed": removed}


def _supersede_findings(path: str, supersede, violations: list[dict], companions: Optional[list[dict]] = None,
                        submitted: Optional[str] = None) -> tuple[list[dict], list[dict]]:
    """Check one file's ``supersede`` declaration against its violating chunks.

    Returns ``(problems, records)``: ``problems`` is empty only when the declaration is
    valid for EVERY violating chunk; ``records`` is then the per-chunk evidence to keep.
    A declaration is never a bypass: it can only excuse chunks the checker already
    rejects, only the side actually kept, and only with in-place evidence,
    verbatim relocation into a verified target-side companion, or (``submitted`` given)
    every dropped line still carried somewhere in the submitted file
    (:func:`_carried_evidence`).
    """
    if not isinstance(supersede, dict):
        return [{"path": path, "chunk": None, "side": None, "condition": "malformed"}], []
    side = supersede.get("side")
    reason = supersede.get("reason")
    problems: list[dict] = []
    if side not in _SUPERSEDE_SIDES:
        problems.append({"path": path, "chunk": None, "side": side, "condition": "side_invalid"})
    if not isinstance(reason, str) or not reason.strip():
        problems.append({"path": path, "chunk": None, "side": side, "condition": "reason_empty"})
    if not violations:
        problems.append({"path": path, "chunk": None, "side": side, "condition": "no_violation"})
    if problems:
        return problems, []
    records: list[dict] = []
    for violation in violations:
        where = {
            "path": path, "chunk": violation["chunk"], "side": side,
            "start_line": violation["start_line"], "end_line": violation["end_line"],
        }
        if violation["side"] != side:
            problems.append({**where, "condition": "side_mismatch", "selected_side": violation["side"]})
            continue
        chunk = violation["entry"]["chunk"]
        evidence = _supersede_evidence(chunk[side], chunk[violation["dropped_side"]], chunk["base"])
        relocated = conflict_companions.relocated_evidence(chunk, side, companions or [])
        if relocated is not None:
            relocated["preserved"] = _chunk_added_lines(chunk[violation["dropped_side"]], chunk["base"])
            evidence = relocated
        in_place_ok = (
            not evidence["removed"] and bool(evidence["preserved"])
            and len(evidence["preserved"]) > len(evidence["changed"])
        )
        carried = False
        if not in_place_ok and relocated is None and submitted is not None:
            # The kept side restructured this code: look for the dropped side's lines in the
            # whole submitted file instead of in their old place.
            evidence = _carried_evidence(
                chunk[side], chunk[violation["dropped_side"]], chunk["base"], submitted.splitlines(),
            )
            carried = not evidence["removed"] and bool(evidence["preserved"] or evidence["changed"])
        counts = {
            "preserved": len(evidence["preserved"]), "changed": len(evidence["changed"]),
            "removed": len(evidence["removed"]),
        }
        if carried:
            records.append({
                "chunk": violation["chunk"],
                "start_line": violation["start_line"], "end_line": violation["end_line"],
                "kept_side": side, "dropped_side": violation["dropped_side"],
                "preserved_lines": evidence["preserved"],
                "changed_lines": evidence["changed"],
                "carried_elsewhere": True,
            })
        elif evidence["removed"]:
            problems.append({**where, "condition": "dropped_lines_removed", **counts,
                             "removed_lines": evidence["removed"]})
        elif not evidence["preserved"] or len(evidence["preserved"]) <= len(evidence["changed"]):
            problems.append({**where, "condition": "insufficient_preserved", **counts})
        else:
            records.append({
                "chunk": violation["chunk"],
                "start_line": violation["start_line"], "end_line": violation["end_line"],
                "kept_side": side, "dropped_side": violation["dropped_side"],
                "preserved_lines": evidence["preserved"],
                "changed_lines": evidence["changed"],
                **({"companion_path": evidence["companion_path"]} if "companion_path" in evidence else {}),
            })
    return problems, records
