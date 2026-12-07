"""Imports between server packages go down the layers; the upward ones that exist are listed and only shrink."""
import importlib.util
from collections import Counter
from pathlib import Path

import pytest

from testkit import rules

SERVER = Path(__file__).resolve().parents[3]
# Lowest layer first. This order leaves the fewest upward imports in the code as it is today.
LAYERS = ("shared", "infra", "account", "delivery", "workspace", "ai", "flow", "interaction", "card_commands", "boot")
SERVER_ROOTS = ("flowgate", "routers")


def layer_of(package: "str | None") -> "int | None":
    top = (package or "").split("/")[0]
    return LAYERS.index(top) if top in LAYERS else None


def upward_imports(imports) -> dict[str, int]:
    """``{"<importer package> -> <imported package>": number of imports}`` for imports that point up."""
    found: Counter = Counter()
    for path in imports.sources.paths("flowgate/"):
        package = rules.package_of_module(imports.module(path))
        if layer_of(package) is None:
            continue
        for target, _line, _runtime in imports.edges(path):
            if target.split(".")[0] not in SERVER_ROOTS:
                continue
            imported = rules.package_of_module(target)
            if layer_of(imported) is not None and imported != package and layer_of(imported) > layer_of(package):
                found[f"{package} -> {imported}"] += 1
    return dict(found)


def test_upward_imports_are_exactly_the_allowlist(imports, ratchet):
    ratchet.check("import_direction", upward_imports(imports))


def test_every_server_package_has_a_layer():
    assert [package for package in rules.server_packages(SERVER) if layer_of(package) is None] == []


def test_scan_covers_the_server_packages(imports):
    assert len(imports.sources.paths("flowgate/")) > 800
    assert "flowgate.ai.invoke.engine.worker" in imports.known
    assert imports.sources.unparsable == {}


def test_flowgate_resolves_to_the_application_package_not_to_a_test_module():
    spec = importlib.util.find_spec("flowgate")

    assert Path(spec.origin).resolve() == (SERVER / "flowgate" / "__init__.py").resolve()


def test_retired_modules_tree_is_gone_and_imported_by_nobody(imports):
    importers = sorted(path for path in imports.sources.text
                       if any(target.split(".")[0] == "modules" for target, _line, _runtime in imports.edges(path)))

    assert not (SERVER / "modules").exists()
    assert importers == []


@pytest.fixture
def tiny(tmp_path, sources):
    """``write({path: text})`` puts files under a fresh folder and returns their ``ServerSources``."""
    graph_class = type(sources)

    def write(files: dict):
        for name, text in files.items():
            target = tmp_path / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8")
        return graph_class(tmp_path)

    return write


@pytest.fixture
def graph_of(imports):
    return lambda made: type(imports)(made)


def test_import_of_a_higher_layer_is_found_with_its_count(tiny, graph_of):
    made = tiny({
        "flowgate/infra/db/store.py": "from flowgate.flow.graph import run\nimport flowgate.flow.graph.model\n",
        "flowgate/flow/graph/run.py": "",
        "flowgate/flow/graph/model.py": "",
        "flowgate/flow/graph/other.py": "from flowgate.infra.db import store\n",
    })

    assert upward_imports(graph_of(made)) == {"infra/db -> flow/graph": 2}


def test_lazy_import_of_a_higher_layer_counts_as_well(tiny, graph_of):
    made = tiny({
        "flowgate/shared/slug.py": "def make():\n    from flowgate.ai.invoke import service\n    return service\n",
        "flowgate/ai/invoke/service.py": "",
    })

    assert upward_imports(graph_of(made)) == {"shared -> ai/invoke": 1}


def test_import_inside_the_same_layer_or_downward_is_allowed(tiny, graph_of):
    made = tiny({
        "flowgate/flow/graph/run.py": "from flowgate.flow.card import settings\nfrom flowgate.infra.db import store\n",
        "flowgate/flow/card/settings.py": "",
        "flowgate/infra/db/store.py": "",
    })

    assert upward_imports(graph_of(made)) == {}


@pytest.mark.parametrize("module, layer", [
    ("flowgate.shared.slug", "shared"),
    ("flowgate.card_commands.start", "card_commands"),
    ("flowgate.app.http.routes", "boot"),
    ("flowgate.flow.graph.run.stop", "flow"),
    ("routers.main", "boot"),
])
def test_module_belongs_to_the_layer_of_its_top_package(module, layer):
    assert layer_of(rules.package_of_module(module)) == LAYERS.index(layer)
