"""The test case window of a Flow: every case of its test cards in one list, and the changes made there.

One line of the list is one case, whatever number of cards have it: the card cases that name the same Flow case
(``test_cases.flow_case_id``), or have the same title, also under a title given in the window. Reading stores nothing.
The first change of a line makes its Flow case and points the line's card cases at it. A Flow case no card has is a line
only when it was added, changed or put in a group in the window.

A line's content is the one of its card with the highest number, unless the window changed the content after that card
did. A title given in the window stays. A change goes to the cards that are neither ended nor discarded through
``service.update_case``, like any other change of a case; a card that ended keeps its cases as they are.

Every write is one transaction under the Flow guard, and what it decides on is read inside it.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Callable, Optional

from fastapi import HTTPException

from flowgate.delivery.verify.repository import flow_case_store, scenario_store as store
from flowgate.flow.card.identity import card_numbers
from flowgate.flow.card.scenario import service
from flowgate.flow.card.scenario.service_base import _definition, _test_card, refuse, request_sha
from flowgate.flow.graph.ports import graph_execution_hooks, graph_source_hooks
from flowgate.infra.db.connection import now_iso

NOT_FOUND, GROUP_NOT_FOUND = "flow_case_not_found", "flow_case_group_not_found"
TITLE_TAKEN, GROUP_NAME_TAKEN = "flow_case_title_taken", "flow_case_group_name_taken"
CONFLICT, IN_USE, CARD_ENDED, INVALID = "flow_case_conflict", "flow_case_in_use", "card_ended", "invalid_case"
TITLE_MAX, GROUP_NAME_MAX = 512, 191       # a group name has to fit an index of every database
_LABEL = re.compile(r"TC-(\d+)", re.IGNORECASE)


def _plain(text) -> str:
    return " ".join(str(text or "").split())


def _version_mark(case: dict) -> str:
    return f"{case['case_id']}:{case['definition_version']}"


@dataclass(eq=False)
class _Line:
    """One line: its Flow case (None before the first change), the Flow cases it takes over at the next change, and its
    card cases, the card with the highest number first. ``titles``: every title it goes by. ``earlier_*``: Flow cases
    and card cases that are in no line any more and whose keys lead to this one."""
    flow: Optional[dict] = None
    taken_over: list = field(default_factory=list)
    cases: list = field(default_factory=list)
    titles: set = field(default_factory=set)
    earlier_flows: list = field(default_factory=list)
    earlier_cases: list = field(default_factory=list)

    @property
    def key(self) -> str:
        if self.flow:
            return self.flow["flow_case_id"]
        return min(self.cases, key=lambda case: (case["created_at"], case["case_id"]))["case_id"]

    @property
    def title(self) -> str:
        if self.flow and (self.flow["title_edited_at"] or not self.cases):
            return self.flow["title"]
        return self.cases[0]["title"]

    def content(self) -> dict:
        source = self.flow if not self.cases or self._changed_in_window_last() else self.cases[0]
        return {key: source[key] for key in store.DEFINITION_FIELDS}

    def _changed_in_window_last(self) -> bool:
        edited = graph_source_hooks.moment((self.flow or {}).get("content_edited_at"))
        if edited is None:
            return False
        changed = graph_source_hooks.moment(self.cases[0]["content_changed_at"])
        if changed == edited:              # times have whole seconds
            return self.flow["content_edited_over"] == _version_mark(self.cases[0])
        return changed is None or edited > changed

    def revision(self) -> int:
        """A number that differs whenever the title or the content does; small enough for a JavaScript number."""
        return int(request_sha([self.title, self.content()])[:12], 16)

    def take_over(self, other: "_Line") -> None:
        """``other`` is the same case: one line. Of what was set on both, the later title and content are kept."""
        self.cases += other.cases
        self.titles |= other.titles
        if other.flow is None:
            return
        kept, more = dict(self.flow), other.flow
        for edited_at, names in (("title_edited_at", ("title",)),
                                 ("content_edited_at", (*store.DEFINITION_FIELDS, "content_edited_over"))):
            if (more[edited_at] or "") > (kept[edited_at] or ""):
                kept.update({name: more[name] for name in (edited_at, *names)})
        kept["case_group_id"] = kept["case_group_id"] or more["case_group_id"]
        kept["set_in_window_at"] = max(kept["set_in_window_at"] or "", more["set_in_window_at"] or "") or None
        self.flow = kept
        self.taken_over += [more, *other.taken_over]


class _Window:
    """The lines of a Flow as they are now."""

    def __init__(self, flow_id: str):
        self.flow_id = flow_id
        self.cards = _live_cards(flow_id)
        self.groups = flow_case_store.list_groups(flow_id)
        self._numbers = card_numbers.numbers(flow_id)
        self._ended: dict[str, bool] = {}
        self._flow_cases = {row["flow_case_id"]: row for row in flow_case_store.list_flow_cases(flow_id)}
        self._gone: list[dict] = []              # card cases that were removed, or whose card was deleted
        self.lines = self._read_lines()
        self._by_key = self._read_keys()

    def _order(self, case: dict) -> tuple:
        return -(self._numbers.get(case["node_key"]) or 0), case["order_no"], case["case_label"]

    def _kept_id(self, flow_case_id: Optional[str]) -> Optional[str]:
        """The Flow case that stands for ``flow_case_id`` now."""
        row = self._flow_cases.get(flow_case_id)
        while row and row["merged_into"]:
            row = self._flow_cases.get(row["merged_into"])
        return row and row["flow_case_id"]

    def _read_lines(self) -> list[_Line]:
        own = {key: _Line(flow=row) for key, row in self._flow_cases.items() if not row["merged_into"]}
        found = list(own.values())
        for case in sorted(flow_case_store.list_card_cases(self.flow_id), key=self._order):
            if case["state"] != "active" or case["node_key"] not in self.cards:
                self._gone.append(case)
                continue
            line = own.get(self._kept_id(case["flow_case_id"]))
            if line is None:
                line = _Line()
                found.append(line)
            line.cases.append(case)
        lines: list[_Line] = []
        titled: dict[str, _Line] = {}
        for line in found:
            if not line.cases and not line.flow["set_in_window_at"]:
                continue                     # made only to link the cases of cards, and no card has one now
            line.titles = {_plain(title) for title in (line.title, *(case["title"] for case in line.cases))} - {""}
            same = sorted({titled[title] for title in line.titles if title in titled}, key=lines.index)
            if same:
                for other in (*same[1:], line):
                    same[0].take_over(other)
                    if other is not line:
                        lines.remove(other)
                line = same[0]
            else:
                lines.append(line)
            titled.update(dict.fromkeys(line.titles, line))
        for line in lines:
            line.cases.sort(key=self._order)
        return sorted(lines, key=lambda line: self._order(line.cases[0]) if line.cases else (1, 0, ""))

    def _read_keys(self) -> dict[str, _Line]:
        """The line of every key: the ids in the lines, then the ids that left them, which lead to the line with their
        title."""
        keys = {case["case_id"]: line for line in self.lines for case in line.cases}
        keys.update({row["flow_case_id"]: line for line in self.lines for row in (line.flow, *line.taken_over) if row})
        titled = {title: line for line in self.lines for title in line.titles}
        titles: dict[Optional[str], list] = {}
        for case in self._gone:
            titles.setdefault(self._kept_id(case["flow_case_id"]), []).append(case["title"])
        for flow_case_id, row in self._flow_cases.items():
            if flow_case_id in keys or row["merged_into"]:
                continue
            line = next((titled[_plain(title)] for title in (*titles.get(flow_case_id, ()), row["title"])
                         if _plain(title) in titled), None)
            if line:
                keys[flow_case_id] = line
                line.earlier_flows.append(row)
        for case in self._gone:
            flow_case_id = self._kept_id(case["flow_case_id"])
            line = keys.get(flow_case_id) if flow_case_id else titled.get(_plain(case["title"]))
            if line:
                keys[case["case_id"]] = line
                if not flow_case_id:
                    line.earlier_cases.append(case)
        return keys

    def ended(self, node_key: str) -> bool:
        if node_key not in self._ended:
            self._ended[node_key] = service.card_ended({"flow_id": self.flow_id, "node_key": node_key})
        return self._ended[node_key]

    def find(self, key) -> _Line:
        """The line of a key given out now or earlier."""
        line = self._by_key.get(self._kept_id(key) or key)
        if line is None:
            raise refuse(404, NOT_FOUND, key=key)
        return line

    def group(self, case_group_id) -> dict:
        found = next((row for row in self.groups if row["case_group_id"] == case_group_id), None)
        if found is None:
            raise refuse(404, GROUP_NOT_FOUND, group_id=case_group_id)
        return found

    def refuse_title(self, title: str, line: Optional[_Line] = None) -> None:
        for other in self.lines:
            if other is not line and title in other.titles:
                raise refuse(409, TITLE_TAKEN, key=other.key, title=title)

    def refuse_group_name(self, name: str, case_group_id: Optional[str] = None) -> None:
        if any(row["name"] == name and row["case_group_id"] != case_group_id for row in self.groups):
            raise refuse(409, GROUP_NAME_TAKEN, name=name)

    def shown(self, line: _Line) -> dict:
        content = line.content()
        return {"key": line.key, "title": line.title, "group_id": (line.flow or {}).get("case_group_id"),
                "check_method": content["check_method"], "timeout_sec": content["timeout_sec"],
                "cards": [{"node_key": case["node_key"], "card_no": self._numbers.get(case["node_key"]),
                           "card_title": self.cards[case["node_key"]].get("label") or "",
                           "ended": self.ended(case["node_key"]), "case_id": case["case_id"],
                           "case_label": case["case_label"]} for case in line.cases]}

    def shown_whole(self, line: _Line) -> dict:
        return {**self.shown(line), **line.content(), "revision": line.revision()}


def _live_cards(flow_id: str) -> dict[str, dict]:
    """The cards the Flow has now, the ones inside its subflows too: its draft's, else its latest revision's."""
    from flowgate.flow.graph.store import definition_store
    record = definition_store.draft(flow_id)
    if record is None:
        latest = definition_store.latest_revision_no(flow_id)
        record = definition_store.revision(flow_id, latest) if latest is not None else None
    return {node["node_key"]: node for node in (record or {}).get("nodes") or []}


def _shown_group(row: dict) -> dict:
    return {"group_id": row["case_group_id"], "name": row["name"]}


# ── what a request sends ───────────────────────────────────────────────────────────────────────────────────────────

def _name(value, name: str, limit: int) -> str:
    text = _plain(value) if isinstance(value, str) else ""
    if not text or len(text) > limit:
        raise refuse(422, INVALID, field=name)
    return text


def _content_fields(body: dict) -> dict:
    """The content fields of a request, ``procedure`` under its stored name."""
    raw = {("case_procedure" if key == "procedure" else key): value for key, value in body.items()}
    fields = {key: value for key, value in raw.items() if key in store.DEFINITION_FIELDS}
    for key, value in fields.items():
        if key != "timeout_sec" and value is not None and not isinstance(value, str):
            raise refuse(422, INVALID, field=key)
    return fields


def _keys(value) -> list[str]:
    if not isinstance(value, list) or not value or not all(isinstance(key, str) and key for key in value):
        raise refuse(422, INVALID, field="keys")
    return list(dict.fromkeys(value))


# ── reads ──────────────────────────────────────────────────────────────────────────────────────────────────────────

def _read(flow_id: str, body: Callable[[_Window], dict]) -> dict:
    from flowgate.flow.graph.canvas.flow_guard import with_read_snapshot
    return with_read_snapshot(lambda: body(_Window(flow_id)))


def list_lines(flow_id: str) -> dict:
    return _read(flow_id, lambda window: {"groups": [_shown_group(row) for row in window.groups],
                                          "cases": [window.shown(line) for line in window.lines]})


def get_line(flow_id: str, key: str) -> dict:
    return _read(flow_id, lambda window: window.shown_whole(window.find(key)))


# ── writes ─────────────────────────────────────────────────────────────────────────────────────────────────────────

def _write(flow_id: str, body: Callable[[_Window], object]):
    from flowgate.flow.graph.canvas.flow_guard import with_flow_guard
    return with_flow_guard(flow_id, lambda: body(_Window(flow_id)))


def _own(window: _Window, line: _Line, *, by: Optional[str]) -> str:
    """The line's Flow case id, made now when it has none, with every card case of the line pointing at it. What an
    earlier key of the line names is pointed at it too, so the key still leads here when the title is another."""
    if line.flow is None:
        line.flow = flow_case_store.insert_flow_case(window.flow_id, title=line.title, definition=line.content(), by=by)
    elif line.taken_over:
        flow_case_store.update_flow_case(line.flow["flow_case_id"], {
            key: line.flow[key] for key in flow_case_store.EDITED_FIELDS}, by=by)
    flow_case_id = line.flow["flow_case_id"]
    for row in (*line.taken_over, *line.earlier_flows):
        flow_case_store.update_flow_case(row["flow_case_id"], {"merged_into": flow_case_id}, by=by)
    flow_case_store.link_cases([case["case_id"] for case in (*line.cases, *line.earlier_cases)
                                if case["flow_case_id"] != flow_case_id], flow_case_id)
    line.taken_over, line.earlier_flows, line.earlier_cases = [], [], []
    return flow_case_id


def add(flow_id: str, body: dict, *, by: Optional[str]) -> dict:
    title, definition = _name(body.get("title"), "title", TITLE_MAX), _definition(_content_fields(body))

    def write(window: _Window) -> dict:
        group_id = body.get("group_id")
        if group_id is not None:
            window.group(group_id)
        window.refuse_title(title)
        now = now_iso()
        made = flow_case_store.insert_flow_case(flow_id, title=title, definition=definition, by=by,
                                                case_group_id=group_id, title_edited_at=now, content_edited_at=now,
                                                set_in_window_at=now)
        window = _Window(flow_id)
        return window.shown_whole(window.find(made["flow_case_id"]))
    return _write(flow_id, write)


def change(flow_id: str, key: str, body: dict, *, by: Optional[str]) -> dict:
    """Change a line and the cards that take changes: only the fields that differ from the line's content now."""
    unknown = set(body) - set(store.DEFINITION_FIELDS) - {"procedure", "title", "expected_revision"}
    if unknown:
        raise refuse(422, INVALID, fields=sorted(unknown))
    fields = _content_fields(body)
    sent_title = _name(body["title"], "title", TITLE_MAX) if "title" in body else None

    def write(window: _Window) -> dict:
        line = window.find(key)
        if str(body.get("expected_revision")) != str(line.revision()):
            raise refuse(409, CONFLICT, key=line.key, revision=line.revision())
        before = line.content()
        values = _definition(fields, before)
        changed = {name: value for name, value in values.items() if (value or None) != (before[name] or None)}
        title = None if sent_title is None or line.title in (sent_title, body["title"]) else sent_title
        if not changed and title is None:
            return window.shown_whole(line)
        if title is not None:
            window.refuse_title(title, line)
        flow_case_id = _own(window, line, by=by)
        _reflect(window, line, changed, title, by=by)
        now = now_iso()
        sets = {"set_in_window_at": now}
        if title is not None:
            sets.update(title=title, title_edited_at=now)
        if changed:
            sets.update(values, content_edited_at=now,
                        content_edited_over=_version_mark(line.cases[0]) if line.cases else None)
        flow_case_store.update_flow_case(flow_case_id, sets, by=by)
        window = _Window(flow_id)
        return window.shown_whole(window.find(flow_case_id))
    return _write(flow_id, write)


def _reflect(window: _Window, line: _Line, changed: dict, title: Optional[str], *, by: Optional[str]) -> None:
    """Hand the change to the line's cards that are neither ended nor discarded, as a change of their case."""
    discarded = frozenset(graph_execution_hooks.call("discarded_nodes", window.flow_id) or ())
    for case in line.cases:
        if case["node_key"] in discarded or window.ended(case["node_key"]):
            continue
        sent = {**changed, "expected_definition_version": case["definition_version"]} if changed else {}
        if title is not None:
            sent["title"] = title
        try:
            case.update(service.update_case(case, sent, by=by))
        except HTTPException as exc:
            if isinstance(exc.detail, dict) and exc.detail.get("error") == "definition_version_conflict":
                raise refuse(409, CONFLICT, key=line.key) from exc      # the card changed it at the same time
            raise


def delete(flow_id: str, key: str) -> None:
    def write(window: _Window) -> None:
        line = window.find(key)
        if line.cases:
            raise refuse(409, IN_USE, key=line.key)
        for row in (line.flow, *line.taken_over):
            flow_case_store.delete_flow_case(row["flow_case_id"])
    _write(flow_id, write)


def put_in_card(flow_id: str, node_key: str, keys, *, by: Optional[str], user_id: Optional[str],
                locale: Optional[str] = None) -> dict:
    """New cases of the card's scenario, made when it has none, from the lines of ``keys``: their definition only. A
    line the card has already is skipped."""
    keys = _keys(keys)

    def write(window: _Window) -> dict:
        _, node = _test_card(flow_id, node_key, window.cards.get(node_key))
        if window.ended(node_key):
            raise refuse(409, CARD_ENDED, node_key=node_key)
        lines: list[_Line] = []
        skipped = []
        for key in keys:
            line = window.find(key)
            if line in lines or any(case["node_key"] == node_key for case in line.cases):
                skipped.append(key)
            else:
                lines.append(line)
        if not lines:
            return {"added": [], "skipped": skipped}
        scenario = service.ensure_scenario_held(flow_id, node, by=user_id, locale=locale, created_via="human")
        held = store.list_cases(scenario["scenario_id"], include_removed=True)
        used = [int(match[1]) for match in (_LABEL.fullmatch(case["case_label"]) for case in held) if match]
        last = max((case["order_no"] for case in held), default=0)
        cases = service.register_cases(scenario, [
            {**line.content(), "case_label": f"TC-{number:03d}", "title": line.title,
             "order_no": last + 1 if last else 0}
            for number, line in enumerate(lines, start=max(used, default=0) + 1)], by=by)
        for line, case in zip(lines, cases):
            flow_case_store.link_cases([case["case_id"]], _own(window, line, by=by))
        return {"added": [case["case_id"] for case in cases], "skipped": skipped}
    return _write(flow_id, write)


# ── groups ─────────────────────────────────────────────────────────────────────────────────────────────────────────

def add_group(flow_id: str, name, *, by: Optional[str]) -> dict:
    name = _name(name, "name", GROUP_NAME_MAX)

    def write(window: _Window) -> dict:
        window.refuse_group_name(name)
        row = flow_case_store.insert_group(flow_id, name, by=by)
        if row is None:
            raise refuse(409, GROUP_NAME_TAKEN, name=name)
        return _shown_group(row)
    return _write(flow_id, write)


def rename_group(flow_id: str, case_group_id: str, name, *, by: Optional[str]) -> dict:
    name = _name(name, "name", GROUP_NAME_MAX)

    def write(window: _Window) -> dict:
        row = window.group(case_group_id)
        window.refuse_group_name(name, case_group_id)
        flow_case_store.rename_group(case_group_id, name, by=by)
        return _shown_group({**row, "name": name})
    return _write(flow_id, write)


def delete_group(flow_id: str, case_group_id: str) -> None:
    def write(window: _Window) -> None:
        window.group(case_group_id)
        # a line that is several Flow cases until its next change would show the group of another one instead
        flow_case_store.delete_group(case_group_id, also_leave=[
            row["flow_case_id"] for line in window.lines if line.flow and line.flow["case_group_id"] == case_group_id
            for row in line.taken_over])
    _write(flow_id, write)


def assign(flow_id: str, body: dict, *, by: Optional[str]) -> None:
    """Put the lines in a group, or with ``group_id`` null in none."""
    keys = _keys(body.get("keys"))
    if "group_id" not in body:
        raise refuse(422, INVALID, field="group_id")
    group_id = body["group_id"]

    def write(window: _Window) -> None:
        if group_id is not None:
            window.group(group_id)
        sets = {"case_group_id": group_id, **({"set_in_window_at": now_iso()} if group_id is not None else {})}
        for line in dict.fromkeys(window.find(key) for key in keys):
            if line.flow or group_id is not None:
                flow_case_store.update_flow_case(_own(window, line, by=by), sets, by=by)
    _write(flow_id, write)
