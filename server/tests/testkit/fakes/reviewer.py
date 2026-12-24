"""The review AI of a document whose review loop is stored (``testkit.seed.judged_review``), for the tests of how a
review ends: it tells the end through the inbox as the AI does (dry run, receipt, submission) and the loop then moves
by the server's own checkpoint."""
import json

from flowgate.ai.invoke.engine import review_loop_checkpoint as checkpoint
from flowgate.ai.invoke.engine import runtime
from flowgate.ai.invoke.repository import ai_invoke_document_review_loops as loops
from flowgate.flow.graph.run import integration as run_integration
from flowgate.shared import ai_run_ports
from flowgate.workspace.document.repository import document_reviews, documents
from testkit.fakes.card_cycle import review_run
from testkit.seed.judged_review import AI_RUN

ASKED = "case_review_confirm"


def code(response):
    """The error code of a refused submission."""
    return response.json()["error"]["code"]


class Reviewer:
    def __init__(self, monkeypatch, api_client, user, doc_id):
        self._api_client, self._user, self.doc_id = api_client, user, doc_id
        self._token = review_run(monkeypatch, self.doc, AI_RUN)
        monkeypatch.setitem(ai_run_ports._handlers, ai_run_ports.NOTE_REVIEW_SUBMISSION,
                            run_integration._note_review_submission)
        self.start()

    def start(self):
        """The review starts, or starts again after a retry: the same run with a new token."""
        self.client = self._api_client(token=self._token(self._user["user_id"]))
        return self

    @property
    def doc(self):
        return documents.get_by_id(self.doc_id)

    @property
    def reviews(self):
        """The stored reviews, the first one first, their findings read."""
        return [{**row, "findings": json.loads(row["findings"] or "[]")}
                for row in reversed(document_reviews.list_by_doc(self.doc_id))]

    @property
    def refused_submission(self):
        """The refused submission noted on the run."""
        return runtime.review_submission_rejection_label(runtime.get_run_record(AI_RUN))

    def told(self, **sent):
        """The answer to one submission that sends ``sent`` (a verdict, findings, or neither)."""
        checked = self.checked(**sent)
        if checked.status_code != 200:
            return checked
        return self._post(sent, receipt=checked.json()["receipt"])

    def checked(self, **sent):
        """The answer to the dry run of such a submission, which stores nothing."""
        return self._post(sent, dry_run=True)

    def _post(self, sent, **more):
        return self.client.post("/api/v1/inbox", json={
            "action": "review", "project": self.doc["project_id"], "doc_id": self.doc_id, **sent, **more})

    def ends(self, **sent):
        """The review told to be over until it is, the question about missing cases answered with no more; the loop
        row after it."""
        answer = self.told(**sent)
        if answer.status_code == 409 and code(answer) == ASKED:
            answer = self.told(**sent)
        assert answer.status_code == 201, answer.text
        return self.hop_ended()

    def hop_ended(self):
        """The hop at work ended and the loop reserved its next stage, or stopped: its row."""
        loop = loops.get(AI_RUN)
        moved = checkpoint._checkpoint_document_review_loop({
            "run_id": AI_RUN, "project_id": self.doc["project_id"], "group_id": self.doc["group_id"],
            "doc_ref": self.doc_id, "issued_to": self._user["user_id"], "api_base_url": "https://fg.test/flowgate/api/v1",
            "outcome": "complete", "document_review_loop": loop})
        self.start()
        return moved
