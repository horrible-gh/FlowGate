"""source-level guards for the Graph Workflow package.

(one responsibility per file, fixed dependency direction, pure domain) with the
numbers, and the v0.1 touch points of the design: route registration (S1~S5) and the
S4 engine-router delegation calls (one import + one call per contact). S5's document node
executor only calls the existing token service (D0004 §2.2 "호출만").
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

SERVER = Path(__file__).resolve().parents[3]
PKG = SERVER / "flowgate" / "flow" / "graph"
PKG_MOD = "flowgate.flow.graph"

SERVER_GRAPH_FILE_MAX_LINES = 400
SERVER_GRAPH_ROUTE_FILE_MAX_LINES = 250

LAYERS = ("api", "services", "projection", "store", "domain")
# directory under flowgate/flow/graph -> the Graph layer it holds. The other directories there
# (policies, read, run, time_machine, validation) are the v0.2 graph packages, not these layers.
LAYER_DIRS = {
    "http": "api",
    "canvas": "services", "engine": "services", "ports": "services",
    "projection": "projection",
    "store": "store",
    "model": "domain",
}
# hook ports that sit in ports/ but came from the old tree's shared services, not from the Graph package
NOT_GRAPH = ("ports/graph_execution_hooks.py", "ports/graph_source_hooks.py")
NOT_GRAPH_MODULES = tuple(f"{PKG_MOD}.{rel[:-3].replace('/', '.')}" for rel in NOT_GRAPH)
# the v0.2 packages under flowgate/ (everything else there came from the old tree)
V02_PACKAGES = (
    "ai/roles", "delivery/gate/decisions", "flow/card/completion", "flow/card/document_edit",
    "flow/card/documents", "flow/card/intervention", "flow/card/memos", "flow/card/merge",
    "flow/card/settings", "flow/graph/policies", "flow/graph/read", "flow/graph/run",
    "flow/graph/time_machine", "flow/graph/validation", "flow/workplan/deploy",
    "interaction/chat/control", "interaction/chat/session",
)
V02_MODULES = tuple("flowgate." + p.replace("/", ".") for p in V02_PACKAGES)
# a line that names the Graph package (by its old name or by one of its layers' module paths)
GRAPH_NAME = re.compile(
    r"graph_workflow|flowgate\.flow\.graph(?: import |\.(?:http|canvas|engine|projection|store|model)\b"
    r"|\.ports\b(?!\.graph_(?:execution|source)_hooks| import graph_(?:execution|source)_hooks\b))")
# layer -> Graph layers it may import (dependency flow)
ALLOWED_GRAPH_LAYERS = {
    "api": {"api", "services", "domain"},
    "services": {"services", "projection", "store", "domain"},
    "projection": {"projection", "domain"},
    "store": {"store"},
    "domain": {"domain"},
}
# layer -> old-tree (non-Graph, non-v0.2) module prefixes it may import
ALLOWED_OUTSIDE = {
    "api": ("flowgate.ai.source.auth_outbound", "flowgate.account.identity.rbac.permission"),
    "services": (
        "flowgate.infra.db.connection", "flowgate.workspace.project.repository.groups", "flowgate.workspace.document.repository.documents",
        "flowgate.infra.events", "flowgate.flow.workplan.plan.apply",
        "flowgate.workspace.document.workflow.process", "flowgate.account.identity.tokens.service",
        # S5 AI node start: the existing AI invoke and its mention, called only.
        "flowgate.ai.invoke.service", "flowgate.ai.prompt.mention.service",
        # the card memo port the AI node start's mention asks (stdlib only, the design).
        "flowgate.flow.card.identity.card_memo_hooks",
        # T-B1e: the body precheck the AI node start's mention asks, called only.
        "flowgate.ai.invoke.start_precheck",
        # T-B4d: the card title port (inbox candidate) and the mention's title request wording.
        "flowgate.flow.card.identity.node_title_hooks",
        # card display ids: the draft save numbers new cards, the Canvas read carries their ids.
        "flowgate.flow.card.identity.card_numbers",
    ),
    "projection": (
        "flowgate.workspace.document.repository.documents", "flowgate.workspace.project.repository.groups", "flowgate.flow.workflow.repository.workflow_sequences",
        "flowgate.infra.db.connection",
    ),
    "store": ("flowgate.infra.db.connection",),
    "domain": (),
}


def _files():
    files = [PKG / "__init__.py"]
    for directory in LAYER_DIRS:
        files += [p for p in (PKG / directory).rglob("*.py")
                  if "__pycache__" not in p.parts and p.relative_to(PKG).as_posix() not in NOT_GRAPH]
    return sorted(files)


def _layer(path: Path) -> str:
    rel = path.relative_to(PKG).parts
    return LAYER_DIRS[rel[0]] if len(rel) > 1 else "package"


def _from_old_tree(spec: str) -> bool:
    """A module that came from the old tree (the v0.2 packages did not)."""
    return spec.startswith("flowgate.") and not any(spec == m or spec.startswith(m + ".") for m in V02_MODULES)


def _imports(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    base = ".".join([PKG_MOD, *path.relative_to(PKG).with_suffix("").parts[:-1]])
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            out += [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                parts = base.split(".")
                parts = parts[: len(parts) - (node.level - 1)]
                module = ".".join(parts + ([node.module] if node.module else []))
            else:
                module = node.module or ""
            # `from pkg import mod` names a module: check pkg.mod (pkg.Name for plain names).
            out += [f"{module}.{a.name}" for a in node.names]
    return out


def test_every_file_stays_small():
    for path in _files():
        lines = len(path.read_text(encoding="utf-8").splitlines())
        limit = SERVER_GRAPH_ROUTE_FILE_MAX_LINES if path.name.endswith("_routes.py") else SERVER_GRAPH_FILE_MAX_LINES
        assert lines <= limit, f"{path.relative_to(SERVER)}: {lines} > {limit}"


def test_dependency_direction():
    for path in _files():
        layer = _layer(path)
        if layer == "package":
            continue
        assert layer in LAYERS, path
        for spec in _imports(path):
            where = f"{path.relative_to(SERVER)}: {spec}"
            if spec.startswith(PKG_MOD + ".") and not spec.startswith(NOT_GRAPH_MODULES):
                target = spec[len(PKG_MOD) + 1:].split(".")[0]
                if target in LAYER_DIRS:
                    assert LAYER_DIRS[target] in ALLOWED_GRAPH_LAYERS[layer], where
            elif _from_old_tree(spec):
                assert spec.startswith(ALLOWED_OUTSIDE[layer]), where
            elif spec.split(".")[0] in ("fastapi", "starlette", "pydantic"):
                assert layer == "api", where


def test_domain_is_pure_standard_library():
    for path in (PKG / "model").rglob("*.py"):
        for spec in _imports(path):
            top = spec.split(".")[0]
            assert spec.startswith(PKG_MOD + ".model") or top in {
                "__future__", "dataclasses", "typing", "math", "itertools", "collections",
            }, f"{path.name}: {spec}"


def test_store_writes_only_graph_tables():
    import re

    for path in (PKG / "store").rglob("*.py"):
        src = path.read_text(encoding="utf-8")
        for table in re.findall(r"(?:INSERT INTO|(?<!DO )UPDATE|DELETE FROM)\s+(\w+)", src):
            assert table.startswith("graph_"), f"{path.name} writes {table}"


# Graph routers registered beside the Graph workflow's own (flowgate.flow.graph.http): the AI graph read
# (flow/graph/read) and the Graph Time Machine (flow/graph/time_machine). They are not 0045's touch point.
OTHER_GRAPH_ROUTERS = ("_ai_graph_read_router", "_graph_time_machine_router")


def test_route_registration_is_the_only_main_py_touch_point():
    main = (SERVER / "flowgate" / "app" / "routers.py").read_text(encoding="utf-8")
    graph_lines = [line.strip() for line in main.splitlines()
                   if "graph" in line.lower() and not line.lstrip().startswith("#")
                   and not any(name in line for name in OTHER_GRAPH_ROUTERS)]
    assert graph_lines == [
        "from flowgate.flow.graph.http.canvas_routes import router as _graph_canvas_router",
        "from flowgate.flow.graph.http.graph_routes import router as _graph_definition_router",
        "from flowgate.flow.graph.http.run_routes import router as _graph_run_router",
        'app.include_router(_graph_canvas_router, prefix=f"{CONTEXT}", tags=["GraphCanvas"])',
        'app.include_router(_graph_definition_router, prefix=f"{CONTEXT}", tags=["GraphDefinition"])',
        'app.include_router(_graph_run_router, prefix=f"{CONTEXT}", tags=["GraphRun"])',
    ]


# v0.1 file -> number of contacts in it. Each contact is a delegation call to
# flowgate.flow.graph.http.v01_contact (decide / sequence save / advance / inbox / review).
# + the R↔B root-type conversion (guarded like a sequence save).
V01_CONTACT_FILES = {
    "flowgate/flow/workflow/decision/routes.py": 3,
    "flowgate/workspace/document/inbox/routes.py": 1,
    "flowgate/flow/workflow/pipeline/routes.py": 1,
    "flowgate/workspace/document/core/routes.py": 1,
}


def test_v01_contacts_are_thin_delegation_calls():
    for rel, contacts in V01_CONTACT_FILES.items():
        src = (SERVER / rel).read_text(encoding="utf-8")
        lines = [line for line in src.splitlines() if "graph" in line.lower()]
        imports = [line for line in lines if "import v01_contact as _graph_contact" in line]
        calls = [line for line in lines if "_graph_contact." in line]
        assert len(imports) == 1, rel
        assert len(calls) == contacts, (rel, calls)
        # nothing else of the Graph package reaches v0.1 code
        assert all(not GRAPH_NAME.search(line) or line in imports for line in lines), rel
    # the v0.1 contact set is closed: no other v0.1 module (old tree, outside the Graph package) imports it
    package = SERVER / "flowgate"
    graph_files = set(_files())
    for path in package.rglob("*.py"):
        inner = path.relative_to(package).as_posix()
        if path in graph_files or inner == "__init__.py" or "__pycache__" in path.parts \
                or any(inner.startswith(p + "/") for p in V02_PACKAGES):
            continue
        rel = path.relative_to(SERVER).as_posix()
        if GRAPH_NAME.search(path.read_text(encoding="utf-8")):
            assert rel in V01_CONTACT_FILES or rel == "flowgate/infra/events/event_types.py", rel


def test_definition_store_never_rewrites_a_revision():
    """DB0010 I-05: no UPDATE / DELETE statement on the revision tables."""
    import re

    for path in (PKG / "store").rglob("*.py"):
        src = path.read_text(encoding="utf-8")
        assert not re.search(r"(?:UPDATE|DELETE FROM)\s+graph_revision", src), path.name


def test_graph_tables_of_each_migration_are_the_same_in_three_dialects():
    import re

    expected = {
        "142_graph_definitions.sql": [
            "graph_drafts", "graph_draft_nodes", "graph_draft_edges",
            "graph_revisions", "graph_revision_nodes", "graph_revision_edges",
        ],
        "143_graph_engine_assignment.sql": ["graph_assignments", "graph_root_bindings"],
        "144_graph_runs.sql": [
            "graph_runs", "graph_run_policy_entries", "graph_node_runs",
            "graph_run_token_map", "graph_run_events", "graph_propagations",
        ],
    }
    for name, tables in expected.items():
        found = {}
        for dialect in ("sqlite", "postgres", "mysql"):
            sql = (SERVER / "sql" / "migrations" / dialect / name).read_text(encoding="utf-8")
            found[dialect] = re.findall(r"CREATE TABLE IF NOT EXISTS (\w+)", sql)
            assert ("CREATE TRIGGER" in sql) == (dialect == "sqlite"), (name, dialect)
            assert not re.search(r"\b(ALTER|DROP|UPDATE)\b", sql), (name, dialect)
        assert found["sqlite"] == found["postgres"] == found["mysql"] == tables, name


def test_migration_141_has_the_same_tables_in_three_dialects():
    import re

    names = {}
    for dialect in ("sqlite", "postgres", "mysql"):
        sql = (SERVER / "sql" / "migrations" / dialect / "141_graph_layout_identity.sql").read_text(encoding="utf-8")
        names[dialect] = re.findall(r"CREATE TABLE IF NOT EXISTS (\w+)", sql)
        assert ("CREATE TRIGGER" in sql) == (dialect == "sqlite"), dialect
    assert names["sqlite"] == names["postgres"] == names["mysql"] == [
        "graph_flow_guards", "graph_node_positions", "graph_viewports",
        "graph_identity_records", "graph_identity_rows", "graph_retired_node_keys",
    ]
