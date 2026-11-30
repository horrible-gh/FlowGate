"""F81-24 stdlib-only check of the comment-only report save (no pytest / server deps needed).

Runs ``test_run_service.save_overall_comment`` and the route's comment-only branch condition
from source with stubbed collaborators. The pytest route tests live in
``tests/flowgate/test_test_card_rework_0081.py``; this tool is for hosts without pytest.
Usage (cwd ``server``): python3 tools/verify_overall_comment_0081.py
"""
import ast
import json
import sys
import threading
import types
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
SERVICE = ROOT / "modules/flow_gate/services/test_run_service.py"
ROUTES = ROOT / "modules/flow_gate/api/v1/test_run_routes.py"
results = []


def check(name, ok, detail=""):
    results.append(ok)
    print(("PASS " if ok else "FAIL ") + name + (f" -- {detail}" if detail and not ok else ""))


def function(path, name):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name == name:
            return node
    raise SystemExit(f"{name} not found in {path}")


class HttpError(Exception):
    def __init__(self, status_code, code, **payload):
        super().__init__(code)
        self.status_code, self.code, self.payload = status_code, code, payload


class Store:
    def __init__(self, doc=None, run=None, regen=None):
        self.doc, self.run, self.regen = doc, run, regen
        self.meta_writes, self.inserts, self.regen_calls, self.reads = [], [], [], []


def load(store):
    fn = function(SERVICE, "save_overall_comment")
    module = ast.Module(body=[fn], type_ignores=[])
    changes = types.ModuleType("modules.flow_gate.services.test_card_changes")

    def regenerate(doc):
        store.regen_calls.append(doc["doc_id"])
        if isinstance(store.regen, Exception):
            raise store.regen
        return store.regen
    changes.regenerate = regenerate
    for name in ("modules", "modules.flow_gate", "modules.flow_gate.services"):
        sys.modules.setdefault(name, types.ModuleType(name))
    sys.modules["modules.flow_gate.services.test_card_changes"] = changes
    sys.modules["modules.flow_gate.services"].test_card_changes = changes
    ns = {
        "json": json, "Optional": None,
        "logger": SimpleNamespace(warning=lambda *a, **kw: None),
        "_admission_lock": threading.RLock(),
        "_http_error": lambda status, code, **kw: HttpError(status, code, **kw),
        "db_docs": SimpleNamespace(get_by_id=lambda doc_id: store.reads.append(doc_id) or store.doc),
        "process_service": SimpleNamespace(is_group_disposed=lambda gid: gid == "disposed"),
        "db_test_runs": SimpleNamespace(
            latest_spec_run=lambda doc_id, revision_no=None: store.run,
            set_run_result_meta=lambda run_id, meta: store.meta_writes.append((run_id, meta)),
            insert_spec_run=lambda **kw: store.inserts.append(kw)),
        "test_spec_service": SimpleNamespace(
            load_result_meta=lambda raw: json.loads(raw) if raw else {}),
    }
    exec(compile(module, str(SERVICE), "exec"), ns)
    return ns["save_overall_comment"]


TS = {"doc_id": "ts", "type_code": "TS", "group_id": "g"}
RUN = {"run_id": "r1", "result_meta": json.dumps({"overall_comment": "old", "counts": {"pass": 1}})}


def call(store, comment):
    try:
        return load(store)(doc_id="ts", overall_comment=comment), None
    except HttpError as exc:
        return None, exc


store = Store(TS, dict(RUN), regen="tsr-1")
out, err = call(store, "  new comment  ")
check("comment only: saved without error", err is None and out["ok"] is True, repr(err))
meta = json.loads(store.meta_writes[0][1]) if store.meta_writes else {}
check("comment only: latest record meta updated", meta.get("overall_comment") == "new comment", meta)
check("comment only: other meta kept", meta.get("counts") == {"pass": 1}, meta)
check("comment only: no new record", store.inserts == [])
check("comment only: report regenerated", store.regen_calls == ["ts"] and out["tsr_doc_id"] == "tsr-1")
check("comment only: response", out["run_id"] == "r1" and out["report_error"] is None, out)

store = Store(TS, dict(RUN), regen="tsr-1")
out, err = call(store, "x" * 5000)
check("long comment cut at 4000", err is None and len(json.loads(store.meta_writes[0][1])["overall_comment"]) == 4000)

store = Store(TS, dict(RUN), regen=OSError("storage down"))
out, err = call(store, "kept")
check("regeneration failure keeps the saved comment", err is None and store.meta_writes
      and out["report_error"] == "report_regeneration_deferred", repr(err))

store = Store(TS, None)
out, err = call(store, "no record")
check("no record: 409 overall_comment_no_run", err is not None and (err.status_code, err.code) == (409, "overall_comment_no_run"), repr(err))
check("no record: nothing written", store.meta_writes == [] and store.regen_calls == [])

for comment in ("", "   ", None):
    store = Store(TS, dict(RUN))
    out, err = call(store, comment)
    check(f"empty comment {comment!r}: 422 spec_results_required",
          err is not None and (err.status_code, err.code) == (422, "spec_results_required") and not store.meta_writes, repr(err))
    check(f"empty comment {comment!r}: refused before any lookup", store.reads == [], store.reads)

store = Store(None, dict(RUN))
out, err = call(store, "c")
check("missing doc: 404", err is not None and err.status_code == 404, repr(err))
store = Store({**TS, "type_code": "TSR"}, dict(RUN))
out, err = call(store, "c")
check("non-TS: 422 no_test_cases", err is not None and err.code == "no_test_cases", repr(err))
store = Store({**TS, "group_id": "disposed"}, dict(RUN))
out, err = call(store, "c")
check("disposed group: 409", err is not None and err.code == "group_disposed", repr(err))

# Route: the comment-only branch condition and its position before record_spec_results.
route = function(ROUTES, "post_test_results")
branch = None
for node in ast.walk(route):
    if isinstance(node, ast.If) and "save_overall_comment" in ast.unparse(node):
        branch = node
        break
check("route: comment-only branch exists", branch is not None)
record_line = next(n.lineno for n in ast.walk(route) if isinstance(n, ast.Call)
                   and ast.unparse(n.func).endswith("record_spec_results"))
check("route: branch runs before record_spec_results", branch is not None and branch.lineno < record_line)
cond = compile(ast.Expression(branch.test), "cond", "eval")
# Every request without results/junit_xml takes the branch (an empty comment is refused there
# with 422 before any Basis measurement); requests with results keep the existing flow.
cases = [
    ({"results": [], "junit_xml": None, "overall_comment": "c"}, True),
    ({"results": None, "junit_xml": None, "overall_comment": "c"}, True),
    ({"results": [], "junit_xml": None, "overall_comment": "  "}, True),
    ({"results": [], "junit_xml": None, "overall_comment": ""}, True),
    ({"results": [], "junit_xml": None, "overall_comment": None}, True),
    ({"results": None, "junit_xml": None, "overall_comment": None}, True),
    ({"results": [{"case_id": "TC-001"}], "junit_xml": None, "overall_comment": "c"}, False),
    ({"results": [], "junit_xml": "<testsuite/>", "overall_comment": "c"}, False),
]
for fields, expected in cases:
    got = bool(eval(cond, {}, {"body": SimpleNamespace(**fields)}))
    check(f"route branch {fields} -> {expected}", got == expected, got)

print(f"{sum(results)} PASS, {len(results) - sum(results)} FAIL")
sys.exit(0 if all(results) else 1)
