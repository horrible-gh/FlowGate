"""Korean text never reaches an English or Japanese reader from server code.

* A string under an ``"en"`` / ``"ja"`` key of a dict literal, or in the body of ``if locale == "en"`` (``ja``), holds
  no Hangul syllable.
* A Hangul literal never goes straight into an error response (``HTTPException(...)``, or a function of the same
  module that builds one or a ``JSONResponse`` with ``"ok": False``) unless the call sits inside a branch on the
  locale; the message comes from a locale map or carries a code instead.

Neither rule has an exception today; a finding fails with its file and the number of literals.
"""
import ast
import re

HANGUL = re.compile("[\uac00-\ud7a3]")
LOCALE_TEST = re.compile(r"\blocale\b|continuation_locale|x_locale", re.I)
OTHER_LOCALES = ("en", "ja")


def strings(node: ast.AST):
    return [part for part in ast.walk(node) if isinstance(part, ast.Constant) and isinstance(part.value, str)]


def locale_branch_hangul(source: str, tree: ast.Module) -> int:
    """Distinct Hangul literals in en/ja dict values and in ``if locale == "en"/"ja"`` bodies."""
    found = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Dict):
            for key, value in zip(node.keys, node.values):
                if isinstance(key, ast.Constant) and key.value in OTHER_LOCALES:
                    found |= {(literal.lineno, literal.col_offset) for literal in strings(value)
                              if HANGUL.search(literal.value)}
        elif isinstance(node, (ast.If, ast.IfExp)):
            test = ast.get_source_segment(source, node.test) or ""
            if LOCALE_TEST.search(test) and re.search(r"[\"'](en|ja)[\"']", test) and not re.search(r"[\"']ko[\"']", test):
                body = node.body if isinstance(node, ast.If) else [node.body]
                found |= {(literal.lineno, literal.col_offset) for statement in body for literal in strings(statement)
                          if HANGUL.search(literal.value)}
    return len(found)


def call_name(call: ast.Call) -> "str | None":
    return call.func.id if isinstance(call.func, ast.Name) else getattr(call.func, "attr", None)


def builds_error_response(function) -> bool:
    for node in ast.walk(function):
        if isinstance(node, ast.Call) and call_name(node) == "HTTPException":
            return True
        if isinstance(node, ast.Call) and call_name(node) == "JSONResponse":
            for value in [*node.args, *(keyword.value for keyword in node.keywords)]:
                if isinstance(value, ast.Dict) and any(
                        isinstance(k, ast.Constant) and k.value == "ok" and isinstance(v, ast.Constant) and v.value is False
                        for k, v in zip(value.keys, value.values)):
                    return True
    return False


def error_helpers(tree: ast.Module) -> set[str]:
    functions = {node.name: node for node in ast.walk(tree) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}
    helpers = {name for name, node in functions.items() if builds_error_response(node)}
    grew = True
    while grew:
        grown = {name for name, node in functions.items() if name not in helpers
                 and any(isinstance(c, ast.Call) and call_name(c) in helpers for c in ast.walk(node))}
        helpers |= grown
        grew = bool(grown)
    return helpers


def error_sink_hangul(source: str, tree: ast.Module) -> int:
    """Hangul literals passed straight to an error-response call outside a locale branch."""
    sinks = error_helpers(tree) | {"HTTPException"}
    parents = {child: parent for parent in ast.walk(tree) for child in ast.iter_child_nodes(parent)}
    found = set()
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and call_name(node) in sinks):
            continue
        current, branched = node, False
        while current in parents and not branched:
            current = parents[current]
            if isinstance(current, (ast.If, ast.IfExp)):
                branched = bool(LOCALE_TEST.search(ast.get_source_segment(source, current.test) or ""))
        if branched:
            continue
        for argument in [*node.args, *(keyword.value for keyword in node.keywords)]:
            found |= {(literal.lineno, literal.col_offset) for literal in strings(argument)
                      if HANGUL.search(literal.value)}
    return len(found)


def scan(sources, rule) -> dict[str, int]:
    found = {}
    for path in sources.paths("flowgate/"):
        text = sources.text[path]
        if HANGUL.search(text) and sources.tree(path) is not None:
            count = rule(text, sources.tree(path))
            if count:
                found[path] = count
    return found


def english_and_japanese_literals(tree: ast.Module) -> int:
    return sum(len(strings(value)) for node in ast.walk(tree) if isinstance(node, ast.Dict)
               for key, value in zip(node.keys, node.values) if isinstance(key, ast.Constant) and key.value in OTHER_LOCALES)


def test_scan_reaches_the_locale_maps_of_the_server(sources):
    counts = [english_and_japanese_literals(sources.tree(path)) for path in sources.paths("flowgate/")
              if "ja" in sources.text[path] and sources.tree(path) is not None]

    assert len([count for count in counts if count]) >= 20 and sum(counts) >= 100


def test_english_and_japanese_branches_hold_no_korean(sources):
    assert scan(sources, locale_branch_hangul) == {}


def test_no_korean_literal_goes_straight_into_an_error_response(sources):
    assert scan(sources, error_sink_hangul) == {}


KO = "\ud55c\uad6d\uc5b4"   # three Hangul syllables


def test_locale_map_and_locale_branch_are_scanned():
    source = (f"M = {{'ko': '{KO}', 'en': {{'title': '{KO}'}}, 'ja': 'x'}}\n"
              f"def f(locale):\n    if locale == 'en':\n        return '{KO}'\n    return '{KO}'\n")

    assert locale_branch_hangul(source, ast.parse(source)) == 2


def test_error_helper_is_found_by_shape_and_a_locale_branch_is_allowed():
    source = ("from fastapi import HTTPException\n\n\n"
              "def _reject(message):\n    raise HTTPException(status_code=400, detail=message)\n\n\n"
              f"def handler(locale):\n    if locale == 'ko':\n        _reject('{KO}')\n    _reject('{KO} 2')\n"
              "    _reject('plain')\n")

    assert error_helpers(ast.parse(source)) == {"_reject", "handler"}
    assert error_sink_hangul(source, ast.parse(source)) == 1
