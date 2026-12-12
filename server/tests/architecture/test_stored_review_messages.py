"""The merge-review conversation stores the AI's words or a message code, never a sentence the server wrote.

``_materialize_pending_conversation_run`` appends turns to the stored review conversation. A turn's ``message`` is
either text the function received from outside (the AI's ``last_message``, reached from its parameters or a caught
exception) or ``""`` next to a ``message_code`` the client renders in the reader's language. A sentence written
here would be frozen into the conversation in one language. Every ``"message"`` dict value and ``x["message"] = ...``
assignment in the function must trace back to a parameter or an ``except ... as`` name: a non-empty literal, a call
fed nothing traceable, or a module constant fails, also behind a local alias.
"""
import ast

MODULE = "flowgate/delivery/gate/merge/review_conversation.py"
FUNCTION = "_materialize_pending_conversation_run"


def bound_names(target) -> set[str]:
    return {node.id for node in ast.walk(target) if isinstance(node, ast.Name)}


def roots_of(function) -> set[str]:
    arguments = function.args
    names = {argument.arg for argument in arguments.posonlyargs + arguments.args + arguments.kwonlyargs}
    names |= {argument.arg for argument in (arguments.vararg, arguments.kwarg) if argument}
    return names | {node.name for node in ast.walk(function) if isinstance(node, ast.ExceptHandler) and node.name}


def assignments_of(function) -> dict[str, list]:
    """Every local name with each right-hand side it is ever given."""
    found: dict[str, list] = {}
    for node in ast.walk(function):
        pairs = []
        if isinstance(node, ast.Assign):
            pairs = [(target, node.value) for target in node.targets]
        elif isinstance(node, (ast.AnnAssign, ast.AugAssign)) and node.value is not None:
            pairs = [(node.target, node.value)]
        elif isinstance(node, (ast.For, ast.AsyncFor)):
            pairs = [(node.target, node.iter)]
        elif isinstance(node, ast.withitem) and node.optional_vars is not None:
            pairs = [(node.optional_vars, node.context_expr)]
        for target, value in pairs:
            for name in bound_names(target):
                found.setdefault(name, []).append(value)
    return found


def traced(node, roots: set, assigned: dict, seen=frozenset()) -> bool:
    """True when ``node`` is received text: it resolves to ``roots`` through navigation, calls fed from them, aliases."""
    if isinstance(node, ast.Constant):
        return not (isinstance(node.value, str) and node.value != "")
    if isinstance(node, ast.Name):
        if node.id in roots or node.id in seen:
            return True
        values = assigned.get(node.id)
        return bool(values) and all(traced(value, roots, assigned, seen | {node.id}) for value in values)
    if isinstance(node, (ast.Attribute, ast.Subscript, ast.Starred)):
        return traced(node.value, roots, assigned, seen)
    if isinstance(node, ast.Call):
        fed = any(traced(argument, roots, assigned, seen)
                  for argument in [*node.args, *(keyword.value for keyword in node.keywords)])
        receiver = isinstance(node.func, ast.Attribute) and traced(node.func.value, roots, assigned, seen)
        return fed or receiver
    if isinstance(node, ast.BoolOp):
        return all(traced(value, roots, assigned, seen) for value in node.values)
    if isinstance(node, ast.IfExp):
        return traced(node.body, roots, assigned, seen) and traced(node.orelse, roots, assigned, seen)
    if isinstance(node, (ast.Tuple, ast.List, ast.Set)):
        return all(traced(element, roots, assigned, seen) for element in node.elts)
    if isinstance(node, ast.Dict):
        return all(traced(part, roots, assigned, seen) for part in [*node.keys, *node.values] if part is not None)
    return False


def is_message_key(node) -> bool:
    return isinstance(node, ast.Constant) and node.value == "message"


def authored_messages(function) -> list[int]:
    """Lines where a turn's ``message`` gets a value that does not trace back to received text."""
    roots, assigned = roots_of(function), assignments_of(function)
    values = []
    for node in ast.walk(function):
        if isinstance(node, ast.Dict):
            values += [value for key, value in zip(node.keys, node.values) if is_message_key(key)]
        elif isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None:
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            values += [node.value for target in targets
                       if isinstance(target, ast.Subscript) and is_message_key(target.slice)]
    return sorted(value.lineno for value in values if not traced(value, roots, assigned))


def function_of(tree: ast.Module, name: str):
    return next(node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef) and node.name == name)


def test_review_conversation_stores_no_server_written_message(sources):
    function = function_of(sources.tree(MODULE), FUNCTION)

    assert any(is_message_key(node) for node in ast.walk(function)), "the function no longer writes a message"
    assert authored_messages(function) == []


def lines_of(source: str) -> list[int]:
    return authored_messages(function_of(ast.parse(source), "f"))


def test_literal_builder_call_constant_and_their_aliases_are_reported():
    source = ("TEXT = 'fixed'\n"
              "def f(run_id, turn, conversation):\n"
              "    conversation.append({'message': 'written here'})\n"
              "    turn['message'] = build_sentence()\n"
              "    conversation.append({'message': TEXT})\n"
              "    fresh = 'again'\n"
              "    turn['message'] = fresh\n"
              "    made = build_sentence()\n"
              "    conversation.append({'message': made})\n")

    assert lines_of(source) == [3, 4, 5, 7, 9]


def test_received_text_and_empty_placeholder_are_accepted():
    source = ("def f(run_id, conversation):\n"
              "    detail = load(run_id)\n"
              "    answer = (detail.get('last_message') or '').strip()\n"
              "    conversation.append({'message': answer, 'message_code': 'stale'})\n"
              "    conversation.append({'message': '', 'message_code': 'gone'})\n"
              "    try:\n        pass\n    except Error as exc:\n"
              "        conversation.append({'message': exc.message})\n")

    assert lines_of(source) == []
