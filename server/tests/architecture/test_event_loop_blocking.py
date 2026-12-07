"""No blocking work inside an ``async def`` that runs on the event loop; known cases are listed and only shrink.

FastAPI runs an ``async def`` route handler (and ``BaseHTTPMiddleware.dispatch``) directly on the event loop, so one
synchronous database or filesystem call in it holds up every concurrent request. A plain ``def`` handler runs in the
thread pool. Either make the handler a plain ``def`` or hand the blocking call to ``anyio.to_thread.run_sync`` /
``run_in_executor`` / ``run_in_threadpool``.

Two things the detector follows: a call into a function of the same module (``async def inbox()`` that only calls
``_handle_new()`` blocks one level down), and ``await`` is no escape (awaiting a local coroutine stays on the loop).
It parses source only: no app, no database, no network.
"""
import ast

import pytest

# Module names whose attribute calls mean synchronous database or filesystem work: named, or by suffix / prefix.
SYNC_MODULES = {"service", "process_service", "remote_tool_service", "content_search_service", "dashboard_service",
                "git_service", "test_run_service", "_db", "db"}
SYNC_SUFFIXES = ("_service", "_store")
SYNC_PREFIXES = ("db_",)
BLOCKING_CALLS = {"open", "get_store"}
BLOCKING_OS_FUNCS = {"makedirs", "mkdir", "remove", "unlink", "rename", "replace", "rmdir", "listdir"}
BLOCKING_PATH_METHODS = {"write_text", "read_text", "write_bytes", "read_bytes"}
# The calls whose arguments run in a worker thread: the one real escape.
OFFLOAD_CALLS = {"run_sync", "to_thread", "run_in_executor", "run_in_threadpool"}
HTTP_METHODS = {"get", "post", "put", "patch", "delete", "head", "options", "websocket", "api_route"}
OPT_OUT = "noqa: event-loop-blocking"


def root_name(node) -> "str | None":
    while isinstance(node, ast.Attribute):
        node = node.value
    return node.id if isinstance(node, ast.Name) else None


def called_name(call: ast.Call) -> "str | None":
    if isinstance(call.func, ast.Name):
        return call.func.id
    return call.func.attr if isinstance(call.func, ast.Attribute) else None


def is_sync_module(root: "str | None") -> bool:
    return bool(root) and (root in SYNC_MODULES or root.endswith(SYNC_SUFFIXES) or root.startswith(SYNC_PREFIXES))


def blocking_reason(call: ast.Call) -> "str | None":
    func = call.func
    if isinstance(func, ast.Name):
        return f"{func.id}() blocking I/O" if func.id in BLOCKING_CALLS else None
    if not isinstance(func, ast.Attribute):
        return None
    root = root_name(func)
    if is_sync_module(root):
        return f"{root}.{func.attr}() synchronous service or database call"
    if root == "os" and func.attr in BLOCKING_OS_FUNCS:
        return f"os.{func.attr}() blocking filesystem call"
    if func.attr in BLOCKING_PATH_METHODS or func.attr in BLOCKING_CALLS:
        return f".{func.attr}() blocking file I/O"
    return None


def is_route_handler(node) -> bool:
    if not isinstance(node, ast.AsyncFunctionDef):
        return False
    for decorator in node.decorator_list:
        func = decorator.func if isinstance(decorator, ast.Call) else decorator
        if isinstance(func, ast.Attribute) and func.attr in HTTP_METHODS and isinstance(func.value, ast.Name):
            return True
    return False


def loop_entries(tree: ast.Module) -> list:
    """Every ``async def`` Starlette runs on the loop: route handlers and middleware ``dispatch``."""
    entries = [node for node in ast.walk(tree) if is_route_handler(node)]
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef):
            bases = {base.id if isinstance(base, ast.Name) else getattr(base, "attr", "") for base in node.bases}
            entries += [child for child in node.body
                        if isinstance(child, ast.AsyncFunctionDef) and child.name == "dispatch"
                        and "BaseHTTPMiddleware" in bases]
    return entries


def offloaded_names(tree: ast.Module) -> set[str]:
    """Names handed to an offload call as a callable: ``run_sync(_mark)`` runs ``_mark`` in a thread."""
    return {arg.id for node in ast.walk(tree) if isinstance(node, ast.Call) and called_name(node) in OFFLOAD_CALLS
            for arg in node.args if isinstance(arg, ast.Name)}


def blocking_calls(path: str, text: str, tree: ast.Module) -> dict[str, int]:
    """``{"<path>::<entry>": number of blocking calls}`` reachable on the loop from the entries of one file."""
    lines = text.splitlines()
    functions = {node.name: node for node in tree.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}
    offloaded = offloaded_names(tree)
    found: dict[str, int] = {}
    decorators: set = set()

    def walk(node, entry: str, seen: set, stack: tuple) -> None:
        for child in ast.iter_child_nodes(node):
            if child in decorators:
                continue
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) and child.name in offloaded:
                continue
            if isinstance(child, ast.Call):
                name = called_name(child)
                if name in OFFLOAD_CALLS:
                    continue
                reason = blocking_reason(child)
                line = lines[child.lineno - 1] if child.lineno <= len(lines) else ""
                if reason and OPT_OUT not in line and (child.lineno, reason) not in seen:
                    seen.add((child.lineno, reason))
                    found[f"{path}::{entry}"] = found.get(f"{path}::{entry}", 0) + 1
                if name in functions and name not in stack:
                    walk(functions[name], entry, seen, stack + (name,))
            walk(child, entry, seen, stack)

    for entry in loop_entries(tree):
        decorators = set(entry.decorator_list)
        walk(entry, entry.name, set(), (entry.name,))
    return found


def test_async_handlers_reach_no_blocking_call(sources, ratchet):
    found = {}
    for path in sources.paths("flowgate/"):
        tree = sources.tree(path)
        if tree is not None and ("async def" in sources.text[path]):
            found.update(blocking_calls(path, sources.text[path], tree))

    ratchet.check("event_loop_blocking", found)


def test_scan_reaches_the_route_files(sources):
    routed = [path for path in sources.paths("flowgate/") if "APIRouter" in sources.text[path]]

    assert len(routed) > 20
    assert any("BaseHTTPMiddleware" in text for text in sources.text.values())


def found_in(source: str) -> dict[str, int]:
    return blocking_calls("m.py", source, ast.parse(source))


BUGGY = '''
@router.post("/remote/{operation}")
async def remote_tool(request, operation):
    body = await request.json()
    return remote_tool_service.handle(operation, None, body)
'''
OFFLOADED = '''
@router.post("/remote/{operation}")
async def remote_tool(request, operation):
    body = await request.json()
    return await anyio.to_thread.run_sync(remote_tool_service.handle, operation, None, body)
'''
OFFLOADED_LAMBDA = '''
@router.post("/folder")
async def create(request):
    return await anyio.to_thread.run_sync(lambda: process_service.create(name=request.name))
'''
PLAIN_DEF = '''
@router.get("/brief")
def brief():
    return service.get_brief()
'''
INDIRECT = '''
@router.post("/inbox")
async def inbox(request):
    body = await request.json()
    return await _handle_new(request, body)


async def _handle_new(request, body):
    target.write_text(body["content"], encoding="utf-8")
    return 200
'''
OFFLOADED_HELPER = '''
@router.post("/inbox")
async def inbox(request):
    def _mark():
        db_marks.save(1)
    await anyio.to_thread.run_sync(_mark)
'''
MIDDLEWARE = '''
class Gate(BaseHTTPMiddleware):
    async def dispatch(self, request, call_next):
        os.makedirs("/x", exist_ok=True)
        return await call_next(request)
'''
RECURSIVE = '''
@router.post("/x")
async def x(request):
    return await a()


async def a():
    return await b()


async def b():
    open("/tmp/f")
    return await a()
'''


def test_service_call_in_an_async_handler_is_found():
    assert found_in(BUGGY) == {"m.py::remote_tool": 1}


def test_filesystem_calls_in_an_async_handler_are_found():
    source = BUGGY.replace("return remote_tool_service.handle(operation, None, body)",
                           "os.makedirs('/x')\n    with open('/x/y', 'wb') as out:\n        out.write(b'')")

    assert found_in(source) == {"m.py::remote_tool": 2}


def test_blocking_call_behind_an_awaited_local_coroutine_is_found():
    assert found_in(INDIRECT) == {"m.py::inbox": 1}


def test_blocking_call_in_a_middleware_dispatch_is_found():
    assert found_in(MIDDLEWARE) == {"m.py::dispatch": 1}


@pytest.mark.parametrize("source", [OFFLOADED, OFFLOADED_LAMBDA, PLAIN_DEF, OFFLOADED_HELPER])
def test_handler_that_offloads_or_is_a_plain_def_is_clean(source):
    assert found_in(source) == {}


def test_opt_out_marker_on_the_line_suppresses_the_finding():
    source = BUGGY.replace("(operation, None, body)", "(operation, None, body)  # noqa: event-loop-blocking")

    assert found_in(source) == {}


def test_mutually_recursive_helpers_end_and_count_each_call_once():
    assert found_in(RECURSIVE) == {"m.py::x": 1}
