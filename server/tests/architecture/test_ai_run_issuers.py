"""Every token builder handed to an AI run start accepts the run id.

An AI run start (``ai_invoke_service.start_run`` and the helpers that forward to it) takes an ``issue_builder`` that
issues the worker's token. The engine calls it with ``ai_run_id``; a builder that cannot take it issues a token not
bound to the run, and the worker is then refused (``GROUP_AI_RUN_OWNER_MISMATCH``) when it changes its own group.
Every ``issue_builder=`` argument in ``server/flowgate`` is ``None``, a builder that takes ``ai_run_id`` as a keyword
(a regular or keyword-only parameter, or ``**kwargs``), or the enclosing function's own parameter passed on. A
positional-only ``ai_run_id`` is refused: the keyword call raises ``TypeError``, or lands in ``**kwargs`` past it.
"""
import ast

KNOWN_SITES = {
    ("flowgate/ai/invoke/q_answer_invoke.py", "_issue"),
    ("flowgate/ai/invoke/engine/chain.py", "_issue_next"),
    ("flowgate/ai/invoke/engine/chain.py", "_issue_resume"),
    ("flowgate/workspace/question/qa_routes.py", "_issue"),
    ("flowgate/flow/graph/engine/nodes/ai_node_starter.py", "_issue"),
}


def accepts_run_id(arguments: ast.arguments) -> bool:
    """True when a call with the keyword ``ai_run_id=`` binds it."""
    if any(argument.arg == "ai_run_id" for argument in arguments.posonlyargs):
        return False
    names = {argument.arg for argument in arguments.args + arguments.kwonlyargs}
    return "ai_run_id" in names or arguments.kwarg is not None


def parameters(function) -> set[str]:
    if function is None:
        return set()
    arguments = function.args
    return {argument.arg for argument in arguments.posonlyargs + arguments.args + arguments.kwonlyargs}


def verdict(value, tree: ast.Module, scope, seen=frozenset()) -> "str | None":
    """None when the builder is safe, otherwise why it is not."""
    if isinstance(value, ast.Constant) and value.value is None:
        return None
    if isinstance(value, ast.Lambda):
        return None if accepts_run_id(value.args) else "lambda without ai_run_id or **kwargs"
    if not isinstance(value, ast.Name):
        return f"unsupported builder expression {ast.unparse(value)}"
    if value.id in parameters(scope):
        return None
    if value.id in seen:
        return f"recursive builder alias {value.id}"
    functions = [node for node in ast.walk(tree)
                 if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == value.id]
    if functions:
        return None if all(accepts_run_id(node.args) for node in functions) else f"{value.id} lacks ai_run_id"
    assigned = [node.value for node in ast.walk(scope or tree) if isinstance(node, ast.Assign)
                and any(isinstance(target, ast.Name) and target.id == value.id for target in node.targets)]
    if not assigned:
        return f"cannot resolve builder {value.id}"
    reasons = [reason for item in assigned if (reason := verdict(item, tree, scope, seen | {value.id}))]
    return "; ".join(reasons) or None


def builder_sites(tree: ast.Module):
    """``(enclosing function, call, builder expression)`` of every ``issue_builder=`` argument."""
    parents = {child: parent for parent in ast.walk(tree) for child in ast.iter_child_nodes(parent)}
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        for keyword in node.keywords:
            if keyword.arg != "issue_builder":
                continue
            scope = parents.get(node)
            while scope is not None and not isinstance(scope, (ast.FunctionDef, ast.AsyncFunctionDef)):
                scope = parents.get(scope)
            yield scope, node, keyword.value


def sites(sources):
    for path in sources.paths("flowgate/"):
        if "issue_builder" in sources.text[path] and sources.tree(path) is not None:
            for scope, call, value in builder_sites(sources.tree(path)):
                yield path, scope, call, value


def test_scan_finds_the_known_builders(sources):
    found = {(path, value.id) for path, _scope, _call, value in sites(sources) if isinstance(value, ast.Name)}

    assert KNOWN_SITES <= found


def test_every_issue_builder_accepts_the_run_id(sources):
    failures = []
    for path, scope, call, value in sites(sources):
        reason = verdict(value, sources.tree(path), scope)
        if reason:
            failures.append(f"{path}:{call.lineno}: {reason}")

    assert failures == []


def judge(source: str) -> list:
    tree = ast.parse(source)
    return [verdict(value, tree, scope) for scope, _call, value in builder_sites(tree)]


def test_builder_without_the_run_id_is_reported():
    source = ("def _issue(scratch):\n    return {}\n\n\n"
              "def go(svc):\n    svc.start_run(issue_builder=_issue)\n    svc.start_run(issue_builder=lambda s: s)\n")

    assert judge(source) == ["_issue lacks ai_run_id", "lambda without ai_run_id or **kwargs"]


def test_builder_with_the_run_id_alias_or_forwarded_parameter_is_accepted():
    source = ("def _issue(scratch, *, ai_run_id):\n    return {}\n\n\n"
              "def go(svc, issue_builder):\n    chosen = _issue\n    svc.start_run(issue_builder=chosen)\n"
              "    svc.start_run(issue_builder=issue_builder)\n    svc.start_run(issue_builder=None)\n"
              "    svc.start_run(issue_builder=lambda *a, **k: k)\n")

    assert judge(source) == [None, None, None, None]


def test_positional_only_run_id_is_reported():
    source = ("def _issue(scratch, ai_run_id, /):\n    return {}\n\n\n"
              "def _issue_kw(scratch, ai_run_id=None, /, **kwargs):\n    return {}\n\n\n"
              "def go(svc):\n    svc.start_run(issue_builder=_issue)\n    svc.start_run(issue_builder=_issue_kw)\n"
              "    svc.start_run(issue_builder=lambda ai_run_id, /: ai_run_id)\n")

    assert judge(source) == ["_issue lacks ai_run_id", "_issue_kw lacks ai_run_id",
                             "lambda without ai_run_id or **kwargs"]


def test_run_id_after_positional_only_parameters_is_accepted():
    source = ("def _issue(scratch, /, ai_run_id):\n    return {}\n\n\n"
              "def go(svc):\n    svc.start_run(issue_builder=_issue)\n")

    assert judge(source) == [None]
