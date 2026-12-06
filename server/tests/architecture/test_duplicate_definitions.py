"""A name defined twice in one scope silently loses the first definition; known cases are listed and only shrink.

Python keeps the last ``def`` or ``class`` of a name: imports and syntax checks pass, and a test of the
first definition passes only if it calls the one that was replaced.
"""
import ast
from collections import Counter

import pytest

DEFINITIONS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
# The repeated names that are meant: property accessors, overload stubs, singledispatch registrations.
INTENDED = ("setter", "deleter", "getter", "overload", "register")


def decorator_names(node) -> list[str]:
    names = []
    for decorator in node.decorator_list:
        target = decorator.func if isinstance(decorator, ast.Call) else decorator
        names.append(target.attr if isinstance(target, ast.Attribute) else getattr(target, "id", ""))
    return names


def repeated_in(body: list) -> dict[str, int]:
    counts = Counter(node.name for node in body
                     if isinstance(node, DEFINITIONS) and not set(decorator_names(node)) & set(INTENDED))
    return {name: count for name, count in counts.items() if count > 1}


def duplicate_definitions(path: str, tree: ast.Module) -> dict[str, int]:
    """``{"<path>::<scope>::<name>": number of definitions}`` for module scope and every class body."""
    found = {f"{path}::<module>::{name}": count for name, count in repeated_in(tree.body).items()}
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef):
            found.update({f"{path}::{node.name}::{name}": count for name, count in repeated_in(node.body).items()})
    return found


def test_every_server_file_parses(sources):
    for path in sources.text:
        sources.tree(path)

    assert sources.unparsable == {}


def test_scan_covers_the_whole_server_tree(sources):
    outside = [path for path in sources.text if path.split("/")[0] not in ("flowgate", "tests")]

    assert {"app.py", "startup.py", "config.py"} <= set(sources.text)
    assert "flowgate/delivery/gate/merge/review.py" in sources.text
    assert len(outside) >= 20


def test_duplicate_definitions_are_exactly_the_allowlist(sources, ratchet):
    found = {}
    for path in sources.text:
        tree = sources.tree(path)
        if tree is not None:
            found.update(duplicate_definitions(path, tree))

    ratchet.check("duplicate_definitions", found)


def found_in(text: str) -> dict[str, int]:
    return duplicate_definitions("m.py", ast.parse(text))


def test_function_defined_twice_in_a_module_is_found():
    assert found_in("def a():\n    pass\n\n\ndef a():\n    pass\n") == {"m.py::<module>::a": 2}


def test_class_and_function_with_the_same_name_count_together():
    assert found_in("class A:\n    pass\n\n\nasync def A():\n    pass\n\n\ndef A():\n    pass\n") == {
        "m.py::<module>::A": 3}


def test_method_defined_twice_in_a_class_is_found_in_nested_classes_too():
    source = "class A:\n    class B:\n        def run(self):\n            pass\n\n        def run(self):\n            pass\n"

    assert found_in(source) == {"m.py::B::run": 2}


@pytest.mark.parametrize("decorator", ["x.setter", "x.deleter", "overload", "typing.overload", "dispatch.register(int)"])
def test_repeated_name_of_an_intended_pattern_is_allowed(decorator):
    source = f"@property\ndef x(self):\n    pass\n\n\n@{decorator}\ndef x(self, value):\n    pass\n"

    assert found_in(source) == {}


def test_same_name_in_different_scopes_is_allowed():
    source = "def run():\n    pass\n\n\nclass A:\n    def run(self):\n        pass\n\n\nclass B:\n    def run(self):\n        pass\n"

    assert found_in(source) == {}
