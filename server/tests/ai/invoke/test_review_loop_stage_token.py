"""A document review loop never hands one stage's leftover token to the other stage.

A test card reworks through the scenario API only, so its rework hop leaves the edit token unconsumed.
Reused at the next review hop, that token made every verdict submission fail with a context binding
mismatch. At a stage switch the token is now reused only when its action_scope fits the next stage
(review -> ``review``, rework -> ``edit``); otherwise it is revoked, however long it has left, and a token for
the stage is issued. When the revoke cannot be confirmed, no token is issued and the switch stops.
"""
import pytest

from flowgate.account.identity.repository import tokens as db_tokens
from flowgate.account.identity.tokens import service as token_service
from flowgate.ai.invoke.engine.runtime import REVIEW_HOP_KIND, REWORK_HOP_KIND
from flowgate.ai.invoke.engine.worker_attempt import _prepare_retry_token
from testkit import seed

RUN_ID = "aiv2_20261221_900041"
STAGE_SCOPE = {REVIEW_HOP_KIND: "review", REWORK_HOP_KIND: "edit"}


class StageIssuer:
    """The loop's issue_builder: mints a token for whatever stage ``loop_stage`` names."""

    def __init__(self, project_id, group_id, doc_id, user_id):
        self.target = (project_id, group_id, doc_id, user_id)
        self.loop_stage = None
        self.issued = []

    def __call__(self, ai_run_id=None):
        project_id, group_id, doc_id, user_id = self.target
        issued = token_service.issue(
            project=project_id, group_id=group_id, action_scope=STAGE_SCOPE[self.loop_stage],
            doc_ref=doc_id, issued_to=user_id, ai_run_id=ai_run_id)
        self.issued.append(issued["token_id"])
        return dict(issued, mention=f"{self.loop_stage} hop prompt")


@pytest.fixture
def loop_run(storage_root, admin_user):
    """``loop_run(scope, review_loop=True)``: a run holding a live, unused token of ``scope``."""
    project = seed.projects.create_project(admin_user)
    flow = seed.flows.create_flow(project)
    doc = seed.documents.create_document(flow, admin_user, type_code="N", status="open")
    issuer = StageIssuer(project["project_id"], flow["group_id"], doc["doc_id"], admin_user["user_id"])

    def make(scope, review_loop=True):
        held = token_service.issue(
            project=project["project_id"], group_id=flow["group_id"], action_scope=scope,
            doc_ref=doc["doc_id"], issued_to=admin_user["user_id"], ai_run_id=RUN_ID)
        run = {"run_id": RUN_ID, "project_id": project["project_id"], "group_id": flow["group_id"],
               "doc_ref": doc["doc_id"], "mode": "single", "action_scope": scope,
               "token_id": held["token_id"], "raw_token": held["raw_token"],
               "token_scratch_dir": held["scratch_dir"], "mention": "previous hop prompt",
               "issue_builder": issuer}
        if review_loop:
            run["document_review_loop"] = {"current_stage": REVIEW_HOP_KIND}
        return run, issuer

    return make


def test_unused_edit_token_is_revoked_and_a_review_token_issued_at_the_review_stage(loop_run):
    run, issuer = loop_run("edit")
    edit_token_id = run["token_id"]
    issuer.loop_stage = REVIEW_HOP_KIND

    prepared = _prepare_retry_token(run, loop_stage=REVIEW_HOP_KIND)

    assert prepared is not None and prepared["reissued"] is True
    assert prepared["token_id_before"] == edit_token_id
    assert prepared["token_id"] == run["token_id"] == issuer.issued[-1] != edit_token_id
    assert db_tokens.get_by_id(run["token_id"])["action_scope"] == "review"
    assert run["register_context"]["action"] == "review"
    assert db_tokens.get_by_id(edit_token_id)["revoked_at"]


def test_edit_token_close_to_expiry_is_still_revoked_at_the_review_stage(loop_run, token_clock):
    token_clock.advance(120, hours=-24)  # issued so that it expires two minutes from now
    run, issuer = loop_run("edit")
    token_clock.advance(-120, hours=24)
    edit_token_id = run["token_id"]
    issuer.loop_stage = REVIEW_HOP_KIND

    prepared = _prepare_retry_token(run, loop_stage=REVIEW_HOP_KIND)

    assert prepared is not None and prepared["reissued"] is True
    assert db_tokens.get_by_id(run["token_id"])["action_scope"] == "review"
    assert db_tokens.get_by_id(edit_token_id)["revoked_at"]


def test_stage_switch_stops_when_the_edit_token_cannot_be_revoked(loop_run, token_revoke_fails):
    run, issuer = loop_run("edit")
    edit_token_id = run["token_id"]
    issuer.loop_stage = REVIEW_HOP_KIND

    prepared = _prepare_retry_token(run, loop_stage=REVIEW_HOP_KIND)

    assert prepared is None
    assert issuer.issued == [] and run["token_id"] == edit_token_id
    held = db_tokens.get_by_id(edit_token_id)
    assert not held["revoked_at"] and not held["consumed_at"]


@pytest.mark.parametrize("stage", [REVIEW_HOP_KIND, REWORK_HOP_KIND])
def test_token_that_fits_the_next_stage_is_reused(loop_run, stage):
    run, issuer = loop_run(STAGE_SCOPE[stage])
    held = run["token_id"]
    issuer.loop_stage = stage

    prepared = _prepare_retry_token(run, loop_stage=stage)

    assert prepared == {"mention": "previous hop prompt", "token_id": held,
                        "token_id_before": held, "reissued": False}
    assert issuer.issued == [] and run["token_id"] == held
    assert not db_tokens.get_by_id(held)["revoked_at"]


@pytest.mark.parametrize("review_loop", [False, True], ids=["ordinary_run", "loop_without_stage"])
def test_retry_without_a_stage_switch_reuses_the_live_token(loop_run, review_loop):
    run, issuer = loop_run("edit", review_loop=review_loop)
    held = run["token_id"]
    issuer.loop_stage = REVIEW_HOP_KIND

    prepared = _prepare_retry_token(run)

    assert prepared["reissued"] is False and prepared["token_id"] == held
    assert issuer.issued == [] and not db_tokens.get_by_id(held)["revoked_at"]
