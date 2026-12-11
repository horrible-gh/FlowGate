"""Checks of the TS brief line (flowgate.v02test.0081 0041-T) that need no pytest.

Run from ``server/`` as::

    python3 tools/verify_ts_brief_0081.py

1. Migration 216 on an in-memory SQLite DB (stdlib ``sqlite3``): 145 refuses a ``brief`` line, 216 keeps every row,
   the doc_id index and the group cleanup trigger, admits ``brief``, still refuses an unknown slot, and runs again.
2. The three dialects hold migration 216.
3. The brief / scenario stage rules (``slots``, ``fields``, ``stage_assignment.stage_plan_of``) and the brief section
   of the two AI prompts (``invoke_mention_service.prepend_brief_section``). A module that cannot be imported on this
   host is reported as SKIP with its error; the exit code is 1 when any check fails, 0 otherwise.
"""
from __future__ import annotations

import os
import sqlite3
import sys
from pathlib import Path

SERVER_DIR = Path(__file__).resolve().parents[1]
MIGRATIONS = SERVER_DIR / "sql" / "migrations"
NAME = "216_graph_node_documents_brief_slot.sql"
for key, value in {"TESTING": "1", "SECRET_KEY": "test-secret-key-for-testing-only-32c", "ALLOWED_ORIGIN": "*",
                   "CONTEXT": "/flowgate", "DB_TYPE": "sqlite3"}.items():
    os.environ.setdefault(key, value)
os.chdir(SERVER_DIR)
sys.path.insert(0, str(SERVER_DIR))

failures: list[str] = []


def check(label: str, ok: bool, detail: object = "") -> None:
    print(("PASS " if ok else "FAIL ") + label + (f" -> {detail!r}" if not ok and detail != "" else ""))
    if not ok:
        failures.append(label)


def _insert(conn, slot, doc_type="T", node="n1", group="g1"):
    conn.execute("INSERT INTO graph_node_documents (group_id, node_key, slot, doc_type, doc_id, owned, ordinal, "
                 "created_at, created_by) VALUES (?, ?, ?, ?, ?, 1, 0, 't', 'u')", (group, node, slot, doc_type,
                                                                                f"{group}.{node}.{slot}"))


def migration() -> None:
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE groups (group_id TEXT PRIMARY KEY)")
    conn.executemany("INSERT INTO groups VALUES (?)", [("g1",), ("g2",)])
    conn.executescript((MIGRATIONS / "sqlite" / "145_graph_node_documents.sql").read_text(encoding="utf-8"))
    for slot, doc_type in (("scenario", "TS"), ("report", "TSR"), ("instruction", "TS")):
        _insert(conn, slot, doc_type)
    _insert(conn, "instruction", "T", node="n2", group="g2")
    before = conn.execute("SELECT * FROM graph_node_documents ORDER BY group_id, node_key, slot").fetchall()
    try:
        _insert(conn, "brief")
        check("145 refuses a brief line (the reported defect)", False, "inserted")
    except sqlite3.IntegrityError as exc:
        check("145 refuses a brief line (the reported defect)", "CHECK" in str(exc), str(exc))
    sql = (MIGRATIONS / "sqlite" / NAME).read_text(encoding="utf-8")
    for run in (1, 2):
        conn.executescript(sql)
        after = conn.execute("SELECT * FROM graph_node_documents ORDER BY group_id, node_key, slot").fetchall()
        check(f"216 run {run} keeps every row", after == before, after)
    _insert(conn, "brief")
    check("216 admits a brief line", conn.execute(
        "SELECT doc_type FROM graph_node_documents WHERE slot = 'brief'").fetchall() == [("T",)])
    try:
        _insert(conn, "unknown")
        check("216 still refuses an unknown slot", False, "inserted")
    except sqlite3.IntegrityError:
        check("216 still refuses an unknown slot", True)
    names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE tbl_name IN ('graph_node_documents', "
                                        "'groups') AND type IN ('index', 'trigger')")}
    check("216 keeps the doc_id index and the cleanup trigger",
          {"idx_graph_node_documents_doc", "trg_graph_node_documents_group_deleted"} <= names, names)
    check("no replacement table is left", conn.execute(
        "SELECT COUNT(*) FROM sqlite_master WHERE name = 'graph_node_documents_new'").fetchone()[0] == 0)
    conn.execute("PRAGMA foreign_keys=OFF")
    conn.execute("DELETE FROM groups WHERE group_id = 'g1'")
    check("the cleanup trigger still removes a deleted group's lines", conn.execute(
        "SELECT DISTINCT group_id FROM graph_node_documents").fetchall() == [("g2",)])


def dialects() -> None:
    for dialect in ("sqlite", "postgres", "mysql"):
        path = MIGRATIONS / dialect / NAME
        check(f"{dialect} holds {NAME} with brief", path.is_file() and "'brief'" in path.read_text(encoding="utf-8"))


def rules() -> None:
    from flowgate.flow.card.documents import slots
    from flowgate.flow.card.settings import fields

    mark = {slots.BRIEF_SETTING: True}
    for stored, omitted in (({}, True), ({"instruction": "use"}, True), ({"instruction": "omit"}, True),
                            ({"instruction": "use", **mark}, False), ({"instruction": "omit", **mark}, True)):
        check(f"brief_omitted({stored}) == {omitted}", slots.brief_omitted(stored) is omitted)
    for stored, omitted in (({}, False), ({"instruction": "omit"}, True), ({"instruction": "use"}, False),
                            ({"instruction": "omit", **mark}, False)):
        check(f"scenario_omitted({stored}) == {omitted}", slots.scenario_omitted(stored) is omitted)
    check("TS lines are brief(T) / scenario(TS) / report(TSR)",
          [(s.slot, s.doc_type, s.author) for s in slots.card_slots("document", "TS")]
          == [("brief", "T", "human"), ("scenario", "TS", "run"), ("report", "TSR", "run")])
    check("the brief is no approval line", [s.slot for s in slots.approval_slots("document", "TS")]
          == ["scenario", "report"])

    def shown(kind, stored):
        f = fields.view(kind, stored, (0, 1))["instruction"]
        return f["value"], f["stored"], f["default"]
    check("a new test card shows its brief omitted by default", shown(fields.TEST, {}) == ("omit", False, "omit"))
    check("an earlier stored test value is not shown as the brief's", shown(fields.TEST, {"instruction": "use"})
          == ("omit", False, "omit"))
    check("a brief saved use is shown use", shown(fields.TEST, {"instruction": "use", **mark}) == ("use", True, "omit"))
    check("a run card's instruction is unchanged", shown(fields.RUN, {"instruction": "omit"}) == ("omit", True, "use"))

    try:
        from flowgate.flow.card.settings.stages import assignment as stage_assignment
    except Exception as exc:  # noqa: BLE001 - a host without the server's packages
        print(f"SKIP stage_plan_of: {type(exc).__name__}: {exc}")
    else:
        node = {"node_key": "k", "node_type": "document", "doc_type": "TS"}
        # F172: a test card runs in one stage unless scenario_pre_approval is set.
        pre = {"scenario_pre_approval": True}
        for stored, first in (({}, None), ({"instruction": "omit"}, None), ({"instruction": "use"}, None),
                              ({"instruction": "omit", **mark}, None), ({"instruction": "use", **mark}, None),
                              (pre, "TS"), ({"instruction": "omit", **pre}, None),
                              ({"instruction": "use", **pre}, "TS"),
                              ({"instruction": "omit", **mark, **pre}, "TS"),
                              ({"instruction": "use", **mark, **pre}, "TS")):
            plan = stage_assignment.stage_plan_of(fields.TEST, node, stored)
            check(f"stage_plan_of(TS, {stored}) == ({first}, TSR)",
                  plan == {"instruction_type": first, "result_type": "TSR"}, plan)
    try:
        from flowgate.ai.prompt import invoke_mention as ims
    except Exception as exc:  # noqa: BLE001
        print(f"SKIP prepend_brief_section: {type(exc).__name__}: {exc}")
    else:
        check("a written brief goes before the prompt", ims.prepend_brief_section("MENTION", "  ## 범위\n- a  ", "ko")
              == "## 지시서\n---\n## 범위\n- a" + ims.SECTION_SEPARATOR + "MENTION")
        check("a blank brief leaves the prompt unchanged", ims.prepend_brief_section("MENTION", " \n ", "ko")
              == "MENTION")


def main() -> int:
    print(f"python {sys.version.split()[0]}, sqlite {sqlite3.sqlite_version}")
    migration()
    dialects()
    rules()
    print(f"{len(failures)} failed" if failures else "all checks passed")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
