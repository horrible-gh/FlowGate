"""Document bodies are written through the one storage boundary of card documents.

A body write that bypasses the boundary skips its revision check, its history and its change notice. In the modules
that own document bodies (``SCOPE``, attachment files left out) every raw file write (``write_text``, ``open(..., "w")``, ``os.replace``,
``unlink`` ...) runs in the body of a ``lambda`` handed to ``write_gate(...)`` or of a ``with write_paths(...)`` /
``paths_scope(...)`` block. Arguments of the gate call, lambda defaults and ``with`` headers are evaluated before the
boundary is entered, so a write there is not guarded. Writers
outside the boundary today are listed in ``allowlist/structure/restored/document_raw_writes.txt`` as
``<path>::<function><TAB><writes>``; the list only shrinks.
"""
import ast

LIST = "restored/document_raw_writes"
SCOPE = ("flowgate/flow/card/document_edit/", "flowgate/flow/card/documents/", "flowgate/workspace/document/",
         "flowgate/flow/workplan/", "flowgate/delivery/report/tr2/")
# Attachment files are not document bodies: their folders keep their own copy and rollback rules.
NOT_BODIES = ("/attachments/", "/attachment.py")
PATH_WRITES = {"write_text", "write_bytes", "rename", "unlink", "touch"}
MODULE_WRITES = {"replace", "rename", "move", "copy", "copy2", "copyfile", "copytree", "remove", "unlink", "rmtree"}
WRITE_FLAGS = ("O_WRONLY", "O_RDWR", "O_CREAT", "O_TRUNC", "O_APPEND", "O_EXCL")
SCOPE_GUARDS = ("write_paths", "paths_scope")


def _is_write_mode(mode) -> bool:
    return isinstance(mode, ast.Constant) and isinstance(mode.value, str) and any(c in mode.value for c in "wax+")


def _os_open_writes(node: ast.Call, tree: ast.Module) -> bool:
    flags = node.args[1] if len(node.args) > 1 else next((k.value for k in node.keywords if k.arg == "flags"), None)
    if flags is None or (isinstance(flags, ast.Constant) and flags.value == 0):
        return False
    if isinstance(flags, ast.Name):
        bound = [a.value for a in ast.walk(tree) if isinstance(a, ast.Assign)
                 and any(isinstance(t, ast.Name) and t.id == flags.id for t in a.targets)]
        flags = bound[0] if len(bound) == 1 else flags
    text = ast.unparse(flags)
    return not ("O_RDONLY" in text and not any(flag in text for flag in WRITE_FLAGS))


def is_raw_write(node: ast.Call, tree: ast.Module) -> bool:
    func = node.func
    if isinstance(func, ast.Attribute):
        owner = func.value.id if isinstance(func.value, ast.Name) else None
        if owner in ("os", "shutil") and func.attr in MODULE_WRITES:
            return True
        if owner == "os" and func.attr == "open":
            return _os_open_writes(node, tree)
        if func.attr in PATH_WRITES or (func.attr == "replace" and len(node.args) == 1 and not node.keywords):
            return True   # Path.replace(target); str.replace takes two arguments
        if func.attr == "open":
            mode = node.args[0] if node.args else None
            return _is_write_mode(next((k.value for k in node.keywords if k.arg == "mode"), mode))
    if isinstance(func, ast.Name) and func.id == "open":
        mode = node.args[1] if len(node.args) > 1 else None
        return _is_write_mode(next((k.value for k in node.keywords if k.arg == "mode"), mode))
    return False


def _guarded_by(chain: list, index: int) -> bool:
    """True when the write ``chain[0]`` (``chain`` runs up to the module) is inside the boundary of ``chain[index]``."""
    ancestor, child = chain[index], chain[index - 1]
    if isinstance(ancestor, ast.Call) and ast.unparse(ancestor.func).endswith("write_gate"):
        callback = index - 2 if isinstance(child, ast.keyword) else index - 1
        node = chain[callback]
        return (callback >= 1 and isinstance(node, ast.Lambda) and chain[callback - 1] is node.body
                and (node in ancestor.args or isinstance(child, ast.keyword)))
    if not isinstance(ancestor, (ast.With, ast.AsyncWith)):
        return False
    guards = [index for index, item in enumerate(ancestor.items)
              if ast.unparse(item.context_expr).split("(")[0].endswith(SCOPE_GUARDS)]
    if child in ancestor.items:   # ``with write_paths(...), open(...)``: later items are entered inside the scope
        return bool(guards) and ancestor.items.index(child) > guards[0]
    return bool(guards) and child in ancestor.body


def unguarded_writes(tree: ast.Module) -> dict[str, int]:
    """``{function: writes}`` of raw writes outside the boundary (``<module>`` for module-level code)."""
    parents = {child: parent for parent in ast.walk(tree) for child in ast.iter_child_nodes(parent)}
    found: dict[str, int] = {}
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and is_raw_write(node, tree)):
            continue
        chain = [node]
        while chain[-1] in parents:
            chain.append(parents[chain[-1]])
        functions = (item.name for item in chain if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)))
        function = next(functions, None)
        if not any(_guarded_by(chain, index) for index in range(1, len(chain))):
            found[function or "<module>"] = found.get(function or "<module>", 0) + 1
    return found


def test_document_body_modules_write_files_only_through_the_boundary(sources, ratchet):
    scanned, found = 0, {}
    for path in sources.paths("flowgate/"):
        if not path.startswith(SCOPE) or any(part in path for part in NOT_BODIES) or sources.tree(path) is None:
            continue
        scanned += 1
        found.update({f"{path}::{function}": count for function, count in unguarded_writes(sources.tree(path)).items()})

    assert scanned >= 50, f"only {scanned} document modules scanned"
    ratchet.check(LIST, found)


def test_replacement_deletion_and_descriptor_writes_are_found():
    source = ("def mutation(p, q):\n    p.replace(q)\n    p.unlink()\n    p.touch()\n    os.remove(q)\n"
              "    os.unlink(q)\n    shutil.rmtree(q)\n    os.open(q, os.O_WRONLY | os.O_CREAT)\n"
              "    os.open(q, flags=os.O_RDWR)\n    open(q, 'a')\n    p.open(mode='wb')\n"
              "    text.replace('a', 'b')\n    open(q)\n    p.open('rb')\n    os.open(q, os.O_RDONLY)\n")

    assert unguarded_writes(ast.parse(source)) == {"mutation": 10}


def test_writes_inside_the_gate_or_a_path_scope_are_not_reported():
    source = ("def save(p, body):\n    card_document_ports.write_gate('save', lambda: p.write_text(body))\n"
              "    with card_document_ports.write_paths([p]):\n        p.write_bytes(b'x')\n"
              "    with paths_scope([p]):\n        os.replace(p, p)\n\n\n"
              "def loose(p):\n    p.write_text('x')\n")

    assert unguarded_writes(ast.parse(source)) == {"loose": 1}


def test_writes_evaluated_before_the_boundary_is_entered_are_reported():
    source = ("def early(p, body):\n    card_document_ports.write_gate('save', p.write_text(body))\n"
              "    write_gate('save', lambda q=p.write_bytes(body): q)\n"
              "    write_gate('save', body, after=p.unlink())\n"
              "    with write_paths([p.touch()]):\n        pass\n"
              "    with open(p, 'w') as f, write_paths([p]):\n        pass\n\n\n"
              "def late(p, body):\n    write_gate('save', body, write=lambda: p.write_text(body))\n"
              "    write_gate('paths', [p], lambda p=p, body=body: (p.write_text(body), p.touch()))\n"
              "    with write_paths([p]), open(p, 'w') as f:\n        f.write(body)\n")

    assert unguarded_writes(ast.parse(source)) == {"early": 5}
