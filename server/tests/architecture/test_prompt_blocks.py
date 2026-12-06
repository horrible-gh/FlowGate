"""The prompt block registry owns the shared chunks of AI prompts and help.

* Every long sentence of a block module (``flowgate/ai/prompt/blocks/blocks``) exists only there: no other server
  module carries a copy that would drift from it.
* Block modules import nothing of the block package except its registry.
* Help never builds a mention: the help package and ``chat_help_content`` call no mention builder.
"""
import ast

BLOCKS = "flowgate/ai/prompt/blocks/blocks/"
REGISTRY_MODULE = "flowgate.ai.prompt.blocks.registry"
HELP = ("flowgate/interaction/help/", "flowgate/ai/prompt/chat_help_content.py")
MIN_SEGMENT = 50


def long_segments(tree: ast.Module) -> set[str]:
    """Lines of the module's string literals (docstrings left out) long enough to be prose."""
    docstrings = {id(node.body[0].value) for node in ast.walk(tree)
                  if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
                  and node.body and isinstance(node.body[0], ast.Expr) and isinstance(node.body[0].value, ast.Constant)}
    segments = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docstrings:
            segments |= {line.strip() for line in node.value.split("\n")
                         if len(line.strip()) >= MIN_SEGMENT and '"' not in line and "\\" not in line}
    return segments


def copies(blocks: dict, texts: dict) -> list[str]:
    """``"<file>: <sentence>"`` for every block sentence found in a file other than its own block module."""
    return [f"{path}: {segment[:80]}" for block, tree in blocks.items() for segment in sorted(long_segments(tree))
            for path, text in texts.items() if path != block and segment in text]


def block_modules(sources) -> dict:
    return {path: sources.tree(path) for path in sources.paths(BLOCKS) if not path.endswith("__init__.py")}


def test_every_block_sentence_is_defined_once(sources):
    blocks = block_modules(sources)
    texts = {path: sources.text[path] for path in sources.paths("flowgate/")}

    assert len(blocks) >= 6
    assert sum(len(long_segments(tree)) for tree in blocks.values()) >= 30, "the segment scan read too little"
    assert copies(blocks, texts) == []


def test_copy_of_a_block_sentence_is_reported():
    sentence = "Read the document body again when it cannot be decoded as UTF-8 text."
    block = ast.parse(f"TEXT = {sentence!r}\n")

    assert copies({"blocks/a.py": block}, {"blocks/a.py": sentence, "other.py": f"X = {sentence!r}"}) == [
        f"other.py: {sentence}"]
    assert copies({"blocks/a.py": block}, {"other.py": "X = 'something else entirely, long enough to count'"}) == []


def test_block_modules_import_only_the_registry_of_the_block_package(sources):
    offenders = []
    for path, tree in block_modules(sources).items():
        for node in ast.walk(tree):
            if not isinstance(node, ast.ImportFrom):
                continue
            module = node.module or ""
            if node.level and not (node.level == 2 and module == "registry"):
                offenders.append(f"{path}: {'.' * node.level}{module}")
            elif not node.level and module != REGISTRY_MODULE and module.startswith("flowgate.ai.prompt.blocks"):
                offenders.append(f"{path}: {module}")

    assert offenders == []


def test_help_never_calls_a_mention_builder(sources):
    offenders = []
    for path in sources.paths("flowgate/"):
        if not path.startswith(HELP) or sources.tree(path) is None:
            continue
        if "cli_mention" in sources.text[path]:
            offenders.append(f"{path}: cli_mention")
        offenders += [f"{path}:{node.lineno}: mention_service.{node.attr}" for node in ast.walk(sources.tree(path))
                      if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name)
                      and node.value.id == "mention_service" and node.attr.startswith(("build_", "_build_"))]

    assert offenders == []
