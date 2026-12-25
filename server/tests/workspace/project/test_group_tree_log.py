"""The timing line of the Flow tree without terminal Flows: one DEBUG line per read, a failed read included."""
import logging
import re

import pytest

from flowgate.workspace.document.workflow.process_group_tree import get_hidden_group_tree
from testkit.fakes import infra_db

CLOSURE_STAGES = ["groups_for_closure_ms", "terminal_markers_ms", "closure_ms", "groups_modules_ms"]
DOCUMENT_STAGES = ["visible_docs_ms", "memo_map_ms", "grouping_sort_ms", "node_assembly_ms", "finalization_ms"]


@pytest.fixture
def tree_lines(caplog):
    """The ``group_tree_fast`` records of ``LogAssist.log``, read at its own logger."""
    records = []

    class Collect(logging.Handler):
        def emit(self, entry):
            if "group_tree_fast" in entry.getMessage():
                records.append(entry)

    logger, handler = logging.getLogger("LogAssist.log"), Collect()
    caplog.set_level(logging.DEBUG, logger=logger.name)
    logger.addHandler(handler)
    yield records
    logger.removeHandler(handler)


def stages(entry):
    return re.findall(r"(\w+_ms)=\d+\.\d{3}\b", entry.getMessage())


def test_one_tree_read_logs_one_debug_line_with_every_stage(client, project, flow, tree_lines):
    response = client.get(f"/api/v1/projects/{project['project_id']}/groups/tree", params={"include_terminal": "false"})

    assert response.status_code == 200 and flow["group_id"] in response.text
    assert [entry.levelno for entry in tree_lines] == [logging.DEBUG]
    assert stages(tree_lines[0]) == [*CLOSURE_STAGES, *DOCUMENT_STAGES, "elapsed_ms"]


def test_a_failed_read_logs_the_finished_stages_and_raises_the_same_error(store, project, flow, tree_lines):
    # The tree's own document query; the reads go through the watched transaction.
    infra_db.refuse_in_driver(store, "SELECT documents.doc_id, documents.project_id, documents.group_id,", "injected")

    with pytest.raises(Exception, match="injected") as raised, store.transaction():
        get_hidden_group_tree(project["project_id"])

    assert raised.value.args == ("injected",)
    assert len(tree_lines) == 1
    assert stages(tree_lines[0]) == [*CLOSURE_STAGES, "elapsed_ms"]
