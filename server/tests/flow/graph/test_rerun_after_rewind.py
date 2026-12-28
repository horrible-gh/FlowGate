"""What the AI of a work card is told when the card runs again after its work was taken out of the source: do the work in
the source again and write the report anew. A report that is only corrected keeps the revision text."""
import pytest

from flowgate.ai.prompt import terminal_prompt
from flowgate.flow.graph.engine.run import result_slot_binding
from flowgate.infra.db.connection import get_store
from testkit import seed, wait
from testkit.seed import flow_card, flow_graph, flow_graph_rewind as rewinds, flow_graph_work

A = {"a.txt": "a\n"}


def says(prompt: str, word: str) -> bool:
    """The closing task block of the prompt holds the line part ``word``, in the language the prompt is written in."""
    return any(text in prompt for text in terminal_prompt._WORDS[word])


class Card:
    """The AI work card ``a`` of a Flow with Git, with its instruction and its report written."""

    def __init__(self, client, flow, user, folder, starts, executor):
        self.client, self.flow, self.user, self.folder = client, flow, user, folder
        self.starts, self.executor = starts, executor
        self.work = flow_graph_work.begin(flow, user, ["r a b"], mode="step")
        self.node = {"node_key": self.work.keys["a"], "node_type": "custom"}

    def finish(self) -> None:
        """The AI that was started for the card ends, its report is the card's result and its work is in the source."""
        flow_graph.end_execution(flow_graph.running_execution(self.work.run_id, self.work.keys["a"]))
        self.work.finish("a", A, slot="report")

    def write(self) -> None:
        """Both documents have their text and the instruction is approved, so the card opens in its result stage."""
        for slot in ("instruction", "report"):
            flow_card.write_line(self.client, self.flow, self.node, slot, f"The {slot} of the work.\n")
        answer = self.client.post(
            f"/api/v1/flows/{self.flow['group_id']}/nodes/{self.node['node_key']}/documents/instruction/decision",
            json=flow_card.decision_request(self.client, self.flow, self.node, "instruction"))
        assert answer.status_code == 200, answer.text

    @property
    def report(self) -> dict:
        return flow_card.line_document(self.flow, self.node, "report")

    def rewind(self) -> None:
        assert rewinds.told(rewinds.ask(self.client, self.work, "a"))["operation_status"] == "completed"

    def opened(self) -> dict:
        """The next command opens the card; the job its AI is started with. Nobody takes a start of the fake up, so every
        settlement asks for the card again: the last request is the one that counts."""
        self.starts.jobs.clear()
        self.work.start()
        assert set(self.starts.node_keys) == {self.work.keys["a"]}
        job = self.starts.jobs[-1]
        assert job["stage"] == "result"
        return job

    def prompt(self, job: dict) -> str:
        """What the AI of the job reads, from the real start."""
        self.executor.hold()
        self.starts.wired(job)
        wait.until(lambda: self.executor.prompts, timeout=10, message="the AI of the card was never launched")
        return self.executor.prompts[-1]


@pytest.fixture
def card(client, project, flow, admin_user, git_remote, ai_starts, ai_executor):
    from flowgate.ai.invoke.engine import runtime

    flow_graph.assign_ai_roles(admin_user, seed.providers.register_provider())
    made = Card(client, flow, admin_user, rewinds.connected(project, flow, git_remote("main")), ai_starts, ai_executor)
    made.finish()
    yield made
    launched = [call["run"] for call in ai_executor.calls]
    for run in launched:
        run["cancel_event"].set()
    ai_executor.release()
    wait.until(lambda: not any(runtime.is_run_live(run["run_id"]) for run in launched), timeout=10)


@pytest.fixture
def rewound(card):
    assert rewinds.texts(card.folder) == A
    card.rewind()
    card.write()
    assert rewinds.texts(card.folder) == {}
    return card


def test_a_card_run_again_after_its_rewind_is_told_to_do_the_work_in_the_source(rewound):
    before = rewound.report

    prompt = rewound.prompt(rewound.opened())

    assert terminal_prompt.task_kind(prompt) == "redo"
    assert says(prompt, "redo") and says(prompt, "taken_back") and not says(prompt, "edit")
    assert rewound.report["revision_no"] == before["revision_no"]           # the old report and its history stay
    assert flow_card.body_text(before["doc_id"]).strip().endswith("The report of the work.")


@pytest.mark.parametrize("continued", [False, True], ids=["rejected-report", "after-answers"])
def test_a_report_that_is_corrected_or_continued_keeps_the_revision_text(rewound, continued):
    if not continued:
        get_store()._execute("UPDATE documents SET doc_review_status = 'rejected' WHERE doc_id = ?",
                             [rewound.report["doc_id"]])
    job = rewound.opened()

    prompt = rewound.prompt({**job, "result_retry": True} if continued else job)

    assert terminal_prompt.task_kind(prompt) == "edit"
    assert says(prompt, "edit") and not says(prompt, "redo") and not says(prompt, "taken_back")


def test_the_fix_of_a_rejected_or_reviewed_report_keeps_the_rework_text(rewound):
    from flowgate.account.identity.tokens import routes

    rewound.opened()
    get_store()._execute("UPDATE documents SET doc_review_status = 'rejected' WHERE doc_id = ?", [rewound.report["doc_id"]])

    prompt = routes._build_mention_for_token(
        rewound.report["doc_id"], rewound.flow["group_id"], rewound.flow["project_id"], "", "token", action_scope="edit",
        api_base_url="http://server/api/v1")

    assert terminal_prompt.task_kind(prompt) == "rework"
    assert not says(prompt, "redo") and not says(prompt, "taken_back")


def test_the_work_is_missing_until_a_later_run_of_the_card_put_it_in_again(client, project, flow, admin_user, git_remote):
    folder = rewinds.connected(project, flow, git_remote("main"))
    work = flow_graph_work.begin(flow, admin_user, ["r a b"], mode="step")

    def missing() -> bool:
        return result_slot_binding.work_taken_back(flow["group_id"], work.keys["a"])

    def rewind() -> None:
        assert rewinds.told(rewinds.ask(client, work, "a"))["operation_status"] == "completed"

    work.finish("a", A)
    assert not missing()                                # done, its work is in the source
    rewind()
    assert missing()
    work.start("step")
    assert missing()                                    # open again, nothing is merged yet
    work.finish("a", A)
    assert not missing() and rewinds.texts(folder) == A
    rewind()
    assert missing() and rewinds.texts(folder) == {}
